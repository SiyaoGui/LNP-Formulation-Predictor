"""
第三步：把 metrics.json 整理成表和图。不重新跑模型。
用法：python3 summarize.py
输出：summary_table.csv、seed_spread.csv、per_source.csv、learning_curve_A.csv、learning_curve_B.csv、
      classification.csv、figures/*.png
"""
import os, json
import numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

HERE = os.path.dirname(os.path.abspath(__file__))
M = json.load(open(os.path.join(HERE, "metrics.json")))
R = M["results"]
TNAME = {"size": "粒径", "pdi": "PDI", "ee": "包封率"}
LNAME = {"S": "S 9月旧行", "A": "A 旧行∩可建模集", "P": "P 可建模集(主)", "F": "F 全部可公开行"}
INK, GRID, MUTED, V1, V2, V3 = "#1B211E", "#D2D6D1", "#4F5853", "#1F3A2B", "#3B7DA6", "#C99A3A"

# ---------------- 表一：直接对照 ----------------
main = [r for r in R if r["kind"] == "main"]
rows, spread = [], []
for t in TNAME:
    for lv in "SAPF":
        g = [r for r in main if r["target"] == t and r["level"] == lv and r["schema"] == "fixed480" and r["group_key"] == "grp"]
        s42 = next(r for r in g if r["seed"] == 42 and "random" in r)
        sd = [r for r in g if "random" not in r]
        assert len(sd) == 20, (t, lv, len(sd))
        m = np.array([r["grouped"]["r2"] for r in sd]); b = np.array([r["grouped_baseline"]["r2"] for r in sd])
        mm = np.array([r["grouped"]["mae"] for r in sd]); bm = np.array([r["grouped_baseline"]["mae"] for r in sd])
        row = {"target": t, "level": lv, "n_rows": s42["n_rows"], "n_groups": s42["n_groups"], "n_papers_with_doi": s42["n_papers_with_doi"],
               "r2_grouped_seed42": s42["grouped"]["r2"], "r2_baseline_seed42": s42["grouped_baseline"]["r2"],
               "r2_random_seed42": s42["random"]["r2"], "mae_grouped_seed42": s42["grouped"]["mae"],
               "mae_baseline_seed42": s42["grouped_baseline"]["mae"], "mae_random_seed42": s42["random"]["mae"], "mae_unit": s42["grouped"]["mae_unit"],
               "r2_grouped_mean20": m.mean(), "r2_grouped_sd20": m.std(ddof=1), "r2_grouped_min20": m.min(), "r2_grouped_max20": m.max(),
               "r2_baseline_mean20": b.mean(), "r2_baseline_sd20": b.std(ddof=1),
               "r2_model_minus_baseline_mean20": (m - b).mean(), "r2_model_minus_baseline_sd20": (m - b).std(ddof=1),
               "seeds_model_r2_above_zero": int((m > 0).sum()), "seeds_model_beats_baseline_r2": int((m > b).sum()),
               "mae_grouped_mean20": mm.mean(), "mae_grouped_sd20": mm.std(ddof=1), "mae_baseline_mean20": bm.mean(), "mae_baseline_sd20": bm.std(ddof=1),
               "seeds_model_beats_baseline_mae": int((mm < bm).sum())}
        rb = [r for r in main if r["target"] == t and r["level"] == lv and r["schema"] == "rebuilt"]
        if rb:
            row["r2_grouped_seed42_rebuilt_schema"] = rb[0]["grouped"]["r2"]; row["r2_random_seed42_rebuilt_schema"] = rb[0]["random"]["r2"]
            row["n_features_rebuilt_schema"] = rb[0]["n_features"]
        raw = [r for r in main if r["target"] == t and r["level"] == lv and r["group_key"] == "grp_raw"]
        if raw:
            row["r2_grouped_seed42_sept_original_grouping"] = raw[0]["grouped"]["r2"]; row["r2_random_seed42_sept_original_grouping"] = raw[0]["random"]["r2"]
            row["mae_grouped_seed42_sept_original_grouping"] = raw[0]["grouped"]["mae"]
        rows.append(row)
        for r in sd:
            spread.append({"target": t, "level": lv, "seed": r["seed"], "r2_model": r["grouped"]["r2"], "r2_baseline": r["grouped_baseline"]["r2"],
                           "mae_model": r["grouped"]["mae"], "mae_baseline": r["grouped_baseline"]["mae"]})
