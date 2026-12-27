"""Stills for Rubinite's VideoPlayers, extracted at port build time (recovered/compat/RubVideo.cs plays them).

Radical has no video decoder, and the plan keeps it that way: a port-level stand-in (RubVideo) keeps the
VideoPlayer API's timing (Play, isPlaying, time, loopPointReached, started...) from each clip's length and shows a
few frames of the clip, a slideshow, where the VideoPlayer would draw. This tool makes those frames and the table
RubVideo reads:

  <out>/videos.tsv    the same, one tab-separated record a line: what RubVideo reads (videos.json is for people)
  <out>/videos.json   clips (length, frame rate, frame count, the stills and their times) and players (where each
                      scene's or prefab's VideoPlayer draws, its clip, play-on-awake, looping, time update mode)
  <out>/<clip>.rvid   the clip's stills packed into one indexed JPEG archive, one every --step seconds, --width wide

The clips are the game's own (VP8 WebM in the .resource files next to the serialized files); ffmpeg decodes them.
The table doesn't need ffmpeg: the clips' lengths come from the VideoClip assets (UnityPy), so without ffmpeg, or when
a clip fails to decode, that clip just has no stills and RubVideo keeps its timing (the Intro and tutorial windows
still run on schedule). Nothing here is committed: the output goes under work/ and is staged with the game
data (stage_data.py).

    python -I tools/video/video_rules.py [--game <install>] [--out work/video] [--step 0.083333] [--width 360] [--quality 6]
"""

import argparse
import json
import os
import re
import shutil
import struct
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

# Defaults sized for Rubinite's 13 short tutorial/skillbook loops (~102 s total): 12 fps at 360 px wide
# matches the FoucsTutorial RenderTexture's display size on Vita's 960x544 screen (720/1920 * 960 = 360 px),
# packed into one .rvid file per clip so ux0:'s 128 KiB cluster size doesn't multiply ~1,200 tiny JPEGs.
DEFAULT_STEP = round(1.0 / 12.0, 6)
DEFAULT_WIDTH = 360
DEFAULT_QUALITY = 6
RVID_MAGIC = b"RVID"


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


def pack_rvid(frame_paths, out_path):
    """Packs ordered JPEG files into an indexed RVID archive:
      [0..3]  b"RVID"
      [4..7]  uint32 little-endian frame count N
      [8..]   N * (uint32 offset, uint32 size)
      [...]   concatenated JPEG payloads
    """
    payloads = [Path(p).read_bytes() for p in frame_paths]
    count = len(payloads)
    offset = 8 + count * 8
    header = bytearray(struct.pack("<4sI", RVID_MAGIC, count))
    for blob in payloads:
        header.extend(struct.pack("<II", offset, len(blob)))
        offset += len(blob)
    with open(out_path, "wb") as f:
        f.write(header)
        for blob in payloads:
            f.write(blob)
    return count


def fps_expr(step):
    """Exact rational/integer fps string for ffmpeg when 1/step is an integer (e.g. 12 for 1/12)."""
    rate = 1.0 / step
    nearest = round(rate)
    if nearest > 0 and abs(rate - nearest) < 1e-4:
        return str(nearest)
    return f"1/{step}"


def remove_clip_outputs(out_dir, clip_name):
    """Removes any previous .rvid archive or legacy loose-still folder for a clip."""
    stem = safe(clip_name)
    legacy_folder = out_dir / stem
    if legacy_folder.is_dir():
        shutil.rmtree(legacy_folder)
    archive = out_dir / f"{stem}.rvid"
    if archive.exists():
        archive.unlink()


