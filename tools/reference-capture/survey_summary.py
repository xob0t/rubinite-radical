"""Summaries of the survey runs (docs/survey-2026-12.md): one line per scene and the details behind it.

    python -I tools/reference-capture/survey_summary.py <survey dir> [--frames-py <Radical>/tools/frames.py]
        [--window 2400-3900]

<survey dir> holds one folder per scene, each a Radical run's --work folder (run/radical.log, run/icall-report.txt,
run/frames.tsv). For each scene: whether the warp's level loaded (and at which frame), the active scene at the end,
managed exceptions (distinct, with the top ones), script messages that threw, stubbed icalls the run called, the
warning and error lines grouped (numbers folded), MonoBehaviours with missing scripts, frame times over a window
(--window; the first round's play window 2400-3900 by default, round 2's idle runs use 1000-2400) and the last RubTrace
state line. Prints Markdown.
"""

import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

PLAY = (2400, 3900)
SKIP_LINES = ("test-calls", "RUB_TRACE")


def section(lines, title_prefix):
    """The lines under a report heading (title line, a dashed line, then the body up to the first blank line)."""
    for i, l in enumerate(lines):
        if l.startswith(title_prefix):
            out = []
            for m in lines[i + 2:]:
                if not m.strip():
                    break
                out.append(m)
            return l, out
    return None, []


def summarize(scene_dir, frames_py, window=PLAY):
    s = {"scene": scene_dir.name}
    log = (scene_dir / "run" / "radical.log")
    rep = (scene_dir / "run" / "icall-report.txt")
    if not log.is_file() or not rep.is_file():
        s["error"] = "no run"
        return s
    text = log.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    m = re.search(r"LoadScene\(\d+ '" + re.escape(scene_dir.name) + r"'.*?\[frame (\d+)\]", text)
    s["loaded"] = int(m.group(1)) if m else None
    rl = rep.read_text(encoding="utf-8", errors="replace").splitlines()
    m = re.search(r"end of run: active scene '([^']*)'", "\n".join(rl))
    s["end_scene"] = m.group(1) if m else "?"
    m = re.search(r"Frames completed: (\d+)", "\n".join(rl))
    s["frames"] = int(m.group(1)) if m else 0
    head, body = section(rl, "Managed exceptions")
    m = re.search(r"\((\d+) distinct\)", head or "")
    s["exceptions"] = int(m.group(1)) if m else 0
    s["exception_lines"] = [b.strip() for b in body if b.strip()][:6]
    head, body = section(rl, "Icalls called")
    m = re.search(r"\((\d+): (\d+) implemented, (\d+) stubbed\)", head or "")
    s["icalls"] = tuple(int(x) for x in m.groups()) if m else (0, 0, 0)
    s["stubs"] = [(int(c), n) for k, c, n in re.findall(r"^\s*\d+\s+(STUB\S*)\s+(\d+)\s+(\S+)", "\n".join(body), re.M)]
    head, body = section(rl, "Script messages run")
    threw = []
    for b in body:
        t = b.split()
        if len(t) >= 3 and t[-1].isdigit() and t[-2].isdigit() and int(t[-1]) > 0:
            threw.append((int(t[-1]), t[0]))
    s["threw"] = sorted(threw, reverse=True)
    groups = Counter()
    for l in lines:
        if not l[:2] in ("W ", "E ") or any(k in l for k in SKIP_LINES):
            continue
        groups[re.sub(r"\d+(\.\d+)?", "N", l[2:].strip())] += 1
    s["warnings"] = groups.most_common(10)
    s["missing"] = Counter(m.group(1) for m in re.finditer(r"MonoBehaviour with a missing script \(([^)]*)\)", text))
    tr = [l for l in lines if "RUB_TRACE f=" in l]
    s["trace"] = tr[-1].split("RUB_TRACE ", 1)[1][:240] if tr else ""
    tsv = scene_dir / "run" / "frames.tsv"
    s["timing"] = ""
    if frames_py and tsv.is_file():
        out = subprocess.run([sys.executable, "-I", frames_py, str(tsv), f"{window[0]}-{window[1]}"], capture_output=True,
                             text=True).stdout
        m = re.search(r"work p50 ([\d.]+) p99 ([\d.]+) max ([\d.]+)", out)
        if m:
            s["timing"] = f"p50 {m.group(1)} / p99 {m.group(2)} / max {m.group(3)} ms"
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("survey", type=Path)
    ap.add_argument("--frames-py", help="Radical's tools/frames.py, for the frame-time column")
    ap.add_argument("--window", default=f"{PLAY[0]}-{PLAY[1]}", help="frames for the frame-time column, a-b")
    a = ap.parse_args()
    window = tuple(int(x) for x in a.window.split("-"))
    sys.stdout.reconfigure(encoding="utf-8")
    rows = [summarize(d, a.frames_py, window) for d in sorted(a.survey.iterdir()) if d.is_dir()]
    print(f"| Scene | Loads (frame) | Active at end | Exceptions | Missing scripts | Stubbed icalls called | Threw | "
          f"Frame time, frames {window[0]}-{window[1]} |")
    print("|---|---|---|---|---|---|---|---|")
    for s in rows:
        if "error" in s:
            print(f"| {s['scene']} | {s['error']} | | | | | | |")
            continue
        print(f"| {s['scene']} | {s['loaded'] if s['loaded'] is not None else 'no'} | {s['end_scene']} | "
              f"{s['exceptions']} | {sum(s['missing'].values())} | {s['icalls'][2]} of {s['icalls'][0]} | {len(s['threw'])} | "
              f"{s['timing']} |")
    for s in rows:
        if "error" in s:
            continue
        print(f"\n### {s['scene']}\n")
        print(f"- Last trace: `{s['trace']}`")
        if s["exception_lines"]:
            print("- Exceptions:")
            for e in s["exception_lines"]:
                print(f"  - `{e[:200]}`")
        if s["threw"]:
            print("- Threw: " + ", ".join(f"{n} ({c})" for c, n in s["threw"][:8]))
        if s["missing"]:
            print("- Missing scripts: " + ", ".join(f"{n} ({c})" for n, c in s["missing"].most_common(8)))
        if s["stubs"]:
            print("- Stubs called: " + ", ".join(f"{n} ({c})" for c, n in sorted(s["stubs"], reverse=True)[:10]))
        if s["warnings"]:
            print("- Warnings and errors:")
            for w, c in s["warnings"]:
                print(f"  - {c} x `{w[:180]}`")


if __name__ == "__main__":
    main()
