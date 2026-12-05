"""Writes an aimed input script for Radical's RADICAL_INPUT_SCRIPT: a base route's events before <cut>, then a list of
actions, with the mouse re-aimed every 10 frames at the target (the boss, else the training dummy). The aim comes
from the RubTrace positions (recovered/compat/RubTrace.cs) of an earlier run of the same route, so iterate: run,
re-stage from that run's log, run again. With RADICAL_FIXED_DT the positions repeat until the route changes.

    python -I scripts/input/stage_route.py <base route> <cut> <actions file> <out> [earlier radical.log]

Actions file, one per line ('#' comments):
    <frame> key <Key> <frames held>          e.g. 4290 key S 30
    <frame> tap <Key>                        3-frame tap
    <frame> taps <Key> <every> <until>       repeated taps
    <frame> click <every> <until>            left-button clicks (attacks)
    <frame> hold <button> <frames>           a mouse button held (1 = right: Focus)
    <frame> aim <until>                      re-aim at the target every 10 frames until <until>
    <frame> end

tools/reference-capture/routes/beast-fight.txt came from an empty base and these actions, three iterations with RADICAL_FIXED_DT=50:
    2470 aim 7400
    2480 click 15 7400
    2495 taps Space 45 7400
    3900 taps R 1200 7400
    7400 end
"""
import math
import re
import sys

base, cut, actions, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
log = sys.argv[5] if len(sys.argv) > 5 else None
pos = {}
if log:
    for line in open(log, encoding="utf-8", errors="replace"):
        if "RUB_TRACE f=" not in line:
            continue
        f = int(re.search(r"f=(\d+)", line).group(1))
        p = re.search(r"player=\((-?[\d.]+),(-?[\d.]+)\)", line)
        t = re.search(r"boss=\S+ \((-?[\d.]+),(-?[\d.]+)\)", line) or re.search(r"dummy=\((-?[\d.]+),(-?[\d.]+)\)", line)
        if p and t:
            pos[f] = ((float(p.group(1)), float(p.group(2))), (float(t.group(1)), float(t.group(2))))
frames = sorted(pos)


def aim(f):
    if not frames:
        return 1.0, 0.0
    b = min(frames, key=lambda x: abs(x - f))
    (px, py), (tx, ty) = pos[b]
    dx, dy = tx - px, ty - py
    n = math.hypot(dx, dy) or 1.0
    return dx / n, dy / n


ev = []
for raw in open(base).read().split("\n"):
    line = raw.split("#", 1)[0].strip()
    if line and not line.endswith(" end") and int(line.split()[1]) < cut:
        ev.append(line)
for raw in open(actions).read().split("\n"):
    line = raw.split("#", 1)[0].strip()
    if not line:
        continue
    t = line.split()
    f, verb = int(t[0]), t[1]
    if verb == "key":
        ev += [f"frame {f} down {t[2]}", f"frame {f + int(t[3])} up {t[2]}"]
    elif verb == "tap":
        ev.append(f"frame {f} tap {t[2]} 3")
    elif verb == "taps":
        ev += [f"frame {g} tap {t[2]} 3" for g in range(f, int(t[4]), int(t[3]))]
    elif verb == "click":
        for g in range(f, int(t[3]), int(t[2])):
            ev += [f"frame {g} mousedown 0", f"frame {g + 3} mouseup 0"]
    elif verb == "hold":
        ev += [f"frame {f} mousedown {t[2]}", f"frame {f + int(t[3])} mouseup {t[2]}"]
    elif verb == "aim":
        for g in range(f, int(t[2]), 10):
            dx, dy = aim(g)
            ev.append(f"frame {g} mouse {int(960 + 300 * dx)} {int(540 + 300 * dy)}")
    elif verb == "end":
        ev.append(f"frame {f} end")
ev.sort(key=lambda e: int(e.split()[1]))
open(out, "w", newline="\n").write("\n".join(ev) + "\n")
print(f"{len(ev)} events, aim from {len(frames)} traced frames")
