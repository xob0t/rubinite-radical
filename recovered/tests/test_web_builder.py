"""The browser builder's Python side (docs/web-builder.md): tools/textures/texture_codecs.py against the native modules
it stands in for, and web/builder.py's build identity check. The codec checks against the game's own crunched
textures run only where the install and texture2ddecoder are; everything else reads no game data."""

import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "textures"))
sys.path.insert(0, str(REPO / "web"))
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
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

    def test_browser_dxt_matches_reference(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        import subst

        # Cover solid, 5:6:5-solid, gradient, random, all-clear, opaque, binary-alpha at 127/128,
        # tied-luminance endpoints, and non-square dimensions (both 128x256 and 12x20).
        rng = np.random.default_rng(27284952)
        pixels = rng.integers(0, 256, (128, 256, 4), dtype=np.uint8)
        pixels[:4, :, 3] = 0
        pixels[4:8, :, 3] = 255
        pixels[8:12, :, :] = (211, 174, 38, 127)
        pixels[12:16, :, :3] &= np.uint8(3)  # 5:6:5-solid
        pixels[16:20, :, :3] = (128, 64, 32)
        pixels[16:20, ::2, 3] = 128
        pixels[16:20, 1::2, 3] = 127
        pixels[20:24, :, 3] = 120
        pixels[24:32, :, 0] = np.arange(256, dtype=np.uint8)[None, :]
        pixels[24:32, :, 1] = np.arange(8, dtype=np.uint8)[:, None] * 32
        pixels[24:32, :, 2] = 90
        pixels[24:32, :, 3] = np.arange(256, dtype=np.uint8)[None, :]

        small = rng.integers(0, 256, (12, 20, 4), dtype=np.uint8)
        small[:4, :4, 3] = 0
        small[4:8, :, 3] = 255

        for arr in (pixels, small):
            h, w = arr.shape[:2]

            def bc1(a):
                return texture_codecs.compress_bc1(a.tobytes(), a.shape[1], a.shape[0])

            expected = (bc1(arr) + subst.bc1a_encode(arr, bc1)
                        + texture_codecs.compress_bc3(arr.tobytes(), w, h))
            if etcpak is not None:
                self.assertEqual(bc1(arr), etcpak.compress_bc1(arr.tobytes(), w, h))
                self.assertEqual(texture_codecs.compress_bc3(arr.tobytes(), w, h),
                                 etcpak.compress_bc3(arr.tobytes(), w, h))
            script = f"""
import {{ encodeBlocks }} from {json.dumps((_stage_web().locate.radical(needs=("web_site",), exe=False) / "tools/web-builder/dxt.js").as_uri())};
import {{ readFileSync }} from 'node:fs';
const input = readFileSync(0);
for (const fmt of ['DXT1', 'DXT1A', 'DXT5']) {{
  const size = {h} * {w} / (fmt === 'DXT5' ? 1 : 2);
  const dst = new Uint8Array(size + 16).subarray(8, size + 8);
  encodeBlocks(input, {w}, {h}, fmt, dst);
  process.stdout.write(dst);
}}
"""
            r = subprocess.run([node, "--input-type=module", "-e", script], input=arr.tobytes(),
                               capture_output=True, check=True)
            self.assertEqual(hashlib.sha256(r.stdout).hexdigest(), hashlib.sha256(expected).hexdigest(),
                             f"mismatch for {w}x{h}")

    @staticmethod
    def strided_inputs():
        base = np.random.default_rng(4242).integers(0, 256, (16, 24, 4), dtype=np.uint8)
        return [
            ("reversed", base[::-1], 24, 16),
            ("transposed", base.transpose(1, 0, 2), 16, 24),
            ("reversed-memoryview", memoryview(base[::-1]), 24, 16),
        ]

    def test_strided_non_contiguous_inputs_match_reference(self):
        for label, inp, w, h in self.strided_inputs():
            for compress in (texture_codecs.compress_bc1, texture_codecs.compress_bc3):
                with self.subTest(view=label, codec=compress.__name__):
                    self.assertEqual(compress(inp, w, h), compress(inp.tobytes(), w, h))

    def test_browser_dxt_matches_strided_inputs(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        from unittest.mock import patch

        class _NodeDxt:
            @staticmethod
            def encode(src_mv, w, h, fmt, dst_mv):
                assert src_mv.c_contiguous and src_mv.format == "B" and src_mv.ndim == 1
                script = f"""
import {{ encodeBlocks }} from {json.dumps((_stage_web().locate.radical(needs=("web_site",), exe=False) / "tools/web-builder/dxt.js").as_uri())};
import {{ readFileSync }} from 'node:fs';
const input = readFileSync(0);
const dst = new Uint8Array({dst_mv.nbytes});
encodeBlocks(input, {w}, {h}, {json.dumps(fmt)}, dst);
process.stdout.write(dst);
"""
                r = subprocess.run([node, "--input-type=module", "-e", script], input=src_mv.tobytes(),
                                   capture_output=True, check=True)
                dst_mv[:] = r.stdout

        for label, inp, w, h in self.strided_inputs():
            for compress in (texture_codecs.compress_bc1, texture_codecs.compress_bc3):
                expected = compress(inp.tobytes(), w, h)
                with self.subTest(view=label, codec=compress.__name__):
                    with patch.object(texture_codecs, "rubinite_dxt", wraps=_NodeDxt) as dxt:
                        self.assertEqual(compress(inp, w, h), expected)
                        dxt.encode.assert_called_once()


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
        (self.root / "Rubinite_Data" / "Resources").mkdir(parents=True)
        (self.root / "Rubinite_Data" / "StreamingAssets").mkdir(parents=True)
        files = {"Rubinite.exe": b"exe", "Rubinite_Data/globalgamemanagers": b"ggm",
                 "Rubinite_Data/Managed/Assembly-CSharp.dll": b"asm"}
        for rel, data in files.items():
            (self.root / rel).write_bytes(data)
        for rel, data in (
            ("Rubinite_Data/globalgamemanagers.assets", b"ggma"),
            ("Rubinite_Data/resources.assets", b"res"),
            ("Rubinite_Data/Resources/unity_builtin_extra", b"ube"),
            ("Rubinite_Data/Resources/unity default resources", b"udr"),
            ("Rubinite_Data/StreamingAssets/Master.bank", b"bank"),
            ("Rubinite_Data/level0", b"lvl0"),
            ("Rubinite_Data/level1", b"lvl1"),
        ):
            (self.root / rel).write_bytes(data)
        sha = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
        self.pack = self.root / "game-pack.json"
        self.pack.write_text(json.dumps({"game": {"binary": "Rubinite.exe", "builds": [{
            "name": "Steam build 1", "binary": sha["Rubinite.exe"],
            "files": {k: v for k, v in sha.items() if k != "Rubinite.exe"}}]}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, build="Steam build 1"):
        return build

    def test_the_pinned_build(self):
        from unittest.mock import patch

        (self.root / "Rubinite_Data" / "sharedassets0.assets").write_bytes(b"sa0")

        def fake_exts(p: Path):
            return ["sharedassets0.assets"] if p.name == "level0" else []

        with patch.object(self.builder, "_read_build_settings_scene_count", return_value=2), \
                patch.object(self.builder, "_read_serialized_externals", side_effect=fake_exts):
            self.assertEqual(self.builder.inspect(self.root, self.pack, self.plan()), {"ok": True, "build": "Steam build 1"})
            # Missing scene declared by BuildSettings must be refused before compilation.
            (self.root / "Rubinite_Data" / "level0").unlink()
            bad_scene = self.builder.inspect(self.root, self.pack, self.plan())
            self.assertFalse(bad_scene["ok"])
            self.assertIn("level0", bad_scene["error"])
            (self.root / "Rubinite_Data" / "level0").write_bytes(b"lvl0")
            # Missing serialized external dependency (e.g. sharedassets0.assets) must be refused.
            (self.root / "Rubinite_Data" / "sharedassets0.assets").unlink()
            bad_sa = self.builder.inspect(self.root, self.pack, self.plan())
            self.assertFalse(bad_sa["ok"])
            self.assertIn("sharedassets0.assets", bad_sa["error"])
            (self.root / "Rubinite_Data" / "sharedassets0.assets").write_bytes(b"sa0")
            # Missing Master.bank must be refused.
            (self.root / "Rubinite_Data" / "StreamingAssets" / "Master.bank").unlink()
            bad_bank = self.builder.inspect(self.root, self.pack, self.plan())
            self.assertFalse(bad_bank["ok"])
            self.assertIn("Master.bank", bad_bank["error"])
            (self.root / "Rubinite_Data" / "StreamingAssets" / "Master.bank").write_bytes(b"bank")

        # Unparseable globalgamemanagers (no BuildSettings) must fail closed.
        bad_ggm = self.builder.inspect(self.root, self.pack, self.plan())
        self.assertFalse(bad_ggm["ok"])
        self.assertIn("globalgamemanagers", bad_ggm["error"])

    def test_a_steam_update_is_explained(self):
        (self.root / "Rubinite_Data" / "Managed" / "Assembly-CSharp.dll").write_bytes(b"updated")
        v = self.builder.inspect(self.root, self.pack, self.plan())
        self.assertFalse(v["ok"])
        self.assertIn("Assembly-CSharp.dll differs", v["error"])
        self.assertIn("one Steam build", v["error"])
        self.assertIn("install it", v["error"])
        self.assertIn("wait for the site to catch up", v["error"])

    def test_only_the_sites_build(self):
        # Another build the pack pins (an older one) isn't accepted: the site supports its own build alone.
        gp = json.loads(self.pack.read_text(encoding="utf-8"))
        newer = dict(gp["game"]["builds"][0], name="Steam build 2", binary="0" * 64)
        gp["game"]["builds"].append(newer)
        self.pack.write_text(json.dumps(gp), encoding="utf-8")
        v = self.builder.inspect(self.root, self.pack, self.plan("Steam build 2"))
        self.assertFalse(v["ok"])
        self.assertIn("Steam build 2", v["error"])
        self.assertIn("Rubinite.exe differs", v["error"])

    def test_a_plan_for_another_build(self):
        v = self.builder.inspect(self.root, self.pack, self.plan("Steam build 9"))
        self.assertFalse(v["ok"])
        self.assertIn("Steam build 9", v["error"])


def _stage_web():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_stage_web", REPO / "scripts" / "vita" / "stage_web.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Response:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class StoreImagesAtDeploy(unittest.TestCase):
    """stage_web.py's store-image check: the pins in recovered/livearea.json are the deploy's check (synthetic images,
    no network)."""

    @classmethod
    def setUpClass(cls):
        cls.stage_web = _stage_web()

    def setUp(self):
        import io

        from PIL import Image

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        cfg = json.loads((REPO / "recovered" / "livearea.json").read_text(encoding="utf-8"))
        self.images = {}
        self.remote = {}
        for i, (name, (remote, _sha)) in enumerate(sorted(cfg["sources"].items())):
            buf = io.BytesIO()
            Image.new("RGB", (8, 8), (40 * i, 90, 200)).save(buf, format="PNG")
            self.images[name] = buf.getvalue()
            self.remote[remote] = buf.getvalue()
            cfg["sources"][name] = [remote, hashlib.sha256(buf.getvalue()).hexdigest()]
        self.cfg = self.root / "livearea.json"
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def folder(self, images):
        d = self.root / "art"
        d.mkdir(exist_ok=True)
        for name, data in images.items():
            (d / name).write_bytes(data)
        return d

    def opener(self, serve):
        def open_(req, timeout=20):
            data = serve(req.full_url)
            if data is None:
                raise OSError("HTTP 404")
            return _Response(data)
        return open_

    def test_match(self):
        self.assertEqual(self.stage_web.store_images(self.cfg, from_dir=self.folder(self.images)), self.images)
        got = self.stage_web.store_images(self.cfg, cache_dir=self.root / "dl", log=None,
                                          opener=self.opener(lambda url: self.remote[url.rsplit("/", 1)[1]]))
        self.assertEqual(got, self.images)

    def test_mismatch_fails_the_deploy(self):
        name = sorted(self.images)[0]
        changed = dict(self.images, **{name: self.images[name] + b"valve"})
        with self.assertRaises(self.stage_web.StoreImagesChanged) as cm:
            self.stage_web.store_images(self.cfg, from_dir=self.folder(changed))
        self.assertIn("STORE IMAGE CHANGED", str(cm.exception))
        self.assertIn(hashlib.sha256(changed[name]).hexdigest(), str(cm.exception))
        self.assertIn("recovered/livearea.json", str(cm.exception))
        self.assertNotEqual(cm.exception.code, 0)

        # From Steam's CDN: every CDN serves the changed image.
        remote = next(r for r, d in self.remote.items() if d == self.images[name])
        serve = lambda url: (self.remote[remote] + b"valve" if url.endswith("/" + remote)
                             else self.remote[url.rsplit("/", 1)[1]])
        with self.assertRaises(self.stage_web.StoreImagesChanged) as cm:
            self.stage_web.store_images(self.cfg, cache_dir=self.root / "dl", log=None, opener=self.opener(serve))
        self.assertIn("STORE IMAGE CHANGED", str(cm.exception))
        self.assertIn(remote, str(cm.exception))
        self.assertIn("unchanged", str(cm.exception))

    def test_missing_fails_the_deploy(self):
        name = sorted(self.images)[-1]
        with self.assertRaises(self.stage_web.StoreImagesChanged) as cm:
            self.stage_web.store_images(self.cfg, from_dir=self.folder({k: v for k, v in self.images.items()
                                                                         if k != name}))
        self.assertIn("STORE IMAGE MISSING", str(cm.exception))
        self.assertIn(name, str(cm.exception))

        remote = next(r for r, d in self.remote.items() if d == self.images[name])
        serve = lambda url: None if url.endswith("/" + remote) else self.remote[url.rsplit("/", 1)[1]]
        with self.assertRaises(self.stage_web.StoreImagesChanged) as cm:
            self.stage_web.store_images(self.cfg, cache_dir=self.root / "dl", log=None, opener=self.opener(serve))
        self.assertIn("STORE IMAGE MISSING", str(cm.exception))
        self.assertIn("HTTP 404", str(cm.exception))

    def test_a_cached_download_is_not_trusted(self):
        # Each staging downloads afresh: a copy left from an earlier staging doesn't hide a change on Steam's side.
        dl = self.root / "dl"
        self.stage_web.store_images(self.cfg, cache_dir=dl, log=None,
                                    opener=self.opener(lambda url: self.remote[url.rsplit("/", 1)[1]]))
        with self.assertRaises(self.stage_web.StoreImagesChanged):
            self.stage_web.store_images(self.cfg, cache_dir=dl, log=None, opener=self.opener(lambda url: b"valve"))


class LiveAreaFromTheSite(unittest.TestCase):
    """builder.make_livearea: the page's LiveArea art comes only from the site's store/ copies, checked against the
    pins (synthetic images, no network)."""

    def setUp(self):
        import io

        from PIL import Image, ImageDraw

        sys.path.insert(0, str(REPO / "scripts"))
        sys.path.insert(0, str(REPO / "tools"))
        import locate

        locate.radical_tools("web-builder", exe=False, needs=("web_builder",))
        import builder

        self.builder = builder
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "base"
        (self.base / "store").mkdir(parents=True)
        cfg = json.loads((REPO / "recovered" / "livearea.json").read_text(encoding="utf-8"))
        sizes = {"capsule.jpg": (616, 353), "library.jpg": (600, 900), "hero.jpg": (1920, 620), "logo_2x.png": (1280, 720)}
        for name, (remote, _sha) in cfg["sources"].items():
            mode = "RGBA" if name.endswith(".png") else "RGB"
            im = Image.new(mode, sizes[name], (0, 0, 0, 0) if mode == "RGBA" else (30, 60, 90))
            ImageDraw.Draw(im).ellipse([40, 40, sizes[name][0] - 40, sizes[name][1] - 40], fill=(235, 130, 165, 255))
            buf = io.BytesIO()
            im.save(buf, format="PNG" if mode == "RGBA" else "JPEG")
            (self.base / "store" / name).write_bytes(buf.getvalue())
            cfg["sources"][name] = [remote, hashlib.sha256(buf.getvalue()).hexdigest()]
        (self.base / "livearea.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_made_from_the_sites_copies(self):
        entries = self.builder.make_livearea(self.base, self.out, log=lambda *_: None)
        names = sorted(e[0] for e in entries)
        self.assertIn("sce_sys/icon0.png", names)
        self.assertIn("sce_sys/livearea/contents/bg0.png", names)
        for _, kind, path in entries:
            self.assertEqual(kind, "out")
            self.assertTrue(Path(path).is_file())

    def test_a_changed_copy_is_refused(self):
        (self.base / "store" / "hero.jpg").write_bytes((self.base / "store" / "hero.jpg").read_bytes() + b"x")
        with self.assertRaises(self.builder.Refused) as cm:
            self.builder.make_livearea(self.base, self.out, log=lambda *_: None)
        self.assertIn("store/hero.jpg", str(cm.exception))

    def test_a_missing_copy_is_refused(self):
        (self.base / "store" / "logo_2x.png").unlink()
        with self.assertRaises(self.builder.Refused) as cm:
            self.builder.make_livearea(self.base, self.out, log=lambda *_: None)
        self.assertIn("store/logo_2x.png", str(cm.exception))


class TrophiesInWebBuilder(unittest.TestCase):
    """stage_web.py's trophy staging + builder.make_trophies (synthetic metadata/icons, no network)."""

    def setUp(self):
        import io
        from PIL import Image

        self.stage_web = _stage_web()
        sys.path.insert(0, str(REPO / "scripts"))
        sys.path.insert(0, str(REPO / "tools"))
        import locate

        locate.radical_tools("web-builder", exe=False, needs=("web_builder",))
        import builder
        import trp

        self.builder = builder
        self.trp = trp
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = self.root / "base"
        (self.base / "store").mkdir(parents=True)
        buf = io.BytesIO()
        Image.new("RGB", (616, 353), (45, 20, 40)).save(buf, format="JPEG")
        (self.base / "store" / "capsule.jpg").write_bytes(buf.getvalue())
        self.out = self.root / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage_web_lists_trophy_modules(self):
        self.assertEqual(self.stage_web.PORT_PY.get("rubinite_trophies.py"), "tools/rubinite_trophies.py")
        self.assertEqual(self.stage_web.RADICAL_PY.get("trp.py"), "tools/web-builder/trp.py")

    def test_stage_and_build_trophies_offline_fallback(self):
        meta_bytes, zip_bytes = self.stage_web.trophy_assets(
            self.root / "staged-trophies",
            cache_dir=self.root / "empty-cache",
            offline=True,
            log=None,
        )
        (self.base / "trophies.json").write_bytes(meta_bytes)
        (self.base / "trophy_icons.zip").write_bytes(zip_bytes)

        entries = self.builder.make_trophies(self.base, self.out, log=None)
        self.assertEqual(len(entries), 1)
        vpk_path, kind, disk_path = entries[0]
        self.assertEqual(vpk_path, "sce_sys/trophy/RUBI00001_00/TROPHY.TRP")
        self.assertEqual(kind, "out")
        trp_bytes = Path(disk_path).read_bytes()
        unpacked = self.trp.verify_trp_comm_id(trp_bytes, "RUBI00001_00")
        self.assertIn("TROPCONF.SFM", unpacked)
        self.assertIn("TROP.SFM", unpacked)
        self.assertIn("ICON0.PNG", unpacked)
        self.assertIn("TROP038.PNG", unpacked)

    def test_missing_trophies_json_is_refused(self):
        with self.assertRaises(self.builder.Refused):
            self.builder.make_trophies(self.base, self.out, log=None)


class TestOpenBaseAndJsModules(unittest.TestCase):
    """Format-3 open-source base validation, destination safeguards, GitHub Pages site assembly,
    and real Node ES module-graph linking."""

    @classmethod
    def setUpClass(cls):
        cls.stage_web = _stage_web()
        cls.radical = cls.stage_web.locate.radical(needs=("web_builder",), exe=False)

    @staticmethod
    def _synthetic_fw_files() -> dict[str, bytes]:
        boot_cfg = {
            "mainAssemblyName": "dn2cpp.dll",
            "resources": {
                "jsModuleNative": [{"name": "dotnet.native.test.js"}],
                "jsModuleRuntime": [{"name": "dotnet.runtime.test.js"}],
                "wasmNative": [{"name": "dotnet.native.test.wasm"}],
                "coreAssembly": [{"name": "System.Private.CoreLib.test.wasm"}],
                "assembly": [
                    {"name": "dn2cpp.test.wasm"},
                    {"name": "Dn2Cpp.Runtime.test.wasm"},
                    {"name": "Dn2Cpp.Transpiler.test.wasm"},
                    {"name": "Mono.Cecil.test.wasm"},
                    {"name": "Microsoft.CodeAnalysis.test.wasm"},
                    {"name": "Microsoft.CodeAnalysis.CSharp.test.wasm"},
                    {"name": "System.Runtime.test.wasm"},
                ],
            },
        }
        dotnet_js = (
            f"const boot = /*json-start*/{json.dumps(boot_cfg)}/*json-end*/;\n"
            "export const dotnet = { boot };\n"
        ).encode("utf-8")
        return {
            "dotnet.js": dotnet_js,
            "dotnet.runtime.test.js": b"export const rt = 1;\n",
            "dotnet.native.test.js": b"export const nat = 1;\n",
            "dotnet.native.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "System.Private.CoreLib.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "dn2cpp.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "Dn2Cpp.Runtime.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "Dn2Cpp.Transpiler.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "Mono.Cecil.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "Microsoft.CodeAnalysis.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "Microsoft.CodeAnalysis.CSharp.test.wasm": b"\x00asm\x01\x00\x00\x00",
            "System.Runtime.test.wasm": b"\x00asm\x01\x00\x00\x00",
        }

    def _make_open_base(self, root: Path) -> Path:
        base = root / "base"
        base.mkdir(parents=True, exist_ok=True)
        gp_path = REPO / "recovered" / "game-pack.json"
        gp = json.loads(gp_path.read_text(encoding="utf-8"))
        build_name = gp["game"]["builds"][-1]["name"]

        from PIL import Image

        store_blobs = {}
        la_cfg = json.loads((REPO / "recovered" / "livearea.json").read_text(encoding="utf-8"))
        for i, name in enumerate(sorted(la_cfg["sources"])):
            buf = io.BytesIO()
            fmt = "PNG" if name.endswith(".png") else "JPEG"
            Image.new("RGBA" if fmt == "PNG" else "RGB", (16, 16), (30 * i + 20, 40, 80)).save(buf, format=fmt)
            blob = buf.getvalue()
            store_blobs[name] = blob
            la_cfg["sources"][name][1] = hashlib.sha256(blob).hexdigest()

        trophies_json, trophy_icons_zip = self.stage_web.trophy_assets(
            root / "trophies-tmp", cache_dir=root / "trophies-empty-cache", offline=True, log=None,
        )

        # Synthetic valid Cg manifest & shaders matching Radical pack.py rules.
        cg_manifest_text = (
            "radical-cg-programs 1\n"
            "program\tTest/Sprite\t0\t-\tsprite.vert.cg\tsprite.frag.cg\tblend=SrcAlpha:OneMinusSrcAlpha\n"
        )
        files_to_write = {
            "param.sfo": b"\x00PSF" + b"\x00" * 60,
            "radical-game.txt": b"app0:data\n",
            "version.txt": b"test\n",
            "game-pack.json": gp_path.read_bytes(),
            "livearea.json": (json.dumps(la_cfg) + "\n").encode("utf-8"),
            "trophies.json": trophies_json,
            "trophy_icons.zip": trophy_icons_zip,
            "first-use.txt": (REPO / "recovered" / "first-use.txt").read_bytes(),
            "builtin-cg.json": b'{"format":1,"programs":[]}\n',
            "cg/cg-programs.txt": cg_manifest_text.encode("utf-8"),
            "cg/sprite.vert.cg": b"float4 main() : POSITION { return float4(0,0,0,1); }\n",
            "cg/sprite.frag.cg": b"float4 main() : COLOR { return float4(1,1,1,1); }\n",
            "typetrees/6000.3.23f1.bin": b"TTRE" + b"\x00" * 16,
            "aot/sources.tar.gz": b"\x1f\x8b" + b"\x00" * 14,
            "aot/bcl-win-11.tar.gz": b"\x1f\x8b" + b"\x00" * 14,
            "aot/headers.tar.gz": b"\x1f\x8b" + b"\x00" * 14,
            "aot/sdk.tar.gz": b"\x1f\x8b" + b"\x00" * 14,
            "aot/llvm.wasm.gz": b"\x1f\x8b" + b"\x00" * 14,
            "aot/vita-elf-create.wasm": b"\x00asm\x01\x00\x00\x00",
            **{f"aot/rub-aot-wasm/_framework/{k}": v for k, v in self._synthetic_fw_files().items()},
        }
        for name, blob in sorted(store_blobs.items()):
            files_to_write[f"store/{name}"] = blob

        tc_cfg = json.loads((REPO / "web" / "aot-toolchain.json").read_text(encoding="utf-8"))
        llvm_pin = tc_cfg["artifacts"]["llvm.wasm.gz"]
        manifest = {
            "format": 3,
            "aot_mode": "browser",
            "title_id": "RUBI00001",
            "aot_backend": "dn2cpp",
            "layout": "app0",
            "build": build_name,
            "provenance": {"radical_sources": "a" * 64},
            "aot_toolchain": {
                "tag": tc_cfg["tag"],
                "sdk_variant": "2d",
                "llvm_uncompressed": {
                    "size": llvm_pin["uncompressed_size"],
                    "sha256": llvm_pin["uncompressed_sha256"],
                },
            },
            "web": {"version": "v0.3.0-test"},
            "files": [],
        }
        for rel in sorted(files_to_write):
            data = files_to_write[rel]
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            manifest["files"].append({
                "path": rel,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })

        (base / "base-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return base

    def test_aot_framework_inventory(self):
        files = self._synthetic_fw_files()
        text = files["dotnet.js"].decode()
        config = json.loads(self.stage_web.DOTNET_BOOT_JSON_RE.search(text).group(1))
        resources = config["resources"]
        resources["coreAssembly"].extend(resources["assembly"])
        resources["assembly"] = []

        def boot():
            return "/*json-start*/" + json.dumps(config) + "/*json-end*/"

        self.assertEqual(self.stage_web.parse_dotnet_boot_resources(boot()), set(files))
        resources["coreAssembly"] = resources["coreAssembly"][:1]
        with self.assertRaisesRegex(ValueError, "missing core"):
            self.stage_web.parse_dotnet_boot_resources(boot())

    def test_validate_open_base_and_rejects_forbidden_or_tampered(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_open_base(root)
            manifest = self.stage_web.validate_base_dir(base, radical_root=self.radical)
            self.assertEqual(manifest["format"], 3)
            self.assertEqual(manifest["title_id"], "RUBI00001")

            mpath = base / "base-manifest.json"
            orig = mpath.read_text(encoding="utf-8")

            # 1. Extra unmanifested file on disk is rejected.
            stray = base / "stray.txt"
            stray.write_bytes(b"oops")
            with self.assertRaisesRegex(ValueError, "unexpected files"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            stray.unlink()

            # 2. Forbidden game-derived / encrypted files are rejected.
            for bad_rel in ("eboot.bin", "eboot.bin.enc", "plan.json", "cg-jobs.bin",
                            "shader-cache.bin", "il2cpp_data/global-metadata.dat"):
                m = json.loads(orig)
                p = base / bad_rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"bad")
                m["files"].append({"path": bad_rel, "size": 3, "sha256": hashlib.sha256(b"bad").hexdigest()})
                mpath.write_text(json.dumps(m), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.stage_web.validate_base_dir(base, radical_root=self.radical)
                p.unlink()

            # 3. Arbitrary non-LiveArea file under store/ is rejected (even if added to staged livearea.json).
            m = json.loads(orig)
            sneaky = base / "store" / "Assembly-CSharp.dll"
            sneaky.write_bytes(b"MZ")
            la_path = base / "livearea.json"
            orig_la = la_path.read_bytes()
            la_doc = json.loads(orig_la.decode("utf-8"))
            la_doc["sources"]["Assembly-CSharp.dll"] = ["Assembly-CSharp.dll", hashlib.sha256(b"MZ").hexdigest()]
            la_bytes = (json.dumps(la_doc) + "\n").encode("utf-8")
            la_path.write_bytes(la_bytes)
            for e in m["files"]:
                if e["path"] == "livearea.json":
                    e["size"] = len(la_bytes)
                    e["sha256"] = hashlib.sha256(la_bytes).hexdigest()
            m["files"].append({
                "path": "store/Assembly-CSharp.dll",
                "size": 2,
                "sha256": hashlib.sha256(b"MZ").hexdigest(),
            })
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unlisted path|pinned allowlist"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            la_path.write_bytes(orig_la)
            sneaky.unlink()

            # 4. Undeclared shader under cg/ is rejected.
            m = json.loads(orig)
            extra_cg = base / "cg" / "unused.frag.cg"
            extra_cg.write_bytes(b"float4 main() : COLOR { return 0; }\n")
            m["files"].append({
                "path": "cg/unused.frag.cg",
                "size": len(extra_cg.read_bytes()),
                "sha256": hashlib.sha256(extra_cg.read_bytes()).hexdigest(),
            })
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "undeclared|cg/"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            extra_cg.unlink()

            # 5. Malformed 7th field in cg-programs.txt (op= without blend=, bad keywords) is rejected.
            cg_m = base / "cg" / "cg-programs.txt"
            orig_cg = cg_m.read_bytes()
            for bad_line in (
                b"radical-cg-programs 1\nprogram\tTest/Sprite\t0\t-\tsprite.vert.cg\tsprite.frag.cg\top=Add\n",
                b"radical-cg-programs 1\nprogram\tTest/Sprite\t0\tA,B\tsprite.vert.cg\tsprite.frag.cg\n",
                b"radical-cg-programs 1\nprogram\tTest/Sprite\t0\tA A\tsprite.vert.cg\tsprite.frag.cg\n",
            ):
                m = json.loads(orig)
                cg_m.write_bytes(bad_line)
                for e in m["files"]:
                    if e["path"] == "cg/cg-programs.txt":
                        e["size"] = len(bad_line)
                        e["sha256"] = hashlib.sha256(bad_line).hexdigest()
                mpath.write_text(json.dumps(m), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.stage_web.validate_base_dir(base, radical_root=self.radical)
            cg_m.write_bytes(orig_cg)

            # 6. Missing ANY bootConfig-declared .NET WASM runtime or managed assembly is rejected.
            for drop_fw in (
                "aot/rub-aot-wasm/_framework/dotnet.native.test.wasm",
                "aot/rub-aot-wasm/_framework/System.Private.CoreLib.test.wasm",
                "aot/rub-aot-wasm/_framework/Microsoft.CodeAnalysis.CSharp.test.wasm",
                "aot/rub-aot-wasm/_framework/System.Runtime.test.wasm",
                "aot/rub-aot-wasm/_framework/dn2cpp.test.wasm",
            ):
                m = json.loads(orig)
                fp = base / drop_fw
                saved_fw = fp.read_bytes()
                fp.unlink()
                m["files"] = [e for e in m["files"] if e["path"] != drop_fw]
                mpath.write_text(json.dumps(m), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "incomplete or mismatched RubAotWasm _framework"):
                    self.stage_web.validate_base_dir(base, radical_root=self.radical)
                fp.write_bytes(saved_fw)

            # 7. Tampered SHA-256 on disk is rejected.
            mpath.write_text(orig, encoding="utf-8")
            sfo = base / "param.sfo"
            orig_sfo = sfo.read_bytes()
            sfo.write_bytes(b"X" + orig_sfo[1:])
            with self.assertRaisesRegex(ValueError, "sha256"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            sfo.write_bytes(orig_sfo)

    def test_destination_safeguards_and_assemble_site(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Protected directories (cwd / repo root / tracked web/) must be refused.
            for protected in (Path("."), REPO, REPO / "web"):
                with self.assertRaisesRegex(ValueError, "protected directory|tracked repository path"):
                    self.stage_web.assemble_site(protected, radical_root=self.radical)

            # Arbitrary non-empty directory without site markers must be refused and preserved.
            unrelated = root / "important-user-data"
            unrelated.mkdir()
            sentinel = unrelated / "keep.txt"
            sentinel.write_text("do not delete", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "without expected markers"):
                self.stage_web.assemble_site(unrelated, radical_root=self.radical)
            self.assertTrue(sentinel.is_file())

            # Clean site assembly includes open-source AOT modules and zero base_crypto.js.
            site = root / "site"
            self.stage_web.assemble_site(site, radical_root=self.radical)
            for rel in (
                "index.html",
                ".nojekyll",
                "web/index.html",
                "web/favicon.svg",
                "web/dxt.js",
                "web/aot_rub_worker.js",
                "web/rub_aot_wasm.mjs",
                "web/aot_compile.js",
                "web/aot_pool.js",
                "web/aot_tar.js",
                "web/aot_worker.js",
                "web/fself.js",
                "web/relpack.js",
                "web/wasi_vfs.js",
                "web/py/packages.zip",
                "web/py/files.json",
            ):
                self.assertTrue((site / rel).is_file(), f"missing {rel}")
            self.assertFalse((site / "web" / "base_crypto.js").exists())
            self.assertFalse((site / "web" / "base").exists())
            # Re-assembling over an already-assembled site succeeds cleanly.
            self.stage_web.assemble_site(site, radical_root=self.radical)

            # Parent Windows junction or symlink redirecting to a staged directory must be refused.
            real_parent = root / "real-parent"
            real_site = real_parent / "site"
            self.stage_web.assemble_site(real_site, radical_root=self.radical)
            link_parent = root / "link-parent"
            if os.name == "nt":
                r = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_parent), str(real_parent)],
                    capture_output=True, text=True, check=False,
                )
                created_link = r.returncode == 0
            else:
                link_parent.symlink_to(real_parent, target_is_directory=True)
                created_link = True
            self.assertTrue(created_link)
            try:
                with self.assertRaisesRegex(ValueError, "symlink or reparse point"):
                    self.stage_web.assemble_site(link_parent / "site", radical_root=self.radical)
            finally:
                if link_parent.exists() or link_parent.is_symlink():
                    os.rmdir(link_parent) if os.name == "nt" else link_parent.unlink()

    def test_js_module_graph_and_vpk_validator(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            site = root / "site"
            self.stage_web.assemble_site(site, radical_root=self.radical)
            base = self._make_open_base(root)
            manifest = json.loads((base / "base-manifest.json").read_text(encoding="utf-8"))
            web_dir = site / "web"

            # Real ES module-graph linking of staged aot_rub_worker.js, vpk.js, pyrun.js, and rub_aot_wasm.mjs.
            vpk_url = (web_dir / "vpk.js").as_uri()
            aot_worker_url = (web_dir / "aot_rub_worker.js").as_uri()
            pyrun_url = (web_dir / "pyrun.js").as_uri()
            wasm_loader_url = (web_dir / "rub_aot_wasm.mjs").as_uri()
            script = f"""
import assert from 'node:assert/strict';
// Provide minimal Worker global so importing aot_rub_worker.js links the full ES module graph cleanly.
globalThis.self = {{
  addEventListener() {{}},
  postMessage() {{}},
}};
await import({json.dumps(aot_worker_url)});
await import({json.dumps(wasm_loader_url)});
const vpk = await import({json.dumps(vpk_url)});
const pyrun = await import({json.dumps(pyrun_url)});

const manifest = {json.dumps(manifest)};
const out = vpk.readBaseManifest(manifest);
assert.equal(out.titleId, 'RUBI00001');
assert.equal(out.raw.format, 3);
const {{ writeHeadlessVpk }} = await import({json.dumps((REPO / 'scripts/vita/web_headless.mjs').as_uri())});
const {{ readFile }} = await import('node:fs/promises');
const packagePath = {json.dumps(str(root / 'test.vpk'))};
const size = await writeHeadlessVpk({json.dumps(str(web_dir))}, packagePath, {{
  base: out,
  readBase: rel => readFile({json.dumps(base.as_posix() + '/')} + rel),
  ebootBytes: Uint8Array.of(1, 2), outputs: [], gameFiles: [['data/file', new Blob(['sample'])]],
}});
assert.equal(size, (await readFile(packagePath)).length);

// Reject arbitrary store/ entry (e.g. store/Assembly-CSharp.dll).
const badStore = structuredClone(manifest);
badStore.files.push({{ path: 'store/Assembly-CSharp.dll', size: 2, sha256: '0'.repeat(64) }});
assert.throws(() => vpk.readBaseManifest(badStore), /unlisted|store/i);

// Reject encrypted or forbidden entries.
const badEboot = structuredClone(manifest);
badEboot.files.push({{ path: 'eboot.bin', size: 4, sha256: '0'.repeat(64) }});
assert.throws(() => vpk.readBaseManifest(badEboot), /forbidden|eboot/i);

// Reject incomplete .NET WASM framework (core runtime/Roslyn/CoreLib + full bootConfig inventory).
for (const dropFw of [
  'aot/rub-aot-wasm/_framework/dotnet.native.test.wasm',
  'aot/rub-aot-wasm/_framework/System.Private.CoreLib.test.wasm',
  'aot/rub-aot-wasm/_framework/Microsoft.CodeAnalysis.CSharp.test.wasm',
  'aot/rub-aot-wasm/_framework/dn2cpp.test.wasm',
]) {{
  const badFw = structuredClone(manifest);
  badFw.files = badFw.files.filter((e) => e.path !== dropFw);
  assert.throws(() => vpk.readBaseManifest(badFw), /missing required \\.NET WASM framework files/i);
}}
const dotnetJsText = {json.dumps(self._synthetic_fw_files()["dotnet.js"].decode("utf-8"))};
vpk.validateDotnetBootInventory(dotnetJsText, out.files);
const boot = JSON.parse(dotnetJsText.split('/*json-start*/')[1].split('/*json-end*/')[0]);
boot.resources.coreAssembly.push(...boot.resources.assembly);
boot.resources.assembly = [];
const bootText = () => '/*json-start*/' + JSON.stringify(boot) + '/*json-end*/';
vpk.validateDotnetBootInventory(bootText(), out.files);
boot.resources.coreAssembly.length = 1;
assert.throws(() => vpk.validateDotnetBootInventory(bootText(), out.files), /missing required core/i);
const missingDepFiles = Object.fromEntries(
  Object.entries(out.files).filter(([k]) => k !== 'aot/rub-aot-wasm/_framework/System.Runtime.test.wasm')
);
assert.throws(() => vpk.validateDotnetBootInventory(dotnetJsText, missingDepFiles), /inventory mismatch/i);

// Validate Cg manifest parser parity (rejects op= without blend=, rejects comma/duplicate keywords).
assert.throws(() => vpk.parseCgProgramsManifest('radical-cg-programs 1\\nprogram\\tTest/Sprite\\t0\\t-\\tsprite.vert.cg\\tsprite.frag.cg\\top=Add\\n'), /blend/i);
assert.throws(() => vpk.parseCgProgramsManifest('radical-cg-programs 1\\nprogram\\tTest/Sprite\\t0\\tA,B\\tsprite.vert.cg\\tsprite.frag.cg\\n'), /keyword/i);
assert.throws(() => vpk.parseCgProgramsManifest('radical-cg-programs 1\\nprogram\\tTest/Sprite\\t0\\tA A\\tsprite.vert.cg\\tsprite.frag.cg\\n'), /keyword/i);
assert.throws(() => vpk.parseCgProgramsManifest('radical-cg-programs 1\\nprogram\\tTest/Sprite\\t0\\tA B\\tsprite.vert.cg\\tsprite.frag.cg\\nprogram\\tTest/Sprite\\t0\\tB A\\tsprite.vert.cg\\tsprite.frag.cg\\n'), /duplicate/i);

// Verify that short reads share a window without mixing different File objects.
let reads = 0;
const fs = {{ stream_ops: {{ read(stream, dest, offset, length, pos) {{
  reads++;
  const data = stream.node.contents.data.subarray(pos, pos + length);
  dest.set(data, offset);
  return data.length;
}} }} }};
pyrun.bufferWorkerReads(fs, 8, 2);
const stream = base => ({{ node: {{ contents: {{ size: 12, data: Uint8Array.from({{length: 12}}, (_, i) => i + base) }} }} }});
const first = stream(0), second = stream(30), third = stream(60);
const dest = new Uint8Array(20);
const read = (s, pos, size) => {{
  dest.fill(255);
  const n = fs.stream_ops.read(s, dest, 2, size, pos);
  assert.equal(n, Math.min(size, Math.max(0, 12 - pos)));
  assert.deepEqual(dest.slice(2, 2 + n), s.node.contents.data.slice(pos, pos + n));
  assert.equal(dest[1], 255);
  assert.equal(dest[n + 2], 255);
}};
read(first, 0, 2);
read(first, 3, 4);
read(first, 12, 3);
read(first, 1, 0);
assert.equal(reads, 1);
read(second, 0, 4);
read(third, 0, 4);
read(first, 0, 4);
assert.equal(reads, 4);
read(first, 7, 3);
read(first, 11, 4);
read(first, 1, 11);
read(first, 0, 1);

// Verify runBuild forwards undefined (not null) for onlyTextures.
let gotOnly = 'unset', inventoryCalls = 0;
const fakePy = {{
  globals: {{
    get(name) {{
      assert.equal(name, 'builder');
      return {{
        check_inputs(_game, _base, _name, _log, _progress, roots) {{ assert.equal(roots, 42); inventoryCalls++; return {{ destroy() {{}} }}; }},
        worker_plan_json() {{ return '{{}}'; }},
        finish_build(_inputs, _out, _log, _prog, _parts, onlyTex) {{
          gotOnly = onlyTex;
          return {{ toJs() {{ return {{ entries: [], summary: {{}} }}; }}, destroy() {{}} }};
        }},
        destroy() {{}},
      }};
    }},
  }},
}};
await pyrun.runBuild(fakePy, {{ metadata: 42, gameDir: '/game', buildName: 'b', log() {{}}, progress() {{}} }});
assert.equal(gotOnly, undefined);
assert.equal(inventoryCalls, 1);
// A failed helper can fall back to the serial path without repeating inventory.
await pyrun.runBuild(fakePy, {{
  metadata: 42, gameDir: '/game', buildName: 'b', log() {{}}, progress() {{}},
  prepare(checkInputs) {{
    assert.equal(inventoryCalls, 1);
    assert.equal(checkInputs(), checkInputs());
    return 0;
  }},
}});
assert.equal(inventoryCalls, 2);

// checkInputs() preserves Refused as terminal BuildFailure, while MemoryError stays recoverable for serial fallback.
let oomAttempts = 0;
const fallbackPy = {{
  globals: {{
    get() {{
      return {{
        check_inputs() {{
          oomAttempts++;
          if (oomAttempts === 1) {{
            const err = new Error('MemoryError: Unable to allocate output buffer.');
            err.type = 'MemoryError';
            throw err;
          }}
          return {{ destroy() {{}} }};
        }},
        finish_build() {{ return {{ toJs() {{ return {{ entries: [], summary: {{}} }}; }}, destroy() {{}} }}; }},
        destroy() {{}},
      }};
    }},
  }},
}};
await pyrun.runBuild(fallbackPy, {{
  metadata: 42, gameDir: '/game', buildName: 'b', log() {{}}, progress() {{}},
  prepare(checkInputs) {{
    try {{
      checkInputs();
      assert.fail('expected MemoryError');
    }} catch (err) {{
      assert.equal(err instanceof pyrun.BuildFailure, false);
      assert.equal(err.type, 'MemoryError');
      return 0;
    }}
  }},
}});
assert.equal(oomAttempts, 2);

const refusedPy = {{
  globals: {{
    get() {{
      return {{
        check_inputs() {{
          const err = new Error('Incomplete Rubinite install');
          err.type = 'Refused';
          throw err;
        }},
        finish_build() {{ assert.fail('must not continue after Refused'); }},
        destroy() {{}},
      }};
    }},
  }},
}};
await assert.rejects(
  () => pyrun.runBuild(refusedPy, {{
    metadata: 42, gameDir: '/game', buildName: 'b', log() {{}}, progress() {{}},
    prepare(checkInputs) {{ checkInputs(); return 1; }},
  }}),
  (err) => err instanceof pyrun.BuildFailure && /Incomplete Rubinite install/.test(err.message),
);

console.log('JS_GRAPH_OK');
"""
            r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"stdout={r.stdout}\nstderr={r.stderr}")
            self.assertEqual(r.stdout.strip(), "JS_GRAPH_OK")
            with zipfile.ZipFile(root / "test.vpk") as package:
                self.assertIsNone(package.testzip())
                self.assertEqual(package.read("data/file"), b"sample")

    @unittest.skipUnless(shutil.which("node"), "Node is required")
    def test_managed_output_transfers_owned_buffers_and_releases_files(self):
        with tempfile.TemporaryDirectory() as td:
            site = self.stage_web.assemble_site(Path(td) / "site", radical_root=self.radical)
            loader = (site / "web/rub_aot_wasm.mjs").as_uri()
            # A small .NET loader fixture with the same owned-array readFile contract as MEMFS.
            root = Path(td)
            (root / "dotnet.js").write_text("export const dotnet = globalThis.dotnet;", encoding="utf-8")
            (root / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            script = r"""
import assert from 'node:assert/strict';
const {loadRubAotWasm} = await import(process.argv[1]);
const names = new Set(['generated.h', 'a.cpp', 'b.cpp']);
const reads = new Map();
let previous = null;
const FS = {
  mkdirTree() {}, rmdir() {},
  readdir(path) { return path.endsWith('/out') ? [...names] : []; },
  readFile(path) {
    assert.ok(!names.has(previous));
    previous = path.split('/').pop();
    const bytes = Uint8Array.of(reads.size, 17);
    reads.set(previous, bytes);
    return bytes;
  },
  unlink(path) { assert.ok(names.delete(path.split('/').pop())); },
};
globalThis.dotnet = {
  withModuleConfig() { return this; },
  async create() {
    return {Module: {FS}, getAssemblyExports: async () => ({
      RubAotExports: { RunFullRubManagedPipeline: () => 0 },
    })};
  },
};
const app = await loadRubAotWasm(process.argv[2]);
const out = app.runPipeline({ managedDlls: [], bclDlls: [], compatSources: [] });
assert.equal(names.size, 0);
assert.equal(out.generatedH, reads.get('generated.h'));
for (const [name, bytes] of out.cppFiles) assert.equal(bytes, reads.get(name));
const transfer = [...reads.values()].map(bytes => bytes.buffer);
const moved = structuredClone(out, {transfer});
assert.equal(moved.cppFiles.size, 2);
assert.deepEqual([...moved.cppFiles.get('b.cpp')], [2, 17]);
assert.ok(transfer.every(b => b.byteLength === 0));
"""
            subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, loader, root.as_uri()], check=True)

    @unittest.skipUnless(shutil.which("node"), "Node is required")
    def test_packing_failure_cancels_pending_dll_read(self):
        # Exercise the page with a delayed file read and a failing data worker.
        # Only the worker/DOM boundary is mocked.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.stage_web.assemble_site(root / "site", radical_root=self.radical)
            app = root / "site/web/app.js"
            with app.open("a", encoding="utf-8") as f:
                f.write("""
export { start, ui, readManagedDlls, buildSeq };
loadBase = async () => ({ raw: {}, radicalSources: 'test', aotToolchain: {}, vpkEntries: [] });
callPy = async fn => {
  if (fn === 'build') {
    if (globalThis.sequential) assert.equal(globalThis.calls.length, 0);
    throw Error('packing failed');
  }
  if (fn === 'scanMetadata') assert.ok(!globalThis.sequential);
  return { ok: true, cgEntries: [] };
};
""")
            script = r"""
import assert from 'node:assert/strict';
const ids = 'heading hint status drop drop-label drag-hint save save-label progress log-box log dir-input meter step counter';
globalThis.document = {
  querySelectorAll: () => ids.split(' ').map(id => ({ id, classList: { toggle() {} }, addEventListener() {} })),
  addEventListener() {},
};
globalThis.window = { showSaveFilePicker() {} };
globalThis.fetch = async () => ({ ok: false });
Object.defineProperty(globalThis, 'navigator', { value: { deviceMemory: 8, hardwareConcurrency: 16 } });
globalThis.calls = [];
let stopped = 0;
globalThis.Worker = class {
  addEventListener(name, fn) { this[name] = fn; }
  postMessage({ id, fn }) {
    calls.push(fn);
    queueMicrotask(() => this.message({ data: { id } }));
  }
  terminate() { stopped++; }
};
const page = await import(process.argv[1]);
const { start, ui, readManagedDlls } = page;
let finish, reads = 0;
const delayed = new Promise(resolve => { finish = resolve; });
const file = { arrayBuffer() { reads++; return delayed; } };
const dllPaths = Array.from({length: 10}, (_, i) => 'Rubinite_Data/Managed/' + i + '.dll');
await start('test', ['Rubinite.exe', 'Rubinite_Data/globalgamemanagers', ...dllPaths]
  .map(relPath => ({ relPath, file })));
assert.equal(ui.state, 'failed');
assert.match(ui.log.at(-1), /^\[\d{2}:\d{2}:\d{2}\] Build failed: packing failed/);
finish(new ArrayBuffer(1));
await new Promise(resolve => setImmediate(resolve));
assert.equal(reads, 8); // No second batch after failure.
assert.deepEqual(calls, ['prepareManaged']);
assert.equal(stopped, 1);

// Smaller or unknown machines must finish packing before starting .NET.
globalThis.sequential = true;
calls.length = 0;
for (const [memory, cores] of [[2, 2], [4, 16], [8, 4], [undefined, 16]]) {
  navigator.deviceMemory = memory;
  navigator.hardwareConcurrency = cores;
  await start('test', ['Rubinite.exe', 'Rubinite_Data/globalgamemanagers', 'Rubinite_Data/Managed/a.dll']
    .map(relPath => ({ relPath, file })));
  assert.equal(ui.state, 'failed');
  assert.match(ui.log.at(-1), /packing failed/);
  assert.deepEqual(calls, []);
}

// Concurrent reads complete out of order. The compiler must get sorted names.
let active = 0, peak = 0;
const names = Array.from({length: 19}, (_, i) => String(i).padStart(2, '0') + '.dll');
const files = new Map([...names].reverse().map(name => ['Rubinite_Data/Managed/' + name, {
  async arrayBuffer() {
    peak = Math.max(peak, ++active);
    await new Promise(resolve => setTimeout(resolve, 20 - parseInt(name)));
    active--;
    return name;
  },
}]));
const dlls = await readManagedDlls(page.buildSeq, files);
assert.ok(peak > 1 && peak <= 8);
assert.deepEqual(dlls, names.map(n => [n, n]));
"""
            subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, app.as_uri()], check=True)

    def test_stage_open_base_end_to_end(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tc_dir = root / "aot-tc"
            tc_dir.mkdir(parents=True)
            pin = self.stage_web.load_aot_toolchain_pin()
            fake_pin = json.loads(json.dumps(pin))
            for name, spec in fake_pin["artifacts"].items():
                payload = f"synthetic-{name}".encode("ascii")
                (tc_dir / spec["asset"]).write_bytes(payload)
                spec["size"] = len(payload)
                spec["sha256"] = hashlib.sha256(payload).hexdigest()
            fake_pin_path = root / "aot-toolchain.json"
            fake_pin_path.write_text(json.dumps(fake_pin) + "\n", encoding="utf-8")

            wasm_fw = root / "rub-aot-wasm" / "wwwroot" / "_framework"
            wasm_fw.mkdir(parents=True)
            for fw_name, fw_data in self._synthetic_fw_files().items():
                (wasm_fw / fw_name).write_bytes(fw_data)
            (wasm_fw / "dotnet.native.test.wasm.br").write_bytes(b"skip-br")

            schemas_dir = root / "typetrees"
            schemas_dir.mkdir()
            for sv in self.stage_web.SCHEMAS:
                (schemas_dir / f"{sv}.bin").write_bytes(f"RTTS-{sv}".encode("ascii"))

            store_dir = root / "store-src"
            store_dir.mkdir()
            la_cfg = json.loads((REPO / "recovered" / "livearea.json").read_text(encoding="utf-8"))
            for i, name in enumerate(sorted(la_cfg["sources"])):
                buf = io.BytesIO()
                fmt = "PNG" if name.endswith(".png") else "JPEG"
                Image.new("RGBA" if fmt == "PNG" else "RGB", (16, 16), (30 * i + 20, 40, 80)).save(buf, format=fmt)
                blob = buf.getvalue()
                (store_dir / name).write_bytes(blob)
                la_cfg["sources"][name][1] = hashlib.sha256(blob).hexdigest()

            fake_repo = root / "repo"
            shutil.copytree(REPO / "recovered" / "cg", fake_repo / "recovered" / "cg")
            shutil.copytree(REPO / "recovered" / "compat", fake_repo / "recovered" / "compat")
            shutil.copytree(REPO / "recovered" / "postprocessing", fake_repo / "recovered" / "postprocessing")
            shutil.copy2(REPO / "recovered" / "game-pack.json", fake_repo / "recovered" / "game-pack.json")
            shutil.copy2(REPO / "recovered" / "first-use.txt", fake_repo / "recovered" / "first-use.txt")
            (fake_repo / "recovered" / "livearea.json").write_text(json.dumps(la_cfg) + "\n", encoding="utf-8")

            base_out = root / "site" / "web" / "base"
            manifest = self.stage_web.stage_open_base(
                base_out,
                radical_root=self.radical,
                aot_toolchain_dir=tc_dir,
                rub_aot_wasm_dir=root / "rub-aot-wasm",
                schemas_dir=schemas_dir,
                store_images_dir=store_dir,
                trophies_cache_dir=root / "empty-trophies-cache",
                offline_trophies=True,
                version="v1.7.2",
                repo=fake_repo,
                pin_path=fake_pin_path,
            )
            self.assertEqual((base_out / "version.txt").read_text(encoding="utf-8").strip(), "v1.7.2")
            self.assertIn(b"01.72\x00", (base_out / "param.sfo").read_bytes())
            self.assertEqual(manifest["format"], 3)
            self.assertEqual(manifest["aot_mode"], "browser")
            self.assertEqual(manifest["title_id"], "RUBI00001")
            self.assertEqual(manifest["aot_toolchain"]["sdk_variant"], "2d")
            paths = {e["path"] for e in manifest["files"]}
            self.assertIn("aot/rub-aot-wasm/_framework/dotnet.js", paths)
            self.assertNotIn("aot/rub-aot-wasm/_framework/dotnet.native.test.wasm.br", paths)
            self.assertIn("first-use.txt", paths)
            self.assertEqual(self.stage_web.pack_rub_aot_sources(fake_repo), self.stage_web.pack_rub_aot_sources(fake_repo))

    def test_truncated_streams_and_partial_only_textures_guards(self):
        from unittest.mock import patch

        for p in (
            str(REPO / "web"),
            str(self.radical / "tools" / "recovered"),
            str(self.radical / "tools" / "texture-subst"),
        ):
            if p not in sys.path:
                sys.path.insert(0, p)
        import builder

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            game = root / "Rubinite"
            data = game / "Rubinite_Data"
            data.mkdir(parents=True)
            (data / "globalgamemanagers").write_bytes(b"GGM")
            # 1-byte truncated stream when inventory requires 328,000 bytes.
            (data / "sharedassets20.resource").write_bytes(b"\x00")
            fake_wp = {
                "build": "Steam build 1",
                "textures": [],
                "stripped_files": {},
                "video_streams": [],
                "trim_candidates": {},
                "streams": [{"path": "archive:/sharedassets20.resource", "class": "AudioClip", "offset": 0, "size": 328000}],
            }
            with patch.object(builder, "_inventory_work_plan", return_value=fake_wp):
                with self.assertRaisesRegex(builder.Refused, "truncated stream.*sharedassets20.resource"):
                    builder.check_inputs(game, root / "base", "Steam build 1", lambda *_: None, lambda *_: None)

            # finish_build must reject short trim reads and only strip files present in only_textures.
            (data / "a.assets").write_bytes(b"A")
            (data / "b.assets").write_bytes(b"B")
            (data / "resources.resource").write_bytes(b"short")
            base = root / "base"
            base.mkdir()
            (base / "first-use.txt").write_bytes(b"fu\n")
            out = root / "out"
            stripped_seen = []

            def fake_strip(_dd, out_d, fname, _pids):
                stripped_seen.append(fname)
                p = out_d / fname
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"stripped")
                return p

            def fake_pack(_dd, _wp, pack_dir, *_args, **_kw):
                from types import SimpleNamespace
                pack_dir.mkdir(parents=True, exist_ok=True)
                (pack_dir / "manifest.bin").write_bytes(b"m")
                return SimpleNamespace(textures=[]), "a" * 64, {"textures": 0, "stored": 0, "seconds": 0.0, "containers": []}

            inputs_trim = {
                "t_start": 0.0,
                "game": game,
                "data_dir": data,
                "base": base,
                "work_plan": {
                    "build": "Steam build 1",
                    "textures": [],
                    "stripped_files": {
                        "a.assets": {"path_ids": [1], "source_size": 1},
                        "b.assets": {"path_ids": [2], "source_size": 1},
                    },
                    "video_streams": [],
                    "trim_candidates": {"resources.resource": {"name": "resources.resource", "keep": 100}},
                    "streams": [],
                },
                "worker_plan_json": "{}",
                "pc_targets": [],
                "ec_classes": [],
            }
            with patch.object(builder, "build_texture_pack", side_effect=fake_pack), \
                    patch.object(builder, "_strip_one", side_effect=fake_strip):
                with self.assertRaisesRegex(builder.Refused, "resources.resource is truncated"):
                    builder.finish_build(inputs_trim, out, lambda *_: None, lambda *_: None, parts=0, only_textures=["a.assets"])
            self.assertEqual(stripped_seen, ["a.assets"])

            # web_headless.mjs must refuse --only-textures without --no-vpk.
            node = shutil.which("node")
            if node:
                r = subprocess.run(
                    [node, str(REPO / "scripts" / "vita" / "web_headless.mjs"), "--only-textures", "a.assets"],
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("--no-vpk", r.stderr)


class TestParallelBuild(unittest.TestCase):
    """Sharded sprite audit, LPT work partitioning, merge_parts parity/cleanup, MemoryError propagation,
    and single-read strip_inline."""

    @classmethod
    def setUpClass(cls):
        cls.stage_web = _stage_web()
        import builder
        import strip_inline
        import subst
        import texture_build

        cls.builder = builder
        cls.strip_inline = strip_inline
        cls.subst = subst
        cls.texture_build = texture_build

    def test_node_syntax_all_web_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for rel in ("web/app.js", "web/worker.js", "web/aot_rub_worker.js", "web/pyrun.js",
                    "web/video.js", "web/vpk.js", "tools/web-aot/rub_aot_wasm.mjs"):
            r = subprocess.run([node, "--check", str(REPO / rel)], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr}")

    def test_stage_web_includes_dxt_js_and_python_codecs(self):
        radical = self.stage_web.locate.radical(needs=("web_site",), exe=False)
        with tempfile.TemporaryDirectory() as td:
            site = self.stage_web.assemble_site(Path(td) / "site", radical)
            for name in ("dxt.js", "py_runtime.js"):
                self.assertEqual((site / "web" / name).read_bytes(), (radical / "tools/web-builder" / name).read_bytes())
            # Use only the staged Pyodide layout, without the port or engine on sys.path.
            code = (
                f"import sys; sys.path.insert(0, {str(site / 'web' / 'py')!r}); "
                "import builder; builder.setup(stand_ins=True); "
                "import etcpak, texture2ddecoder, texture_fallback; "
                "assert texture2ddecoder.unpack_unity_crunch is texture_fallback.unpack_unity_crunch; "
                "assert len(etcpak.compress_bc1(bytes(64), 4, 4)) == 8; "
                "assert len(etcpak.compress_bc3(bytes(64), 4, 4)) == 16"
            )
            result = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_tutorial_manifest_requires_every_archive_and_skips_demo(self):
        from unittest.mock import patch

        sys.path.insert(0, str(REPO / "tools" / "video"))
        import video_rules

        clip = dict(name="How to aim", frameRate=60, frameCount=11, width=1920, height=1080,
                    source="shared.resource", offset=42, size=150)
        clips = {1: clip, 2: dict(clip, name=next(iter(video_rules.SKIP_CLIP_NAMES)))}
        with tempfile.TemporaryDirectory() as tmp, patch.object(video_rules, "collect", return_value=(clips, [])):
            out = Path(tmp)
            inputs = {"game": out, "data_dir": out / "Rubinite_Data"}
            job, = self.builder.prepare_videos(inputs, out)
            self.assertEqual((job["offset"], job["size"], job["fps"], job["outputWidth"]), (42, 150, 12, 360))
            self.assertEqual(Path(job["path"]), inputs["data_dir"] / "shared.resource")
            table = (out / "data" / self.builder.VIDEOS_REL).read_text()
            self.assertIn("\tHow_to_aim.rvid\t", table)
            with self.assertRaisesRegex(self.builder.Refused, "How_to_aim.rvid"):
                self.builder.video_entries(inputs, out)
            Path(job["dst"]).write_bytes(b"archive")
            self.assertEqual([e[0] for e in self.builder.video_entries(inputs, out)],
                             ["data/StreamingAssets/RubVideo/" + n for n in ("videos.tsv", "How_to_aim.rvid")])

    def test_webm_sampling_and_rvid_index(self):
        self.assertIn("video.js", self.stage_web.WEB_FILES)
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        script = r"""
import assert from 'node:assert/strict';
import { decodeClip, vp8Frames, packRvid } from './web/video.js';
const block = i => [0xa3, 0x85, 0x81, 0, i, i ? 0 : 128, i];
const blocks = Array.from({length: 11}, (_, i) => block(i)).flat();
const webm = Uint8Array.of(0x18, 0x53, 0x80, 0x67, 0x80 + blocks.length + 5,
                           0x1f, 0x43, 0xb6, 0x75, 0x80 + blocks.length, ...blocks);
assert.throws(() => [...vp8Frames(webm.slice(0, -1))], /Truncated/);
assert.throws(() => packRvid([]), /No tutorial/);
assert.throws(() => packRvid([Uint8Array.of(0)]), /JPEG/);
let closed = 0;
globalThis.EncodedVideoChunk = class { constructor(chunk) { return chunk; } };
globalThis.VideoDecoder = class {
  constructor({output}) { this.output = output; }
  configure(config) { assert.equal(config.codec, 'vp8'); }
  decode({data, type}) {
    assert.equal(type, data[0] ? 'delta' : 'key');
    this.output({id:data[0], close() { closed++; }});
  }
  flush() {}
  close() {}
};
globalThis.OffscreenCanvas = class {
  getContext() { return { drawImage: f => { this.id = f.id; } }; }
  async convertToBlob() { return new Blob([Uint8Array.of(255,216,this.id,255,217)]); }
};
const job = {width:1920, height:1080, frameRate:60, frameCount:11, fps:12, outputWidth:360};
const bytes = await decodeClip(webm, job);
assert.equal(closed, 11);
const view = new DataView(bytes.buffer);
assert.equal(new TextDecoder().decode(bytes.slice(0, 4)), 'RVID');
assert.equal(view.getUint32(4, true), 3);
for (let i = 0; i < 3; i++) {
  const offset = view.getUint32(8 + 8*i, true);
  assert.equal(offset, 32 + i * 5);
  assert.equal(view.getUint32(12 + 8*i, true), 5);
  assert.equal(bytes[offset+2], i * 5);
}
await assert.rejects(decodeClip(webm, {...job, frameCount:12}), /Incomplete/);
"""
        result = subprocess.run([node, "--input-type=module", "-e", script], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_texture_memory_error_reaches_worker_retry(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        tex = SimpleNamespace(m_Name="sprite", m_Width=8, m_Height=8, m_IsReadable=False)
        obj = SimpleNamespace(assets_file=SimpleNamespace(name="sprites"), type=SimpleNamespace(name="Texture2D"),
                              read=lambda: tex, path_id=1)
        with tempfile.TemporaryDirectory() as tmp, \
                patch("UnityPy.load", return_value=SimpleNamespace(objects=[obj])), \
                patch.object(self.texture_build, "texture_bytes", side_effect=MemoryError):
            with self.assertRaises(MemoryError):
                self.texture_build.build_file((tmp, "sprites", None, None, {}))

        # Audit Pass 1 and Pass 2 must also propagate MemoryError instead of silently tainting.
        bad_spr = SimpleNamespace(assets_file=SimpleNamespace(name="a.assets"), type=SimpleNamespace(name="Sprite"),
                                  path_id=10, read_typetree=lambda: (_ for _ in ()).throw(MemoryError()))
        with patch.object(self.texture_build, "_load_with_externals",
                          return_value=(SimpleNamespace(objects=[bad_spr]), [])):
            with self.assertRaises(MemoryError):
                self.texture_build._audit_pass1_file(("/tmp", "a.assets"))

        bad_mb = SimpleNamespace(assets_file=SimpleNamespace(name="a.assets"),
                                 type=SimpleNamespace(name="MonoBehaviour"), path_id=20,
                                 get_raw_data=lambda: (_ for _ in ()).throw(MemoryError()))
        with patch.object(self.texture_build, "_load_with_externals",
                          return_value=(SimpleNamespace(objects=[bad_mb]), [])):
            with self.assertRaises(MemoryError):
                self.texture_build._audit_pass2_scan_file(
                    ("/tmp", "a.assets", {("a.assets", 1)}, {}, set(), set(), set())
                )

        # Legacy _sprite_texture_ids fallback must also propagate MemoryError.
        bad_legacy_spr = SimpleNamespace(assets_file=SimpleNamespace(name="a.assets"),
                                         type=SimpleNamespace(name="Sprite"),
                                         parse_as_dict=lambda: (_ for _ in ()).throw(MemoryError()))
        with self.assertRaises(MemoryError):
            self.texture_build._sprite_texture_ids(SimpleNamespace(objects=[bad_legacy_spr]), "a.assets")

    def test_sharded_audit_matches_monolithic_with_64bit_path_ids(self):
        import struct
        from types import SimpleNamespace
        from unittest.mock import patch

        tb = self.texture_build
        # Include 64-bit signed path IDs beyond IEEE-754 float64 exact integer range (> 2^53 and negative).
        pid_ok = (1 << 60) + 123456789
        pid_tainted = -((1 << 59) + 987654321)
        pid_spr1 = (1 << 58) + 111
        pid_spr2 = (1 << 58) + 222
        pid_spr_x = -((1 << 57) + 333)
        pid_mb_taint = (1 << 56) + 444

        class FakeObj:
            def __init__(self, fname, pid, tname, data=None, raw=b"", fail_tt=False):
                self.assets_file = SimpleNamespace(name=fname)
                self.path_id = pid
                self.type = SimpleNamespace(name=tname)
                self._data = data
                self._raw = raw
                self._fail_tt = fail_tt

            def read(self):
                return self._data

            def read_typetree(self):
                if self._fail_tt:
                    raise RuntimeError("bad typetree")
                return self._data

            def get_raw_data(self):
                return self._raw

        def mk_tex(fname, pid):
            return FakeObj(fname, pid, "Texture2D", SimpleNamespace(
                m_Width=100, m_Height=100, m_IsReadable=False,
                m_TextureSettings=SimpleNamespace(m_FilterMode=0),
            ))

        def mk_spr(fname, pid, fid, tpid, x, y, w, h):
            return FakeObj(fname, pid, "Sprite", {"m_RD": {
                "texture": {"m_FileID": fid, "m_PathID": tpid},
                "textureRect": {"x": x, "y": y, "width": w, "height": h},
            }})

        mb_hdr = struct.pack("<iqiiqi", 0, 0, 1, 0, 0, 0)
        file_a = [
            mk_tex("a.assets", pid_ok),
            mk_tex("a.assets", pid_tainted),
            mk_spr("a.assets", pid_spr1, 0, pid_ok, 10, 10, 20, 20),
            mk_spr("a.assets", pid_spr2, 0, pid_tainted, 5, 5, 10, 10),
        ]
        # File B has a cross-file Sprite on pid_ok AND a MonoBehaviour tainting pid_tainted.
        file_b = [
            mk_spr("b.assets", pid_spr_x, 1, pid_ok, 40, 50, 15, 25),
            FakeObj("b.assets", pid_mb_taint, "MonoBehaviour", raw=mb_hdr + struct.pack("<iq", 1, pid_tainted)),
        ]
        # File C has a failed typetree object with no candidate refs.
        file_c = [
            FakeObj("c.assets", 999, "ParticleSystem", raw=b"\0" * 32, fail_tt=True),
        ]
        files = ["a.assets", "b.assets", "c.assets"]

        def fake_load(_data_dir, fname):
            if fname == "a.assets":
                return SimpleNamespace(objects=file_a), []
            if fname == "b.assets":
                return SimpleNamespace(objects=file_b), ["a.assets"]
            return SimpleNamespace(objects=file_c), []

        with tempfile.TemporaryDirectory() as td, \
                patch.object(self.subst, "serialized_files", return_value=files), \
                patch.object(tb, "_load_with_externals", side_effect=fake_load):
            mono = tb.audit_sprite_textures(td, jobs=1)
            # Run sharded in non-canonical shard order (["c.assets", "b.assets"] and ["a.assets"]).
            shards = [["c.assets", "b.assets"], ["a.assets"]]
            p1_jsons = [tb.audit_pass1_shard(td, s) for s in shards]
            state, query_json = tb.audit_merge_pass1_shards(files, p1_jsons)
            self.assertIsNotNone(query_json)
            p2_jsons = [tb.audit_pass2_shard(td, s, query_json) for s in shards]
            sharded = tb.audit_finalize_shards(state, p2_jsons)

            self.assertEqual(sharded, mono)
            self.assertEqual(sharded["a.assets"]["sprite_ids"], {pid_ok, pid_tainted})
            self.assertEqual(list(sharded["a.assets"]["mask_boxes"].keys()), [pid_ok])
            self.assertEqual(sharded["a.assets"]["mask_boxes"][pid_ok], [(10.0, 10.0, 30.0, 30.0), (40.0, 50.0, 55.0, 75.0)])

            # Subset dump/load preserves exact 64-bit IDs and only includes requested files.
            sub = tb.load_sprite_audit_subset(tb.dump_sprite_audit_subset(sharded, ["a.assets"]))
            self.assertEqual(sub, {"a.assets": sharded["a.assets"]})
            self.assertEqual(tb.load_sprite_audit_subset(tb.dump_sprite_audit_subset(sharded, ["b.assets"])), {})

    def test_split_work_keeps_textures_with_stripped_and_distributes_tables(self):
        work_plan = {
            "build": "Steam build 27284952",
            "stripped_files": {
                "big.assets": {"path_ids": [1, 2], "source_size": 200 << 20},
            },
            "textures": [
                {"file": "big.assets", "path_id": 1, "width": 512, "height": 512, "data_size": 100 << 20, "inline": True},
                {"file": "big.assets", "path_id": 2, "width": 512, "height": 512, "data_size": 100 << 20, "inline": True},
                {"file": "mid.assets", "path_id": 3, "width": 1024, "height": 1024, "data_size": 250 << 20, "inline": False},
                {"file": "small.assets", "path_id": 4, "width": 128, "height": 128, "data_size": 20 << 20, "inline": False},
            ],
        }
        groups = self.builder.split_work(work_plan, 3)
        self.assertEqual(len(groups), 3)
        all_files = [f for g in groups for f in g["files"]]
        all_tables = [t for g in groups for t in g["tables"]]
        self.assertEqual(sorted(all_files), ["big.assets", "mid.assets", "small.assets"])
        self.assertEqual(sorted(all_tables), ["cg_jobs", "events", "skins"])
        one = self.builder.split_work(work_plan, 1)
        self.assertEqual(sorted(one[0]["files"]), ["big.assets", "mid.assets", "small.assets"])
        self.assertEqual(sorted(one[0]["tables"]), ["cg_jobs", "events", "skins"])

    def test_merge_matches_serial_and_rejects_missing_duplicate_or_damaged_parts(self):
        work_plan = {
            "build": "Steam build 27284952",
            "textures": [
                {"file": "b.assets", "path_id": 2},
                {"file": "a.assets", "path_id": 1},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial = self.subst.Writer(work_plan["build"])
            # Serial writer in canonical (file.lower(), file, path_id) order matching _finish_pack.
            ordered = sorted(work_plan["textures"], key=lambda t: (t["file"].lower(), t["file"], t["path_id"]))
            for i, rec in enumerate(ordered):
                name, pid = rec["file"], rec["path_id"]
                pixels = bytes([pid] * 256) if i else bytes(range(256))
                readable = bool(i == 0)
                asset = self.subst.AssetInfo(
                    name, 8, 8, 4, 1, len(pixels), self.subst.INLINE, None, 0, len(pixels),
                    hashlib.sha256(pixels).digest(), readable=readable,
                )
                part = self.subst.Writer(work_plan["build"])
                for writer in (serial, part):
                    writer.add(name, pid, asset, self.subst.RGBA8, 8, 8, 1, pixels, approved_readable=readable)
                part.write(root / f"source-{1 - i}")
            serial.write(root / "serial")

            def merge(n, damage=False):
                for i in range(n):
                    shutil.copytree(root / f"source-{i % 2}", root / f"part-{i}", dirs_exist_ok=True)
                if damage:
                    (root / "part-0" / self.subst.CONTAINER).write_bytes(b"damaged")
                return self.builder.merge_parts(work_plan, root, n, lambda *_: None)

            _m, msha, stats = merge(2)
            self.assertEqual(stats["textures"], 2)
            self.assertFalse(list(root.glob("part-*")))
            for name in ("manifest.bin", self.subst.CONTAINER):
                self.assertEqual((root / "serial" / name).read_bytes(),
                                 (root / "data" / "radical-textures" / name).read_bytes())
            self.assertEqual(msha, hashlib.sha256((root / "serial" / "manifest.bin").read_bytes()).hexdigest())
            with self.assertRaisesRegex(self.builder.Refused, "missing textures"):
                merge(1)
            self.assertFalse(list(root.glob("part-*")))
            with self.assertRaisesRegex(self.builder.Refused, "duplicate texture"):
                merge(3)
            self.assertFalse(list(root.glob("part-*")))
            with self.assertRaisesRegex(self.builder.Refused, "damaged texture"):
                merge(2, damage=True)
            self.assertFalse(list(root.glob("part-*")))

    def test_browser_helper_rpc_failure_classification(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        # Verify web/worker.js listens for incoming request deserialization errors and web/app.js uses
        # attachCoordinatorWorker so both `{ event: 'messageerror' }` and native `messageerror` reject cleanly.
        worker_src = (REPO / "web" / "worker.js").read_text(encoding="utf-8")
        self.assertIn("self.addEventListener('messageerror'", worker_src)
        self.assertIn("refused:", worker_src)
        app_src = (REPO / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("attachCoordinatorWorker", app_src)

        radical = self.stage_web.locate.radical(needs=("web_builder",), exe=False)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            shutil.copy2(REPO / "web" / "pyrun.js", tmp / "pyrun.js")
            shutil.copy2(radical / "tools/web-builder/py_runtime.js", tmp)
            pyrun_url = (tmp / "pyrun.js").as_uri()
            script = f"""
import assert from 'node:assert/strict';
import {{ attachCoordinatorWorker, attachHelperWorker, BuildFailure }} from {json.dumps(pyrun_url)};

function makeMockWorker(onPost) {{
  return {{
    terminated: false,
    onmessage: null,
    onerror: null,
    onmessageerror: null,
    postMessage(msg) {{ onPost(this, msg); }},
    terminate() {{ this.terminated = true; }},
  }};
}}

function makeCoordinatorMock(onPost) {{
  const listeners = new Map();
  return {{
    terminated: false,
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    emit(type, ev) {{
      for (const fn of listeners.get(type) || []) fn(ev);
    }},
    postMessage(msg) {{ onPost(this, msg); }},
    terminate() {{ this.terminated = true; }},
  }};
}}

// 1. Validation refusal -> BuildFailure (fails fast, never retried serially).
{{
  const w = makeMockWorker((self, msg) => queueMicrotask(() => self.onmessage({{
    data: {{ id: msg.id, result: {{ refused: 'texture hash mismatch' }} }},
  }})));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => err instanceof BuildFailure && /hash mismatch/.test(err.message));
}}

// 2. Unavailable / OOM -> plain Error (NOT BuildFailure -> triggers serial fallback).
{{
  const w = makeMockWorker((self, msg) => queueMicrotask(() => self.onmessage({{
    data: {{ id: msg.id, result: {{ unavailable: 'MemoryError' }} }},
  }})));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => !(err instanceof BuildFailure) && /MemoryError/.test(err.message));
}}

// 3. Transport / bindWorkerApi failure -> plain Error (NOT BuildFailure -> triggers serial fallback).
{{
  const w = makeMockWorker((self, msg) => queueMicrotask(() => self.onmessage({{
    data: {{ id: msg.id, failure: 'DataCloneError: transfer failed' }},
  }})));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => !(err instanceof BuildFailure) && /DataCloneError/.test(err.message));
}}

// 4. Synchronous postMessage throw -> rejects cleanly as plain Error without wedging pending map.
{{
  const w = makeMockWorker(() => {{ throw new Error('DataCloneError sync'); }});
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => !(err instanceof BuildFailure) && /DataCloneError sync/.test(err.message));
}}

// 5. Response onmessageerror -> rejects pending promise as plain Error.
{{
  const w = makeMockWorker((self) => queueMicrotask(() => self.onmessageerror()));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => !(err instanceof BuildFailure) && /Could not read worker result/.test(err.message));
}}

// 6. Helper request deserialization error (event: 'messageerror') -> rejects pending promise instead of hanging.
{{
  const w = makeMockWorker((self) => queueMicrotask(() => self.onmessage({{
    data: {{ event: 'messageerror', error: 'Worker could not read request' }},
  }})));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('audit1', []), (err) => !(err instanceof BuildFailure) && /could not read request/i.test(err.message));
}}

// 7. Worker crash (onerror) -> calls preventDefault() and rejects as plain Error.
{{
  let prevented = false;
  const w = makeMockWorker((self) => queueMicrotask(() => self.onerror({{
    message: 'RuntimeError: memory access out of bounds',
    preventDefault() {{ prevented = true; }},
  }})));
  const h = attachHelperWorker(w, 0, () => {{}}, () => {{}});
  await assert.rejects(() => h.call('part', []), (err) => !(err instanceof BuildFailure) && /out of bounds/.test(err.message));
  assert.equal(prevented, true);
}}

// 8. Coordinator worker: incoming `{{ event: 'messageerror' }}` rejects pending call, terminates, and resets.
{{
  let dead = false;
  const w = makeCoordinatorMock((self) => queueMicrotask(() => self.emit('message', {{
    data: {{ event: 'messageerror', error: 'Worker could not read request' }},
  }})));
  const c = attachCoordinatorWorker(w, {{ onDead: () => {{ dead = true; }} }});
  await assert.rejects(() => c.call('check', []), /could not read the request/i);
  assert.equal(w.terminated, true);
  assert.equal(dead, true);
}}

// 9. Coordinator worker: native `messageerror` event rejects pending call, terminates, and resets.
{{
  let dead = false;
  const w = makeCoordinatorMock((self) => queueMicrotask(() => self.emit('messageerror', {{}})));
  const c = attachCoordinatorWorker(w, {{ onDead: () => {{ dead = true; }} }});
  await assert.rejects(() => c.call('build', []), /could not read the worker result/i);
  assert.equal(w.terminated, true);
  assert.equal(dead, true);
}}

// 10. Coordinator worker: synchronous postMessage throw rejects cleanly without hanging.
{{
  const w = makeCoordinatorMock(() => {{ throw new Error('DataCloneError page'); }});
  const c = attachCoordinatorWorker(w, {{}});
  await assert.rejects(() => c.call('check', []), /DataCloneError page/);
}}

console.log('RPC_OK');
"""
            r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"stdout={r.stdout}\nstderr={r.stderr}")
            self.assertEqual(r.stdout.strip(), "RPC_OK")

    def test_strip_inline_single_read_parity(self):
        from unittest.mock import patch

        sample = GAME / "Rubinite_Data" / "sharedassets13.assets"
        if not sample.is_file():
            # Synthetic check that _objects passes bytes directly to UnityPy.load when data is provided.
            seen = []

            class FakeSF:
                header = type("H", (), {"version": 22})()
                objects = {}

            with patch("UnityPy.load", side_effect=lambda arg: (seen.append(type(arg)), type("E", (), {"files": {"f": FakeSF()}})())[1]):
                self.strip_inline._objects(Path("fake.assets"), b"raw-bytes")
            self.assertEqual(seen, [bytes])
            return

        # Real file check: strip(path, ids) reads path once and matches strip(path, ids, data=raw) byte-for-byte.
        raw = sample.read_bytes()
        sf, objs = self.strip_inline._objects(sample, raw)
        inline_ids = {
            o.path_id for o in objs
            if o.type.name == "Texture2D"
            and not (o.read().m_StreamData and o.read().m_StreamData.size)
            and len(o.read().image_data or b"") > 0
        }
        self.assertTrue(inline_ids)
        load_args = []
        import UnityPy
        real_load = UnityPy.load

        def spy_load(arg):
            load_args.append(type(arg))
            return real_load(arg)

        with patch("UnityPy.load", side_effect=spy_load):
            out1, cut1 = self.strip_inline.strip(sample, inline_ids)
            out2, cut2 = self.strip_inline.strip(sample, inline_ids, data=raw)
        self.assertEqual(load_args, [bytes, bytes])
        self.assertEqual(out1, out2)
        self.assertEqual(cut1, cut2)
        self.strip_inline.verify(sample, out1, inline_ids)


if __name__ == "__main__":
    unittest.main()
