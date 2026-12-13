"""The per-texture half of Rubinite's texture substitution pack (docs/vita.md, "Textures"), shared by the command-line
builder (tools/textures/build_pack.py) and the browser builder (web/builder.py, docs/web-builder.md), so both make the
very same records.

For one serialized file (or some of its Texture2Ds): each Texture2D the pack takes (`substitutable`) is read with
UnityPy, its own texel bytes read where they lie (inline, or the range of its stream file), decoded as UnityPy decodes
them, sized and encoded by tools/textures/rules.py, with a full mip chain when the asset has mips.

Imports Radical's tools/texture-subst/subst.py as `subst`: the caller puts it on sys.path (build_pack.py through
scripts/locate.py, which checks Radical's API; the browser's worker copies it beside this file). Reads only the game
folder.
"""

import hashlib
import json
import re
import time
from pathlib import Path

import subst  # noqa: E402  (Radical's tools/texture-subst/subst.py, on sys.path by the caller)

import rules  # noqa: E402

HERE = Path(__file__).resolve().parent
ALLOWLIST = HERE / "readable_allowlist.json"

FORMATS = {"DXT1": subst.DXT1, "DXT1A": subst.DXT1A, "DXT5": subst.DXT5, "RGBA4444": subst.RGBA4444,
           "RGBA8": subst.RGBA8, "A8": subst.A8, "R8": subst.R8,
           "P4_ABGR": subst.P4_ABGR, "P8_ABGR": subst.P8_ABGR}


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


def read_stream(data_dir, tex):
    sd = tex.m_StreamData
    with open(Path(data_dir) / sd.path, "rb") as f:
        f.seek(sd.offset)
        data = f.read(sd.size)
    if len(data) != sd.size:
        raise ValueError(f"{sd.path}: {len(data)} bytes at {sd.offset}, not {sd.size}")
    return data


def texture_bytes(data_dir, tex):
    """The texture's own texel bytes: its stream file's range, else its inline image data (the bytes UnityPy's
    get_image_data gives, read directly, without loading the file's dependencies)."""
    sd = tex.m_StreamData
    if sd is not None and sd.size:
        return read_stream(data_dir, tex)
    return bytes(tex.image_data or b"")


def decode_rgba(tex, raw):
    """The texture's mip 0 as (h, w, 4) uint8, rows bottom first (Unity's order), decoded as UnityPy decodes it."""
    import numpy as np
    from UnityPy.enums import BuildTarget
    from UnityPy.export.Texture2DConverter import parse_image_data

    reader = tex.object_reader
    image = parse_image_data(raw, tex.m_Width, tex.m_Height, tex.m_TextureFormat,
                             getattr(reader, "version", (0, 0, 0, 0)),
                             getattr(reader, "platform", BuildTarget.UnknownPlatform),
                             getattr(tex, "m_PlatformBlob", None), True)  # rows top first, as tex.image
    a = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    return np.ascontiguousarray(a[::-1])


_SPRITE_TEX_IDS_CACHE = {}


def _sprite_texture_ids_cached(env, data_dir, file_name):
    """Per-file cached Sprite Texture2D path IDs so chunked plan_jobs runs (especially single-threaded Pyodide)
    parse each serialized file's Sprites once instead of once per chunk."""
    path = Path(data_dir) / file_name
    try:
        st = path.stat()
        key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    except OSError:
        key = (str(data_dir), file_name)
    ids = _SPRITE_TEX_IDS_CACHE.get(key)
    if ids is None:
        ids = _sprite_texture_ids(env, file_name)
        _SPRITE_TEX_IDS_CACHE[key] = ids
    return ids


def _sprite_texture_ids(env, file_name):
    """Path IDs of Texture2Ds in `file_name` referenced by a same-file Sprite sub-asset. Unity imports sprite sheets
    with default Wrap Mode = Repeat (0) even though SpriteRenderer UVs stay inside [0, 1] (including Tiled draw mode,
    which emits repeated sub-quads); non-Sprite Repeat textures (caustics, scrolling VFX) genuinely need hardware
    Repeat wrap, which GXM linear-strided P4/NPOT P8 textures clamp."""
    ids = set()
    for obj in env.objects:
        if obj.assets_file.name != file_name or obj.type.name != "Sprite":
            continue
        try:
            d = obj.parse_as_dict()
        except Exception:  # noqa: BLE001
            continue
        tex = d.get("m_RD", {}).get("texture", {})
        if tex.get("m_FileID", 0) == 0:
            pid = tex.get("m_PathID", 0)
            if pid:
                ids.add(pid)
    return ids


