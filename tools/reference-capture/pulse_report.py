"""Per-pulse outcomes in a reference capture's pulses.log (capture.py --pulses, RefCapture/PulseWatch.cs).

usage: python -I tools/reference-capture/pulse_report.py <run>/pulses.log <fps> --tsv <pulse list> \
           [--max-width-ms 33.4] [--excerpts out.txt]

Entry pulses (t0 = 0): every state entry (ENTER, a new transition target) of a clip with one, for targets that exist under
that Animator: the target's activeSelf before, what happened on the entry frame and the next two (OnEnable/OnDisable from
the Animator, FMOD plays, AttackTrigger hits).
Mid pulses: every logged frame of a state whose step (t - dt*speed, t] covers the window: "jumped" when the step starts
before t0 and ends at or after t1 (no sample inside), "sampled" when the frame's time is inside [t0, t1).
"""
import argparse
import collections
import re

ap = argparse.ArgumentParser()
ap.add_argument("log")
ap.add_argument("fps", type=float)
ap.add_argument("--tsv", required=True, help="the pulse list the capture watched (capture.py --pulses)")
ap.add_argument("--max-width-ms", type=float, default=33.4)
ap.add_argument("--excerpts")
ap.add_argument("--per-excerpt", type=int, default=2)
a = ap.parse_args()
dt = 1.0 / a.fps

specs = collections.defaultdict(list)
for line in open(a.tsv, encoding="utf-8"):
    if line.startswith("#"):
        continue
    clip, path, attr, t0, t1, v = line.rstrip("\n").split("\t")[:6]
    if (float(t1) - float(t0)) * 1000 <= a.max_width_ms:
        specs[clip].append((path, attr, float(t0), float(t1), v == "1"))

raw = []
for l in open(a.log, encoding="utf-8"):
    if "\t" not in l or l.startswith("\t"):
        continue
    f, s = l.rstrip("\n").split("\t", 1)
    if re.fullmatch(r"-?\d+", f):
        raw.append((int(f), s))
by_frame = collections.defaultdict(list)
for f, s in raw:
    by_frame[f].append(s)

targets = set()
for l in open(a.log, encoding="utf-8"):
    m = re.match(r"\t  target (.+?) \[", l)
    if m:
        targets.add(m.group(1))

# PulseWatch.LateTick lines.
anim_re = re.compile(r"^anim (.+?) L(\d+) (ENTER |FROMNEXT )?(\S+) h (-?\d+) nt (\S+) t (\S+) len (\S+) spd (\S+)( loop)?(.*)$")
next_re = re.compile(r"\| trans nt (\S+) dur (\S+?)( NEW)? -> (\S+) h (-?\d+) nt (\S+) t (\S+) len (\S+) spd (\S+)( loop)?")

active = {}  # target -> activeSelf (from state lines, in log order)
state_re = re.compile(r"^state (.+?) \[(.*?)\] -> \[(.*?)\]")
for l in open(a.log, encoding="utf-8"):
    m = re.match(r"\t  target (.+?) \[self (\d)", l)
    if m:
        active.setdefault(m.group(1), m.group(2) == "1")

entry = collections.defaultdict(collections.Counter)
mid = collections.defaultdict(collections.Counter)
ex = collections.defaultdict(list)
speeds = collections.Counter()
self_before = {}


def ev(frame, tgt):
    out = []
    for s in by_frame.get(frame, []):
        if tgt not in s:
            continue
        if s.startswith("probe OnEnable"):
            out.append("E" if "caller native" in s else "E(script)")
        elif s.startswith("probe OnDisable"):
            out.append("D" if "caller native" in s else "D(script)")
        elif s.startswith("fmod Play done"):
            continue
        elif s.startswith("fmod"):
            out.append("fmod")
        elif s.startswith("hit "):
            out.append("hit")
    return "".join(x if len(x) == 1 else "[" + x + "]" for x in out) or "-"


def excerpt(key, frames, tgt, anim):
    if len(ex[key]) >= a.per_excerpt:
        return
    lines = []
    for f in frames:
        for s in by_frame.get(f, []):
            if tgt in s or (s.startswith("anim " + anim + " ")):
                lines.append(f"{f}\t{s[:360]}")
    ex[key].append(lines)


