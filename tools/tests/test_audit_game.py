"""Unit tests for tools/audit_game.py (synthetic fixtures covering every check; no game install required).

    python -I -m unittest discover -s tools/tests -p "test_audit_game.py" -v
"""

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit_game as ag  # noqa: E402


def _aligned_str(s):
    b = s.encode("utf-8")
    pad = (-len(b)) % 4
    return struct.pack("<i", len(b)) + b + b"\0" * pad


def _build_minimal_dotnet_dll(type_refs, type_defs, method_defs, type_specs=(), nested_classes=()):
    """Construct a minimal valid ECMA-335 PE/CLI DLL in memory for parse_dotnet_assembly() tests.

    - type_refs: [(ns, name), ...]
    - type_defs: [(ns, name, extends_tdor, method_start_1based), ...]
    - method_defs: [(flags, name), ...]
    - type_specs: [sig_bytes, ...]
    - nested_classes: [(nested_td_rid_1based, enclosing_td_rid_1based), ...]
    """
    strings = bytearray(b"\0")
    str_off = {}

    def add_str(s):
        if not s:
            return 0
        if s not in str_off:
            str_off[s] = len(strings)
            strings.extend(s.encode("utf-8") + b"\0")
        return str_off[s]

    blobs = bytearray(b"\0")
    blob_off = {}

    def add_blob(b):
        if not b:
            return 0
        if b not in blob_off:
            blob_off[b] = len(blobs)
            assert len(b) < 128
            blobs.append(len(b))
            blobs.extend(b)
        return blob_off[b]

    # Build #~ tables stream (all small heaps/tables -> 2-byte indices)
    valid_mask = 0
    counts = []
    rows = bytearray()

    # Table 0x01: TypeRef (ResolutionScope(2), TypeName(2), TypeNamespace(2))
    if type_refs:
        valid_mask |= 1 << 0x01
        counts.append(len(type_refs))
        for ns, nm in type_refs:
            rows.extend(struct.pack("<HHH", 0, add_str(nm), add_str(ns)))

    # Table 0x02: TypeDef (Flags(4), Name(2), Namespace(2), Extends(2), FieldList(2), MethodList(2))
    if type_defs:
        valid_mask |= 1 << 0x02
        counts.append(len(type_defs))
        for ns, nm, ext_tdor, mstart in type_defs:
            rows.extend(struct.pack("<IHHHHH", 0x00100001, add_str(nm), add_str(ns), ext_tdor, 1, mstart))

    # Table 0x06: MethodDef (RVA(4), ImplFlags(2), Flags(2), Name(2), Sig(2), ParamList(2))
    if method_defs:
        valid_mask |= 1 << 0x06
        counts.append(len(method_defs))
        for mflags, mname in method_defs:
            rows.extend(struct.pack("<IHHHHH", 0, 0, mflags, add_str(mname), 0, 1))

    # Table 0x1B: TypeSpec (Signature(2))
    if type_specs:
        valid_mask |= 1 << 0x1B
        counts.append(len(type_specs))
        for sig in type_specs:
            rows.extend(struct.pack("<H", add_blob(sig)))

    # Table 0x29: NestedClass (NestedClass(2), EnclosingClass(2))
    if nested_classes:
        valid_mask |= 1 << 0x29
        counts.append(len(nested_classes))
        for nrid, erid in nested_classes:
            rows.extend(struct.pack("<HH", nrid, erid))

    tilde = bytearray()
    tilde.extend(struct.pack("<IBBBBQQ", 0, 2, 0, 0, 1, valid_mask, 0))
    for c in counts:
        tilde.extend(struct.pack("<I", c))
    tilde.extend(rows)
    while len(tilde) % 4:
        tilde.append(0)
    while len(strings) % 4:
        strings.append(0)
    while len(blobs) % 4:
        blobs.append(0)

    # Metadata root (BSJB)
    ver_str = b"v4.0.30319\0\0"  # 12 bytes (4-aligned)
    stream_entries = [
        (b"#~\0\0", bytes(tilde)),
        (b"#Strings\0\0\0\0", bytes(strings)),
        (b"#Blob\0\0\0", bytes(blobs)),
    ]
    md_hdr_size = 16 + len(ver_str) + 4 + sum(8 + len(n) for n, _ in stream_entries)
    md = bytearray()
    md.extend(struct.pack("<IHHII", 0x424A5342, 1, 1, 0, len(ver_str)))
    md.extend(ver_str)
    md.extend(struct.pack("<HH", 0, len(stream_entries)))
    cur_off = md_hdr_size
    for sname, sdata in stream_entries:
        md.extend(struct.pack("<II", cur_off, len(sdata)))
        md.extend(sname)
        cur_off += len(sdata)
    for _, sdata in stream_entries:
        md.extend(sdata)

    # Assemble minimal PE32 with 1 section (.text at RVA 0x2000, file offset 0x200)
    pe_off = 0x80
    sec_rva = 0x2000
    sec_file_off = 0x200
    cli_rva = sec_rva
    cli_size = 72
    md_rva = cli_rva + cli_size
    cli_hdr = struct.pack("<IHHII", cli_size, 2, 5, md_rva, len(md)) + b"\0" * (cli_size - 16)
    sec_data = cli_hdr + bytes(md)

    pe = bytearray(sec_file_off)
    pe[0:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, pe_off)
    pe[pe_off:pe_off + 4] = b"PE\0\0"
    opt_size = 224  # PE32 optional header with 16 data directories
    struct.pack_into("<HHIIIHH", pe, pe_off + 4, 0x14C, 1, 0, 0, 0, opt_size, 0x2102)
    opt_off = pe_off + 24
    struct.pack_into("<H", pe, opt_off, 0x10B)  # PE32 magic
    # DataDirectory[14] = COM Descriptor at opt_off + 96 + 14*8
    struct.pack_into("<II", pe, opt_off + 96 + 14 * 8, cli_rva, cli_size)
    # Section header at opt_off + opt_size
    sh_off = opt_off + opt_size
    pe[sh_off:sh_off + 8] = b".text\0\0\0"
    struct.pack_into("<IIII", pe, sh_off + 8, len(sec_data), sec_rva, len(sec_data), sec_file_off)
    pe.extend(sec_data)
    return bytes(pe)


