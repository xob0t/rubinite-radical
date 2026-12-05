"""Side-by-side images of a Radical run's shots and the real game's reference shots (docs/reference-capture.md).

    python -I tools/reference-capture/compare.py --radical-shots <RADICAL_RENDER_PROBE_DIR> --label <name> \
        [--route r6.txt] [--ref <reference folder>] [--pair <radical png>=<reference file>:<name> ...]

For each reference shot in <ref>/index.json that has a Radical frame (and, with --route, came from that route), it
pairs Radical's shot-<frame>-backbuffer.png with the reference: Radical left, the real game right, each at half size,
with a caption. --pair adds pairs matched by eye (the same place reached at different times). Output:
<ref>/compare/<label>/<scene>-<name>.png and an overview sheet.png. Needs Pillow.
"""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import Anchors, default_out, parse_radical_log  # noqa: E402

HALF = (960, 540)
CAPTION = 28


def same_time(m, fps, pace):
    """Whether a reference shot ran on Radical's clock: captured at `fps` (Time.captureFramerate, the simulation rate:
    RADICAL_FIXED_DT=50 is 50) with the wall clock paced at `pace` (so unscaled time keeps step). Shots from before the
    index recorded them were captured at fps 50, pace 100. `pace` 0: any pace."""
    return m.get("fps", 50) == fps and (not pace or m.get("pace", 100) == pace)


def drift_note(m, fps):
    """A warning when the real game's native wall clock had drifted more than half a frame from game time since the
    shot's anchor: something on unscaled time that isn't managed code (an Animator or ParticleSystem in an unscaled
    mode) may be ahead of Radical there. None when within half a frame, or not measured."""
    d = m.get("unscaled_drift_s")
    if d is None or abs(d) <= 0.5 / fps:
        return None
    return f"native unscaled clock {d:+.3f} s ({d * fps:+.1f} frames) off game time since {m.get('anchor')}"


def side_by_side(radical, ref, caption):
    out = Image.new("RGB", (HALF[0] * 2, HALF[1] + CAPTION), (24, 24, 24))
    for i, path in enumerate((radical, ref)):
        if path and Path(path).is_file():
            out.paste(Image.open(path).convert("RGB").resize(HALF, Image.LANCZOS), (i * HALF[0], CAPTION))
    d = ImageDraw.Draw(out)
    d.text((8, 7), "Radical  |  " + caption, fill=(230, 230, 230))
    d.text((HALF[0] + 8, 7), "real Rubinite", fill=(230, 230, 230))
    d.line([(HALF[0], CAPTION), (HALF[0], CAPTION + HALF[1])], fill=(255, 0, 255), width=2)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--radical-shots", type=Path, required=True)
    ap.add_argument("--label", required=True, help="output subfolder, e.g. radical-<sha>-r6")
    ap.add_argument("--ref", type=Path, default=default_out())
    ap.add_argument("--route", help="only reference shots taken on this route (file name)")
    ap.add_argument("--fps", type=int, default=50,
                    help="only reference shots simulated at this rate (Time.captureFramerate; default 50 = "
                         "RADICAL_FIXED_DT=50)")
    ap.add_argument("--pace", type=int,
                    help="only reference shots captured at this wall-clock pace (default: --fps; shots from before "
                         "the index recorded it were paced at 100), 0 for any")
    ap.add_argument("--radical-log", help="the Radical run's radical.log: pair by scene load + offset (default: by "
                                          "the Radical frame recorded in the index)")
    ap.add_argument("--frames-only", action="store_true",
                    help="print the Radical frames this run needs shots at (RADICAL_RENDER_SHOT) and stop")
    ap.add_argument("--pair", action="append", default=[], help="<radical png>=<reference file>:<name>")
    a = ap.parse_args()

    index = json.loads((a.ref / "index.json").read_text(encoding="utf-8"))["shots"]
    pace = a.fps if a.pace is None else a.pace
    index = {k: m for k, m in index.items() if same_time(m, a.fps, pace)}
    loads = {}
    if a.radical_log:
        for lf, anchor, _, _ in Anchors(parse_radical_log(a.radical_log)).points:
            loads[anchor] = lf

    def radical_frame(m):
        if a.radical_log and m.get("anchor") in loads:
            return loads[m["anchor"]] + m["offset"]
        return m.get("radical_frame")

    if a.frames_only:
        frames = sorted({radical_frame(m) for m in index.values() if radical_frame(m) is not None
                         and (not a.route or m.get("route") == Path(a.route).name)})
        print(",".join(map(str, frames)))
        return
    out_dir = a.ref / "compare" / a.label
    out_dir.mkdir(parents=True, exist_ok=True)
    made = []
    for name, m in sorted(index.items(), key=lambda kv: (radical_frame(kv[1]) or 0)):
        f = radical_frame(m)
        if f is None or (a.route and m.get("route") != Path(a.route).name):
            continue
        radical = a.radical_shots / f"shot-{f}-backbuffer.png"
        if not radical.is_file():
            continue
        note = ""
        if m.get("unity_active_scene") and m["unity_active_scene"] != m["scene"]:
            note = f"  [real game already in {m['unity_active_scene']}]"
        drift = drift_note(m, a.fps)
        if drift:
            note += f"  [{drift}]"
            print(f"warning: {name}: {drift}", file=sys.stderr)
        caption = (f"{m['scene']}: Radical frame {f} / real frame {m.get('unity_frame')} "
                   f"({m['anchor']} +{m['offset']}){note}")
        dst = out_dir / (name.replace("/", "-"))
        side_by_side(radical, a.ref / name, caption).save(dst)
        made.append(dst)
    for spec in a.pair:
        left, rest = spec.split("=", 1)
        ref_name, label = rest.rsplit(":", 1)
        m = index.get(ref_name, {})
        caption = f"matched by place: {Path(left).name} vs {ref_name} (real frame {m.get('unity_frame')})"
        dst = out_dir / f"pair-{label}.png"
        side_by_side(Path(left), a.ref / ref_name, caption).save(dst)
        made.append(dst)
    if not made:
        sys.exit("no pairs: check --radical-shots and --route")
    # Overview: every pair at a quarter of its size.
    tw, th = HALF[0] // 2, (HALF[1] + CAPTION) // 4
    cols = 3
    sheet = Image.new("RGB", (tw * 2 * cols, th * 2 * ((len(made) + cols - 1) // cols)), "white")
    for i, p in enumerate(made):
        im = Image.open(p).resize((tw * 2, th * 2))
        sheet.paste(im, ((i % cols) * tw * 2, (i // cols) * th * 2))
    sheet.save(out_dir / "sheet.png")
    print(f"{len(made)} side-by-side image(s) in {out_dir}")


if __name__ == "__main__":
    main()