# Walk frames in order, keeping each target's activeSelf current.
frames = sorted(by_frame)
for f in frames:
    # entries first use the state *before* this frame's state lines
    for s in by_frame[f]:
        m = anim_re.match(s)
        if not m:
            continue
        animator, layer, tag, clips, h, nt, t, length, spd, loop, rest = m.groups()
        roles = [(clips, float(t), float(length), float(spd), bool(loop), (tag or "").strip() == "ENTER")]
        nm = next_re.search(rest or "")
        if nm:
            roles.append((nm.group(4), float(nm.group(7)), float(nm.group(8)), float(nm.group(9)), bool(nm.group(10)), bool(nm.group(3))))
        for cl, tt, ln, sp, lp, entered in roles:
            speeds[(cl.split("*")[0], sp)] += 1
            for cn in dict.fromkeys(c.split("*")[0] for c in cl.split("+")):
                for path, attr, t0, t1, v in specs.get(cn, []):
                    tgt = animator + "/" + path if path else animator
                    if tgt not in targets:
                        continue
                    w = round((t1 - t0) * 1000, 1)
                    if t0 < 1e-6 and entered:
                        before = active.get(tgt)
                        key = (cn, path, attr, "entry", "ON" if v else "OFF", w)
                        outcome = f"before={'on' if before else 'off'} t={tt:.4f} f0:{ev(f, tgt)} f1:{ev(f + 1, tgt)} f2:{ev(f + 2, tgt)}"
                        entry[key][outcome] += 1
                        excerpt(key + (outcome,), [f - 1, f, f + 1, f + 2], tgt, animator)
                    elif t0 >= 1e-6 and not entered and ln > 0:
                        prev = tt - dt * sp
                        cur = tt
                        # loop: bring the window to the cycle of `cur`
                        k = 0.0
                        if lp:
                            k = (cur // ln) * ln
                        a0, a1 = k + t0, k + t1
                        if lp and prev >= a1:
                            continue
                        E = 2e-4
                        if prev > a1 + E or cur < a0 - E:
                            continue
                        if prev < a0 - E and cur > a1 + E:
                            kind = "jumped"
                        elif a0 + E <= cur < a1 - E:
                            kind = "sampled"
                        elif abs(cur - a1) <= E:
                            kind = "sample-at-t1"
                        elif abs(cur - a0) <= E:
                            kind = "sample-at-t0"
                        else:
                            continue
                        key = (cn, path, attr, "mid", "ON" if v else "OFF", w)
                        outcome = f"{kind} step {prev:.4f}->{cur:.4f} f0:{ev(f, tgt)} f1:{ev(f + 1, tgt)}"
                        outcome = re.sub(r"step \S+", "", outcome)
                        mid[key][outcome] += 1
                        excerpt(key + (outcome,), [f - 1, f, f + 1], tgt, animator)
    for s in by_frame[f]:
        m = state_re.match(s)
        if m:
            active[m.group(1)] = " self 1" in " " + m.group(3) or m.group(3).startswith("self 1")

print(f"# {a.log} at {a.fps:g} fps (dt {dt * 1000:.1f} ms); events: E=OnEnable D=OnDisable (from the Animator), fmod=emitter Play, hit=AttackTrigger.Hit")
print("## entry pulses (state entries; target activeSelf before; events on the entry frame f0 and the next two)")
for key in sorted(entry):
    print(" ".join(map(str, key)))
    for o, n in entry[key].most_common():
        print(f"    {n:4d}  {o}")
print("## mid-clip pulses (frames whose step covers the window)")
for key in sorted(mid):
    print(" ".join(map(str, key)))
    for o, n in mid[key].most_common():
        print(f"    {n:4d}  {o}")
odd = {k: n for k, n in speeds.items() if abs(k[1] - 1) > 1e-6}
print("## state speeds other than 1:", odd if odd else "none")
if a.excerpts:
    with open(a.excerpts, "w", encoding="utf-8") as fh:
        for key, lists in ex.items():
            fh.write("## " + " | ".join(map(str, key)) + "\n")
            for ls in lists:
                fh.write("\n".join(ls) + "\n--\n")