def build_file(job):
    """Every Texture2D the pack takes of one serialized file: [(key, AssetInfo dict, format, w, h, mips, texels,
    decision)]. job: (data folder, file name, name regex or None, path IDs or None, approved readable allowlist)."""
    data_dir, name, only, path_ids, approved = job
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / name))
    sprite_tex_ids = None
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
        try:
            raw = texture_bytes(data_dir, tex)
            rgba = decode_rgba(tex, raw)
        except Exception as e:  # noqa: BLE001
            out.append(((name, obj.path_id), None, None, 0, 0, 0, None, {"name": tex.m_Name, "error": str(e)}))
            continue
        sha = hashlib.sha256(raw).digest()
        info = subst.asset_info(tex, sha)
        ts = tex.m_TextureSettings
        filter_mode = ts.m_FilterMode
        wrap_u = getattr(ts, "m_WrapU", getattr(ts, "m_WrapMode", 1))
        wrap_v = getattr(ts, "m_WrapV", wrap_u)
        raw_repeat = (wrap_u == rules.WRAP_REPEAT) or (wrap_v == rules.WRAP_REPEAT)
        wrap_repeat = False
        if raw_repeat and filter_mode == rules.POINT:
            if sprite_tex_ids is None:
                sprite_tex_ids = _sprite_texture_ids_cached(env, data_dir, name)
            wrap_repeat = obj.path_id not in sprite_tex_ids
        cache = {}

        def at(w, h, point=False, rgba=rgba, cache=cache):
            key = (w, h, point)
            if key not in cache:
                cache[key] = rules.resample(rgba, w, h, point=point)
            return cache[key]

        fmt, w, h, mips, why = rules.decide(tex.m_Name, tex.m_Width, tex.m_Height, int(tex.m_TextureFormat),
                                            tex.m_MipCount, filter_mode, at, rgba, wrap_repeat=wrap_repeat)
        level = at(w, h, point=(filter_mode == rules.POINT))
        if fmt == "P8_ABGR" and why == "p8-quant":
            texels = subst.encode_paletted(level, bits=8, quantize=True)
        else:
            texels = subst.mip_chain(level, FORMATS[fmt], mips)
        decision = {"name": tex.m_Name, "logical": [tex.m_Width, tex.m_Height], "source_format": int(tex.m_TextureFormat),
                    "readable": bool(tex.m_IsReadable), "filter": filter_mode, "wrap": [wrap_u, wrap_v],
                    "wrap_repeat": wrap_repeat, "source_bytes": info.data_size, "stored": [w, h], "format": fmt,
                    "mips": mips, "why": why, "texel_bytes": len(texels), "seconds": round(time.time() - t0, 3)}
        out.append(((name, obj.path_id), info.__dict__, fmt, w, h, mips, texels, decision))
        del rgba, cache, raw
    return out


def plan_jobs(textures, data_dir, only, approved, chunk_bytes=64 << 20):
    """build_file jobs from an inventory's textures ([{file, path_id, info: {data_size}}]), the biggest files first, a
    big file split into chunks of about `chunk_bytes` of source texels, so one doesn't hold a pool."""
    files = sorted({t["file"] for t in textures})
    weight = {f: 0 for f in files}
    sizes = {}
    for t in textures:
        weight[t["file"]] += t["info"]["data_size"]
        sizes[(t["file"], t["path_id"])] = t["info"]["data_size"]
    jobs = []
    for f in sorted(files, key=lambda f: -weight[f]):
        ids = sorted(t["path_id"] for t in textures if t["file"] == f)
        chunk, size = [], 0
        for pid in ids:
            chunk.append(pid)
            size += sizes[(f, pid)]
            if size > chunk_bytes:
                jobs.append((str(data_dir), f, only, set(chunk), approved))
                chunk, size = [], 0
        if chunk:
            jobs.append((str(data_dir), f, only, set(chunk), approved))
    return jobs
