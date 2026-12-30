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

import collections
import gc
import hashlib
import json
import os
import re
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import subst  # noqa: E402  (Radical's tools/texture-subst/subst.py, on sys.path by the caller)

import rules  # noqa: E402

# The browser worker supplies a zero-copy block encoder (web/dxt.js). The CLI,
# tests and standalone Pyodide callers still use the shared reference encoder.
rubinite_dxt = None
if sys.platform == "emscripten":
    try:
        import rubinite_dxt
    except ImportError:
        pass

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


def substitutable_inventory_entry(entry, approved=None):
    """Inventory-dict equivalent of `substitutable()` for `subst.inventory()` texture entries."""
    info = entry["info"]
    if info["width"] <= 0 or info["height"] <= 0:
        return False
    if not info["readable"]:
        return True
    key = (entry["file"], entry["path_id"])
    return approved is not None and key in approved and approved[key] == info["name"]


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


_TF_RGBA32 = 4


def _is_swizzled_platform(reader):
    from UnityPy.enums import BuildTarget

    plat = getattr(reader, "platform", BuildTarget.UnknownPlatform)
    return plat in (BuildTarget.Switch, BuildTarget.PS4, BuildTarget.XboxOne)


def _can_direct_single_channel(tex, raw):
    raw_fmt = getattr(tex, "m_TextureFormat", None)
    if raw_fmt is None:
        return False
    fmt = int(raw_fmt)
    if fmt not in (rules.TF_ALPHA8, rules.TF_R8):
        return False
    reader = getattr(tex, "object_reader", None)
    if _is_swizzled_platform(reader):
        return False
    return len(raw) >= tex.m_Width * tex.m_Height


