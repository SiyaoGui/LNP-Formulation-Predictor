# -*- coding: utf-8 -*-
"""Run the modelling-set comparison exactly as docs/modelling-set-comparison-protocol.md
(frozen 2026-11-26, commit 03756ab) specifies.

  python run_comparison.py --arms A,B --seeds 0,1,2,3,4

What it does, per protocol:
  3.1  the folds are cut once on the whole set; every arm is tested on the same test rows
  3.3  grouped 5-fold by normalised DOI, five seeds
  4.1  baselines B0 (constant) and B1c (nearest neighbour on the four molar slots)
  4.2  diagnostics B2 (no molecular features) and B3 (only molecular features)
  4.3  HistGradientBoosting and Ridge, nested grouped 3-fold tuning inside each training fold,
       fixed grids, each arm tuned on its own
  6.x  MAE_log and the rest, paired ΔMAE_log with a cluster bootstrap by paper

Writes predictions.csv, metrics.json and config_used.yaml next to this file.
"""
import argparse
import json
import os
import time

import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

import pipeline as P

HERE = os.path.dirname(os.path.abspath(__file__))

HGB_GRID = [{'max_depth': d, 'learning_rate': lr, 'max_iter': it, 'min_samples_leaf': leaf}
            for d in (2, 3) for lr in (0.03, 0.1) for it in (200, 500) for leaf in (2, 5)]
RIDGE_GRID = [{'alpha': a} for a in (0.01, 0.1, 1, 10, 100, 1000)]
FEATURE_SETS = {'full': ('composition', 'lipid_structure', 'payload_structure', 'process'),
                'B2_no_molecular': ('composition', 'process'),
                'B3_only_molecular': ('lipid_structure', 'payload_structure'),
                # Added 2026-11-26 after leakage_check.py and before any result was read.
                # The leakage check put `method_missing` at 0.955 balanced accuracy for telling
                # arm A's sources from the rest, just under the 0.98 removal line that was set
                # before the check ran. The feature therefore stays, per the pre-set rule, but
                # this fourth set drops the whole process block so a reader can see whether any
                # difference between the arms survives without it. It is a diagnostic only and
                # changes nothing in the protocol's judgement rule, which still reads hgb__full.
                'B4_no_process': ('composition', 'lipid_structure', 'payload_structure')}
LEARNING_CURVE_FRACTIONS = (0.2, 0.4, 0.6, 0.8, 1.0)


def make_model(name, params, seed):
    if name == 'hgb':
        return HistGradientBoostingRegressor(random_state=seed, early_stopping=False, **params)
    return Ridge(**params)


def fit_predict(name, params, Xtr, ytr, Xte, seed):
    """Ridge needs the protocol's missing-value handling; the tree takes NaN natively (7.3)."""
    if name == 'ridge':
        med = np.nanmedian(Xtr, axis=0)
        med = np.where(np.isfinite(med), med, 0.0)
        miss_tr = (~np.isfinite(Xtr)).astype(float)
        miss_te = (~np.isfinite(Xte)).astype(float)
        keep = miss_tr.std(axis=0) > 0          # only columns that actually have gaps
        a = np.where(np.isfinite(Xtr), Xtr, med)
        b = np.where(np.isfinite(Xte), Xte, med)
        a = np.hstack([a, miss_tr[:, keep]])
        b = np.hstack([b, miss_te[:, keep]])
        sc = StandardScaler().fit(a)
        a, b = sc.transform(a), sc.transform(b)
        model = make_model(name, params, seed).fit(a, ytr)
        return model.predict(b)
    model = make_model(name, params, seed).fit(Xtr, ytr)
    return model.predict(Xte)


def tune(name, grid, X, y, groups, seed):
    """Nested grouped 3-fold inside the training rows only (protocol 4.3)."""
    if len(grid) == 1:
        return grid[0]
    folds = P.grouped_folds(groups, n_splits=3, seed=seed)
    best, best_mae = grid[0], np.inf
    for params in grid:
        err = []
        for tr, te in folds:
            if len(tr) < 10 or len(te) == 0:
                continue
            pred = fit_predict(name, params, X[tr], y[tr], X[te], seed)
            err.append(np.abs(pred - y[te]))
        if not err:
            continue
        mae = float(np.mean(np.concatenate(err)))
        if mae < best_mae:
            best, best_mae = params, mae
    return best


