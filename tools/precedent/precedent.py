# -*- coding: utf-8 -*-
"""配方先例查询：给一个配方，从库里找真实的先例，报它们的实测值、分布位置和出处。

**这个工具不预测，也不打分。**它做的全部事情是检索和统计已经发表过的测量值，
每一条都带 DOI。所以它不碰 `E-01` 那两条红线：不声称精度，不给 MAE。

三件事，对应 `--what` 的三个值：

  neighbours  四个摩尔槽位上的欧氏最近邻，列出 N 条真实配方、实测值、出处 DOI
  position    那些先例的实测值落在全库分布的哪个百分位
  cite        一段带引文的英文说明，讲这个配方在文献里有哪些先例

距离的定义和冻结协议 4.1 的 B1c 基线**逐字一致**：四个摩尔槽位、欧氏距离、
缺口用库内中位数补。这样工具里的「最近」和建模轮次里的「最近」是同一个意思。

授权
----
默认**只查 `public_ok` 的行**。`model_ok` 的定义是「模型可以对外，数据本身不进
公开仓库」，而这个工具是把数据行本身显示出来，所以默认不含它。
内部用加 `--use public_ok,model_ok`。`internal_only` 和 `decision_pending` 任何
情况下都不进来，要查得自己改 USE_ALLOWED 并明白后果。

数据不在本仓库里。路径指向项目文件夹，和 `modeling/` 下各轮的做法一致。

用法
----
  python precedent.py --ionizable 50 --helper 10 --sterol 38.5 --peg 1.5
  python precedent.py --ionizable 50 --helper 10 --sterol 38.5 --peg 1.5 --what cite
  python precedent.py --ionizable 35 --helper 16 --sterol 46.5 --peg 2.5 -n 10 --json
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sys

csv.field_size_limit(10 ** 9)

ROOT = os.environ.get('LIPIDLENS_ROOT', r'A:/Claude/Liposome AI algorithm-圣草酚')
DB = os.environ.get('LIPIDLENS_DB', os.path.join(ROOT, 'LipidLens_数据库_第10版_2026-12-09'))

SLOTS = ('ionizable', 'helper', 'sterol', 'peg')
# 优先用换算好的摩尔百分比，没有就用原样报的百分比。两列都空算缺口。
MOL_COL = {'ionizable': 'ionizable_lipid_mol_pct_computed', 'helper': 'helper_lipid_mol_pct_computed',
           'sterol': 'sterol_mol_pct_computed', 'peg': 'peg_lipid_mol_pct_computed'}
PCT_COL = {'ionizable': 'ionizable_lipid_pct', 'helper': 'helper_lipid_pct',
           'sterol': 'sterol_pct', 'peg': 'peg_lipid_pct'}
NAME_COL = {'ionizable': 'ionizable_lipid_name', 'helper': 'helper_lipid_name',
            'sterol': 'sterol_name', 'peg': 'peg_lipid_name'}
TARGETS = (('size_nm', '粒径', 'nm'), ('pdi', 'PDI', ''), ('ee_pct', '包封率', '%'))
NAME_EN = {'size_nm': 'particle size', 'pdi': 'polydispersity index',
           'ee_pct': 'encapsulation efficiency'}


def ordinal(x):
    n = int(round(x))
    suf = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return '%d%s' % (n, suf)
DEFAULT_USE = ('public_ok',)


def norm_doi(x):
    """库里同一篇论文的 DOI 有裸写和带 https://doi.org/ 前缀两种，不归一化会拆成两组。"""
    return re.sub(r'^https?://(dx\.)?doi\.org/', '', (x or '').strip().lower())


def num(x):
    try:
        v = float((x or '').strip())
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def median(xs):
    s = sorted(xs)
    if not s:
        return None
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def percentile_of(xs, v):
    """v 在 xs 里的百分位，用「小于 v 的个数加上等于 v 的一半」这个常规定义。"""
    if not xs or v is None:
        return None
    lo = sum(1 for x in xs if x < v)
    eq = sum(1 for x in xs if x == v)
    return 100.0 * (lo + 0.5 * eq) / len(xs)