def _encode_single_channel_chain(raw, src_w, src_h, dst_w, dst_h, mips, point):
    """Resizes and mips an uncompressed bottom-first 1-channel Alpha8/R8 texture directly as uint8 L without
    expanding to 4-channel RGBA (saves ~1 GiB on 8192x8192 font atlases in Pyodide)."""
    import numpy as np
    from PIL import Image

    plane = np.frombuffer(raw, dtype=np.uint8, count=src_w * src_h).reshape(src_h, src_w)
    if (dst_w, dst_h) != (src_w, src_h):
        mode = Image.Resampling.NEAREST if point else Image.Resampling.LANCZOS
        plane = np.asarray(Image.fromarray(plane, "L").resize((dst_w, dst_h), mode), dtype=np.uint8)
    out = [np.ascontiguousarray(plane).tobytes()]
    level = plane
    for _ in range(1, mips):
        h, w = level.shape
        nh, nw = max(1, h // 2), max(1, w // 2)
        a = level.astype(np.float32)
        a = a[: nh * (h // nh), : nw * (w // nw)].reshape(nh, h // nh, nw, w // nw).mean(axis=(1, 3))
        level = np.clip(a + 0.5, 0, 255).astype(np.uint8)
        out.append(level.tobytes())
    return b"".join(out)


def decode_rgba(tex, raw):
    """The texture's mip 0 as (h, w, 4) uint8, rows bottom first (Unity's order), decoded as UnityPy decodes it."""
    import numpy as np
    from UnityPy.enums import BuildTarget
    from UnityPy.export.Texture2DConverter import parse_image_data

    reader = tex.object_reader
    if int(tex.m_TextureFormat) == _TF_RGBA32 and not _is_swizzled_platform(reader):
        need = tex.m_Width * tex.m_Height * 4
        if len(raw) >= need:
            return np.frombuffer(raw, dtype=np.uint8, count=need).reshape(tex.m_Height, tex.m_Width, 4)
    image = parse_image_data(raw, tex.m_Width, tex.m_Height, tex.m_TextureFormat,
                             getattr(reader, "version", (0, 0, 0, 0)),
                             getattr(reader, "platform", BuildTarget.UnknownPlatform),
                             getattr(tex, "m_PlatformBlob", None), False)  # already bottom-first
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    return np.asarray(image, dtype=np.uint8)


_SPRITE_TEX_IDS_CACHE = {}
_SPRITE_AUDIT_CACHE = {}


def clear_caches():
    """Releases module-level sprite audit caches (used by single-worker browser builds after texture packing)."""
    _SPRITE_AUDIT_CACHE.clear()
    _SPRITE_TEX_IDS_CACHE.clear()

# Pure scene-graph / physics / tilemap / audio / manager classes that do not sample a Texture2D directly
# (PreloadData is Unity's automatic scene preload table; ResourceManager is handled explicitly via m_Container only;
# Sprite, SpriteRenderer, AnimationClip, Material, Shader, MonoScript, and MonoBehaviour are handled explicitly).
_AUDIT_SKIP_CLASSES = frozenset({
    "Texture2D", "PreloadData", "GameObject", "Transform", "RectTransform", "CanvasRenderer",
    "BoxCollider2D", "PolygonCollider2D", "CircleCollider2D",
    "CapsuleCollider2D", "Rigidbody2D", "Canvas", "CanvasGroup", "Animator",
    "Tilemap", "TilemapRenderer", "AudioClip", "AudioListener", "TextAsset", "Grid",
    "PlatformEffector2D", "PhysicsMaterial2D", "BoxCollider", "SphereCollider", "MeshCollider",
    "NavMeshSettings", "InputManager", "TagManager", "AudioManager", "TimeManager",
    "DelayedCallManager", "PhysicsManager", "BuildSettings", "NavMeshProjectSettings",
    "Physics2DSettings", "RuntimeInitializeOnLoadManager", "UnityConnectSettings",
    "StreamingManager", "VFXManager", "ScriptMapper", "MonoManager",
})

# Built-in Unity Sprite/UI materials and shaders that sample strictly at vertex UVs without custom UV displacement.
# Any SpriteRenderer or UI Image using a material outside these defaults disqualifies its Texture2D from dead-pixel
# masking (protecting UV-displacing shaders like WaterReflection, DoodleDraw, AllIn1SpriteShader distortion/outline).
_DEFAULT_SPRITE_MATERIALS = frozenset({"Sprites-Default", "Default UI Material"})
_DEFAULT_SPRITE_SHADERS = frozenset({"Sprites/Default", "UI/Default", "Sprites/Mask"})
_BUILTIN_SHADER_ARCHIVES = frozenset({"unity_builtin_extra", "unity default resources"})

_VTX_FMT_BYTES = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}


def _read_vcomp(fmt, buf, pos):
    if fmt == 0:
        return struct.unpack_from("<f", buf, pos)[0]
    if fmt == 1:
        return struct.unpack_from("<e", buf, pos)[0]
    if fmt == 2:
        return buf[pos] / 255.0
    if fmt == 3:
        return max(struct.unpack_from("<b", buf, pos)[0] / 127.0, -1.0)
    if fmt == 4:
        return struct.unpack_from("<H", buf, pos)[0] / 65535.0
    if fmt == 5:
        return max(struct.unpack_from("<h", buf, pos)[0] / 32767.0, -1.0)
    return 0.0


def extract_sprite_uv_box(sprite_dict, tw=None, th=None):
    """Reachable pixel bounding box for one Sprite dict (`read_typetree()`): union of `m_RD.textureRect` (or `m_Rect`
    fallback when `textureRect` is empty, matching Radical's `Sprite::outer_uvs`) and all vertex UVs decoded from
    `m_RD.m_VertexData` + `m_RD.uvTransform` + `m_RD.settingsRaw` (matching Radical's `load_sprite`).

    When `tw, th` are given, returns `(x0, y0, x1, y1)` in pixel coordinates. When `tw, th` are None (Pass 1 before
    cross-file Texture2D dimensions are merged), returns `((x0, y0, x1, y1), uv_norm_box_or_None)` so normalized UV
    bounds can be scaled by `(tw, th)` once known."""
    rd = sprite_dict.get("m_RD", {}) or {}
    tr = rd.get("textureRect", {}) or {}
    rx, ry = float(tr.get("x", 0.0)), float(tr.get("y", 0.0))
    rw, rh = float(tr.get("width", 0.0)), float(tr.get("height", 0.0))
    if rw <= 0.0 or rh <= 0.0:
        mr = sprite_dict.get("m_Rect", {}) or {}
        rx, ry = float(mr.get("x", 0.0)), float(mr.get("y", 0.0))
        rw, rh = float(mr.get("width", 0.0)), float(mr.get("height", 0.0))
    x0, y0, x1, y1 = rx, ry, rx + rw, ry + rh
    uv_norm = None

    vd = rd.get("m_VertexData", {}) or {}
    vcount = int(vd.get("m_VertexCount", 0) or 0)
    channels = vd.get("m_Channels", []) or []
    raw_vd = bytes(vd.get("m_DataSize", b"") or b"")
    if vcount > 0 and raw_vd and channels:
        chs = [(int(ci.get("stream", 0)), int(ci.get("offset", 0)), int(ci.get("format", 0)),
                int(ci.get("dimension", 0)) & 0xF) for ci in channels[:16]]
        strides = [0, 0, 0, 0]
        for s, ofs, fmt, dim in chs:
            if dim > 0 and s < 4:
                strides[s] = max(strides[s], ofs + _VTX_FMT_BYTES.get(fmt, 4) * dim)
        s_off = [0, 0, 0, 0]
        cur = 0
        for s in range(4):
            s_off[s] = cur
            if strides[s] > 0:
                cur = (cur + vcount * strides[s] + 15) & ~15

        has_uv = (len(chs) > 4 and chs[4][3] >= 2 and chs[4][0] < 4 and
                  s_off[chs[4][0]] + vcount * strides[chs[4][0]] <= len(raw_vd))
        uv_pop = False
        if has_uv:
            s4, o4, f4, _ = chs[4]
            cs4 = _VTX_FMT_BYTES.get(f4, 4)
            for i in range(vcount):
                p = s_off[s4] + i * strides[s4] + o4
                if _read_vcomp(f4, raw_vd, p) != 0.0 or _read_vcomp(f4, raw_vd, p + cs4) != 0.0:
                    uv_pop = True
                    break

        uvt = rd.get("uvTransform", {}) or {}
        uvtx, uvty = float(uvt.get("x", 0.0)), float(uvt.get("y", 0.0))
        uvtz, uvtw = float(uvt.get("z", 0.0)), float(uvt.get("w", 0.0))
        has_uvt = (uvtx != 0.0 or uvtz != 0.0)
        pack_rot = (int(rd.get("settingsRaw", 0) or 0) >> 2) & 0xF

        if uv_pop:
            s4, o4, f4, _ = chs[4]
            cs4 = _VTX_FMT_BYTES.get(f4, 4)
            umin = vmin = float("inf")
            umax = vmax = float("-inf")
            for i in range(vcount):
                p = s_off[s4] + i * strides[s4] + o4
                u = _read_vcomp(f4, raw_vd, p)
                v = _read_vcomp(f4, raw_vd, p + cs4)
                if u < umin:
                    umin = u
                if u > umax:
                    umax = u
                if v < vmin:
                    vmin = v
                if v > vmax:
                    vmax = v
            uv_norm = (umin, vmin, umax, vmax)
        elif (has_uvt and chs[0][3] >= 2 and chs[0][0] < 4 and
              s_off[chs[0][0]] + vcount * strides[chs[0][0]] <= len(raw_vd)):
            s0, o0, f0, _ = chs[0]
            cs0 = _VTX_FMT_BYTES.get(f0, 4)
            for i in range(vcount):
                p = s_off[s0] + i * strides[s0] + o0
                vx = _read_vcomp(f0, raw_vd, p)
                vy = _read_vcomp(f0, raw_vd, p + cs0)
                ux, uy = vx, vy
                if pack_rot == 1:
                    ux = -vx
                elif pack_rot == 2:
                    uy = -vy
                elif pack_rot == 3:
                    ux, uy = -vx, -vy
                elif pack_rot == 4:
                    ux, uy = vy, -vx
                px = ux * uvtx + uvty
                py = uy * uvtz + uvtw
                if px < x0:
                    x0 = px
                if px > x1:
                    x1 = px
                if py < y0:
                    y0 = py
                if py > y1:
                    y1 = py

    if tw is not None and th is not None:
        if uv_norm is not None:
            umin, vmin, umax, vmax = uv_norm
            x0 = min(x0, umin * tw)
            y0 = min(y0, vmin * th)
            x1 = max(x1, umax * tw)
            y1 = max(y1, vmax * th)
        return (x0, y0, x1, y1)
    return (x0, y0, x1, y1), uv_norm


def _load_with_externals(data_dir, file_name):
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / file_name))
    sf = next((f for f in env.files.values() if hasattr(f, "objects")), None)
    ext = [os.path.basename(e.path).lower() for e in sf.externals] if sf is not None else []
    return env, ext