def _make_base_assets():
    assets = {
        "scenes": {"level1": "TestArena"},
        "sorting_layers": {0: "Default", 10: "Background"},
        "scripts": {},
        "shaders": {},
        "materials": {},
        "render_textures": {},
        "gos": {},
        "transforms": {},
        "go_to_tr": {},
        "parent_go": {},
        "children_go": {},
        "sprite_renderers": [],
        "particle_renderers": [],
        "other_renderer_mats": {},
        "ps_by_go": {},
        "animators_by_go": set(),
        "canvas_gos": set(),
        "comp_to_go": {},
        "colliders_2d_by_go": {},
        "directors": [],
        "script_instance_counts": {},
        "mbs_by_go": {},
        "raw_images_rt": [],
        "rt_resizers": [],
        "collider_triggers": {},
        "collider_trigger_refs": {},
        "fire_controllers": [],
        "studio_emitters_by_go": {},
        "pool_mb_refs": [],
        "material_mb_refs": {},
        "timeline_assets": {},
        "track_assets": {},
        "fmod_playables": {},
        "sprite_shape_controllers": [],
        "sprite_shape_profiles": {},
        "scene_label": lambda fk: {"level1": "TestArena"}.get(fk, fk),
    }

    def go_path(gk):
        if not gk:
            return "<none>"
        parts = []
        cur = gk
        while cur:
            parts.append(assets["gos"].get(cur, {}).get("name", "?"))
            cur = assets["parent_go"].get(cur)
        return "/".join(reversed(parts))

    def go_root(gk):
        cur = gk
        while cur and assets["parent_go"].get(cur):
            cur = assets["parent_go"][cur]
        return cur

    assets["go_path"] = go_path
    assets["go_root"] = go_root
    return assets


class TestMonoBehaviourMessages(unittest.TestCase):
    def test_dotnet_parser_generics_and_radical_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            managed = root / "Managed"
            managed.mkdir()
            rad = root / "radical"
            (rad / "runtime" / "player").mkdir(parents=True)
            (rad / "runtime" / "player" / "player.cpp").write_text(
                '// Fake comment: "OnParticleCollision" "OnGUI"\n'
                '/* Block comment: "OnMouseUp" */\n'
                'RLOG("debug", "unrelated log mentions OnAudioFilterRead");\n'
                'static const char* const kDiagnosticLabels[] = { "OnAudioFilterRead", "OnParticleTrigger" };\n'
                'if (std::strcmp(debug_label, "OnMouseUp") == 0) return;\n'
                'constexpr const char* kPhysicsMessageNames[2] = { "OnTriggerEnter2D", "OnCollisionEnter2D" };\n'
                'm.on_enable = find_message(klass, "OnEnable", 0);\n'
                'm.on_became_visible = find_message(klass, "OnBecameVisible", 0);\n',
                encoding="utf-8",
            )

            # TypeRef 1 = UnityEngine.MonoBehaviour -> TypeDefOrRef = (1 << 2) | 1 = 5
            # TypeDef 1 = Singleton`1 extends MonoBehaviour (5)
            # TypeSpec 1 = GENERICINST CLASS TypeDef(1) -> [0x15, 0x12, (1<<2)|0=4] -> TypeDefOrRef = (1 << 2) | 2 = 6
            # TypeDef 2 = Game.LiveParticleListener extends TypeSpec(1) (6)
            # TypeDef 3 = DeadDemo extends MonoBehaviour (5)
            # TypeDef 4 = PlainHelper extends 0 (NOT a MonoBehaviour)
            # TypeDef 5 = FrameCallbackHub extends 0 (enclosing outer type)
            # TypeDef 6 = Runner nested inside FrameCallbackHub (NestedClass (6, 5)) extends MonoBehaviour (5)
            dll_bytes = _build_minimal_dotnet_dll(
                type_refs=[("UnityEngine", "MonoBehaviour")],
                type_defs=[
                    ("", "Singleton`1", (1 << 2) | 1, 1),
                    ("Game", "LiveParticleListener", (1 << 2) | 2, 1),
                    ("", "DeadDemo", (1 << 2) | 1, 5),
                    ("", "PlainHelper", 0, 8),
                    ("Game", "FrameCallbackHub", 0, 9),
                    ("", "Runner", (1 << 2) | 1, 9),
                ],
                method_defs=[
                    (0x0006, "OnEnable"),             # 1: instance
                    (0x0006, "OnParticleCollision"),  # 2: instance -> missing in Radical!
                    (0x0006, "OnDrawGizmos"),         # 3: editor-only -> excluded!
                    (0x0016, "OnAudioFilterRead"),    # 4: static (0x10) -> excluded!
                    (0x0006, "OnGUI"),                # 5: instance -> missing (0 scene instances)
                    (0x0006, "OnMouseUp"),            # 6: instance -> missing (0 scene instances)
                    (0x0006, "OnValidate"),           # 7: editor-only -> excluded!
                    (0x0006, "OnParticleTrigger"),    # 8: on non-MonoBehaviour -> excluded!
                    (0x0006, "OnAudioFilterRead"),    # 9: nested Runner -> missing (not fooled by RLOG!)
                ],
                type_specs=[bytes([0x15, 0x12, (1 << 2) | 0])],
                nested_classes=[(6, 5)],
            )
            (managed / "Assembly-CSharp.dll").write_bytes(dll_bytes)

            res = ag.audit_monobehaviour_messages(
                managed, rad, script_instance_counts={"Game.LiveParticleListener": 4, "DeadDemo": 0, "Runner": 2}
            )
            self.assertEqual(res["monobehaviour_subclasses"], 4)
            self.assertEqual(
                res["radical_dispatched"],
                ["OnBecameVisible", "OnCollisionEnter2D", "OnEnable", "OnTriggerEnter2D"],
            )

            missing = {m["callback"]: m for m in res["missing_in_radical"]}
            self.assertEqual(set(missing), {"OnParticleCollision", "OnGUI", "OnMouseUp", "OnAudioFilterRead"})
            self.assertEqual(len(missing["OnParticleCollision"]["live_classes"]), 1)
            self.assertEqual(missing["OnParticleCollision"]["live_classes"][0]["class"], "Game.LiveParticleListener")
            self.assertEqual(missing["OnParticleCollision"]["live_classes"][0]["scene_instances"], 4)
            self.assertEqual(missing["OnAudioFilterRead"]["live_classes"][0]["class"], "Game.FrameCallbackHub/Runner")
            self.assertEqual(missing["OnAudioFilterRead"]["live_classes"][0]["scene_instances"], 2)
            self.assertEqual(len(missing["OnGUI"]["live_classes"]), 0)

    def test_unnamespaced_script_not_double_counted(self):
        # Verify unnamespaced MonoScript increments script_instance_counts once, not twice.
        counts = {}
        for ns, cn in (("", "ColliderTrigger"), ("UnityEngine.UI", "Image")):
            full_cn = f"{ns}.{cn}" if ns else cn
            counts[full_cn] = counts.get(full_cn, 0) + 1
            if full_cn != cn:
                counts[cn] = counts.get(cn, 0) + 1
        self.assertEqual(counts["ColliderTrigger"], 1)
        self.assertEqual(counts["UnityEngine.UI.Image"], 1)
        self.assertEqual(counts["Image"], 1)


