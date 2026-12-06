"""Samples a running process's memory once a second: the OS's private bytes and working set (psutil), and its GPU
memory from Windows' per-process GPU counters (dedicated and shared usage, summed over the adapter's instances).

    python -I tools/perf-vs-unity/sample.py --name radical.exe --out samples.tsv [--frames-tsv <run>/frames.tsv]
        [--log <refcap.log>] [--seconds 600]

Each row: wall time, pid, private MiB, working set MiB, GPU dedicated MiB, GPU shared MiB, and (with --frames-tsv)
the number of frame rows Radical had written, or (with --log) the log's last line, so a sample can be matched to a
frame or a shot afterwards. It waits for a process of that name to start after it does (one already running is left alone) and stops when
that one ends (or after --seconds).

The same counters serve both players, so their figures compare: the real game's GPU memory comes from the same
adapter counters as Radical's. Windows only.
"""

import argparse
import csv
import subprocess
import sys
import time
from pathlib import Path

import psutil

COUNTERS = [r"\GPU Process Memory(*)\Dedicated Usage", r"\GPU Process Memory(*)\Shared Usage"]


def gpu_usage(pid):
    """(dedicated, shared) bytes of `pid` over all its GPU instances, from one typeperf sample."""
    out = subprocess.run(["typeperf", *COUNTERS, "-sc", "1"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)).stdout
    rows = [r for r in csv.reader(out.splitlines()) if r]
    if len(rows) < 2:
        return None, None
    header, values = rows[0], rows[1]
    tag = f"(pid_{pid}_"
    ded = sha = 0.0
    for name, value in zip(header[1:], values[1:]):
        if tag not in name:
            continue
        try:
            v = float(value)
        except ValueError:
            continue
        if name.endswith("Dedicated Usage"):
            ded += v
        elif name.endswith("Shared Usage"):
            sha += v
    return ded, sha


def find(name, since):
    """The newest process of that image name started at `since` or later (not one already running before)."""
    best = None
    for p in psutil.process_iter(["name", "create_time"]):
        if (p.info["name"] or "").lower() != name.lower() or (p.info["create_time"] or 0) < since:
            continue
        if best is None or p.info["create_time"] > best.info["create_time"]:
            best = p
    return best


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--name", required=True, help="process image name (radical.exe, Rubinite.exe)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--frames-tsv", type=Path, help="Radical's frames.tsv: its row count goes beside each sample")
    ap.add_argument("--log", type=Path, help="a log whose last line goes beside each sample (the capture's refcap.log)")
    ap.add_argument("--seconds", type=float, default=900)
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args()
    start = time.time()
    deadline = start + a.seconds
    proc = None
    while proc is None and time.time() < deadline:
        proc = find(a.name, start - 1)
        if proc is None:
            time.sleep(0.25)
    if proc is None:
        sys.exit(f"no {a.name} within {a.seconds} s")
    with a.out.open("w", encoding="utf-8") as f:
        f.write("time\tpid\tprivate_mib\tworking_set_mib\tgpu_dedicated_mib\tgpu_shared_mib\tmark\n")
        while time.time() < deadline:
            try:
                m = proc.memory_info()
            except psutil.Error:
                break
            ded, sha = gpu_usage(proc.pid)
            mark = ""
            if a.frames_tsv and a.frames_tsv.exists():
                with a.frames_tsv.open("rb") as ft:
                    mark = str(max(0, sum(1 for _ in ft) - 1))
            elif a.log and a.log.exists():
                lines = a.log.read_text(encoding="utf-8", errors="replace").splitlines()
                mark = lines[-1][:120].replace("\t", " ") if lines else ""
            mib = lambda b: "" if b is None else f"{b / 1048576:.1f}"
            f.write(f"{time.time():.2f}\t{proc.pid}\t{mib(m.private)}\t{mib(m.rss)}\t{mib(ded)}\t{mib(sha)}\t{mark}\n")
            f.flush()
            time.sleep(a.interval)


if __name__ == "__main__":
    main()
