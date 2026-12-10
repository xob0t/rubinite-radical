"""tools/textures (rules.py's decisions, build_pack.py's choice of textures) and scripts/vita/stage_data.py's slim
data: what the stager leaves out and puts in, and what it refuses. Nothing here reads the game: a pack is written with
Radical's tools/texture-subst/subst.py in a scratch folder."""

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "textures"))
import rules  # noqa: E402

_spec = importlib.util.spec_from_file_location("rubinite_stage_data_tex", REPO / "scripts" / "vita" / "stage_data.py")
stage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stage)
subst = stage.subst
_spec = importlib.util.spec_from_file_location("rubinite_build_pack_tex", REPO / "tools" / "textures" / "build_pack.py")
build_pack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_pack)
_spec = importlib.util.spec_from_file_location("rubinite_readable_audit", REPO / "tools" / "textures" / "readable_audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)


class Rules(unittest.TestCase):
    def test_luts_are_stored_exactly(self):
        self.assertEqual(rules.decide("amp_light_red", 1024, 32, 3, 1, 0), ("RGBA8", 1024, 32, 1, "lut"))
        self.assertEqual(rules.decide("Lut16", 256, 16, 4, 1, 1)[0], "RGBA8")

    def test_the_8192_font_atlas_fits(self):
        fmt, w, h, mips, why = rules.decide("Cubic_11_1 Atlas", 8192, 8192, rules.TF_ALPHA8, 1, 1)
        self.assertEqual((fmt, w, h, mips), ("A8", 2048, 2048, 1))
        self.assertEqual(rules.decide("SILVER SDF Atlas", 4096, 4096, rules.TF_ALPHA8, 1, 1)[1:3], (1024, 1024))
        self.assertEqual(rules.decide("NotJamOldStyle11 SDF Atlas", 2048, 2048, rules.TF_ALPHA8, 1, 1)[1:3], (1024, 1024))
        self.assertEqual(rules.decide("Butler_Black SDF Atlas", 2048, 2048, rules.TF_ALPHA8, 1, 1)[1:3], (1024, 1024))

    def test_big_colour_textures_are_capped_and_dxt_at_powers_of_two(self):
        opaque = np.full((64, 64, 4), 255, np.uint8)
        fmt, w, h, mips, why = rules.decide("bg", 3000, 1500, 4, 1, 1, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 1024, 512, "cap"))
        # Point-filtered pixel-art boss and execution sheets >= 2560 px keep up to 4096 on the longer side
        # (never 4096x4096); sheets under 2560 px stay capped at 2048 to preserve CDRAM headroom.
        fmt, w, h, mips, why = rules.decide("Beast_Execution", 3480, 1881, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Beast_Attack4", 4860, 2630, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "cap"))
        fmt, w, h, mips, why = rules.decide("Nestling_Execution", 3276, 2580, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Master_OpeningBattle_Master", 2928, 2336, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Master_Execution_MasterOnly", 2471, 1785, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 2048, 2048, "cap"))
        fmt, w, h, mips, why = rules.decide("DragonBreath_UpperJaw", 3168, 3552, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 2048, 2048, "pot"))
        # Water-splash VFX frames stay capped at 1024.
        fmt, w, h, mips, why = rules.decide("T_Water_Splash_8_10", 1920, 828, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 1024, 512, "water-splash"))
        binary = opaque.copy()
        binary[:8, :, 3] = 0
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 1, source=binary)[:3], ("DXT1A", 128, 64))
        soft = opaque.copy()
        soft[..., 3] = 128
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 1, source=soft)[0], "DXT5")

    def test_pixel_art_glyphs_icons_and_small_sprites_stay_lossless(self):
        binary = np.full((64, 64, 4), 255, np.uint8)
        binary[:8, :, 3] = 0
        # Controller and UI icon glyph sheets stay lossless at exact native (non-POT) size.
        self.assertEqual(rules.decide("PSControllerIcon", 123, 160, 4, 1, rules.POINT, source=binary),
                         ("RGBA8", 123, 160, 1, "glyph-icon"))
        self.assertEqual(rules.decide("XboxControllerIcon", 169, 295, 4, 1, rules.POINT, source=binary),
                         ("RGBA8", 169, 295, 1, "glyph-icon"))
        self.assertEqual(rules.decide("SkillsTreeIcon", 524, 156, 4, 1, rules.POINT, source=binary),
                         ("RGBA8", 524, 156, 1, "glyph-icon"))
        # Small point-filtered sprites (<= 96x96 px) stay lossless RGBA8; larger non-icon sprites compress to DXT.
        self.assertEqual(rules.decide("Ruby_Small", 88, 100, 4, 1, rules.POINT, source=binary),
                         ("RGBA8", 88, 100, 1, "small-point"))
        self.assertEqual(rules.decide("Ruby_Walk_B", 120, 120, 4, 1, rules.POINT, source=binary)[:3],
                         ("DXT1A", 128, 128))
        self.assertEqual(rules.decide("Icon_Bilinear", 619, 469, 4, 1, 1, source=binary)[0], "DXT1A")
        # Medium point-filtered sheets (<=1024 px) bump up when an axis exceeds 1.25x lower POT (e.g. Beast_Idle
        # 507x338 -> 512x512, King 856x684 -> 1024x1024), while sheets barely above a POT (258x260) stay at 256x256.
        self.assertEqual(rules.decide("Beast_Idle", 507, 338, 4, 1, rules.POINT, source=binary),
                         ("DXT1A", 512, 512, 1, "pot"))
        self.assertEqual(rules.decide("King", 856, 684, 4, 1, rules.POINT, source=binary),
                         ("DXT1A", 1024, 1024, 1, "pot"))
        self.assertEqual(rules.decide("Ruby_Get_Thing", 258, 260, 4, 1, rules.POINT, source=binary),
                         ("DXT1A", 256, 256, 1, "pot"))

    def test_smooth_factor_2_does_not_clamp_pot_below_target(self):
        # Smooth factor 2 on a 436x477 texture halves to 218x238; POT rounding must clamp against the texture cap,
        # not floor 238 to 128.
        from unittest.mock import patch
        opaque = np.full((64, 64, 4), 255, np.uint8)
        with patch.object(rules, "smooth_factor", return_value=2):
            fmt, w, h, mips, why = rules.decide("sprite", 436, 477, 4, 1, rules.POINT,
                                                rgba_at=lambda rw, rh: opaque, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 256, 256, "smooth/2"))

    def test_textures_under_a_block_are_rgba8(self):
        opaque = np.full((4, 4, 4), 255, np.uint8)
        self.assertEqual(rules.decide("White1px", 1, 1, 10, 1, 1, source=opaque)[:3], ("RGBA8", 1, 1))
        self.assertEqual(rules.decide("palette-gameboy", 4, 1, 10, 1, 0, source=opaque)[:3], ("RGBA8", 4, 1))

    def test_smooth_factor_divides_the_measured_size(self):
        flat = np.full((256, 256, 4), 200, np.uint8)
        fmt, w, h, mips, why = rules.decide("fade", 256, 256, 4, 1, 1, rgba_at=lambda w, h: rules.resample(flat, w, h),
                                            source=flat)
        # A flat 256x256 at an eighth is 32x32, not an eighth of the 1024 cap (128x128).
        self.assertEqual((fmt, w, h, why), ("RGBA8", 32, 32, "smooth/8"))


