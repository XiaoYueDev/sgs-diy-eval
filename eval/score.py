#!/usr/bin/env python3
"""统一强度评估计分器（规范见 eval/SPEC.md）。

与游戏无关：只读“逐座位记录”CSV，按身份调整胜率差 Δ 给每个角色计分、分档。
三国杀 DIY（mc_sim.py --out-seats）和潮灯夜（eval/adapters/chaodengye_seats.js）
都输出同一种记录，所以用同一个脚本、同一套公式和分档线。

用法：
  python3 eval/score.py seats.csv --out results.json [--csv results.csv] [--md summary.md]
                       [--meta engine_meta.json] [--compare old_results.json]

只用 Python 标准库。
"""
import argparse
import csv
import hashlib
import json
import math
import sys
from collections import defaultdict

SPEC_VERSION = '1.0'
TIERS = (('T0', 12.0), ('T1', 5.0))  # Δ ≥ +12 → T0；+5 ≤ Δ < +12 → T1；Δ ≤ −5 → T3；其余 T2
MIN_APPEARANCES = 3000
Z95 = 1.96
REQUIRED = ('game', 'seat', 'hero_id', 'role', 'won', 'timeout')


def tier_of(delta):
    if delta >= 12.0:
        return 'T0'
    if delta >= 5.0:
        return 'T1'
    if delta <= -5.0:
        return 'T3'
    return 'T2'


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_seats(path):
    with open(path, 'r', encoding='utf-8', newline='') as f:
        r = csv.DictReader(f)
        missing = [c for c in REQUIRED if c not in (r.fieldnames or [])]
        if missing:
            sys.exit(f'记录缺少列：{missing}（需要 {list(REQUIRED)}）')
        return list(r)


def score(rows):
    games, timeout_games = set(), set()
    names = {}
    # hero -> role -> [wins, n]
    hr = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    role_tot = defaultdict(lambda: [0, 0])
    for row in rows:
        games.add(row['game'])
        if row['timeout'] in ('1', 'true', 'True'):
            timeout_games.add(row['game'])
            continue
        h, role, won = row['hero_id'], row['role'], int(row['won'])
        names[h] = row.get('hero_name') or h
        hr[h][role][0] += won
        hr[h][role][1] += 1
        role_tot[role][0] += won
        role_tot[role][1] += 1
    base = {r: w / n for r, (w, n) in role_tot.items() if n}

    results = []
    for h, roles in hr.items():
        n_tot = sum(n for _, n in roles.values())
        w_tot = sum(w for w, _ in roles.values())
        dsum = var = 0.0
        role_out = {}
        for r, (w, n) in roles.items():
            p = w / n
            dsum += n * (p - base[r])
            var += (n / n_tot) ** 2 * p * (1 - p) / n
            role_out[r] = {'n': n, 'wins': w, 'wr': round(p * 100, 2), 'delta': round((p - base[r]) * 100, 2)}
        delta = dsum / n_tot * 100
        results.append({
            'id': h, 'name': names[h], 'appearances': n_tot,
            'rawWr': round(w_tot / n_tot * 100, 2),
            'delta': round(delta, 2), 'ci95': round(Z95 * math.sqrt(var) * 100, 2),
            'tier': tier_of(round(delta, 2)), 'roles': role_out,
        })
    results.sort(key=lambda x: (-x['delta'], x['id']))
    for i, x in enumerate(results, 1):
        x['rank'] = i

    apps = [x['appearances'] for x in results] or [0]
    summary = {
        'specVersion': SPEC_VERSION,
        'games': len(games),
        'timeoutGames': len(timeout_games),
        'timeoutRate': round(len(timeout_games) / max(1, len(games)), 4),
        'decidedGames': len(games) - len(timeout_games),
        'heroes': len(results),
        'minAppearances': min(apps), 'maxAppearances': max(apps),
        'avgAppearances': round(sum(apps) / max(1, len(results)), 1),
        'roleBase': {r: round(v * 100, 2) for r, v in sorted(base.items())},
        'tierCounts': {t: sum(1 for x in results if x['tier'] == t) for t in ('T0', 'T1', 'T2', 'T3')},
        'formula': 'Δ = Σ_r n_r × (p_hero,r − p̄_r) / Σ_r n_r × 100；p̄_r 为身份 r 全体平均胜率（超时局不计）',
        'ci': '95% 区间 = 1.96 × sqrt(Σ_r (n_r/N)² × p_r(1−p_r)/n_r)',
        'tiers': {'T0': 'Δ ≥ +12', 'T1': '+5 ≤ Δ < +12', 'T2': '−5 < Δ < +5', 'T3': 'Δ ≤ −5'},
    }
    warnings = []
    if summary['minAppearances'] < MIN_APPEARANCES:
        warnings.append(f'有角色出场少于 {MIN_APPEARANCES} 次（最少 {summary["minAppearances"]}），不满足规范第 2 条，结论只作参考')
    if summary['timeoutRate'] > 0.05:
        warnings.append(f'超时局占 {summary["timeoutRate"]:.1%}，超过 5%，请检查引擎或提高轮数上限')
    summary['warnings'] = warnings
    return summary, results


