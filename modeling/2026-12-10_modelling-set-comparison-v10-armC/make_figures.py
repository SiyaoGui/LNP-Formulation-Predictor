# -*- coding: utf-8 -*-
"""Figures for the modelling-set comparison. Reads metrics.json and predictions.csv only.

  python make_figures.py
"""
import json
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, 'figures')
MAIN = 'hgb__full'
plt.rcParams.update({'figure.dpi': 140, 'font.size': 9, 'axes.grid': True, 'grid.alpha': 0.3})
# the labels are in Chinese, so pick a font on this machine that actually has the glyphs
from matplotlib import font_manager
_have = {f.name for f in font_manager.fontManager.ttflist}
for _name in ('Microsoft YaHei', 'SimHei', 'Microsoft JhengHei', 'SimSun', 'DengXian', 'KaiTi'):
    if _name in _have:
        plt.rcParams['font.sans-serif'] = [_name] + plt.rcParams['font.sans-serif']
        plt.rcParams['axes.unicode_minus'] = False
        break
else:
    print('warning: no CJK font found, the labels will come out as boxes')


def load():
    with open(os.path.join(HERE, 'metrics.json'), encoding='utf-8') as f:
        res = json.load(f)
    pred = pd.read_csv(os.path.join(HERE, 'predictions.csv'), encoding='utf-8-sig')
    return res, pred


def fig_mae_by_view(res):
    per = pd.DataFrame(res['per_seed'])
    keep = per[per.predictor.isin([MAIN, 'B0_constant', 'B1c_nearest_composition'])]
    views = ['V1', 'V2', 'V3']
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.4), sharey=True)
    for ax, v in zip(axes, views):
        sub = keep[keep.view == v]
        labels, xs = [], []
        for arm in sorted(sub.arm.unique()):
            for p in [MAIN, 'B0_constant', 'B1c_nearest_composition']:
                q = sub[(sub.arm == arm) & (sub.predictor == p)]
                if len(q):
                    labels.append('%s\n%s' % (arm, p.split('__')[0].replace('_nearest_composition', '')))
                    xs.append(q.MAE_log.values)
        ax.boxplot(xs, labels=labels, widths=0.6)
        for i, x in enumerate(xs, start=1):
            ax.plot(np.full(len(x), i), x, 'o', ms=3, alpha=0.6)
        ax.set_title({'V1': 'V1 原域测试行', 'V2': 'V2 新域测试行', 'V3': 'V3 全部测试行'}[v])
        ax.tick_params(axis='x', labelsize=7)
    axes[0].set_ylabel('MAE_log（5 个种子）')
    fig.suptitle('粒径 log10 的平均绝对误差，越低越好', y=1.02)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, 'mae_by_view.png'), bbox_inches='tight')
    plt.close(fig)


def fig_delta(res):
    d = pd.DataFrame(res['delta_between_arms'])
    if d.empty:
        return
    fig, ax = plt.subplots(figsize=(6, 3.2))
    for i, v in enumerate(['V1', 'V2', 'V3']):
        sub = d[d.view == v].sort_values('seed')
        x = np.arange(len(sub)) * 0.14 + i
        ax.errorbar(x, sub.delta, yerr=[sub.delta - sub.ci_low, sub.ci_high - sub.delta],
                    fmt='o', ms=4, capsize=2, lw=1)
    ax.axhline(0, color='k', lw=1)
    ax.set_xticks([0.28, 1.28, 2.28])
    ax.set_xticklabels(['V1 原域', 'V2 新域', 'V3 全部'])
    ax.set_ylabel('MAE(A) − MAE(B)')
    ax.set_title('配对差值与 95% cluster bootstrap 区间，每个种子一个点\n大于 0 表示全量训练更好')
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, 'delta_between_arms.png'), bbox_inches='tight')
    plt.close(fig)


def fig_learning_curve(res):
    lc = pd.DataFrame(res['learning_curve'])
    if lc.empty:
        return
    fig, ax = plt.subplots(figsize=(5.2, 3.4))
    for arm, style in (('A', 'o--'), ('B', 's-')):
        sub = lc[lc.arm == arm]
        if sub.empty:
            continue
        g = sub.groupby('fraction').MAE_log
        ax.errorbar(g.mean().index * 100, g.mean().values, yerr=g.std().values,
                    fmt=style, capsize=2, label='臂 %s' % arm)
    ax.set_xlabel('训练折里用到的论文比例（%）')
    ax.set_ylabel('MAE_log（全部测试行）')
    ax.set_title('学习曲线，横轴是论文数不是行数')
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, 'learning_curve.png'), bbox_inches='tight')
    plt.close(fig)


def fig_error_by_source(pred):
    p = pred[pred.predictor == MAIN].copy()
    if p.empty:
        return
    key = pd.read_csv(os.path.join(HERE, 'predictions.csv'), encoding='utf-8-sig', nrows=0)
    p['abs_err'] = (p.pred - p.y).abs()
    p['source'] = p.record_key.str.split('|').str[0]
    fig, ax = plt.subplots(figsize=(7, 3.4))
    order = p.groupby('source').abs_err.median().sort_values().index
    data = [p[(p.source == s) & (p.arm == 'B')].abs_err.values for s in order]
    ax.boxplot([d for d in data if len(d)], labels=[s for s, d in zip(order, data) if len(d)],
               widths=0.6, showfliers=False)
    ax.set_ylabel('|误差| (log10)')
    ax.set_title('臂 B 的误差按来源拆开')
    ax.tick_params(axis='x', rotation=30, labelsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, 'error_by_source.png'), bbox_inches='tight')
    plt.close(fig)


def fig_pred_vs_true(pred):
    p = pred[(pred.predictor == MAIN) & (pred.seed == 0)]
    if p.empty:
        return
    fig, axes = plt.subplots(1, len(p.arm.unique()), figsize=(8, 3.6), sharex=True, sharey=True)
    axes = np.atleast_1d(axes)
    for ax, arm in zip(axes, sorted(p.arm.unique())):
        q = p[p.arm == arm]
        for v, c in (('V1', 'tab:blue'), ('V2', 'tab:orange')):
            r = q[q.view == v]
            ax.plot(10 ** r.y, 10 ** r.pred, '.', ms=3, alpha=0.4, color=c, label=v)
        lim = [10, 1200]
        ax.plot(lim, lim, 'k-', lw=1)
        ax.set_xscale('log'); ax.set_yscale('log'); ax.set_xlim(lim); ax.set_ylim(lim)
        ax.set_title('臂 %s（种子 0）' % arm)
        ax.set_xlabel('实测粒径 nm')
    axes[0].set_ylabel('预测粒径 nm')
    axes[0].legend(markerscale=3)
    fig.tight_layout()
    fig.savefig(os.path.join(FIG, 'pred_vs_true.png'), bbox_inches='tight')
    plt.close(fig)


def main():
    os.makedirs(FIG, exist_ok=True)
    res, pred = load()
    fig_mae_by_view(res)
    fig_delta(res)
    fig_learning_curve(res)
    fig_error_by_source(pred)
    fig_pred_vs_true(pred)
    print('figures written to', FIG)


if __name__ == '__main__':
    main()