def _resolve_pptr(file_lower, ext, fid, pid):
    if not pid or fid < 0 or fid > len(ext):
        return None
    return (file_lower if fid == 0 else ext[fid - 1], pid)


def _strict_int(v):
    """Returns `v` if it is a genuine int (not bool/float/str/None), else None."""
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _walk_pptrs(v, out):
    if isinstance(v, dict):
        if "m_FileID" in v and "m_PathID" in v and len(v) == 2:
            fid, pid = _strict_int(v["m_FileID"]), _strict_int(v["m_PathID"])
            if fid is not None and pid is not None:
                out.append((fid, pid))
            return
        for x in v.values():
            _walk_pptrs(x, out)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _walk_pptrs(x, out)


def _is_default_sprite_material(mat_key, materials, shaders, local_files=None):
    """True only when `mat_key` resolves to Unity's built-in non-displacing Sprite/UI shader or built-in material.
    A resolved shader name always takes precedence over the material name so a material named 'Sprites-Default' with
    a custom shader is rejected. Material-name fallback is only permitted when `m_Shader` is null or references a
    Unity built-in archive (`unity_builtin_extra` / `unity default resources`), never an unresolved custom archive
    or invalid PPtr."""
    if mat_key is None:
        return True
    info = materials.get(mat_key)
    if info is None:
        return False
    mname, shader_key = info
    if shader_key is not None:
        sname = shaders.get(shader_key)
        if sname is not None:
            return sname in _DEFAULT_SPRITE_SHADERS
        if shader_key[0] in _BUILTIN_SHADER_ARCHIVES and (local_files is None or shader_key[0] not in local_files):
            return mname in _DEFAULT_SPRITE_MATERIALS
        return False
    return mname in _DEFAULT_SPRITE_MATERIALS