def extract_frames(data_dir, clip, out_dir, step, width, quality, ffmpeg):
    """The clip's stills at 0, step, 2*step... seconds, packed into <clip>.rvid; returns (length, [archive], count)."""
    length = clip["frameCount"] / clip["frameRate"] if clip["frameRate"] > 0 else 0.0
    stem = safe(clip["name"])
    remove_clip_outputs(out_dir, clip["name"])
    archive = out_dir / f"{stem}.rvid"
    with open(data_dir / clip["source"], "rb") as src:
        src.seek(clip["offset"])
        data = src.read(clip["size"])
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        movie = tmp_path / "clip.webm"
        movie.write_bytes(data)
        frames_dir = tmp_path / "frames"
        frames_dir.mkdir()
        # start_time=0:round=up maps pts=0 to still 0 and each still i to the latest source frame at or before i*step
        # (round=down shifted still 0 forward to ~step, e.g. frame 4/5 at 60 fps).
        cmd = [ffmpeg, "-v", "error", "-y", "-i", str(movie), "-vf",
               f"fps={fps_expr(step)}:start_time=0:round=up,scale={width}:-2:flags=area", "-q:v", str(quality),
               str(frames_dir / "%05d.jpg")]
        subprocess.run(cmd, check=True)
        jpgs = sorted(frames_dir.glob("*.jpg"))
        if not jpgs:
            return length, [], 0
        count = pack_rvid(jpgs, archive)
    return length, [archive.name], count


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="the game install (default: the pack's game.install)")
    ap.add_argument("--out", type=Path, help="output folder (default: work/video)")
    ap.add_argument("--step", type=float, default=DEFAULT_STEP,
                    help=f"seconds between stills (default {DEFAULT_STEP}, 12 fps)")
    ap.add_argument("--width", type=int, default=DEFAULT_WIDTH,
                    help=f"still width in pixels (default {DEFAULT_WIDTH})")
    ap.add_argument("--quality", type=int, default=DEFAULT_QUALITY,
                    help=f"JPEG quality for ffmpeg's -q:v, 2 best .. 31 worst (default {DEFAULT_QUALITY})")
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
      clip    <name> <length s> <archive.rvid or still,still,...> <frame rate>
      player  <build index or -1> <GameObject path> <clip or -> <render mode> <target texture or -> <target camera
              path or -> <play on awake 0/1> <looping 0/1> <time update mode> <playback speed> <skip on drop 0/1>"""
    lines = [f"step\t{round(table['step'], 6)}"]
    for name, c in table["clips"].items():
        lines.append("\t".join(["clip", name, repr(round(c["length"], 4)), ",".join(c["stills"]),
                                repr(round(c.get("frameRate", 60.0), 4))]))
    for p in table["players"]:
        lines.append("\t".join(["player", str(p["buildIndex"]), p["path"], p.get("clip", "-"), str(p["renderMode"]),
                                p.get("targetTexture", "-"), p.get("targetCamera", "-"), str(int(p["playOnAwake"])),
                                str(int(p["looping"])), str(p["timeUpdateMode"]), repr(p["playbackSpeed"]),
                                str(int(p.get("skipOnDrop", True)))]))
    return "\n".join(lines) + "\n"


def export(game, out, step=DEFAULT_STEP, width=DEFAULT_WIDTH, quality=DEFAULT_QUALITY, ffmpeg=None, *, frame_jobs=None):
    """Writes out/videos.tsv, out/videos.json and the packed .rvid archives; returns the table (with a "summary").
    Without ffmpeg (or for a clip ffmpeg fails on) the table is still written, with no stills for those clips.
    ffmpeg=None finds it on PATH; ffmpeg=False makes the table without stills. With frame_jobs, defer decoding
    to the browser and record the exact source ranges for the archives named in the table."""
    if ffmpeg is None and frame_jobs is None:
        ffmpeg = shutil.which("ffmpeg")
    data_dir = Path(game) / "Rubinite_Data"
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    clips, players = collect(data_dir)
    used = {p["clipKey"] for p in players if "clipKey" in p}
    table = {"version": 2, "step": step, "clips": {}, "players": []}
    problems = []
    if not ffmpeg and frame_jobs is None:
        problems.append("ffmpeg not found: no stills")
    for key, clip in sorted(clips.items(), key=lambda kv: kv[1]["name"]):
        if clip["name"] in SKIP_CLIP_NAMES:
            continue
        length = clip["frameCount"] / clip["frameRate"] if clip["frameRate"] > 0 else 0.0
        stills, still_count = [], 0
        if frame_jobs is not None:
            archive = safe(clip["name"]) + ".rvid"
            stills = [archive]
            rate = fps_expr(step)
            frame_jobs.append({**clip, "archive": archive, "outputWidth": width,
                               "fps": int(rate) if rate.isdigit() else 1.0 / step})
        elif ffmpeg:
            try:
                length, stills, still_count = extract_frames(data_dir, clip, out, step, width, quality, ffmpeg)
            except Exception as e:  # noqa: BLE001 - a clip without stills still keeps its timing
                remove_clip_outputs(out, clip["name"])
                problems.append(f"{clip['name']}: no stills ({type(e).__name__}: {e})")
        else:
            remove_clip_outputs(out, clip["name"])
        table["clips"][clip["name"]] = {"length": length, "frameRate": clip["frameRate"],
                                        "frameCount": clip["frameCount"], "width": clip["width"],
                                        "height": clip["height"], "stills": stills, "stillCount": still_count}
    for p in players:
        p = dict(p)
        key = p.pop("clipKey", None)
        if key is not None:
            p["clip"] = clips[key]["name"]
        p["renderModeName"] = RENDER_MODES.get(p["renderMode"], str(p["renderMode"]))
        table["players"].append(p)
    (out / "videos.json").write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8", newline="\n")
    (out / "videos.tsv").write_text(tsv(table), encoding="utf-8", newline="\n")
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    kept_clips = {k for k, c in clips.items() if c["name"] not in SKIP_CLIP_NAMES}
    table["summary"] = {"clips": len(table["clips"]), "players": len(table["players"]),
                        "stills": sum(c.get("stillCount", len(c["stills"])) for c in table["clips"].values()),
                        "bytes": size, "unused clips": len(kept_clips - used), "problems": problems}
    return table


if __name__ == "__main__":
    main()
