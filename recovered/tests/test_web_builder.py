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


def _stage_web():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_stage_web", REPO / "scripts" / "vita" / "stage_web.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


if __name__ == "__main__":
    unittest.main()
