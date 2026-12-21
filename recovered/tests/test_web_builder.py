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
        sys.path.insert(0, str(REPO / "scripts"))
        import locate

        locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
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
import {{ encodeBlocks }} from {json.dumps((REPO / "web" / "dxt.js").as_uri())};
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

    def test_strided_non_contiguous_inputs_match_reference(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        from unittest.mock import patch

        rng = np.random.default_rng(4242)
        base = rng.integers(0, 256, (16, 24, 4), dtype=np.uint8)
        cases = [
            ("reversed", base[::-1], 24, 16),
            ("transposed", base.transpose(1, 0, 2), 16, 24),
            ("reversed-memoryview", memoryview(base[::-1]), 24, 16),
        ]

        class _NodeDxt:
            @staticmethod
            def encode(src_mv, w, h, fmt, dst_mv):
                assert src_mv.c_contiguous and src_mv.format == "B" and src_mv.ndim == 1
                script = f"""
import {{ encodeBlocks }} from {json.dumps((REPO / "web" / "dxt.js").as_uri())};
import {{ readFileSync }} from 'node:fs';
const input = readFileSync(0);
const dst = new Uint8Array({dst_mv.nbytes});
encodeBlocks(input, {w}, {h}, {json.dumps(fmt)}, dst);
process.stdout.write(dst);
"""
                r = subprocess.run([node, "--input-type=module", "-e", script], input=src_mv.tobytes(),
                                   capture_output=True, check=True)
                dst_mv[:] = r.stdout

        for label, inp, w, h in cases:
            contig_bytes = np.ascontiguousarray(np.asarray(inp)).tobytes()
            ref_bc1 = texture_codecs.compress_bc1(contig_bytes, w, h)
            ref_bc3 = texture_codecs.compress_bc3(contig_bytes, w, h)
            # Pure-NumPy path on non-contiguous input.
            self.assertEqual(texture_codecs.compress_bc1(inp, w, h), ref_bc1, f"numpy bc1 {label}")
            self.assertEqual(texture_codecs.compress_bc3(inp, w, h), ref_bc3, f"numpy bc3 {label}")
            # JS DXT path on non-contiguous input.
            with patch.object(texture_codecs, "rubinite_dxt", _NodeDxt):
                self.assertEqual(texture_codecs.compress_bc1(inp, w, h), ref_bc1, f"js bc1 {label}")
                self.assertEqual(texture_codecs.compress_bc3(inp, w, h), ref_bc3, f"js bc3 {label}")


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

    def plan(self, build="Steam build 1"):
        # The site's build, as the page passes it: base-manifest.json's (plan.json is encrypted until this check).
        return build

    def test_the_pinned_build(self):
        self.assertEqual(self.builder.inspect(self.root, self.pack, self.plan()), {"ok": True, "build": "Steam build 1"})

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


class SiteBuild(unittest.TestCase):
    """stage_web.py stages only from the newest build the game pack pins (the last entry of game.builds)."""

    def setUp(self):
        self.stage_web = _stage_web()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Rubinite_Data" / "Managed").mkdir(parents=True)
        files = {"Rubinite.exe": b"exe", "Rubinite_Data/Managed/Assembly-CSharp.dll": b"asm"}
        for rel, data in files.items():
            (self.root / rel).write_bytes(data)
        sha = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
        self.this = {"name": "Steam build 1", "binary": sha["Rubinite.exe"],
                     "files": {"Rubinite_Data/Managed/Assembly-CSharp.dll": sha["Rubinite_Data/Managed/Assembly-CSharp.dll"]}}
        self.other = {"name": "Steam build 2", "binary": "0" * 64, "files": dict(self.this["files"])}

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self, *builds):
        return {"game": {"binary": "Rubinite.exe", "builds": list(builds)}}

    def test_newest(self):
        self.assertEqual(self.stage_web.site_build(self.root, self.manifest(self.other, self.this)), "Steam build 1")

    def test_an_older_pinned_build_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            self.stage_web.site_build(self.root, self.manifest(self.this, self.other))
        self.assertIn("Steam build 2", str(cm.exception))