def load(db_dir, use_allowed):
    path = os.path.join(db_dir, 'formulations.csv')
    if not os.path.isfile(path):
        sys.exit('找不到 %s。用 LIPIDLENS_DB 指到数据库目录。' % path)
    rows = []
    with io.open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if r.get('use_class') not in use_allowed:
                continue
            if (r.get('duplicate_of') or '').strip():
                continue
            if (r.get('confidence') or '').strip() == 'needs_review':
                continue
            if (r.get('measurement_state') or '').strip() not in ('', 'as_formulated', 'fresh'):
                continue
            comp = {}
            for s in SLOTS:
                comp[s] = num(r.get(MOL_COL[s]))
                if comp[s] is None:
                    comp[s] = num(r.get(PCT_COL[s]))
            if all(v is None for v in comp.values()):
                continue
            r['_comp'] = comp
            rows.append(r)
    return rows


def fill(rows, query):
    """缺口按库内中位数补，和 B1c 一样。返回补好的库矩阵与查询向量。"""
    med = {}
    for s in SLOTS:
        vs = [r['_comp'][s] for r in rows if r['_comp'][s] is not None]
        med[s] = median(vs) if vs else 0.0
    lib = [[(r['_comp'][s] if r['_comp'][s] is not None else med[s]) for s in SLOTS] for r in rows]
    q = [(query[s] if query[s] is not None else med[s]) for s in SLOTS]
    return lib, q, med


def nearest(rows, lib, q, n, per_paper=0):
    """按四槽欧氏距离取最近的 n 条。per_paper 非零时，同一篇最多取这么多条，
    免得 n 条全来自一篇论文 —— 库里同一配方在同一篇里重复出现是常态。"""
    d = [(math.sqrt(sum((a - b) ** 2 for a, b in zip(v, q))), i) for i, v in enumerate(lib)]
    d.sort(key=lambda t: (t[0], rows[t[1]]['record_key']))
    out, seen = [], {}
    for dist, i in d:
        if len(out) >= n:
            break
        key = norm_doi(rows[i].get('paper_doi')) or rows[i]['record_key']
        if per_paper and seen.get(key, 0) >= per_paper:
            continue
        seen[key] = seen.get(key, 0) + 1
        out.append((dist, rows[i]))
    return out


def same_paper_spread(rows, lib, q, tol=1e-9):
    """和查询距离为 0 的那些行里，同一篇论文内部的粒径离散。

    这是库里最硬的一条观察：同一篇、同一个四槽配方，粒径可以差几倍。
    工具必须把它显示出来，否则用户会以为「配方定了粒径就定了」。"""
    by = {}
    for i, v in enumerate(lib):
        if math.sqrt(sum((a - b) ** 2 for a, b in zip(v, q))) > tol:
            continue
        s = num(rows[i].get('size_nm'))
        if s is None:
            continue
        doi = norm_doi(rows[i].get('paper_doi')) or rows[i]['record_key']
        by.setdefault(doi, []).append(s)
    return {d: vs for d, vs in by.items() if len(vs) > 1}


def comp_str(r):
    out = []
    for s in SLOTS:
        v = r['_comp'][s]
        nm = (r.get(NAME_COL[s]) or '').strip()
        if v is None and not nm:
            continue
        out.append('%s %s' % (nm or s, ('%.4g' % v) if v is not None else '?'))
    return ' / '.join(out)


def cmd_neighbours(rows, hits, args):
    print('最近的 %d 条真实配方（四个摩尔槽位上的欧氏距离，和冻结协议 4.1 的 B1c 同一个定义）：' % len(hits))
    exact = sum(1 for d, _ in hits if d < 1e-9)
    if exact:
        print('其中 %d 条的四个槽位和查询**完全相同**。' % exact)
    print()
    for k, (dist, r) in enumerate(hits, 1):
        meas = []
        for col, label, unit in TARGETS:
            v = num(r.get(col))
            if v is not None:
                meas.append('%s %.4g%s' % (label, v, unit))
        print('%2d. 距离 %.3f  %s' % (k, dist, comp_str(r)))
        print('     载荷 %s  工艺 %s' % ((r.get('payload_type') or '未填'), (r.get('method') or '未填')))
        print('     实测 %s' % ('；'.join(meas) if meas else '（这一行没有测量值）'))
        print('     出处 %s  %s' % (r.get('paper_doi') or '无 DOI', (r.get('paper_title') or '')[:70]))
        print('     授权 %s  记录号 %s' % (r.get('use_class'), r['record_key']))
        print()


