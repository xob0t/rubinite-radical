"""Fast static whole-game preflight scanner for Rubinite on Radical.

Scans Rubinite's shipped Unity scenes, prefabs, materials, shaders, and managed assemblies
(`Assembly-CSharp*.dll`) to catch whole classes of engine/port bugs before playtesting:

  1. Unity `MonoBehaviour` message coverage (`Assembly-CSharp*.dll` vs Radical runtime)
  2. Shipped Material / Shader keyword audit vs Vita Cg (`recovered/cg/`) & Radical built-ins
  3. Directly-shown `RenderTexture` scale & CDRAM audit (`RawImage` + `VitaQuality.cs`)
  4. Pooled / multi-spawner & boss prefab perf/audio traps (`ColliderTrigger`, particle/FMOD bursts,
     `Game/Distortion`/`EFFECT_BUMP`, `FireFXController` external animation conflicts,
     same-layer multi-material interleaved sprite groups)
  5. Timeline / `PlayableDirector` (`AnimationTrack` curves/infinite clips, FMOD events,
     unhandled track types) & `SpriteShapeController` static audit

Usage:
    python -I tools/audit_game.py [--game <Rubinite folder>] [--radical <radical checkout>]
                                  [--json <report.json>] [--out <report.md>] [--check]
"""

import argparse
import collections
import json
import math
import mmap
import os
import re
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "scripts"))

SKIP_DATA_SUFFIXES = (".resS", ".resource", ".json", ".info", ".config", ".txt", ".bin")
UNITY_BUILTIN_FILES = ("Resources/unity default resources", "Resources/unity_builtin_extra")

# Unity ClassIDs used by the fast format-22 reader.
CID_GAME_OBJECT = 1
CID_TRANSFORM = 4
CID_MATERIAL = 21
CID_MESH_RENDERER = 23
CID_SHADER = 48
CID_POLYGON_COLLIDER_2D = 60
CID_EDGE_COLLIDER_2D = 68
CID_ANIMATION_CLIP = 74
CID_TAG_MANAGER = 78
CID_RENDER_TEXTURE = 84
CID_ANIMATOR = 95
CID_TRAIL_RENDERER = 96
CID_MONO_BEHAVIOUR = 114
CID_MONO_SCRIPT = 115
CID_LINE_RENDERER = 120
CID_SKINNED_MESH_RENDERER = 137
CID_BUILD_SETTINGS = 141
CID_PARTICLE_SYSTEM = 198
CID_PARTICLE_SYSTEM_RENDERER = 199
CID_SPRITE_RENDERER = 212
CID_RECT_TRANSFORM = 224
CID_PLAYABLE_DIRECTOR = 320
CID_CANVAS = 223
CID_TILEMAP_RENDERER = 483693784
CID_SPRITE_SHAPE_RENDERER = 1971053207

VALID_SECTIONS = ("messages", "materials", "rt", "prefabs", "timeline")

# UI Graphic subclasses whose first serialized field (offset 0) is UnityEngine.UI.Graphic.m_Material (PPtr<Material>).
TYPED_GRAPHIC_MATERIAL_CLASSES = {
    "Image",
    "RawImage",
    "Text",
    "TextMeshProUGUI",
    "USpriteUGUI",
}

RENDERER_CIDS = {
    CID_MESH_RENDERER,
    CID_TRAIL_RENDERER,
    CID_LINE_RENDERER,
    CID_SKINNED_MESH_RENDERER,
    CID_PARTICLE_SYSTEM_RENDERER,
    CID_SPRITE_RENDERER,
    CID_TILEMAP_RENDERER,
    CID_SPRITE_SHAPE_RENDERER,
}

# Standard Unity runtime MonoBehaviour callbacks (editor-only OnDrawGizmos*, OnValidate, Reset excluded).
STANDARD_UNITY_CALLBACKS = {
    "Awake", "Start", "Update", "FixedUpdate", "LateUpdate",
    "OnEnable", "OnDisable", "OnDestroy",
    "OnApplicationFocus", "OnApplicationPause", "OnApplicationQuit",
    "OnAnimatorIK", "OnAnimatorMove",
    "OnAudioFilterRead",
    "OnBecameInvisible", "OnBecameVisible",
    "OnBeforeTransformParentChanged", "OnTransformChildrenChanged", "OnTransformParentChanged",
    "OnCanvasGroupChanged", "OnCanvasHierarchyChanged", "OnRectTransformDimensionsChange",
    "OnDidApplyAnimationProperties",
    "OnCollisionEnter", "OnCollisionStay", "OnCollisionExit",
    "OnCollisionEnter2D", "OnCollisionStay2D", "OnCollisionExit2D",
    "OnTriggerEnter", "OnTriggerStay", "OnTriggerExit",
    "OnTriggerEnter2D", "OnTriggerStay2D", "OnTriggerExit2D",
    "OnControllerColliderHit",
    "OnJointBreak", "OnJointBreak2D",
    "OnParticleCollision", "OnParticleSystemStopped", "OnParticleTrigger", "OnParticleUpdateJobScheduled",
    "OnPreCull", "OnPreRender", "OnPostRender", "OnRenderImage", "OnRenderObject", "OnWillRenderObject",
    "OnGUI",
    "OnMouseDown", "OnMouseDrag", "OnMouseEnter", "OnMouseExit", "OnMouseOver", "OnMouseUp", "OnMouseUpAsButton",
    "OnLevelWasLoaded",
    "OnBeforeSerialize", "OnAfterDeserialize",
}

EDITOR_ONLY_CALLBACKS = {"OnDrawGizmos", "OnDrawGizmosSelected", "OnValidate", "Reset"}

# Harmless Unity engine/platform/rendering keywords that do not alter custom 2D shader appearance on Vita.
BENIGN_ENGINE_KEYWORDS = {
    "INSTANCING_ON",
    "PROCEDURAL_INSTANCING_ON",
    "STEREO_INSTANCING_ON",
    "STEREO_MULTIVIEW_ON",
    "STEREO_CUBEMAP_RENDER_ON",
    "UNITY_SINGLE_PASS_STEREO",
    "FOG_LINEAR",
    "FOG_EXP",
    "FOG_EXP2",
    "SOFTPARTICLES_ON",
    "LIGHTMAP_ON",
    "DIRLIGHTMAP_COMBINED",
    "DYNAMICLIGHTMAP_ON",
    "LIGHTPROBE_SH",
    "SHADOWS_SCREEN",
    "SHADOWS_SHADOWMASK",
    "UNITY_HDR_ON",
    "_REQUIRE_UV2",
    "_NORMALMAP",
    "PIXELSNAP_ON",
    "ETC1_EXTERNAL_ALPHA",
    "_COLOROVERLAY_ON",
    "UNITY_UI_CLIP_RECT",
    "UNITY_UI_ALPHACLIP",
}

# Unity RenderTexture ColorFormat / GraphicsFormat -> approximate bytes per pixel for CDRAM estimation.
# GraphicsFormat enum values (Unity 6): 4/5=R8/R8G8, 8=R8G8B8A8_SRGB, 9=R8G8B8A8_UNorm, 48=R16G16B16A16_SFloat,
# Legacy RenderTextureFormat: 0=ARGB32(4), 2=ARGBHalf(8), 7=Default(4), 9=ARGBFloat(16), 11=ARGBHalf, 16=R8(1), 14=RFloat(4), 15=RHalf(2)
# DepthStencilFormat (GraphicsFormat): 0=None, 90=D16(2), 91=D24_UNorm(4), 92=D24_UNorm_S8_UInt(4), 93=D32_SFloat(4), 94=D32_SFloat_S8_UInt(8->4 on Vita)
RT_COLOR_BPP = {
    0: 4, 1: 2, 2: 8, 4: 1, 5: 1, 7: 4, 8: 4, 9: 4, 10: 4, 11: 8, 12: 4, 14: 4, 15: 2, 16: 1,
    45: 2, 46: 4, 48: 8, 52: 16,
}
RT_DEPTH_BPP = {
    0: 0, 90: 2, 91: 4, 92: 4, 93: 4, 94: 8,
}


# ====================================================================================================
# 1. Pure-Python fast ECMA-335 PE/CLI metadata reader (zero external deps, ~0.1s for all Managed DLLs)
# ====================================================================================================

_CODED_INDEX_SPECS = {
    "TypeDefOrRef": (2, (0x02, 0x01, 0x1B)),
    "HasConstant": (2, (0x04, 0x08, 0x17)),
    "HasCustomAttribute": (5, (0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14, 0x11, 0x1A, 0x1B, 0x20, 0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B)),
    "HasFieldMarshal": (1, (0x04, 0x08)),
    "HasDeclSecurity": (2, (0x02, 0x06, 0x20)),
    "MemberRefParent": (3, (0x02, 0x01, 0x1A, 0x06, 0x1B)),
    "HasSemantics": (1, (0x14, 0x17)),
    "MethodDefOrRef": (1, (0x06, 0x0A)),
    "MemberForwarded": (1, (0x04, 0x06)),
    "Implementation": (2, (0x26, 0x23, 0x27)),
    "CustomAttributeType": (3, (0x06, 0x0A)),
    "ResolutionScope": (2, (0x00, 0x1A, 0x23, 0x01)),
    "TypeOrMethodDef": (1, (0x02, 0x06)),
}


def _read_compressed_uint(buf, pos):
    b0 = buf[pos]
    if (b0 & 0x80) == 0:
        return b0, pos + 1
    if (b0 & 0xC0) == 0x80:
        return ((b0 & 0x3F) << 8) | buf[pos + 1], pos + 2
    return (((b0 & 0x1F) << 24) | (buf[pos + 1] << 16) | (buf[pos + 2] << 8) | buf[pos + 3]), pos + 4


def _read_cstr_bytes(buf, pos):
    end = buf.find(b"\0", pos)
    if end < 0:
        return ""
    return buf[pos:end].decode("utf-8", "replace")


def parse_dotnet_assembly(path):
    """Fast pure-Python ECMA-335 CLI metadata parser.

    Returns (bases, methods_by_type):
      - bases: {full_type_name: base_full_type_name or None}
      - methods_by_type: {full_type_name: [instance non-abstract method names]}
    """
    buf = Path(path).read_bytes()
    if len(buf) < 0x80 or buf[:2] != b"MZ":
        return {}, {}
    pe_off = struct.unpack_from("<I", buf, 0x3C)[0]
    if pe_off + 24 > len(buf) or buf[pe_off:pe_off + 4] != b"PE\0\0":
        return {}, {}
    num_sections = struct.unpack_from("<H", buf, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", buf, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", buf, opt_off)[0]
    dd_off = opt_off + (96 if magic == 0x10B else 112)
    cli_rva, cli_size = struct.unpack_from("<II", buf, dd_off + 14 * 8)
    if cli_rva == 0 or cli_size == 0:
        return {}, {}

    sec_off = opt_off + opt_size
    sections = []
    for i in range(num_sections):
        so = sec_off + i * 40
        vsize, vrva, rsize, roff = struct.unpack_from("<IIII", buf, so + 8)
        sections.append((vrva, max(vsize, rsize), roff))

    def rva_to_off(rva):
        for vrva, span, roff in sections:
            if vrva <= rva < vrva + span:
                return roff + (rva - vrva)
        return None

    cli_off = rva_to_off(cli_rva)
    if cli_off is None:
        return {}, {}
    md_rva, md_size = struct.unpack_from("<II", buf, cli_off + 8)
    md_off = rva_to_off(md_rva)
    if md_off is None or buf[md_off:md_off + 4] != b"BSJB":
        return {}, {}

    ver_len = struct.unpack_from("<I", buf, md_off + 12)[0]
    pos = md_off + 16 + ver_len
    pos = (pos + 3) & ~3
    num_streams = struct.unpack_from("<H", buf, pos + 2)[0]
    pos += 4
    streams = {}
    for _ in range(num_streams):
        soff, ssz = struct.unpack_from("<II", buf, pos)
        pos += 8
        end = buf.index(b"\0", pos)
        sname = buf[pos:end].decode("ascii", "replace")
        pos = ((end + 1) + 3) & ~3
        streams[sname] = (md_off + soff, ssz)

    tstream = streams.get("#~") or streams.get("#-")
    if not tstream or "#Strings" not in streams or "#Blob" not in streams:
        return {}, {}

    str_base = streams["#Strings"][0]
    blob_base = streams["#Blob"][0]
    tp = tstream[0]
    heap_sizes = buf[tp + 6]
    valid_mask, _sorted_mask = struct.unpack_from("<QQ", buf, tp + 8)
    tp += 24

    row_counts = {}
    for tid in range(64):
        if (valid_mask >> tid) & 1:
            row_counts[tid] = struct.unpack_from("<I", buf, tp)[0]
            tp += 4

    str_sz = 4 if (heap_sizes & 1) else 2
    guid_sz = 4 if (heap_sizes & 2) else 2
    blob_sz = 4 if (heap_sizes & 4) else 2

    def tbl_sz(tid):
        return 4 if row_counts.get(tid, 0) >= 65536 else 2

    def coded_sz(kind):
        bits, tids = _CODED_INDEX_SPECS[kind]
        limit = 1 << (16 - bits)
        mx = max((row_counts.get(t, 0) for t in tids), default=0)
        return 4 if mx >= limit else 2

    # ECMA-335 row sizes for tables 0x00..0x29 (up to NestedClass = 0x29).
    row_sizes = {
        0x00: 2 + str_sz + 3 * guid_sz,                                         # Module
        0x01: coded_sz("ResolutionScope") + 2 * str_sz,                         # TypeRef
        0x02: 4 + 2 * str_sz + coded_sz("TypeDefOrRef") + tbl_sz(0x04) + tbl_sz(0x06),  # TypeDef
        0x03: tbl_sz(0x04),                                                     # FieldPtr
        0x04: 2 + str_sz + blob_sz,                                             # Field
        0x05: tbl_sz(0x06),                                                     # MethodPtr
        0x06: 4 + 2 + 2 + str_sz + blob_sz + tbl_sz(0x08),                      # MethodDef
        0x07: tbl_sz(0x08),                                                     # ParamPtr
        0x08: 2 + 2 + str_sz,                                                   # Param
        0x09: tbl_sz(0x02) + coded_sz("TypeDefOrRef"),                          # InterfaceImpl
        0x0A: coded_sz("MemberRefParent") + str_sz + blob_sz,                   # MemberRef
        0x0B: 2 + coded_sz("HasConstant") + blob_sz,                            # Constant
        0x0C: coded_sz("HasCustomAttribute") + coded_sz("CustomAttributeType") + blob_sz,  # CustomAttribute
        0x0D: coded_sz("HasFieldMarshal") + blob_sz,                            # FieldMarshal
        0x0E: 2 + coded_sz("HasDeclSecurity") + blob_sz,                        # DeclSecurity
        0x0F: 2 + 4 + tbl_sz(0x02),                                             # ClassLayout
        0x10: 4 + tbl_sz(0x04),                                                 # FieldLayout
        0x11: blob_sz,                                                          # StandAloneSig
        0x12: tbl_sz(0x02) + tbl_sz(0x14),                                      # EventMap
        0x13: tbl_sz(0x14),                                                     # EventPtr
        0x14: 2 + str_sz + coded_sz("TypeDefOrRef"),                            # Event
        0x15: tbl_sz(0x02) + tbl_sz(0x17),                                      # PropertyMap
        0x16: tbl_sz(0x17),                                                     # PropertyPtr
        0x17: 2 + str_sz + blob_sz,                                             # Property
        0x18: 2 + tbl_sz(0x06) + coded_sz("HasSemantics"),                      # MethodSemantics
        0x19: tbl_sz(0x02) + 2 * coded_sz("MethodDefOrRef"),                    # MethodImpl
        0x1A: str_sz,                                                           # ModuleRef
        0x1B: blob_sz,                                                          # TypeSpec
        0x1C: 2 + coded_sz("MemberForwarded") + str_sz + tbl_sz(0x1A),          # ImplMap
        0x1D: 4 + tbl_sz(0x04),                                                 # FieldRVA
        0x1E: 8,                                                                # ENCLog
        0x1F: 4,                                                                # ENCMap
        0x20: 4 + 8 + 4 + blob_sz + 2 * str_sz,                                 # Assembly
        0x21: 4,                                                                # AssemblyProcessor
        0x22: 12,                                                               # AssemblyOS
        0x23: 8 + 4 + blob_sz + 2 * str_sz + blob_sz,                           # AssemblyRef
        0x24: 4 + tbl_sz(0x23),                                                 # AssemblyRefProcessor
        0x25: 12 + tbl_sz(0x23),                                                # AssemblyRefOS
        0x26: 4 + str_sz + blob_sz,                                             # File
        0x27: 4 + 4 + 2 * str_sz + coded_sz("Implementation"),                  # ExportedType
        0x28: 4 + 4 + str_sz + coded_sz("Implementation"),                      # ManifestResource
        0x29: tbl_sz(0x02) + tbl_sz(0x02),                                      # NestedClass
    }

    table_offsets = {}
    cur = tp
    for tid in range(0x2A):
        if tid in row_counts:
            table_offsets[tid] = cur
            cur += row_counts[tid] * row_sizes[tid]

    def read_u(off, sz):
        return struct.unpack_from("<I" if sz == 4 else "<H", buf, off)[0]

    def read_str(idx):
        return _read_cstr_bytes(buf, str_base + idx) if idx else ""

    def read_blob(idx):
        if not idx:
            return b""
        p = blob_base + idx
        length, p = _read_compressed_uint(buf, p)
        return buf[p:p + length]

    def full_name(ns, nm):
        return f"{ns}.{nm}" if ns else nm

    # Parse TypeRef (0x01)
    type_refs = [None]
    if 0x01 in table_offsets:
        rs_sz = coded_sz("ResolutionScope")
        rsz = row_sizes[0x01]
        base = table_offsets[0x01]
        for i in range(row_counts[0x01]):
            o = base + i * rsz
            nm = read_str(read_u(o + rs_sz, str_sz))
            ns = read_str(read_u(o + rs_sz + str_sz, str_sz))
            type_refs.append(full_name(ns, nm))

    # Parse TypeSpec (0x1B)
    type_specs = [None]
    if 0x1B in table_offsets:
        base = table_offsets[0x1B]
        for i in range(row_counts[0x1B]):
            sig_idx = read_u(base + i * blob_sz, blob_sz)
            type_specs.append(read_blob(sig_idx))

    # Parse MethodDef (0x06)
    method_defs = [None]
    if 0x06 in table_offsets:
        rsz = row_sizes[0x06]
        base = table_offsets[0x06]
        for i in range(row_counts[0x06]):
            o = base + i * rsz
            flags = struct.unpack_from("<H", buf, o + 6)[0]
            nm = read_str(read_u(o + 8, str_sz))
            method_defs.append((flags, nm))

    # Parse NestedClass (0x29): nested TypeDef RID -> enclosing TypeDef RID
    enclosing_by_rid = {}
    if 0x29 in table_offsets:
        td_sz = tbl_sz(0x02)
        rsz = row_sizes[0x29]
        base = table_offsets[0x29]
        for i in range(row_counts[0x29]):
            o = base + i * rsz
            nested_rid = read_u(o, td_sz)
            enclosing_rid = read_u(o + td_sz, td_sz)
            enclosing_by_rid[nested_rid] = enclosing_rid

    # Parse TypeDef (0x02)
    td_raw = []
    raw_td_names = [None]
    if 0x02 in table_offsets:
        ext_sz = coded_sz("TypeDefOrRef")
        fld_sz = tbl_sz(0x04)
        mth_sz = tbl_sz(0x06)
        rsz = row_sizes[0x02]
        base = table_offsets[0x02]
        for i in range(row_counts[0x02]):
            o = base + i * rsz
            nm = read_str(read_u(o + 4, str_sz))
            ns = read_str(read_u(o + 4 + str_sz, str_sz))
            ext = read_u(o + 4 + 2 * str_sz, ext_sz)
            mlist = read_u(o + 4 + 2 * str_sz + ext_sz + fld_sz, mth_sz)
            raw_td_names.append((ns, nm))
            td_raw.append((i + 1, ext, mlist))

    # Build canonical TypeDef names preserving enclosing classes (Outer/Inner)
    type_defs = [None] * len(raw_td_names)

    def resolve_td_name(rid, seen=None):
        if rid < 1 or rid >= len(raw_td_names):
            return ""
        if type_defs[rid] is not None:
            return type_defs[rid]
        if seen is None:
            seen = set()
        if rid in seen:
            ns, nm = raw_td_names[rid]
            return full_name(ns, nm)
        seen.add(rid)
        ns, nm = raw_td_names[rid]
        enc = enclosing_by_rid.get(rid)
        if enc:
            res = f"{resolve_td_name(enc, seen)}/{nm}"
        else:
            res = full_name(ns, nm)
        type_defs[rid] = res
        return res

    for rid in range(1, len(raw_td_names)):
        resolve_td_name(rid)

    def resolve_tdor(val):
        if val == 0:
            return None
        tag = val & 0x3
        rid = val >> 2
        if tag == 0 and 1 <= rid < len(type_defs):
            return type_defs[rid]
        if tag == 1 and 1 <= rid < len(type_refs):
            return type_refs[rid]
        if tag == 2 and 1 <= rid < len(type_specs):
            sig = type_specs[rid]
            if len(sig) >= 3 and sig[0] == 0x15 and sig[1] in (0x11, 0x12):
                inner, _ = _read_compressed_uint(sig, 2)
                return resolve_tdor(inner)
        return None

    bases = {}
    methods_by_type = {}
    total_methods = len(method_defs)
    for idx, (rid, ext, mstart) in enumerate(td_raw):
        fn = type_defs[rid]
        if fn == "<Module>" or "<" in fn:
            continue
        bases[fn] = resolve_tdor(ext)
        mend = td_raw[idx + 1][2] if idx + 1 < len(td_raw) else total_methods
        ms = []
        for mid in range(mstart, min(mend, total_methods)):
            mrec = method_defs[mid]
            if not mrec:
                continue
            mflags, mname = mrec
            # Exclude static (0x0010) and abstract (0x0400) methods
            if (mflags & 0x0010) or (mflags & 0x0400):
                continue
            ms.append(mname)
        methods_by_type[fn] = ms
    return bases, methods_by_type