summary = pd.DataFrame(rows); summary.to_csv(os.path.join(HERE, "summary_table.csv"), index=False)
spread = pd.DataFrame(spread); spread.to_csv(os.path.join(HERE, "seed_spread.csv"), index=False)

# ---------------- 表二：分来源 ----------------
ps = []
for r in main:
    if "per_source" not in r or r["schema"] != "fixed480": continue
    for s, e in r["per_source"].items():
        ps.append({"target": r["target"], "level": r["level"], "group_key": r["group_key"], "seed": r["seed"], "source": s, "n": e["n"], "n_groups": e["n_groups"],
                   "r2_grouped": e["grouped"]["r2"], "r2_baseline": e["grouped_baseline"]["r2"], "r2_random": e["random"]["r2"],
                   "mae_grouped": e["grouped"]["mae"], "mae_baseline": e["grouped_baseline"]["mae"]})
pd.DataFrame(ps).sort_values(["target", "level", "group_key", "n"], ascending=[True, True, True, False]).to_csv(os.path.join(HERE, "per_source.csv"), index=False)

# ---------------- 表三：学习曲线 ----------------
la = pd.DataFrame([{"target": r["target"], "level": r["level"], "n_groups": r["n_groups"], "rep": r["rep"], "n_rows": r["n_rows"],
                    "r2_model": r["model"]["r2"], "r2_baseline": r["baseline"]["r2"], "mae_model": r["model"]["mae"], "mae_baseline": r["baseline"]["mae"]}
                   for r in R if r["kind"] == "lc_a"])
la["r2_diff"] = la.r2_model - la.r2_baseline
A = la.groupby(["target", "level", "n_groups"]).agg(reps=("rep", "size"), n_rows_mean=("n_rows", "mean"),
        r2_model_mean=("r2_model", "mean"), r2_model_sd=("r2_model", "std"), r2_model_min=("r2_model", "min"), r2_model_max=("r2_model", "max"),
        r2_baseline_mean=("r2_baseline", "mean"), r2_baseline_sd=("r2_baseline", "std"), r2_diff_mean=("r2_diff", "mean"), r2_diff_sd=("r2_diff", "std"),
        mae_model_mean=("mae_model", "mean"), mae_model_sd=("mae_model", "std"), mae_baseline_mean=("mae_baseline", "mean"),
        reps_model_above_zero=("r2_model", lambda s: int((s > 0).sum()))).reset_index()
A.to_csv(os.path.join(HERE, "learning_curve_A.csv"), index=False)
la.to_csv(os.path.join(HERE, "learning_curve_A_every_run.csv"), index=False)

lb = pd.DataFrame([{"target": r["target"], "level": r["level"], "seed": r["seed"], "train_groups": r["train_groups"], "train_groups_mean": r["train_groups_mean"],
                    "r2_model": r["model"]["r2"], "r2_baseline": r["baseline"]["r2"], "mae_model": r["model"]["mae"], "mae_baseline": r["baseline"]["mae"]}
                   for r in R if r["kind"] == "lc_b"])
lb["r2_diff"] = lb.r2_model - lb.r2_baseline
B = lb.groupby(["target", "level", "train_groups"]).agg(seeds=("seed", "size"), train_groups_mean=("train_groups_mean", "mean"),
        r2_model_mean=("r2_model", "mean"), r2_model_sd=("r2_model", "std"), r2_baseline_mean=("r2_baseline", "mean"), r2_baseline_sd=("r2_baseline", "std"),
        r2_diff_mean=("r2_diff", "mean"), r2_diff_sd=("r2_diff", "std"), mae_model_mean=("mae_model", "mean"), mae_baseline_mean=("mae_baseline", "mean")).reset_index()
B = B.sort_values(["target", "level", "train_groups_mean"]); B.to_csv(os.path.join(HERE, "learning_curve_B.csv"), index=False)