class EncryptedBase(unittest.TestCase):
    """stage_web.py's encryption of the base (docs/web-builder.md, "Encrypted base"), with Radical's base_crypto.py."""

    def setUp(self):
        self.stage_web = _stage_web()
        radical = self.stage_web.locate.radical(needs=("web_builder",), exe=False)
        sys.path.insert(0, str(radical / "tools" / "web-builder"))
        import base_crypto

        self.bc = base_crypto
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_key_files_are_the_pinned_managed_dlls(self):
        gp = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        build = gp["game"]["builds"][0]
        files = self.stage_web.key_files(REPO / "recovered" / "game-pack.json", build["name"])
        self.assertIn("Rubinite_Data/Managed/Assembly-CSharp.dll", files)
        self.assertEqual(files, sorted(files))
        self.assertTrue(all(f.startswith("Rubinite_Data/Managed/") and f.endswith(".dll") for f in files))
        self.assertNotIn("Rubinite_Data/globalgamemanagers", files)

    def test_the_game_derived_files_are_encrypted(self):
        gp = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        build = gp["game"]["builds"][0]
        game = self.root / "game"
        for rel in self.stage_web.key_files(REPO / "recovered" / "game-pack.json", build["name"]):
            (game / rel).parent.mkdir(parents=True, exist_ok=True)
            (game / rel).write_bytes(rel.encode())
        base = self.root / "base"
        files = {"eboot.bin": b"code" * 1000, "shader-cache.bin": b"gxp", "plan.json": b"{}", "first-use.txt": b"x",
                 "param.sfo": b"sfo", "cg/sprite.frag.cg": b"cg", "game-pack.json": b"{}"}
        manifest = {"format": 1, "files": []}
        for rel, data in files.items():
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_bytes(data)
            manifest["files"].append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        done = self.stage_web.encrypt_base(base, manifest, game, build["name"], self.bc)
        self.assertEqual(sorted(done), ["eboot.bin", "first-use.txt", "plan.json", "shader-cache.bin"])
        for rel in done:
            self.assertFalse((base / rel).exists())
            self.assertTrue((base / (rel + ".enc")).is_file())
        for rel in ("param.sfo", "cg/sprite.frag.cg", "game-pack.json"):
            self.assertTrue((base / rel).is_file())
        master, check = self.bc.derive_key_from_files(game, manifest["encryption"]["key_files"])
        self.bc.check_key(check, manifest["encryption"]["key_check"])
        self.assertEqual(self.bc.decrypt_base_file(base, manifest, "eboot.bin", master), files["eboot.bin"])
        (game / "Rubinite_Data/Managed/Assembly-CSharp.dll").write_bytes(b"another build")
        _, wrong = self.bc.derive_key_from_files(game, manifest["encryption"]["key_files"])
        with self.assertRaises(self.bc.CryptoError):
            self.bc.check_key(wrong, manifest["encryption"]["key_check"])


class AtlasCompactGuardInWebStaging(unittest.TestCase):
    """stage_web.make_plan explicitly rejects atlas-compacted packs, even when every compacted file was also stripped."""

    def test_refuses_compacted_pack_even_with_only_combined_stripped_entries(self):
        stage_web = _stage_web()
        sys.path.insert(0, str(REPO / "scripts"))
        import locate

        locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
        import subst

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            game = root / "game"
            (game / "Rubinite_Data").mkdir(parents=True)
            (game / "Rubinite_Data" / "sharedassets9.assets").write_bytes(b"orig")
            staged = root / "staged"
            staged.mkdir()
            pack = root / "pack"
            pack.mkdir()

            # Build a pack whose texture uses `.compact.resS` while staging.json has compacted=[] (combined stripped).
            w = subst.Writer("Steam build 1", lz4=False)
            info = subst.AssetInfo(
                name="t", width=4, height=4, texture_format=4, mip_count=1, complete_image_size=64,
                data_kind=subst.STREAM, stream_path="sharedassets9.assets.compact.resS", data_offset=0,
                data_size=64, source_sha256=b"\x02" * 32,
            )
            w.add("sharedassets9.assets", 1, info, subst.RGBA8, 4, 4, 1, b"\0" * 64)
            manifest = w.write(pack)
            digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
            staging_base = {
                "build": "Steam build 1",
                "manifest_sha256": digest,
                "streams": [],
                "video": [],
                "stripped": [{
                    "name": "sharedassets9.assets",
                    "size": 4,
                    "sha256": hashlib.sha256(b"orig").hexdigest(),
                    "stripped_size": 4,
                    "stripped_sha256": hashlib.sha256(b"cut!").hexdigest(),
                }],
                "trimmed": [],
                "compacted": [],
                "atlas_compact": {"textures_compacted": 1, "written_serialized": ["sharedassets9.assets"]},
            }
            (pack / "staging.json").write_text(json.dumps(staging_base), encoding="utf-8")
            with self.assertRaises(SystemExit) as cm:
                stage_web.make_plan(staged, game, pack, "Steam build 1", subst, {"size": 0, "sha256": "0" * 64})
            self.assertIn("--no-atlas-compact", str(cm.exception))

            # Even if atlas_compact metadata is stripped from staging.json, `.compact.resS` in manifest.bin is caught.
            del staging_base["atlas_compact"]
            (pack / "staging.json").write_text(json.dumps(staging_base), encoding="utf-8")
            with self.assertRaises(SystemExit) as cm2:
                stage_web.make_plan(staged, game, pack, "Steam build 1", subst, {"size": 0, "sha256": "0" * 64})
            self.assertIn("--no-atlas-compact", str(cm2.exception))