def _audit_pass1_file(args):
    """Pass 1 of one serialized file: Texture2D metadata, Sprite primary boxes + secondary/alpha refs,
    SpriteRenderer material bindings, AnimationClip pptrCurveMapping refs, ResourceManager m_Container refs,
    Material/Shader metadata + PPtrs, MonoScript class names, and any other consumer typetree PPtrs.
    Any typetree read failure records the object's path ID in `failed_pids` for fail-closed raw-byte scanning."""
    data_dir, name = args
    env, ext = _load_with_externals(data_dir, name)
    low = name.lower()
    tex_meta = {}
    sprite_boxes = collections.defaultdict(list)
    sprite_to_tex = {}
    non_sprite = set()
    anim_refs = set()
    shaders = {}
    materials = {}
    scripts = {}
    sr_links = []
    failed_pids = set()

    try:
        for o in env.objects:
            if o.assets_file.name != name:
                continue
            t = o.type.name
            ok = (low, o.path_id)
            if t == "Texture2D":
                tx = o.read()
                tex_meta[ok] = (tx.m_Width, tx.m_Height, tx.m_TextureSettings.m_FilterMode, bool(tx.m_IsReadable))
            elif t == "MonoScript":
                try:
                    d = o.read_typetree()
                    scripts[ok] = (d.get("m_Namespace", ""), d.get("m_ClassName", "?"))
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
            elif t == "Sprite":
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                rd = d.get("m_RD", {}) or {}
                tp = rd.get("texture", {}) or {}
                tk = _resolve_pptr(low, ext, int(tp.get("m_FileID", 0)), int(tp.get("m_PathID", 0)))
                if tk is not None:
                    sprite_to_tex[ok] = tk
                    try:
                        sprite_boxes[tk].append(extract_sprite_uv_box(d))
                    except MemoryError:
                        raise
                    except Exception:  # noqa: BLE001
                        non_sprite.add(tk)
                at = rd.get("alphaTexture", {}) or {}
                ak = _resolve_pptr(low, ext, int(at.get("m_FileID", 0)), int(at.get("m_PathID", 0)))
                if ak is not None:
                    non_sprite.add(ak)
                for st in rd.get("secondaryTextures", []) or []:
                    sp = (st or {}).get("texture", {}) or {}
                    sk = _resolve_pptr(low, ext, int(sp.get("m_FileID", 0)), int(sp.get("m_PathID", 0)))
                    if sk is not None:
                        non_sprite.add(sk)
            elif t == "SpriteRenderer":
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                sp = d.get("m_Sprite", {}) or {}
                sk = _resolve_pptr(low, ext, int(sp.get("m_FileID", 0)), int(sp.get("m_PathID", 0)))
                mats = []
                for mp in d.get("m_Materials", []) or []:
                    if not isinstance(mp, dict) or "m_FileID" not in mp or "m_PathID" not in mp:
                        mats.append(("__invalid__", 0))
                        continue
                    mfid, mpid = _strict_int(mp["m_FileID"]), _strict_int(mp["m_PathID"])
                    if mfid is None or mpid is None:
                        mats.append(("__invalid__", 0))
                        continue
                    if mfid == 0 and mpid == 0:
                        continue
                    mk = _resolve_pptr(low, ext, mfid, mpid)
                    mats.append(mk if mk is not None else ("__invalid__", mpid))
                if sk is not None and mats:
                    sr_links.append((sk, mats))
            elif t == "AnimationClip":
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                cbc = d.get("m_ClipBindingConstant", {}) or {}
                for p in cbc.get("pptrCurveMapping", []) or []:
                    if isinstance(p, dict):
                        rk = _resolve_pptr(low, ext, int(p.get("m_FileID", 0)), int(p.get("m_PathID", 0)))
                        if rk is not None:
                            anim_refs.add(rk)
            elif t == "Material":
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                sp = d.get("m_Shader")
                if sp is None:
                    shk = None
                elif not isinstance(sp, dict) or "m_FileID" not in sp or "m_PathID" not in sp:
                    shk = ("__invalid__", 0)
                else:
                    sfid, spid = _strict_int(sp["m_FileID"]), _strict_int(sp["m_PathID"])
                    if sfid is None or spid is None:
                        shk = ("__invalid__", 0)
                    elif sfid == 0 and spid == 0:
                        shk = None
                    else:
                        shk = _resolve_pptr(low, ext, sfid, spid)
                        if shk is None:
                            shk = ("__invalid__", spid)
                materials[ok] = (d.get("m_Name", ""), shk)
                refs = []
                _walk_pptrs(d, refs)
                for fid, pid in refs:
                    rk = _resolve_pptr(low, ext, int(fid), int(pid))
                    if rk is not None:
                        non_sprite.add(rk)
            elif t == "Shader":
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                sname = (d.get("m_ParsedForm", {}) or {}).get("m_Name") or d.get("m_Name") or ""
                shaders[ok] = sname
                refs = []
                _walk_pptrs(d, refs)
                for fid, pid in refs:
                    rk = _resolve_pptr(low, ext, int(fid), int(pid))
                    if rk is not None:
                        non_sprite.add(rk)
            elif t == "ResourceManager":
                # Only m_Container (assets directly loadable via Resources.Load<Texture2D>), not m_DependentAssets.
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                for entry in d.get("m_Container", []) or []:
                    ptr = entry[1] if isinstance(entry, (list, tuple)) else entry.get("second", {})
                    if isinstance(ptr, dict):
                        rk = _resolve_pptr(low, ext, int(ptr.get("m_FileID", 0)), int(ptr.get("m_PathID", 0)))
                        if rk is not None:
                            non_sprite.add(rk)
            elif t == "MonoBehaviour" or t in _AUDIT_SKIP_CLASSES:
                continue
            else:
                try:
                    d = o.read_typetree()
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    failed_pids.add(o.path_id)
                    continue
                refs = []
                _walk_pptrs(d, refs)
                for fid, pid in refs:
                    rk = _resolve_pptr(low, ext, int(fid), int(pid))
                    if rk is not None:
                        non_sprite.add(rk)
    finally:
        del env

    return tex_meta, dict(sprite_boxes), sprite_to_tex, non_sprite, anim_refs, shaders, materials, scripts, sr_links, failed_pids


def _audit_pass2_scan_file(args):
    """Pass 2 of one serialized file:
    1) Fail-closed raw-byte scan (from offset 0) of any object in `failed_pids` whose typetree failed to parse in
       Pass 1, tainting any candidate Texture2D or Sprite whose PPtr appears in the raw bytes;
    2) Raw-byte scan of MonoBehaviour payloads:
       - Short (< 32 bytes) or malformed-header payloads scan from offset 0 against both `tex_patterns` and
         `spr_patterns`;
       - Well-formed payloads scan `fields:` against `tex_patterns`, and ALSO against `spr_patterns` unless the
         object is a proven `UnityEngine.UI.Image` bound to Unity's default UI material (`null` or in `default_mats`);
    3) Any `get_raw_data()` failure fails closed by tainting all candidate Texture2Ds."""
    data_dir, name, cand_keys, cand_sprite_to_tex, image_scripts, default_mats, failed_pids = args
    env, ext = _load_with_externals(data_dir, name)
    try:
        low = name.lower()
        index = {e: i + 1 for i, e in enumerate(ext)}

        tex_patterns = {}
        for f, pid in cand_keys:
            fid = 0 if f == low else index.get(f)
            if fid is not None:
                tex_patterns[struct.pack("<iq", fid, pid)] = (f, pid)

        spr_patterns = {}
        for (f, pid), tk in cand_sprite_to_tex.items():
            fid = 0 if f == low else index.get(f)
            if fid is not None:
                spr_patterns[struct.pack("<iq", fid, pid)] = tk

        hits = set()
        if not tex_patterns and not spr_patterns:
            return hits

        def _scan_raw(raw, start, scan_sprites):
            for i in range(start, len(raw) - 11, 4):
                ch = raw[i:i + 12]
                if ch in tex_patterns:
                    hits.add(tex_patterns[ch])
                if scan_sprites and ch in spr_patterns:
                    hits.add(spr_patterns[ch])

        for o in env.objects:
            if o.assets_file.name != name:
                continue
            if o.path_id in failed_pids:
                try:
                    raw = bytes(o.get_raw_data())
                except MemoryError:
                    raise
                except Exception:  # noqa: BLE001
                    return set(cand_keys)
                _scan_raw(raw, 0, True)
                continue
            if o.type.name != "MonoBehaviour":
                continue
            try:
                raw = bytes(o.get_raw_data())
            except MemoryError:
                raise
            except Exception:  # noqa: BLE001
                return set(cand_keys)
            if len(raw) < 32:
                _scan_raw(raw, 0, True)
                continue
            n = struct.unpack_from("<i", raw, 28)[0]
            fields = 32 + n + (-n) % 4 if n >= 0 else -1
            if n < 0 or fields > len(raw):
                # Malformed MonoBehaviour header (or truncated name alignment padding): fail closed.
                _scan_raw(raw, 0, True)
                continue
            sk = _resolve_pptr(low, ext, *struct.unpack_from("<iq", raw, 16))
            is_default_ui_image = False
            if sk in image_scripts and fields + 12 <= len(raw):
                mfid, mpid = struct.unpack_from("<iq", raw, fields)
                if mfid == 0 and mpid == 0:
                    is_default_ui_image = True
                else:
                    mk = _resolve_pptr(low, ext, mfid, mpid)
                    if mk is not None and mk in default_mats:
                        is_default_ui_image = True
            _scan_raw(raw, fields, not is_default_ui_image)
        return hits
    finally:
        del env


