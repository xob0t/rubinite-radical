"""Builds Rubinite's texture substitution pack for the PS Vita (Radical's docs/texture-subst.md; this repo's
docs/vita.md, "Textures"): every Texture2D in the user's Rubinite_Data, decoded, sized and compressed by
tools/textures/rules.py (rubinite-vita's measured rules), written with Radical's tools/texture-subst/subst.py.

    RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py [--game "<Rubinite folder>"] [--out work/textures/pack]
                                                                 [--jobs N] [--only REGEX] [--no-lz4]

First the build identity check (recovered/build.py verify_build_pins): the pack is keyed by (build, asset file, path
ID), so it is made only from a build the game pack lists, and named after it. Then, per serialized file in parallel:
each Texture2D is read and decoded (UnityPy and texture2ddecoder: RGBA32, RGB24, Alpha8, DXT1/5, BC7, Crunch), its
rows put bottom first as Unity keeps them, sized and encoded by the rules, with a full mip chain when the asset has
mips. Each record keeps what the asset says (name, size, format, mip count, its stream or inline range) and the
SHA-256 of its own texel bytes, so the engine reads the pack only for the very asset it was made from.

Readable textures go in only when tools/textures/readable_allowlist.json approves them (by file, path ID and name):
the port's word, from its audit of the game's code (docs/vita.md, "Readable textures"), that nothing reads their
pixels on the CPU. They go in marked approved readable (Radical's texture_subst API 2), and Radical creates them not
readable. Every other readable texture is left out: its pixels are the game's to read (ShapeTextureFollowSprite and
Combustion_Debuff hand a sprite's texture to a particle system's shape when it is readable), and Radical never
substitutes one.

Writes <out>/manifest.bin and <out>/textures.bin (the pack; scripts/vita/stage_data.py puts it in the staged data
as radical-textures/), <out>/radical-textures.required (the manifest's SHA-256, which the stager puts in the data so
Radical runs it only with this pack), <out>/report.json (every texture's decision and sizes), <out>/stripped/ (the
serialized files holding listed textures' inline image data, with that data cut out: tools/textures/strip_inline.py,
each copy read back and checked against the game's file) and <out>/staging.json, what the stager leaves out,
replaces and must find:
- "streams": the stream files no object but a listed texture reads (subst.skippable_streams; names in lower case, as
  Radical opens them without case): Radical never opens them;
- "video": the stream files only VideoClips read: Radical plays no video, and this port's VideoPlayer shows stills;
- "stripped": each cut file's name, the game file's size and SHA-256, and the copy's;
- "trimmed": the stream files the stager keeps whose tail only VideoClips read (resources.resource: two AudioClips
  first, then 59 MiB of video), cut after the last range anything else reads (<out>/trimmed/): each one's name, the
  game file's size and SHA-256, and the copy's. Radical reads a stream range only when something loads it, and plays
  no video;
- "files": every file right in Rubinite_Data, by lower-case name, with its size and SHA-256. Those lists hold for
  exactly these files: the stager stages only an install whose files are these.
Reads only the game folder.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(HERE))
import locate  # noqa: E402

locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
import subst  # noqa: E402  (Radical's tools/texture-subst/subst.py)

import rules  # noqa: E402
import strip_inline  # noqa: E402

ALLOWLIST = HERE / "readable_allowlist.json"

FORMATS = {"DXT1": subst.DXT1, "DXT1A": subst.DXT1A, "DXT5": subst.DXT5, "RGBA4444": subst.RGBA4444,
           "RGBA8": subst.RGBA8, "A8": subst.A8, "R8": subst.R8}


def port_build_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def decode_rgba(tex):
    """The texture's mip 0 as (h, w, 4) uint8, rows bottom first (Unity's order)."""
    import numpy as np

    image = tex.image  # UnityPy flips to rows top first
    a = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    return np.ascontiguousarray(a[::-1])



def load_allowlist(path=ALLOWLIST):
    """{(file, path_id): name} of the readable textures the port approved (readable_allowlist.json "approved")."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for e in doc["approved"]:
        key = (e["file"], int(e["path_id"]))
        if key in out:
            raise ValueError(f"{path}: {key} listed twice")
        out[key] = e["name"]
    return out


def substitutable(tex, key=None, approved=None):
    """Whether a Texture2D goes in the pack: not a legacy Font's texture (0x0, made at run time), and not readable
    unless the allowlist approves this very asset (its file, path ID and name): the game may read a readable
    texture's pixels, and Radical substitutes one only when the pack marks it approved."""
    if tex.m_Width <= 0 or tex.m_Height <= 0:
        return False
    if not tex.m_IsReadable:
        return True
    return approved is not None and key in approved and approved[key] == tex.m_Name


