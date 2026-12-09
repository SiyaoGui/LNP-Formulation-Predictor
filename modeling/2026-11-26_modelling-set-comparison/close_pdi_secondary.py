# -*- coding: utf-8 -*-
"""第四轮 PDI 次要目标的区间检验，补上 compare_arms.py 做不了的那一半。

和 close_ee_secondary.py 是同一件事，只换目标变量：
compare_arms.py 在固定预测器下比两个臂（换数据集），这里在固定臂下比两个预测器。

  Q1  完整模型打得过常数基线吗            hgb__full              vs B0_constant
  Q2  只用分子特征打得过常数基线吗        hgb__B3_only_molecular vs B0_constant
  Q3  分子特征对完整模型有增量吗          hgb__full              vs hgb__B2_no_molecular
  Q4  打得过相似性基线吗                  hgb__full              vs B1c_nearest_composition

口径照协议 6.2：按论文重抽样的 cluster bootstrap，2000 次，5 个种子各算一次，
报「区间排除 0 的种子数」和「方向是否一致」。单个种子的区间不算数，
5 个种子里只有 5/5 排除 0 且方向一致才判为有差异。和包封率那一轮同一条线。

Δ = MAE(left) − MAE(right)，为正表示 right 更好。
**PDI 不取对数，单位就是 PDI 本身**，量级 0.08 左右，所以打印保留 5 位小数
（包封率那一轮是百分点、3 位小数，直接照抄格式会把差异显示成一串 0.000）。

    python close_pdi_secondary.py
"""
import json
import os

import numpy as np
import pandas as pd

from run_comparison import cluster_bootstrap_delta

HERE = os.path.dirname(os.path.abspath(__file__))

QUESTIONS = [
    ("Q1 完整模型 vs 常数基线", "hgb__full", "B0_constant"),
    ("Q2 只用分子特征 vs 常数基线", "hgb__B3_only_molecular", "B0_constant"),
    ("Q3 完整模型 vs 去掉分子特征", "hgb__full", "hgb__B2_no_molecular"),
    ("Q4 完整模型 vs 相似性基线", "hgb__full", "B1c_nearest_composition"),
]


def main():
    pred = pd.read_csv(os.path.join(HERE, "predictions_pdi.csv"), encoding="utf-8-sig")
    out = {"unit": "PDI", "n_boot": 2000, "results": []}

    print("第四轮 PDI 次要目标：臂内预测器的配对区间检验")
    print("Δ = MAE(left) − MAE(right)，为正表示 right 更好。单位 PDI，不取对数。")
    print("判定线：5 个种子全部排除 0 且方向一致，才算有差异。\n")

    for arm in sorted(pred["arm"].unique()):
        print("=" * 82)
        print("臂 %s" % arm)
        for label, left, right in QUESTIONS:
            rows = []
            for seed in sorted(pred["seed"].unique()):
                sub = pred[(pred.seed == seed) & (pred.arm == arm)]
                a = sub[sub.predictor == left].sort_values("row")
                b = sub[sub.predictor == right].sort_values("row")
                if len(a) == 0 or len(b) == 0:
                    continue
                if not (a.row.values == b.row.values).all():
                    raise SystemExit("臂 %s 种子 %s：两个预测器不在同一批测试行上，配不了对"
                                     % (arm, seed))
                if not np.allclose(a.y.values, b.y.values):
                    raise SystemExit("臂 %s 种子 %s：目标值对不上" % (arm, seed))
                for view, keep in (("V1", (a.view == "V1").values),
                                   ("V2", (a.view == "V2").values),
                                   ("V3", np.ones(len(a), dtype=bool))):
                    if keep.sum() < 5:
                        continue
                    d = cluster_bootstrap_delta(
                        a.y.values[keep], a.pred.values[keep], b.pred.values[keep],
                        a.group.values[keep], seed=int(seed))
                    d.update({"seed": int(seed), "view": view, "arm": arm,
                              "question": label, "left": left, "right": right,
                              "n_rows": int(keep.sum()),
                              "n_papers": int(len(np.unique(a.group.values[keep])))})
                    rows.append(d)
            if not rows:
                continue
            df = pd.DataFrame(rows)
            out["results"].extend(rows)
            print("\n  %s" % label)
            for view in ("V1", "V2", "V3"):
                s = df[df.view == view]
                if s.empty:
                    continue
                same_dir = bool((s.delta > 0).all() or (s.delta < 0).all())
                k = int(s.excludes_zero.sum())
                verdict = "有差异" if (k == len(s) and same_dir) else "判不了"
                print("    %-3s  n=%4d 行 / %2d 篇   Δ均值 %+9.5f   "
                      "区间排除0 %d/%d   方向一致 %-3s   %s"
                      % (view, s.n_rows.iloc[0], s.n_papers.iloc[0], s.delta.mean(),
                         k, len(s), "是" if same_dir else "否", verdict))
                print("         每个种子： " + "  ".join(
                    "%+.5f[%+.5f,%+.5f]%s" % (r.delta, r.ci_low, r.ci_high,
                                              "*" if r.excludes_zero else "")
                    for r in s.itertuples()))

    path = os.path.join(HERE, "close_pdi_secondary.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=float)
    print("\n带星号的是该种子区间排除 0。写出 %s" % path)


if __name__ == "__main__":
    main()
