# -*- coding: utf-8 -*-
"""第六轮的臂 A、臂 B 对本轮的臂 C 做配对比较。

能这么配的前提是折一致：本轮已逐对核过，14,255 个 (record_key, seed) 对里 0 对不同。

**不能直接用 compare_arms.py**：它的默认用法是两个文件各出一个臂，
而第六轮的 predictions.csv 里本来就有臂 C，和本轮的臂 C 拼起来会重复。
这里显式地从第六轮只取 A、B，从本轮只取 C。

delta = MAE(left) - MAE(right)，正数表示右边那个臂更好。
区间按协议 6.2：按论文重抽样 2000 次，取 2.5% 与 97.5% 分位。
"""
import json, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_comparison import cluster_bootstrap_delta

HERE = os.path.dirname(os.path.abspath(__file__))
R6 = os.path.join(HERE, '..', '2026-12-08_modelling-set-comparison-v9', 'predictions.csv')
R7 = os.path.join(HERE, 'predictions.csv')
MAIN = 'hgb__full'
VIEW = 'V3'   # V3 = 全部测试行；predictions 里只有 V1/V2 两列标记，V3 是两者之和

a6 = pd.read_csv(R6, encoding='utf-8-sig')
c7 = pd.read_csv(R7, encoding='utf-8-sig')
out = {}
for left in ('A', 'B'):
    L = a6[(a6.arm == left) & (a6.predictor == MAIN)]
    R = c7[(c7.arm == 'C') & (c7.predictor == MAIN)]
    per_seed, deltas = [], []
    for s in sorted(set(L.seed) & set(R.seed)):
        l = L[L.seed == s].sort_values('row').reset_index(drop=True)
        r = R[R.seed == s].sort_values('row').reset_index(drop=True)
        assert len(l) == len(r) and (l.row.values == r.row.values).all(), '测试行对不上 seed %s' % s
        assert (l.y.values == r.y.values).all(), '真值对不上 seed %s' % s
        ci = cluster_bootstrap_delta(l.y.values, l.pred.values, r.pred.values,
                                     l.group.values, n=2000, seed=s)
        per_seed.append({'seed': int(s), **ci})
        deltas.append(ci['delta'])
    n_excl = sum(1 for p in per_seed if p['excludes_zero'])
    out['%s_vs_C' % left] = {'predictor': MAIN, 'view': VIEW, 'left': left, 'right': 'C',
                             'note': 'delta = MAE(left) - MAE(C)，正数表示臂 C 更好',
                             'mean_delta': float(np.mean(deltas)),
                             'seeds_excluding_zero': n_excl, 'per_seed': per_seed}
    print('臂 %s 减 臂 C：平均 %+.4f，%d/5 个种子区间排除 0' % (left, np.mean(deltas), n_excl))
    for p in per_seed:
        print('   seed %d  %+.4f  CI [%+.4f, %+.4f]%s'
              % (p['seed'], p['delta'], p['ci_low'], p['ci_high'], '  排除0' if p['excludes_zero'] else ''))
json.dump(out, open(os.path.join(HERE, 'compare_vs_round6_arms.json'), 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('写入 compare_vs_round6_arms.json')