def build_file(job):
    """Every Texture2D of one serialized file: [(key, AssetInfo dict, format, w, h, mips, texels, decision)]."""
    data_dir, name, only, path_ids, approved = job
    import numpy as np
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / name))
    out = []
    for obj in env.objects:
        if obj.assets_file.name != name or obj.type.name != "Texture2D":
            continue
        if path_ids is not None and obj.path_id not in path_ids:
            continue
        tex = obj.read()
        if only and not re.search(only, tex.m_Name):
            continue
        if not substitutable(tex, (name, obj.path_id), approved):
            continue
        t0 = time.time()
        raw = tex.image_data if tex.m_StreamData is None or not tex.m_StreamData.size else None
        try:
            rgba = decode_rgba(tex)
        except Exception as e:  # noqa: BLE001
            out.append(((name, obj.path_id), None, None, 0, 0, 0, None, {"name": tex.m_Name, "error": str(e)}))
            continue
        sha = hashlib.sha256(raw if raw is not None else read_stream(data_dir, tex)).digest()
        info = subst.asset_info(tex, sha)
        cache = {}

        def at(w, h, rgba=rgba, cache=cache):
            if (w, h) not in cache:
                cache[(w, h)] = rules.resample(rgba, w, h)
            return cache[(w, h)]

        fmt, w, h, mips, why = rules.decide(tex.m_Name, tex.m_Width, tex.m_Height, int(tex.m_TextureFormat),
                                            tex.m_MipCount, tex.m_TextureSettings.m_FilterMode, at, rgba)
        level = at(w, h)
        texels = subst.mip_chain(level, FORMATS[fmt], mips)
        decision = {"name": tex.m_Name, "logical": [tex.m_Width, tex.m_Height], "source_format": int(tex.m_TextureFormat),
                    "readable": bool(tex.m_IsReadable), "filter": tex.m_TextureSettings.m_FilterMode,
                    "source_bytes": info.data_size, "stored": [w, h], "format": fmt, "mips": mips, "why": why,
                    "texel_bytes": len(texels), "seconds": round(time.time() - t0, 3)}
        out.append(((name, obj.path_id), info.__dict__, fmt, w, h, mips, texels, decision))
        del rgba, cache
    return out


def read_stream(data_dir, tex):
    sd = tex.m_StreamData
    with open(Path(data_dir) / sd.path, "rb") as f:
        f.seek(sd.offset)
        return f.read(sd.size)


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def strip_files(data_dir, m, out):
    """Each serialized file holding listed textures' inline image data, written to out/ with that data cut out and
    checked against the game's (strip_inline.verify): [{name, size, sha256, stripped_size, stripped_sha256}]."""
    by = {}
    for r in m.textures:
        if r.asset.data_kind == subst.INLINE:
            by.setdefault(r.file, set()).add(r.path_id)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.iterdir():
        old.unlink()
    result = []
    for name, ids in sorted(by.items()):
        src = Path(data_dir) / name
        data, _ = strip_inline.strip(src, ids)
        strip_inline.verify(src, data, ids)
        (out / name).write_bytes(data)
        result.append({"name": name, "size": src.stat().st_size, "sha256": file_sha256(src),
                       "stripped_size": len(data), "stripped_sha256": hashlib.sha256(data).hexdigest()})
    return result


def trim_streams(data_dir, inv, leave, out):
    """The stream files left in whose tail only VideoClips read, cut after the last range any other class reads, written
    to out/: [{name, size, sha256, stripped_size, stripped_sha256}] (the stripped copies' keys)."""
    ends, video, names = {}, {}, {}
    for s in inv["streams"]:
        key = subst.stream_key(s["path"])
        names[key] = s["path"].rpartition("/")[2]
        if s["class"] != "VideoClip":
            ends[key] = max(ends.get(key, 0), s["offset"] + s["size"])
        else:
            video[key] = max(video.get(key, 0), s["offset"] + s["size"])
    out.mkdir(parents=True, exist_ok=True)
    for old in out.iterdir():
        old.unlink()
    result = []
    for key in sorted(set(names) - set(leave)):
        src = Path(data_dir) / names[key]
        size = src.stat().st_size
        keep = ends.get(key, 0)
        if not keep or video.get(key, 0) <= keep:
            continue  # no video after the rest, or nothing but video in it (the stager leaves those out whole)
        with open(src, "rb") as f:
            data = f.read(keep)
        (out / names[key]).write_bytes(data)
        result.append({"name": names[key], "size": size, "sha256": file_sha256(src), "stripped_size": len(data),
                       "stripped_sha256": hashlib.sha256(data).hexdigest()})
    return result


