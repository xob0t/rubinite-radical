"""The browser builder's Python side (docs/web-builder.md): tools/textures/texture_codecs.py against the native modules
it stands in for, and web/builder.py's build identity check. The codec checks against the game's own crunched
textures run only where the install and texture2ddecoder are; everything else reads no game data."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "textures"))
sys.path.insert(0, str(REPO / "web"))
import texture_codecs  # noqa: E402

try:
    import etcpak
except ImportError:  # pragma: no cover
    etcpak = None
try:
    import texture2ddecoder
except ImportError:  # pragma: no cover
    texture2ddecoder = None

GAME = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Rubinite")


def images():
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 256, (64, 64, 4), dtype=np.uint8)
    grad = np.zeros((128, 64, 4), np.uint8)
    grad[..., 0] = np.arange(64)[None, :] * 4
    grad[..., 1] = np.arange(128)[:, None] * 2
    grad[..., 2] = 90
    grad[..., 3] = np.arange(64)[None, :] * 4
    solid = np.full((32, 32, 4), 200, np.uint8)
    solid[0, 0, 0] = 203  # the same at 5:6:5: still a solid block
    solid[8:12, 8:12] = (10, 250, 30, 0)
    binary = noise.copy()
    binary[..., 3] = np.where(rng.random((64, 64)) < 0.3, 0, 255)
    return [noise, grad, solid, binary]


class EtcpakStandIn(unittest.TestCase):
    @unittest.skipUnless(etcpak, "etcpak not installed")
    def test_bc1_bc3_byte_for_byte(self):
        for a in images():
            h, w = a.shape[:2]
            b = a.tobytes()
            self.assertEqual(texture_codecs.compress_bc1(b, w, h), etcpak.compress_bc1(b, w, h))
            self.assertEqual(texture_codecs.compress_bc3(b, w, h), etcpak.compress_bc3(b, w, h))

    def test_sizes_and_refusals(self):
        a = images()[0]
        self.assertEqual(len(texture_codecs.compress_bc1(a.tobytes(), 64, 64)), 64 * 64 // 2)
        self.assertEqual(len(texture_codecs.compress_bc3(a.tobytes(), 64, 64)), 64 * 64)
        with self.assertRaises(ValueError):
            texture_codecs.compress_bc1(b"\0" * 4 * 6 * 4, 6, 4)

    def test_solid_block(self):
        a = np.full((4, 4, 4), (255, 0, 0, 255), np.uint8)
        words = np.frombuffer(texture_codecs.compress_bc1(a.tobytes(), 4, 4), "<u4")
        self.assertEqual(int(words[0]), 0xF800 << 16)  # color0 0, color1 red
        self.assertEqual(int(words[1]), 0x55555555)  # every texel color1


class CrunchStandIn(unittest.TestCase):
    def test_refuses_what_isnt_crunch(self):
        with self.assertRaises(texture_codecs.CrunchError):
            texture_codecs.unpack_unity_crunch(b"\0" * 100)
        blob = bytearray(100)
        blob[0:2] = b"Hx"
        with self.assertRaises(texture_codecs.CrunchError):
            texture_codecs.unpack_unity_crunch(bytes(blob))

    @unittest.skipUnless(texture2ddecoder and (GAME / "Rubinite_Data" / "resources.assets").is_file(),
                         "needs the game install and texture2ddecoder")
    def test_game_crunched_textures_match_texture2ddecoder(self):
        import UnityPy

        env = UnityPy.load(str(GAME / "Rubinite_Data" / "resources.assets"))
        n = 0
        for o in env.objects:
            if o.type.name != "Texture2D":
                continue
            t = o.read()
            if int(t.m_TextureFormat) not in (28, 29) or (t.m_StreamData and t.m_StreamData.size):
                continue
            raw = bytes(t.image_data)
            self.assertEqual(texture_codecs.unpack_unity_crunch(raw), texture2ddecoder.unpack_unity_crunch(raw), t.m_Name)
            n += 1
        self.assertGreater(n, 0)


class Install(unittest.TestCase):
    def test_install_names_the_stand_ins(self):
        saved = {k: sys.modules.pop(k, None) for k in ("etcpak", "texture2ddecoder", "astc_encoder", "fmod_toolkit")}
        try:
            put = texture_codecs.install()
            self.assertEqual(sorted(put), ["astc_encoder", "etcpak", "fmod_toolkit", "texture2ddecoder"])
            self.assertIs(sys.modules["etcpak"].compress_bc1, texture_codecs.compress_bc1)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


class Inspect(unittest.TestCase):
    def setUp(self):
        import builder

        self.builder = builder
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Rubinite_Data" / "Managed").mkdir(parents=True)
        files = {"Rubinite.exe": b"exe", "Rubinite_Data/globalgamemanagers": b"ggm",
                 "Rubinite_Data/Managed/Assembly-CSharp.dll": b"asm"}
        for rel, data in files.items():
            (self.root / rel).write_bytes(data)
        sha = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
        self.pack = self.root / "game-pack.json"
        self.pack.write_text(json.dumps({"game": {"binary": "Rubinite.exe", "builds": [{
            "name": "Steam build 1", "binary": sha["Rubinite.exe"],
            "files": {k: v for k, v in sha.items() if k != "Rubinite.exe"}}]}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_pinned_build(self):
        self.assertEqual(self.builder.inspect(self.root, self.pack), {"ok": True, "build": "Steam build 1"})

    def test_a_steam_update_is_explained(self):
        (self.root / "Rubinite_Data" / "Managed" / "Assembly-CSharp.dll").write_bytes(b"updated")
        v = self.builder.inspect(self.root, self.pack)
        self.assertFalse(v["ok"])
        self.assertIn("Assembly-CSharp.dll differs", v["error"])
        self.assertIn("Steam updates the game", v["error"])

    def test_a_plan_for_another_build(self):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"build": "Steam build 2"}), encoding="utf-8")
        v = self.builder.inspect(self.root, self.pack, plan)
        self.assertFalse(v["ok"])
        self.assertIn("Steam build 2", v["error"])


if __name__ == "__main__":
    unittest.main()
