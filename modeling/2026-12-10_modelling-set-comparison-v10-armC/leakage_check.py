# -*- coding: utf-8 -*-
"""Leakage check required by protocol 5.2: for every feature that goes into the models,
measure how well it alone identifies the data source.

Two numbers per feature, both computed on the size-task rows:
  mutual_info    mutual information with `source_dataset` (nats)
  arm_bal_acc    balanced accuracy of a depth-2 tree, using that one feature, at telling
                 arm A's three original sources from the rest, scored out of fold with the
                 same grouped 5-fold by paper that the comparison uses

The protocol says a single feature that recovers the source with high accuracy counts as a
source proxy and is removed. The threshold is set here, before any model is run, at
**arm_bal_acc >= 0.98**: that catches identifier-like columns while leaving features that
merely correlate with the source. Anything between 0.90 and 0.98 is reported and kept, with
its number printed, so a reader can see how close it came.

  python leakage_check.py
"""
import json
import os

import numpy as np
import pandas as pd
from sklearn.feature_selection import mutual_info_classif
from sklearn.metrics import balanced_accuracy_score
from sklearn.tree import DecisionTreeClassifier

import pipeline as P

HERE = os.path.dirname(os.path.abspath(__file__))
REMOVE_AT = 0.98
REPORT_AT = 0.90


def main():
    frame, Xdf, blocks, report, _ = P.build(verbose=False)
    X = Xdf.to_numpy(dtype=float)
    groups = frame.group.to_numpy()
    is_original = frame.view_V1.to_numpy(dtype=int)     # arm A's three sources against the rest
    src = pd.factorize(frame.source_dataset)[0]

    filled = np.where(np.isfinite(X), X, np.nan)
    med = np.nanmedian(filled, axis=0)
    med = np.where(np.isfinite(med), med, 0.0)
    Xf = np.where(np.isfinite(X), X, med)
    miss = (~np.isfinite(X)).astype(float)

    mi = mutual_info_classif(np.hstack([Xf, miss]), src, random_state=0)
    folds = P.grouped_folds(groups, 5, seed=0)

    rows = []
    for j, col in enumerate(Xdf.columns):
        # the value and whether it is missing are both available to a model, so both are tested
        for variant, vec in (('value', Xf[:, j]), ('is_missing', miss[:, j])):
            if np.nanstd(vec) == 0:
                continue
            pred = np.zeros(len(vec), dtype=int)
            for tr, te in folds:
                clf = DecisionTreeClassifier(max_depth=2, random_state=0).fit(
                    vec[tr].reshape(-1, 1), is_original[tr])
                pred[te] = clf.predict(vec[te].reshape(-1, 1))
            rows.append({'feature': col, 'variant': variant,
                         'block': next(b for b, cs in blocks.items() if col in cs),
                         'mutual_info_with_source': float(mi[j if variant == 'value' else j + X.shape[1]]),
                         'arm_bal_acc': float(balanced_accuracy_score(is_original, pred)),
                         'missing_share': float(miss[:, j].mean())})
    t = pd.DataFrame(rows).sort_values('arm_bal_acc', ascending=False)
    t.to_csv(os.path.join(HERE, 'leakage_check.csv'), index=False, encoding='utf-8-sig')

    removed = sorted(set(t[t.arm_bal_acc >= REMOVE_AT].feature))
    watch = t[(t.arm_bal_acc >= REPORT_AT) & (t.arm_bal_acc < REMOVE_AT)]
    out = {'threshold_remove': REMOVE_AT, 'threshold_report': REPORT_AT,
           'removed_features': removed,
           'watch_list': json.loads(watch.to_json(orient='records')),
           'top_20': json.loads(t.head(20).to_json(orient='records'))}
    with open(os.path.join(HERE, 'leakage_check.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(t.head(18).to_string(index=False))
    print('\nremoved at >= %.2f: %s' % (REMOVE_AT, removed or 'none'))
    print('kept but close (>= %.2f): %d entries' % (REPORT_AT, len(watch)))


if __name__ == '__main__':
    main()