def positions(rows, hits):
    out = []
    for col, label, unit in TARGETS:
        allv = [num(r.get(col)) for r in rows]
        allv = [v for v in allv if v is not None]
        hv = [num(r.get(col)) for _, r in hits]
        hv = [v for v in hv if v is not None]
        m = median(hv)
        out.append({'target': col, 'label': label, 'unit': unit,
                    'n_library': len(allv), 'n_neighbours_with_value': len(hv),
                    'neighbour_median': m, 'neighbour_min': min(hv) if hv else None,
                    'neighbour_max': max(hv) if hv else None,
                    'percentile_of_median': percentile_of(allv, m),
                    'library_median': median(allv)})
    return out


def cmd_position(rows, hits, args):
    print('先例实测值在全库分布里的位置')
    print('（**这不是对这个配方的预测**，是最近的 %d 条先例实测到什么，以及那个值在库里算高还是算低）' % len(hits))
    print()
    print('%-6s %6s %10s %10s %22s %10s' % ('目标', '有值数', '先例中位', '全库中位', '先例中位的百分位', '先例范围'))
    for p in positions(rows, hits):
        if p['neighbour_median'] is None:
            print('%-6s %6d %10s %10.4g %22s %10s' % (p['label'], 0, '无', p['library_median'] or 0, '无', '无'))
            continue
        print('%-6s %6d %10.4g %10.4g %21.0f%% %10s' % (
            p['label'], p['n_neighbours_with_value'], p['neighbour_median'], p['library_median'],
            p['percentile_of_median'], '%.4g 到 %.4g' % (p['neighbour_min'], p['neighbour_max'])))
    print()
    print('百分位读法：50% 表示先例的实测值正好在全库中间；90% 表示库里只有一成的配方比它更高。')


def cmd_cite(rows, hits, args):
    """对外文字。按窗口口径写 lipid nanoparticles，不用缩写，不给任何精度数字。"""
    pos = {p['target']: p for p in positions(rows, hits)}
    q = ', '.join('%s %g' % (s, args_val) for s, args_val in
                  [(s, v) for s, v in zip(SLOTS, [args.ionizable, args.helper, args.sterol, args.peg]) if v is not None])
    byd = {}
    for dist, r in hits:
        d = norm_doi(r.get('paper_doi'))
        if d:
            byd.setdefault(d, {'title': r.get('paper_title') or '', 'n': 0, 'dist': dist})
            byd[d]['n'] += 1
    lines = []
    lines.append('Precedents in the published literature for the composition %s (molar percent).' % q)
    lines.append('')
    lines.append('The %d closest formulations in our curated set come from %d publication%s.'
                 % (len(hits), len(byd), '' if len(byd) == 1 else 's'))
    for col, label, unit in TARGETS:
        p = pos[col]
        if p['neighbour_median'] is None:
            lines.append('None of these precedents reports %s.' % NAME_EN[col])
            continue
        lines.append('Reported %s across these precedents ranges from %.4g to %.4g%s (median %.4g%s); '
                     'that median sits at the %s percentile of the %d values in the set.'
                     % (NAME_EN[col], p['neighbour_min'], p['neighbour_max'], unit,
                        p['neighbour_median'], unit, ordinal(p['percentile_of_median']), p['n_library']))
    lines.append('')
    lines.append('Sources:')
    for d, v in sorted(byd.items(), key=lambda kv: kv[1]['dist']):
        lines.append('  %s  %s%s' % (d, v['title'][:90], '' if v['n'] == 1 else '  (%d formulations)' % v['n']))
    lines.append('')
    lines.append('These are measured values reported by the cited groups, retrieved from our curated set. '
                 'They are observations, not a prediction for a new formulation, and values from different '
                 'laboratories are not directly comparable because assay method, payload and process differ.')
    print('\n'.join(lines))