class TestBaseBundleAndPages(unittest.TestCase):
    """Release bundling, base validation, destination safeguards, and GitHub Pages site assembly."""

    @classmethod
    def setUpClass(cls):
        cls.stage_web = _stage_web()
        cls.radical = cls.stage_web.locate.radical(needs=("web_builder",), exe=False)
        wb_dir = str(cls.radical / "tools" / "web-builder")
        if wb_dir not in sys.path:
            sys.path.insert(0, wb_dir)
        import base_crypto

        cls.bc = base_crypto

    def _make_encrypted_base(self, root: Path) -> Path:
        base = root / "base"
        base.mkdir(parents=True, exist_ok=True)
        game = root / "steam"
        gp_path = REPO / "recovered" / "game-pack.json"
        gp = json.loads(gp_path.read_text(encoding="utf-8"))
        build_name = gp["game"]["builds"][-1]["name"]
        kfiles = self.stage_web.key_files(gp_path, build_name)
        for idx, rel in enumerate(kfiles):
            p = game / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(f"managed-dll-{idx}".encode("ascii"))

        manifest = {
            "format": 1,
            "title_id": "RUBI00001",
            "aot_backend": "dn2cpp",
            "layout": "app0",
            "build": build_name,
            "provenance": {
                "vpk_sha256": "b" * 64,
                "radical_sources": "c" * 64,
            },
            "web": {"version": "v0.1.0-test", "stale_radical": False},
            "files": [],
        }

        def add_file(rel: str, data: bytes):
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            manifest["files"].append({
                "path": rel,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })

        for rel in self.stage_web.REQUIRED_ENCRYPTED_BASE_FILES:
            add_file(rel, f"secret-{rel}".encode("ascii"))
        add_file("shader-cache.bin", b"shader-blob-bytes")

        # Build valid pre-decryption plaintext inputs (livearea.json + store/*, game-pack.json, trophies.json + zip).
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

        plain_payloads = {
            "game-pack.json": gp_path.read_bytes(),
            "livearea.json": (json.dumps(la_cfg) + "\n").encode("utf-8"),
            "trophies.json": trophies_json,
            "trophy_icons.zip": trophy_icons_zip,
        }
        for rel in self.stage_web.REQUIRED_PLAIN_BASE_FILES:
            add_file(rel, plain_payloads.get(rel, f"plain-{rel}".encode("ascii")))
        for name, blob in sorted(store_blobs.items()):
            add_file(f"store/{name}", blob)

        self.stage_web.encrypt_base(base, manifest, game, build_name, self.bc)
        (base / "base-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return base

    def test_pack_verify_and_extract_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_encrypted_base(root)
            bundle = root / "out" / "rubinite-web-base.tar.gz"
            info1 = self.stage_web.pack_base_bundle(base, bundle, radical_root=self.radical)
            digest1 = info1["sha256"]
            self.assertTrue(bundle.is_file())
            sha_file = Path(info1["sha256_file"])
            self.assertTrue(sha_file.is_file())

            # Packing twice produces byte-identical archives (deterministic mtime/order).
            bundle2 = root / "out" / "rubinite-web-base-2.tar.gz"
            info2 = self.stage_web.pack_base_bundle(base, bundle2, radical_root=self.radical)
            self.assertEqual(digest1, info2["sha256"])

            # Verify and extract with .sha256 sidecar.
            dest = root / "site" / "web" / "base"
            manifest = self.stage_web.verify_and_extract_base_bundle(
                bundle, dest, sha256_file=sha_file, radical_root=self.radical,
            )
            self.assertEqual(manifest["title_id"], "RUBI00001")
            self.assertEqual(manifest["aot_backend"], "dn2cpp")
            self.assertTrue((dest / "eboot.bin.enc").is_file())
            self.assertFalse((dest / "eboot.bin").exists())

            # Browser web/vpk.js readBaseManifest must accept the same manifest.
            node = shutil.which("node")
            if node:
                vpk_url = (REPO / "web" / "vpk.js").as_uri()
                manifest_json = json.dumps(manifest)
                script = (
                    f"import {{ readBaseManifest }} from {json.dumps(vpk_url)};\n"
                    f"const out = readBaseManifest({manifest_json});\n"
                    f"if (out.titleId !== 'RUBI00001' || out.build !== {json.dumps(manifest['build'])}) process.exit(2);\n"
                    f"console.log('VPK_JS_OK');\n"
                )
                r = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
                self.assertEqual(r.returncode, 0, f"stdout={r.stdout}\nstderr={r.stderr}")
                self.assertEqual(r.stdout.strip(), "VPK_JS_OK")

            # Re-extracting over an existing staged base directory (has base-manifest.json) succeeds.
            self.stage_web.verify_and_extract_base_bundle(
                bundle, dest, sha256_file=sha_file, radical_root=self.radical,
            )

            # Bad sidecar hash is rejected and leaves existing dest intact.
            bad_sha = root / "bad.sha256"
            bad_sha.write_text("0" * 64 + "  rubinite-web-base.tar.gz\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.stage_web.verify_and_extract_base_bundle(
                    bundle, dest, sha256_file=bad_sha, radical_root=self.radical,
                )
            self.assertTrue((dest / "base-manifest.json").is_file())

    def test_validate_base_rejects_unencrypted_extra_missing_and_il2cpp(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_encrypted_base(root)
            self.stage_web.validate_base_dir(base, radical_root=self.radical)

            # Extra unmanifested file on disk is rejected.
            extra = base / "stray.txt"
            extra.write_bytes(b"oops")
            with self.assertRaisesRegex(ValueError, "unexpected files"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            extra.unlink()

            mpath = base / "base-manifest.json"
            orig = mpath.read_text(encoding="utf-8")

            # Unlisted plaintext file outside the allowlist is rejected.
            m = json.loads(orig)
            extra_plain = base / "secret-extra.json"
            extra_plain.write_bytes(b"{}")
            m["files"].append({"path": "secret-extra.json", "size": 2, "sha256": hashlib.sha256(b"{}").hexdigest()})
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must be encrypted"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            extra_plain.unlink()

            # Missing build or provenance is rejected.
            m = json.loads(orig)
            del m["provenance"]
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "provenance"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

            m = json.loads(orig)
            del m["build"]
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "build"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

            # Wrong-case required filename (Param.sfo instead of param.sfo) is rejected.
            m = json.loads(orig)
            for e in m["files"]:
                if e["path"] == "param.sfo":
                    e["path"] = "Param.sfo"
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must be encrypted|missing required base files"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

            # Unencrypted Shader-Cache variant in manifest is rejected.
            m = json.loads(orig)
            sc = base / "Shader-Cache.extra.bin"
            sc.write_bytes(b"plain")
            m["files"].append({"path": "Shader-Cache.extra.bin", "size": 5, "sha256": hashlib.sha256(b"plain").hexdigest()})
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must be encrypted"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            sc.unlink()

            # Unencrypted eboot.bin is rejected.
            m = json.loads(orig)
            for e in m["files"]:
                if e["path"] == "eboot.bin":
                    del e["encrypted"]
            (base / "eboot.bin").write_bytes(b"x" * next(e["size"] for e in m["files"] if e["path"] == "eboot.bin"))
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must be encrypted"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            (base / "eboot.bin").unlink()

            # Non-RWEB .enc payload with matching sha256 is rejected.
            m = json.loads(orig)
            eboot_enc = base / "eboot.bin.enc"
            saved_eboot_enc = eboot_enc.read_bytes()
            fake_enc = b"NOTRWEB!" + b"\x00" * (len(saved_eboot_enc) - 8)
            eboot_enc.write_bytes(fake_enc)
            for e in m["files"]:
                if e["path"] == "eboot.bin":
                    e["encrypted"]["size"] = len(fake_enc)
                    e["encrypted"]["sha256"] = hashlib.sha256(fake_enc).hexdigest()
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "RWEB"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            eboot_enc.write_bytes(saved_eboot_enc)

            # il2cpp_data/ entry is rejected.
            m = json.loads(orig)
            m["files"].append({"path": "il2cpp_data/Metadata/global-metadata.dat", "size": 1, "sha256": "a" * 64})
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "il2cpp_data"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

            # Missing required LiveArea store artwork is rejected.
            m = json.loads(orig)
            m["files"] = [e for e in m["files"] if e["path"] != "store/hero.jpg"]
            hero = base / "store" / "hero.jpg"
            saved_hero = hero.read_bytes()
            hero.unlink()
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "LiveArea store images"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            hero.write_bytes(saved_hero)

            # Reordered encryption.key_files is rejected (browser derives key in manifest order).
            m = json.loads(orig)
            m["encryption"]["key_files"] = list(reversed(m["encryption"]["key_files"]))
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "key_files"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

            # Invalid trophies.json (non-object or rejected by rubinite_trophies.build_trp_from_web_base) is rejected.
            tpath = base / "trophies.json"
            saved_trophies = tpath.read_bytes()
            for bad_trophies in (
                b"[]",
                json.dumps({
                    "format": 1,
                    "np_comm_id": "RUBI00001_00",
                    "trophies": [{"id": 1, "api_name": "Achievement_01", "ttype": "B", "name": "One", "detail": "Only one"}],
                }).encode("utf-8"),
            ):
                m = json.loads(orig)
                tpath.write_bytes(bad_trophies)
                for e in m["files"]:
                    if e["path"] == "trophies.json":
                        e["size"] = len(bad_trophies)
                        e["sha256"] = hashlib.sha256(bad_trophies).hexdigest()
                mpath.write_text(json.dumps(m), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "invalid trophy assets"):
                    self.stage_web.validate_base_dir(base, radical_root=self.radical)
            tpath.write_bytes(saved_trophies)

            # Stale Radical base is rejected by default (release validation) but allowed when opt-in.
            m = json.loads(orig)
            m["web"] = {"version": "test", "stale_radical": True}
            mpath.write_text(json.dumps(m), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "stale Radical"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)
            self.stage_web.validate_base_dir(base, allow_stale_radical=True, radical_root=self.radical)

            # Corrupted ciphertext byte is rejected.
            mpath.write_text(orig, encoding="utf-8")
            eboot_enc.write_bytes(bytes([saved_eboot_enc[0] ^ 0xFF]) + saved_eboot_enc[1:])
            with self.assertRaisesRegex(ValueError, "sha256"):
                self.stage_web.validate_base_dir(base, radical_root=self.radical)

    def test_verify_bundle_rejects_traversal_symlink_and_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / "dest"

            def make_tar(path: Path, members):
                with open(path, "wb") as raw_fh:
                    with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz:
                        with tarfile.open(fileobj=gz, mode="w") as tf:
                            for info, data in members:
                                tf.addfile(info, io.BytesIO(data) if data is not None else None)

            # Path traversal
            t_trav = root / "trav.tar.gz"
            info = tarfile.TarInfo(name="../escape.txt")
            info.size = 3
            make_tar(t_trav, [(info, b"bad")])
            with self.assertRaisesRegex(ValueError, "unsafe archive member"):
                self.stage_web.verify_and_extract_base_bundle(t_trav, dest, radical_root=self.radical)

            # Symlink member
            t_sym = root / "sym.tar.gz"
            sinfo = tarfile.TarInfo(name="link.txt")
            sinfo.type = tarfile.SYMTYPE
            sinfo.linkname = "base-manifest.json"
            make_tar(t_sym, [(sinfo, None)])
            with self.assertRaisesRegex(ValueError, "non-regular archive member"):
                self.stage_web.verify_and_extract_base_bundle(t_sym, dest, radical_root=self.radical)

            # Case-folded duplicate archive members
            t_dup = root / "dup.tar.gz"
            i1 = tarfile.TarInfo(name="param.sfo")
            i1.size = 1
            i2 = tarfile.TarInfo(name="PARAM.SFO")
            i2.size = 1
            make_tar(t_dup, [(i1, b"a"), (i2, b"b")])
            with self.assertRaisesRegex(ValueError, "duplicate archive member"):
                self.stage_web.verify_and_extract_base_bundle(t_dup, dest, radical_root=self.radical)

    def test_destination_safeguards_and_cli_stale_bundle_refusal(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = self._make_encrypted_base(root)
            bundle = root / "rubinite-web-base.tar.gz"
            self.stage_web.pack_base_bundle(base, bundle, radical_root=self.radical)

            # Protected directories (cwd / repo root) must be refused.
            with self.assertRaisesRegex(ValueError, "protected directory"):
                self.stage_web.assemble_site(Path("."), radical_root=self.radical)
            with self.assertRaisesRegex(ValueError, "protected directory"):
                self.stage_web.assemble_site(REPO, radical_root=self.radical)
            with self.assertRaisesRegex(ValueError, "protected directory"):
                self.stage_web.verify_and_extract_base_bundle(bundle, Path("."), radical_root=self.radical)

            # Arbitrary non-empty directory without site/base markers must be refused and preserved.
            unrelated = root / "important-user-data"
            unrelated.mkdir()
            sentinel = unrelated / "keep.txt"
            sentinel.write_text("do not delete", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "without expected markers"):
                self.stage_web.assemble_site(unrelated, radical_root=self.radical)
            with self.assertRaisesRegex(ValueError, "without expected markers"):
                self.stage_web.verify_and_extract_base_bundle(bundle, unrelated, radical_root=self.radical)
            self.assertTrue(sentinel.is_file())

            # Parent Windows junction or symlink redirecting to a staged directory must be refused.
            real_parent = root / "real-parent"
            real_site = real_parent / "site"
            self.stage_web.assemble_site(real_site, radical_root=self.radical)
            link_parent = root / "link-parent"
            created_link = False
            if os.name == "nt":
                r = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_parent), str(real_parent)],
                    capture_output=True, text=True, check=False,
                )
                created_link = r.returncode == 0
            else:
                link_parent.symlink_to(real_parent, target_is_directory=True)
                created_link = True
            self.assertTrue(created_link, "failed to create parent directory link/junction for safeguard test")
            try:
                with self.assertRaisesRegex(ValueError, "symlink or reparse point"):
                    self.stage_web.assemble_site(link_parent / "site", radical_root=self.radical)
                with self.assertRaisesRegex(ValueError, "symlink or reparse point"):
                    self.stage_web.verify_and_extract_base_bundle(bundle, link_parent / "base", radical_root=self.radical)
            finally:
                if link_parent.exists() or link_parent.is_symlink():
                    os.rmdir(link_parent) if os.name == "nt" else link_parent.unlink()

            # --bundle with --allow-stale-radical must fail immediately before staging touches disk.
            with self.assertRaises(SystemExit) as cm:
                self.stage_web.main([
                    "--staged", str(root / "nonexistent-staged"),
                    "--bundle", str(root / "out.tar.gz"),
                    "--allow-stale-radical",
                ])
            self.assertIn("allow-stale-radical", str(cm.exception))

    def test_assemble_site_creates_clean_ui_without_base(self):
        with tempfile.TemporaryDirectory() as td:
            site = Path(td) / "site"
            self.stage_web.assemble_site(site, radical_root=self.radical)
            self.assertTrue((site / "index.html").is_file())
            self.assertTrue((site / ".nojekyll").is_file())
            self.assertTrue((site / "web" / "index.html").is_file())
            self.assertTrue((site / "web" / "favicon.svg").is_file())
            self.assertTrue((site / "web" / "base_crypto.js").is_file())
            self.assertTrue((site / "web" / "py" / "packages.zip").is_file())
            self.assertTrue((site / "web" / "py" / "files.json").is_file())
            self.assertFalse((site / "web" / "base").exists())
            # Re-assembling over an already-assembled site directory succeeds cleanly.
            self.stage_web.assemble_site(site, radical_root=self.radical)
            self.assertTrue((site / "web" / "index.html").is_file())
            self.assertTrue((site / "web" / "dxt.js").is_file())


class TestParallelBuild(unittest.TestCase):
    """Sharded sprite audit, LPT work partitioning, merge_parts parity/cleanup, MemoryError propagation,
    and single-read strip_inline."""

    @classmethod
    def setUpClass(cls):
        cls.stage_web = _stage_web()
        sys.path.insert(0, str(REPO / "scripts"))
        import locate

        locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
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
        for rel in ("web/app.js", "web/worker.js", "web/pyrun.js", "web/dxt.js", "web/vpk.js",
                    "scripts/vita/web_headless.mjs"):
            r = subprocess.run([node, "--check", str(REPO / rel)], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr}")

    def test_stage_web_includes_dxt_js(self):
        self.assertIn("dxt.js", self.stage_web.WEB_FILES)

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
        plan = {
            "data": [
                {"path": "big.assets", "how": "stripped", "source_size": 200 << 20},
                {"path": "events.json", "how": "events"},
                {"path": "skins.tsv", "how": "skins"},
                {"path": "video/videos.tsv", "how": "videos"},
                {"path": "Master.bank", "how": "game", "size": 100 << 20},
            ],
            "texture_pack": {
                "fields": ["file", "path_id", "data_size"],
                "records": [
                    ["big.assets", 1, 100 << 20],
                    ["big.assets", 2, 100 << 20],
                    ["mid.assets", 3, 250 << 20],
                    ["small.assets", 4, 20 << 20],
                ],
            },
        }
        groups = self.builder.split_work(plan, 3)
        self.assertEqual(len(groups), 3)
        all_files = [f for g in groups for f in g["files"]]
        all_tables = [t for g in groups for t in g["tables"]]
        self.assertEqual(sorted(all_files), ["big.assets", "mid.assets", "small.assets"])
        self.assertEqual(sorted(all_tables), ["events", "skins", "videos"])
        # Single worker gets everything.
        one = self.builder.split_work(plan, 1)
        self.assertEqual(sorted(one[0]["files"]), ["big.assets", "mid.assets", "small.assets"])
        self.assertEqual(sorted(one[0]["tables"]), ["events", "skins", "videos"])

    def test_merge_matches_serial_and_rejects_missing_duplicate_or_damaged_parts(self):
        pack = {
            "fields": ["file", "path_id"],
            "records": [["b.assets", 2], ["a.assets", 1]],
        }
        plan = {"build": "Steam build 27284952", "texture_pack": pack}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial = self.subst.Writer(plan["build"])
            for i, (name, pid) in enumerate(pack["records"]):
                pixels = bytes([pid] * 256) if i else bytes(range(256))
                readable = bool(i == 0)
                asset = self.subst.AssetInfo(
                    name, 8, 8, 4, 1, len(pixels), self.subst.INLINE, None, 0, len(pixels),
                    hashlib.sha256(pixels).digest(), readable=readable,
                )
                part = self.subst.Writer(plan["build"])
                for writer in (serial, part):
                    writer.add(name, pid, asset, self.subst.RGBA8, 8, 8, 1, pixels, approved_readable=readable)
                part.write(root / f"source-{1 - i}")
            serial.write(root / "serial")

            def merge(n, damage=False):
                for i in range(n):
                    shutil.copytree(root / f"source-{i % 2}", root / f"part-{i}", dirs_exist_ok=True)
                if damage:
                    (root / "part-0" / self.subst.CONTAINER).write_bytes(b"damaged")
                return self.builder.merge_parts(plan, root, n, lambda *_: None)

            msha, stats = merge(2)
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
            shutil.copy2(radical / "tools" / "web-builder" / "base_crypto.js", tmp / "base_crypto.js")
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
