"""Compare Radical `frames.tsv` against real-game `capture.py` `frametimes.tsv` over scene-anchored windows.

Examples:
    python -I tools/perf_compare.py --radical work/base-plague --unity work/ref-plague/runs/20261206-100000 \\
        PlagueRootLevel+300..1400 PlagueRootLevel+1500..2900

    python -I tools/perf_compare.py --radical work/base-plague 2450..3850

Window specs:
    <scene>+<from>..<to>        frames [load + from, load + to] inclusive after first load of <scene>
    <scene>#<occ>+<from>..<to>  after occurrence <occ> of <scene>
    <from>..<to>                absolute Radical frames [from, to] (if --unity is also given, anchored to the
                                non-transient scene active at <from> in radical.log)
"""

import argparse
import re
import statistics
import sys
from pathlib import Path


TRANSIENT_SCENES = ("SceneTransition",)


def parse_radical_log(path: Path):
    """Return [(frame, scene_name)] for every LoadScene line in radical.log."""
    loads = []
    frame = 0
    tag = re.compile(r"\[frame (\d+)")
    end = re.compile(r"I progress frame (\d+) end")
    load = re.compile(r"I scene\s+LoadScene\(\d+ '([^']+)'")
    own = re.compile(r"\[(?:frame (\d+)|before frame 0)\]\s*$")
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = load.search(line)
            if m:
                o = own.search(line)
                if o:
                    frame = int(o.group(1) or 0)
                loads.append((frame, m.group(1)))
                continue
            m = tag.search(line)
            if m:
                frame = int(m.group(1))
            m = end.search(line)
            if m:
                frame = int(m.group(1)) + 1
    return loads


def scene_load_map(loads):
    """[(frame, scene)] -> {(scene, occ): frame} and sorted non-transient list [(frame, scene, occ)]."""
    by_key = {}
    points = []
    seen = {}
    for f, name in sorted(loads, key=lambda x: x[0]):
        seen[name] = seen.get(name, 0) + 1
        occ = seen[name]
        by_key[(name, occ)] = f
        if name not in TRANSIENT_SCENES:
            points.append((f, name, occ))
    return by_key, points


def parse_unity_scenes(path: Path):
    """Parse RefCapture scenes.tsv -> {(scene, occ): unity_frame}."""
    by_key = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            f, name, occ = int(parts[0]), parts[1], int(parts[2])
            by_key[(name, occ)] = f
    return by_key


def read_radical_frames(path: Path):
    """Parse frames.tsv -> {frame: work_ms}."""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        header = fh.readline().strip().split("\t")
        fi = header.index("frame")
        wi = header.index("work_ms")
        for line in fh:
            if not line.strip():
                continue
            cols = line.split("\t")
            out[int(cols[fi])] = float(cols[wi])
    return out


def read_unity_frametimes(path: Path):
    """Parse frametimes.tsv -> {frame: dt_ms}."""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        header = fh.readline().strip().split("\t")
        fi = header.index("frame")
        di = header.index("dt_ms")
        for line in fh:
            if not line.strip():
                continue
            cols = line.split("\t")
            out[int(cols[fi])] = float(cols[di])
    return out


def pct(sorted_vals, p):
    if not sorted_vals:
        return float("nan")
    idx = min(len(sorted_vals) - 1, int(round((len(sorted_vals) - 1) * p)))
    return sorted_vals[idx]


def summarize(vals):
    if not vals:
        return None
    s = sorted(vals)
    return {
        "n": len(s),
        "mean": sum(s) / len(s),
        "p50": statistics.median(s),
        "p95": pct(s, 0.95),
        "p99": pct(s, 0.99),
        "max": s[-1],
    }


def fmt(st):
    if not st:
        return "n/a"
    return f"{st['mean']:.2f} / {st['p50']:.2f} / {st['p99']:.2f} (max {st['max']:.2f}, n={st['n']})"