def audit_pass1_merge(files, p1_results):
    """Merges Pass 1 results in canonical `files` order and computes the Pass 2 candidate set and inputs."""
    tex_meta = {}
    sprite_raw_boxes = collections.defaultdict(list)
    sprite_to_tex = {}
    non_sprite = set()
    anim_refs = set()
    shaders = {}
    materials = {}
    scripts = {}
    sr_links = []
    failed_by_file = {}
    for f, (tm, sb, st, ns, ar, sh, ma, sc, srl, fp) in zip(files, p1_results):
        tex_meta.update(tm)
        for k, boxes in sb.items():
            sprite_raw_boxes[k].extend(boxes)
        sprite_to_tex.update(st)
        non_sprite |= ns
        anim_refs |= ar
        shaders.update(sh)
        materials.update(ma)
        scripts.update(sc)
        sr_links.extend(srl)
        failed_by_file[f] = fp

    # Any AnimationClip pptrCurveMapping target may directly reference a Texture2D OR swap a Sprite onto a renderer
    # whose Material is non-default (even if its initial m_Sprite is null/different).
    for rk in anim_refs:
        non_sprite.add(rk)
        if rk in sprite_to_tex:
            non_sprite.add(sprite_to_tex[rk])

    # Any Material outside Unity's built-in non-displacing Sprite/UI defaults (including any Material that failed
    # to parse in Pass 1) may displace UVs or sample outside textureRect + 1 px.
    local_files = {f.lower() for f in files}
    default_mats = {mk for mk in materials if _is_default_sprite_material(mk, materials, shaders, local_files)}
    for sp_key, mats in sr_links:
        tk = sprite_to_tex.get(sp_key)
        if tk is None:
            continue
        for mk in mats:
            if mk not in default_mats:
                non_sprite.add(tk)
                break

    # Candidate non-readable Point textures with >= 1 Sprite ref and 0 non-Sprite/custom-shader refs so far.
    cand_keys = {
        k for k, (_w, _h, filt, rd) in tex_meta.items()
        if filt == rules.POINT and not rd and k in sprite_raw_boxes and k not in non_sprite
    }
    cand_sprite_to_tex = {sk: tk for sk, tk in sprite_to_tex.items() if tk in cand_keys}
    image_scripts = {k for k, (ns, cls) in scripts.items() if cls == "Image" and ns == "UnityEngine.UI"}

    return {
        "files": list(files),
        "tex_meta": tex_meta,
        "sprite_raw_boxes": dict(sprite_raw_boxes),
        "non_sprite": non_sprite,
        "cand_keys": cand_keys,
        "cand_sprite_to_tex": cand_sprite_to_tex,
        "image_scripts": image_scripts,
        "default_mats": default_mats,
        "failed_by_file": failed_by_file,
    }


def audit_pass2_finalize(state, p2_hits):
    """Applies Pass 2 taint hits onto `state` from `audit_pass1_merge` and returns per-file audit dicts."""
    tex_meta = state["tex_meta"]
    sprite_raw_boxes = state["sprite_raw_boxes"]
    cand_keys = state["cand_keys"]
    non_sprite = set(state["non_sprite"])
    for hits in p2_hits:
        non_sprite |= hits

    per_file = collections.defaultdict(lambda: {"sprite_ids": set(), "mask_boxes": {}})
    for k in sprite_raw_boxes:
        if k not in tex_meta:
            continue
        f_low, pid = k
        per_file[f_low]["sprite_ids"].add(pid)
        if k in cand_keys and k not in non_sprite:
            tw, th = tex_meta[k][0], tex_meta[k][1]
            resolved = []
            for (x0, y0, x1, y1), uv_norm in sprite_raw_boxes[k]:
                if uv_norm is not None:
                    umin, vmin, umax, vmax = uv_norm
                    x0 = min(x0, umin * tw)
                    y0 = min(y0, vmin * th)
                    x1 = max(x1, umax * tw)
                    y1 = max(y1, vmax * th)
                resolved.append((x0, y0, x1, y1))
            if resolved:
                per_file[f_low]["mask_boxes"][pid] = resolved
    return dict(per_file)


def _encode_pass1_result(res):
    tm, sb, st, ns, ar, sh, ma, sc, srl, fp = res
    return {
        "tm": [[f, pid, w, h, filt, rd] for (f, pid), (w, h, filt, rd) in tm.items()],
        "sb": [
            [f, pid, [[list(box), list(uv) if uv is not None else None] for box, uv in boxes]]
            for (f, pid), boxes in sb.items()
        ],
        "st": [[sf, spid, tf, tpid] for (sf, spid), (tf, tpid) in st.items()],
        "ns": [[f, pid] for f, pid in ns],
        "ar": [[f, pid] for f, pid in ar],
        "sh": [[f, pid, sname] for (f, pid), sname in sh.items()],
        "ma": [[f, pid, mname, [shk[0], shk[1]] if shk is not None else None] for (f, pid), (mname, shk) in ma.items()],
        "sc": [[f, pid, ns_s, cls] for (f, pid), (ns_s, cls) in sc.items()],
        "srl": [[[sf, spid], [[mf, mpid] for mf, mpid in mats]] for (sf, spid), mats in srl],
        "fp": list(fp),
    }


