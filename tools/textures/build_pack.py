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

Readable textures are left out: their pixels are the game's to read (ShapeTextureFollowSprite and Combustion_Debuff
read theirs for particle shapes), and Radical never substitutes one.

Writes <out>/manifest.bin and <out>/textures.bin (the pack; scripts/vita/stage_data.py puts it in the staged data
as radical-textures/), <out>/radical-textures.required (the manifest's SHA-256, which the stager puts in the data so
Radical runs it only with this pack), <out>/report.json (every texture's decision and sizes) and <out>/staging.json,
what the stager leaves out and what it must find:
- "streams": the stream files no object but a listed texture reads (subst.skippable_streams; names in lower case, as
  Radical opens them without case): Radical never opens them;
- "video": the stream files only VideoClips read: Radical plays no video, and this port's VideoPlayer shows stills;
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



def substitutable(tex):
    """Whether a Texture2D goes in the pack: not a legacy Font's texture (0x0, made at run time) and not readable (the
    game may read its pixels; Radical never substitutes one)."""
    return tex.m_Width > 0 and tex.m_Height > 0 and not tex.m_IsReadable


def build_file(job):
    """Every Texture2D of one serialized file: [(key, AssetInfo dict, format, w, h, mips, texels, decision)]."""
    data_dir, name, only, path_ids = job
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
        if not substitutable(tex):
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
                jobs.append((str(data_dir), f, a.only, set(chunk)))
                chunk, size = [], 0
        if chunk:
            jobs.append((str(data_dir), f, a.only, set(chunk)))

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
                writer.add(key[0], key[1], subst.AssetInfo(**info), FORMATS[fmt], w, h, mips, texels)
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
    (a.out / subst.REQUIRED_NAME).write_text(digests[manifest.name] + "\n", encoding="ascii")
    stored = sum(s for _, s in m.containers)
    (a.out / "report.json").write_text(json.dumps({"build": build_name, "textures": report, "errors": errors}, indent=0))
    (a.out / "staging.json").write_text(json.dumps({"build": build_name, "manifest_sha256": digests[manifest.name],
                                                    "streams": skippable, "video": video, "files": files},
                                                   indent=1))
    by = {}
    for r in report:
        by[r["format"]] = by.get(r["format"], 0) + r["texel_bytes"]
    print(f"pack: {len(m.textures)} textures, {stored / 2**20:.1f} MiB stored, "
          f"{sum(r['texel_bytes'] for r in report) / 2**20:.1f} MiB of texels "
          f"({', '.join(f'{k} {v / 2**20:.1f}' for k, v in sorted(by.items()))}); {len(errors)} not decoded; "
          f"{len(skippable)} stream files the stager can leave out, {len(video)} of video; {len(files)} data files "
          f"recorded; {time.time() - t0:.0f} s")
    print(f"manifest SHA-256 {digests[manifest.name]}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