# ---------------- 表四：分类 ----------------
cl = [r for r in R if r["kind"] == "cls"]; crow = []
for task in ("size_lt_180", "ee_gt_85"):
    for lv in "PF":
        g = [r for r in cl if r["task"] == task and r["level"] == lv]
        s42 = next(r for r in g if "random" in r); sd = [r for r in g if "random" not in r]
        e = {"task": task, "level": lv, "n_rows": s42["n_rows"], "n_groups": s42["n_groups"], "base_rate": s42["base_rate"],
             "auc_grouped_seed42": s42["grouped"]["auc"], "auc_random_seed42": s42["random"]["auc"],
             "auc_grouped_mean20": np.mean([r["grouped"]["auc"] for r in sd]), "auc_grouped_sd20": np.std([r["grouped"]["auc"] for r in sd], ddof=1),
             "auc_grouped_min20": np.min([r["grouped"]["auc"] for r in sd]), "auc_grouped_max20": np.max([r["grouped"]["auc"] for r in sd])}
        for k in ("recall_at_precision_0.80", "recall_at_precision_0.90", "recall_at_precision_0.95", "precision_at_recall_0.90"):
            v = np.array([r["grouped"][k] for r in sd]); e[k + "_mean20"] = v.mean(); e[k + "_sd20"] = v.std(ddof=1); e[k + "_seed42"] = s42["grouped"][k]
            e[k + "_random_seed42"] = s42["random"][k]
        for s, x in s42["per_source_grouped_auc"].items():
            e[f"auc_grouped_seed42_within_{s}"] = x["auc"]; e[f"n_within_{s}"] = x["n"]; e[f"base_rate_within_{s}"] = x["base_rate"]
        crow.append(e)
pd.DataFrame(crow).to_csv(os.path.join(HERE, "classification.csv"), index=False)

# ---------------- 图 ----------------
for f in font_manager.findSystemFonts():
    if "wqy" in f.lower():
        font_manager.fontManager.addfont(f)
