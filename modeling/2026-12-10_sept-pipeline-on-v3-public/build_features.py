"""
第一步：把 data/v3_generalization/ 的可公开子集接到 9 月的特征流程上。

规则（写在跑任何模型之前，见 前置声明.md）：
  旧行（LNP_Atlas / Luciani / PMC_IVR，共 1934 行）：特征直接沿用 9 月的特征矩阵
      archive/2026-09_first-model/data/feature_matrix.parquet，一个数不改。
  新行（其余来源）：用 9 月 featurize_m3.py 的同一套函数现算。
      脂质结构按名字查表，查表顺序：同角色的旧行 → 任意角色的旧行 → lipid_structures.csv。
输出：features_v3_public.parquet（不进仓库，可由本脚本重新生成）、build_summary.json
用法：python3 build_features.py
"""
import json, os, re, hashlib, warnings
import numpy as np, pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem import Descriptors, rdMolDescriptors, rdFingerprintGenerator
import rdkit
warnings.filterwarnings("ignore"); RDLogger.DisableLog("rdApp.*")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
V3 = os.path.join(REPO, "data", "v3_generalization")
OLD_MERGED = os.path.join(REPO, "data", "raw", "merged_formulations_v2.csv")
OLD_FM = os.path.join(REPO, "archive", "2026-09_first-model", "data", "feature_matrix.parquet")
OLD_SOURCES = ["LNP_Atlas", "Luciani", "PMC_IVR"]
ROLES = ["ionizable", "helper", "sterol", "peg"]
V3_NAME = {"ionizable": "ionizable_lipid_name", "helper": "helper_lipid_name",
           "sterol": "sterol_name", "peg": "peg_lipid_name"}
V3_PCT = {"ionizable": "ionizable_lipid_pct", "helper": "helper_lipid_pct",
          "sterol": "sterol_pct", "peg": "peg_lipid_pct"}

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()

def norm_doi(s):
    return (s.astype("string").str.strip().str.lower()
             .str.replace(r"^https?://(dx\.)?doi\.org/", "", regex=True))

def norm_name(x):
    return None if pd.isna(x) else re.sub(r"\s+", " ", str(x)).strip().lower()

# ---------------------------------------------------------------------------
# 以下常量与函数逐字取自 archive/2026-09_first-model/code/featurize_m3.py
# ---------------------------------------------------------------------------
SMILES_JOIN_DELIM = " |&| "
CHOLESTEROL_SMILES = "CC(C)CCCC(C)C1CCC2C1(CCC3C2CC=C4C3(CCC(C4)O)C)C"
CKK_E12_SMILES = ("O=C1NC(CCCCN(CC(CCCCCCCCCC)O)CC(CCCCCCCCCC)O)"
                  "C(NC1CCCCN(CC(CCCCCCCCCC)O)CC(CCCCCCCCCC)O)=O")
def peg_carbamate_dspe(mw):
    n = round(mw / 44); peg = "C(=O)OCC" + "OCC" * (n - 1) + "OC"
    return "CCCCCCCCCCCCCCCCCC(=O)OCC(COP(=O)(O)OCCN" + peg + ")OC(=O)CCCCCCCCCCCCCCCCC"
def peg_carbonate_dmg(mw):
    n = round(mw / 44)
    return "CCCCCCCCCCCCCC(=O)OCC(OC(=O)CCCCCCCCCCCCC)COC(=O)O" + "CC" + "OCC" * (n - 1) + "OC"
def peg_ether_c14(mw):
    n = round(mw / 44)
    return "CCCCCCCCCCCCCCO" + "CC" + "OCC" * (n - 1) + "OC"
PEG2000_DSPE, PEG5000_DSPE, PEG10000_DSPE = peg_carbamate_dspe(2000), peg_carbamate_dspe(5000), peg_carbamate_dspe(10000)
DMG_PEG5K, C14_PEG2000 = peg_carbonate_dmg(5000), peg_ether_c14(2000)
APPROXIMATED_SMILES_SET = {PEG2000_DSPE, PEG5000_DSPE, PEG10000_DSPE, DMG_PEG5K, C14_PEG2000}

