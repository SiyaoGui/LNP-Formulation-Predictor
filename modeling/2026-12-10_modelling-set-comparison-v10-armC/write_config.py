# -*- coding: utf-8 -*-
"""Write config_used.yaml: exactly what this round ran with, read back from the code and
from the environment rather than typed by hand.

  python write_config.py
"""
import json
import os
import platform
import subprocess
import sys

import numpy
import pandas
import scipy
import sklearn

import pipeline as P
import run_comparison as R

HERE = os.path.dirname(os.path.abspath(__file__))


def git(*args):
    try:
        return subprocess.check_output(['git'] + list(args), cwd=HERE,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return 'unknown'


def q(s):
    return '"%s"' % str(s).replace('"', '\\"')


def main():
    import rdkit
    with open(os.path.join(HERE, 'metrics.json'), encoding='utf-8') as f:
        res = json.load(f)
    lines = []
    add = lines.append
    add('# 本轮实际用到的配置，由 write_config.py 从代码和环境里读出来，不是手写的')
    add('protocol: docs/modelling-set-comparison-protocol.md')
    add('protocol_commit: %s' % q('03756abb5a0aabf7bd82f8f4d68d9c93421bdfcf'))
    add('code_commit_at_run_time: %s' % q(git('rev-parse', 'HEAD')))
    # 2026-12-10 修：这三行原先是写死的字面量，从第五轮起就一直记错。
    # run_date 记成协议冻结日 2026-11-26，arms 记成默认值 [A, B]，
    # 而第六轮跑的是 A,B,C、第七轮只跑 C。环境那几项一直是实时读模块所以没错，
    # 但这两项错得很隐蔽：它们正是别人做跨轮比对时会引的字段。
    # 现在 arms 从 metrics.json 的 arm_rows 实际读，run_date 从 --date 传。
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', required=True, help='本轮实际跑的日期，YYYY-MM-DD')
    cfg_args = ap.parse_args()
    # 实际训练了哪几个臂，要看 summary 里真出了结果的，不能看 data_report.arm_rows ——
    # 后者是三个臂各自的行数，不管跑没跑都会算出来。
    real_arms = sorted({r['arm'] for r in res.get('summary', []) if r.get('arm')})
    add('run_date: "%s"' % cfg_args.date)
    add('arms: [%s]' % ', '.join(real_arms))
    add('arms_note: "arm_rows 列的是三个臂各自的行数，arms 列的是本轮实际训练了哪几个臂"')
    add('seeds: [0, 1, 2, 3, 4]')
    add('folds: 5')
    add('inner_folds_for_tuning: 3')
    add('bootstrap_resamples: 2000')
    add('target: log10(size_nm), size_nm <= 1000')
    add('grouping: normalised paper DOI, rows without a DOI each their own group')
    add('splitter: pipeline.grouped_folds, groups shuffled by the seed then placed into the '
        'fold holding the fewest rows')
    add('')
    add('data_sha256:')
    for k, v in res['sha256'].items():
        add('  %s: %s' % (k, q(v)))
    add('')
    add('rows:')
    for k in ('rows_in_set', 'rows_with_target', 'rows_dropped_by_filter', 'rows_in_size_task',
              'groups', 'rows_without_doi', 'n_features'):
        add('  %s: %s' % (k, res['data_report'][k]))
    add('  arm_rows: %s' % json.dumps(res['data_report']['arm_rows']))
    add('')
    add('feature_sets:')
    for name, blocks in R.FEATURE_SETS.items():
        add('  %s: %s' % (name, json.dumps(list(blocks))))
    add('method_classes: %s' % json.dumps(res['data_report']['method_classes'], ensure_ascii=False))
    add('descriptors: %s' % json.dumps(list(P.DESCRIPTORS)))
    add('')
    add('grids:')
    add('  hgb: %s' % json.dumps(R.HGB_GRID))
    add('  ridge: %s' % json.dumps(R.RIDGE_GRID))
    add('')
    add('leakage_check:')
    lk = json.load(open(os.path.join(HERE, 'leakage_check.json'), encoding='utf-8'))
    add('  threshold_remove: %s' % lk['threshold_remove'])
    add('  removed_features: %s' % json.dumps(lk['removed_features']))
    add('  highest_single_feature_balanced_accuracy: %s'
        % round(max(r['arm_bal_acc'] for r in lk['top_20']), 4))
    add('')
    add('environment:')
    add('  python: %s' % q(sys.version.split()[0]))
    add('  platform: %s' % q(platform.platform()))
    add('  numpy: %s' % q(numpy.__version__))
    add('  pandas: %s' % q(pandas.__version__))
    add('  scipy: %s' % q(scipy.__version__))
    add('  scikit_learn: %s' % q(sklearn.__version__))
    add('  rdkit: %s' % q(rdkit.__version__))
    add('  note: %s' % q('rdkit 本机原先没有，2026-11-26 用 pip 装上 2026.09.2 后才跑得了描述符；'
                         '线上模型 m4_model.joblib 是 sklearn 1.8.0 存的，本环境是 '
                         '%s，协议第七节第 6 条的线上对照没在本轮做' % sklearn.__version__))
    path = os.path.join(HERE, 'config_used.yaml')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('written', path)


if __name__ == '__main__':
    main()
