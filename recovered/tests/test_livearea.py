"""Tests for Rubinite's PS Vita LiveArea recipe (`recovered/livearea.json`) and generator (`tools/rubinite_livearea.py`).

Uses synthetic in-memory images and mock HTTP responses: no network access or game install is needed.
"""

import hashlib
import io
import json
import shutil
import struct
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools"))

import locate  # noqa: E402
locate.radical_tools("web-builder", exe=False, needs=("web_builder",))
import livearea  # noqa: E402
import rubinite_livearea  # noqa: E402


def _make_jpeg_bytes(size, base_rgb):
    w, h = size
    im = Image.new("RGB", (w, h), base_rgb)
    draw = ImageDraw.Draw(im)
    # Paint varied colored shapes so median-cut + k-means exercises a rich 256-color palette.
    for i in range(0, w, max(1, w // 12)):
        draw.rectangle([i, 0, min(w - 1, i + w // 24), h - 1], fill=((base_rgb[0] + i * 3) % 256, 40, (200 - i) % 256))
    draw.ellipse([w // 6, h // 6, (5 * w) // 6, (5 * h) // 6], fill=(235, 130, 165))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _make_logo_png_bytes(size=(1280, 720)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rectangle([100, 260, size[0] - 100, 460], fill=(245, 245, 245, 255))
    draw.line([(60, 360), (size[0] - 60, 360)], fill=(220, 20, 40, 255), width=16)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_sfo(entries):
    keys = bytearray()
    datas = bytearray()
    index = bytearray()
    for key, val in entries:
        k_off = len(keys)
        keys += key.encode("ascii") + b"\x00"
        raw = val.encode("utf-8") + b"\x00"
        max_len = (len(raw) + 3) & ~3
        d_off = len(datas)
        datas += raw.ljust(max_len, b"\x00")
        index += struct.pack("<HHIII", k_off, 0x0204, len(raw), max_len, d_off)
    while len(keys) & 3:
        keys += b"\x00"
    key_off = 20 + len(index)
    data_off = key_off + len(keys)
    head = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, key_off, data_off, len(entries))
    return bytes(head + index + keys + datas)


def _read_sfo_strings(data):
    _magic, _ver, key_off, data_off, count = struct.unpack_from("<4sIIII", data, 0)
    out = {}
    for i in range(count):
        koff, fmt, dlen, _dmax, doff = struct.unpack_from("<HHIII", data, 20 + i * 16)
        kend = data.index(b"\x00", key_off + koff)
        key = data[key_off + koff:kend].decode("ascii")
        if fmt == 0x0204:
            out[key] = data[data_off + doff:data_off + doff + dlen].rstrip(b"\x00").decode("utf-8")
    return out


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LiveAreaConfigTest(unittest.TestCase):
    def test_shipped_config_is_valid(self):
        cfg = rubinite_livearea.load_config()
        self.assertEqual(cfg["steam_app_id"], 1845250)
        self.assertGreaterEqual(cfg["kmeans"], 1)
        self.assertEqual(set(cfg["sources"]), {"capsule.jpg", "library.jpg", "hero.jpg", "logo_2x.png"})
        self.assertEqual(set(cfg["images"]), {"icon0.png", "bg0.png", "startup.png", "pic0.png"})
        self.assertEqual(cfg["images"]["icon0.png"]["source"], "library.jpg")
        self.assertEqual(len(cfg["images"]["icon0.png"]["crop"]), 4)
        self.assertEqual(cfg["images"]["bg0.png"]["source"], "hero.jpg")
        self.assertEqual(cfg["images"]["startup.png"]["source"], "logo_2x.png")
        self.assertAlmostEqual(cfg["images"]["startup.png"]["logo"], 0.92)
        self.assertEqual(cfg["images"]["pic0.png"]["source"], "capsule.jpg")

    def test_config_rejects_bad_entries(self):
        base = json.loads(rubinite_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        tmp = Path(tempfile.mkdtemp(prefix="rub-la-cfg-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        def write_and_load(doc):
            p = tmp / "livearea.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            return rubinite_livearea.load_config(p)

        bad_cases = [
            {"steam_app_id": "1845250"},
            {"kmeans": -1},
            {"sources": {"library.jpg": ["library_600x900_2x.jpg", "not-hex"]}},
            {"sources": {"../escape.jpg": ["x.jpg", "a" * 64]}},
            {"images": {"icon0.png": {"source": "missing.jpg"}}},
            {"images": {**base["images"], "startup.png": {"source": "logo_2x.png", "logo": 0.9, "crop": [0, 0, 10, 10]}}},
            {"images": {**base["images"], "startup.png": {"source": "logo_2x.png", "logo": 1.5}}},
            {"images": {**base["images"], "icon0.png": {"source": "library.jpg", "crop": [100, 0, 50, 50]}}},
        ]
        for patch in bad_cases:
            doc = dict(base)
            doc.update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                write_and_load(doc)


class LiveAreaComposeAndFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rub-la-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.synth_bytes = {
            "capsule.jpg": _make_jpeg_bytes((616, 353), (90, 20, 45)),
            "library.jpg": _make_jpeg_bytes((600, 900), (110, 25, 40)),
            "hero.jpg": _make_jpeg_bytes((1920, 620), (45, 15, 55)),
            "logo_2x.png": _make_logo_png_bytes((1280, 720)),
        }
        base = json.loads(rubinite_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        for local_name, payload in self.synth_bytes.items():
            remote_name = base["sources"][local_name][0]
            base["sources"][local_name] = [remote_name, hashlib.sha256(payload).hexdigest()]
        self.cfg_path = self.tmp / "livearea.json"
        self.cfg_path.write_text(json.dumps(base), encoding="utf-8")
        self.cfg = rubinite_livearea.load_config(self.cfg_path)

    def test_sizes_formats_palette_constraints_and_determinism(self):
        files_a = rubinite_livearea.make_livearea_files(self.synth_bytes, self.cfg, log=None)
        files_b = rubinite_livearea.make_livearea_files(self.synth_bytes, self.cfg, log=None)

        self.assertEqual(set(files_a), {"icon0.png", "bg0.png", "startup.png", "pic0.png", "template.xml"})
        # Deterministic byte-for-byte across repeated invocations.
        for name in sorted(files_a):
            self.assertEqual(files_a[name], files_b[name], f"{name} output is not deterministic")

        # Exact Vita dimensions, 8-bit indexed palette, non-interlaced, and tRNS constraints.
        expected = {
            "icon0.png": ((128, 128), False),
            "bg0.png": ((840, 500), False),
            "startup.png": ((280, 158), True),
            "pic0.png": ((960, 544), False),
        }
        for name, (size, want_trns) in expected.items():
            info = livearea.inspect_png(files_a[name])
            self.assertEqual((info["width"], info["height"]), size, name)
            self.assertEqual(info["color_type"], 3, name)
            self.assertEqual(info["bit_depth"], 8, name)
            self.assertEqual(info["interlace"], 0, name)
            self.assertEqual(info["has_trns"], want_trns, name)

        # template.xml matches Radical's a1 template and validates as a complete VPK map.
        self.assertEqual(files_a["template.xml"], livearea.TEMPLATE_XML.encode("utf-8"))
        vpk_map = {livearea.FLAT_LIVEAREA_MAP[k]: v for k, v in files_a.items()}
        self.assertEqual(len(livearea.validate_livearea(vpk_map)), 5)

    def test_crop_out_of_bounds_and_empty_logo_fail_closed(self):
        bad_cfg = rubinite_livearea.load_config(self.cfg_path)
        bad_cfg["images"]["icon0.png"]["crop"] = [0, 0, 700, 700]
        with self.assertRaises(ValueError):
            rubinite_livearea.make_livearea_files(self.synth_bytes, bad_cfg, log=None)

        blank_logo = io.BytesIO()
        Image.new("RGBA", (128, 64), (0, 0, 0, 0)).save(blank_logo, format="PNG")
        bad_sources = dict(self.synth_bytes, **{"logo_2x.png": blank_logo.getvalue()})
        with self.assertRaises(ValueError):
            rubinite_livearea.make_livearea_files(bad_sources, self.cfg, log=None)

    def test_fetch_sources_verifies_hashes_caches_and_falls_back(self):
        remote_to_bytes = {
            self.cfg["sources"][k][0]: v for k, v in self.synth_bytes.items()
        }
        seen_urls = []

        def fake_opener(req, timeout=20):
            url = req.full_url
            seen_urls.append(url)
            # Fail primary CDN on hero.jpg to exercise fallback CDN.
            if "cdn.akamai.steamstatic.com" in url and url.endswith("/library_hero.jpg"):
                raise urllib.error.URLError("simulated primary outage")
            fname = url.rsplit("/", 1)[-1]
            return _FakeResponse(remote_to_bytes[fname])

        cache_dir = self.tmp / "store"
        paths = rubinite_livearea.fetch_sources(self.cfg, cache_dir, log=None, opener=fake_opener)
        self.assertEqual(set(paths), set(self.synth_bytes))
        self.assertEqual(len(seen_urls), 5)  # 4 downloads + 1 fallback retry

        # Second call reuses verified cached files with zero network requests.
        seen_urls.clear()
        rubinite_livearea.fetch_sources(self.cfg, cache_dir, log=None, opener=fake_opener)
        self.assertEqual(seen_urls, [])

        # Corrupt cached file is discarded and re-fetched.
        (cache_dir / "capsule.jpg").write_bytes(b"corrupt")
        rubinite_livearea.fetch_sources(self.cfg, cache_dir, log=None, opener=fake_opener)
        self.assertEqual(len(seen_urls), 1)
        self.assertEqual((cache_dir / "capsule.jpg").read_bytes(), self.synth_bytes["capsule.jpg"])

        # Mismatched remote hash fails closed.
        def bad_hash_opener(req, timeout=20):
            return _FakeResponse(b"wrong-content")

        with self.assertRaises(RuntimeError):
            rubinite_livearea.fetch_sources(self.cfg, self.tmp / "bad-store", log=None, opener=bad_hash_opener)

    def test_build_and_pack_vpk_preserves_param_sfo_and_validates_sce_sys(self):
        remote_to_bytes = {
            self.cfg["sources"][k][0]: v for k, v in self.synth_bytes.items()
        }
        opener = lambda req, timeout=20: _FakeResponse(remote_to_bytes[req.full_url.rsplit("/", 1)[-1]])

        out_dir = self.tmp / "livearea"
        rubinite_livearea.build_livearea(
            out_dir=out_dir,
            config_path=self.cfg_path,
            store_dir=self.tmp / "store",
            log=None,
            opener=opener,
        )

        vpk_in = self.tmp / "in.vpk"
        vpk_out = self.tmp / "out.vpk"
        sfo_bytes = _make_sfo([("TITLE_ID", "RUBI00001"), ("TITLE", "Rubinite"), ("STITLE", "Rubinite")])
        with zipfile.ZipFile(vpk_in, "w") as zf:
            zf.writestr("eboot.bin", b"FAKE-EBOOT")
            zf.writestr("sce_sys/param.sfo", sfo_bytes)
            zf.writestr("radical-game.txt", "title_id RUBI00001\ntitle Rubinite\nshort_title Rubinite\n")

        digests = livearea.pack_vpk_livearea(vpk_in, out_dir, out_vpk=vpk_out)
        self.assertEqual(
            set(digests),
            {
                "sce_sys/icon0.png",
                "sce_sys/pic0.png",
                "sce_sys/livearea/contents/bg0.png",
                "sce_sys/livearea/contents/startup.png",
                "sce_sys/livearea/contents/template.xml",
            },
        )
        with zipfile.ZipFile(vpk_out, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("eboot.bin", names)
            self.assertIn("sce_sys/param.sfo", names)
            sfo = _read_sfo_strings(zf.read("sce_sys/param.sfo"))
            self.assertEqual(sfo, {"TITLE_ID": "RUBI00001", "TITLE": "Rubinite", "STITLE": "Rubinite"})
            extracted = {p: zf.read(p) for p in digests}
            self.assertEqual(len(livearea.validate_livearea(extracted)), 5)
            for rel in digests:
                zi = zf.getinfo(rel)
                self.assertEqual(zi.create_system, 3, rel)
                self.assertEqual(zi.external_attr, 0o100644 << 16, rel)

        # Non-palettised PNG or wrong size must fail pack_vpk_livearea instead of shipping blank art.
        bad_dir = self.tmp / "bad-livearea"
        shutil.copytree(out_dir, bad_dir)
        rgb_buf = io.BytesIO()
        Image.new("RGB", (840, 500), (10, 20, 30)).save(rgb_buf, format="PNG")
        (bad_dir / "bg0.png").write_bytes(rgb_buf.getvalue())
        with self.assertRaisesRegex(ValueError, "color_type"):
            livearea.pack_vpk_livearea(vpk_in, bad_dir, out_vpk=self.tmp / "bad1.vpk")

        shutil.rmtree(bad_dir)
        shutil.copytree(out_dir, bad_dir)
        (bad_dir / "icon0.png").write_bytes(
            livearea.encode_png(livearea.indexed_png(Image.new("RGB", (64, 64), (10, 20, 30))))
        )
        with self.assertRaisesRegex(ValueError, "128x128"):
            livearea.pack_vpk_livearea(vpk_in, bad_dir, out_vpk=self.tmp / "bad2.vpk")


if __name__ == "__main__":
    unittest.main()