def main():
    ap = argparse.ArgumentParser(description='配方先例查询。不预测，只检索已发表的实测值。')
    for s in SLOTS:
        ap.add_argument('--%s' % s, type=float, default=None, help='%s 槽位的摩尔百分比' % s)
    ap.add_argument('-n', type=int, default=5, help='取多少条先例，默认 5')
    ap.add_argument('--per-paper', type=int, default=2,
                    help='同一篇论文最多取几条，默认 2，设 0 不限。库里同配方在同篇重复是常态')
    ap.add_argument('--what', default='all', choices=['all', 'neighbours', 'position', 'cite'])
    ap.add_argument('--use', default=','.join(DEFAULT_USE),
                    help='允许查的 use_class，逗号分隔。默认只有 public_ok')
    ap.add_argument('--db', default=DB)
    ap.add_argument('--json', action='store_true', help='输出 JSON，便于接进别的程序')
    args = ap.parse_args()

    query = {s: getattr(args, s) for s in SLOTS}
    if all(v is None for v in query.values()):
        sys.exit('至少要给一个槽位的百分比。例：--ionizable 50 --helper 10 --sterol 38.5 --peg 1.5')
    use = tuple(x.strip() for x in args.use.split(',') if x.strip())
    bad = [u for u in use if u in ('internal_only', 'decision_pending')]
    if bad:
        sys.exit('%s 不能用于对外展示的查询。要查请自己改 USE_ALLOWED 并明白后果。' % '、'.join(bad))

    rows = load(args.db, use)
    if not rows:
        sys.exit('这个授权范围下库里没有可用行。')
    lib, q, med = fill(rows, query)
    hits = nearest(rows, lib, q, args.n, args.per_paper)
    spread = same_paper_spread(rows, lib, q)

    if args.json:
        print(json.dumps({
            'query': query, 'use_class_allowed': list(use), 'db': args.db,
            'library_rows': len(rows), 'median_used_for_gaps': med,
            'neighbours': [{'distance': d, 'record_key': r['record_key'],
                            'composition': r['_comp'], 'payload_type': r.get('payload_type'),
                            'method': r.get('method'),
                            'size_nm': num(r.get('size_nm')), 'pdi': num(r.get('pdi')),
                            'ee_pct': num(r.get('ee_pct')),
                            'paper_doi': r.get('paper_doi'), 'paper_title': r.get('paper_title'),
                            'use_class': r.get('use_class')} for d, r in hits],
            'position': positions(rows, hits),
            'same_paper_size_spread': {d: {'values': sorted(vs), 'max_over_min': max(vs) / min(vs)}
                                       for d, vs in spread.items()},
            'disclaimer': '检索到的是已发表的实测值，不是对新配方的预测。'
        }, ensure_ascii=False, indent=1))
        return

    print('库：%s' % args.db)
    print('授权范围：%s，可查 %d 行' % ('、'.join(use), len(rows)))
    print('查询配方：%s' % ', '.join('%s %s' % (s, ('%g' % query[s]) if query[s] is not None
                                               else '缺（按库内中位数 %.4g 补）' % med[s]) for s in SLOTS))
    print('=' * 78)
    if args.what in ('all', 'neighbours'):
        cmd_neighbours(rows, hits, args)
        if spread:
            print('同一篇论文内，和查询完全相同的配方重复出现了，实测粒径的离散：')
            for d, vs in sorted(spread.items(), key=lambda kv: -(max(kv[1]) / min(kv[1]))):
                s = sorted(vs)
                shown = ('、'.join('%.4g' % v for v in s) if len(s) <= 8
                         else '%s … %s' % ('、'.join('%.4g' % v for v in s[:4]),
                                           '、'.join('%.4g' % v for v in s[-3:])))
                print('   %s  %d 次  最大比最小 %.2f 倍  中位 %.4g nm'
                      % (d, len(vs), max(vs) / min(vs), median(vs)))
                print('      %s nm' % shown)
            print('   **同实验室同工艺的重复都能差这么多**，所以不要把四个槽位读成粒径的决定因素。')
            print()
        print('=' * 78)
    if args.what in ('all', 'position'):
        cmd_position(rows, hits, args); print('=' * 78)
    if args.what in ('all', 'cite'):
        cmd_cite(rows, hits, args)


if __name__ == '__main__':
    main()
