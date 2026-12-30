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
import collections
import gc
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


def _close_env(env):
    files = getattr(env, "files", None)
    if not isinstance(files, dict):
        return
    for item in files.values():
        reader = getattr(item, "reader", item)
        dispose = getattr(reader, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:  # noqa: BLE001
                pass
        else:
            stream = getattr(reader, "stream", None)
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass


def _target_pptr(data_dir, name, sf, pptr):
    """Resolves a PPtr to `(target_file_name, path_id)` without opening the target file."""
    fid, pid = pptr["m_FileID"], pptr["m_PathID"]
    if not pid:
        return None, 0
    target = name if fid == 0 else os.path.basename(sf.externals[fid - 1].path)
    if not (data_dir / target).is_file():
        return None, 0
    return target, pid


def _clip_record(d):
    res = d["m_ExternalResources"]
    return {
        "name": d["m_Name"], "frameRate": float(d["m_FrameRate"]), "frameCount": int(d["m_FrameCount"]),
        "width": int(d["Width"]), "height": int(d["Height"]),
        "source": os.path.basename(res["m_Source"]), "offset": int(res["m_Offset"]), "size": int(res["m_Size"]),
    }


def _scan_serialized_file(data_dir, name, clips, players, pending_clips, need_rt, pending_rt, need_cam, pending_cam):
    import UnityPy

    env = UnityPy.load(str(data_dir / name))
    try:
        f = next(iter(env.files.values()))
        objs = f.objects
        for o in objs.values():
            if o.type.name == "VideoClip":
                clips[(name, o.path_id)] = _clip_record(o.read_typetree())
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
            cfile, cpid = _target_pptr(data_dir, name, f, d["m_VideoClip"])
            if cfile is not None:
                pending_clips.append((entry, cfile, cpid))
            rt_file, rt_pid = _target_pptr(data_dir, name, f, d["m_TargetTexture"])
            if rt_file == name:
                rt = objs.get(rt_pid)
                if rt is not None:
                    entry["targetTexture"] = rt.read_typetree()["m_Name"]
            elif rt_file is not None:
                need_rt[rt_file].add(rt_pid)
                pending_rt.append((entry, rt_file, rt_pid))
            cam_file, cam_pid = _target_pptr(data_dir, name, f, d["m_TargetCamera"])
            if cam_file == name:
                cam = objs.get(cam_pid)
                if cam is not None:
                    entry["targetCamera"] = go_path(objs, cam.read_typetree()["m_GameObject"]["m_PathID"])
            elif cam_file is not None:
                need_cam[cam_file].add(cam_pid)
                pending_cam.append((entry, cam_file, cam_pid))
            players.append(entry)
    finally:
        _close_env(env)


def _scan_external_file(data_dir, target, need_rt, need_cam, need_clip, clips, rt_names, cam_paths, extra_clips):
    import UnityPy

    env = UnityPy.load(str(data_dir / target))
    try:
        f = next(iter(env.files.values()))
        objs = f.objects
        for pid in need_rt.get(target, ()):
            rt = objs.get(pid)
            if rt is not None:
                rt_names[(target, pid)] = rt.read_typetree()["m_Name"]
        for pid in need_cam.get(target, ()):
            cam = objs.get(pid)
            if cam is not None:
                cam_paths[(target, pid)] = go_path(objs, cam.read_typetree()["m_GameObject"]["m_PathID"])
        for pid in need_clip.get(target, ()):
            o = objs.get(pid)
            if o is not None and o.type.name == "VideoClip":
                clips[(target, pid)] = _clip_record(o.read_typetree())
                extra_clips.add((target, pid))
    finally:
        _close_env(env)


def collect(data_dir):
    """Streams one serialized file at a time (releasing each UnityPy environment before opening the next) so
    browser Pyodide heaps never hold all serialized files simultaneously."""
    data_dir = Path(data_dir)
    clips, players = {}, []
    pending_clips = []
    need_rt = collections.defaultdict(set)
    need_cam = collections.defaultdict(set)
    pending_rt = []
    pending_cam = []

    names = serialized_files(data_dir)
    for i, name in enumerate(names):
        _scan_serialized_file(data_dir, name, clips, players, pending_clips, need_rt, pending_rt, need_cam, pending_cam)
        if (i + 1) % 8 == 0:
            gc.collect()

    # Check clip references against scanned VideoClips; only open unvisited external files if needed.
    need_clip = collections.defaultdict(set)
    for entry, cfile, cpid in pending_clips:
        if (cfile, cpid) in clips:
            entry["clipKey"] = (cfile, cpid)
        else:
            need_clip[cfile].add(cpid)

    ext_files = sorted(set(need_rt) | set(need_cam) | set(need_clip))
    rt_names = {}
    cam_paths = {}
    extra_clips = set()
    for target in ext_files:
        _scan_external_file(data_dir, target, need_rt, need_cam, need_clip, clips, rt_names, cam_paths, extra_clips)

    for entry, cfile, cpid in pending_clips:
        if "clipKey" not in entry and (cfile, cpid) in extra_clips:
            entry["clipKey"] = (cfile, cpid)
    for entry, rt_file, rt_pid in pending_rt:
        if (rt_file, rt_pid) in rt_names:
            entry["targetTexture"] = rt_names[(rt_file, rt_pid)]
    for entry, cam_file, cam_pid in pending_cam:
        if (cam_file, cam_pid) in cam_paths:
            entry["targetCamera"] = cam_paths[(cam_file, cam_pid)]

    gc.collect()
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