def supplement_old_smiles(df):
    """featurize_m3.py 第 1 节：给旧三源补上已核实或近似的结构。"""
    df = df.copy()
    is_luc = df.source_dataset == "Luciani"
    df.loc[is_luc, "sterol_lipid_smiles"] = CHOLESTEROL_SMILES
    df.loc[is_luc, "peg_lipid_smiles"] = PEG2000_DSPE
    peg_name_map = {"mPEG2000-DSPE-2k": PEG2000_DSPE, "mPEG-DSPE-5K": PEG5000_DSPE, "mPEG-DSPE-10K": PEG10000_DSPE}
    def resolve_ivr_peg(name):
        if pd.isna(name): return np.nan
        smis = [peg_name_map.get(p) for p in str(name).split("+")]
        return np.nan if any(s is None for s in smis) else SMILES_JOIN_DELIM.join(smis)
    is_ivr = df.source_dataset == "PMC_IVR"
    df.loc[is_ivr, "peg_lipid_smiles"] = df.loc[is_ivr, "peg_lipid_name"].apply(resolve_ivr_peg)
    is_lnp = df.source_dataset == "LNP_Atlas"
    df.loc[is_lnp & (df.peg_lipid_name == "DMG-PEG5k") & df.peg_lipid_smiles.isna(), "peg_lipid_smiles"] = DMG_PEG5K
    df.loc[is_lnp & (df.peg_lipid_name == "C14-PEG 2000") & df.peg_lipid_smiles.isna(), "peg_lipid_smiles"] = C14_PEG2000
    df.loc[df.ionizable_lipid_name == "cKK-E12", "ionizable_lipid_smiles"] = CKK_E12_SMILES
    return df

_parse_cache = {}
def parse_one(smi):
    if smi not in _parse_cache:
        _parse_cache[smi] = Chem.MolFromSmiles(smi)
    return _parse_cache[smi]

def classify_role(name, smiles):
    if pd.isna(name): return "not_applicable"
    if pd.isna(smiles): return "unresolved"
    parts = str(smiles).split(SMILES_JOIN_DELIM)
    if any(parse_one(p) is None for p in parts): return "unparseable"
    if any(p in APPROXIMATED_SMILES_SET for p in parts): return "approximated"
    return "resolved"

DESC_FUNCS = {"MolWt": Descriptors.MolWt, "LogP": Descriptors.MolLogP, "TPSA": Descriptors.TPSA,
              "NumHDonors": Descriptors.NumHDonors, "NumHAcceptors": Descriptors.NumHAcceptors,
              "NumRotatableBonds": Descriptors.NumRotatableBonds, "RingCount": rdMolDescriptors.CalcNumRings}
N_BITS = 512
mfpgen = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=N_BITS)
KEEP_BITS = 64   # train_m4.py 只用每个角色的前 64 位

def mol_descriptors(smi_combo, splittable=True):
    if pd.isna(smi_combo): return None
    parts = str(smi_combo).split(SMILES_JOIN_DELIM) if splittable else [str(smi_combo)]
    mols = [parse_one(p) for p in parts]
    if any(m is None for m in mols): return None
    descs = {k: float(np.mean([f(m) for m in mols])) for k, f in DESC_FUNCS.items()}
    fp = np.zeros(N_BITS, dtype=int)
    for m in mols:
        fp = np.bitwise_or(fp, mfpgen.GetFingerprintAsNumPy(m).astype(int))
    return descs, fp

TRUE_CATEGORIES = {"mRNA", "siRNA", "DNA", "ASO", "protein", "gold_nanoparticles", "empty", "mRNA, siRNA"}
# 9 月词表里没有、但明显是核酸的类别：不套「其余一律算小分子药物」那条规则，单独保留原名
# （在固定 480 列下等于全零，与缺失同待遇）。写于看到任何模型结果之前。
NUCLEIC_NOT_IN_SEPT = {"circRNA", "RNA_aptamer"}