def data_files(data_dir):
    """{lower-case name: {"name", "size", "sha256"}} of every file right in the data folder."""
    from concurrent.futures import ThreadPoolExecutor

    paths = sorted(p for p in Path(data_dir).iterdir() if p.is_file())
    with ThreadPoolExecutor(max_workers=8) as pool:
        digests = list(pool.map(file_sha256, paths))
    return {p.name.lower(): {"name": p.name, "size": p.stat().st_size, "sha256": d} for p, d in zip(paths, digests)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--game", type=Path, default=locate.default_game())
    ap.add_argument("--out", type=Path, default=locate.WORK / "textures" / "pack")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--only", help="a regular expression: only textures whose name matches (for tests)")
    ap.add_argument("--no-lz4", action="store_true")
    a = ap.parse_args(argv)

    try:
        build_name, _ = port_build_module().verify_build_pins(a.game)
    except ValueError as e:
        sys.exit(f"build identity check failed, nothing read: {e}")
    data_dir = a.game / "Rubinite_Data"
    print(f"build: {build_name}; data {data_dir}", flush=True)
    approved = load_allowlist()

    t0 = time.time()
    inv = subst.inventory(data_dir)
    print(f"inventory: {len(inv['textures'])} textures, {len(inv['streams'])} streamed ranges "
          f"({time.time() - t0:.0f} s)", flush=True)
    files = sorted({t["file"] for t in inv["textures"]})
    # The biggest files first, so the pool's tail is short.
    weight = {f: sum(t["info"]["data_size"] for t in inv["textures"] if t["file"] == f) for f in files}
    jobs = []
    for f in sorted(files, key=lambda f: -weight[f]):
        ids = sorted(t["path_id"] for t in inv["textures"] if t["file"] == f)
        # Split big files so one doesn't hold the pool: chunks of about 64 MiB of source texels.
        chunk, size = [], 0
        sizes = {t["path_id"]: t["info"]["data_size"] for t in inv["textures"] if t["file"] == f}
        for pid in ids:
            chunk.append(pid)
            size += sizes[pid]
            if size > 64 << 20:
                jobs.append((str(data_dir), f, a.only, set(chunk), approved))
                chunk, size = [], 0
        if chunk:
            jobs.append((str(data_dir), f, a.only, set(chunk), approved))

    writer = subst.Writer(build_name, lz4=not a.no_lz4)
    report, errors = [], []
    done = 0
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        for results in pool.map(build_file, jobs):
            for key, info, fmt, w, h, mips, texels, decision in results:
                decision.update({"file": key[0], "path_id": key[1]})
                if info is None:
                    errors.append(decision)
                    continue
                asset = subst.AssetInfo(**info)
                writer.add(key[0], key[1], asset, FORMATS[fmt], w, h, mips, texels, approved_readable=asset.readable)
                report.append(decision)
            done += 1
            print(f"  {done}/{len(jobs)} jobs, {len(report)} textures ({time.time() - t0:.0f} s)", flush=True)
    if errors:
        for e in errors:
            print(f"  not decoded: {e['file']} {e['path_id']} {e['name']}: {e['error']}", file=sys.stderr)
    manifest = writer.write(a.out)
    m, digests = subst.verify_pack(manifest)
    skippable = subst.skippable_streams(m, inv)
    refs = {}
    for s in inv["streams"]:
        refs.setdefault(subst.stream_key(s["path"]), set()).add(s["class"])
    video = sorted(p for p, classes in refs.items() if classes == {"VideoClip"})
    files = data_files(data_dir)
    stripped = strip_files(data_dir, m, a.out / "stripped")
    trimmed = trim_streams(data_dir, inv, set(skippable) | set(video), a.out / "trimmed")
    (a.out / subst.REQUIRED_NAME).write_text(digests[manifest.name] + "\n", encoding="ascii")
    stored = sum(s for _, s in m.containers)
    (a.out / "report.json").write_text(json.dumps({"build": build_name, "textures": report, "errors": errors}, indent=0))
    (a.out / "staging.json").write_text(json.dumps({"build": build_name, "manifest_sha256": digests[manifest.name],
                                                    "streams": skippable, "video": video, "stripped": stripped,
                                                    "trimmed": trimmed,
                                                    "files": files},
                                                   indent=1))
    by = {}
    for r in report:
        by[r["format"]] = by.get(r["format"], 0) + r["texel_bytes"]
    print(f"pack: {len(m.textures)} textures ({sum(1 for r in m.textures if r.asset.readable)} approved readable), "
          f"{stored / 2**20:.1f} MiB stored, "
          f"{sum(r['texel_bytes'] for r in report) / 2**20:.1f} MiB of texels "
          f"({', '.join(f'{k} {v / 2**20:.1f}' for k, v in sorted(by.items()))}); {len(errors)} not decoded; "
          f"{len(skippable)} stream files the stager can leave out, {len(video)} of video; "
          f"{sum(s['size'] - s['stripped_size'] for s in stripped) / 2**20:.1f} MiB of inline image data cut from "
          f"{len(stripped)} files, {sum(s['size'] - s['stripped_size'] for s in trimmed) / 2**20:.1f} MiB of video "
          f"cut from the end of {len(trimmed)} stream files; {len(files)} data files recorded; {time.time() - t0:.0f} s")
    print(f"manifest SHA-256 {digests[manifest.name]}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
