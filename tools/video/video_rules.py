"""Stills for Rubinite's VideoPlayers, extracted at port build time (recovered/compat/RubVideo.cs plays them).

Radical has no video decoder, and the plan keeps it that way: a port-level stand-in (RubVideo) keeps the
VideoPlayer API's timing (Play, isPlaying, time, loopPointReached, started...) from each clip's length and shows a
few frames of the clip, a slideshow, where the VideoPlayer would draw. This tool makes those frames and the table
RubVideo reads:

  <out>/videos.tsv    the same, one tab-separated record a line: what RubVideo reads (videos.json is for people)
  <out>/videos.json   clips (length, frame rate, frame count, the stills and their times) and players (where each
                      scene's or prefab's VideoPlayer draws, its clip, play-on-awake, looping, time update mode)
  <out>/<clip>/NNN.jpg  the stills, one every --step seconds of the clip, --width wide

The clips are the game's own (VP8 WebM in the .resource files next to the serialized files); ffmpeg decodes them.
The table doesn't need ffmpeg: the clips' lengths come from the VideoClip assets (UnityPy), so without ffmpeg, or when
a clip fails to decode, that clip just has no stills and RubVideo keeps its timing (the Intro and tutorial windows
still run on schedule). Nothing here is committed: the output goes under work/ and is staged with the game
data (stage_data.py).

    python -I tools/video/video_rules.py [--game <install>] [--out work/video] [--step 2] [--width 640] [--quality 6]
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "scripts"))

# VideoRenderMode, VideoTimeUpdateMode: the values RubVideo understands.
RENDER_MODES = {0: "CameraFarPlane", 1: "CameraNearPlane", 2: "RenderTexture", 3: "MaterialOverride", 4: "APIOnly"}
# Demo-only scenes and clips skipped at export time (build index 13 = DemoEnd and its launch trailer).
SKIP_BUILD_INDICES = frozenset({13})
SKIP_CLIP_NAMES = frozenset({"Rubinite_Official Launch Trailer"})


def serialized_files(data_dir):
    names = []
    for n in os.listdir(data_dir):
        if n.endswith((".resS", ".resource")):
            continue
        if re.fullmatch(r"level\d+", n) or re.fullmatch(r"sharedassets\d+\.assets", n) or n == "resources.assets":
            names.append(n)
    return sorted(names, key=lambda n: (not n.startswith("level"), int(re.sub(r"\D", "", n) or 0), n))


def safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "clip"


class Files:
    """Reads the game's serialized files one at a time and resolves a PPtr across them."""

    def __init__(self, data_dir):
        import UnityPy  # the port's tools already need it (tools/textures)
        self.UnityPy = UnityPy
        self.data_dir = Path(data_dir)
        self.cache = {}

    def open(self, name):
        if name not in self.cache:
            env = self.UnityPy.load(str(self.data_dir / name))
            f = next(iter(env.files.values()))
            self.cache[name] = (f, {o.path_id: o for o in f.objects.values()})
        return self.cache[name]

    def resolve(self, name, pptr):
        """(file name, object) a PPtr in `name` points at, or (None, None)."""
        fid, pid = pptr["m_FileID"], pptr["m_PathID"]
        if not pid:
            return None, None
        f, _ = self.open(name)
        target = name if fid == 0 else os.path.basename(f.externals[fid - 1].path)
        if not (self.data_dir / target).is_file():
            return None, None
        _, objs = self.open(target)
        return target, objs.get(pid)


def go_path(objs, go_pid):
    parts = []
    while go_pid:
        go = objs[go_pid].read_typetree()
        parts.append(go["m_Name"])
        tr = None
        for c in go["m_Component"]:
            o = objs.get(c["component"]["m_PathID"])
            if o is not None and o.type.name in ("Transform", "RectTransform"):
                tr = o.read_typetree()
                break
        father = tr["m_Father"]["m_PathID"] if tr else 0
        go_pid = objs[father].read_typetree()["m_GameObject"]["m_PathID"] if father else 0
    return "/".join(reversed(parts))


def collect(data_dir):
    files = Files(data_dir)
    clips, players = {}, []
    for name in serialized_files(data_dir):
        f, objs = files.open(name)
        for o in objs.values():
            if o.type.name == "VideoClip":
                d = o.read_typetree()
                res = d["m_ExternalResources"]
                clips[(name, o.path_id)] = {
                    "name": d["m_Name"], "frameRate": float(d["m_FrameRate"]), "frameCount": int(d["m_FrameCount"]),
                    "width": int(d["Width"]), "height": int(d["Height"]),
                    "source": os.path.basename(res["m_Source"]), "offset": int(res["m_Offset"]), "size": int(res["m_Size"]),
                }
        for o in objs.values():
            if o.type.name != "VideoPlayer":
                continue
            build_index = int(name[5:]) if name.startswith("level") else -1
            if build_index in SKIP_BUILD_INDICES:
                continue
            d = o.read_typetree()
            entry = {
                "buildIndex": build_index,
                "path": go_path(objs, d["m_GameObject"]["m_PathID"]),
                "renderMode": int(d["m_RenderMode"]),
                "playOnAwake": bool(d["m_PlayOnAwake"]),
                "looping": bool(d["m_Looping"]),
                "timeUpdateMode": int(d["m_TimeUpdateMode"]),
                "playbackSpeed": float(d["m_PlaybackSpeed"]),
                "skipOnDrop": bool(d.get("m_SkipOnDrop", True)),
            }
            cfile, clip = files.resolve(name, d["m_VideoClip"])
            if clip is not None:
                entry["clipKey"] = (cfile, clip.path_id)
            _, rt = files.resolve(name, d["m_TargetTexture"])
            if rt is not None:
                entry["targetTexture"] = rt.read_typetree()["m_Name"]
            cam_file, cam = files.resolve(name, d["m_TargetCamera"])
            if cam is not None:
                _, cam_objs = files.open(cam_file)
                entry["targetCamera"] = go_path(cam_objs, cam.read_typetree()["m_GameObject"]["m_PathID"])
            players.append(entry)
    return clips, players