def baseline_b1c(Xtr_pct, ytr, Xte_pct):
    """Nearest neighbour on the four molar slots, Euclidean, gaps filled with the training
    median, ties all taken and the median of their targets used (protocol 4.1)."""
    med = np.nanmedian(Xtr_pct, axis=0)
    med = np.where(np.isfinite(med), med, 0.0)
    a = np.where(np.isfinite(Xtr_pct), Xtr_pct, med)
    b = np.where(np.isfinite(Xte_pct), Xte_pct, med)
    out = np.empty(len(b))
    for i, row in enumerate(b):
        dist = np.sqrt(((a - row) ** 2).sum(axis=1))
        hit = np.where(dist <= dist.min() + 1e-12)[0]
        out[i] = float(np.median(ytr[hit]))
    return out


def one_fold(arm, seed, fold_id, tr_all, te, X, y, groups, arm_mask, blocks, pct_cols, lc_params):
    """Everything predicted for one (arm, seed, fold). Test rows are shared by all arms."""
    tr = tr_all[arm_mask[tr_all]]
    res = {'arm': arm, 'seed': seed, 'fold': fold_id, 'n_train': int(len(tr)), 'n_test': int(len(te)),
           'rows': te, 'pred': {}, 'params': {}}
    if len(tr) < 20:
        return res
    gtr = groups[tr]
    res['pred']['B0_constant'] = np.full(len(te), float(np.mean(y[tr])))
    res['pred']['B1c_nearest_composition'] = baseline_b1c(X[np.ix_(tr, pct_cols)], y[tr],
                                                          X[np.ix_(te, pct_cols)])
    for fs_name, block_names in FEATURE_SETS.items():
        cols = np.concatenate([blocks[b] for b in block_names])
        for model_name, grid in (('hgb', HGB_GRID), ('ridge', RIDGE_GRID)):
            key = '%s__%s' % (model_name, fs_name)
            params = tune(model_name, grid, X[np.ix_(tr, cols)], y[tr], gtr, seed)
            res['params'][key] = params
            res['pred'][key] = fit_predict(model_name, params, X[np.ix_(tr, cols)], y[tr],
                                           X[np.ix_(te, cols)], seed)
            if lc_params and key == 'hgb__full':
                # learning curve by number of papers (protocol 7, item 2); the tuned
                # parameters of the full training fold are reused, so the curve shows the
                # effect of data volume and not of a different tuning each time
                uniq = pd.unique(gtr)
                rng = np.random.default_rng(seed * 1000 + fold_id)
                order = rng.permutation(uniq)
                for frac in LEARNING_CURVE_FRACTIONS:
                    k = max(2, int(round(frac * len(uniq))))
                    sub = tr[pd.Series(gtr).isin(set(order[:k])).values]
                    if len(sub) < 20:
                        continue
                    res['pred']['lc_%02d' % round(frac * 100)] = fit_predict(
                        model_name, params, X[np.ix_(sub, cols)], y[sub], X[np.ix_(te, cols)], seed)
                    res.setdefault('lc_papers', {})['lc_%02d' % round(frac * 100)] = int(k)
    return res


def metrics(y_true, y_pred, log_scale=True):
    """`log_scale` says whether the target is log10. The nm-space numbers only make sense
    then, so for PDI and encapsulation they are left out instead of being computed on a
    quantity that was never logged."""
    err = y_pred - y_true
    out = {
        'n': int(len(y_true)),
        'MAE': float(np.mean(np.abs(err))),
        'RMSE': float(np.sqrt(np.mean(err ** 2))),
        'median_abs_error': float(np.median(np.abs(err))),
        'R2_pooled': float(1 - np.sum(err ** 2) / np.sum((y_true - y_true.mean()) ** 2))
        if len(y_true) > 1 and np.var(y_true) > 0 else float('nan'),
    }
    if log_scale:
        out.update({
            'MAE_log': out['MAE'],
            'RMSE_log': out['RMSE'],
            'median_fold_error': float(10 ** np.median(np.abs(err))),
            'MAE_nm': float(np.mean(np.abs(10 ** y_pred - 10 ** y_true))),
            'RMSE_nm': float(np.sqrt(np.mean((10 ** y_pred - 10 ** y_true) ** 2))),
        })
    out['spearman'] = float(spearmanr(y_true, y_pred).correlation) if len(y_true) > 2 else float('nan')
    return out