def compare(results, old):
    prev = {x['id']: x for x in old.get('results', [])}
    out = []
    for x in results:
        p = prev.get(x['id'])
        if not p:
            continue
        d = round(x['delta'] - p['delta'], 2)
        # 两次独立测量的差，95% 区间按两边误差合成
        ci = round(math.sqrt(x['ci95'] ** 2 + p['ci95'] ** 2), 2)
        out.append({'id': x['id'], 'name': x['name'], 'before': p['delta'], 'after': x['delta'],
                    'change': d, 'ci95': ci, 'significant': abs(d) > ci,
                    'tierBefore': p['tier'], 'tierAfter': x['tier']})
    out.sort(key=lambda r: -abs(r['change']))
    return out


def write_md(path, summary, results, meta, cmp_rows):
    L = ['# 强度评估结果（统一规范 v%s）' % SPEC_VERSION, '']
    for k in ('engine', 'commit', 'dirty', 'seed', 'players', 'draft', 'threatMode', 'maxRounds'):
        if k in meta:
            L.append(f'- {k}: `{meta[k]}`')
    L += [f'- 对局：{summary["games"]}（有效 {summary["decidedGames"]}，超时 {summary["timeoutGames"]}）',
          f'- 每个角色出场：{summary["minAppearances"]}–{summary["maxAppearances"]}（均值 {summary["avgAppearances"]}）',
          '- 身份平均胜率：' + '，'.join(f'{r} {v}%' for r, v in summary['roleBase'].items()),
          '- 分档：' + ' / '.join(f'{t} {n}' for t, n in summary['tierCounts'].items()), '']
    for w in summary['warnings']:
        L.append(f'> ⚠ {w}')
    if summary['warnings']:
        L.append('')
    L += ['| # | 角色 | Δ | 95% | 档 | 原始胜率 | 出场 |', '|---|---|---|---|---|---|---|']
    for x in results:
        L.append(f'| {x["rank"]} | {x["name"]} | {x["delta"]:+.2f} | ±{x["ci95"]:.2f} | {x["tier"]} | {x["rawWr"]:.2f}% | {x["appearances"]} |')
    if cmp_rows:
        L += ['', '## 复测对比（改后 − 改前）', '', '| 角色 | 改前 | 改后 | 变化 | 95% | 显著 | 档 |', '|---|---|---|---|---|---|---|']
        for r in cmp_rows:
            L.append(f'| {r["name"]} | {r["before"]:+.2f} | {r["after"]:+.2f} | {r["change"]:+.2f} | ±{r["ci95"]:.2f} | {"是" if r["significant"] else "否"} | {r["tierBefore"]}→{r["tierAfter"]} |')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(L) + '\n')


def main():
    ap = argparse.ArgumentParser(description='统一强度评估计分器（eval/SPEC.md）')
    ap.add_argument('seats', help='逐座位记录 CSV')
    ap.add_argument('--out', required=True, help='结果 JSON')
    ap.add_argument('--csv', help='结果 CSV（每个角色一行）')
    ap.add_argument('--md', help='Markdown 摘要')
    ap.add_argument('--meta', help='引擎写的元数据 JSON（commit、dirty、seed、人数、DRAFT 等），原样并入')
    ap.add_argument('--compare', help='上一次的结果 JSON，输出复测对比')
    a = ap.parse_args()

    rows = load_seats(a.seats)
    summary, results = score(rows)
    meta = {}
    if a.meta:
        with open(a.meta, encoding='utf-8') as f:
            meta = json.load(f)
    summary['seatsFile'] = a.seats.replace('\\', '/').split('/')[-1]
    summary['seatsSha256'] = sha256_of(a.seats)
    cmp_rows = None
    if a.compare:
        with open(a.compare, encoding='utf-8') as f:
            cmp_rows = compare(results, json.load(f))

    out = {'meta': meta, 'summary': summary, 'results': results}
    if cmp_rows is not None:
        out['compare'] = cmp_rows
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    if a.csv:
        roles = sorted({r for x in results for r in x['roles']})
        with open(a.csv, 'w', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            w.writerow(['rank', 'id', 'name', 'appearances', 'raw_wr', 'delta', 'ci95', 'tier']
                       + [f'{k}_{r}' for r in roles for k in ('n', 'wr', 'delta')])
            for x in results:
                extra = []
                for r in roles:
                    v = x['roles'].get(r, {})
                    extra += [v.get('n', 0), v.get('wr', ''), v.get('delta', '')]
                w.writerow([x['rank'], x['id'], x['name'], x['appearances'], x['rawWr'], x['delta'], x['ci95'], x['tier']] + extra)
    if a.md:
        write_md(a.md, summary, results, meta, cmp_rows)

    print(f'{summary["games"]} 局（超时 {summary["timeoutGames"]}），{summary["heroes"]} 个角色，分档 {summary["tierCounts"]}')
    for w in summary['warnings']:
        print('警告：' + w)


if __name__ == '__main__':
    main()