def featurize(df):
    """输入 9 月合并表格式的行，输出 9 月特征矩阵格式（指纹只留前 64 位）。"""
    df = df.reset_index(drop=True)
    out = [df[["source_dataset", "source_row_id", "formulation_id"]]]
    out.append(pd.DataFrame({f"{r}_lipid_status": [classify_role(n, s) for n, s in
                              zip(df[f"{r}_lipid_name"], df[f"{r}_lipid_smiles"])] for r in ROLES}))
    out.append(df[[f"{r}_lipid_pct" for r in ROLES]])
    role_cols = {**{r: f"{r}_lipid_smiles" for r in ROLES}, "payload": "payload_smiles"}
    for role, col in role_cols.items():
        desc_rows, fp_rows = [], []
        for val in df[col]:
            res = mol_descriptors(val, splittable=(role != "payload"))
            if res is None:
                desc_rows.append({k: np.nan for k in DESC_FUNCS}); fp_rows.append(np.full(KEEP_BITS, np.nan))
            else:
                desc_rows.append(res[0]); fp_rows.append(res[1][:KEEP_BITS].astype(float))
        out.append(pd.DataFrame(desc_rows).add_prefix(f"{role}_"))
        out.append(pd.DataFrame(fp_rows, columns=[f"{role}_fp_{i}" for i in range(KEEP_BITS)]))
    def cat(x):
        if pd.isna(x): return "unknown"
        if x in TRUE_CATEGORIES or x in NUCLEIC_NOT_IN_SEPT: return x
        return "small_molecule_drug"
    out.append(pd.get_dummies(df["payload_type"].apply(cat), prefix="payload_type"))
    out.append(df[["prep_method_std", "device_or_chip_std", "measurement_instrument_std"]])
    out.append(df[["flow_ratio_imbalance", "total_flow_rate_ml_min_std", "process_temp_c_std"]])
    out.append(df[["particle_size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct", "formation_ok"]])
    out.append(df[["paper_doi"]])
    return pd.concat(out, axis=1)

