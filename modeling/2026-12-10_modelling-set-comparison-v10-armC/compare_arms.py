# -*- coding: utf-8 -*-
"""Paired comparison between any two arms, across runs.

The folds are deterministic for a seed (pipeline.grouped_folds shuffles the group list with
that seed and nothing else), and every arm is scored on the whole fold's test rows, so two
runs made with the same seeds are on exactly the same test rows and can be paired row by row.
This script checks that before it computes anything: if the rows do not line up it stops.

  python compare_arms.py --left A --right C
  python compare_arms.py --left B --right C --files predictions.csv,predictions_C.csv

Delta is MAE(left) - MAE(right); positive means the right arm is better. The interval is the
protocol's cluster bootstrap, papers resampled with replacement, 2000 draws (6.2).
"""
import argparse
import json
import os

import numpy as np
import pandas as pd

from run_comparison import cluster_bootstrap_delta, metrics

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = 'hgb__full'


def load(files):
    frames = []
    for f in files:
        path = f if os.path.isabs(f) else os.path.join(HERE, f)
        frames.append(pd.read_csv(path, encoding='utf-8-sig'))
    return pd.concat(frames, ignore_index=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--left', default='A')
    ap.add_argument('--right', default='C')
    ap.add_argument('--predictor', default=MAIN)
    ap.add_argument('--files', default='predictions.csv,predictions_C.csv')
    ap.add_argument('--out', default='')
    args = ap.parse_args()

    pred = load(args.files.split(','))
    out = {'left': args.left, 'right': args.right, 'predictor': args.predictor,
           'per_seed_metrics': [], 'delta': []}
    for seed in sorted(pred.seed.unique()):
        sub = pred[(pred.seed == seed) & (pred.predictor == args.predictor)]
        a = sub[sub.arm == args.left].sort_values('row')
        b = sub[sub.arm == args.right].sort_values('row')
        if len(a) == 0 or len(b) == 0:
            raise SystemExit('seed %s is missing one of the arms' % seed)
        if not (a.row.values == b.row.values).all():
            raise SystemExit('seed %s: the two arms are not on the same test rows, cannot pair'
                             % seed)
        if not np.allclose(a.y.values, b.y.values):
            raise SystemExit('seed %s: the target values differ between the two files' % seed)
        for view, keep in (('V1', (a.view == 'V1').values), ('V2', (a.view == 'V2').values),
                           ('V3', np.ones(len(a), dtype=bool))):
            if keep.sum() < 5:
                continue
            for arm, frame in ((args.left, a), (args.right, b)):
                m = metrics(frame.y.values[keep], frame.pred.values[keep])
                m.update({'seed': int(seed), 'arm': arm, 'view': view})
                out['per_seed_metrics'].append(m)
            d = cluster_bootstrap_delta(a.y.values[keep], a.pred.values[keep], b.pred.values[keep],
                                        a.group.values[keep], seed=int(seed))
            d.update({'seed': int(seed), 'view': view,
                      'comparison': 'MAE(%s) - MAE(%s)' % (args.left, args.right)})
            out['delta'].append(d)

    per = pd.DataFrame(out['per_seed_metrics'])
    dd = pd.DataFrame(out['delta'])
    print('MAE_log，五个种子的均值 ± 标准差')
    print(per.groupby(['view', 'arm']).MAE_log.agg(['mean', 'std', 'min', 'max']).round(4).to_string())
    print('\n配对差值 MAE(%s) − MAE(%s)，大于 0 表示 %s 更好'
          % (args.left, args.right, args.right))
    for v in ['V1', 'V2', 'V3']:
        s = dd[dd.view == v]
        if s.empty:
            continue
        print('%s  Δ均值 %+.4f  区间排除 0 的种子 %d/5  方向一致 %s'
              % (v, s.delta.mean(), int(s.excludes_zero.sum()),
                 'yes' if (s.delta > 0).all() or (s.delta < 0).all() else 'no'))
        print(s[['seed', 'delta', 'ci_low', 'ci_high', 'excludes_zero']].to_string(index=False))
    path = args.out or os.path.join(HERE, 'compare_%s_vs_%s.json' % (args.left, args.right))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=float)
    print('\nwritten', path)


if __name__ == '__main__':
    main()