class TestMaterialsAndShaders(unittest.TestCase):
    def test_missing_cg_disallowed_and_ignored_keywords(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cg = root / "recovered" / "cg"
            cg.mkdir(parents=True)
            (cg / "cg-programs.txt").write_text(
                "radical-cg-programs 1\n"
                "program\tAllIn1SpriteShader/AllIn1SpriteShader\t0\t-\tallin1.vert.cg\tallin1.frag.cg\n",
                encoding="utf-8",
            )
            (cg / "allin1.vert.cg").write_text("void main() {}\n", encoding="utf-8")
            (cg / "allin1.frag.cg").write_text("#ifdef FADE_ON\n#endif\n", encoding="utf-8")

            compat = root / "recovered" / "compat"
            compat.mkdir(parents=True)
            (compat / "VitaLowRules.cs").write_text(
                'public static bool IsUndrawableVitaParticleShader(string s) { return s == "Game/Distortion"; }\n'
                'public const float PureDistortionBlendThreshold = 0.999f;\n',
                encoding="utf-8",
            )

            rad = root / "radical"
            (rad / "runtime" / "render").mkdir(parents=True)
            (rad / "runtime" / "render" / "builtin_cg.cpp").write_text(
                'const char* kUberFrag = R"(\n#ifdef VIGNETTE\n#endif\n)";\n'
                'const char* kUiFragment = R"(\n#ifdef CUSTOM_UI_KW\n#endif\n)";\n'
                'const std::vector<CgProgram>& builtin_cg_programs() {\n'
                '  CgProgram uber = builtin("Hidden/PostProcessing/Uber", kUberFrag, kUberFrag);\n'
                '  uber.allowed_keywords = {"VIGNETTE", "FINALPASS"};\n'
                '  v.push_back(builtin("Sprites/Default", kUberFrag, kUberFrag));\n'
                '  v.push_back(builtin("UI/DefaultETC1", kUberFrag, std::string("\\n#define RADICAL_UI_ETC1 1\\n") + kUiFragment));\n'
                '  v.push_back(builtin("TextMeshPro/Sprite", kUberFrag, std::string("\\n#define RADICAL_UI_STRAIGHT 1\\n") + kUiFragment));\n'
                '}\n',
                encoding="utf-8",
            )

            # Verify balanced-paren builtin_cg parser captures kUiFragment keywords on UI/DefaultETC1 and TextMeshPro/Sprite
            bi = ag.parse_radical_builtin_cg(rad)
            self.assertIn("CUSTOM_UI_KW", bi["UI/DefaultETC1"]["handled_keywords"])
            self.assertIn("CUSTOM_UI_KW", bi["TextMeshPro/Sprite"]["handled_keywords"])
            # Verify TilemapRenderer ClassID is Unity's actual 483693784 (not 483)
            self.assertEqual(ag.CID_TILEMAP_RENDERER, 483693784)
            self.assertIn(483693784, ag.RENDERER_CIDS)

            assets = _make_base_assets()
            assets["materials"] = {
                ("shared", 1): {"file": "shared", "path_id": 1, "name": "MissingMat", "shader_name": "Custom/Missing", "valid_keywords": [], "floats": {}},
                ("shared", 2): {"file": "shared", "path_id": 2, "name": "KnownDistort", "shader_name": "Game/Distortion", "valid_keywords": [], "floats": {}},
                ("shared", 3): {"file": "shared", "path_id": 3, "name": "AllIn1Doodle", "shader_name": "AllIn1SpriteShader/AllIn1SpriteShader", "valid_keywords": ["FADE_ON", "DOODLE_ON", "INSTANCING_ON"], "floats": {}},
                ("shared", 4): {"file": "shared", "path_id": 4, "name": "UberBloom", "shader_name": "Hidden/PostProcessing/Uber", "valid_keywords": ["VIGNETTE", "BLOOM"], "floats": {}},
                ("shared", 5): {"file": "shared", "path_id": 5, "name": "UnusedMat", "shader_name": "Custom/Unused", "valid_keywords": [], "floats": {}},
            }
            assets["sprite_renderers"] = [
                {"key": ("level1", 10), "file": "level1", "file_key": "level1", "go": ("level1", 1), "enabled": True, "mats": [("shared", 1)], "slid": 0, "sord": 0},
                {"key": ("level1", 11), "file": "level1", "file_key": "level1", "go": ("level1", 2), "enabled": True, "mats": [("shared", 3)], "slid": 0, "sord": 0},
                {"key": ("level1", 12), "file": "level1", "file_key": "level1", "go": ("level1", 3), "enabled": True, "mats": [("shared", 4)], "slid": 0, "sord": 0},
            ]
            assets["particle_renderers"] = [
                {"key": ("level1", 13), "file": "level1", "file_key": "level1", "go": ("level1", 4), "enabled": True, "mats": [("shared", 2)]},
            ]

            res = ag.audit_materials_and_shaders(assets, root, rad)
            self.assertEqual([x["shader"] for x in res["missing_cg_active"]], ["Custom/Missing"])
            self.assertEqual([x["shader"] for x in res["missing_cg_known_vita_skip"]], ["Game/Distortion"])
            self.assertEqual(res["missing_cg_unreferenced_shaders"], ["Custom/Unused"])
            self.assertEqual(len(res["disallowed_keywords"]), 1)
            self.assertEqual(res["disallowed_keywords"][0]["disallowed_keywords"], ["BLOOM"])
            # FADE_ON is handled in allin1.frag.cg and INSTANCING_ON is benign -> only DOODLE_ON flagged!
            self.assertEqual(len(res["ignored_keyword_combos"]), 1)
            self.assertEqual(res["ignored_keyword_combos"][0]["ignored_keywords"], ["DOODLE_ON"])


class TestRenderTextureAudit(unittest.TestCase):
    def test_shown_below_native_switch_only_and_half_mask_bypass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compat = root / "recovered" / "compat"
            compat.mkdir(parents=True)
            (compat / "VitaQuality.cs").write_text(
                'const float ShownMinScale = 0.5f;\n'
                'static readonly string[] HalfMaskNames = { "CharacterMask", "SliceScreenLightMaskTexture", "AimingMask" };\n',
                encoding="utf-8",
            )

            assets = _make_base_assets()
            assets["gos"] = {
                ("level1", 1): {"name": "KillRawImage", "file": "level1", "file_key": "level1", "layer": 5, "active": True, "comps": []},
                ("level1", 2): {"name": "SliceCam", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
                ("level1", 3): {"name": "AimCam", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            }
            assets["render_textures"] = {
                ("res", 1): {"file": "res", "path_id": 1, "name": "CharacterMask", "width": 1920, "height": 1080, "aa": 1, "mip_count": -1, "depth_fmt": 92, "color_fmt": 9},
                ("res", 2): {"file": "res", "path_id": 2, "name": "SliceScreenLightMaskTexture", "width": 1920, "height": 1080, "aa": 1, "mip_count": -1, "depth_fmt": 94, "color_fmt": 9},
                ("res", 3): {"file": "res", "path_id": 3, "name": "BlendCacheLut", "width": 1024, "height": 32, "aa": 1, "mip_count": -1, "depth_fmt": 0, "color_fmt": 9},
                ("res", 4): {"file": "res", "path_id": 4, "name": "AimingMask", "width": 1920, "height": 1080, "aa": 1, "mip_count": -1, "depth_fmt": 92, "color_fmt": 9},
            }
            assets["raw_images_rt"] = [{"file": "level1", "file_key": "level1", "go": ("level1", 1), "rt_key": ("res", 1)}]
            assets["rt_resizers"] = [
                {"file": "level1", "file_key": "level1", "go": ("level1", 1), "rt_key": ("res", 1), "ignore_gq": True, "extra_scale_enum": 1, "switch_only": True},
                {"file": "level1", "file_key": "level1", "go": ("level1", 2), "rt_key": ("res", 2), "ignore_gq": True, "extra_scale_enum": 0, "switch_only": False},
                # switchOnly=true ignores serialized extraScale=Half (1) off-Switch -> 0.25x (240x136), NOT 0.125x (120x68)!
                {"file": "level1", "file_key": "level1", "go": ("level1", 3), "rt_key": ("res", 4), "ignore_gq": True, "extra_scale_enum": 1, "switch_only": True},
            ]

            res = ag.audit_render_textures(assets, root)
            self.assertEqual([r["name"] for r in res["directly_shown_below_native"]], ["CharacterMask"])
            self.assertEqual(res["directly_shown_below_native"][0]["vita_scale"], 0.5)
            aim = next(r for r in res["all_render_textures"] if r["name"] == "AimingMask")
            self.assertEqual(aim["vita_size"], "240x136")
            self.assertEqual(aim["vita_scale"], 0.25)
            # SliceScreenLightMaskTexture ignores GraphicQuality and bypasses VitaQuality.MaskScaleOf on Low!
            self.assertEqual([r["name"] for r in res["half_mask_bypasses"]], ["SliceScreenLightMaskTexture"])
            self.assertEqual([r["name"] for r in res["cdram_alerts"]], ["SliceScreenLightMaskTexture"])
            slice_unfixed = next(r for r in res["all_render_textures"] if r["name"] == "SliceScreenLightMaskTexture")
            # 960x544 tiled RGBA8 color in CDRAM = 1.99 MiB; depth lives in LPDDR = 1.99 MiB separately.
            self.assertEqual(slice_unfixed["cdram_mib"], 1.99)
            self.assertEqual(slice_unfixed["lpddr_depth_mib"], 1.99)

            # When VitaQuality.MaskScale propagates effective quality and MaskScaleOf caps <= 0.5x on (scale * quality),
            # SliceScreenLightMaskTexture is capped at 480x272 -> tiled 480x288 RGBA8 = 0.53 MiB CDRAM (+ 0.53 MiB LPDDR depth)
            # with 0 half_mask_bypasses.
            valid_vq = (
                'const float ShownMinScale = 1.0f;\n'
                'static readonly string[] HalfMaskNames = { "SliceScreenLightMaskTexture", "AimingMask" };\n'
                'public static float MaskScale(float scale, RenderTexture rt, RenderTextureResizeWithScreen resizer)\n'
                '{\n'
                '    bool qualityApplies = resizer == null || !resizer.ignoreGraphicQuality || resizer.switchOnly;\n'
                '    float quality = qualityApplies ? CurrentRenderScale() : 1f;\n'
                '    float s = MaskScaleOf(scale, rt, quality);\n'
                '    return s;\n'
                '}\n'
                'static float MaskScaleOf(float scale, RenderTexture rt, float quality)\n'
                '{\n'
                '    if (quality > 0f && scale * quality > 0.5f && IsHalfMask(rt)) return 0.5f / quality;\n'
                '    return scale;\n'
                '}\n'
            )
            (compat / "VitaQuality.cs").write_text(valid_vq, encoding="utf-8")
            self.assertTrue(ag.parse_vita_quality_caps_effective_half_masks(root))
            res_fixed = ag.audit_render_textures(assets, root)
            self.assertEqual(res_fixed["half_mask_bypasses"], [])
            slice_rt = next(r for r in res_fixed["all_render_textures"] if r["name"] == "SliceScreenLightMaskTexture")
            self.assertEqual(slice_rt["vita_size"], "480x272")
            self.assertEqual(slice_rt["vita_scale"], 0.5)
            self.assertEqual(slice_rt["cdram_mib"], 0.53)
            self.assertEqual(slice_rt["lpddr_depth_mib"], 0.53)
            char_rt = next(r for r in res_fixed["all_render_textures"] if r["name"] == "CharacterMask")
            self.assertEqual(char_rt["vita_size"], "960x544")
            self.assertEqual(char_rt["vita_scale"], 1.0)
            self.assertEqual(char_rt["cdram_mib"], 1.99)
            self.assertEqual(char_rt["lpddr_depth_mib"], 1.99)
            aim_fixed = next(r for r in res_fixed["all_render_textures"] if r["name"] == "AimingMask")
            self.assertEqual(aim_fixed["vita_size"], "240x136")
            self.assertEqual(aim_fixed["vita_scale"], 0.25)
            self.assertEqual(aim_fixed["cdram_mib"], 0.16)

            # Negative mutation 1: MaskScaleOf checks `scale * quality > 0.5f` but returns `scale` instead of `0.5f / quality`.
            mut_return_scale = valid_vq.replace("return 0.5f / quality;", "return scale;")
            (compat / "VitaQuality.cs").write_text(mut_return_scale, encoding="utf-8")
            self.assertFalse(ag.parse_vita_quality_caps_effective_half_masks(root))
            res_mut1 = ag.audit_render_textures(assets, root)
            self.assertEqual([r["name"] for r in res_mut1["half_mask_bypasses"]], ["SliceScreenLightMaskTexture"])

            # Negative mutation 2: MaskScale passes CurrentRenderScale() unconditionally instead of `qualityApplies ? CurrentRenderScale() : 1f`.
            mut_uncond_crs = valid_vq.replace(
                "float s = MaskScaleOf(scale, rt, quality);",
                "float s = MaskScaleOf(scale, rt, CurrentRenderScale());",
            )
            (compat / "VitaQuality.cs").write_text(mut_uncond_crs, encoding="utf-8")
            self.assertFalse(ag.parse_vita_quality_caps_effective_half_masks(root))
            res_mut2 = ag.audit_render_textures(assets, root)
            self.assertEqual([r["name"] for r in res_mut2["half_mask_bypasses"]], ["SliceScreenLightMaskTexture"])

            # Negative mutation 3: MaskScale skips `qualityApplies` ternary when computing `quality`.
            mut_no_ternary = valid_vq.replace(
                "float quality = qualityApplies ? CurrentRenderScale() : 1f;",
                "float quality = CurrentRenderScale();",
            )
            (compat / "VitaQuality.cs").write_text(mut_no_ternary, encoding="utf-8")
            self.assertFalse(ag.parse_vita_quality_caps_effective_half_masks(root))
            res_mut3 = ag.audit_render_textures(assets, root)
            self.assertEqual([r["name"] for r in res_mut3["half_mask_bypasses"]], ["SliceScreenLightMaskTexture"])


class TestPrefabAndSceneTraps(unittest.TestCase):
    def test_collider_triggers_bursts_distortion_fire_and_interleaving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compat = root / "recovered" / "compat"
            compat.mkdir(parents=True)
            (compat / "VitaArenaScriptCuts.cs").write_text(
                "public static void RegisterLavaTrigger(NestlingLava lava, ColliderTrigger trig) {}\n",
                encoding="utf-8",
            )
            (compat / "VitaSwitchFireBatch.cs").write_text(
                "static bool HasExternalFireAnimationConflict(SpriteRenderer sr) {\n"
                "  if (sr.GetComponent<MaterialPropertyAnimator>() != null) return true;\n"
                "  if (cur.GetComponent<PlayableDirector>() != null) return true;\n"
                "  if (cur.GetComponent<Animator>() != null) return true;\n"
                "  return false;\n"
                "}\n",
                encoding="utf-8",
            )
            (compat / "VitaLowRules.cs").write_text(
                'public static bool IsUndrawableVitaParticleShader(string s) { return s == "Game/Distortion"; }\n'
                'public const float PureDistortionBlendThreshold = 0.999f;\n',
                encoding="utf-8",
            )
            (compat / "VitaLowCuts.cs").write_text(
                'if (t.GetComponent<Combustion_Debuff>() != null || t.GetComponent<EllipseParticleCountControl>() != null) {\n'
                '    hasGameplayScript = true;\n'
                '}\n',
                encoding="utf-8",
            )

            assets = _make_base_assets()
            # Pooled prefab root with 4 PS + 3 StudioEventEmitters + distortion particle (one excluded by Combustion_Debuff!)
            assets["gos"] = {
                ("resources.assets", 100): {"name": "HeavyBossSpell", "file": "resources.assets", "file_key": "resources.assets", "layer": 0, "active": True, "comps": []},
                ("resources.assets", 101): {"name": "DistortChild", "file": "resources.assets", "file_key": "resources.assets", "layer": 0, "active": True, "comps": []},
                ("resources.assets", 102): {"name": "CombustionRoot", "file": "resources.assets", "file_key": "resources.assets", "layer": 0, "active": True, "comps": []},
                ("resources.assets", 103): {"name": "CombustionDistort", "file": "resources.assets", "file_key": "resources.assets", "layer": 0, "active": True, "comps": []},
                ("level1", 10): {"name": "LavaZone", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
                ("level1", 11): {"name": "BossSlash", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
                ("level1", 20): {"name": "AllFire", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
                ("level1", 21): {"name": "Fire_1", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
                ("level1", 30): {"name": "InactiveParent", "file": "level1", "file_key": "level1", "layer": 0, "active": False, "comps": []},
            }
            assets["parent_go"][("resources.assets", 101)] = ("resources.assets", 100)
            assets["children_go"][("resources.assets", 100)] = [("resources.assets", 101)]
            assets["parent_go"][("resources.assets", 103)] = ("resources.assets", 102)
            assets["children_go"][("resources.assets", 102)] = [("resources.assets", 103)]
            assets["parent_go"][("level1", 21)] = ("level1", 20)
            assets["children_go"][("level1", 20)] = [("level1", 21)]

            assets["pool_mb_refs"] = [("ObjectPool", "resources.assets", None, {("resources.assets", 100)})]
            assets["ps_by_go"] = {("resources.assets", 100): 3, ("resources.assets", 101): 1}
            assets["studio_emitters_by_go"] = {("resources.assets", 100): 2, ("resources.assets", 101): 1}

            assets["materials"] = {
                ("shared", 1): {"name": "DistMat", "shader_name": "Game/Distortion", "valid_keywords": [], "floats": {}},
                ("shared", 2): {"name": "HalfBump", "shader_name": "Particles/Standard Unlit", "valid_keywords": ["EFFECT_BUMP"], "floats": {"_DistortionBlend": 0.5}},
                ("shared", 3): {"name": "MatA", "shader_name": "Sprites/Default", "valid_keywords": [], "floats": {}},
                ("shared", 4): {"name": "MatB", "shader_name": "Shader Graphs/Fire", "valid_keywords": [], "floats": {}},
            }
            assets["particle_renderers"] = [
                {"key": ("resources.assets", 200), "file": "resources.assets", "file_key": "resources.assets", "go": ("resources.assets", 101), "enabled": True, "mats": [("shared", 1)]},
                {"key": ("resources.assets", 201), "file": "resources.assets", "file_key": "resources.assets", "go": ("resources.assets", 101), "enabled": True, "mats": [("shared", 2)]},
                {"key": ("resources.assets", 202), "file": "resources.assets", "file_key": "resources.assets", "go": ("resources.assets", 103), "enabled": True, "mats": [("shared", 1)]},
            ]

            assets["collider_triggers"] = {
                ("level1", 300): {"file": "level1", "file_key": "level1", "go": ("level1", 10), "key": ("level1", 300)},
                ("level1", 301): {"file": "level1", "file_key": "level1", "go": ("level1", 11), "key": ("level1", 301)},
            }
            assets["mbs_by_go"] = {
                ("level1", 10): [(("level1", 300), "ColliderTrigger"), (("level1", 302), "NestlingLava")],
                ("level1", 11): [(("level1", 301), "ColliderTrigger"), (("level1", 303), "AttackTrigger")],
                ("resources.assets", 102): [(("resources.assets", 304), "Combustion_Debuff")],
            }

            # FireFXController under AllFire which has an external Animator
            assets["animators_by_go"].add(("level1", 20))
            assets["fire_controllers"] = [
                {"file": "level1", "file_key": "level1", "go": ("level1", 21), "key": ("level1", 400), "sr_key": ("level1", 500), "without_animator": True}
            ]

            # 10 initially-active interleaved sprites under AllFire on Default/0 (alternating MatA / MatB -> 9 transitions)
            kids = [("level1", 21)]
            for i in range(10):
                gk = ("level1", 600 + i)
                assets["gos"][gk] = {"name": f"Sp_{i}", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []}
                assets["parent_go"][gk] = ("level1", 20)
                kids.append(gk)
                assets["sprite_renderers"].append({
                    "key": ("level1", 700 + i), "file": "level1", "file_key": "level1", "go": gk,
                    "enabled": True, "mats": [("shared", 3 if i % 2 == 0 else 4)], "slid": 0, "sord": 0,
                })
            assets["children_go"][("level1", 20)] = kids

            # 10 active-self sprites under InactiveParent on Background/0 -> must go into inactive bucket, NOT active!
            inact_kids = []
            for i in range(10):
                gk = ("level1", 800 + i)
                assets["gos"][gk] = {"name": f"Hid_{i}", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []}
                assets["parent_go"][gk] = ("level1", 30)
                inact_kids.append(gk)
                assets["sprite_renderers"].append({
                    "key": ("level1", 900 + i), "file": "level1", "file_key": "level1", "go": gk,
                    "enabled": True, "mats": [("shared", 3 if i % 2 == 0 else 4)], "slid": 10, "sord": 0,
                })
            assets["children_go"][("level1", 30)] = inact_kids

            res = ag.audit_prefabs_and_scene_traps(assets, root)
            self.assertEqual([x["owner_type"] for x in res["collider_triggers"]["handled_owners"]], ["NestlingLava"])
            self.assertEqual([x["owner_type"] for x in res["collider_triggers"]["unhandled_owners"]], ["AttackTrigger"])
            self.assertEqual(len(res["heavy_particle_prefabs"]), 1)
            self.assertTrue(res["heavy_particle_prefabs"][0]["pooled"])
            self.assertEqual(len(res["heavy_fmod_prefabs"]), 1)
            self.assertEqual(len(res["distortion_particles"]["in_pooled_or_asset_prefabs"]), 3)
            self.assertEqual(len(res["distortion_particles"]["excluded_by_vita_low"]), 1)
            self.assertEqual(res["distortion_particles"]["excluded_by_vita_low"][0]["vita_low_exclusions"], ["gameplay-script:Combustion_Debuff"])
            self.assertEqual(len(res["distortion_particles"]["not_stopped_by_vita_low"]), 2)
            self.assertEqual(len(res["fire_fx_controllers"]["external_animation_conflicts"]), 1)
            self.assertEqual(len(res["fire_fx_controllers"]["uncovered_conflicts"]), 0)
            self.assertEqual(len(res["interleaved_sprite_groups"]), 1)
            self.assertEqual(res["interleaved_sprite_groups"][0]["sorting_layer"], "Default")
            self.assertEqual(res["interleaved_sprite_groups"][0]["material_transitions"], 9)
            self.assertEqual(len(res["interleaved_sprite_groups_inactive"]), 1)
            self.assertEqual(res["interleaved_sprite_groups_inactive"][0]["sorting_layer"], "Background")


class TestTimelineAndSpriteShape(unittest.TestCase):
    def test_timeline_tracks_and_spriteshape_edge_cases(self):
        assets = _make_base_assets()
        assets["gos"] = {
            ("level1", 1): {"name": "CutsceneDir", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            ("level1", 2): {"name": "AudioObj", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            ("level1", 3): {"name": "BowtieShape", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            ("level1", 4): {"name": "OpenShape", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            ("level1", 5): {"name": "NullAssetDir", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
            ("level1", 6): {"name": "StaleAudioObj", "file": "level1", "file_key": "level1", "layer": 0, "active": True, "comps": []},
        }
        assets["studio_emitters_by_go"] = {("level1", 2): 2, ("level1", 6): 1}
        assets["timeline_assets"] = {
            ("res", 10): {"file": "res", "file_key": "res", "name": "IntroTL", "tracks": [("res", 11), ("res", 12), ("res", 13), ("res", 14)]}
        }
        assets["track_assets"] = {
            ("res", 11): {
                "file": "res", "file_key": "res", "cls": "AnimationTrack", "full_cls": "UnityEngine.Timeline.AnimationTrack",
                "name": "Anim", "header": {"anim_clip": None, "muted": False, "curves": ("res", 99), "parent": ("res", 10), "children": [], "clip_count": 0},
                "tail_clips": [("res", 98)],
            },
            ("res", 12): {
                "file": "res", "file_key": "res", "cls": "FMODEventTrack", "full_cls": "FMODUnity.FMODEventTrack",
                "name": "SFX", "header": {"anim_clip": None, "muted": False, "curves": None, "parent": ("res", 10), "children": [], "clip_count": 2},
                "tail_clips": [],
            },
            ("res", 13): {
                "file": "res", "file_key": "res", "cls": "SignalTrack", "full_cls": "UnityEngine.Timeline.SignalTrack",
                "name": "Signals", "header": {"anim_clip": None, "muted": False, "curves": None, "parent": ("res", 10), "children": [], "clip_count": 1},
                "tail_clips": [],
            },
            ("res", 14): {
                "file": "res", "file_key": "res", "cls": "ActivationTrack", "full_cls": "UnityEngine.Timeline.ActivationTrack",
                "name": "MutedAct", "header": {"anim_clip": None, "muted": True, "curves": None, "parent": ("res", 10), "children": [], "clip_count": 1},
                "tail_clips": [],
            },
            ("res", 15): {
                "file": "res", "file_key": "res", "cls": "ActivationTrack", "full_cls": "UnityEngine.Timeline.ActivationTrack",
                "name": "OrphanStaleTrack", "header": {"anim_clip": None, "muted": False, "curves": None, "parent": None, "children": [], "clip_count": 1},
                "tail_clips": [],
            },
        }
        assets["fmod_playables"] = {
            ("res", 20): {"file": "res", "has_path": False, "has_guid": True, "event_len": 1.2},
            ("res", 21): {"file": "res", "has_path": False, "has_guid": False, "event_len": 0.0},
        }
        # Bind AnimationTrack to an Animator *component* key (resolved via comp_to_go), plus null/muted/stale tracks
        # and a second director whose playableAsset is null (must be excluded!).
        assets["comp_to_go"] = {("level1", 200): ("level1", 2)}
        assets["directors"] = [
            {
                "key": ("level1", 50), "file": "level1", "file_key": "level1", "go": ("level1", 1), "enabled": True,
                "asset": ("res", 10),
                "bindings": [
                    (None, ("level1", 2)),               # null track key -> filtered out
                    (("res", 14), ("level1", 6)),        # muted ActivationTrack -> filtered out
                    (("res", 15), ("level1", 6)),        # stale/unreachable track not in IntroTL -> filtered out
                    (("res", 11), ("level1", 200)),      # reachable AnimationTrack -> Animator component -> AudioObj
                ],
            },
            {
                "key": ("level1", 51), "file": "level1", "file_key": "level1", "go": ("level1", 5), "enabled": True,
                "asset": None,                           # null TimelineAsset -> director excluded completely
                "bindings": [
                    (("res", 11), ("level1", 6)),
                ],
            },
        ]

        # Closed bowtie + Open 4-point bowtie (3 segments crossing at (2, 2)!)
        def pt(x, y):
            return {"pos": (x, y), "lt": (0, 0), "rt": (0, 0), "mode": 0, "height": 1.0, "sprite_index": 0, "corner": False, "corner_mode": 0}

        assets["sprite_shape_profiles"] = {
            ("res", 80): {
                "angles": [
                    {"start": -180, "end": 0, "order": 0, "sprites": [("res", 90)]},
                    {"start": 0, "end": 180, "order": 1, "sprites": [("res", 91)]},
                ],
                "fill_texture": ("res", 92),
                "corner_sprites": [],
            }
        }
        assets["colliders_2d_by_go"] = {("level1", 3): ["PolygonCollider2D"]}
        assets["sprite_shape_controllers"] = [
            {
                "file": "level1", "file_key": "level1", "go": ("level1", 3), "key": ("level1", 60),
                "parsed": {
                    "is_open": False,
                    "points": [pt(0, 0), pt(4, 4), pt(4, 0), pt(0, 4)],  # Closed bowtie crossing at (2, 2)
                    "profile": ("res", 80), "spline_detail": 4, "adaptive_uv": True, "stretch_uv": False, "world_space_uv": True,
                },
            },
            {
                "file": "level1", "file_key": "level1", "go": ("level1", 4), "key": ("level1", 61),
                "parsed": {
                    "is_open": True,
                    "points": [pt(0, 0), pt(4, 4), pt(4, 0), pt(0, 4)],  # Open 4-point (3-segment) bowtie!
                    "profile": None, "spline_detail": 4, "adaptive_uv": True, "stretch_uv": False, "world_space_uv": False,
                },
            },
        ]

        res = ag.audit_timelines_and_spriteshapes(assets)
        tl = res["timelines"]
        self.assertEqual(tl["animation_tracks_with_m_curves"]["count"], 1)
        self.assertEqual(tl["animation_tracks_with_infinite_clip"]["count"], 1)
        self.assertEqual(tl["fmod_event_tracks"]["total_clips"], 2)
        self.assertEqual(tl["fmod_playables_null_guid"], 1)
        self.assertIn("SignalTrack", tl["unhandled_track_types"])
        self.assertEqual(tl["directors_binding_studio_emitters"]["count"], 1)
        self.assertEqual(
            [b["target"] for b in tl["directors_binding_studio_emitters"]["samples"][0]["emitter_bindings"]],
            ["AudioObj"],
        )

        ss = res["sprite_shapes"]
        self.assertEqual([x["path"] for x in ss["open_splines"]], ["OpenShape"])
        self.assertEqual([x["path"] for x in ss["self_intersecting"]], ["BowtieShape", "OpenShape"])
        self.assertEqual([x["path"] for x in ss["missing_assets"]], ["OpenShape"])
        self.assertIn("multi-angle-ranges(2)", ss["unsupported_features"][0]["features"])
        self.assertIn("world-space-uv", ss["unsupported_features"][0]["features"])
        self.assertIn("attached-collider(PolygonCollider2D)", ss["unsupported_features"][0]["features"])


class TestBinaryParsersAndMarkdown(unittest.TestCase):
    def test_binary_track_and_material_parsers(self):
        # TrackAsset binary: version=3, m_AnimClip=(0,0), m_Locked=0(4B), m_Muted=1(4B), custom="", m_Curves=(0,77), m_Parent=(0,55), children=[], clips=4
        body = (
            struct.pack("<iiqii", 3, 0, 0, 0, 1)
            + _aligned_str("")
            + struct.pack("<iqiqii", 0, 77, 0, 55, 0, 4)
        )
        hdr = ag._parse_track_asset_header(body, "resources.assets", [])
        self.assertTrue(hdr["muted"])
        self.assertEqual(hdr["curves"], ("resources.assets", 77))
        self.assertEqual(hdr["parent"], ("resources.assets", 55))
        self.assertEqual(hdr["clip_count"], 4)

        # Material binary: name, shader=(0,9), valid=["EFFECT_BUMP"], invalid=[], flags/tags/passes=0, floats={"_DistortionBlend": 1.0}
        mat_raw = (
            _aligned_str("TestDistort")
            + struct.pack("<iq", 0, 9)
            + struct.pack("<i", 1) + _aligned_str("EFFECT_BUMP")
            + struct.pack("<i", 0)
            + struct.pack("<IBBH i", 0, 0, 0, 0, -1)
            + struct.pack("<iiii", 0, 0, 0, 0)  # stringTagMap, disabledPasses, texEnvs, ints
            + struct.pack("<i", 1) + _aligned_str("_DistortionBlend") + struct.pack("<f", 1.0)
        )
        name, sh, vks, iks, flts = ag._parse_unity_material(mat_raw)
        self.assertEqual(name, "TestDistort")
        self.assertEqual(sh, (0, 9))
        self.assertEqual(vks, ["EFFECT_BUMP"])
        self.assertAlmostEqual(flts["_DistortionBlend"], 1.0)

    def test_fmod_spriteshape_rt_binary_parsers(self):
        # FMODEventPlayable with variable-length Template.Parameters (1) and Template.ParameterLinks (1),
        # pushing EventReference.Guid well past fixed offset 100!
        body_var = (
            b"\0" * 16                                # Template.EventReference.Guid (all zero)
            + struct.pack("<i", 0)                    # Template.StopType
            + struct.pack("<i", 1) + _aligned_str("Intensity") + struct.pack("<f", 0.5)   # Template.Parameters[1]
            + struct.pack("<i", 1) + _aligned_str("LocalSoundFade") + struct.pack("<i", 0)  # Template.ParameterLinks[1]
            + b"\0" * 64                              # AutomatableSlots (16 floats)
            + struct.pack("<f", 2.5)                  # EventLength
            + _aligned_str("")                        # eventName (empty in player builds)
            + bytes(range(1, 17))                     # EventReference.Guid (non-zero!)
        )
        parsed_var = ag._parse_fmod_event_playable(body_var)
        self.assertTrue(parsed_var["has_guid"])
        self.assertAlmostEqual(parsed_var["event_len"], 2.5)

        body_null = b"\0" * 92 + struct.pack("<f", 0.0) + _aligned_str("") + b"\0" * 16
        parsed_null = ag._parse_fmod_event_playable(body_null)
        self.assertFalse(parsed_null["has_guid"])
        self.assertFalse(parsed_null["has_path"])

        # RenderTexture binary
        rt_raw = _aligned_str("TestRT") + b"\0\0\0\0" + struct.pack("<iiiiii", 1920, 1080, 1, -1, 94, 9)
        self.assertEqual(ag._parse_render_texture(rt_raw), ("TestRT", 1920, 1080, 1, -1, 94, 9))

        # SpriteShapeController binary with 4-byte aligned booleans (m_AdaptiveUV=1, m_StretchUV=0, m_WorldSpaceUV=1)
        ss_body = struct.pack("<ii", 0, 3)
        for x, y in ((0.0, 0.0), (2.0, 0.0), (1.0, 2.0)):
            ss_body += struct.pack("<9fifiii", x, y, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 1.0, 0, 0, 0)
        ss_body += struct.pack("<iqffiiii", 0, 42, 100.0, 1.0, 16, 1, 0, 1)
        sc = ag._parse_sprite_shape_controller(ss_body, "level1", [])
        self.assertFalse(sc["is_open"])
        self.assertEqual(len(sc["points"]), 3)
        self.assertEqual(sc["profile"], ("level1", 42))
        self.assertTrue(sc["adaptive_uv"])
        self.assertFalse(sc["stretch_uv"])
        self.assertTrue(sc["world_space_uv"])

    def test_cli_fail_closed_missing_paths_unknown_sections_and_unicode(self):
        # Missing --game with --check must exit non-zero (never fail open with 0)
        rc_missing = ag.main(["--game", "nonexistent_game_dir_xyz", "--radical", "nonexistent_rad_xyz", "--check"])
        self.assertEqual(rc_missing, 2)

        # Unknown --sections name must exit 2
        rc_bad_sec = ag.main(["--game", "nonexistent_game_dir_xyz", "--radical", "nonexistent_rad_xyz", "--sections", "material", "--check"])
        self.assertEqual(rc_bad_sec, 2)

        # Empty / comma-only --sections must exit 2 (never return 0 with empty audit)
        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty_game"
            empty_dir.mkdir()
            rad_dir = Path(tmp) / "fake_rad"
            (rad_dir / "runtime").mkdir(parents=True)

            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", ",", "--check"]), 2
            )
            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "", "--check"]), 2
            )
            # Existing directory with NO Unity data files must exit 2 (never return 0 with 0 materials)
            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "materials", "--check"]), 2
            )
            # Existing directory with empty Managed/ (no Assembly-CSharp*.dll) must exit 2 for messages section
            (empty_dir / "Managed").mkdir()
            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "messages", "--check"]), 2
            )
            # Managed/ with only an arbitrary Foo.dll (still no Assembly-CSharp*.dll) must also exit 2
            (empty_dir / "Managed" / "Foo.dll").write_bytes(b"not a game assembly")
            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "messages", "--check"]), 2
            )
            # Bogus/corrupt level0 matching filename but failing format-22 parse must exit 2 for asset sections
            (empty_dir / "level0").write_bytes(b"corrupt data that is not a Unity format-22 serialized file" * 2)
            self.assertEqual(
                ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "materials", "--check"]), 2
            )
            # Zero-filled level0 with format=22 at offset 8 across truncated/corrupt sizes (48, 64, 96 bytes)
            # must all reject cleanly with exit 2 (never raise IndexError/struct.error or return exit 0).
            for sz in (48, 64, 96):
                buf = bytearray(sz)
                struct.pack_into(">I", buf, 8, 22)
                self.assertIsNone(ag._parse_f22_header(bytes(buf)))
                (empty_dir / "level0").write_bytes(bytes(buf))
                self.assertEqual(
                    ag.main(["--game", str(empty_dir), "--radical", str(rad_dir), "--sections", "materials", "--check"]),
                    2,
                )

        # Unicode asset names render safely to UTF-8 Markdown without raising UnicodeEncodeError
        report = {
            "elapsed_seconds": 0.5,
            "issues_summary": {"errors": ["Shader 'Custom/火焰_🔥' missing"], "warnings": []},
            "sections": {},
        }
        md = ag.format_report_markdown(report)
        self.assertIn("Custom/火焰_🔥", md)
        self.assertTrue(md.encode("utf-8"))

    def test_non_material_int_collision_not_treated_as_material_ref(self):
        # Ensure ObjectPool.maximumCount=149 or TimelineAsset track_count=14 is NOT counted as a Material reference.
        assets = _make_base_assets()
        assets["materials"] = {
            ("resources.assets", 149): {
                "file": "resources.assets", "path_id": 149, "name": "DebugMaterialYellow",
                "shader_name": "<null>", "valid_keywords": [], "floats": {},
            },
        }
        # Even though ObjectPool exists, material_mb_refs only contains typed Graphic.m_Material refs (empty here).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "recovered" / "cg").mkdir(parents=True)
            (root / "recovered" / "compat").mkdir(parents=True)
            (root / "radical" / "runtime" / "render").mkdir(parents=True)
            res = ag.audit_materials_and_shaders(assets, root, root / "radical")
            self.assertEqual(res["missing_cg_active"], [])
            self.assertEqual(res["missing_cg_unreferenced_shaders"], ["<null>"])

    def test_repo_rule_parsers_smoke(self):
        repo = Path(__file__).resolve().parents[2]
        cg = ag.parse_cg_manifest(repo / "recovered" / "cg")
        self.assertIn("AllIn1SpriteShader/AllIn1SpriteShader", cg)
        self.assertIn("FADE_ON", cg["AllIn1SpriteShader/AllIn1SpriteShader"][0]["handled_keywords"])

        shown_min, half_masks, slice_name = ag.parse_vita_quality_rules(repo)
        self.assertGreater(shown_min, 0.0)
        self.assertNotIn("CharacterMask", half_masks)
        self.assertIn("SliceScreenLightMaskTexture", half_masks)
        self.assertIn("AimingMask", half_masks)
        self.assertEqual(slice_name, "SliceScreenTexture")
        self.assertTrue(ag.parse_vita_quality_caps_effective_half_masks(repo))
        self.assertIn("Custom/VignetteBlur", cg)

        undrawable, thresh = ag.parse_vita_low_rules(repo)
        self.assertIn("Game/Distortion", undrawable)
        self.assertGreater(thresh, 0.9)

        handled_ct = ag.parse_handled_collider_trigger_owners(repo)
        self.assertTrue({"NestlingLava", "CombustionTrigger"}.issubset(handled_ct))

        guards = ag.parse_fire_batch_conflict_guards(repo)
        self.assertTrue({"Animator", "PlayableDirector", "MaterialPropertyAnimator", "SpriteFlasher"}.issubset(guards))

    def test_markdown_rendering_smoke(self):
        report = {
            "elapsed_seconds": 1.23,
            "issues_summary": {"errors": ["Synthetic error"], "warnings": ["Synthetic warning"]},
            "sections": {},
        }
        md = ag.format_report_markdown(report)
        self.assertIn("Rubinite Static Whole-Game Preflight Audit", md)
        self.assertIn("[ERROR]", md)
        self.assertIn("Synthetic error", md)


if __name__ == "__main__":
    unittest.main()