def main():
    summary = {"rdkit": rdkit.__version__, "pandas": pd.__version__, "numpy": np.__version__}
    files = {f: os.path.join(V3, f) for f in ["modelling_set.csv", "formulations.csv", "lipid_structures.csv", "payload_structures.csv"]}
    summary["data_sha256"] = {f: sha256(p) for f, p in files.items()}
    summary["data_sha256"]["archive feature_matrix.parquet"] = sha256(OLD_FM)
    summary["data_sha256"]["data/raw/merged_formulations_v2.csv"] = sha256(OLD_MERGED)

    fo = pd.read_csv(files["formulations.csv"], low_memory=False)
    ms = pd.read_csv(files["modelling_set.csv"], low_memory=False)
    li = pd.read_csv(files["lipid_structures.csv"], low_memory=False)
    pa = pd.read_csv(files["payload_structures.csv"], low_memory=False)
    old = pd.read_csv(OLD_MERGED, low_memory=False)
    old["record_key"] = old.source_dataset + "|" + old.source_row_id.astype(str)
    fm = pd.read_parquet(OLD_FM)
    fm["record_key"] = fm.source_dataset + "|" + fm.source_row_id.astype(str)
    assert (fm.record_key.values == old.record_key.values).all()
    assert old.record_key.isin(fo.record_key).all(), "旧行必须全部在新库里"

    # ---- 核对一：本机 RDKit 重算旧行特征，与 9 月存档逐列比 ----
    old_eff = supplement_old_smiles(old)
    re_old = featurize(old_eff)
    num_cols = [c for c in re_old.columns if re.search(r"_(MolWt|LogP|TPSA|NumHDonors|NumHAcceptors|NumRotatableBonds|RingCount)$|_fp_\d+$|_pct$", c)]
    a = fm[num_cols].to_numpy(dtype=float); b = re_old[num_cols].to_numpy(dtype=float)
    both_nan = np.isnan(a) & np.isnan(b); diff = ~both_nan & ~np.isclose(a, b, rtol=1e-9, atol=1e-9, equal_nan=False)
    bad_cols = {num_cols[j]: int(diff[:, j].sum()) for j in np.where(diff.any(axis=0))[0]}
    status_same = all((fm[f"{r}_lipid_status"].values == re_old[f"{r}_lipid_status"].values).all() for r in ROLES)
    summary["check_recompute_old_rows"] = {"n_rows": len(old), "n_numeric_cols_compared": len(num_cols),
        "n_cells_different": int(diff.sum()), "columns_with_differences": bad_cols, "status_columns_identical": bool(status_same)}
    print("核对一 旧行重算 vs 9 月存档：不同的格子", int(diff.sum()), "| 有差异的列", bad_cols, "| 状态列一致", status_same)

    # ---- 核对二：旧行在新库里的测量值、DOI、工艺列是否与 9 月一致 ----
    m = old.merge(fo, on="record_key", suffixes=("_o", "_n"))
    def ndiff(x, y):
        x = pd.to_numeric(m[x], errors="coerce"); y = pd.to_numeric(m[y], errors="coerce")
        return int((~((x.isna() & y.isna()) | np.isclose(x.fillna(-9e9), y.fillna(-9e9)))).sum())
    summary["check_old_rows_in_v3"] = {
        "size": ndiff("particle_size_nm", "size_nm"), "pdi": ndiff("pdi_o", "pdi_n"), "ee": ndiff("encapsulation_efficiency_pct", "ee_pct"),
        "doi": int((norm_doi(m.paper_doi_o).fillna("") != norm_doi(m.paper_doi_n).fillna("")).sum()),
        "tfr": ndiff("total_flow_rate_ml_min_std", "tfr_ml_min"), "flow_ratio": ndiff("flow_ratio_imbalance", "frr_aqueous_to_organic"),
        "temp": ndiff("process_temp_c_std", "process_temp_c"),
        "method": int((m.prep_method_std.fillna("") != m.method.fillna("")).sum()),
        "device": int((m.device_or_chip_std.fillna("") != m.device_or_chip.fillna("")).sum()),
        "lipid_name_or_pct_rows_recurated_in_v3_not_used": {r: int(((m[f"{r}_lipid_name_o" if r != "sterol" else "sterol_lipid_name"].fillna("") !=
              m[(V3_NAME[r] + "_n") if r != "sterol" else "sterol_name"].fillna(""))).sum()) for r in ROLES}}
    print("核对二 旧行在新库中不一致的行数：", summary["check_old_rows_in_v3"])

    # ---- 名字到结构的查表 ----
    fo_old = fo.set_index("record_key").loc[old.record_key]
    map_role, map_any = {r: {} for r in ROLES}, {}
    def add(d, key, smi):
        if key is not None and not pd.isna(smi): d.setdefault(key, []).append(smi)
    for r in ROLES:
        for sept_name, v3_name, smi in zip(old_eff[f"{r}_lipid_name"], fo_old[V3_NAME[r]].values, old_eff[f"{r}_lipid_smiles"]):
            for key in {norm_name(sept_name), norm_name(v3_name)}:
                add(map_role[r], key, smi); add(map_any, key, smi)
    mode = lambda d: {k: pd.Series(v).value_counts().idxmax() for k, v in d.items()}
    map_role = {r: mode(d) for r, d in map_role.items()}; map_any = mode(map_any)
    map_struct = {}
    for _, row in li[li.smiles.notna()].iterrows():
        for sp in [row["name_standard"]] + str(row["spellings_in_papers"]).split(" | "):
            map_struct.setdefault(norm_name(sp), row["smiles"])
    hits = {"same_role_old_rows": 0, "any_role_old_rows": 0, "lipid_structures_csv": 0, "not_found": 0}
    def lookup(role, name):
        k = norm_name(name)
        if k is None: return np.nan
        for tag, d in (("same_role_old_rows", map_role[role]), ("any_role_old_rows", map_any), ("lipid_structures_csv", map_struct)):
            if k in d:
                hits[tag] += 1; return d[k]
        hits["not_found"] += 1; return np.nan

    # ---- 新行：拼成 9 月合并表的格式 ----
    new = fo[~fo.source_dataset.isin(OLD_SOURCES)].reset_index(drop=True)
    sept_spelling = {}
    for col in ["prep_method_std", "device_or_chip_std"]:   # 9 月修复 C 的同一条规则：只归一大小写、空格、商标符号
        vals = old[col].dropna().unique()
        sept_spelling[col] = {re.sub(r"\s+", " ", str(v).replace("™", "").replace("®", "")).strip().lower(): v for v in vals}
    def to_sept(col, v):
        if pd.isna(v): return np.nan
        k = re.sub(r"\s+", " ", str(v).replace("™", "").replace("®", "")).strip().lower()
        return sept_spelling[col].get(k, re.sub(r"\s+", " ", str(v)).strip())
    pay_map = dict(zip(pa.payload_name_in_db.map(norm_name), pa.smiles))
    pay_smiles = new.payload_smiles.where(new.payload_smiles.notna(), new.payload_name.map(norm_name).map(pay_map))
    frr = pd.to_numeric(new.frr_aqueous_to_organic, errors="coerce")
    fok = new.formation_ok.astype("string").str.lower().map({"true": 1.0, "yes": 1.0, "1.0": 1.0, "false": 0.0, "no": 0.0, "0.0": 0.0})
    adapted = pd.DataFrame({
        "source_dataset": new.source_dataset, "source_row_id": new.record_key.str.split("|", n=1).str[1], "formulation_id": new.record_key,
        **{f"{r}_lipid_name": new[V3_NAME[r]] for r in ROLES},
        **{f"{r}_lipid_smiles": [lookup(r, n) for n in new[V3_NAME[r]]] for r in ROLES},
        **{f"{r}_lipid_pct": pd.to_numeric(new[V3_PCT[r]], errors="coerce") for r in ROLES},
        "particle_size_nm": new.size_nm, "pdi": new.pdi, "zeta_potential_mv": new.zeta_mv, "encapsulation_efficiency_pct": new.ee_pct,
        "payload_type": new.payload_type, "payload_smiles": pay_smiles, "formation_ok": fok.astype(float), "paper_doi": new.paper_doi,
        "prep_method_std": [to_sept("prep_method_std", v) for v in new.method],
        "device_or_chip_std": [to_sept("device_or_chip_std", v) for v in new.device_or_chip],
        "flow_ratio_imbalance": np.where(frr > 0, np.maximum(frr, 1 / frr), np.nan),   # 9 月的「不对称度」定义，恒 >= 1
        "total_flow_rate_ml_min_std": pd.to_numeric(new.tfr_ml_min, errors="coerce"),
        "process_temp_c_std": pd.to_numeric(new.process_temp_c, errors="coerce"),
        "measurement_instrument_std": np.nan})   # 新库没有收这一列
    feat_new = featurize(adapted); feat_new["record_key"] = new.record_key.values

    # ---- 旧行：9 月特征矩阵原样（指纹只留前 64 位）----
    keep = [c for c in fm.columns if not ("_fp_" in c and int(c.rsplit("_", 1)[1]) >= KEEP_BITS)]
    feat_old = fm[keep].drop(columns=["ratio_order_was_ambiguous", "composition_pct_was_renormalized", "process_notes"])
    allf = pd.concat([feat_old, feat_new], ignore_index=True)
    for c in ["source_row_id", "formulation_id", "paper_doi", "prep_method_std", "device_or_chip_std", "measurement_instrument_std"]:
        allf[c] = allf[c].astype("string")
    allf["formation_ok"] = pd.to_numeric(allf["formation_ok"], errors="coerce")
    for c in [c for c in allf.columns if c.startswith("payload_type_")]:
        allf[c] = allf[c].fillna(False).astype(bool)
    allf["is_old_row"] = allf.source_dataset.isin(OLD_SOURCES)
    allf["in_modelling_set"] = allf.record_key.isin(ms.record_key)
    allf["doi_norm"] = norm_doi(allf.paper_doi)
    assert len(allf) == len(fo) and allf.record_key.is_unique
    allf.to_parquet(os.path.join(HERE, "features_v3_public.parquet"), index=False)

    nw = allf[~allf.is_old_row]
    summary["lipid_lookup_hits_new_rows"] = hits
    summary["new_rows"] = {"n": int(len(nw)), "n_in_modelling_set": int(nw.in_modelling_set.sum()),
        "status_counts_in_modelling_set": {r: nw[nw.in_modelling_set][f"{r}_lipid_status"].value_counts().to_dict() for r in ROLES},
        "payload_smiles_rows_in_modelling_set": int(nw[nw.in_modelling_set].payload_MolWt.notna().sum()),
        "prep_method_rows_in_modelling_set": int(nw[nw.in_modelling_set].prep_method_std.notna().sum()),
        "prep_method_values_in_modelling_set": nw[nw.in_modelling_set].prep_method_std.value_counts().to_dict(),
        "device_values_in_modelling_set": nw[nw.in_modelling_set].device_or_chip_std.value_counts().to_dict(),
        "process_numeric_rows_in_modelling_set": {c: int(nw[nw.in_modelling_set][c].notna().sum()) for c in ["flow_ratio_imbalance", "total_flow_rate_ml_min_std", "process_temp_c_std"]}}
    od = allf[allf.is_old_row & allf.in_modelling_set]
    summary["old_rows_in_modelling_set_for_contrast"] = {"n": int(len(od)),
        "status_counts": {r: od[f"{r}_lipid_status"].value_counts().to_dict() for r in ROLES},
        "prep_method_rows": int(od.prep_method_std.notna().sum())}
    summary["table"] = {"rows": int(len(allf)), "columns": int(allf.shape[1]), "old_rows": int(allf.is_old_row.sum()),
                        "rows_in_modelling_set": int(allf.in_modelling_set.sum())}
    json.dump(summary, open(os.path.join(HERE, "build_summary.json"), "w"), ensure_ascii=False, indent=2, default=str)
    print(json.dumps({k: summary[k] for k in ["lipid_lookup_hits_new_rows", "new_rows", "old_rows_in_modelling_set_for_contrast", "table"]}, ensure_ascii=False, indent=1, default=str))

if __name__ == "__main__":
    main()