# ====================================================================================================
# 2. Audit 1: MonoBehaviour Message Coverage (Assembly-CSharp*.dll vs Radical runtime)
# ====================================================================================================

_C_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
# Match ONLY Radical's actual Unity-message dispatch/lookup call sites and dispatch tables
# (never arbitrary diagnostic string arrays or unrelated strcmp() checks).
_RADICAL_DISPATCH_CALL_RE = re.compile(
    r'\b(?:'
    r'find_message|find_method|il2cpp_class_get_method_from_name|'
    r'send_message|send_physics_message|send_hierarchy_message|send_application_message|'
    r'dispatch_camera_message|has_physics_message|managed::invoke'
    r')\s*\([^;{}]*?"(Awake|Start|Update|FixedUpdate|LateUpdate|On[A-Z][A-Za-z0-9_]*)"'
)
_RADICAL_DISPATCH_TABLE_RE = re.compile(
    r'\b(?:kPhysicsMessageNames|kDimensionMessages)\s*\[[^\]]*\]\s*=\s*\{[^}]*\}'
    r'|\bconst\s+char\*\s+kMsg\s*=\s*"[^"]+"'
    r'|\bwill_render\s*\?\s*"OnWillRenderObject"\s*:\s*visible\s*\?\s*"OnBecameVisible"\s*:\s*"OnBecameInvisible"'
    r'|\bsend\s*\(\s*\w+\s*,\s*m\.\w+\s*,\s*"[^"]+"',
    re.S,
)
_RADICAL_MSG_LIT_RE = re.compile(r'"(Awake|Start|Update|FixedUpdate|LateUpdate|On[A-Z][A-Za-z0-9_]*)"')


def collect_radical_dispatched_messages(radical_root):
    """Scan `<radical>/runtime/**/*.{cpp,h}` (ignoring comments) for dispatched Unity message registrations/tables."""
    runtime_dir = Path(radical_root) / "runtime"
    dispatched = {}
    if not runtime_dir.is_dir():
        return dispatched
    for ext in ("*.cpp", "*.h"):
        for p in sorted(runtime_dir.rglob(ext)):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            stripped = _C_COMMENT_RE.sub("", txt)
            rel = p.relative_to(runtime_dir).as_posix()
            for m in _RADICAL_DISPATCH_CALL_RE.finditer(stripped):
                name = m.group(1)
                if name in STANDARD_UNITY_CALLBACKS:
                    dispatched.setdefault(name, set()).add(rel)
            for tm in _RADICAL_DISPATCH_TABLE_RE.finditer(stripped):
                for lm in _RADICAL_MSG_LIT_RE.finditer(tm.group(0)):
                    name = lm.group(1)
                    if name in STANDARD_UNITY_CALLBACKS:
                        dispatched.setdefault(name, set()).add(rel)
    return {k: sorted(v) for k, v in sorted(dispatched.items())}


def audit_monobehaviour_messages(managed_dir, radical_root, script_instance_counts=None):
    """Audit standard Unity MonoBehaviour callbacks implemented in Assembly-CSharp*.dll vs Radical."""
    managed_dir = Path(managed_dir)
    dispatched = collect_radical_dispatched_messages(radical_root)
    dispatched_set = set(dispatched)

    primary_dlls = ("Assembly-CSharp.dll", "Assembly-CSharp-firstpass.dll")
    support_dlls = (
        "PugTool.dll", "UnityEngine.UI.dll", "Cinemachine.dll", "FMODUnity.dll",
        "InControl.dll", "AllIn1SpriteShaderAssembly.dll", "RubyTextMeshPro.dll",
        "Unity.TextMeshPro.dll", "Febucci.TextAnimator.Runtime.dll", "DOTween.dll",
        "Unity.2D.Tilemap.Extras.dll", "UnityEngine.CoreModule.dll",
    )

    bases = {}
    primary_methods = {}  # (dll, full_name) -> [methods]
    plugin_methods = {}   # (dll, full_name) -> [methods]

    for dll in primary_dlls + support_dlls:
        p = managed_dir / dll
        if not p.is_file():
            continue
        bmap, mmap = parse_dotnet_assembly(p)
        bases.update(bmap)
        if dll in primary_dlls:
            for fn, ms in mmap.items():
                primary_methods[(dll, fn)] = ms
        elif not dll.startswith("UnityEngine."):
            for fn, ms in mmap.items():
                plugin_methods[(dll, fn)] = ms

    def is_monobehaviour(fn):
        seen = set()
        cur = fn
        while cur and cur not in seen:
            seen.add(cur)
            if cur in ("UnityEngine.MonoBehaviour", "MonoBehaviour"):
                return True
            cur = bases.get(cur)
        return False

    def collect_callbacks(method_map):
        mb_count = 0
        cb_map = collections.defaultdict(list)
        for (dll, fn), ms in sorted(method_map.items()):
            if not is_monobehaviour(fn):
                continue
            mb_count += 1
            for m in sorted(set(ms)):
                if m in STANDARD_UNITY_CALLBACKS and m not in EDITOR_ONLY_CALLBACKS:
                    inst_cnt = None
                    if script_instance_counts is not None:
                        short = fn.rsplit("/", 1)[-1].rsplit(".", 1)[-1]
                        inst_cnt = script_instance_counts.get(fn, script_instance_counts.get(short, 0))
                    cb_map[m].append({"class": fn, "assembly": dll, "scene_instances": inst_cnt})
        return mb_count, cb_map

    primary_mb_count, primary_cbs = collect_callbacks(primary_methods)
    _, plugin_cbs = collect_callbacks(plugin_methods)

    missing_primary = []
    covered_primary = []
    for cb_name, entries in sorted(primary_cbs.items()):
        rec = {
            "callback": cb_name,
            "class_count": len(entries),
            "classes": entries,
            "live_classes": [e for e in entries if e["scene_instances"] is None or e["scene_instances"] > 0],
        }
        if cb_name in dispatched_set:
            rec["radical_files"] = dispatched[cb_name]
            covered_primary.append(rec)
        else:
            missing_primary.append(rec)

    missing_plugins = []
    for cb_name, entries in sorted(plugin_cbs.items()):
        if cb_name not in dispatched_set:
            live = [e for e in entries if e["scene_instances"] is None or e["scene_instances"] > 0]
            missing_plugins.append({
                "callback": cb_name,
                "class_count": len(entries),
                "classes": entries,
                "live_classes": live,
            })

    return {
        "monobehaviour_subclasses": primary_mb_count,
        "radical_dispatched_count": len(dispatched_set),
        "radical_dispatched": sorted(dispatched_set),
        "missing_in_radical": missing_primary,
        "covered_in_radical": [
            {"callback": c["callback"], "class_count": c["class_count"]} for c in covered_primary
        ],
        "missing_in_plugins": missing_plugins,
    }


# ====================================================================================================
# 3. Pure-Python fast Unity format-22 asset store
# ====================================================================================================

def _read_cstr_mm(buf, pos, limit=None):
    hi = len(buf) if limit is None else min(limit, len(buf))
    if pos < 0 or pos >= hi:
        raise ValueError("cstr start out of bounds")
    end = buf.find(b"\0", pos, hi)
    if end < 0:
        raise ValueError("unterminated cstr")
    return bytes(buf[pos:end]).decode("utf-8", "replace"), end + 1


def _read_aligned_str(buf, pos):
    n = struct.unpack_from("<i", buf, pos)[0]
    pos += 4
    if n < 0 or pos + n > len(buf):
        return "", pos
    s = bytes(buf[pos:pos + n]).decode("utf-8", "replace")
    pos += n + (-n) % 4
    return s, pos


def _parse_f22_header(buf):
    """Parse Unity format-22 SerializedFile index with strict bounds checks: returns (unity_ver_str, objs, exts) or None."""
    buf_len = len(buf)
    if buf_len < 48:
        return None
    try:
        ver = struct.unpack_from(">I", buf, 8)[0]
        if ver != 22:
            return None
        meta_size, file_size, data_off = struct.unpack_from(">IQQ", buf, 20)
        if meta_size == 0 or file_size == 0 or file_size > buf_len:
            return None
        if data_off < 48 or data_off > file_size:
            return None
        meta_end = 48 + meta_size
        if meta_end > data_off or meta_end > buf_len:
            return None

        pos = 48
        unity_ver, pos = _read_cstr_mm(buf, pos, meta_end)
        if not unity_ver or not re.match(r"^\d+\.\d+", unity_ver):
            return None
        if pos + 9 > meta_end:
            return None
        pos += 4  # target_platform
        has_tt = buf[pos] != 0
        pos += 1
        type_count = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        if type_count < 0:
            return None
        types = []
        for _ in range(type_count):
            if pos + 7 > meta_end:
                return None
            cid = struct.unpack_from("<i", buf, pos)[0]
            pos += 7  # class_id(4) + is_stripped(1) + script_type_index(2)
            pos += 32 if cid == 114 else 16  # [script_id(16)] + old_type_hash(16)
            if pos > meta_end:
                return None
            if has_tt:
                if pos + 8 > meta_end:
                    return None
                nc, ss = struct.unpack_from("<ii", buf, pos)
                pos += 8
                if nc < 0 or ss < 0 or pos + nc * 32 + ss + 4 > meta_end:
                    return None
                pos += nc * 32 + ss
                dc = struct.unpack_from("<i", buf, pos)[0]
                pos += 4
                if dc < 0 or pos + dc * 4 > meta_end:
                    return None
                pos += dc * 4
            types.append(cid)

        if pos + 4 > meta_end:
            return None
        obj_count = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        if obj_count < 0:
            return None
        pos = (pos + 3) & ~3
        if pos + obj_count * 24 > meta_end:
            return None
        rec = struct.Struct("<qQIi")
        objs = []
        for _ in range(obj_count):
            pid, bstart, bsize, tidx = rec.unpack_from(buf, pos)
            pos += 24
            if tidx < 0 or tidx >= len(types):
                return None
            obj_off = data_off + bstart
            if obj_off + bsize > file_size:
                return None
            objs.append((pid, obj_off, bsize, types[tidx]))

        if pos + 4 > meta_end:
            return None
        sc = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        if sc < 0 or pos + sc * 12 + 4 > meta_end:
            return None
        pos += sc * 12
        ec = struct.unpack_from("<i", buf, pos)[0]
        pos += 4
        if ec < 0:
            return None
        exts = []
        for _ in range(ec):
            _, pos = _read_cstr_mm(buf, pos, meta_end)
            if pos + 20 > meta_end:
                return None
            pos += 20  # guid(16) + type(4)
            ep, pos = _read_cstr_mm(buf, pos, meta_end)
            exts.append(os.path.basename(ep).lower())
        return unity_ver, objs, exts
    except (IndexError, struct.error, ValueError):
        return None


def _resolve_pptr(fname, exts, fid, pid):
    if not pid or fid < 0 or fid > len(exts):
        return None
    return (fname if fid == 0 else exts[fid - 1], pid)


def _parse_unity_material(raw):
    """Parse Unity 6 Material (cid=21) binary data: name, shader PPtr, valid/invalid keywords, float props."""
    p = 0
    end = len(raw)
    name, p = _read_aligned_str(raw, p)
    if p + 12 > end:
        return name, (0, 0), [], [], {}
    sh_fid, sh_pid = struct.unpack_from("<iq", raw, p)
    p += 12
    vks = []
    if p + 4 <= end:
        vc = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(max(0, vc)):
            kw, p = _read_aligned_str(raw, p)
            vks.append(kw)
    iks = []
    if p + 4 <= end:
        ic = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(max(0, ic)):
            kw, p = _read_aligned_str(raw, p)
            iks.append(kw)
    floats = {}
    try:
        # m_LightmapFlags(4), m_EnableInstancingVariants(1), m_DoubleSidedGI(1), pad(2), m_CustomRenderQueue(4)
        p += 12
        # stringTagMap: vector<pair<string, string>>
        stc = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(stc):
            _, p = _read_aligned_str(raw, p)
            _, p = _read_aligned_str(raw, p)
        # disabledShaderPasses: vector<string>
        dpc = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(dpc):
            _, p = _read_aligned_str(raw, p)
        # m_SavedProperties: m_TexEnvs, m_Ints, m_Floats, m_Colors
        tec = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(tec):
            _, p = _read_aligned_str(raw, p)
            p += 12 + 8 + 8  # PPtr(12) + scale(8) + offset(8)
        intc = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(intc):
            _, p = _read_aligned_str(raw, p)
            p += 4
        fltc = struct.unpack_from("<i", raw, p)[0]
        p += 4
        for _ in range(fltc):
            k, p = _read_aligned_str(raw, p)
            v = struct.unpack_from("<f", raw, p)[0]
            p += 4
            floats[k] = v
    except (struct.error, IndexError):
        pass
    return name, (sh_fid, sh_pid), vks, iks, floats


def _parse_shader_name_fast(raw, unity_ver_tuple, shader_tree_cache):
    """Extract Shader name (m_ParsedForm.m_Name or m_Name) cleanly using UnityPy TPK head nodes."""
    # First read m_Name
    name, _ = _read_aligned_str(raw, 0)
    if name:
        return name
    if "nodes" not in shader_tree_cache:
        from UnityPy.helpers import Tpk
        full = Tpk.get_typetree_node(CID_SHADER, unity_ver_tuple)
        # Only decode m_Name and m_ParsedForm (skip compressedBlob for speed!).
        shader_tree_cache["nodes"] = [c for c in full.m_Children if c.m_Name in ("m_Name", "m_ParsedForm")]
    from UnityPy.helpers import TypeTreeHelper
    from UnityPy.streams import EndianBinaryReader
    r = EndianBinaryReader(raw, endian="<")
    m_name = ""
    pf_name = ""
    for node in shader_tree_cache["nodes"]:
        val = TypeTreeHelper.read_typetree(node, r, check_read=False)
        if node.m_Name == "m_Name" and isinstance(val, str):
            m_name = val
        elif node.m_Name == "m_ParsedForm" and isinstance(val, dict):
            pf_name = val.get("m_Name") or ""
    return pf_name or m_name


def _parse_game_object(raw, fname, exts):
    p = 0
    cnt = struct.unpack_from("<i", raw, p)[0]
    p += 4
    comps = []
    for _ in range(cnt):
        fid, pid = struct.unpack_from("<iq", raw, p)
        p += 12
        r = _resolve_pptr(fname, exts, fid, pid)
        if r:
            comps.append(r)
    layer = struct.unpack_from("<i", raw, p)[0]
    p += 4
    name, p = _read_aligned_str(raw, p)
    is_active = bool(raw[p + 2]) if p + 3 <= len(raw) else True
    return name, layer, is_active, comps


def _parse_transform(raw, fname, exts):
    go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, 0))
    cnt = struct.unpack_from("<i", raw, 52)[0]
    p = 56
    kids = []
    for _ in range(cnt):
        r = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, p))
        p += 12
        if r:
            kids.append(r)
    father = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, p)) if p + 12 <= len(raw) else None
    return go, kids, father


