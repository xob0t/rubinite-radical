"""tools/textures (rules.py's decisions, strip_inline.py's cut) and scripts/vita/stage_data.py's slim data: what the
stager leaves out and puts in, and what it refuses. Nothing here reads the game: a pack is written with Radical's
tools/texture-subst/subst.py in a scratch folder."""

import hashlib
import importlib.util
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "textures"))
import rules  # noqa: E402
import strip_inline  # noqa: E402

_spec = importlib.util.spec_from_file_location("rubinite_stage_data_tex", REPO / "scripts" / "vita" / "stage_data.py")
stage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stage)
subst = stage.subst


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

    def test_smooth_images_go_small_and_uncompressed(self):
        y, x = np.mgrid[0:512, 0:512]
        grad = np.dstack([x // 2, y // 2, np.full_like(x, 128), np.full_like(x, 255)]).astype(np.uint8)
        fmt, w, h, mips, why = rules.decide("light_fade", 512, 512, 4, 1, 1, rgba_at=lambda w, h: rules.resample(grad, w, h),
                                            source=grad)
        self.assertEqual(fmt, "RGBA8")
        self.assertTrue(why.startswith("smooth/"))
        self.assertLessEqual(w, 128)


def texture_object(prefix, image):
    """Raw bytes of an inline Texture2D as format 22 has them: the fields before, the image data, an empty stream."""
    pad = (-len(image)) % 4
    return prefix + struct.pack("<i", len(image)) + image + b"\0" * pad + b"\0" * 16


class StripInline(unittest.TestCase):
    def test_cut_keeps_everything_but_the_image(self):
        raw = texture_object(b"HEAD" * 3, b"\x01\x02\x03\x04\x05")
        self.assertEqual(strip_inline._cut(raw, b"\x01\x02\x03\x04\x05"), b"HEAD" * 3 + b"\0\0\0\0" + b"\0" * 16)

    def test_cut_refuses_what_isnt_the_layout(self):
        image = b"\x07" * 8
        raw = texture_object(b"HEAD", image)
        self.assertIsNone(strip_inline._cut(raw, b"\x08" * 8))  # not its bytes
        self.assertIsNone(strip_inline._cut(raw[:-1] + b"\x01", image))  # a stream after it
        self.assertIsNone(strip_inline._cut(raw, b""))  # nothing to cut


class Slim(unittest.TestCase):
    """stage_data.slim on a scratch data folder and a pack of one streamed and one inline texture."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "Rubinite_Data"
        self.data.mkdir()
        self.files = {}
        for name, size in (("sharedassets0.assets", 1000), ("sharedassets0.assets.resS", 5000),
                           ("resources.resource", 3000), ("level0", 200)):
            p = self.data / name
            p.write_bytes(bytes([len(name)]) * size)
            self.files[name] = p
        self.pack = root / "pack"
        w = subst.Writer("Steam build 1", lz4=False)
        texels = subst.encode(np.zeros((4, 4, 4), np.uint8), subst.RGBA8)
        streamed = subst.AssetInfo("a", 4, 4, 4, 1, 64, subst.STREAM, "sharedassets0.assets.resS", 0, 5000)
        inline = subst.AssetInfo("b", 4, 4, 4, 1, 64, subst.INLINE, None, 0, 64)
        w.add("sharedassets0.assets", 1, streamed, subst.RGBA8, 4, 4, 1, texels)
        w.add("sharedassets0.assets", 2, inline, subst.RGBA8, 4, 4, 1, texels)
        manifest = w.write(self.pack)
        (self.pack / "stripped").mkdir()
        cut = b"cut" * 100
        (self.pack / "stripped" / "sharedassets0.assets").write_bytes(cut)
        src = self.files["sharedassets0.assets"].read_bytes()
        self.staging = {"build": "Steam build 1",
                        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
                        "streams": ["sharedassets0.assets.resS"], "video": ["resources.resource"],
                        "stripped": [{"name": "sharedassets0.assets", "size": len(src),
                                      "sha256": hashlib.sha256(src).hexdigest(), "stripped_size": len(cut),
                                      "stripped_sha256": hashlib.sha256(cut).hexdigest()}]}
        self.write_staging()

    def tearDown(self):
        self.tmp.cleanup()

    def write_staging(self):
        (self.pack / "staging.json").write_text(json.dumps(self.staging), encoding="utf-8")

    def listing(self):
        return [(p, n) for n, p in sorted(self.files.items())]

    def test_leaves_out_streams_cuts_inline_and_adds_the_pack(self):
        files, sizes = stage.slim(self.listing(), self.pack, "Steam build 1")
        names = sorted(n for _, n in files)
        self.assertEqual(names, ["level0", "radical-textures/manifest.bin", "radical-textures/textures.bin",
                                 "sharedassets0.assets"])
        copy = dict((n, f) for f, n in files)["sharedassets0.assets"]
        self.assertEqual(copy.read_bytes(), b"cut" * 100)
        self.assertEqual(sizes["left_out"], 8000)
        self.assertEqual(sizes["stripped"], 1000 - 300)

    def test_refuses_another_build(self):
        with self.assertRaises(SystemExit) as e:
            stage.slim(self.listing(), self.pack, "Steam build 2")
        self.assertIn("build the pack again", str(e.exception))

    def test_refuses_a_changed_game_file(self):
        self.files["sharedassets0.assets"].write_bytes(b"x" * 1000)
        with self.assertRaises(SystemExit) as e:
            stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertIn("isn't the file", str(e.exception))

    def test_refuses_a_damaged_pack(self):
        container = self.pack / "textures.bin"
        b = bytearray(container.read_bytes())
        b[0] ^= 1
        container.write_bytes(bytes(b))
        with self.assertRaises(SystemExit) as e:
            stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertIn("isn't usable", str(e.exception))

    def test_refuses_staging_of_another_pack(self):
        self.staging["manifest_sha256"] = "0" * 64
        self.write_staging()
        with self.assertRaises(SystemExit):
            stage.slim(self.listing(), self.pack, "Steam build 1")


if __name__ == "__main__":
    unittest.main()
