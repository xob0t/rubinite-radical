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


class Rules(unittest.TestCase):
    def test_luts_are_stored_exactly(self):
        self.assertEqual(rules.decide("amp_light_red", 1024, 32, 3, 1, 0), ("RGBA8", 1024, 32, 1, "lut"))
        self.assertEqual(rules.decide("Lut16", 256, 16, 4, 1, 1)[0], "RGBA8")

    def test_the_8192_font_atlas_fits(self):
        fmt, w, h, mips, why = rules.decide("Cubic_11_1 Atlas", 8192, 8192, rules.TF_ALPHA8, 1, 1)
        self.assertEqual((fmt, w, h, mips), ("A8", 2048, 2048, 1))
        self.assertEqual(rules.decide("SILVER SDF Atlas", 4096, 4096, rules.TF_ALPHA8, 1, 1)[1:3], (1024, 1024))

    def test_big_colour_textures_are_capped_and_dxt_at_powers_of_two(self):
        opaque = np.full((64, 64, 4), 255, np.uint8)
        fmt, w, h, mips, why = rules.decide("bg", 3000, 1500, 4, 1, 1, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 1024, 512, "cap"))
        binary = opaque.copy()
        binary[:8, :, 3] = 0
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 0, source=binary)[:3], ("DXT1A", 128, 64))
        soft = opaque.copy()
        soft[..., 3] = 128
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 0, source=soft)[0], "DXT5")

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
        tex = lambda w=4, h=4, readable=False: SimpleNamespace(m_Width=w, m_Height=h, m_IsReadable=readable)  # noqa: E731
        self.assertTrue(build_pack.substitutable(tex()))
        self.assertFalse(build_pack.substitutable(tex(readable=True)))
        self.assertFalse(build_pack.substitutable(tex(0, 0)))


class Slim(unittest.TestCase):
    """stage_data.slim on a scratch data folder and a pack of one streamed texture."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "Rubinite_Data"
        self.data.mkdir()
        self.files = {}
        for name, size in (("sharedassets0.assets", 1000), ("SharedAssets0.assets.resS", 5000),
                           ("resources.resource", 3000), ("level0", 200)):
            self.put(name, bytes([len(name)]) * size)
        self.pack = root / "pack"
        w = subst.Writer("Steam build 1", lz4=False)
        texels = subst.encode(np.zeros((4, 4, 4), np.uint8), subst.RGBA8)
        streamed = subst.AssetInfo("a", 4, 4, 4, 1, 64, subst.STREAM, "sharedassets0.assets.resS", 0, 5000, b"\1" * 32)
        w.add("sharedassets0.assets", 1, streamed, subst.RGBA8, 4, 4, 1, texels)
        manifest = w.write(self.pack)
        self.digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        (self.pack / subst.REQUIRED_NAME).write_text(self.digest + "\n", encoding="ascii")
        self.staging = {"build": "Steam build 1", "manifest_sha256": self.digest,
                        "streams": ["sharedassets0.assets.ress"], "video": ["resources.resource"],
                        "files": self.record()}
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
                                 "radical-textures/textures.bin", "sharedassets0.assets"])
        marker = dict((n, f) for f, n in files)[subst.REQUIRED_NAME]
        self.assertEqual(marker.read_text(encoding="ascii").strip(), self.digest)
        self.assertEqual(sizes["left_out"], 8000)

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


if __name__ == "__main__":
    unittest.main()