def _parse_renderer(raw, fname, exts):
    go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, 0))
    enabled = bool(raw[12])
    mcount = struct.unpack_from("<i", raw, 80)[0]
    p = 84
    mats = []
    for _ in range(max(0, mcount)):
        r = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, p))
        p += 12
        if r:
            mats.append(r)
    sl_off = p + 40
    if sl_off + 8 <= len(raw):
        slid, _sl, sord = struct.unpack_from("<ihh", raw, sl_off)
    else:
        slid, sord = 0, 0
    return go, enabled, mats, slid, sord


def _parse_render_texture(raw):
    name, p = _read_aligned_str(raw, 0)
    p += 4  # m_IsAlphaChannelOptional(1) + pad(3)
    if p + 24 > len(raw):
        return name, 0, 0, 1, -1, 0, 0
    w, h, aa, mip_cnt, depth_fmt, color_fmt = struct.unpack_from("<iiiiii", raw, p)
    return name, w, h, aa, mip_cnt, depth_fmt, color_fmt


def _parse_playable_director(raw, fname, exts):
    go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, 0))
    enabled = bool(raw[12])
    asset = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, 16))
    # m_InitialState(4), m_WrapMode(4), m_DirectorUpdateMode(4), m_InitialTime(8) -> +20 => offset 48
    bindings = []
    if len(raw) >= 52:
        cnt = struct.unpack_from("<i", raw, 48)[0]
        p = 52
        for _ in range(max(0, cnt)):
            if p + 24 > len(raw):
                break
            k = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, p))
            v = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", raw, p + 12))
            p += 24
            if k or v:
                bindings.append((k, v))
    return go, enabled, asset, bindings


def _parse_sprite_shape_controller(body, fname, exts):
    """Parse SpriteShapeController body matching recovered/compat/spriteshape/SpriteShape.cs."""
    if len(body) < 8:
        return None
    is_open = bool(struct.unpack_from("<i", body, 0)[0] & 0xFF)
    cp_cnt = struct.unpack_from("<i", body, 4)[0]
    p = 8
    points = []
    if cp_cnt < 0 or p + cp_cnt * 56 > len(body):
        return None
    for _ in range(cp_cnt):
        px, py, pz, lx, ly, lz, rx, ry, rz, mode, height, sidx, corner, cmode = struct.unpack_from("<9fifiii", body, p)
        p += 56
        points.append({
            "pos": (px, py),
            "lt": (lx, ly),
            "rt": (rx, ry),
            "mode": mode,
            "height": height,
            "sprite_index": sidx,
            "corner": bool(corner & 0xFF),
            "corner_mode": cmode,
        })
    profile = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p)) if p + 12 <= len(body) else None
    p += 12
    stretch_uv = False
    world_space_uv = False
    adaptive_uv = True
    spline_detail = 16
    # Unity serializes each C# bool field in a MonoBehaviour 4-byte aligned:
    # m_FillPixelPerUnit(4), m_StretchTiling(4), m_SplineDetail(4), m_AdaptiveUV(4), m_StretchUV(4), m_WorldSpaceUV(4).
    if p + 24 <= len(body):
        _fppu, _st, spline_detail, adap_i, stretch_i, world_i = struct.unpack_from("<ffiiii", body, p)
        adaptive_uv = bool(adap_i & 0xFF)
        stretch_uv = bool(stretch_i & 0xFF)
        world_space_uv = bool(world_i & 0xFF)
    return {
        "is_open": is_open,
        "points": points,
        "profile": profile,
        "spline_detail": spline_detail,
        "adaptive_uv": adaptive_uv,
        "stretch_uv": stretch_uv,
        "world_space_uv": world_space_uv,
    }


def _parse_sprite_shape_profile(body, fname, exts):
    """Parse SpriteShape ScriptableObject matching recovered/compat/spriteshape/SpriteShape.cs."""
    if len(body) < 4:
        return None
    p = 0
    end = len(body)
    ang_cnt = struct.unpack_from("<i", body, p)[0]
    p += 4
    angles = []
    for _ in range(max(0, ang_cnt)):
        if p + 16 > end:
            break
        start, aend, order, scnt = struct.unpack_from("<ffii", body, p)
        p += 16
        sprs = []
        for _ in range(max(0, scnt)):
            if p + 12 > end:
                break
            sprs.append(_resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p)))
            p += 12
        angles.append({"start": start, "end": aend, "order": order, "sprites": sprs})
    fill_tex = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p)) if p + 12 <= end else None
    p += 12
    corner_sprites = []
    if p + 4 <= end:
        ccnt = struct.unpack_from("<i", body, p)[0]
        p += 4
        for _ in range(max(0, ccnt)):
            if p + 8 > end:
                break
            ctype, scnt = struct.unpack_from("<ii", body, p)
            p += 8
            sprs = []
            for _ in range(max(0, scnt)):
                if p + 12 > end:
                    break
                sprs.append(_resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p)))
                p += 12
            corner_sprites.append({"type": ctype, "sprites": sprs})
    return {"angles": angles, "fill_texture": fill_tex, "corner_sprites": corner_sprites}


def _parse_track_asset_header(body, fname, exts):
    """Parse TrackAsset base fields: m_AnimClip, m_Locked, m_Muted, m_CustomPlayableFullTypename,
    m_Curves, m_Parent, m_Children, m_Clips."""
    if len(body) < 28:
        return None
    p = 0
    _ver = struct.unpack_from("<i", body, p)[0]
    p += 4
    anim_clip = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p))
    p += 12
    # Unity serializes each C# bool field in a MonoBehaviour 4-byte aligned (m_Locked + pad, m_Muted + pad).
    _locked = bool(body[p])
    p += 4
    muted = bool(body[p])
    p += 4
    custom_type, p = _read_aligned_str(body, p)
    if p + 28 > len(body):
        return None
    curves = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p))
    p += 12
    parent = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p))
    p += 12
    ccnt = struct.unpack_from("<i", body, p)[0]
    p += 4
    children = []
    for _ in range(max(0, ccnt)):
        if p + 12 > len(body):
            break
        r = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, p))
        p += 12
        if r:
            children.append(r)
    clip_count = struct.unpack_from("<i", body, p)[0] if p + 4 <= len(body) else 0
    return {
        "anim_clip": anim_clip,
        "muted": muted,
        "custom_type": custom_type,
        "curves": curves,
        "parent": parent,
        "children": children,
        "clip_count": clip_count,
        "clips_offset": p,
    }


def _parse_fmod_event_playable(body):
    """Parse variable-length FMODEventPlayable: Template (Guid, StopType, Parameters[], ParameterLinks[],
    AutomatableSlots[16]) followed by EventLength, eventName, EventReference.Guid."""
    end = len(body)
    tmpl_guid = body[0:16] if end >= 16 else b""
    p = 20  # Template.EventReference.Guid (16) + Template.StopType (4)
    try:
        if p + 4 <= end:
            pcnt = struct.unpack_from("<i", body, p)[0]
            p += 4
            for _ in range(max(0, pcnt)):
                _, p = _read_aligned_str(body, p)
                p += 4  # float Value
        if p + 4 <= end:
            lcnt = struct.unpack_from("<i", body, p)[0]
            p += 4
            for _ in range(max(0, lcnt)):
                _, p = _read_aligned_str(body, p)
                p += 4  # int Slot
        p += 64  # AutomatableSlots: 16 floats (Slot00..Slot15)
        if p + 4 > end:
            return {"has_path": False, "has_guid": any(b != 0 for b in tmpl_guid), "event_len": 0.0}
        event_len = struct.unpack_from("<f", body, p)[0]
        p += 4
        ev_name, p = _read_aligned_str(body, p)
        guid = body[p:p + 16] if p + 16 <= end else b""
    except (struct.error, IndexError):
        return {"has_path": b"event:/" in body or b"snapshot:/" in body, "has_guid": any(b != 0 for b in tmpl_guid), "event_len": 0.0}
    has_guid = any(b != 0 for b in guid) or any(b != 0 for b in tmpl_guid)
    has_path = bool(ev_name) or (b"event:/" in body or b"snapshot:/" in body)
    return {"has_path": has_path, "has_guid": has_guid, "event_len": event_len}


try:
    import numpy as _np
except ImportError:
    _np = None