def _decode_pass1_result(d):
    tm = {(f, pid): (w, h, filt, rd) for f, pid, w, h, filt, rd in d["tm"]}
    sb = {
        (f, pid): [(tuple(box), tuple(uv) if uv is not None else None) for box, uv in boxes]
        for f, pid, boxes in d["sb"]
    }
    st = {(sf, spid): (tf, tpid) for sf, spid, tf, tpid in d["st"]}
    ns = {(f, pid) for f, pid in d["ns"]}
    ar = {(f, pid) for f, pid in d["ar"]}
    sh = {(f, pid): sname for f, pid, sname in d["sh"]}
    ma = {(f, pid): (mname, tuple(shk) if shk is not None else None) for f, pid, mname, shk in d["ma"]}
    sc = {(f, pid): (ns_s, cls) for f, pid, ns_s, cls in d["sc"]}
    srl = [((sf, spid), [(mf, mpid) for mf, mpid in mats]) for (sf, spid), mats in d["srl"]]
    fp = set(d["fp"])
    return tm, sb, st, ns, ar, sh, ma, sc, srl, fp


def audit_pass1_shard(data_dir, files):
    """Runs Pass 1 on a subset of serialized files and returns a Python-JSON payload (preserving 64-bit path IDs)."""
    data_str = str(data_dir)
    out = {}
    for i, f in enumerate(files):
        out[f] = _encode_pass1_result(_audit_pass1_file((data_str, f)))
        if (i + 1) % 8 == 0:
            gc.collect()
    gc.collect()
    return json.dumps(out, separators=(",", ":"))


def audit_merge_pass1_shards(all_files, shard_jsons):
    """Merges Pass 1 shard JSONs in canonical `all_files` order. Returns `(state, pass2_query_json_or_None)`."""
    by_file = {}
    for raw in shard_jsons:
        if not raw:
            continue
        for fname, encoded in json.loads(raw).items():
            if fname in by_file:
                raise ValueError(f"duplicate audit pass 1 result for {fname}")
            by_file[fname] = _decode_pass1_result(encoded)
    missing = [f for f in all_files if f not in by_file]
    if missing:
        raise ValueError(f"missing audit pass 1 results for {len(missing)} files, first {missing[0]}")
    extra = sorted(set(by_file) - set(all_files))
    if extra:
        raise ValueError(f"unexpected audit pass 1 results for {len(extra)} files, first {extra[0]}")
    state = audit_pass1_merge(all_files, [by_file[f] for f in all_files])
    if not state["cand_keys"]:
        return state, None
    query = {
        "ck": [[f, pid] for f, pid in state["cand_keys"]],
        "cst": [[sf, spid, tf, tpid] for (sf, spid), (tf, tpid) in state["cand_sprite_to_tex"].items()],
        "is": [[f, pid] for f, pid in state["image_scripts"]],
        "dm": [[f, pid] for f, pid in state["default_mats"]],
        "fp": {f: list(pids) for f, pids in state["failed_by_file"].items() if pids},
    }
    return state, json.dumps(query, separators=(",", ":"))


def audit_pass2_shard(data_dir, files, query_json):
    """Runs Pass 2 raw-byte scans on a subset of serialized files and returns a JSON list of tainted keys."""
    if not files or not query_json:
        return "[]"
    q = json.loads(query_json)
    cand_keys = {(f, pid) for f, pid in q["ck"]}
    if not cand_keys:
        return "[]"
    cand_sprite_to_tex = {(sf, spid): (tf, tpid) for sf, spid, tf, tpid in q["cst"]}
    image_scripts = {(f, pid) for f, pid in q["is"]}
    default_mats = {(f, pid) for f, pid in q["dm"]}
    failed_by_file = {f: set(pids) for f, pids in q["fp"].items()}
    data_str = str(data_dir)
    hits = set()
    for i, f in enumerate(files):
        hits |= _audit_pass2_scan_file(
            (data_str, f, cand_keys, cand_sprite_to_tex, image_scripts, default_mats, failed_by_file.get(f, set()))
        )
        if (i + 1) % 8 == 0:
            gc.collect()
    gc.collect()
    return json.dumps([[f, pid] for f, pid in hits], separators=(",", ":"))


def audit_finalize_shards(state, hit_jsons):
    """Finalizes `sprite_audit` from `state` and Pass 2 shard JSON hit lists."""
    p2_hits = [{(f, pid) for f, pid in json.loads(raw)} for raw in hit_jsons if raw]
    return audit_pass2_finalize(state, p2_hits)


def dump_sprite_audit_subset(sprite_audit, files):
    """Serializes only the `sprite_audit` entries for `files` to Python JSON (preserving 64-bit path IDs)."""
    want = {f.lower() for f in files}
    out = {}
    for f_low in sorted(want):
        entry = sprite_audit.get(f_low)
        if entry is None:
            continue
        out[f_low] = {
            "s": sorted(entry["sprite_ids"]),
            "m": [[pid, [list(box) for box in boxes]] for pid, boxes in entry["mask_boxes"].items()],
        }
    return json.dumps(out, separators=(",", ":"))


def load_sprite_audit_subset(audit_json):
    """Deserializes a `dump_sprite_audit_subset` payload back into `{file_lower: {"sprite_ids", "mask_boxes"}}`."""
    if not audit_json:
        return {}
    raw = json.loads(audit_json)
    return {
        f_low: {
            "sprite_ids": set(entry["s"]),
            "mask_boxes": {pid: [tuple(box) for box in boxes] for pid, boxes in entry["m"]},
        }
        for f_low, entry in raw.items()
    }