def resolve_window(spec, rad_scenes, rad_points, uni_scenes):
    m = re.fullmatch(r"([^#+]+)(?:#(\d+))?\+(\d+)\.\.(\d+)", spec)
    if m:
        scene = m.group(1)
        occ = int(m.group(2) or 1)
        lo, hi = int(m.group(3)), int(m.group(4))
        r_base = rad_scenes.get((scene, occ))
        u_base = uni_scenes.get((scene, occ)) if uni_scenes is not None else None
        r_rng = (r_base + lo, r_base + hi) if r_base is not None else None
        u_rng = (u_base + lo, u_base + hi) if u_base is not None else None
        label = f"{scene}, load +{lo} to +{hi}"
        return label, r_rng, u_rng

    m = re.fullmatch(r"(\d+)\.\.(\d+)", spec)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        r_rng = (lo, hi)
        u_rng = None
        label = f"frames {lo}-{hi}"
        if rad_points and uni_scenes is not None:
            anchor = None
            for f, scene, occ in rad_points:
                if f <= lo:
                    anchor = (f, scene, occ)
            if anchor is not None:
                af, scene, occ = anchor
                u_base = uni_scenes.get((scene, occ))
                if u_base is not None:
                    u_rng = (u_base + (lo - af), u_base + (hi - af))
                    label = f"{scene} {lo}-{hi} (load +{lo - af}..+{hi - af})"
        return label, r_rng, u_rng

    sys.exit(f"bad window spec {spec!r}: expected '<scene>+<lo>..<hi>' or '<lo>..<hi>'")


def collect(table, rng):
    if table is None or rng is None:
        return []
    lo, hi = rng
    return [v for f, v in table.items() if lo <= f <= hi]


def find_radical_files(rad_dir: Path):
    for sub in (rad_dir / "run", rad_dir):
        ft = sub / "frames.tsv"
        lg = sub / "radical.log"
        if ft.is_file():
            return ft, lg if lg.is_file() else None
    sys.exit(f"no frames.tsv under {rad_dir}")


def find_unity_files(uni_dir: Path):
    ft = uni_dir / "frametimes.tsv"
    sc = uni_dir / "scenes.tsv"
    if ft.is_file() and sc.is_file():
        return ft, sc
    runs = uni_dir / "runs"
    if runs.is_dir():
        cands = sorted([p for p in runs.iterdir() if (p / "frametimes.tsv").is_file()])
        if cands:
            return cands[-1] / "frametimes.tsv", cands[-1] / "scenes.tsv"
    sys.exit(f"no frametimes.tsv + scenes.tsv under {uni_dir}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--radical", type=Path, help="Radical --work directory (containing run/frames.tsv & radical.log)")
    ap.add_argument("--unity", type=Path, help="RefCapture run directory (or --out dir; picks latest runs/*)")
    ap.add_argument("windows", nargs="+", help="Window specs: <scene>+<lo>..<hi> or <lo>..<hi>")
    args = ap.parse_args()

    rad_frames, rad_scenes, rad_points = None, {}, []
    if args.radical:
        ft, lg = find_radical_files(args.radical)
        rad_frames = read_radical_frames(ft)
        if lg:
            rad_scenes, rad_points = scene_load_map(parse_radical_log(lg))

    uni_frames, uni_scenes = None, None
    if args.unity:
        ft, sc = find_unity_files(args.unity)
        uni_frames = read_unity_frametimes(ft)
        uni_scenes = parse_unity_scenes(sc)

    print("| Window | Real game `dt_ms` mean / p50 / p99 | Radical `work_ms` mean / p50 / p99 | Delta p50 |")
    print("|---|---|---|---|")
    for spec in args.windows:
        label, r_rng, u_rng = resolve_window(spec, rad_scenes, rad_points, uni_scenes)
        u_st = summarize(collect(uni_frames, u_rng))
        r_st = summarize(collect(rad_frames, r_rng))
        delta = ""
        if u_st and r_st:
            d = r_st["p50"] - u_st["p50"]
            ratio = r_st["p50"] / u_st["p50"] if u_st["p50"] > 0 else float("inf")
            delta = f"{d:+.2f} ms ({ratio:.2f}x)"
        print(f"| {label} | {fmt(u_st)} | {fmt(r_st)} | {delta} |")


if __name__ == "__main__":
    main()
