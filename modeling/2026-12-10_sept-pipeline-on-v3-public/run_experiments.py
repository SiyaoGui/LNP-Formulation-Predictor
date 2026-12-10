"""
第二步：按 前置声明.md 跑全部实验。输入是 build_features.py 生成的 features_v3_public.parquet。

用法：OMP_NUM_THREADS=1 python3 run_experiments.py            （全部，约 4 核 1 小时）
      OMP_NUM_THREADS=1 python3 run_experiments.py --quick    （只跑种子 42 的主对照，用来查错）
输出：metrics.json、summary_table.csv、per_source.csv、seed_spread.csv、
      learning_curve_A.csv、learning_curve_B.csv、classification.csv、run_log.txt
每一条结果都带着 target、level（数据层次）、schema、seed 等键，能对回是哪一段代码和哪一批行。
"""
import os, sys, json, time, functools, warnings, multiprocessing
os.environ.setdefault("OMP_NUM_THREADS", "1")
import numpy as np, pandas as pd, joblib, sklearn
from sklearn.ensemble import HistGradientBoostingRegressor, HistGradientBoostingClassifier
from sklearn.model_selection import KFold, GroupKFold
from sklearn.metrics import r2_score, mean_absolute_error, roc_auc_score, precision_recall_curve
warnings.filterwarnings("ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
COLS480 = os.path.join(REPO, "archive", "2026-09_first-model", "results", "m4_feature_columns.joblib")
FEAT = os.path.join(HERE, "features_v3_public.parquet")

TARGET_COL = {"size": "particle_size_nm", "pdi": "pdi", "ee": "encapsulation_efficiency_pct"}
CAT_COLS = ["ionizable_lipid_status", "helper_lipid_status", "sterol_lipid_status", "peg_lipid_status",
            "prep_method_std", "device_or_chip_std", "measurement_instrument_std"]
NON_FEATURES = {"source_dataset", "source_row_id", "formulation_id", "particle_size_nm", "pdi", "zeta_potential_mv",
                "encapsulation_efficiency_pct", "formation_ok", "paper_doi", "record_key", "is_old_row",
                "in_modelling_set", "doi_norm", "grp", "grp_raw"}
LEVELS = ["S", "A", "P", "F"]
SEEDS_SPREAD = list(range(20))
LC_A_GRID = {("size", "P"): [20, 40, 60, 80, 100, 123], ("size", "F"): [20, 40, 60, 80, 100, 125, 154],
             ("pdi", "P"): [20, 40, 60, 80, 93], ("pdi", "F"): [20, 40, 60, 80, 100, 115],
             ("ee", "P"): [20, 40, 60, 69], ("ee", "F"): [20, 40, 60, 83]}
LC_B_GRID = [10, 20, 40, 60, 80, "all"]
CLS_TASKS = {"size_lt_180": ("size", lambda v: v < 180), "ee_gt_85": ("ee", lambda v: v > 85)}

@functools.lru_cache(maxsize=1)
def table():
    f = pd.read_parquet(FEAT)
    g = f.doi_norm.astype(object).copy(); nm = g.isna()
    g[nm] = ["__no_doi_row_%s__" % k for k in f.record_key[nm]]
    f["grp"] = g.astype(str)
    # 9 月原样的分组键（未规范化的 DOI），只用来在层次 S 上复核 9 月的数字
    graw = f.paper_doi.astype(object).copy(); nm = graw.isna()
    idx = f.index.to_numpy()
    graw[nm] = ["__no_doi_row_%d__" % i for i in idx[nm.to_numpy()]]
    f["grp_raw"] = graw.astype(str)
    return f

@functools.lru_cache(maxsize=1)
def cols480():
    return joblib.load(COLS480)

def select(target, level):
    """前置声明第五、六节：行的筛选与四个数据层次。"""
    f = table(); t = f[TARGET_COL[target]]; ok = f.formation_ok.fillna(1) != 0
    m = t.notna() & ok
    if target == "size":
        m &= t <= 1000
    if level == "S": m &= f.is_old_row
    elif level == "A": m &= f.is_old_row & f.in_modelling_set
    elif level == "P": m &= f.in_modelling_set
    elif level == "F": pass
    else: raise ValueError(level)
    return f[m]

def make_X(d, schema):
    """schema='fixed480'：9 月那 480 列原样；'rebuilt'：同一段代码在本批数据上重新生成哑变量。"""
    num = [c for c in d.columns if c not in NON_FEATURES and c not in CAT_COLS]
    X = pd.concat([d[num], pd.get_dummies(d[CAT_COLS].astype(object), prefix=CAT_COLS)], axis=1)
    if schema == "fixed480":
        X = X.reindex(columns=cols480(), fill_value=False)
    return X.to_numpy(dtype=float)

def make_y(d, target):
    v = d[TARGET_COL[target]].to_numpy(dtype=float)
    return np.log10(v) if target == "size" else v

def metrics_reg(target, y, pred):
    out = {"r2": float(r2_score(y, pred))}
    if target == "size":
        out["mae"] = float(mean_absolute_error(10 ** y, 10 ** pred)); out["mae_unit"] = "nm"
        out["mae_log10"] = float(mean_absolute_error(y, pred))
    else:
        out["mae"] = float(mean_absolute_error(y, pred)); out["mae_unit"] = "PDI" if target == "pdi" else "百分点"
    return out

def oof(X, y, splits, classifier=False):
    """折外预测：模型与常数基线（每折只用训练集均值）。"""
    pm = np.full(len(y), np.nan); pb = np.full(len(y), np.nan)
    for tr, te in splits:
        if classifier:
            m = HistGradientBoostingClassifier(random_state=42).fit(X[tr], y[tr])
            pm[te] = m.predict_proba(X[te])[:, 1]
        else:
            m = HistGradientBoostingRegressor(random_state=42).fit(X[tr], y[tr])
            pm[te] = m.predict(X[te])
        pb[te] = y[tr].mean()
    return pm, pb

# ---------------------------------------------------------------------------
# 任务一：直接对照（种子 42 带分来源；其余种子只要总分）
# ---------------------------------------------------------------------------
def job_main(target, level, schema, seed, with_sources, group_key="grp"):
    d = select(target, level); X = make_X(d, schema); y = make_y(d, target); g = d[group_key].to_numpy()
    res = {"kind": "main", "target": target, "level": level, "schema": schema, "seed": seed, "group_key": group_key,
           "n_rows": int(len(d)), "n_groups": int(len(np.unique(g))), "n_features": int(X.shape[1]),
           "n_papers_with_doi": int(d.doi_norm.nunique())}
    pg, bg = oof(X, y, list(GroupKFold(n_splits=5, shuffle=True, random_state=seed).split(X, y, g)))
    res["grouped"] = metrics_reg(target, y, pg); res["grouped_baseline"] = metrics_reg(target, y, bg)
    if with_sources:
        pr, br = oof(X, y, list(KFold(n_splits=5, shuffle=True, random_state=seed).split(X)))
        res["random"] = metrics_reg(target, y, pr); res["random_baseline"] = metrics_reg(target, y, br)
        src = d.source_dataset.to_numpy(); res["per_source"] = {}
        for s in pd.unique(src):
            i = src == s
            if i.sum() < 2: continue
            e = {"n": int(i.sum()), "n_groups": int(len(np.unique(g[i])))}
            for tag, p in (("grouped", pg), ("grouped_baseline", bg), ("random", pr)):
                e[tag] = metrics_reg(target, y[i], p[i])
            res["per_source"][s] = e
        if seed == 42 and schema == "fixed480" and level in ("P", "F"):
            pd.DataFrame({"record_key": d.record_key.values, "source_dataset": src, "group": g, "y": y,
                          "pred_grouped": pg, "pred_baseline": bg, "pred_random": pr}).to_csv(
                os.path.join(HERE, f"oof_predictions_{target}_{level}.csv"), index=False)
    return res

# ---------------------------------------------------------------------------
# 任务二：学习曲线
# ---------------------------------------------------------------------------
def job_lc_a(target, level, n, rep):
    """做法 A：抽 n 个分组，在子集内部做 5 折分组交叉验证。"""
    d = select(target, level); groups = np.array(sorted(d.grp.unique()))
    n_all = len(groups)
    chosen = groups if n >= n_all else np.random.default_rng(100000 * n + rep).choice(groups, size=n, replace=False)
    d = d[d.grp.isin(chosen)]; X = make_X(d, "fixed480"); y = make_y(d, target); g = d.grp.to_numpy()
    pg, bg = oof(X, y, list(GroupKFold(n_splits=5, shuffle=True, random_state=rep).split(X, y, g)))
    return {"kind": "lc_a", "target": target, "level": level, "n_groups": int(min(n, n_all)), "rep": rep, "n_rows": int(len(d)),
            "model": metrics_reg(target, y, pg), "baseline": metrics_reg(target, y, bg)}

def job_lc_b(target, level, seed):
    """做法 B：测试折固定，训练用的分组数逐级抽少（嵌套子集）。"""
    d = select(target, level); X = make_X(d, "fixed480"); y = make_y(d, target); g = d.grp.to_numpy()
    preds = {str(k): (np.full(len(y), np.nan), np.full(len(y), np.nan)) for k in LC_B_GRID}
    used = {str(k): [] for k in LC_B_GRID}
    for fold, (tr, te) in enumerate(GroupKFold(n_splits=5, shuffle=True, random_state=seed).split(X, y, g)):
        order = np.random.default_rng(7919 * seed + fold).permutation(np.unique(g[tr]))
        for k in LC_B_GRID:
            n = len(order) if k == "all" else k
            if n > len(order): continue
            sub = tr[np.isin(g[tr], order[:n])]
            m = HistGradientBoostingRegressor(random_state=42).fit(X[sub], y[sub])
            preds[str(k)][0][te] = m.predict(X[te]); preds[str(k)][1][te] = y[sub].mean(); used[str(k)].append(n)
    out = []
    for k, (pm, pb) in preds.items():
        if np.isnan(pm).any(): continue
        out.append({"kind": "lc_b", "target": target, "level": level, "seed": seed, "train_groups": k,
                    "train_groups_mean": float(np.mean(used[k])), "n_test_rows": int(len(y)),
                    "model": metrics_reg(target, y, pm), "baseline": metrics_reg(target, y, pb)})
    return out

# ---------------------------------------------------------------------------
# 任务四：分类框架
# ---------------------------------------------------------------------------
def pr_points(y, p):
    prec, rec, _ = precision_recall_curve(y, p)
    out = {}
    for lvl in (0.80, 0.90, 0.95):
        ok = prec[:-1] >= lvl
        out[f"recall_at_precision_{lvl:.2f}"] = float(rec[:-1][ok].max()) if ok.any() else 0.0
    ok = rec[:-1] >= 0.90
    out["precision_at_recall_0.90"] = float(prec[:-1][ok].max()) if ok.any() else float("nan")
    return out

def job_cls(task, level, seed, with_random):
    target, rule = CLS_TASKS[task]
    d = select(target, level); X = make_X(d, "fixed480"); g = d.grp.to_numpy()
    y = rule(d[TARGET_COL[target]].to_numpy(dtype=float)).astype(int)
    res = {"kind": "cls", "task": task, "level": level, "seed": seed, "n_rows": int(len(d)), "n_groups": int(len(np.unique(g))),
           "base_rate": float(y.mean())}
    pg, _ = oof(X, y, list(GroupKFold(n_splits=5, shuffle=True, random_state=seed).split(X, y, g)), classifier=True)
    res["grouped"] = {"auc": float(roc_auc_score(y, pg)), **pr_points(y, pg)}
    if with_random:
        pr, _ = oof(X, y, list(KFold(n_splits=5, shuffle=True, random_state=seed).split(X)), classifier=True)
        res["random"] = {"auc": float(roc_auc_score(y, pr)), **pr_points(y, pr)}
        src = d.source_dataset.to_numpy(); res["per_source_grouped_auc"] = {}
        for s in pd.unique(src):
            i = src == s
            if i.sum() >= 30 and 0 < y[i].sum() < i.sum():
                res["per_source_grouped_auc"][s] = {"n": int(i.sum()), "base_rate": float(y[i].mean()), "auc": float(roc_auc_score(y[i], pg[i]))}
    return res

# ---------------------------------------------------------------------------
def ee_census():
    """任务三的统计部分：谁报了包封率。"""
    f = table(); out = {}
    for level, sel in (("P", f.in_modelling_set), ("F", pd.Series(True, index=f.index))):
        d = f[sel & f.encapsulation_efficiency_pct.notna()]
        by = d.groupby("source_dataset").agg(rows=("record_key", "size"), papers=("doi_norm", "nunique")).sort_values("rows", ascending=False)
        out[level] = {"rows": int(len(d)), "papers": int(d.doi_norm.nunique()), "sources": int(d.source_dataset.nunique()),
                      "by_source": {k: {"rows": int(v.rows), "papers": int(v.papers)} for k, v in by.iterrows()},
                      "papers_not_from_LNP_Atlas": int(d[d.source_dataset != "LNP_Atlas"].doi_norm.nunique()),
                      "rows_not_from_LNP_Atlas": int((d.source_dataset != "LNP_Atlas").sum())}
    return out

def census():
    f = table(); out = {}
    for target in TARGET_COL:
        for level in LEVELS:
            d = select(target, level)
            out[f"{target}|{level}"] = {"rows": int(len(d)), "groups": int(d.grp.nunique()), "papers_with_doi": int(d.doi_norm.nunique()),
                                        "by_source_rows": d.source_dataset.value_counts().to_dict(),
                                        "by_source_groups": d.groupby("source_dataset").grp.nunique().to_dict()}
    return out

def run_job(spec):
    name, args = spec
    return globals()[name](*args)

def main():
    quick = "--quick" in sys.argv
    t0 = time.time(); log = open(os.path.join(HERE, "run_log.txt"), "a")
    def say(*a):
        msg = " ".join(str(x) for x in a); print(msg, flush=True); log.write(msg + "\n"); log.flush()
    say(f"=== 开始 {time.strftime('%Y-%m-%d %H:%M:%S')} quick={quick} sklearn={sklearn.__version__} numpy={np.__version__} pandas={pd.__version__}")
    jobs = []
    D = lambda fn: (lambda *a: (fn.__name__, a))
    # 复核：层次 S 用 9 月原样的分组键，应当重现 9 月的数字
    for target in TARGET_COL:
        jobs.append(D(job_main)(target, "S", "fixed480", 42, True, "grp_raw"))
    for target in TARGET_COL:
        for level in LEVELS:
            jobs.append(D(job_main)(target, level, "fixed480", 42, True))
            if level in ("P", "F"):
                jobs.append(D(job_main)(target, level, "rebuilt", 42, True))
    if not quick:
        for target in TARGET_COL:
            for level in LEVELS:
                for seed in SEEDS_SPREAD:
                    jobs.append(D(job_main)(target, level, "fixed480", seed, False))
        for (target, level), grid in LC_A_GRID.items():
            for n in grid:
                for rep in range(5):
                    jobs.append(D(job_lc_a)(target, level, n, rep))
        for target in TARGET_COL:
            for level in ("P", "F"):
                for seed in range(5):
                    jobs.append(D(job_lc_b)(target, level, seed))
        for task in CLS_TASKS:
            for level in ("P", "F"):
                jobs.append(D(job_cls)(task, level, 42, True))
                for seed in SEEDS_SPREAD:
                    jobs.append(D(job_cls)(task, level, seed, False))
    say("任务数", len(jobs))
    table(); cols480()          # 先在主进程读好，fork 出去的子进程直接共用
    results = []
    with multiprocessing.get_context("fork").Pool(4) as pool:
        for i, r in enumerate(pool.imap_unordered(run_job, jobs, chunksize=1), 1):
            results.extend(r if isinstance(r, list) else [r])
            if i % 50 == 0 or i == len(jobs):
                say(f"  完成 {i}/{len(jobs)}  已用 {time.time() - t0:.0f} 秒")
    results.sort(key=lambda r: json.dumps({k: v for k, v in r.items() if not isinstance(v, dict)}, sort_keys=True, default=str))
    say(f"跑完，用时 {time.time() - t0:.0f} 秒，结果条数 {len(results)}")

    meta = {"run_started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)), "seconds": round(time.time() - t0),
            "quick": quick, "sklearn": sklearn.__version__, "numpy": np.__version__, "pandas": pd.__version__,
            "build_summary": json.load(open(os.path.join(HERE, "build_summary.json")))}
    out = {"meta": meta, "census": census(), "ee_census": ee_census(), "results": results}
    name = "metrics_quick.json" if quick else "metrics.json"
    json.dump(out, open(os.path.join(HERE, name), "w"), ensure_ascii=False, indent=1)
    say("已写", name)

if __name__ == "__main__":
    main()