class Choice(unittest.TestCase):
    def test_readable_and_empty_textures_stay_out(self):
        tex = lambda w=4, h=4, readable=False, name="t": SimpleNamespace(  # noqa: E731
            m_Width=w, m_Height=h, m_IsReadable=readable, m_Name=name)
        self.assertTrue(build_pack.substitutable(tex()))
        self.assertFalse(build_pack.substitutable(tex(readable=True)))
        self.assertFalse(build_pack.substitutable(tex(0, 0)))

    def test_readable_textures_on_the_allowlist_go_in(self):
        tex = lambda name="Beast_Idle": SimpleNamespace(m_Width=4, m_Height=4, m_IsReadable=True, m_Name=name)  # noqa: E731
        approved = {("sharedassets9.assets", 36): "Beast_Idle"}
        self.assertTrue(build_pack.substitutable(tex(), ("sharedassets9.assets", 36), approved))
        # Another path ID, or the same one holding another asset (another build), isn't approved.
        self.assertFalse(build_pack.substitutable(tex(), ("sharedassets9.assets", 37), approved))
        self.assertFalse(build_pack.substitutable(tex("Beast_Move"), ("sharedassets9.assets", 36), approved))

    def test_the_allowlist_is_sound(self):
        approved = build_pack.load_allowlist()
        self.assertTrue(approved)
        doc = json.loads(build_pack.ALLOWLIST.read_text(encoding="utf-8"))
        kept = {(e["file"], e["path_id"]) for e in doc["kept"]}
        # Nothing the audit found a reader for is approved.
        self.assertFalse(kept & set(approved))
        with tempfile.TemporaryDirectory() as d:
            twice = Path(d) / "a.json"
            e = {"file": "f", "path_id": 1, "name": "n"}
            twice.write_text(json.dumps({"approved": [e, e]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                build_pack.load_allowlist(twice)


def K(n):
    return ("level1", n)


class Audit(unittest.TestCase):
    """readable_audit.resolve on a made-up scene: what a reader reaches, and where it fails closed."""

    def setUp(self):
        # Textures 1..9, each with a sprite 100+n. A boss (GameObject 10, renderer 11) under root 12 shows sprite 101;
        # its animator plays clip 20 (sprite 102). A Combustion_Debuff (30) on the boss reads renderer 11.
        self.readable = {K(n): {"file": "level1", "path_id": n, "name": f"t{n}", "size": 1, "inline": True}
                         for n in range(1, 10)}
        self.sprites = {K(100 + n): K(n) for n in range(1, 10)}
        self.g = {"name": {K(10): "Boss", K(12): "Root", K(40): "Prop"},
                  "parent": {K(110): (K(10), K(112)), K(112): (K(12), None), K(140): (K(40), None)},
                  "sr": {K(11): (K(10), K(101)), K(41): (K(40), K(103))},
                  "ps": {}, "anim": {K(15): (K(10), K(16))}, "ctrl": {K(16): [K(20)]}, "ovr": {},
                  "clip": {K(20): [K(102)]}}
        self.mbs = [{"k": K(30), "cls": "Combustion_Debuff", "go": K(10), "hits": [], "mrefs": [], "sr": K(11)}]
        self.container = {}

    def run_audit(self):
        r = audit.resolve(self.readable, self.sprites, self.g, self.mbs, self.container)
        return {e["path_id"] for e in r["approved"]}, r

    def test_a_readers_renderer_and_its_clips_stay(self):
        approved, r = self.run_audit()
        self.assertNotIn(1, approved)  # the renderer's sprite
        self.assertNotIn(2, approved)  # its animator's clip
        self.assertIn(3, approved)     # a prop no reader reaches
        self.assertEqual(r["unresolved"], [])

    def test_scriptable_objects_a_reader_hierarchy_names_are_followed(self):
        self.mbs += [{"k": K(31), "cls": "BossSkins", "go": K(10), "hits": [], "mrefs": [K(50)]},
                     {"k": K(50), "cls": "SkinSet", "go": None, "hits": [], "mrefs": [K(51)]},
                     {"k": K(51), "cls": "SkinSet", "go": None, "hits": [K(104)], "mrefs": []}]
        approved, _ = self.run_audit()
        self.assertNotIn(4, approved)

    def test_an_unknown_renderer_keeps_its_readers_hierarchy(self):
        self.mbs[0]["sr"] = None
        approved, r = self.run_audit()
        self.assertNotIn(1, approved)
        self.assertNotIn(2, approved)
        self.assertIn(3, approved)
        self.assertTrue(any("isn't in the data" in u for u in r["unresolved"]))

    def test_a_reader_on_no_gameobject_approves_nothing(self):
        self.mbs[0]["sr"] = None
        self.mbs[0]["go"] = None
        approved, r = self.run_audit()
        self.assertEqual(approved, set())
        self.assertEqual(len(r["kept"]), 9)

    def test_script_fields_outside_readers_are_kept_but_ui_images_arent(self):
        self.mbs += [{"k": K(60), "cls": "ObjectPool", "go": None, "hits": [K(105)], "mrefs": []},
                     {"k": K(61), "cls": "Image", "go": K(40), "hits": [K(106)], "mrefs": []}]
        approved, r = self.run_audit()
        self.assertNotIn(5, approved)
        self.assertIn(6, approved)
        self.assertTrue(any("ObjectPool" in u for u in r["unresolved"]))

    def test_resources_and_unplayed_clips_are_kept(self):
        self.container = {K(107): "fx/smoke"}
        self.g["clip"][K(21)] = [K(108)]  # a clip no controller plays (Timeline)
        approved, _ = self.run_audit()
        self.assertNotIn(7, approved)
        self.assertNotIn(8, approved)
        self.assertIn(9, approved)

    def test_without_shape_readers_only_font_atlases_stay_kept(self):
        self.mbs += [{"k": K(70), "cls": "TMP_FontAsset", "go": None, "hits": [K(5)], "mrefs": []}]
        self.container = {K(107): "fx/smoke"}
        r = audit.resolve(self.readable, self.sprites, self.g, self.mbs, self.container, include_shape_readers=False)
        approved = {e["path_id"] for e in r["approved"]}
        kept = {e["path_id"] for e in r["kept"]}
        self.assertEqual(kept, {5})
        self.assertEqual(approved, set(range(1, 10)) - {5})
        self.assertEqual(r["readers"], [])
        self.assertEqual(r["unresolved"], [])


class Trim(unittest.TestCase):
    def test_a_stream_files_video_tail_is_cut(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "resources.resource").write_bytes(bytes(range(256)) * 4)
            (d / "video.resource").write_bytes(b"v" * 100)
            (d / "sharedassets43.assets.resS").write_bytes(b"t" * 100)
            inv = {"streams": [
                {"path": "resources.resource", "class": "AudioClip", "offset": 0, "size": 40},
                {"path": "resources.resource", "class": "AudioClip", "offset": 40, "size": 60},
                {"path": "resources.resource", "class": "VideoClip", "offset": 100, "size": 924},
                {"path": "video.resource", "class": "VideoClip", "offset": 0, "size": 100},
                # Padding after the last range, and no video: nothing to cut.
                {"path": "sharedassets43.assets.resS", "class": "Texture2D", "offset": 50, "size": 40},
            ]}
            out = build_pack.trim_streams(d, inv, {"video.resource"}, d / "trimmed")
            self.assertEqual([t["name"] for t in out], ["resources.resource"])
            self.assertEqual(out[0]["stripped_size"], 100)
            self.assertEqual((d / "trimmed" / "resources.resource").read_bytes(), (bytes(range(256)) * 4)[:100])


class Slim(unittest.TestCase):
    """stage_data.slim on a scratch data folder and a pack of one streamed texture."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "Rubinite_Data"
        self.data.mkdir()
        self.files = {}
        for name, size in (("sharedassets0.assets", 1000), ("SharedAssets0.assets.resS", 5000),
                           ("resources.resource", 3000), ("sharedassets20.resource", 400), ("level0", 200)):
            self.put(name, bytes([len(name)]) * size)
        self.pack = root / "pack"
        w = subst.Writer("Steam build 1", lz4=False)
        texels = subst.encode(np.zeros((4, 4, 4), np.uint8), subst.RGBA8)
        streamed = subst.AssetInfo("a", 4, 4, 4, 1, 64, subst.STREAM, "sharedassets0.assets.resS", 0, 5000, b"\1" * 32)
        w.add("sharedassets0.assets", 1, streamed, subst.RGBA8, 4, 4, 1, texels)
        inline = subst.AssetInfo("r", 4, 4, 4, 1, 64, subst.INLINE, None, 0, 64, b"\1" * 32, readable=True)
        w.add("level0", 2, inline, subst.RGBA8, 4, 4, 1, texels, approved_readable=True)
        manifest = w.write(self.pack)
        (self.pack / "stripped").mkdir()
        self.cut = self.pack / "stripped" / "level0"
        self.cut.write_bytes(b"cut" * 10)
        self.digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        (self.pack / subst.REQUIRED_NAME).write_text(self.digest + "\n", encoding="ascii")
        self.staging = {"build": "Steam build 1", "manifest_sha256": self.digest,
                        "streams": ["sharedassets0.assets.ress"], "video": ["resources.resource"],
                        "files": self.record()}
        level0 = self.staging["files"]["level0"]
        self.staging["stripped"] = [{"name": "level0", "size": level0["size"], "sha256": level0["sha256"],
                                     "stripped_size": 30, "stripped_sha256": hashlib.sha256(b"cut" * 10).hexdigest()}]
        (self.pack / "trimmed").mkdir()
        self.trimmed = self.pack / "trimmed" / "sharedassets20.resource"
        self.trimmed.write_bytes(b"\x13" * 100)
        res = self.staging["files"]["sharedassets20.resource"]
        self.staging["trimmed"] = [{"name": "sharedassets20.resource", "size": res["size"], "sha256": res["sha256"],
                                    "stripped_size": 100,
                                    "stripped_sha256": hashlib.sha256(b"\x13" * 100).hexdigest()}]
        self.write_staging()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data):
        p = self.data / name
        p.write_bytes(data)
        self.files[name] = p

    def record(self):
        return {n.lower(): {"name": n, "size": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                for n, p in self.files.items()}

    def write_staging(self):
        (self.pack / "staging.json").write_text(json.dumps(self.staging), encoding="utf-8")

    def listing(self):
        return [(p, n) for n, p in sorted(self.files.items())]

    def refused(self, says):
        with self.assertRaises(SystemExit) as e:
            stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertIn(says, str(e.exception))

    def test_leaves_out_streams_and_adds_the_pack_and_its_marker(self):
        files, sizes = stage.slim(self.listing(), self.pack, "Steam build 1")
        names = sorted(n for _, n in files)
        # The stream file's letter case differs from the texture's reference: it's left out all the same.
        self.assertEqual(names, ["level0", subst.REQUIRED_NAME, "radical-textures/manifest.bin",
                                 "radical-textures/textures.bin", "sharedassets0.assets", "sharedassets20.resource"])
        marker = dict((n, f) for f, n in files)[subst.REQUIRED_NAME]
        self.assertEqual(marker.read_text(encoding="ascii").strip(), self.digest)
        self.assertEqual(sizes["left_out"], 8000)

    def test_serialized_files_go_with_their_inline_texels_cut(self):
        files, sizes = stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertEqual(dict((n, f) for f, n in files)["level0"], self.cut.resolve())
        self.assertEqual(sizes["stripped"], (200 - 30) + (400 - 100))
        # The stream file whose video tail the builder cut goes as its copy.
        self.assertEqual(dict((n, f) for f, n in files)["sharedassets20.resource"], self.trimmed.resolve())

    def test_refuses_a_cut_copy_that_isnt_the_builders(self):
        self.cut.write_bytes(b"cut" * 9 + b"cuT")
        self.refused("isn't the copy")
        self.cut.unlink()
        self.refused("isn't the copy")

    def test_refuses_a_cut_of_another_file(self):
        self.staging["stripped"][0]["sha256"] = "0" * 64
        self.write_staging()
        self.refused("another file")

    def test_refuses_a_cut_of_a_file_the_data_hasnt(self):
        self.staging["stripped"].append(dict(self.staging["stripped"][0], name="level9"))
        self.write_staging()
        self.refused("none of")

    def test_refuses_another_build(self):
        with self.assertRaises(SystemExit) as e:
            stage.slim(self.listing(), self.pack, "Steam build 2")
        self.assertIn("build the pack again", str(e.exception))

    def test_refuses_a_changed_stream_file(self):
        # Same size, other bytes: the textures the pack stands in for may be other pictures.
        self.put("SharedAssets0.assets.resS", b"\0" * 5000)
        self.refused("changed since")

    def test_refuses_a_changed_serialized_file(self):
        self.put("level0", b"x" * 200)
        self.refused("changed since")

    def test_refuses_a_file_the_builder_didnt_see(self):
        # A file it never scanned may reference a stream file it leaves out.
        self.put("level1", b"new")
        self.refused("aren't the ones")

    def test_refuses_a_missing_file(self):
        del self.files["level0"]
        self.refused("aren't the ones")

    def test_refuses_a_damaged_pack(self):
        container = self.pack / "textures.bin"
        b = bytearray(container.read_bytes())
        b[0] ^= 1
        container.write_bytes(bytes(b))
        self.refused("isn't usable")

    def test_refuses_staging_of_another_pack(self):
        self.staging["manifest_sha256"] = "0" * 64
        self.write_staging()
        self.refused("another pack")
        self.staging["manifest_sha256"] = self.digest
        self.write_staging()
        (self.pack / subst.REQUIRED_NAME).write_text("0" * 64, encoding="ascii")
        self.refused("another pack")



class Banks(unittest.TestCase):
    """stage_data.unplayed_banks: the FMOD banks no clip of the events table names stay out of slim data."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.files = []
        for name in ("StreamingAssets/Master.bank", "StreamingAssets/Master.strings.bank",
                     "StreamingAssets/Queen&King.bank", "StreamingAssets/Licenses/Silver", "level0"):
            f = root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x" * 10)
            self.files.append((f, name))
        self.events = root / "events.json"

    def tearDown(self):
        self.tmp.cleanup()

    def table(self, *banks):
        self.events.write_text(json.dumps({"clips": [{"bankFile": b} for b in banks]}), encoding="utf-8")

    def test_banks_no_clip_names_stay_out(self):
        self.table("Master.bank")
        out, left_out = stage.unplayed_banks(self.files, self.events)
        self.assertEqual([n for _, n in out], ["StreamingAssets/Master.bank", "StreamingAssets/Licenses/Silver", "level0"])
        self.assertEqual(left_out, 20)

    def test_a_clip_without_bankfile_plays_from_its_bank(self):
        # FmodRuntime.Clip opens bankFile, else bank + ".bank": a clip naming only its bank keeps that bank in.
        self.events.write_text(json.dumps({"clips": [{"bank": "Master", "bankFile": "Master.bank"},
                                                     {"bank": "Queen&King", "bankFile": ""}]}), encoding="utf-8")
        out, left_out = stage.unplayed_banks(self.files, self.events)
        self.assertEqual([n for _, n in out], ["StreamingAssets/Master.bank", "StreamingAssets/Queen&King.bank",
                                               "StreamingAssets/Licenses/Silver", "level0"])
        self.assertEqual(left_out, 10)

    def test_refuses_a_table_whose_banks_the_data_hasnt(self):
        self.table("Master.bank", "Beast.bank")
        with self.assertRaises(SystemExit):
            stage.unplayed_banks(self.files, self.events)
        self.table()
        with self.assertRaises(SystemExit):
            stage.unplayed_banks(self.files, self.events)


if __name__ == "__main__":
    unittest.main()