def _scan_pptrs_against(raw, start, fname, exts, target_keys_by_fid):
    """Find all 4-byte-aligned PPtrs in raw[start:] matching target_keys_by_fid ({fid: sorted np array or set})."""
    if not target_keys_by_fid or len(raw) - start < 12:
        return set()
    if _np is not None:
        end = start + ((len(raw) - start) // 4) * 4
        if end - start < 12:
            return set()
        a = _np.frombuffer(raw, dtype="<i4", count=(end - start) // 4, offset=start)
        fids = a[:-2]
        hits = set()
        pids = None
        for fid, target_arr in target_keys_by_fid.items():
            at = _np.nonzero(fids == fid)[0]
            if not len(at):
                continue
            if pids is None:
                lo = a[1:-1].astype(_np.int64) & 0xFFFFFFFF
                hi = a[2:].astype(_np.int64)
                pids = lo | (hi << 32)
            cand = pids[at]
            idx = _np.searchsorted(target_arr, cand)
            valid = idx < len(target_arr)
            if _np.any(valid):
                matched = cand[valid]
                matched = matched[target_arr[idx[valid]] == matched]
                if len(matched):
                    tfile = fname if fid == 0 else exts[fid - 1]
                    for pid in matched.tolist():
                        hits.add((tfile, pid))
        return hits

    hits = set()
    limit = len(raw) - 11
    for i in range(start, limit, 4):
        fid = struct.unpack_from("<i", raw, i)[0]
        pids = target_keys_by_fid.get(fid)
        if pids is not None:
            pid = struct.unpack_from("<q", raw, i + 4)[0]
            if pid in pids:
                hits.add((fname if fid == 0 else exts[fid - 1], pid))
    return hits


def _build_fid_lookup(fname, exts, key_set):
    ext_idx = {e: i + 1 for i, e in enumerate(exts)}
    by_fid = collections.defaultdict(list)
    for f, pid in key_set:
        fid = 0 if f == fname else ext_idx.get(f)
        if fid is not None:
            by_fid[fid].append(pid)
    if _np is not None:
        return {fid: _np.sort(_np.asarray(pids, dtype=_np.int64)) for fid, pids in by_fid.items()}
    return {fid: set(pids) for fid, pids in by_fid.items()}


def _scan_file_pptrs_bulk(mm, mb_ranges, fname, exts, target_keys_by_fid):
    """Bulk vectorized PPtr scan over an entire file mmap, attributing hits to owning MonoBehaviours.

    `mb_ranges` is a list of `(fields_start, obj_end, mb_index)` sorted by `fields_start`.
    Returns `[(mb_index, (target_file, target_pid)), ...]`.
    """
    if not target_keys_by_fid or not mb_ranges:
        return []
    import bisect

    starts = [r[0] for r in mb_ranges]
    # Limit bulk scan to the byte span covered by MonoBehaviours in this file.
    span_lo = mb_ranges[0][0] & ~3
    span_hi = mb_ranges[-1][1]
    span_len = ((span_hi - span_lo) // 4) * 4
    if span_len < 12:
        return []

    out = []
    if _np is not None:
        a = _np.frombuffer(mm, dtype="<i4", count=span_len // 4, offset=span_lo)
        fids = a[:-2]
        pids = None
        for fid, target_arr in target_keys_by_fid.items():
            at = _np.nonzero(fids == fid)[0]
            if not len(at):
                continue
            if pids is None:
                lo = a[1:-1].astype(_np.int64) & 0xFFFFFFFF
                hi = a[2:].astype(_np.int64)
                pids = lo | (hi << 32)
            cand = pids[at]
            idx = _np.searchsorted(target_arr, cand)
            valid = idx < len(target_arr)
            if not _np.any(valid):
                continue
            at_v = at[valid]
            cand_v = cand[valid]
            eq = target_arr[idx[valid]] == cand_v
            if not _np.any(eq):
                continue
            tfile = fname if fid == 0 else exts[fid - 1]
            for word_pos, pid in zip(at_v[eq].tolist(), cand_v[eq].tolist()):
                byte_pos = span_lo + word_pos * 4
                ri = bisect.bisect_right(starts, byte_pos) - 1
                if ri >= 0:
                    fstart, oend, mb_idx = mb_ranges[ri]
                    if fstart <= byte_pos and byte_pos + 12 <= oend and ((byte_pos - fstart) & 3) == 0:
                        out.append((mb_idx, (tfile, pid)))
        return out

    # Pure-Python fallback when numpy is unavailable
    for fstart, oend, mb_idx in mb_ranges:
        if oend - fstart < 12:
            continue
        for hit in _scan_pptrs_against(mm[fstart:oend], 0, fname, exts, target_keys_by_fid):
            out.append((mb_idx, hit))
    return out


def _list_data_files(data_dir):
    data_dir = Path(data_dir)
    out = []
    for p in sorted(data_dir.iterdir()):
        if p.is_file() and not p.name.endswith(SKIP_DATA_SUFFIXES):
            out.append(p)
    for sub in UNITY_BUILTIN_FILES:
        p = data_dir / sub
        if p.is_file():
            out.append(p)
    return out


def _read_ggm_metadata(data_dir):
    """Read BuildSettings scene names (levelN -> scene name) and TagManager sorting layers."""
    ggm = Path(data_dir) / "globalgamemanagers"
    scenes = {}
    sorting_layers = {0: "Default"}
    if not ggm.is_file():
        return scenes, sorting_layers
    import UnityPy
    env = UnityPy.load(str(ggm))
    for o in env.objects:
        if o.type.name == "BuildSettings":
            tt = o.read_typetree()
            for idx, spath in enumerate(tt.get("scenes", [])):
                scenes[f"level{idx}"] = Path(spath).stem
        elif o.type.name == "TagManager":
            tt = o.read_typetree()
            for sl in tt.get("m_SortingLayers", []):
                uid = int(sl.get("uniqueID", 0))
                # Unity serializes m_SortingLayerID as signed i32 while TagManager stores u32
                if uid >= 0x80000000:
                    uid -= 0x100000000
                sorting_layers[uid] = sl.get("name", str(uid))
    return scenes, sorting_layers


def load_game_assets(data_dir):
    """Single-pass fast mmap scan of all Rubinite_Data serialized files."""
    data_dir = Path(data_dir)
    scenes, sorting_layers = _read_ggm_metadata(data_dir)
    files = _list_data_files(data_dir)

    # Pass 1: index all files + extract MonoScript, Shader, Material, RenderTexture, AnimationClip keys.
    file_indices = []
    scripts = {}           # (fname, pid) -> (ns, class_name, asm)
    shaders = {}           # (fname, pid) -> shader_name
    materials = {}         # (fname, pid) -> {file, path_id, name, shader_key, valid_kw, invalid_kw, floats}
    render_textures = {}   # (fname, pid) -> {file, path_id, name, width, height, aa, mip_count, depth_fmt, color_fmt}
    anim_clips = set()     # (fname, pid)
    collider_trigger_keys = set()
    go_keys = set()
    shader_tree_cache = {}
    unity_ver_tuple = (6000, 3, 23, 1)

    for p in files:
        fname = p.name.lower()
        sz = p.stat().st_size
        if sz < 48:
            continue
        with p.open("rb") as f:
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                hdr = _parse_f22_header(mm)
                if not hdr:
                    continue
                uver, objs, exts = hdr
                mver = re.match(r"(\d+)\.(\d+)\.(\d+)", uver)
                if mver:
                    unity_ver_tuple = (int(mver.group(1)), int(mver.group(2)), int(mver.group(3)), 1)
                file_indices.append((p, fname, objs, exts))
                for pid, off, bsz, cid in objs:
                    if cid == CID_MONO_SCRIPT:
                        raw = mm[off:off + bsz]
                        _, q = _read_aligned_str(raw, 0)
                        q += 20  # m_ExecutionOrder(4) + m_PropertiesHash(16)
                        cn, q = _read_aligned_str(raw, q)
                        ns, q = _read_aligned_str(raw, q)
                        an, _ = _read_aligned_str(raw, q)
                        scripts[(fname, pid)] = (ns, cn, an)
                    elif cid == CID_SHADER:
                        raw = mm[off:off + bsz]
                        shaders[(fname, pid)] = _parse_shader_name_fast(raw, unity_ver_tuple, shader_tree_cache)
                    elif cid == CID_MATERIAL:
                        raw = mm[off:off + bsz]
                        mname, (sfid, spid), vks, iks, flts = _parse_unity_material(raw)
                        materials[(fname, pid)] = {
                            "file": p.name,
                            "file_key": fname,
                            "path_id": pid,
                            "name": mname,
                            "shader_key": _resolve_pptr(fname, exts, sfid, spid),
                            "valid_keywords": vks,
                            "invalid_keywords": iks,
                            "floats": flts,
                        }
                    elif cid == CID_RENDER_TEXTURE:
                        raw = mm[off:off + bsz]
                        rname, w, h, aa, mips, dfmt, cfmt = _parse_render_texture(raw)
                        render_textures[(fname, pid)] = {
                            "file": p.name,
                            "file_key": fname,
                            "path_id": pid,
                            "name": rname,
                            "width": w,
                            "height": h,
                            "aa": aa,
                            "mip_count": mips,
                            "depth_fmt": dfmt,
                            "color_fmt": cfmt,
                        }
                    elif cid == CID_ANIMATION_CLIP:
                        anim_clips.add((fname, pid))
                    elif cid == CID_GAME_OBJECT:
                        go_keys.add((fname, pid))
            finally:
                mm.close()

    # Resolve shader names onto materials.
    for m in materials.values():
        sk = m["shader_key"]
        m["shader_name"] = shaders.get(sk, "<missing>") if sk else "<null>"

    # Pass 2: hierarchy, renderers, particle systems, animators, directors, and targeted MonoBehaviours.
    gos = {}                  # (fname, pid) -> {name, layer, active, comps}
    transforms = {}           # (fname, pid) -> (go_key, kids_tr_keys, father_tr_key)
    go_to_tr = {}
    sprite_renderers = []     # {key, file, go, enabled, mats, slid, sord}
    particle_renderers = []   # {key, file, go, enabled, mats}
    other_renderer_mats = collections.defaultdict(set)  # mat_key -> set(file)
    ps_by_go = collections.defaultdict(int)
    animators_by_go = set()
    canvas_gos = set()
    comp_to_go = {}
    colliders_2d_by_go = collections.defaultdict(list)
    directors = []            # {key, file, go, enabled, asset, bindings}

    script_instance_counts = collections.Counter()
    mbs_by_go = collections.defaultdict(list)   # go_key -> [(mb_key, cls_name)]
    raw_images_rt = []                          # {file, go, rt_key}
    rt_resizers = []                            # {file, go, rt_key, ignore_gq, extra_scale, switch_only}
    collider_triggers = {}                      # mb_key -> {file, go, mb_key}
    collider_trigger_refs = collections.defaultdict(set)  # ct_key_or_go -> set(owner_cls)
    fire_controllers = []                       # {file, go, mb_key, sr_key, without_animator}
    studio_emitters_by_go = collections.defaultdict(int)
    pool_mb_refs = []                           # (cls, file, go, ref_keys)
    material_mb_refs = collections.defaultdict(set)  # mat_key -> set(cls)
    timeline_assets = {}                        # mb_key -> {file, name, tracks}
    track_assets = {}                           # mb_key -> {file, cls, name, header, infinite_clip, all_clips}
    fmod_playables = {}                         # mb_key -> {file, event_name, has_guid}
    sprite_shape_controllers = []               # {file, go, mb_key, parsed}
    sprite_shape_profiles = {}                  # mb_key -> parsed

    mat_keys = set(materials)
    rt_keys = set(render_textures)

    # First identify ColliderTrigger keys & ObjectPool SO keys so we can scan references in pass 2.
    # Doing a lightweight two-step inside pass 2 per file handles local references immediately!
    for p, fname, objs, exts in file_indices:
        mat_fid_map = _build_fid_lookup(fname, exts, mat_keys)
        rt_fid_map = _build_fid_lookup(fname, exts, rt_keys)
        clip_fid_map = _build_fid_lookup(fname, exts, anim_clips)
        go_fid_map = _build_fid_lookup(fname, exts, go_keys)

        local_ct_pids = set()
        local_ct_gos = {}  # go_pid -> ct_mb_key
        local_pool_so_pids = set()

        with p.open("rb") as f:
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                # Quick pre-scan of MonoBehaviour headers in this file for ColliderTrigger & ObjectPool SOs
                mb_meta = []
                for pid, off, bsz, cid in objs:
                    if cid == CID_MONO_BEHAVIOUR:
                        if bsz < 32:
                            continue
                        go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", mm, off))
                        sfid, spid = struct.unpack_from("<iq", mm, off + 16)
                        skey = _resolve_pptr(fname, exts, sfid, spid)
                        sinfo = scripts.get(skey)
                        if sinfo:
                            ns, cn, _an = sinfo
                            full_cn = f"{ns}.{cn}" if ns else cn
                        else:
                            cn = "?"
                            full_cn = "?"
                        script_instance_counts[full_cn] += 1
                        if full_cn != cn:
                            script_instance_counts[cn] += 1
                        if go:
                            mbs_by_go[go].append(((fname, pid), cn))
                            comp_to_go[(fname, pid)] = go
                        mb_meta.append((pid, off, bsz, go, cn, full_cn))
                        if cn == "ColliderTrigger":
                            local_ct_pids.add(pid)
                            if go and go[0] == fname:
                                local_ct_gos[go[1]] = (fname, pid)
                            collider_triggers[(fname, pid)] = {"file": p.name, "file_key": fname, "go": go, "key": (fname, pid)}
                        elif cn == "ObjectPool":
                            local_pool_so_pids.add(pid)
                    elif cid == CID_GAME_OBJECT:
                        raw = mm[off:off + bsz]
                        gname, layer, active, comps = _parse_game_object(raw, fname, exts)
                        gos[(fname, pid)] = {
                            "file": p.name,
                            "file_key": fname,
                            "name": gname,
                            "layer": layer,
                            "active": active,
                            "comps": comps,
                        }
                        for ck in comps:
                            comp_to_go[ck] = (fname, pid)
                    elif cid in (CID_TRANSFORM, CID_RECT_TRANSFORM):
                        raw = mm[off:off + bsz]
                        go, kids, father = _parse_transform(raw, fname, exts)
                        transforms[(fname, pid)] = (go, kids, father)
                        if go:
                            go_to_tr[go] = (fname, pid)
                    elif cid == CID_SPRITE_RENDERER:
                        raw = mm[off:off + bsz]
                        go, en, mats, slid, sord = _parse_renderer(raw, fname, exts)
                        sprite_renderers.append({
                            "key": (fname, pid), "file": p.name, "file_key": fname,
                            "go": go, "enabled": en, "mats": mats, "slid": slid, "sord": sord,
                        })
                    elif cid == CID_PARTICLE_SYSTEM_RENDERER:
                        raw = mm[off:off + bsz]
                        go, en, mats, _slid, _sord = _parse_renderer(raw, fname, exts)
                        particle_renderers.append({
                            "key": (fname, pid), "file": p.name, "file_key": fname,
                            "go": go, "enabled": en, "mats": mats,
                        })
                    elif cid in RENDERER_CIDS:
                        raw = mm[off:off + bsz]
                        _go, _en, mats, _slid, _sord = _parse_renderer(raw, fname, exts)
                        for mk in mats:
                            other_renderer_mats[mk].add(p.name)
                    elif cid == CID_PARTICLE_SYSTEM:
                        go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", mm, off))
                        if go:
                            ps_by_go[go] += 1
                    elif cid == CID_ANIMATOR:
                        go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", mm, off))
                        if go:
                            animators_by_go.add(go)
                            comp_to_go[(fname, pid)] = go
                    elif cid == CID_CANVAS:
                        go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", mm, off))
                        if go:
                            canvas_gos.add(go)
                            comp_to_go[(fname, pid)] = go
                    elif cid in (CID_POLYGON_COLLIDER_2D, CID_EDGE_COLLIDER_2D):
                        go = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", mm, off))
                        if go:
                            colliders_2d_by_go[go].append("PolygonCollider2D" if cid == CID_POLYGON_COLLIDER_2D else "EdgeCollider2D")
                    elif cid == CID_PLAYABLE_DIRECTOR:
                        raw = mm[off:off + bsz]
                        go, en, asset, bindings = _parse_playable_director(raw, fname, exts)
                        directors.append({
                            "key": (fname, pid), "file": p.name, "file_key": fname,
                            "go": go, "enabled": en, "asset": asset, "bindings": bindings,
                        })

                ct_target_pids = local_ct_pids | set(local_ct_gos)
                if ct_target_pids:
                    ct_fid_map = {
                        0: (_np.sort(_np.asarray(list(ct_target_pids), dtype=_np.int64)) if _np is not None else ct_target_pids)
                    }
                else:
                    ct_fid_map = {}

                # Detailed parse of targeted MonoBehaviours + bulk vectorized PPtr scan for ColliderTrigger refs.
                # Material refs come strictly from typed Renderer.m_Materials and typed UI Graphic.m_Material (offset 0)
                # so ordinary ints in unrelated MonoBehaviours can never collide with Material path IDs.
                TARGET_MB_CLASSES = {
                    "RawImage", "RenderTextureResizeWithScreen", "FireFXController", "StudioEventEmitter",
                    "ObjectPool", "ObjectPooler", "OnEnableSpawnFromObjectPool", "TimelineAsset",
                    "FMODEventPlayable", "SpriteShapeController", "SpriteShape",
                } | TYPED_GRAPHIC_MATERIAL_CLASSES
                mb_ranges = []
                for idx, (pid, off, bsz, go, cn, full_cn) in enumerate(mb_meta):
                    nlen = struct.unpack_from("<i", mm, off + 28)[0]
                    fields_off = 32 + nlen + (-nlen) % 4 if (0 <= nlen <= bsz - 32) else 32
                    if ct_fid_map and bsz - fields_off >= 12:
                        mb_ranges.append((off + fields_off, off + bsz, idx))
                    if cn not in TARGET_MB_CLASSES and not cn.endswith("Track"):
                        continue
                    raw = mm[off:off + bsz]
                    mb_name, fields_off = _read_aligned_str(raw, 28)
                    body = raw[fields_off:]
                    body_len = len(body)

                    if cn in TYPED_GRAPHIC_MATERIAL_CLASSES and body_len >= 12:
                        mfid, mpid = struct.unpack_from("<iq", body, 0)
                        mk = _resolve_pptr(fname, exts, mfid, mpid)
                        if mk in mat_keys:
                            material_mb_refs[mk].add(cn)

                    if cn == "RawImage" and rt_fid_map:
                        for rk in _scan_pptrs_against(raw, fields_off, fname, exts, rt_fid_map):
                            raw_images_rt.append({"file": p.name, "file_key": fname, "go": go, "rt_key": rk})
                    elif cn == "RenderTextureResizeWithScreen" and body_len >= 24:
                        rfid, rpid, igq, ex_enum, swo = struct.unpack_from("<iqiii", body, 0)
                        rk = _resolve_pptr(fname, exts, rfid, rpid)
                        rt_resizers.append({
                            "file": p.name, "file_key": fname, "go": go, "rt_key": rk,
                            "ignore_gq": bool(igq & 0xFF), "extra_scale_enum": ex_enum, "switch_only": bool(swo & 0xFF),
                        })
                    elif cn == "FireFXController" and body_len >= 16:
                        srfid, srpid, wo = struct.unpack_from("<iqi", body, 0)
                        sr_key = _resolve_pptr(fname, exts, srfid, srpid)
                        fire_controllers.append({
                            "file": p.name, "file_key": fname, "go": go, "key": (fname, pid),
                            "sr_key": sr_key, "without_animator": bool(wo & 0xFF),
                        })
                    elif cn == "StudioEventEmitter":
                        if go:
                            studio_emitters_by_go[go] += 1
                    elif cn in ("ObjectPool", "ObjectPooler", "OnEnableSpawnFromObjectPool"):
                        refs = _scan_pptrs_against(raw, fields_off, fname, exts, go_fid_map) if go_fid_map else set()
                        pool_mb_refs.append((cn, fname, go, refs))
                    elif cn == "TimelineAsset" and body_len >= 8:
                        _ver, tcnt = struct.unpack_from("<ii", body, 0)
                        tracks = []
                        q = 8
                        for _ in range(max(0, tcnt)):
                            if q + 12 > body_len:
                                break
                            r = _resolve_pptr(fname, exts, *struct.unpack_from("<iq", body, q))
                            q += 12
                            if r:
                                tracks.append(r)
                        timeline_assets[(fname, pid)] = {
                            "file": p.name, "file_key": fname, "name": mb_name, "tracks": tracks,
                        }
                    elif cn.endswith("Track") and body_len >= 48:
                        hdr_t = _parse_track_asset_header(body, fname, exts)
                        if hdr_t is not None:
                            all_clips = _scan_pptrs_against(raw, fields_off, fname, exts, clip_fid_map) if clip_fid_map else set()
                            tail_clips = sorted(
                                c for c in all_clips if c != hdr_t["curves"] and c != hdr_t["anim_clip"]
                            )
                            track_assets[(fname, pid)] = {
                                "file": p.name, "file_key": fname, "cls": cn, "full_cls": full_cn,
                                "name": mb_name, "header": hdr_t, "tail_clips": tail_clips,
                            }
                    elif cn == "FMODEventPlayable":
                        fmod_playables[(fname, pid)] = {"file": p.name, **_parse_fmod_event_playable(body)}
                    elif cn == "SpriteShapeController":
                        parsed = _parse_sprite_shape_controller(body, fname, exts)
                        if parsed is not None:
                            sprite_shape_controllers.append({
                                "file": p.name, "file_key": fname, "go": go, "key": (fname, pid), "parsed": parsed,
                            })
                    elif cn == "SpriteShape":
                        parsed = _parse_sprite_shape_profile(body, fname, exts)
                        if parsed is not None:
                            sprite_shape_profiles[(fname, pid)] = parsed

                if mb_ranges and ct_fid_map:
                    mb_ranges.sort(key=lambda r: r[0])
                    for mb_idx, (_, target_pid) in _scan_file_pptrs_bulk(mm, mb_ranges, fname, exts, ct_fid_map):
                        cn = mb_meta[mb_idx][4]
                        if cn == "ColliderTrigger":
                            continue
                        if target_pid in local_ct_pids:
                            collider_trigger_refs[(fname, target_pid)].add(cn)
                        elif target_pid in local_ct_gos:
                            collider_trigger_refs[local_ct_gos[target_pid]].add(cn)
            finally:
                mm.close()

    # Build parent/children GameObject maps
    parent_go = {}
    children_go = collections.defaultdict(list)
    for tr_key, (go, kids, father) in transforms.items():
        if not go:
            continue
        if father and father in transforms:
            pgo = transforms[father][0]
            if pgo:
                parent_go[go] = pgo
        for ktr in kids:
            if ktr in transforms:
                cgo = transforms[ktr][0]
                if cgo:
                    children_go[go].append(cgo)

    def go_path(go_key):
        if not go_key:
            return "<none>"
        parts = []
        seen = set()
        cur = go_key
        while cur and cur not in seen and len(parts) < 64:
            seen.add(cur)
            g = gos.get(cur)
            parts.append(g["name"] if g else "?")
            cur = parent_go.get(cur)
        return "/".join(reversed(parts))

    def go_root(go_key):
        cur = go_key
        seen = set()
        while cur and cur not in seen:
            seen.add(cur)
            p = parent_go.get(cur)
            if not p:
                return cur
            cur = p
        return cur

    def scene_label(file_key):
        return scenes.get(file_key, file_key)

    return {
        "parsed_file_count": len(file_indices),
        "scenes": scenes,
        "sorting_layers": sorting_layers,
        "scripts": scripts,
        "shaders": shaders,
        "materials": materials,
        "render_textures": render_textures,
        "gos": gos,
        "transforms": transforms,
        "go_to_tr": go_to_tr,
        "parent_go": parent_go,
        "children_go": children_go,
        "sprite_renderers": sprite_renderers,
        "particle_renderers": particle_renderers,
        "other_renderer_mats": other_renderer_mats,
        "ps_by_go": ps_by_go,
        "animators_by_go": animators_by_go,
        "canvas_gos": canvas_gos,
        "comp_to_go": comp_to_go,
        "colliders_2d_by_go": colliders_2d_by_go,
        "directors": directors,
        "script_instance_counts": script_instance_counts,
        "mbs_by_go": mbs_by_go,
        "raw_images_rt": raw_images_rt,
        "rt_resizers": rt_resizers,
        "collider_triggers": collider_triggers,
        "collider_trigger_refs": collider_trigger_refs,
        "fire_controllers": fire_controllers,
        "studio_emitters_by_go": studio_emitters_by_go,
        "pool_mb_refs": pool_mb_refs,
        "material_mb_refs": material_mb_refs,
        "timeline_assets": timeline_assets,
        "track_assets": track_assets,
        "fmod_playables": fmod_playables,
        "sprite_shape_controllers": sprite_shape_controllers,
        "sprite_shape_profiles": sprite_shape_profiles,
        "go_path": go_path,
        "go_root": go_root,
        "scene_label": scene_label,
    }


# ====================================================================================================
# 4. Audit 2: Shipped Material / Shader Keyword Audit vs Vita Cg & Radical
# ====================================================================================================

_CG_IFDEF_RE = re.compile(r"#\s*(?:ifdef|ifndef)\s+([A-Za-z_][A-Za-z0-9_]*)|defined\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)")


def _extract_cg_keywords(text):
    kws = set()
    for m in _CG_IFDEF_RE.finditer(text):
        sym = m.group(1) or m.group(2)
        if not sym or sym.startswith("HAS_") or sym.startswith("RADICAL_"):
            continue
        kws.add(sym)
    return kws


def parse_cg_manifest(cg_dir):
    """Parse recovered/cg/cg-programs.txt and scan referenced .cg sources for handled #ifdef keywords."""
    cg_dir = Path(cg_dir)
    manifest = cg_dir / "cg-programs.txt"
    programs = collections.defaultdict(list)  # shader_name -> [{pass, keywords, vert, frag, handled_kws}]
    file_kw_cache = {}
    if not manifest.is_file():
        return programs

    def file_kws(name):
        if name not in file_kw_cache:
            p = cg_dir / name
            file_kw_cache[name] = _extract_cg_keywords(p.read_text(encoding="utf-8", errors="ignore")) if p.is_file() else set()
        return file_kw_cache[name]

    for line in manifest.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("radical-cg-programs"):
            continue
        parts = line.split("\t")
        if len(parts) < 6 or parts[0] != "program":
            continue
        shader = parts[1]
        pass_idx = int(parts[2])
        req_kws = [] if parts[3] == "-" else parts[3].split()
        vert, frag = parts[4], parts[5]
        handled = set(req_kws) | file_kws(vert) | file_kws(frag)
        programs[shader].append({
            "pass": pass_idx,
            "required_keywords": req_kws,
            "vert": vert,
            "frag": frag,
            "handled_keywords": handled,
        })
    return programs


def _iter_builtin_calls(body):
    """Yield `(arg0, arg1, arg2, ...)` for every `builtin(...)` call in `builtin_cg.cpp` with balanced parens."""
    for m in re.finditer(r"\bbuiltin\s*\(", body):
        i = m.end()
        depth = 1
        in_str = False
        esc = False
        args = []
        start = i
        while i < len(body) and depth > 0:
            ch = body[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        args.append(body[start:i].strip())
                        break
                elif ch == "," and depth == 1:
                    args.append(body[start:i].strip())
                    start = i + 1
            i += 1
        if len(args) >= 3:
            yield args


def parse_radical_builtin_cg(radical_root):
    """Parse <radical>/runtime/render/builtin_cg.cpp for built-in shaders, allowed_keywords, and #ifdef keywords."""
    cpp = Path(radical_root) / "runtime" / "render" / "builtin_cg.cpp"
    builtins = {}  # shader_name -> {allowed_keywords: set or None, handled_keywords: set}
    if not cpp.is_file():
        return builtins
    text = cpp.read_text(encoding="utf-8", errors="ignore")
    # Collect all #ifdef keywords in each named string constant k* = R"(...)"
    const_kws = {}
    for m in re.finditer(r'const\s+char\*\s+(\w+)\s*=\s*R"\((.*?)\)";', text, re.S):
        const_kws[m.group(1)] = _extract_cg_keywords(m.group(2))

    # Extract builtin("ShaderName", vs, fs[, pass]) entries plus the Legacy Shaders/ loop.
    body_start = text.find("builtin_cg_programs()")
    body = text[body_start:] if body_start >= 0 else text

    # Track local string variables like sprite_vs = cat({kObjectToClip, kSpriteVertexBody})
    var_kws = dict(const_kws)
    for m in re.finditer(r"const\s+std::string\s+(\w+)\s*=\s*([^;]+);", body):
        vname, expr = m.group(1), m.group(2)
        kws = set()
        for tok in re.findall(r"\b[A-Za-z_]\w*\b", expr):
            if tok in var_kws:
                kws |= var_kws[tok]
        var_kws[vname] = kws

    def kws_from_expr(expr):
        kws = set()
        for tok in re.findall(r"\b[A-Za-z_]\w*\b", expr):
            if tok in var_kws:
                kws |= var_kws[tok]
        return kws

    for args in _iter_builtin_calls(body):
        sh_arg, vs_e, fs_e = args[0], args[1], args[2]
        kws = kws_from_expr(vs_e) | kws_from_expr(fs_e)
        lit = re.fullmatch(r'"([^"]+)"', sh_arg)
        if lit:
            sh = lit.group(1)
            ent = builtins.setdefault(sh, {"allowed_keywords": None, "handled_keywords": set()})
            ent["handled_keywords"] |= kws
        else:
            # Handle the Legacy Shaders/ + "" particle loop: (p + "Particles/...").c_str()
            lm = re.search(r'\(p\s*\+\s*"([^"]+)"\)\.c_str\(\)', sh_arg)
            if lm:
                suffix = lm.group(1)
                for prefix in ("Legacy Shaders/", ""):
                    sh = prefix + suffix
                    ent = builtins.setdefault(sh, {"allowed_keywords": None, "handled_keywords": set()})
                    ent["handled_keywords"] |= kws

    # Parse allowed_keywords = {"VIGNETTE", "FINALPASS"} attached to a variable (e.g. uber)
    for m in re.finditer(r'(\w+)\s*=\s*builtin\(\s*"([^"]+)"', body):
        var, sh = m.group(1), m.group(2)
        am = re.search(rf"\b{re.escape(var)}\.allowed_keywords\s*=\s*\{{([^}}]*)\}}", body)
        if am and sh in builtins:
            builtins[sh]["allowed_keywords"] = set(re.findall(r'"([^"]+)"', am.group(1)))

    return builtins


def parse_vita_low_rules(repo_root):
    """Extract VitaLowRules.cs undrawable particle shaders & threshold."""
    p = Path(repo_root) / "recovered" / "compat" / "VitaLowRules.cs"
    undrawable_shaders = set()
    pure_distort_thresh = 0.999
    if not p.is_file():
        return undrawable_shaders, pure_distort_thresh
    text = p.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"IsUndrawableVitaParticleShader\([^)]*\)\s*\{(.*?)\}", text, re.S)
    if m:
        undrawable_shaders.update(re.findall(r'"([^"]+)"', m.group(1)))
    tm = re.search(r"PureDistortionBlendThreshold\s*=\s*([0-9.]+)f", text)
    if tm:
        pure_distort_thresh = float(tm.group(1))
    return undrawable_shaders, pure_distort_thresh


def audit_materials_and_shaders(assets, repo_root, radical_root):
    """Audit all shipped Materials against recovered/cg/, Radical builtin_cg.cpp, and VitaLowRules.cs."""
    cg_programs = parse_cg_manifest(Path(repo_root) / "recovered" / "cg")
    builtins = parse_radical_builtin_cg(radical_root)
    undrawable_shaders, pure_distort_thresh = parse_vita_low_rules(repo_root)

    # Build reference map: which materials are referenced by renderers or MonoBehaviours
    mat_refs = collections.defaultdict(set)
    for sr in assets["sprite_renderers"]:
        for mk in sr["mats"]:
            mat_refs[mk].add(f"SpriteRenderer@{assets['scene_label'](sr['file_key'])}")
    for pr in assets["particle_renderers"]:
        for mk in pr["mats"]:
            mat_refs[mk].add(f"ParticleSystemRenderer@{assets['scene_label'](pr['file_key'])}")
    for mk, files in assets["other_renderer_mats"].items():
        for fn in files:
            mat_refs[mk].add(f"Renderer@{assets['scene_label'](fn.lower())}")
    for mk, classes in assets["material_mb_refs"].items():
        for cn in classes:
            mat_refs[mk].add(f"Script:{cn}")

    missing_cg_active = collections.defaultdict(list)      # shader -> [mat records]
    missing_cg_known_skip = collections.defaultdict(list)  # shader -> [mat records]
    missing_cg_unreferenced = collections.defaultdict(list)
    unhandled_kw_findings = []
    disallowed_kw_findings = []
    checked_active = 0

    for mk, m in sorted(assets["materials"].items(), key=lambda kv: (kv[1]["shader_name"], kv[1]["name"])):
        shader = m["shader_name"]
        refs = sorted(mat_refs.get(mk, ()))
        is_active = bool(refs)
        if is_active:
            checked_active += 1
        vks = sorted(set(m["valid_keywords"]))
        rec = {
            "material": m["name"],
            "file": m["file"],
            "path_id": m["path_id"],
            "shader": shader,
            "keywords": vks,
            "distortion_blend": m["floats"].get("_DistortionBlend"),
            "ref_count": len(refs),
            "sample_refs": refs[:4],
        }

        cg_list = cg_programs.get(shader)
        bi = builtins.get(shader)
        if not cg_list and not bi:
            if not is_active:
                missing_cg_unreferenced[shader].append(rec)
            elif shader in undrawable_shaders or (shader == "Particles/Standard Surface" and "EFFECT_BUMP" in vks):
                missing_cg_known_skip[shader].append(rec)
            else:
                missing_cg_active[shader].append(rec)
            continue

        if not is_active:
            continue

        # Check allowed_keywords on built-in shaders (e.g. Hidden/PostProcessing/Uber)
        disallowed_set = set()
        if bi and bi["allowed_keywords"] is not None:
            bad = sorted(k for k in vks if k not in bi["allowed_keywords"])
            if bad:
                disallowed_set.update(bad)
                disallowed_kw_findings.append({**rec, "disallowed_keywords": bad})

        # Compute union of handled keywords across matching Cg program(s) or built-in
        handled = set()
        if cg_list:
            # Find best matching program(s) as program_source.cpp does
            best_len = -1
            for prog in cg_list:
                if all(rk in vks for rk in prog["required_keywords"]):
                    if len(prog["required_keywords"]) > best_len:
                        best_len = len(prog["required_keywords"])
            for prog in cg_list:
                if all(rk in vks for rk in prog["required_keywords"]) and len(prog["required_keywords"]) == best_len:
                    handled |= prog["handled_keywords"]
        if bi:
            handled |= bi["handled_keywords"]

        ignored = sorted(
            k for k in vks
            if k not in handled and k not in BENIGN_ENGINE_KEYWORDS and k not in disallowed_set
        )
        if ignored:
            # Annotate known VitaLowRules pure-distortion skip if applicable
            note = None
            if (shader == "Particles/Standard Unlit" and "EFFECT_BUMP" in vks and
                    m["floats"].get("_DistortionBlend", 0.0) >= pure_distort_thresh):
                note = "pure refraction (_DistortionBlend >= 0.999; stopped on Vita by VitaLowRules)"
            unhandled_kw_findings.append({**rec, "ignored_keywords": ignored, "note": note})

    # Group ignored keywords by (shader, ignored_keywords) for high-signal reporting
    ignored_by_combo = collections.defaultdict(list)
    for f in unhandled_kw_findings:
        key = (f["shader"], tuple(f["ignored_keywords"]))
        ignored_by_combo[key].append(f)

    ignored_summary = []
    for (shader, kws), mats in sorted(ignored_by_combo.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        ignored_summary.append({
            "shader": shader,
            "ignored_keywords": list(kws),
            "material_count": len(mats),
            "materials": [x["material"] for x in mats[:8]],
            "sample_refs": mats[0]["sample_refs"],
        })

    return {
        "total_materials": len(assets["materials"]),
        "referenced_materials": checked_active,
        "cg_manifest_shaders": len(cg_programs),
        "radical_builtin_shaders": len(builtins),
        "missing_cg_active": [
            {
                "shader": sh,
                "material_count": len(mats),
                "materials": [x["material"] for x in mats[:8]],
                "sample_refs": mats[0]["sample_refs"],
            }
            for sh, mats in sorted(missing_cg_active.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ],
        "missing_cg_known_vita_skip": [
            {"shader": sh, "material_count": len(mats), "materials": [x["material"] for x in mats[:6]]}
            for sh, mats in sorted(missing_cg_known_skip.items())
        ],
        "missing_cg_unreferenced_shaders": sorted(missing_cg_unreferenced),
        "disallowed_keywords": disallowed_kw_findings,
        "ignored_keyword_combos": ignored_summary,
    }


# ====================================================================================================
# 5. Audit 3: Directly-Shown RenderTexture Scale & CDRAM Audit
# ====================================================================================================

def parse_vita_quality_rules(repo_root):
    """Parse ShownMinScale, HalfMaskNames, SliceScreenName from recovered/compat/VitaQuality.cs."""
    p = Path(repo_root) / "recovered" / "compat" / "VitaQuality.cs"
    shown_min = 0.5
    half_masks = set()
    slice_name = "SliceScreenTexture"
    if not p.is_file():
        return shown_min, half_masks, slice_name
    text = p.read_text(encoding="utf-8", errors="ignore")
    sm = re.search(r"ShownMinScale\s*=\s*([0-9.]+)f", text)
    if sm:
        shown_min = float(sm.group(1))
    hm = re.search(r"HalfMaskNames\s*=\s*\{(.*?)\};", text, re.S)
    if hm:
        half_masks.update(re.findall(r'"([^"]+)"', hm.group(1)))
    sn = re.search(r'SliceScreenName\s*=\s*"([^"]+)"', text)
    if sn:
        slice_name = sn.group(1)
    return shown_min, half_masks, slice_name


def _extract_cs_method_body(text, signature_re):
    """Return (match, body_text) for a C# method matching signature_re (ending at '{'), using balanced braces."""
    m = re.search(signature_re, text, re.S)
    if not m:
        return None, None
    i = m.end()
    depth = 1
    n = len(text)
    while i < n and depth > 0:
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return m, text[m.end():i]
        i += 1
    return None, None


def parse_vita_quality_caps_effective_half_masks(repo_root):
    """Return True if VitaQuality.MaskScale propagates effective quality (`qualityApplies ? CurrentRenderScale() : 1f`)
    into MaskScaleOf and MaskScaleOf enforces `return 0.5f / quality` when `scale * quality > 0.5f` for HalfMaskNames."""
    p = Path(repo_root) / "recovered" / "compat" / "VitaQuality.cs"
    if not p.is_file():
        return False
    text = _C_COMMENT_RE.sub("", p.read_text(encoding="utf-8", errors="ignore"))

    # 1. Verify MaskScale computes qualityApplies (!resizer.ignoreGraphicQuality || resizer.switchOnly),
    #    derives quality = qualityApplies ? CurrentRenderScale() : 1f, and passes it to MaskScaleOf.
    m_caller, caller_body = _extract_cs_method_body(
        text, r"public\s+static\s+float\s+MaskScale\s*\(([^)]*)\)\s*\{"
    )
    if m_caller is None:
        return False
    qa_m = re.search(
        r"\bbool\s+(\w+)\s*=\s*resizer\s*==\s*null\s*\|\|\s*!\s*resizer\.ignoreGraphicQuality\s*\|\|\s*resizer\.switchOnly\s*;",
        caller_body,
    )
    if not qa_m:
        return False
    qa_var = re.escape(qa_m.group(1))
    q_m = re.search(
        rf"\bfloat\s+(\w+)\s*=\s*{qa_var}\s*\?\s*CurrentRenderScale\s*\(\s*\)\s*:\s*1(?:\.0)?f\s*;",
        caller_body[qa_m.end():],
    )
    if not q_m:
        return False
    q_var = re.escape(q_m.group(1))
    call_m = re.search(
        rf"\bMaskScaleOf\s*\(\s*scale\s*,\s*rt\s*,\s*{q_var}\s*\)",
        caller_body[qa_m.end() + q_m.end():],
    )
    if not call_m:
        return False

    # 2. Verify MaskScaleOf accepts `float <q>` and returns `0.5f / <q>` when `scale * <q> > 0.5f && IsHalfMask(rt)`
    #    with no unconditional early return on `CurrentRenderScale() <= 0.5f`.
    m_callee, callee_body = _extract_cs_method_body(
        text, r"static\s+float\s+MaskScaleOf\s*\(([^)]*)\)\s*\{"
    )
    if m_callee is None:
        return False
    qp_m = re.search(r",\s*float\s+(\w+)\s*$", m_callee.group(1).strip())
    if not qp_m:
        return False
    qp = re.escape(qp_m.group(1))
    if re.search(r"CurrentRenderScale\s*\(\s*\)\s*<=\s*0\.5f", callee_body):
        return False
    cap_m = re.search(
        rf"\bif\s*\([^;{{}}]*\bscale\s*\*\s*{qp}\s*>\s*0\.5f[^;{{}}]*\bIsHalfMask\s*\(\s*rt\s*\)[^;{{}}]*\)\s*(?:\{{\s*)?return\s+0\.5f\s*/\s*{qp}\s*;",
        callee_body,
        re.S,
    )
    return bool(cap_m)


def _extra_scale_value(enum_val):
    return {0: 1.0, 1: 0.5, 2: 0.25}.get(enum_val, 1.0)


def _align_up(val, align):
    return (int(val) + align - 1) & ~(align - 1)


def _estimate_rt_vita_memory_mib(w, h, color_fmt, depth_fmt):
    """Estimate Vita GXM RenderTexture memory matching Radical runtime/gfx/gxm/device_gxm.cpp:
    - Color surface lives in CDRAM, 32x32 tiled (align32(w) * align32(h) * bpp; R8 linear fallback align64(w) * h).
      Non-R8 color formats are rendered as RGBA8 (4 bpp).
    - Depth/stencil surface lives in LPDDR (`depth_heap_ = 1`), 32x32 tiled (align32(w) * align32(h) * dbpp;
      D16 = 2 bpp, S8D24 / DF32 = 4 bpp, None = 0).
    Returns (cdram_color_mib, lpddr_depth_mib)."""
    cbpp = RT_COLOR_BPP.get(color_fmt, 4)
    if cbpp != 1:
        cbpp = 4  # device_gxm.cpp draws all non-R8 render targets as RGBA8 (4 bpp)
    aw = _align_up(max(1, w), 32)
    ah = _align_up(max(1, h), 32)
    if cbpp == 1 and (aw % 64) != 0:
        color_bytes = _align_up(max(1, w), 64) * max(1, h)
    else:
        color_bytes = aw * ah * cbpp

    dbpp = RT_DEPTH_BPP.get(depth_fmt, 4 if depth_fmt else 0)
    if dbpp > 4:
        dbpp = 4  # D32FS8 -> D24S8 downgrade on Vita
    depth_bytes = (aw * ah * dbpp) if dbpp > 0 else 0
    return color_bytes / float(1024 * 1024), depth_bytes / float(1024 * 1024)


def _estimate_rt_cdram_mib(w, h, color_fmt, depth_fmt, is_vita=True):
    """Estimate RenderTexture CDRAM footprint in MiB (color surface only on Vita GXM)."""
    if is_vita:
        return _estimate_rt_vita_memory_mib(w, h, color_fmt, depth_fmt)[0]
    cbpp = RT_COLOR_BPP.get(color_fmt, 4)
    dbpp = RT_DEPTH_BPP.get(depth_fmt, 4 if depth_fmt else 0)
    return (w * h * (cbpp + dbpp)) / float(1024 * 1024)


def audit_render_textures(assets, repo_root, cdram_warn_mib=1.5):
    """Audit all RenderTextures, RawImage display targets, resizer settings, and Vita CDRAM footprint."""
    shown_min, half_masks, _slice_name = parse_vita_quality_rules(repo_root)
    half_mask_caps_effective = parse_vita_quality_caps_effective_half_masks(repo_root)
    vita_sw, vita_sh = 960, 544
    vita_low_scale = 0.25  # Vita forces GraphicQuality = Low (2) -> 0.25x

    raw_by_rt = collections.defaultdict(list)
    for ri in assets["raw_images_rt"]:
        raw_by_rt[ri["rt_key"]].append({
            "scene": assets["scene_label"](ri["file_key"]),
            "path": assets["go_path"](ri["go"]),
        })

    resizers_by_rt = collections.defaultdict(list)
    for rz in assets["rt_resizers"]:
        if rz["rt_key"]:
            resizers_by_rt[rz["rt_key"]].append({
                "scene": assets["scene_label"](rz["file_key"]),
                "path": assets["go_path"](rz["go"]),
                "ignore_gq": rz["ignore_gq"],
                "extra_scale": _extra_scale_value(rz["extra_scale_enum"]),
                "switch_only": rz["switch_only"],
            })

    rt_reports = []
    shown_below_native = []
    half_mask_bypasses = []
    cdram_alerts = []

    for rk, rt in sorted(assets["render_textures"].items(), key=lambda kv: kv[1]["name"]):
        name = rt["name"]
        orig_w, orig_h = rt["width"], rt["height"]
        shown_list = raw_by_rt.get(rk, [])
        resizers = resizers_by_rt.get(rk, [])
        is_shown = bool(shown_list)
        is_half = name in half_masks
        is_lut = "lut" in name.lower()

        if is_lut:
            eff_w, eff_h = orig_w, orig_h
            eff_scale = 1.0
            sizing_mode = "lut-untouched"
        elif resizers:
            # Evaluate worst-case (smallest scale for shown RTs, largest for CDRAM) across resizer instances.
            scales = []
            for rz in resizers:
                quality_applies = (not rz["ignore_gq"]) or rz["switch_only"]
                q = vita_low_scale if quality_applies else 1.0
                # Shipped RenderTextureResizeWithScreen.get_EffectiveExtraScale() returns Full (1.0) off-Switch
                # whenever switchOnly is true.
                s = 1.0 if rz["switch_only"] else rz["extra_scale"]
                # VitaQuality.MaskScaleOf: cap effective scale (s * q) <= 0.5 for HalfMaskNames when implemented.
                if half_mask_caps_effective and is_half and q > 0.0 and s * q > 0.5:
                    s = 0.5 / q
                # VitaQuality.MaskScale: enforce ShownMinScale on directly-shown RTs.
                if is_shown and q > 0.0 and s * q < shown_min:
                    s = shown_min / q
                scales.append(s * q)
            eff_scale = min(scales)
            eff_w = max(1, int(round(vita_sw * eff_scale)))
            eff_h = max(1, int(round(vita_sh * eff_scale)))
            sizing_mode = "resizer"
        else:
            tw, th = orig_w, orig_h
            if tw > vita_sw and th > vita_sh:
                if tw == 1920 and th == 1080:
                    tw, th = vita_sw, vita_sh
                else:
                    fit = min(vita_sw / float(tw), vita_sh / float(th))
                    tw = max(1, int(round(tw * fit)))
                    th = max(1, int(round(th * fit)))
            if name == "FoucsTutorial":
                tw = max(1, int(round(tw * 0.5)))
                th = max(1, int(round(th * 0.5)))
            elif is_half:
                tw = max(1, int(round(tw * min(vita_low_scale, 0.5))))
                th = max(1, int(round(th * min(vita_low_scale, 0.5))))
            eff_w, eff_h = tw, th
            eff_scale = min(eff_w / float(vita_sw), eff_h / float(vita_sh)) if (orig_w >= vita_sw or orig_h >= vita_sh) else min(eff_w / float(max(orig_w, 1)), eff_h / float(max(orig_h, 1)))
            sizing_mode = "fixed-asset"

        cdram_mib, lpddr_depth_mib = _estimate_rt_vita_memory_mib(eff_w, eff_h, rt["color_fmt"], rt["depth_fmt"])
        entry = {
            "name": name,
            "file": rt["file"],
            "orig_size": f"{orig_w}x{orig_h}",
            "vita_size": f"{eff_w}x{eff_h}",
            "vita_scale": round(eff_scale, 3),
            "cdram_mib": round(cdram_mib, 2),
            "lpddr_depth_mib": round(lpddr_depth_mib, 2),
            "is_shown": is_shown,
            "is_half_mask": is_half,
            "sizing_mode": sizing_mode,
            "raw_image_count": len(shown_list),
            "sample_raw_images": shown_list[:4],
            "resizers": resizers[:4],
        }
        rt_reports.append(entry)
        if is_shown and eff_scale < 0.999:
            shown_below_native.append(entry)
        if is_half and not is_shown and eff_scale > 0.501:
            half_mask_bypasses.append(entry)
        if not is_lut and cdram_mib >= cdram_warn_mib:
            cdram_alerts.append(entry)

    return {
        "shown_min_scale_rule": shown_min,
        "half_mask_names_count": len(half_masks),
        "total_render_textures": len(rt_reports),
        "directly_shown_below_native": shown_below_native,
        "half_mask_bypasses": half_mask_bypasses,
        "cdram_alerts": cdram_alerts,
        "all_render_textures": rt_reports,
    }


# ====================================================================================================
# 6. Audit 4: Pooled / Multi-Spawner & Boss Prefab Perf/Audio Traps
# ====================================================================================================

def parse_handled_collider_trigger_owners(repo_root):
    """Parse owner script types handled by VitaArenaScriptCuts / VitaArenaColliderTrigger."""
    compat = Path(repo_root) / "recovered" / "compat"
    handled = set()
    for fname in ("VitaArenaScriptCuts.cs", "VitaArenaColliderTrigger.cs"):
        p = compat / fname
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"Register\w+Trigger\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s+\w+\s*,\s*ColliderTrigger", text):
            handled.add(m.group(1))
    return handled


def parse_fire_batch_conflict_guards(repo_root):
    """Verify which external animation conflict guards exist in VitaSwitchFireBatch.cs."""
    p = Path(repo_root) / "recovered" / "compat" / "VitaSwitchFireBatch.cs"
    guards = set()
    if not p.is_file():
        return guards
    text = p.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"HasExternalFireAnimationConflict\b(.*?)\n\s*\}", text, re.S)
    body = m.group(1) if m else text
    for comp in ("PlayableDirector", "Animator", "MaterialPropertyAnimator", "SpriteFlasher"):
        if f"GetComponent<{comp}>" in body:
            guards.add(comp)
    return guards


def parse_vita_low_gameplay_exclusions(repo_root):
    """Parse gameplay-script exclusion class names from VitaLowCuts.ProcessParticleSystem()."""
    p = Path(repo_root) / "recovered" / "compat" / "VitaLowCuts.cs"
    default_excl = {
        "DoThingMatchParticle", "SoundMatchParticle", "Combustion_Debuff",
        "EllipseParticleCountControl", "ParticleLimiter",
    }
    if not p.is_file():
        return default_excl
    text = p.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"if\s*\(([^;]+?)\)\s*\{\s*hasGameplayScript\s*=\s*true;", text, re.S)
    if not m:
        return default_excl
    found = set(re.findall(r"GetComponent<([A-Za-z_][A-Za-z0-9_]*)>", m.group(1)))
    return found or default_excl


def _is_telegraph_particle_path(ps_name, parent_name, ancestor_path):
    """Mirror VitaLowRules.IsTelegraphParticlePath (OutWaterFX not preceded by Into, Telegraph, Warning)."""
    def has_out_water(txt):
        if not txt:
            return False
        low = txt.lower()
        idx = 0
        while True:
            idx = low.find("outwaterfx", idx)
            if idx < 0:
                return False
            if idx < 4 or low[idx - 4:idx] != "into":
                return True
            idx += 10

    for s in (ps_name, parent_name, ancestor_path):
        if has_out_water(s):
            return True
    for s in (ps_name, ancestor_path):
        if s and ("telegraph" in s.lower() or "warning" in s.lower()):
            return True
    return False


def audit_prefabs_and_scene_traps(assets, repo_root):
    """Audit ColliderTrigger owners, particle/FMOD bursts, distortion particles, FireFXController conflicts, and sprite interleaving."""
    handled_ct_types = parse_handled_collider_trigger_owners(repo_root)
    fire_guards = parse_fire_batch_conflict_guards(repo_root)
    undrawable_shaders, pure_distort_thresh = parse_vita_low_rules(repo_root)
    gameplay_ps_exclusions = parse_vita_low_gameplay_exclusions(repo_root)

    # Identify pooled prefab root GOs (from ObjectPool / ObjectPooler / OnEnableSpawnFromObjectPool)
    pooled_roots = set()
    for _cls, _fn, _go, refs in assets["pool_mb_refs"]:
        for rk in refs:
            if rk in assets["gos"]:
                pooled_roots.add(assets["go_root"](rk))

    def is_asset_prefab(file_key):
        return file_key == "resources.assets" or file_key.startswith("sharedassets")

    # ---- 4a. ColliderTrigger sibling/owner script types ----
    ct_owner_counts = collections.Counter()
    ct_owner_examples = collections.defaultdict(list)
    for ct_key, info in assets["collider_triggers"].items():
        go = info["go"]
        owners = set()
        # Siblings on same GO
        if go:
            for _mk, cn in assets["mbs_by_go"].get(go, ()):
                if cn != "ColliderTrigger":
                    owners.add(cn)
            # Parent GO scripts
            pgo = assets["parent_go"].get(go)
            if pgo:
                for _mk, cn in assets["mbs_by_go"].get(pgo, ()):
                    if cn != "ColliderTrigger":
                        owners.add(cn)
        # Any MonoBehaviour in the file with a PPtr to this ColliderTrigger or its GO
        owners |= assets["collider_trigger_refs"].get(ct_key, set())
        if not owners:
            owners.add("<unowned>")
        for ow in sorted(owners):
            ct_owner_counts[ow] += 1
            if len(ct_owner_examples[ow]) < 4:
                ct_owner_examples[ow].append(f"{assets['scene_label'](info['file_key'])}:{assets['go_path'](go)}")

    unhandled_ct = []
    handled_ct = []
    for ow, cnt in ct_owner_counts.most_common():
        rec = {"owner_type": ow, "count": cnt, "examples": ct_owner_examples[ow]}
        if ow in handled_ct_types:
            handled_ct.append(rec)
        else:
            unhandled_ct.append(rec)

    # ---- 4b. Prefabs with >= 4 ParticleSystems or >= 3 StudioEventEmitters ----
    # Walk every root GO in asset files (prefabs) and pooled roots; collect subtree PS & StudioEventEmitter counts.
    roots_to_check = set(pooled_roots)
    for gkey, g in assets["gos"].items():
        if gkey not in assets["parent_go"] and is_asset_prefab(g["file_key"]):
            roots_to_check.add(gkey)

    def subtree_counts(root_go):
        ps_cnt = 0
        em_cnt = 0
        stack = [root_go]
        seen = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            ps_cnt += assets["ps_by_go"].get(cur, 0)
            em_cnt += assets["studio_emitters_by_go"].get(cur, 0)
            stack.extend(assets["children_go"].get(cur, ()))
        return ps_cnt, em_cnt

    heavy_ps_prefabs = []
    heavy_fmod_prefabs = []
    seen_prefab_names = set()
    for root in sorted(roots_to_check, key=lambda k: (k[0], assets["gos"][k]["name"])):
        g = assets["gos"].get(root)
        if not g:
            continue
        ps_cnt, em_cnt = subtree_counts(root)
        is_pooled = root in pooled_roots
        dedup_key = (g["name"], ps_cnt, em_cnt, is_pooled)
        if dedup_key in seen_prefab_names:
            continue
        if ps_cnt >= 4:
            seen_prefab_names.add(dedup_key)
            heavy_ps_prefabs.append({
                "prefab": g["name"], "file": g["file"], "pooled": is_pooled,
                "particle_systems": ps_cnt, "studio_emitters": em_cnt,
            })
        if em_cnt >= 3:
            heavy_fmod_prefabs.append({
                "prefab": g["name"], "file": g["file"], "pooled": is_pooled,
                "studio_emitters": em_cnt, "particle_systems": ps_cnt,
            })

    heavy_ps_prefabs.sort(key=lambda r: (-int(r["pooled"]), -r["particle_systems"], r["prefab"]))
    heavy_fmod_prefabs.sort(key=lambda r: (-int(r["pooled"]), -r["studio_emitters"], r["prefab"]))

    # ---- 4c. Game/Distortion & EFFECT_BUMP ParticleSystemRenderers in pooled/dynamic prefabs ----
    canvas_gos = assets.get("canvas_gos", set())
    distortion_particles = []

    def walk_ancestors(start_go):
        out = []
        seen = set()
        cur = start_go
        while cur and cur not in seen:
            seen.add(cur)
            out.append(cur)
            cur = assets["parent_go"].get(cur)
        return out

    for pr in assets["particle_renderers"]:
        for mk in pr["mats"]:
            m = assets["materials"].get(mk)
            if not m:
                continue
            sh = m["shader_name"]
            vks = m["valid_keywords"]
            is_dist = (sh in undrawable_shaders) or sh.startswith("Game/Distortion") or ("EFFECT_BUMP" in vks)
            if not is_dist:
                continue
            go = pr["go"]
            root = assets["go_root"](go)
            in_pool = root in pooled_roots
            in_prefab = is_asset_prefab(pr["file_key"])
            dblend = m["floats"].get("_DistortionBlend")
            shader_eligible = (
                sh in undrawable_shaders
                or (sh == "Particles/Standard Surface" and "EFFECT_BUMP" in vks)
                or (sh == "Particles/Standard Unlit" and "EFFECT_BUMP" in vks and (dblend or 0.0) >= pure_distort_thresh)
            )
            # Mirror VitaLowCuts.ProcessParticleSystem static exclusion checks (UI/Canvas/gameplay scripts/PoisonSmoke/telegraphs).
            exclusions = []
            gobj = assets["gos"].get(go)
            ps_name = gobj["name"] if gobj else ""
            pgo = assets["parent_go"].get(go)
            parent_name = assets["gos"].get(pgo, {}).get("name", "") if pgo else ""
            anc_path = assets["go_path"](go)
            if gobj and gobj.get("layer") == 5:
                exclusions.append("ui-layer")
            if _is_telegraph_particle_path(ps_name, parent_name, anc_path):
                exclusions.append("telegraph-path")
            for anc in walk_ancestors(go):
                if anc in canvas_gos:
                    exclusions.append("canvas-ancestor")
                for _mbk, cn in assets["mbs_by_go"].get(anc, ()):
                    if cn in gameplay_ps_exclusions:
                        exclusions.append(f"gameplay-script:{cn}")
                    elif cn == "PoisonSmoke":
                        exclusions.append("poison-smoke")
            exclusions = sorted(set(exclusions))
            if not shader_eligible:
                status = "not-eligible"
            elif exclusions:
                status = "excluded-by-vita-low"
            else:
                status = "stopped-by-vita-low"
            distortion_particles.append({
                "scope": "pooled-prefab" if in_pool else ("asset-prefab" if in_prefab else "scene"),
                "scene_or_file": assets["scene_label"](pr["file_key"]),
                "path": anc_path,
                "material": m["name"],
                "shader": sh,
                "has_effect_bump": "EFFECT_BUMP" in vks,
                "distortion_blend": round(dblend, 3) if dblend is not None else None,
                "shader_eligible": shader_eligible,
                "vita_low_exclusions": exclusions,
                "vita_low_status": status,
                "stopped_by_vita_low": status == "stopped-by-vita-low",
            })

    # ---- 4d. FireFXController external animation conflicts ----
    dir_gos = {d["go"] for d in assets["directors"] if d["go"]}
    sr_key_to_go = {sr["key"]: sr["go"] for sr in assets["sprite_renderers"]}
    fire_conflicts = []
    fire_uncovered = []

    for fc in assets["fire_controllers"]:
        ctrl_go = fc["go"]
        sr_go = sr_key_to_go.get(fc["sr_key"]) if fc["sr_key"] else None
        wo = fc["without_animator"]
        reasons = []
        # Check MaterialPropertyAnimator / SpriteFlasher on sr_go
        if sr_go:
            for _mk, cn in assets["mbs_by_go"].get(sr_go, ()):
                if cn in ("MaterialPropertyAnimator", "SpriteFlasher"):
                    reasons.append(f"{cn}@sr")
        # Walk ancestors of sr_go and ctrl_go
        checked_gos = []
        for start in (sr_go, ctrl_go):
            for anc in walk_ancestors(start):
                if anc not in checked_gos:
                    checked_gos.append(anc)
        for anc in checked_gos:
            if anc in dir_gos:
                reasons.append(f"PlayableDirector@{assets['gos'].get(anc, {}).get('name', '?')}")
            if anc in assets["animators_by_go"]:
                # Own Animator on ctrl_go is only external when withoutAnimator == True
                if wo or anc != ctrl_go:
                    reasons.append(f"Animator@{assets['gos'].get(anc, {}).get('name', '?')}")
        if reasons:
            # Verify VitaSwitchFireBatch.HasExternalFireAnimationConflict covers every detected reason type
            needed_guards = set()
            for r in reasons:
                needed_guards.add(r.split("@", 1)[0])
            covered = needed_guards.issubset(fire_guards)
            rec = {
                "scene_or_file": assets["scene_label"](fc["file_key"]),
                "path": assets["go_path"](ctrl_go),
                "without_animator": wo,
                "conflicts": sorted(set(reasons)),
                "covered_by_fire_batch_guard": covered,
            }
            fire_conflicts.append(rec)
            if not covered:
                fire_uncovered.append(rec)

    # ---- 4e. Same-layer multi-material interleaved sprite groups (>= 8 sprites, 2+ materials) ----
    # Group scene SpriteRenderers by (file_key, sortingLayerID, sortingOrder) in hierarchy DFS pre-order,
    # separating initially-active-in-hierarchy buckets from inactive-ancestor (potentially activated) buckets.
    dfs_order = {}
    dfs_idx = 0
    for gkey, g in assets["gos"].items():
        if g["file_key"].startswith("level") and gkey not in assets["parent_go"]:
            stack = [gkey]
            while stack:
                cur = stack.pop()
                if cur in dfs_order:
                    continue
                dfs_order[cur] = dfs_idx
                dfs_idx += 1
                kids = assets["children_go"].get(cur)
                if kids:
                    stack.extend(reversed(kids))

    active_cache = {}

    def is_active_in_hierarchy(go_key):
        if not go_key:
            return False
        if go_key in active_cache:
            return active_cache[go_key]
        chain = []
        cur = go_key
        res = True
        seen = set()
        while cur and cur not in seen:
            if cur in active_cache:
                res = active_cache[cur]
                break
            seen.add(cur)
            chain.append(cur)
            g = assets["gos"].get(cur)
            if g and not g.get("active", True):
                res = False
                break
            cur = assets["parent_go"].get(cur)
        for k in chain:
            active_cache[k] = res
        return res

    sr_active_by_layer = collections.defaultdict(list)
    sr_inactive_by_layer = collections.defaultdict(list)
    for sr in assets["sprite_renderers"]:
        if not sr["file_key"].startswith("level") or not sr["enabled"] or not sr["mats"]:
            continue
        g = assets["gos"].get(sr["go"])
        if g and not g.get("active", True):
            continue
        bucket = (sr["file_key"], sr["slid"], sr["sord"])
        if is_active_in_hierarchy(sr["go"]):
            sr_active_by_layer[bucket].append(sr)
        else:
            sr_inactive_by_layer[bucket].append(sr)

    def collect_interleaved(by_layer):
        groups = []
        for (fkey, slid, sord), srs in sorted(by_layer.items()):
            if len(srs) < 8:
                continue
            srs.sort(key=lambda s: dfs_order.get(s["go"], 1 << 30))
            mat_seq = [sr["mats"][0] for sr in srs]
            uniq_mats = set(mat_seq)
            if len(uniq_mats) < 2:
                continue
            transitions = sum(1 for a, b in zip(mat_seq, mat_seq[1:]) if a != b)
            # Only report genuine interleaving (transitions >= len(uniq_mats), i.e., materials alternate rather than 1 block each)
            if transitions < len(uniq_mats):
                continue
            parent_counts = collections.Counter(assets["parent_go"].get(sr["go"]) for sr in srs)
            top_parent, top_cnt = parent_counts.most_common(1)[0]
            mat_names = collections.Counter(
                assets["materials"].get(mk, {}).get("name", "?") for mk in mat_seq
            )
            groups.append({
                "scene": assets["scene_label"](fkey),
                "sorting_layer": assets["sorting_layers"].get(slid, str(slid)),
                "sorting_order": sord,
                "sprite_count": len(srs),
                "distinct_materials": len(uniq_mats),
                "material_transitions": transitions,
                "top_container": assets["go_path"](top_parent) if top_parent else "<root>",
                "top_container_sprites": top_cnt,
                "materials": dict(mat_names.most_common(6)),
            })
        groups.sort(key=lambda r: (-r["material_transitions"], -r["sprite_count"]))
        return groups

    interleaved_groups = collect_interleaved(sr_active_by_layer)
    interleaved_groups_inactive = collect_interleaved(sr_inactive_by_layer)

    return {
        "collider_triggers": {
            "total_instances": len(assets["collider_triggers"]),
            "handled_in_vita_arena_cuts": sorted(handled_ct_types),
            "handled_owners": handled_ct,
            "unhandled_owners": unhandled_ct,
        },
        "heavy_particle_prefabs": heavy_ps_prefabs,
        "heavy_fmod_prefabs": heavy_fmod_prefabs,
        "distortion_particles": {
            "total": len(distortion_particles),
            "in_pooled_or_asset_prefabs": [d for d in distortion_particles if d["scope"] != "scene"],
            "excluded_by_vita_low": [d for d in distortion_particles if d["vita_low_status"] == "excluded-by-vita-low"],
            "not_stopped_by_vita_low": [d for d in distortion_particles if not d["stopped_by_vita_low"]],
        },
        "fire_fx_controllers": {
            "total": len(assets["fire_controllers"]),
            "fire_batch_guards_detected": sorted(fire_guards),
            "external_animation_conflicts": fire_conflicts,
            "uncovered_conflicts": fire_uncovered,
        },
        "interleaved_sprite_groups": interleaved_groups,
        "interleaved_sprite_groups_inactive": interleaved_groups_inactive,
    }


# ====================================================================================================
# 7. Audit 5: Timeline / Director & SpriteShape Static Audit
# ====================================================================================================

SUPPORTED_TRACK_TYPES = {
    "AnimationTrack",
    "ActivationTrack",
    "GroupTrack",
    "MarkerTrack",
    "FMODEventTrack",     # handled by recovered/compat/TimelineFmod.cs
    "CinemachineTrack",   # handled by recovered/compat/TimelineCameras.cs
}


def _cubic_bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    return (
        u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
        u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
    )


def _sample_spline_polyline(points, is_open, detail=8):
    n = len(points)
    if n < 2:
        return []
    seg_count = n - 1 if is_open else n
    poly = []
    steps = max(2, min(detail, 12))
    for i in range(seg_count):
        a = points[i]
        b = points[(i + 1) % n]
        p0 = a["pos"]
        p3 = b["pos"]
        if a["mode"] == 0 and b["mode"] == 0:
            poly.append(p0)
        else:
            p1 = (p0[0] + a["rt"][0], p0[1] + a["rt"][1])
            p2 = (p3[0] + b["lt"][0], p3[1] + b["lt"][1])
            for s in range(steps):
                poly.append(_cubic_bezier(p0, p1, p2, p3, s / float(steps)))
    if is_open:
        poly.append(points[-1]["pos"])
    return poly


def _segments_intersect(a, b, c, d, eps=1e-6):
    # Bounding box reject
    if (max(a[0], b[0]) < min(c[0], d[0]) - eps or max(c[0], d[0]) < min(a[0], b[0]) - eps or
            max(a[1], b[1]) < min(c[1], d[1]) - eps or max(c[1], d[1]) < min(a[1], b[1]) - eps):
        return False

    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    c1 = cross(a, b, c)
    c2 = cross(a, b, d)
    c3 = cross(c, d, a)
    c4 = cross(c, d, b)
    if (c1 > eps and c2 < -eps or c1 < -eps and c2 > eps) and (c3 > eps and c4 < -eps or c3 < -eps and c4 > eps):
        return True
    return False


def _has_self_intersection(poly, is_open):
    n = len(poly)
    seg_count = n - 1 if is_open else n
    # An open 4-point polyline has 3 segments (segments 0 and 2 can cross); a closed polygon needs >= 4 segments.
    if seg_count < (3 if is_open else 4):
        return False
    segs = [(poly[i], poly[(i + 1) % n]) for i in range(seg_count)]
    for i in range(seg_count):
        a, b = segs[i]
        for j in range(i + 2, seg_count):
            if not is_open and i == 0 and j == seg_count - 1:
                continue
            if _segments_intersect(a, b, segs[j][0], segs[j][1]):
                return True
    return False


def audit_timelines_and_spriteshapes(assets):
    """Audit TimelineAssets/PlayableDirectors and SpriteShapeControllers."""
    # ---- 5a. Timeline / Director ----
    track_type_counts = collections.Counter()
    unhandled_tracks = collections.defaultdict(list)
    anim_tracks_with_curves = []
    anim_tracks_with_infinite = []
    anim_tracks_both_clips_and_curves = []
    fmod_tracks_summary = {"total": 0, "muted": 0, "total_clips": 0, "zero_clip_tracks": 0}

    # Map track -> owning timeline name(s)
    track_to_tl = {}
    for tl_key, tl in assets["timeline_assets"].items():
        stack = list(tl["tracks"])
        seen = set()
        while stack:
            tk = stack.pop()
            if tk in seen:
                continue
            seen.add(tk)
            track_to_tl[tk] = (tl["file"], tl["name"])
            tr = assets["track_assets"].get(tk)
            if tr:
                stack.extend(tr["header"]["children"])

    for tk, tr in sorted(assets["track_assets"].items(), key=lambda kv: (kv[1]["cls"], kv[1]["file"])):
        cls = tr["cls"]
        hdr = tr["header"]
        tl_file, tl_name = track_to_tl.get(tk, (tr["file"], "<orphan>"))
        track_type_counts[cls] += 1
        if cls not in SUPPORTED_TRACK_TYPES:
            unhandled_tracks[cls].append({
                "timeline": tl_name, "file": tl_file, "track_name": tr["name"],
                "muted": hdr["muted"], "clips": hdr["clip_count"],
            })
        if cls == "AnimationTrack":
            has_curves = hdr["curves"] is not None
            has_infinite = bool(tr["tail_clips"]) or (hdr["anim_clip"] is not None)
            rec = {
                "timeline": tl_name, "file": tl_file, "track_name": tr["name"],
                "muted": hdr["muted"], "clip_count": hdr["clip_count"],
                "has_m_curves": has_curves, "has_infinite_clip": has_infinite,
            }
            if has_curves:
                anim_tracks_with_curves.append(rec)
            if has_infinite and hdr["clip_count"] == 0:
                anim_tracks_with_infinite.append(rec)
            if has_curves and hdr["clip_count"] > 0:
                anim_tracks_both_clips_and_curves.append(rec)
        elif cls == "FMODEventTrack":
            fmod_tracks_summary["total"] += 1
            if hdr["muted"]:
                fmod_tracks_summary["muted"] += 1
            fmod_tracks_summary["total_clips"] += hdr["clip_count"]
            if hdr["clip_count"] == 0:
                fmod_tracks_summary["zero_clip_tracks"] += 1

    # Precompute reachable, unmuted ActivationTrack / AnimationTrack keys per TimelineAsset
    # (matching TimelineFmod.PreloadDirector: skips muted tracks/groups and unreachable/stale tracks).
    tl_reachable_tracks = {}
    for tl_key, tl in assets["timeline_assets"].items():
        reachable = set()
        stack = list(tl["tracks"])
        seen = set()
        while stack:
            tk = stack.pop()
            if tk in seen:
                continue
            seen.add(tk)
            tr = assets["track_assets"].get(tk)
            if not tr:
                continue
            if tr["header"]["muted"]:
                continue
            if tr["cls"] in ("ActivationTrack", "AnimationTrack"):
                reachable.add(tk)
            stack.extend(tr["header"]["children"])
        tl_reachable_tracks[tl_key] = reachable

    # Check PlayableDirectors binding GameObjects or Components (resolved to owning GO) with StudioEventEmitters,
    # strictly for reachable, unmuted ActivationTrack / AnimationTrack tracks of the director's assigned TimelineAsset.
    comp_to_go = assets.get("comp_to_go", {})
    directors_with_emitters = []
    for d in assets["directors"]:
        asset_key = d["asset"]
        if not asset_key or asset_key not in assets["timeline_assets"]:
            continue
        reachable_tracks = tl_reachable_tracks.get(asset_key, set())
        if not reachable_tracks:
            continue
        emitter_targets = []
        seen_target_gos = set()
        for track_key, target_key in d["bindings"]:
            if not track_key or not target_key or track_key not in reachable_tracks:
                continue
            go = target_key if target_key in assets["gos"] else comp_to_go.get(target_key)
            if not go or go in seen_target_gos:
                continue
            seen_target_gos.add(go)
            # Count StudioEventEmitters under bound GO
            cnt = 0
            stack = [go]
            seen = set()
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                cnt += assets["studio_emitters_by_go"].get(cur, 0)
                stack.extend(assets["children_go"].get(cur, ()))
            if cnt > 0:
                emitter_targets.append({"target": assets["go_path"](go), "emitters": cnt})
        if emitter_targets:
            tl = assets["timeline_assets"][asset_key]
            directors_with_emitters.append({
                "scene": assets["scene_label"](d["file_key"]),
                "director_path": assets["go_path"](d["go"]),
                "timeline": tl["name"],
                "emitter_bindings": emitter_targets[:6],
            })

    # ---- 5b. SpriteShapeController static audit ----
    ss_open = []
    ss_self_intersect = []
    ss_missing_assets = []
    ss_unsupported_features = []

    for sc in assets["sprite_shape_controllers"]:
        p = sc["parsed"]
        pts = p["points"]
        is_open = p["is_open"] or len(pts) < 3
        scene = assets["scene_label"](sc["file_key"])
        path = assets["go_path"](sc["go"])
        base_rec = {"scene": scene, "path": path, "points": len(pts), "is_open": is_open}

        if is_open:
            ss_open.append(base_rec)

        poly = _sample_spline_polyline(pts, is_open, detail=p["spline_detail"])
        if _has_self_intersection(poly, is_open):
            ss_self_intersect.append(base_rec)

        prof = assets["sprite_shape_profiles"].get(p["profile"]) if p["profile"] else None
        missing_reasons = []
        unsup_reasons = []
        if not prof:
            missing_reasons.append("missing-profile")
        else:
            if not prof["fill_texture"] and not is_open:
                missing_reasons.append("missing-fill-texture")
            ranges_with_sprites = [a for a in prof["angles"] if any(s is not None for s in a["sprites"])]
            if not ranges_with_sprites:
                missing_reasons.append("no-edge-sprites")
            elif any(s is None for a in prof["angles"] for s in a["sprites"]):
                missing_reasons.append("null-sprite-slot")
            if len(ranges_with_sprites) > 1:
                unsup_reasons.append(f"multi-angle-ranges({len(ranges_with_sprites)})")
            has_corner_sprites = any(any(s is not None for s in c["sprites"]) for c in prof["corner_sprites"])
            if has_corner_sprites and any(pt["corner"] or pt["corner_mode"] != 0 for pt in pts):
                unsup_reasons.append("corner-sprites")
        if p["world_space_uv"]:
            unsup_reasons.append("world-space-uv")
        if p["stretch_uv"]:
            unsup_reasons.append("stretch-uv")
        cols = assets["colliders_2d_by_go"].get(sc["go"], [])
        if cols:
            unsup_reasons.append(f"attached-collider({','.join(sorted(set(cols)))})")

        if missing_reasons:
            ss_missing_assets.append({**base_rec, "issues": missing_reasons})
        if unsup_reasons:
            ss_unsupported_features.append({**base_rec, "features": unsup_reasons})

    return {
        "timelines": {
            "timeline_assets": len(assets["timeline_assets"]),
            "playable_directors": len(assets["directors"]),
            "track_type_counts": dict(track_type_counts.most_common()),
            "unhandled_track_types": {
                k: {"count": len(v), "samples": v[:5]} for k, v in sorted(unhandled_tracks.items())
            },
            "animation_tracks_with_m_curves": {
                "count": len(anim_tracks_with_curves),
                "with_clips_too": len(anim_tracks_both_clips_and_curves),
                "samples": anim_tracks_with_curves[:10],
            },
            "animation_tracks_with_infinite_clip": {
                "count": len(anim_tracks_with_infinite),
                "samples": anim_tracks_with_infinite[:10],
            },
            "fmod_event_tracks": fmod_tracks_summary,
            "fmod_playables_total": len(assets["fmod_playables"]),
            "fmod_playables_null_guid": sum(1 for v in assets["fmod_playables"].values() if not v["has_guid"] and not v["has_path"]),
            "directors_binding_studio_emitters": {
                "count": len(directors_with_emitters),
                "samples": directors_with_emitters[:10],
            },
        },
        "sprite_shapes": {
            "total_controllers": len(assets["sprite_shape_controllers"]),
            "total_profiles": len(assets["sprite_shape_profiles"]),
            "open_splines": ss_open,
            "self_intersecting": ss_self_intersect,
            "missing_assets": ss_missing_assets,
            "unsupported_features": ss_unsupported_features,
        },
    }


# ====================================================================================================
# 8. Report assembly, Markdown formatting & CLI
# ====================================================================================================

_UNITY_DATA_FILE_RE = re.compile(r"globalgamemanagers|resources\.assets|sharedassets\d+\.assets|level\d+", re.I)


def run_audit(game_dir, radical_root, repo_root=REPO, sections=None):
    """Execute the full static audit and return a JSON-serializable report dict."""
    t0 = time.perf_counter()
    if sections is not None:
        if len(sections) == 0:
            raise ValueError(f"--sections must name at least one section (valid: {', '.join(VALID_SECTIONS)})")
        unknown = sorted(set(sections) - set(VALID_SECTIONS))
        if unknown:
            raise ValueError(f"Unknown --sections value(s): {', '.join(unknown)} (valid: {', '.join(VALID_SECTIONS)})")
        wanted = set(sections)
    else:
        wanted = set(VALID_SECTIONS)

    game_dir = Path(game_dir)
    data_dir = game_dir / "Rubinite_Data" if (game_dir / "Rubinite_Data").is_dir() else game_dir
    managed_dir = data_dir / "Managed"
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Game data directory not found: {data_dir}")

    has_unity_data = any(_UNITY_DATA_FILE_RE.fullmatch(p.name) for p in data_dir.iterdir() if p.is_file())
    if (wanted & {"materials", "rt", "prefabs", "timeline"}) and not has_unity_data:
        raise FileNotFoundError(f"No Unity serialized data files (*.assets / level*) found in: {data_dir}")

    if "messages" in wanted:
        primary_present = managed_dir.is_dir() and any(
            (managed_dir / dll).is_file() for dll in ("Assembly-CSharp.dll", "Assembly-CSharp-firstpass.dll")
        )
        if not primary_present:
            raise FileNotFoundError(
                f"Primary game assembly (Assembly-CSharp.dll / Assembly-CSharp-firstpass.dll) not found in: {managed_dir}"
            )

    radical_root = Path(radical_root)
    if (wanted & {"messages", "materials"}) and not (radical_root / "runtime").is_dir():
        raise FileNotFoundError(f"Radical runtime directory not found: {radical_root / 'runtime'}")

    assets = load_game_assets(data_dir) if has_unity_data else None
    if (wanted & {"materials", "rt", "prefabs", "timeline"}) and (
        assets is None or assets.get("parsed_file_count", 0) == 0
    ):
        raise ValueError(f"No valid Unity format-22 serialized files could be parsed in: {data_dir}")

    report = {
        "elapsed_seconds": 0.0,
        "sections": {},
        "issues_summary": {"errors": [], "warnings": []},
    }

    if "messages" in wanted:
        counts = assets["script_instance_counts"] if assets else None
        msg_res = audit_monobehaviour_messages(managed_dir, radical_root, counts)
        report["sections"]["messages"] = msg_res
        for m in msg_res["missing_in_radical"]:
            if m["live_classes"]:
                report["issues_summary"]["errors"].append(
                    f"MonoBehaviour.{m['callback']} implemented by {len(m['live_classes'])} live class(es) "
                    f"({', '.join(c['class'] for c in m['live_classes'][:4])}) but NOT dispatched by Radical"
                )
            else:
                report["issues_summary"]["warnings"].append(
                    f"MonoBehaviour.{m['callback']} implemented by {m['class_count']} uninstantiated class(es) "
                    f"({', '.join(c['class'] for c in m['classes'][:4])}) — not dispatched by Radical"
                )

    if assets is not None and "materials" in wanted:
        mat_res = audit_materials_and_shaders(assets, repo_root, radical_root)
        report["sections"]["materials"] = mat_res
        for s in mat_res["missing_cg_active"]:
            report["issues_summary"]["errors"].append(
                f"Shader '{s['shader']}' used by {s['material_count']} referenced material(s) has NO Vita Cg program"
            )
        for d in mat_res["disallowed_keywords"]:
            report["issues_summary"]["errors"].append(
                f"Material '{d['material']}' ({d['shader']}) uses disallowed keyword(s): {', '.join(d['disallowed_keywords'])}"
            )
        for ig in mat_res["ignored_keyword_combos"]:
            report["issues_summary"]["warnings"].append(
                f"Shader '{ig['shader']}' ignores keyword(s) {', '.join(ig['ignored_keywords'])} on {ig['material_count']} referenced material(s)"
            )

    if assets is not None and "rt" in wanted:
        rt_res = audit_render_textures(assets, repo_root)
        report["sections"]["render_textures"] = rt_res
        for rt in rt_res["directly_shown_below_native"]:
            report["issues_summary"]["warnings"].append(
                f"Directly-shown RenderTexture '{rt['name']}' renders at {rt['vita_size']} ({rt['vita_scale']}x < 1.0x native) on Vita"
            )
        for rt in rt_res["half_mask_bypasses"]:
            report["issues_summary"]["warnings"].append(
                f"Half-mask RenderTexture '{rt['name']}' is in VitaQuality.HalfMaskNames yet stays at "
                f"{rt['vita_size']} ({rt['vita_scale']}x, {rt['cdram_mib']} MiB) on Vita because resizer ignores GraphicQuality"
            )
        for rt in rt_res["cdram_alerts"]:
            report["issues_summary"]["warnings"].append(
                f"RenderTexture '{rt['name']}' estimated at {rt['cdram_mib']} MiB CDRAM ({rt['vita_size']}) on Vita"
            )

    if assets is not None and "prefabs" in wanted:
        pf_res = audit_prefabs_and_scene_traps(assets, repo_root)
        report["sections"]["prefabs"] = pf_res
        if pf_res["collider_triggers"]["unhandled_owners"]:
            top = ", ".join(f"{x['owner_type']}({x['count']})" for x in pf_res["collider_triggers"]["unhandled_owners"][:6])
            report["issues_summary"]["warnings"].append(
                f"ColliderTrigger owner types not in VitaArenaScriptCuts.ShouldSkipColliderTrigger: {top}"
            )
        if pf_res["fire_fx_controllers"]["uncovered_conflicts"]:
            report["issues_summary"]["errors"].append(
                f"{len(pf_res['fire_fx_controllers']['uncovered_conflicts'])} FireFXController external-animation conflict(s) NOT guarded by VitaSwitchFireBatch"
            )
        pooled_dist = [d for d in pf_res["distortion_particles"]["in_pooled_or_asset_prefabs"] if not d["stopped_by_vita_low"]]
        if pooled_dist:
            excl_cnt = sum(1 for d in pooled_dist if d["vita_low_status"] == "excluded-by-vita-low")
            report["issues_summary"]["warnings"].append(
                f"{len(pooled_dist)} pooled/prefab distortion particle renderer(s) not stopped by VitaLowCuts "
                f"({excl_cnt} excluded by gameplay-script/UI/PoisonSmoke/telegraph guards)"
            )

    if assets is not None and "timeline" in wanted:
        tl_res = audit_timelines_and_spriteshapes(assets)
        report["sections"]["timeline_and_spriteshape"] = tl_res
        for tcls, info in tl_res["timelines"]["unhandled_track_types"].items():
            report["issues_summary"]["warnings"].append(
                f"Timeline TrackAsset type '{tcls}' ({info['count']} tracks) is not natively executed by Radical or RubCompat"
            )
        if tl_res["sprite_shapes"]["missing_assets"]:
            report["issues_summary"]["warnings"].append(
                f"{len(tl_res['sprite_shapes']['missing_assets'])} SpriteShapeController(s) have missing profile/fill/edge sprites"
            )

    report["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
    return report


def format_report_markdown(report):
    """Render a concise, high-signal Markdown summary of the audit report."""
    lines = [
        f"# Rubinite Static Whole-Game Preflight Audit ({report['elapsed_seconds']:.2f}s)",
        "",
        f"- **Errors:** {len(report['issues_summary']['errors'])}",
        f"- **Warnings:** {len(report['issues_summary']['warnings'])}",
        "",
    ]
    if report["issues_summary"]["errors"]:
        lines.append("## High-Severity Findings")
        for e in report["issues_summary"]["errors"]:
            lines.append(f"- **[ERROR]** {e}")
        lines.append("")

    sec = report["sections"]

    if "messages" in sec:
        m = sec["messages"]
        lines.append("## 1. Unity `MonoBehaviour` Message Coverage (`Assembly-CSharp*.dll` vs Radical)")
        lines.append(
            f"Scanned **{m['monobehaviour_subclasses']}** `MonoBehaviour` subclasses against "
            f"**{m['radical_dispatched_count']}** Unity callbacks dispatched in Radical `runtime/`."
        )
        lines.append("")
        if m["missing_in_radical"]:
            lines.append("| Callback | Classes | Live in Scenes | Class Names (scene instances) |")
            lines.append("|---|---:|---:|---|")
            for item in m["missing_in_radical"]:
                cls_str = ", ".join(
                    f"`{c['class']}` ({c['scene_instances'] if c['scene_instances'] is not None else '?'})"
                    for c in item["classes"][:8]
                )
                lines.append(f"| `{item['callback']}` | {item['class_count']} | {len(item['live_classes'])} | {cls_str} |")
        else:
            lines.append("_All standard Unity callbacks implemented in `Assembly-CSharp*.dll` are dispatched by Radical._")
        if m["missing_in_plugins"]:
            lines.append("")
            lines.append("Third-party plugin DLLs (`Managed/`, non-Unity) with undispatched callbacks:")
            for item in m["missing_in_plugins"]:
                cls_str = ", ".join(
                    f"`{c['class']}` [{c['assembly']}, {c['scene_instances']} inst]" for c in item["classes"][:5]
                )
                lines.append(f"- `{item['callback']}` ({item['class_count']} classes, {len(item['live_classes'])} live): {cls_str}")
        lines.append("")

    if "materials" in sec:
        mt = sec["materials"]
        lines.append("## 2. Shipped Material / Shader Keyword Audit vs Vita Cg & Radical")
        lines.append(
            f"Checked **{mt['referenced_materials']}** referenced materials (of {mt['total_materials']} total) "
            f"against **{mt['cg_manifest_shaders']}** `recovered/cg/` shaders and **{mt['radical_builtin_shaders']}** Radical built-ins."
        )
        lines.append("")
        if mt["missing_cg_active"]:
            lines.append("### Missing Vita Cg Shaders (Referenced Materials)")
            lines.append("| Shader | Materials | Sample Materials | Sample Refs |")
            lines.append("|---|---:|---|---|")
            for s in mt["missing_cg_active"]:
                lines.append(
                    f"| `{s['shader']}` | {s['material_count']} | {', '.join(s['materials'][:4])} | {', '.join(s['sample_refs'][:2])} |"
                )
            lines.append("")
        if mt["missing_cg_known_vita_skip"]:
            lines.append("### Known Vita-Skipped Shaders (`VitaLowRules.cs`)")
            for s in mt["missing_cg_known_vita_skip"]:
                lines.append(f"- `{s['shader']}` ({s['material_count']} mats): {', '.join(s['materials'][:5])}")
            lines.append("")
        if mt["disallowed_keywords"]:
            lines.append("### Disallowed Built-in Keywords")
            for d in mt["disallowed_keywords"]:
                lines.append(f"- `{d['material']}` (`{d['shader']}`): disallowed `{', '.join(d['disallowed_keywords'])}`")
            lines.append("")
        if mt["ignored_keyword_combos"]:
            lines.append("### Silently Ignored / Unimplemented Keywords in Active Materials")
            lines.append("| Shader | Ignored Keywords | Materials | Sample Materials |")
            lines.append("|---|---|---:|---|")
            for ig in mt["ignored_keyword_combos"][:25]:
                lines.append(
                    f"| `{ig['shader']}` | `{', '.join(ig['ignored_keywords'])}` | {ig['material_count']} | {', '.join(ig['materials'][:4])} |"
                )
            if len(mt["ignored_keyword_combos"]) > 25:
                lines.append(f"\n_...and {len(mt['ignored_keyword_combos']) - 25} more combos (see `--json`)._")
            lines.append("")

    if "render_textures" in sec:
        rt = sec["render_textures"]
        lines.append("## 3. Directly-Shown `RenderTexture` Scale & CDRAM Audit")
        lines.append(
            f"Scanned **{rt['total_render_textures']}** `RenderTexture` assets "
            f"(`VitaQuality.ShownMinScale={rt['shown_min_scale_rule']}`, `{rt['half_mask_names_count']}` half-mask names)."
        )
        lines.append("")
        lines.append("| RenderTexture | Orig | Vita (Low) | Scale | CDRAM (MiB) | LPDDR Depth (MiB) | Shown (`RawImage`) | Mode |")
        lines.append("|---|---|---|---:|---:|---:|---|---|")
        for r in rt["all_render_textures"]:
            shown_str = f"YES ({r['raw_image_count']})" if r["is_shown"] else "no"
            lines.append(
                f"| `{r['name']}` | {r['orig_size']} | {r['vita_size']} | {r['vita_scale']:.2f}x | "
                f"{r['cdram_mib']:.2f} | {r.get('lpddr_depth_mib', 0.0):.2f} | {shown_str} | {r['sizing_mode']} |"
            )
        lines.append("")
        if rt["directly_shown_below_native"]:
            lines.append("Flagged directly-shown RTs below `1.0x` native Vita screen:")
            for r in rt["directly_shown_below_native"]:
                refs = ", ".join(f"{x['scene']}:{x['path']}" for x in r["sample_raw_images"][:3])
                lines.append(f"- `{r['name']}` -> {r['vita_size']} ({r['vita_scale']:.2f}x); refs: {refs}")
            lines.append("")
        if rt["half_mask_bypasses"]:
            lines.append("Flagged `HalfMaskNames` bypasses (listed as half-mask in `VitaQuality.cs`, yet rendered > `0.5x` on Vita):")
            for r in rt["half_mask_bypasses"]:
                lines.append(
                    f"- `{r['name']}` -> {r['vita_size']} ({r['vita_scale']:.2f}x, {r['cdram_mib']:.2f} MiB CDRAM); "
                    f"resizers: {r['resizers'][:2]}"
                )
            lines.append("")

    if "prefabs" in sec:
        pf = sec["prefabs"]
        lines.append("## 4. Pooled / Multi-Spawner & Boss Prefab Perf/Audio Traps")
        lines.append("")
        ct = pf["collider_triggers"]
        lines.append(
            f"### 4a. `ColliderTrigger` Owners vs `VitaArenaScriptCuts.ShouldSkipColliderTrigger` "
            f"({ct['total_instances']} instances; handled: {', '.join(ct['handled_in_vita_arena_cuts'])})"
        )
        if ct["unhandled_owners"]:
            lines.append("| Owner / Sibling Script | Count | Examples |")
            lines.append("|---|---:|---|")
            for u in ct["unhandled_owners"][:20]:
                lines.append(f"| `{u['owner_type']}` | {u['count']} | {', '.join(u['examples'][:2])} |")
        lines.append("")

        lines.append(f"### 4b. Multi-`ParticleSystem` (>= 4) Prefabs ({len(pf['heavy_particle_prefabs'])} found)")
        if pf["heavy_particle_prefabs"]:
            lines.append("| Prefab | File | Pooled | ParticleSystems | StudioEventEmitters |")
            lines.append("|---|---|---|---:|---:|")
            for p in pf["heavy_particle_prefabs"][:20]:
                lines.append(f"| `{p['prefab']}` | `{p['file']}` | {'YES' if p['pooled'] else 'no'} | {p['particle_systems']} | {p['studio_emitters']} |")
        lines.append("")

        lines.append(f"### 4b (Audio). Multi-`StudioEventEmitter` (>= 3) Prefabs ({len(pf['heavy_fmod_prefabs'])} found)")
        if pf["heavy_fmod_prefabs"]:
            lines.append("| Prefab | File | Pooled | StudioEventEmitters | ParticleSystems |")
            lines.append("|---|---|---|---:|---:|")
            for p in pf["heavy_fmod_prefabs"][:20]:
                lines.append(f"| `{p['prefab']}` | `{p['file']}` | {'YES' if p['pooled'] else 'no'} | {p['studio_emitters']} | {p['particle_systems']} |")
        lines.append("")

        dp = pf["distortion_particles"]
        lines.append(
            f"### 4c. `Game/Distortion` & `EFFECT_BUMP` Particle Renderers "
            f"({dp['total']} total; {len(dp['in_pooled_or_asset_prefabs'])} in pooled/asset prefabs; "
            f"{len(dp['excluded_by_vita_low'])} excluded by `VitaLowCuts` guards; "
            f"{len(dp['not_stopped_by_vita_low'])} not stopped total)"
        )
        for d in dp["in_pooled_or_asset_prefabs"][:25]:
            excl_str = f", exclusions={d['vita_low_exclusions']}" if d.get("vita_low_exclusions") else ""
            lines.append(
                f"- [{d['scope']}] `{d['scene_or_file']}:{d['path']}` -> `{d['material']}` (`{d['shader']}`, "
                f"EFFECT_BUMP={d['has_effect_bump']}, _DistortionBlend={d['distortion_blend']}, "
                f"status={d.get('vita_low_status', 'stopped-by-vita-low' if d['stopped_by_vita_low'] else 'not-eligible')}{excl_str})"
            )
        lines.append("")

        fc = pf["fire_fx_controllers"]
        lines.append(
            f"### 4d. `FireFXController` External Animation Conflicts "
            f"({fc['total']} controllers; {len(fc['external_animation_conflicts'])} with external Animator/Director; "
            f"{len(fc['uncovered_conflicts'])} uncovered; guards: {', '.join(fc['fire_batch_guards_detected'])})"
        )
        for c in fc["external_animation_conflicts"][:15]:
            lines.append(
                f"- `{c['scene_or_file']}:{c['path']}` (withoutAnimator={c['without_animator']}, "
                f"covered={c['covered_by_fire_batch_guard']}): {', '.join(c['conflicts'][:4])}"
            )
        lines.append("")

        ig = pf["interleaved_sprite_groups"]
        ig_inact = pf.get("interleaved_sprite_groups_inactive", [])
        lines.append(
            f"### 4e. Same-Layer Multi-Material Interleaved Sprite Groups (>= 8 sprites; "
            f"{len(ig)} initially active, {len(ig_inact)} under inactive ancestors)"
        )
        if ig:
            lines.append("#### Initially Active in Hierarchy")
            lines.append("| Scene | Layer | Order | Sprites | Mats | Transitions | Top Container | Materials |")
            lines.append("|---|---|---:|---:|---:|---:|---|---|")
            for g in ig[:20]:
                mstr = ", ".join(f"{k}({v})" for k, v in list(g["materials"].items())[:3])
                lines.append(
                    f"| `{g['scene']}` | `{g['sorting_layer']}` | {g['sorting_order']} | {g['sprite_count']} | "
                    f"{g['distinct_materials']} | {g['material_transitions']} | `{g['top_container']}` | {mstr} |"
                )
        if ig_inact:
            lines.append("")
            lines.append("#### Under Inactive Ancestors (Potentially Activated Later)")
            lines.append("| Scene | Layer | Order | Sprites | Mats | Transitions | Top Container | Materials |")
            lines.append("|---|---|---:|---:|---:|---:|---|---|")
            for g in ig_inact[:15]:
                mstr = ", ".join(f"{k}({v})" for k, v in list(g["materials"].items())[:3])
                lines.append(
                    f"| `{g['scene']}` | `{g['sorting_layer']}` | {g['sorting_order']} | {g['sprite_count']} | "
                    f"{g['distinct_materials']} | {g['material_transitions']} | `{g['top_container']}` | {mstr} |"
                )
        lines.append("")

    if "timeline_and_spriteshape" in sec:
        ts = sec["timeline_and_spriteshape"]
        tl = ts["timelines"]
        ss = ts["sprite_shapes"]
        lines.append("## 5. Timeline / `PlayableDirector` & `SpriteShape` Static Audit")
        lines.append(
            f"- **Timelines:** {tl['timeline_assets']} `TimelineAsset`s, {tl['playable_directors']} `PlayableDirector`s"
        )
        lines.append(f"- **Track types:** {tl['track_type_counts']}")
        lines.append(
            f"- **`AnimationTrack`s with `m_Curves`:** {tl['animation_tracks_with_m_curves']['count']} "
            f"(with clips too: {tl['animation_tracks_with_m_curves']['with_clips_too']})"
        )
        lines.append(
            f"- **`AnimationTrack`s with infinite clips:** {tl['animation_tracks_with_infinite_clip']['count']}"
        )
        lines.append(
            f"- **`FMODEventTrack`s:** {tl['fmod_event_tracks']['total']} "
            f"(clips={tl['fmod_event_tracks']['total_clips']}, muted={tl['fmod_event_tracks']['muted']}, "
            f"empty={tl['fmod_event_tracks']['zero_clip_tracks']}); "
            f"`FMODEventPlayable`s={tl['fmod_playables_total']} "
            f"(null GUID & empty path: {tl['fmod_playables_null_guid']})"
        )
        lines.append(
            f"- **Directors binding `StudioEventEmitter` targets:** {tl['directors_binding_studio_emitters']['count']}"
        )
        if tl["unhandled_track_types"]:
            lines.append("")
            lines.append("### Unhandled Timeline Track Types")
            for tcls, info in tl["unhandled_track_types"].items():
                samples = ", ".join(f"`{s['timeline']}/{s['track_name']}` (clips={s['clips']})" for s in info["samples"][:4])
                lines.append(f"- `{tcls}` ({info['count']} tracks): {samples}")
        lines.append("")

        lines.append(
            f"### `SpriteShapeController` ({ss['total_controllers']} controllers, {ss['total_profiles']} profiles)"
        )
        lines.append(f"- **Open splines:** {len(ss['open_splines'])}")
        lines.append(f"- **Self-intersecting splines:** {len(ss['self_intersecting'])}")
        lines.append(f"- **Missing profile/fill/sprites:** {len(ss['missing_assets'])}")
        lines.append(f"- **Unsupported features (multi-angle, corners, world/stretch UV, colliders):** {len(ss['unsupported_features'])}")
        for item in ss["open_splines"][:5]:
            lines.append(f"  - [open] `{item['scene']}:{item['path']}` ({item['points']} pts)")
        for item in ss["self_intersecting"][:10]:
            lines.append(f"  - [self-intersecting] `{item['scene']}:{item['path']}` ({item['points']} pts)")
        for item in ss["missing_assets"][:10]:
            lines.append(f"  - [missing] `{item['scene']}:{item['path']}`: {', '.join(item['issues'])}")
        for item in ss["unsupported_features"][:10]:
            lines.append(f"  - [unsupported] `{item['scene']}:{item['path']}`: {', '.join(item['features'])}")
        lines.append("")

    return "\n".join(lines)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--game", type=Path, default=None, help="Rubinite install folder (default: locate.default_game())")
    ap.add_argument("--radical", type=Path, default=None, help="Radical checkout (default: RADICAL_ROOT / sibling radical)")
    ap.add_argument("--json", type=Path, default=None, help="Write full structured JSON report to this path")
    ap.add_argument("--out", type=Path, default=None, help="Also write human-readable Markdown report to this path")
    ap.add_argument("--sections", type=str, default=None,
                    help=f"Comma-separated subset: {','.join(VALID_SECTIONS)} (default: all)")
    ap.add_argument("--check", action="store_true", help="Exit 1 if any high-severity error is found")
    a = ap.parse_args(argv)

    if a.sections is not None:
        sections = [s.strip() for s in a.sections.split(",") if s.strip()]
        if not sections:
            print(f"error: --sections must name at least one section (valid: {', '.join(VALID_SECTIONS)})",
                  file=sys.stderr)
            return 2
        unknown = sorted(set(sections) - set(VALID_SECTIONS))
        if unknown:
            print(f"error: unknown --sections value(s): {', '.join(unknown)} (valid: {', '.join(VALID_SECTIONS)})",
                  file=sys.stderr)
            return 2
    else:
        sections = None

    # Defer scripts/locate.py import until needed so explicit --game + --radical rescues failed auto-discovery.
    if a.game is None or a.radical is None:
        import locate
        game_dir = a.game.resolve() if a.game else locate.default_game()
        radical_root = a.radical.resolve() if a.radical else locate.LOCATOR.radical_root()
    else:
        game_dir = a.game.resolve()
        radical_root = a.radical.resolve()

    try:
        report = run_audit(game_dir, radical_root, repo_root=REPO, sections=sections)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    md = format_report_markdown(report)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(md + "\n", encoding="utf-8")
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(md)
    if a.check and report["issues_summary"]["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