def audit_sprite_textures(data_dir, jobs=1):
    """Cross-file audit of Sprite and non-Sprite Texture2D references across every serialized file in `data_dir`.

    Returns `{file_lower: {"sprite_ids": set[int], "mask_boxes": {pid: [(x0, y0, x1, y1), ...]}}}`:
    - `sprite_ids`: every Texture2D path_id in that file referenced by any Sprite's `m_RD.texture`;
    - `mask_boxes`: ONLY eligible Sprite-exclusive Point Texture2Ds (`filter_mode == POINT`, `isReadable == False`,
      `>= 1` Sprite reference, zero non-Sprite references across Materials, ParticleSystems, AnimationClips,
      MonoBehaviours, ResourceManager.m_Container, Sprite.alphaTexture/secondaryTextures, and zero SpriteRenderer /
      UI Image bindings using non-default/custom shaders), mapped to the full cross-file union of referencing Sprites'
      reachable pixel bounding boxes."""
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        return {}
    files = subst.serialized_files(data_dir)
    if not files:
        return {}

    p1_jobs = [(str(data_dir), f) for f in files]
    if jobs > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            p1_results = list(pool.map(_audit_pass1_file, p1_jobs))
    else:
        p1_results = []
        for i, j in enumerate(p1_jobs):
            p1_results.append(_audit_pass1_file(j))
            if (i + 1) % 8 == 0:
                gc.collect()
        gc.collect()

    state = audit_pass1_merge(files, p1_results)

    p2_hits = []
    if state["cand_keys"]:
        p2_jobs = [
            (str(data_dir), f, state["cand_keys"], state["cand_sprite_to_tex"], state["image_scripts"],
             state["default_mats"], state["failed_by_file"].get(f, set()))
            for f in files
        ]
        if jobs > 1:
            with ProcessPoolExecutor(max_workers=jobs) as pool:
                p2_hits = list(pool.map(_audit_pass2_scan_file, p2_jobs))
        else:
            for i, j in enumerate(p2_jobs):
                p2_hits.append(_audit_pass2_scan_file(j))
                if (i + 1) % 8 == 0:
                    gc.collect()
            gc.collect()

    return audit_pass2_finalize(state, p2_hits)


def _audit_sprite_textures_cached(data_dir, jobs=1):
    key = str(Path(data_dir).resolve())
    cached = _SPRITE_AUDIT_CACHE.get(key)
    if cached is None:
        cached = audit_sprite_textures(data_dir, jobs=jobs)
        _SPRITE_AUDIT_CACHE[key] = cached
    return cached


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
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001
            continue
        tex = d.get("m_RD", {}).get("texture", {})
        if tex.get("m_FileID", 0) == 0:
            pid = tex.get("m_PathID", 0)
            if pid:
                ids.add(pid)
    return ids


def _close_unitypy_env(env):
    """Closes any underlying file readers held by a loaded UnityPy environment."""
    seen = set()
    stack = []
    for attr in ("files", "cabs"):
        mapping = getattr(env, attr, None)
        if isinstance(mapping, dict):
            stack.extend(mapping.values())
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        sub = getattr(item, "files", None)
        if isinstance(sub, dict):
            stack.extend(sub.values())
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


def _make_decision(tex, info, filter_mode, wrap_u, wrap_v, wrap_repeat, w, h, fmt, mips, why, texels, t0,
                   dead_pixels=0, p8_cache=None):
    decision = {"name": tex.m_Name, "logical": [tex.m_Width, tex.m_Height], "source_format": int(tex.m_TextureFormat),
                "readable": bool(tex.m_IsReadable), "filter": filter_mode, "wrap": [wrap_u, wrap_v],
                "wrap_repeat": wrap_repeat, "source_bytes": info.data_size, "stored": [w, h], "format": fmt,
                "mips": mips, "why": why, "texel_bytes": len(texels), "seconds": round(time.time() - t0, 3)}
    if dead_pixels:
        decision["dead_pixels_masked"] = dead_pixels
    if p8_cache:
        if "psnr_p8" in p8_cache:
            decision["psnr_p8"] = p8_cache["psnr_p8"]
        if "psnr_dxt" in p8_cache:
            decision["psnr_dxt"] = p8_cache["psnr_dxt"]
    return decision


def _encode_single_channel_texture(tex, raw, filter_mode, wrap_u, wrap_v, wrap_repeat, t0):
    sha = hashlib.sha256(raw).digest()
    info = subst.asset_info(tex, sha)
    fmt, w, h, mips, why = rules.decide(
        tex.m_Name, tex.m_Width, tex.m_Height, int(tex.m_TextureFormat), tex.m_MipCount, filter_mode,
        wrap_repeat=wrap_repeat,
    )
    texels = _encode_single_channel_chain(
        raw, tex.m_Width, tex.m_Height, w, h, mips, point=(filter_mode == rules.POINT),
    )
    decision = _make_decision(tex, info, filter_mode, wrap_u, wrap_v, wrap_repeat, w, h, fmt, mips, why, texels, t0)
    return info.__dict__, fmt, w, h, mips, texels, decision