def cluster_bootstrap_delta(y_true, pred_a, pred_b, groups, n=2000, seed=0):
    """95% CI of MAE(a) - MAE(b), papers resampled with replacement (protocol 6.2).
    Positive means b is better."""
    rng = np.random.default_rng(seed)
    uniq, inv = np.unique(groups, return_inverse=True)
    idx_by_group = [np.where(inv == i)[0] for i in range(len(uniq))]
    ea, eb = np.abs(pred_a - y_true), np.abs(pred_b - y_true)
    draws = np.empty(n)
    for i in range(n):
        pick = rng.integers(0, len(uniq), len(uniq))
        rows = np.concatenate([idx_by_group[j] for j in pick])
        draws[i] = ea[rows].mean() - eb[rows].mean()
    return {'delta': float(ea.mean() - eb.mean()),
            'ci_low': float(np.percentile(draws, 2.5)),
            'ci_high': float(np.percentile(draws, 97.5)),
            'excludes_zero': bool(np.percentile(draws, 2.5) > 0 or np.percentile(draws, 97.5) < 0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--arms', default='A,B')
    ap.add_argument('--seeds', default='0,1,2,3,4')
    ap.add_argument('--jobs', type=int, default=8)
    ap.add_argument('--learning-curve', action='store_true', default=True)
    # protocol 8: S-a drops the needs_review rows, S-b drops khodadadi2025. Both must be run.
    # Added after the main run; with the default empty value the behaviour is unchanged.
    ap.add_argument('--exclude', default='', choices=['', 'needs_review', 'khodadadi'])
    ap.add_argument('--tag', default='')
    # protocol 2.2: pdi and ee are secondary targets, internal use only, and take no
    # part in the pass/fail decision of 6.3.
    ap.add_argument('--target', default='size', choices=['size', 'pdi', 'ee'])
    args = ap.parse_args()
    arms = args.arms.split(',')
    seeds = [int(s) for s in args.seeds.split(',')]

    t0 = time.time()
    frame, Xdf, blocks_named, report, hashes = P.build(verbose=False, target=args.target)
    log_scale = P.TARGETS[args.target]['log']
    if args.exclude:
        drop = (frame.needs_review == 'yes') if args.exclude == 'needs_review' \
            else (frame.source_dataset == 'khodadadi2025')
        report['sensitivity_exclude'] = args.exclude
        report['rows_excluded'] = int(drop.sum())
        frame = frame[~drop].reset_index(drop=True)
        Xdf = Xdf[~drop.values].reset_index(drop=True)
        report['rows_in_size_task'] = int(len(frame))
        report['arm_rows'] = {a: int(frame['arm_' + a].sum()) for a in ('A', 'B', 'C')}
        report['groups'] = int(frame.group.nunique())
        print('sensitivity %s: dropped %d rows, %d left' % (args.exclude, int(drop.sum()), len(frame)))
    X = Xdf.to_numpy(dtype=float)
    y = frame.y.to_numpy(dtype=float)
    groups = frame.group.to_numpy()
    cols = {c: i for i, c in enumerate(Xdf.columns)}
    blocks = {k: np.array([cols[c] for c in v], dtype=int) for k, v in blocks_named.items()}
    pct_cols = np.array([cols['pct_%s' % s] for s in P.SLOTS], dtype=int)
    arm_mask = {a: frame['arm_' + a].to_numpy(dtype=bool) for a in arms}
    print('rows %d | features %d | groups %d | arms %s'
          % (len(frame), X.shape[1], len(set(groups)), {a: int(arm_mask[a].sum()) for a in arms}))

    tag = ('_' + args.tag) if args.tag else ''
    jobs = []
    for seed in seeds:
        for fold_id, (tr, te) in enumerate(P.grouped_folds(groups, 5, seed)):
            for arm in arms:
                jobs.append((arm, seed, fold_id, tr, te))
    print('%d fold jobs' % len(jobs))
    os.environ.setdefault('OMP_NUM_THREADS', '2')
    out = Parallel(n_jobs=args.jobs, verbose=5)(
        delayed(one_fold)(arm, seed, fold_id, tr, te, X, y, groups, arm_mask[arm], blocks,
                          pct_cols, args.learning_curve)
        for arm, seed, fold_id, tr, te in jobs)

    rows = []
    params_log = []
    for r in out:
        for key, pred in r['pred'].items():
            rows.append(pd.DataFrame({'arm': r['arm'], 'seed': r['seed'], 'fold': r['fold'],
                                      'predictor': key, 'row': r['rows'], 'pred': pred}))
        params_log.append({'arm': r['arm'], 'seed': r['seed'], 'fold': r['fold'],
                           'n_train': r['n_train'], 'params': r['params'],
                           'lc_papers': r.get('lc_papers', {})})
    pred = pd.concat(rows, ignore_index=True)
    pred['record_key'] = frame.record_key.values[pred.row]
    pred['group'] = frame.group.values[pred.row]
    pred['y'] = y[pred.row]
    pred['view'] = np.where(frame.view_V1.values[pred.row], 'V1', 'V2')
    pred.to_csv(os.path.join(HERE, 'predictions%s.csv' % tag), index=False, encoding='utf-8-sig')
    print('predictions written, %d rows, %.1f min' % (len(pred), (time.time() - t0) / 60))

    # ---------- metrics ----------
    views = {'V1': lambda f: f.view == 'V1', 'V2': lambda f: f.view == 'V2',
             'V3': lambda f: pd.Series(True, index=f.index)}
    res = {'per_seed': [], 'summary': {}, 'delta_vs_baseline': [], 'delta_between_arms': [],
           'learning_curve': [], 'data_report': report, 'sha256': hashes,
           'params_by_fold': params_log,
           'fold_sizes': [{'arm': p['arm'], 'seed': p['seed'], 'fold': p['fold'],
                           'n_train': p['n_train']} for p in params_log]}
    main_key = 'hgb__full'
    for seed in seeds:
        for arm in arms:
            sub = pred[(pred.seed == seed) & (pred.arm == arm)]
            for predictor in sorted(sub.predictor.unique()):
                p = sub[sub.predictor == predictor]
                for vname, vf in views.items():
                    q = p[vf(p)]
                    if len(q) < 5:
                        continue
                    m = metrics(q.y.values, q.pred.values, log_scale)
                    m.update({'seed': seed, 'arm': arm, 'predictor': predictor, 'view': vname})
                    res['per_seed'].append(m)
            for predictor in ('B0_constant', 'B1c_nearest_composition', 'ridge__full',
                              'hgb__B2_no_molecular', 'hgb__B3_only_molecular', 'hgb__B4_no_process'):
                for vname, vf in views.items():
                    a = sub[(sub.predictor == predictor)].sort_values('row')
                    b = sub[(sub.predictor == main_key)].sort_values('row')
                    if len(a) != len(b) or len(a) == 0:
                        continue
                    keep = vf(a).values
                    if keep.sum() < 5:
                        continue
                    d = cluster_bootstrap_delta(a.y.values[keep], a.pred.values[keep],
                                                b.pred.values[keep], a.group.values[keep], seed=seed)
                    d.update({'seed': seed, 'arm': arm, 'view': vname,
                              'baseline': predictor, 'model': main_key})
                    res['delta_vs_baseline'].append(d)
    # arm against arm, same rows, paired (protocol 6.3)
    if 'A' in arms and 'B' in arms:
        for seed in seeds:
            a = pred[(pred.seed == seed) & (pred.arm == 'A') & (pred.predictor == main_key)].sort_values('row')
            b = pred[(pred.seed == seed) & (pred.arm == 'B') & (pred.predictor == main_key)].sort_values('row')
            assert (a.row.values == b.row.values).all(), 'arms are not on the same test rows'
            for vname, vf in views.items():
                keep = vf(a).values
                if keep.sum() < 5:
                    continue
                d = cluster_bootstrap_delta(a.y.values[keep], a.pred.values[keep],
                                            b.pred.values[keep], a.group.values[keep], seed=seed)
                d.update({'seed': seed, 'view': vname, 'comparison': 'MAE(A) - MAE(B)'})
                res['delta_between_arms'].append(d)
    # learning curve
    for seed in seeds:
        for arm in arms:
            for frac in LEARNING_CURVE_FRACTIONS:
                key = 'lc_%02d' % round(frac * 100)
                q = pred[(pred.seed == seed) & (pred.arm == arm) & (pred.predictor == key)]
                if len(q) < 5:
                    continue
                m = metrics(q.y.values, q.pred.values, log_scale)
                m.update({'seed': seed, 'arm': arm, 'fraction': frac})
                res['learning_curve'].append(m)

    per_seed = pd.DataFrame(res['per_seed'])
    summary = (per_seed.groupby(['arm', 'predictor', 'view'])
               .agg(MAE_mean=('MAE', 'mean'), MAE_sd=('MAE', 'std'),
                    MAE_min=('MAE', 'min'), MAE_max=('MAE', 'max'),
                    R2_pooled_mean=('R2_pooled', 'mean'), n=('n', 'first')).reset_index())
    if log_scale:   # keep the column names the size run already wrote
        summary = summary.rename(columns={'MAE_mean': 'MAE_log_mean', 'MAE_sd': 'MAE_log_sd',
                                          'MAE_min': 'MAE_log_min', 'MAE_max': 'MAE_log_max'})
    res['summary'] = json.loads(summary.to_json(orient='records'))
    with open(os.path.join(HERE, 'metrics%s.json' % tag), 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=1, default=float)
    summary.to_csv(os.path.join(HERE, 'summary_table%s.csv' % tag), index=False, encoding='utf-8-sig')
    print('目标 %s，单位 %s' % (args.target, P.TARGETS[args.target]['unit']))
    print(summary[summary.view == 'V3'].to_string(index=False))
    print('total %.1f min' % ((time.time() - t0) / 60))


if __name__ == '__main__':
    main()
