"""Lines up a real-game fight with Radical runs of the same route (docs/reference-capture.md, "Diagnostics: the boss
fight against Radical's").

    python -I tools/reference-capture/compare_traces.py <run>/refcap.log <level scene> --radical-load <frame> \\
        <radical.log or traces.txt>... [--label main --label pr]

The real game's `bosstrace` lines (capture.py --boss-trace N) are moved onto Radical's frames: the level scene loads
at --radical-load in Radical (the frame --scene-frames gave capture.py) and at the frame refcap.log says in the real
game. Each Radical file's RUB_TRACE lines (RubTrace.Install(interval)) are compared with them:
- the boss's death frame (`dead=True`), or its HP at the end when it isn't killed;
- the first frame the boss's HP and its behaviour tree's current node differ from the real game's;
- how many of the real game's node changes the run makes within 3 frames, and the first it misses;
- Ruby's position: the first frame it's off by more than 0.02 / 0.1 units and the mean error over the first
  100 / 300 frames after her first attack;
- each of Ruby's attacks: the frame she enters Attack and the first frame she moves (with --boss-trace 1 and
  Install 1 both sides are per frame; at a coarser interval these are only as exact as the interval).
"""

import argparse
import re


def parse_fields(s):
    out = {}
    m = re.search(r'player=\(([-0-9.]+),([-0-9.]+)\)', s)
    if m:
        out['player'] = (float(m.group(1)), float(m.group(2)))
    m = re.search(r' st=(\w+)', s)
    if m:
        out['st'] = m.group(1)
    m = re.search(r'boss=(\S+) \(([-0-9.]+),([-0-9.]+)\) hp=([-0-9.]+)(?:/\S+)? dead=(\w+)', s)
    if m:
        out['hp'] = float(m.group(4))
        out['dead'] = m.group(5) == 'True'
        nodes = re.search(r'bossnodes=([^ ]*)', s)
        out['nodes'] = nodes.group(1).split(';')[0] if nodes else ''
        worms = re.search(r'worms=([^ ]*)', s)
        out['worms'] = tuple(re.findall(r':([-0-9.]+)', worms.group(1))) if worms else ()
    return out


def real_game(path, level, radical_load):
    rows, load = {}, None
    with open(path, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            m = re.search(r"\[(\d+)\] scene loaded '([^']+)' #1", line)
            if m and m.group(2) == level and load is None:
                load = int(m.group(1))
            m = re.search(r'\[(\d+)\] bosstrace (.*)', line)
            if m and load is not None:
                rows[int(m.group(1)) - (load - radical_load)] = parse_fields(m.group(2))
    return rows, load


def radical(path):
    rows = {}
    with open(path, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            m = re.search(r'RUB_TRACE f=(\d+) (.*)', line)
            if m:
                rows[int(m.group(1))] = parse_fields(m.group(2))
    return rows


def at(rows, f):
    for d in (0, -1, 1, -2, 2):
        r = rows.get(f + d)
        if r:
            return r
    return None


def death(rows):
    return next((f for f in sorted(rows) if rows[f].get('dead')), None)


def node_changes(rows):
    out, prev = [], None
    for f in sorted(rows):
        nd = rows[f].get('nodes')
        if nd is not None and nd != prev:
            out.append((f, nd))
            prev = nd
    return out


def attacks(rows, frames):
    out, prev = [], None
    for i, f in enumerate(frames):
        r = rows.get(f)
        if not r or 'st' not in r:
            continue
        if r['st'] == 'Attack' and prev != 'Attack':
            move = next((g for g in frames[i + 1:i + 15] if rows.get(g, {}).get('player') not in (None, r.get('player'))),
                        None)
            out.append((f, move))
        prev = r['st']
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('refcap')
    ap.add_argument('level')
    ap.add_argument('radical', nargs='+')
    ap.add_argument('--radical-load', type=int, required=True, help="the level's load frame in the Radical runs")
    ap.add_argument('--label', action='append', help='a name per Radical file (default: its path)')
    a = ap.parse_args()
    labels = a.label or a.radical
    u, load = real_game(a.refcap, a.level, a.radical_load)
    if not u:
        raise SystemExit(f'no bosstrace lines after {a.level} loaded in {a.refcap} (capture.py --boss-trace N)')
    ud = death(u)
    last = max(u)
    print(f'real game: {a.level} loaded at {load} (frames moved by {load - a.radical_load}); '
          + (f'boss dead at {ud}' if ud is not None else f'no kill (boss HP {u[last].get("hp")} at {last}, node {u[last].get("nodes")})'))
    first_attack = next((f for f in sorted(u) if u[f].get('st') == 'Attack'), None)
    for label, path in zip(labels, a.radical):
        r = radical(path)
        rd = death(r)
        end = min(x for x in (ud if ud is not None else last, rd if rd is not None else max(r)))
        hp_div = node_div = None
        for f in sorted(u):
            if f > end:
                break
            x, y = u[f], at(r, f)
            if not y or 'hp' not in x or 'hp' not in y:
                continue
            if hp_div is None and (abs(x['hp'] - y['hp']) > 0.05 or (x['worms'] and y['worms'] and x['worms'] != y['worms'])):
                hp_div = (f, x['hp'], y['hp'])
            if node_div is None and x['nodes'] and y['nodes'] and x['nodes'] != y['nodes']:
                node_div = (f, x['nodes'], y['nodes'])
        tu = [c for c in node_changes(u) if c[0] <= end][1:]
        tr = node_changes(r)
        hit = [c for c in tu if any(abs(c[0] - g) <= 3 and c[1] == n for g, n in tr)]
        miss = next((c for c in tu if c not in hit), None)
        print(f'{label}: ' + (f'boss dead at {rd}' if rd is not None else f'no kill (boss HP {r[max(r)].get("hp")} at {max(r)})'))
        print(f'  first HP divergence {hp_div}; first node divergence {node_div}; '
              f'node changes matched within 3 frames up to {end}: {len(hit)}/{len(tu)}, first miss {miss}')
        if first_attack is not None:
            common = sorted(f for f in u if f in r and f >= first_attack - 5)
            err = [(f, ((u[f]['player'][0] - r[f]['player'][0]) ** 2 + (u[f]['player'][1] - r[f]['player'][1]) ** 2) ** 0.5)
                   for f in common if 'player' in u[f] and 'player' in r[f]]
            if err:
                off = [next((f for f, e in err if e > lim), None) for lim in (0.02, 0.1)]
                means = []
                for n in (100, 300):
                    seg = [e for f, e in err if f < first_attack + n]
                    means.append(sum(seg) / len(seg) if seg else float('nan'))
                print(f"  Ruby off by >0.02 at {off[0]}, >0.1 at {off[1]}; mean error over the first 100 / 300 frames "
                      f"after her first attack ({first_attack}) {means[0]:.3f} / {means[1]:.3f}")
                print(f'  attacks (enter, first move): real game {attacks(u, common)[:10]}')
                print(f'  {" " * len("attacks (enter, first move): ")}{label} {attacks(r, common)[:10]}')


if __name__ == '__main__':
    main()