def extract_frames(data_dir, clip, out_dir, step, width, quality, ffmpeg):
    """The clip's stills at 0, step, 2*step... seconds; their file names (relative to out_dir's parent)."""
    length = clip["frameCount"] / clip["frameRate"] if clip["frameRate"] > 0 else 0.0
    folder = out_dir / safe(clip["name"])
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    with open(data_dir / clip["source"], "rb") as src:
        src.seek(clip["offset"])
        data = src.read(clip["size"])
    with tempfile.TemporaryDirectory() as tmp:
        movie = Path(tmp) / "clip.webm"
        movie.write_bytes(data)
        # fps=1/step keeps the frame shown at each step boundary (round down), so still i stands for [i*step, ...).
        cmd = [ffmpeg, "-v", "error", "-y", "-i", str(movie), "-vf",
               f"fps=1/{step}:round=down,scale={width}:-2:flags=area", "-q:v", str(quality),
               str(folder / "%03d.jpg")]
        subprocess.run(cmd, check=True)
    stills = sorted(p.name for p in folder.glob("*.jpg"))
    # ffmpeg numbers from 001; RubVideo reads them in order.
    return length, [f"{folder.name}/{n}" for n in stills]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="the game install (default: the pack's game.install)")
    ap.add_argument("--out", type=Path, help="output folder (default: work/video)")
    ap.add_argument("--step", type=float, default=2.0, help="seconds between stills (default 2)")
    ap.add_argument("--width", type=int, default=640, help="still width in pixels (default 640)")
    ap.add_argument("--quality", type=int, default=6, help="JPEG quality for ffmpeg's -q:v, 2 best .. 31 worst")
    ap.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    a = ap.parse_args()
    import locate  # noqa: E402
    game = Path(a.game) if a.game else Path(json.loads((locate.REPO / "recovered" / "game-pack.json")
                                                      .read_text(encoding="utf-8"))["game"]["install"])
    out = a.out or (locate.WORK / "video")
    print(json.dumps(export(game, out, a.step, a.width, a.quality, a.ffmpeg)["summary"]))


def tsv(table):
    """The table as RubVideo reads it, one tab-separated record a line (names never hold tabs or newlines):
      step    <seconds between stills>
      clip    <name> <length s> <still>,<still>,... <frame rate>
      player  <build index or -1> <GameObject path> <clip or -> <render mode> <target texture or -> <target camera
              path or -> <play on awake 0/1> <looping 0/1> <time update mode> <playback speed> <skip on drop 0/1>"""
    lines = [f"step\t{table['step']}"]
    for name, c in table["clips"].items():
        lines.append("\t".join(["clip", name, repr(round(c["length"], 4)), ",".join(c["stills"]),
                                repr(round(c.get("frameRate", 60.0), 4))]))
    for p in table["players"]:
        lines.append("\t".join(["player", str(p["buildIndex"]), p["path"], p.get("clip", "-"), str(p["renderMode"]),
                                p.get("targetTexture", "-"), p.get("targetCamera", "-"), str(int(p["playOnAwake"])),
                                str(int(p["looping"])), str(p["timeUpdateMode"]), repr(p["playbackSpeed"]),
                                str(int(p.get("skipOnDrop", True)))]))
    return "\n".join(lines) + "\n"


def export(game, out, step=2.0, width=640, quality=6, ffmpeg=None):
    """Writes out/videos.tsv, out/videos.json and the stills; returns the table (with a "summary"). Without ffmpeg
    (or for a clip ffmpeg fails on) the table is still written, with no stills for those clips."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    data_dir = Path(game) / "Rubinite_Data"
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    clips, players = collect(data_dir)
    used = {p["clipKey"] for p in players if "clipKey" in p}
    table = {"version": 1, "step": step, "clips": {}, "players": []}
    problems = []
    if not ffmpeg:
        problems.append("ffmpeg not found: no stills")
    for key, clip in sorted(clips.items(), key=lambda kv: kv[1]["name"]):
        if clip["name"] in SKIP_CLIP_NAMES:
            continue
        length = clip["frameCount"] / clip["frameRate"] if clip["frameRate"] > 0 else 0.0
        stills = []
        if ffmpeg:
            try:
                length, stills = extract_frames(data_dir, clip, out, step, width, quality, ffmpeg)
            except Exception as e:  # noqa: BLE001 - a clip without stills still keeps its timing
                problems.append(f"{clip['name']}: no stills ({type(e).__name__}: {e})")
        table["clips"][clip["name"]] = {"length": length, "frameRate": clip["frameRate"],
                                        "frameCount": clip["frameCount"], "width": clip["width"],
                                        "height": clip["height"], "stills": stills}
    for p in players:
        p = dict(p)
        key = p.pop("clipKey", None)
        if key is not None:
            p["clip"] = clips[key]["name"]
        p["renderModeName"] = RENDER_MODES.get(p["renderMode"], str(p["renderMode"]))
        table["players"].append(p)
    (out / "videos.json").write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")
    (out / "videos.tsv").write_text(tsv(table), encoding="utf-8")
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    kept_clips = {k for k, c in clips.items() if c["name"] not in SKIP_CLIP_NAMES}
    table["summary"] = {"clips": len(table["clips"]), "players": len(table["players"]),
                        "stills": sum(len(c["stills"]) for c in table["clips"].values()),
                        "bytes": size, "unused clips": len(kept_clips - used), "problems": problems}
    return table


if __name__ == "__main__":
    main()