def _encode_rgba_texture(tex, raw, rgba, filter_mode, wrap_u, wrap_v, wrap_repeat, boxes, t0):
    """Encodes one decoded RGBA texture in its own scope so `rgba`, `cache`, and `at` release before yielding."""
    sha = hashlib.sha256(raw).digest()
    info = subst.asset_info(tex, sha)
    dead_pixels = 0
    if boxes:
        rgba, dead_pixels = rules.mask_outside_rects(rgba, boxes, margin=1)

    cache = {}
    p8_cache = {}

    def at(w, h, point=False):
        key = (w, h, point)
        if key not in cache:
            cache[key] = rules.resample(rgba, w, h, point=point)
        return cache[key]

    try:
        fmt, w, h, mips, why = rules.decide(
            tex.m_Name, tex.m_Width, tex.m_Height, int(tex.m_TextureFormat),
            tex.m_MipCount, filter_mode, at, rgba, wrap_repeat=wrap_repeat, p8_cache=p8_cache,
        )
        if fmt == "P8_ABGR" and why == "p8-quant" and "bytes" in p8_cache and (w, h) == (tex.m_Width, tex.m_Height):
            texels = p8_cache["bytes"]
        else:
            level = at(w, h, point=(filter_mode == rules.POINT))
            if fmt == "P8_ABGR" and why == "p8-quant":
                texels = subst.encode_paletted(level, bits=8, quantize=True)
            elif rubinite_dxt is not None and mips == 1 and fmt in ("DXT1", "DXT1A", "DXT5") and not (w % 4 or h % 4):
                # Borrow the contiguous bottom-first RGBA array directly in JS. Multi-level
                # and padded textures still use the shared reference encoder.
                import numpy as np

                level_c = np.ascontiguousarray(level, dtype=np.uint8)
                texels = bytearray(subst.level_bytes(FORMATS[fmt], w, h))
                rubinite_dxt.encode(memoryview(level_c), w, h, fmt, memoryview(texels))
                del level_c
            else:
                texels = subst.mip_chain(level, FORMATS[fmt], mips)
        decision = _make_decision(
            tex, info, filter_mode, wrap_u, wrap_v, wrap_repeat, w, h, fmt, mips, why, texels, t0,
            dead_pixels=dead_pixels, p8_cache=p8_cache,
        )
        return info.__dict__, fmt, w, h, mips, texels, decision
    finally:
        cache.clear()
        p8_cache.clear()


def iter_file(job):
    """Yields each Texture2D the pack takes of one serialized file: (key, AssetInfo dict, format, w, h, mips, texels,
    decision). Streaming one texture at a time keeps uncompressed texels out of memory in Pyodide workers."""
    if len(job) == 6:
        data_dir, name, only, path_ids, approved, file_audit = job
    else:
        data_dir, name, only, path_ids, approved = job
        file_audit = None
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / name))
    sprite_tex_ids = file_audit.get("sprite_ids") if file_audit is not None else None
    mask_boxes_by_pid = file_audit.get("mask_boxes", {}) if file_audit is not None else {}
    try:
        processed = 0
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
            except MemoryError:
                raise  # Let the browser retry with a single Python heap.
            except Exception as e:  # noqa: BLE001
                yield ((name, obj.path_id), None, None, 0, 0, 0, None, {"name": tex.m_Name, "error": str(e)})
                continue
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

            # Mask dead pixels strictly outside referencing Sprites' reachable rects/UVs on Sprite-exclusive
            # non-readable Point textures before counting unique colors and encoding.
            boxes = mask_boxes_by_pid.get(obj.path_id) if (filter_mode == rules.POINT and not tex.m_IsReadable) else None
            direct_1ch = (not boxes) and _can_direct_single_channel(tex, raw)
            if direct_1ch:
                encoded = _encode_single_channel_texture(tex, raw, filter_mode, wrap_u, wrap_v, wrap_repeat, t0)
                del raw
            else:
                try:
                    rgba = decode_rgba(tex, raw)
                except MemoryError:
                    raise  # Let the browser retry with a single Python heap.
                except Exception as e:  # noqa: BLE001
                    del raw
                    yield ((name, obj.path_id), None, None, 0, 0, 0, None, {"name": tex.m_Name, "error": str(e)})
                    continue
                encoded = _encode_rgba_texture(tex, raw, rgba, filter_mode, wrap_u, wrap_v, wrap_repeat, boxes, t0)
                del rgba, raw
            big_tex = tex.m_Width * tex.m_Height >= 2_000_000
            yield ((name, obj.path_id), *encoded)
            del encoded
            processed += 1
            if big_tex or processed % 32 == 0:
                gc.collect()
    finally:
        _close_unitypy_env(env)
        del env


def build_file(job):
    """Every Texture2D the pack takes of one serialized file: [(key, AssetInfo dict, format, w, h, mips, texels,
    decision)]. job: (data folder, file name, name regex or None, path IDs or None, approved readable allowlist[,
    optional per-file sprite audit dict])."""
    return list(iter_file(job))


def plan_jobs(textures, data_dir, only, approved, chunk_bytes=64 << 20, sprite_audit=None):
    """build_file jobs from an inventory's textures ([{file, path_id, info: {data_size}}]), the biggest files first, a
    big file split into chunks of about `chunk_bytes` of source texels, so one doesn't hold a pool."""
    if sprite_audit is None:
        sprite_audit = _audit_sprite_textures_cached(data_dir, jobs=1)
    files = sorted({t["file"] for t in textures})
    weight = {f: 0 for f in files}
    sizes = {}
    for t in textures:
        weight[t["file"]] += t["info"]["data_size"]
        sizes[(t["file"], t["path_id"])] = t["info"]["data_size"]
    jobs = []
    for f in sorted(files, key=lambda f: -weight[f]):
        f_audit = sprite_audit.get(f.lower(), {"sprite_ids": set(), "mask_boxes": {}})
        f_sprite_ids = f_audit.get("sprite_ids", set())
        f_mask_boxes = f_audit.get("mask_boxes", {})
        ids = sorted(t["path_id"] for t in textures if t["file"] == f)
        chunk, size = [], 0
        for pid in ids:
            chunk.append(pid)
            size += sizes[(f, pid)]
            if size > chunk_bytes:
                cset = set(chunk)
                sub_audit = {"sprite_ids": f_sprite_ids,
                             "mask_boxes": {p: f_mask_boxes[p] for p in cset if p in f_mask_boxes}}
                jobs.append((str(data_dir), f, only, cset, approved, sub_audit))
                chunk, size = [], 0
        if chunk:
            cset = set(chunk)
            sub_audit = {"sprite_ids": f_sprite_ids,
                         "mask_boxes": {p: f_mask_boxes[p] for p in cset if p in f_mask_boxes}}
            jobs.append((str(data_dir), f, only, cset, approved, sub_audit))
    return jobs