plt.rcParams.update({"font.family": ["WenQuanYi Zen Hei", "DejaVu Sans"], "axes.unicode_minus": False, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.edgecolor": INK, "axes.labelcolor": INK, "xtick.color": INK, "ytick.color": INK,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "font.size": 10, "figure.dpi": 150, "savefig.bbox": "tight"})
os.makedirs(os.path.join(HERE, "figures"), exist_ok=True)

def lc_panel(ax, df, xcol, title, xlabel):
    df = df.sort_values(xcol); x = df[xcol].to_numpy(dtype=float)
    ax.axhline(0, color=INK, lw=0.9)
    ax.fill_between(x, df.r2_model_mean - df.r2_model_sd, df.r2_model_mean + df.r2_model_sd, color=V2, alpha=0.18, lw=0)
    ax.plot(x, df.r2_model_mean, "-o", color=V2, ms=5, label="模型（均值，色带为正负一个标准差）")
    ax.plot(x, df.r2_baseline_mean, "--s", color=MUTED, ms=4, label="常数基线（只猜平均值）")
    ax.set_title(title, loc="left", fontsize=10.5, color=INK); ax.set_xlabel(xlabel); ax.set_ylabel("按论文分组的 R²")

fig, axes = plt.subplots(2, 3, figsize=(13.5, 7.6), sharey=False)
for j, t in enumerate(TNAME):
    for i, lv in enumerate("PF"):
        d = A[(A.target == t) & (A.level == lv)]
        lc_panel(axes[i, j], d, "n_groups", f"{TNAME[t]}，{LNAME[lv]}", "参与的独立论文数（分组数）")
axes[0, 0].legend(frameon=False, fontsize=8.5, loc="lower right")
fig.suptitle("学习曲线（做法 A）：抽 N 篇论文，在子集内做 5 折分组交叉验证，每点重复 5 次。零线以下表示不如只猜平均值", x=0.01, ha="left", fontsize=11.5, color=INK)
fig.tight_layout(rect=(0, 0, 1, 0.96)); fig.savefig(os.path.join(HERE, "figures", "learning_curve_A.png")); plt.close(fig)

fig, axes = plt.subplots(2, 3, figsize=(13.5, 7.6))
for j, t in enumerate(TNAME):
    for i, lv in enumerate("PF"):
        d = B[(B.target == t) & (B.level == lv)]
        lc_panel(axes[i, j], d, "train_groups_mean", f"{TNAME[t]}，{LNAME[lv]}", "训练用的独立论文数（分组数）")
axes[0, 0].legend(frameon=False, fontsize=8.5, loc="lower right")
fig.suptitle("学习曲线（做法 B）：测试折固定不动，只减少训练用的论文数，5 个种子。各点在同一批测试行上打分", x=0.01, ha="left", fontsize=11.5, color=INK)
fig.tight_layout(rect=(0, 0, 1, 0.96)); fig.savefig(os.path.join(HERE, "figures", "learning_curve_B.png")); plt.close(fig)

# 主图：只画粒径主结果，给报告用
fig, ax = plt.subplots(figsize=(7.2, 4.3))
d = A[(A.target == "size") & (A.level == "P")]
lc_panel(ax, d, "n_groups", "粒径：独立论文从 20 篇加到 123 篇，分组 R² 的变化", "参与的独立论文数（分组数）")
ax.legend(frameon=False, fontsize=8.5, loc="lower right")
fig.savefig(os.path.join(HERE, "figures", "learning_curve_size_main.png")); plt.close(fig)

# 分折随机性
fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.0))
for ax, t in zip(axes, TNAME):
    ax.axhline(0, color=INK, lw=0.9)
    for k, lv in enumerate("SAPF"):
        d = spread[(spread.target == t) & (spread.level == lv)]
        ax.scatter(np.full(len(d), k) - 0.12, d.r2_model, s=16, color=V2, alpha=0.75, label="模型" if k == 0 else None)
        ax.scatter(np.full(len(d), k) + 0.12, d.r2_baseline, s=16, color=MUTED, alpha=0.75, marker="s", label="常数基线" if k == 0 else None)
        s = summary[(summary.target == t) & (summary.level == lv)].iloc[0]
        ax.scatter([k - 0.12], [s.r2_grouped_seed42], s=70, facecolors="none", edgecolors=V3, linewidths=1.6, label="模型，种子 42" if k == 0 else None, zorder=4)
    ax.set_xticks(range(4)); ax.set_xticklabels([f"{lv}\n{int(summary[(summary.target == t) & (summary.level == lv)].n_groups.iloc[0])} 组" for lv in "SAPF"])
    ax.set_title(f"{TNAME[t]}：20 个分折种子下的分组 R²", loc="left", fontsize=10.5); ax.set_ylabel("按论文分组的 R²")
axes[0].legend(frameon=False, fontsize=8.5, loc="lower left")
fig.tight_layout(); fig.savefig(os.path.join(HERE, "figures", "seed_spread.png")); plt.close(fig)

pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
print(summary[["target", "level", "n_rows", "n_groups", "r2_grouped_seed42", "r2_random_seed42", "r2_grouped_mean20", "r2_grouped_sd20", "r2_baseline_mean20",
               "seeds_model_r2_above_zero", "seeds_model_beats_baseline_r2", "mae_grouped_mean20", "mae_baseline_mean20", "seeds_model_beats_baseline_mae"]].round(4).to_string(index=False))
print(); print(A[["target", "level", "n_groups", "n_rows_mean", "r2_model_mean", "r2_model_sd", "r2_baseline_mean", "r2_diff_mean", "r2_diff_sd", "reps_model_above_zero"]].round(4).to_string(index=False))
print(); print(B[["target", "level", "train_groups", "train_groups_mean", "r2_model_mean", "r2_model_sd", "r2_baseline_mean", "r2_diff_mean", "r2_diff_sd"]].round(4).to_string(index=False))
print(); print(pd.DataFrame(crow)[["task", "level", "n_rows", "base_rate", "auc_grouped_seed42", "auc_random_seed42", "auc_grouped_mean20", "auc_grouped_sd20",
      "recall_at_precision_0.80_mean20", "recall_at_precision_0.90_mean20", "recall_at_precision_0.95_mean20", "precision_at_recall_0.90_mean20"]].round(4).to_string(index=False))
