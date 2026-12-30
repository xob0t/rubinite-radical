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


def _many_colors(count, alpha=255, binary_zero=False):
    """(64, 64, 4) uint8 RGBA image with `count` distinct opaque/alpha colors (1..4096)."""
    arr = np.zeros((64, 64, 4), np.uint8)
    n = min(count, 4096)
    idx = np.arange(4096, dtype=np.uint32) % n
    arr[..., 0] = (idx & 0x3F).reshape(64, 64) * 4
    arr[..., 1] = ((idx >> 6) & 0x3F).reshape(64, 64) * 4
    arr[..., 2] = 128
    arr[..., 3] = alpha
    if binary_zero:
        arr[:8, :, 3] = 0
    return arr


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

    def test_direct_single_channel_matches_rgba_chain(self):
        """1-channel Alpha8/R8 resize + mip chain matches the RGBA path byte-for-byte without 4x RGBA expansion."""
        import texture_build

        rng = np.random.default_rng(12345)
        plane = rng.integers(0, 256, (128, 128), dtype=np.uint8)
        raw = plane.tobytes()

        for tf, subst_fmt in ((rules.TF_ALPHA8, subst.A8), (rules.TF_R8, subst.R8)):
            rgba = np.zeros((128, 128, 4), dtype=np.uint8)
            if tf == rules.TF_ALPHA8:
                rgba[..., 3] = plane
            else:
                rgba[..., 0] = plane
                rgba[..., 3] = 255
            for dst_w, dst_h, mips, point in (
                (128, 128, 1, False),
                (64, 64, 1, False),
                (64, 64, 4, False),
                (64, 64, 1, True),
            ):
                with self.subTest(tf=tf, dst=(dst_w, dst_h), mips=mips, point=point):
                    ref_level = rules.resample(rgba, dst_w, dst_h, point=point)
                    expected = subst.mip_chain(ref_level, subst_fmt, mips)
                    got = texture_build._encode_single_channel_chain(raw, 128, 128, dst_w, dst_h, mips, point)
                    self.assertEqual(got, expected)

    def test_decode_rgba_zero_copy_rgba32(self):
        import texture_build

        rng = np.random.default_rng(99)
        arr = rng.integers(0, 256, (16, 24, 4), dtype=np.uint8)
        tex = SimpleNamespace(
            m_Width=24, m_Height=16, m_TextureFormat=4, m_PlatformBlob=None,
            object_reader=SimpleNamespace(version=(6000, 3, 23, 1), platform=5),
        )
        got = texture_build.decode_rgba(tex, arr.tobytes())
        self.assertTrue(np.array_equal(got, arr))

    def test_single_channel_fast_path_respects_sprite_masking_and_wrap_repeat(self):
        from unittest import mock
        import texture_build

        raw = np.full((8, 8), 200, dtype=np.uint8).tobytes()

        def _make_tex(pid, name, wrap_u):
            tex = SimpleNamespace(
                m_Name=name, m_Width=8, m_Height=8, m_TextureFormat=rules.TF_ALPHA8,
                m_MipCount=1, m_CompleteImageSize=len(raw), m_StreamData=None,
                image_data=raw, m_IsReadable=False, m_PlatformBlob=None,
                m_TextureSettings=SimpleNamespace(m_FilterMode=rules.POINT, m_WrapU=wrap_u, m_WrapV=wrap_u),
                object_reader=SimpleNamespace(version=(6000, 3, 23, 1), platform=5),
            )
            return SimpleNamespace(
                assets_file=SimpleNamespace(name="level0"),
                path_id=pid,
                type=SimpleNamespace(name="Texture2D"),
                read=lambda t=tex: t,
            )

        objs = [
            _make_tex(1, "masked_alpha8", 1),
            _make_tex(2, "repeat_alpha8", rules.WRAP_REPEAT),
        ]
        file_audit = {"sprite_ids": {1}, "mask_boxes": {1: [(2, 2, 6, 6)]}}
        env = SimpleNamespace(objects=objs, files={})

        with mock.patch("UnityPy.load", return_value=env):
            got = list(texture_build.iter_file(("/fake", "level0", None, None, {}, file_audit)))
        with mock.patch("UnityPy.load", return_value=env), \
                mock.patch.object(texture_build, "_can_direct_single_channel", return_value=False):
            ref = list(texture_build.iter_file(("/fake", "level0", None, None, {}, file_audit)))

        # Masked Alpha8 must match the RGBA reference byte-for-byte and record masked dead pixels.
        self.assertEqual(got[0][6], ref[0][6])
        self.assertEqual(got[0][7]["dead_pixels_masked"], ref[0][7]["dead_pixels_masked"])
        self.assertGreater(got[0][7]["dead_pixels_masked"], 0)
        # Repeat-wrapped non-sprite Alpha8 must preserve wrap_repeat=True parity.
        self.assertEqual(got[1][6], ref[1][6])
        self.assertTrue(got[1][7]["wrap_repeat"])
        self.assertEqual(got[1][7]["wrap_repeat"], ref[1][7]["wrap_repeat"])

    def test_iter_file_releases_decoded_rgba_before_next_decode_and_disposes_env(self):
        import gc
        from unittest import mock
        import weakref
        import texture_build

        class TrackedArray(np.ndarray):
            pass

        rgba_raw = np.full((8, 8, 4), 120, dtype=np.uint8).tobytes()
        a8_raw = np.full((8, 8), 200, dtype=np.uint8).tobytes()
        disposed = []

        def _make_tex(pid, name, fmt, raw):
            tex = SimpleNamespace(
                m_Name=name, m_Width=8, m_Height=8, m_TextureFormat=fmt,
                m_MipCount=1, m_CompleteImageSize=len(raw), m_StreamData=None,
                image_data=raw, m_IsReadable=False, m_PlatformBlob=None,
                m_TextureSettings=SimpleNamespace(m_FilterMode=1, m_WrapU=1, m_WrapV=1),
                object_reader=SimpleNamespace(version=(6000, 3, 23, 1), platform=5),
            )
            return SimpleNamespace(
                assets_file=SimpleNamespace(name="level0"),
                path_id=pid,
                type=SimpleNamespace(name="Texture2D"),
                read=lambda t=tex: t,
            )

        objs = [
            _make_tex(1, "rgba_first", 4, rgba_raw),
            _make_tex(2, "a8_middle", rules.TF_ALPHA8, a8_raw),
            _make_tex(3, "rgba_second", 4, rgba_raw),
        ]
        sf = SimpleNamespace(reader=SimpleNamespace(dispose=lambda: disposed.append(True)))
        env = SimpleNamespace(objects=objs, files={"level0": sf})

        prev_refs = []
        alive_at_next_decode = []
        real_decode = texture_build.decode_rgba

        def tracking_decode(tex, raw):
            if prev_refs:
                gc.collect()
                alive_at_next_decode.append(prev_refs[-1]() is not None)
            arr = real_decode(tex, raw).copy().view(TrackedArray)
            prev_refs.append(weakref.ref(arr))
            return arr

        with mock.patch("UnityPy.load", return_value=env), \
                mock.patch.object(texture_build, "decode_rgba", side_effect=tracking_decode):
            gen = texture_build.iter_file(("/fake", "level0", None, None, {}, {"sprite_ids": set(), "mask_boxes": {}}))
            first = next(gen)
            gc.collect()
            self.assertIsNone(prev_refs[0](), "decoded RGBA array must be released before yield returns")
            second = next(gen)
            third = next(gen)
            with self.assertRaises(StopIteration):
                next(gen)

        self.assertEqual([first[0][1], second[0][1], third[0][1]], [1, 2, 3])
        self.assertEqual(alive_at_next_decode, [False])
        self.assertEqual(len(disposed), 1)

    def test_big_colour_textures_are_capped_and_dxt_at_powers_of_two(self):
        opaque = np.full((64, 64, 4), 255, np.uint8)
        rich_opaque = _many_colors(2000, alpha=255)
        fmt, w, h, mips, why = rules.decide("bg", 3000, 1500, 4, 1, 1, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 1024, 512, "cap"))
        # Point-filtered sheets > 1024 colors (or > 4096 px) fall back to POT DXT: >= 2560 px keep up to 4096
        # on the longer side (never 4096x4096); sheets under 2560 px stay capped at 2048.
        fmt, w, h, mips, why = rules.decide("Beast_Execution", 3480, 1881, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Beast_Attack4", 4860, 2630, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "cap"))
        fmt, w, h, mips, why = rules.decide("Nestling_Execution", 3276, 2580, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Master_OpeningBattle_Master", 2928, 2336, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 4096, 2048, "pot"))
        fmt, w, h, mips, why = rules.decide("Master_Execution_MasterOnly", 2471, 1785, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 2048, 2048, "cap"))
        fmt, w, h, mips, why = rules.decide("DragonBreath_UpperJaw", 3168, 3552, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 2048, 2048, "pot"))
        # Water-splash VFX frames cap at 512 (P4_ABGR when <= 16 colors, DXT when > 256).
        fmt, w, h, mips, why = rules.decide("T_Water_Splash_8_10", 1920, 828, 4, 1, rules.POINT, source=opaque)
        self.assertEqual((fmt, w, h, mips, why), ("P4_ABGR", 512, 221, 1, "water-splash"))
        fmt, w, h, mips, why = rules.decide("T_Water_Splash_Rich", 1920, 828, 4, 1, rules.POINT, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 512, 256, "water-splash"))
        binary = opaque.copy()
        binary[:8, :, 3] = 0
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 1, source=binary)[:3], ("DXT1A", 128, 64))
        soft = opaque.copy()
        soft[..., 3] = 128
        self.assertEqual(rules.decide("s", 100, 60, 4, 1, 1, source=soft)[0], "DXT5")

    def test_vita_cdram_trim_caps_and_guardrails(self):
        c10 = _many_colors(10, binary_zero=True)
        c60 = _many_colors(60, binary_zero=True)
        c450_soft = _many_colors(450, alpha=128, binary_zero=True)
        rich_opaque = _many_colors(2000, alpha=255)
        rich_soft = _many_colors(2000, alpha=128, binary_zero=True)

        # Verified pure painted backdrops (zero OUTBASEPIXELPERF_ON, zero crisp UI/character sub-sprites) cap at 1024
        # even when p8-quant would otherwise accept them (including ThroneRoom_Curtain at 4.56M px).
        self.assertEqual(rules.decide("ThroneRoom_Curtain", 2160, 2112, 4, 1, rules.POINT, source=c450_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("ThroneRoom_Sketch", 1696, 1816, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("ThroneRoom_Ground", 1680, 1316, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("Sanctuary_WitchLevel", 1080, 1524, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("PrinceLevel_Sky_FarView_Extention_", 1760, 932, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 512, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("QueenLevel_Sketch", 1696, 1572, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("Corridor_2", 1880, 936, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 512, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("Garden_Sketch", 1552, 1184, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("EyeTreeLevel_Shadow", 1492, 860, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 512, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("NestlingLevel_Foreground", 2048, 1199, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 512, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("NestlingLevel_Sketch", 1800, 1308, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 1024, 1, "painted-backdrop"))
        self.assertEqual(rules.decide("Memory_AlcinaInWoods_FrontView", 1804, 1092, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 1024, 512, 1, "painted-backdrop"))

        # Full-screen 1080p Point memory screenshots match the bilinear ones at 1024x512 DXT1 (0.25 MiB).
        self.assertEqual(rules.decide("MemoryScreenshot_Hall_03", 1919, 1079, 4, 1, rules.POINT, source=rich_opaque),
                         ("DXT1", 1024, 512, 1, "memory-screenshot"))
        # Bilinear memory screenshots keep their standard bilinear cap behavior.
        self.assertEqual(rules.decide("MemoryScreenshot_BedRoom_01", 1919, 1079, 4, 1, 1, source=rich_opaque),
                         ("DXT1", 1024, 512, 1, "cap"))

        # Guardrails: multi-sprite UI sheets stay native P8 / full-res (never downscaled to 1024).
        for name, (lw, lh) in [
            ("UI_SkillBook_v2", (1920, 1080)),
            ("UI_Skill", (1920, 1080)),
            ("UI_MapSelect_Frame", (1920, 1080)),
            ("UI_LevelWinMenu", (1920, 1080)),
            ("UI_SkillDecoration_", (1600, 836)),
            ("UI_FrameConner_Dec", (1660, 1200)),
            ("UI_MapSelect", (1688, 968)),
        ]:
            self.assertEqual(rules.decide(name, lw, lh, 4, 1, rules.POINT, source=c450_soft),
                             ("P8_ABGR", lw, lh, 1, "p8-quant"))
        self.assertEqual(rules.decide("UI_MapSelect LevelScene", 2920, 2300, 4, 1, rules.POINT, source=rich_opaque),
                         ("DXT1", 4096, 2048, 1, "pot"))

        # Guardrails: OUTBASEPIXELPERF_ON character/bridge sheets and multi-prop walls stay untouched (no outline doubling).
        for name, (lw, lh) in [
            ("FirstEnd_RubyInSea_R", (2174, 1148)),
            ("FirstEnd_RubyInSea_W", (2174, 1148)),
            ("MasterLevel_Scenes_Expansion_Bridge", (1480, 2552)),
            ("Sanctuary_WallFloor", (1500, 1388)),
        ]:
            self.assertEqual(rules.decide(name, lw, lh, 4, 1, rules.POINT, source=c450_soft),
                             ("P8_ABGR", lw, lh, 1, "p8-quant"))

        # Guardrails: lossless P8_ABGR boss/execution/logo sheets (<= 8.1M px for lossless <= 256-color,
        # <= 4.6M px for > 256-color p8-quant) stay native P8_ABGR; > 4096 / > 8.1M sheets stay on POT DXT.
        self.assertEqual(rules.decide("Alcina_Attack3", 2930, 1470, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 2930, 1470, 1, "p8"))
        self.assertEqual(rules.decide("Beast_Execution_Ruby", 2290, 1890, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 2290, 1890, 1, "p8"))
        self.assertEqual(rules.decide("Master_Execution_MasterOnly", 2471, 1785, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 2471, 1785, 1, "p8"))
        self.assertEqual(rules.decide("CupDogGamesLogo_OpenAni", 3130, 1422, 4, 1, rules.POINT, source=c450_soft),
                         ("P8_ABGR", 3130, 1422, 1, "p8-quant"))
        self.assertEqual(rules.decide("Beast_Attack4", 4860, 2630, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 4096, 2048, 1, "cap"))
        self.assertEqual(rules.decide("Memory5_CutScene_Execution_01_AlcinaAndDaniel", 2124, 3573, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 2124, 3573, 1, "p8"))

        # Guardrails: fonts, crisp UI/HUD icons, defeat/emission masks, and title logos stay untouched.
        self.assertEqual(rules.decide("Cubic_11_1 Atlas", 8192, 8192, rules.TF_ALPHA8, 1, 1),
                         ("A8", 2048, 2048, 1, "alpha8-cap"))
        self.assertEqual(rules.decide("PSControllerIcon", 123, 160, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 123, 160, 1, "p4"))
        self.assertEqual(rules.decide("SkillsTreeIcon", 524, 156, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 524, 156, 1, "p8"))
        self.assertEqual(rules.decide("UI_SavingIcon", 120, 175, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 120, 175, 1, "p4"))
        self.assertEqual(rules.decide("Ghost_Prince_PP_Bow_Attack1_EmissionMask_Purple", 1854, 1644, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 1854, 1644, 1, "p4"))
        self.assertEqual(rules.decide("Map_Mask", 1024, 2048, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 1024, 2048, 1, "p4"))
        self.assertEqual(rules.decide("Alcina_Execution_First_ShadowFX", 2335, 2280, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 2335, 2280, 1, "p4"))
        self.assertEqual(rules.decide("LOGO_v2", 2048, 1363, 4, 1, rules.POINT, source=rich_soft),
                         ("DXT5", 2048, 1024, 1, "pot"))

    def test_bilinear_light_fade_textures_are_capped_at_256_with_mipmaps(self):
        from unittest.mock import patch
        soft = np.full((64, 64, 4), 255, np.uint8)
        soft[..., 3] = 128
        # Unmipped 2048x2048 bilinear light_fade caps to 256x256 with full mip chain (9 levels).
        self.assertEqual(
            rules.decide("2048light_fade_circle", 2048, 2048, 29, 1, 1, source=soft),
            ("DXT5", 256, 256, 9, "light-fade"),
        )
        # Smooth bilinear light_fade (smooth/4 -> 64x64 RGBA8) still generates full mip chain (7 levels).
        with patch.object(rules, "smooth_factor", return_value=4):
            self.assertEqual(
                rules.decide("512light_fade2", 512, 512, 29, 1, 1, rgba_at=lambda w, h: soft, source=soft),
                ("RGBA8", 64, 64, 7, "smooth/4"),
            )
        # Smaller bilinear light_fade (128x128) keeps size <= 256 and enables mipmaps (8 levels).
        self.assertEqual(
            rules.decide("512light_fade_circle", 128, 128, 29, 1, 1, source=soft),
            ("DXT5", 128, 128, 8, "light-fade"),
        )
        # Point-filtered texture is unaffected by the bilinear light_fade cap/mip rule.
        c2 = _many_colors(2, binary_zero=True)
        self.assertEqual(
            rules.decide("pixel_light_fade_test", 512, 512, 4, 1, rules.POINT, source=c2),
            ("P4_ABGR", 512, 512, 1, "p4"),
        )

    def test_point_pixel_art_uses_native_npot_paletted_formats(self):
        c10 = _many_colors(10, binary_zero=True)   # 10 opaque + transparent = 11 <= 16
        c60 = _many_colors(60, binary_zero=True)   # 61 <= 256
        c450 = _many_colors(450, binary_zero=True) # 257..1024 -> p8-quant
        c2000 = _many_colors(2000, binary_zero=True)
        # Lossless P4_ABGR (<= 16 colors) at exact native NPOT dimensions, including glyph-icon & small-point.
        self.assertEqual(rules.decide("PSControllerIcon", 123, 160, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 123, 160, 1, "p4"))
        self.assertEqual(rules.decide("Ruby_Small", 88, 100, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 88, 100, 1, "p4"))
        self.assertEqual(rules.decide("Ruby_Walk_B", 120, 120, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 120, 120, 1, "p4"))
        # Lossless P8_ABGR (17..256 colors) at exact native NPOT dimensions up to P8_LOSSLESS_MAX_PIXELS (8.1M px).
        self.assertEqual(rules.decide("TalismansIcon", 344, 172, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 344, 172, 1, "p8"))
        self.assertEqual(rules.decide("Beast_Attack6", 2200, 1500, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 2200, 1500, 1, "p8"))
        # Huge P8 sheets > 8.1M px (e.g. Beast_Opening 3740x2290 = 8.56M, DragonBreath_UpperJaw uncompacted
        # 3168x3552 = 11.25M) fall back to NEAREST POT DXT so GxmHeap never allocates >= 8 MiB dedicated blocks.
        self.assertEqual(rules.decide("Beast_Opening", 3740, 2290, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 4096, 2048, 1, "pot"))
        self.assertEqual(rules.decide("DragonBreath_UpperJaw", 3168, 3552, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 2048, 2048, 1, "pot"))
        # Wide narrow P4 sheet (<= 8M pixels = <= 4 MiB) stays lossless P4_ABGR.
        self.assertEqual(rules.decide("WideBoss_P4", 3600, 1800, 4, 1, rules.POINT, source=c10),
                         ("P4_ABGR", 3600, 1800, 1, "p4"))
        # Quantized P8_ABGR (257..1024 colors) at exact native NPOT dimensions.
        self.assertEqual(rules.decide("IntroSheet_3", 1743, 1304, 4, 1, rules.POINT, source=c450),
                         ("P8_ABGR", 1743, 1304, 1, "p8-quant"))
        # Bilinear textures never use paletted formats.
        self.assertEqual(rules.decide("Icon_Bilinear", 619, 469, 4, 1, 1, source=c10)[0], "DXT1A")
        # Mipped Point textures stay POT DXT with mips (paletted formats require mips == 1).
        fmt, w, h, mips, why = rules.decide("InkTexture", 650, 81, 4, 10, rules.POINT, source=c10)
        self.assertEqual((fmt, w, h), ("DXT1A", 1024, 128))
        self.assertGreater(mips, 1)
        # icon/small-point stay strictly lossless (P4/P8 for <= 256 colors, RGBA8 for > 256 — never lossy p8-quant).
        self.assertEqual(rules.decide("Tentacle", 128, 15, 4, 1, rules.POINT, source=c450),
                         ("RGBA8", 128, 15, 1, "small-point"))
        self.assertEqual(rules.decide("SkillsTreeIcon", 524, 156, 4, 1, rules.POINT, source=c450),
                         ("RGBA8", 524, 156, 1, "glyph-icon"))
        # > 1024 colors: icon/small-point fall back to lossless RGBA8; larger sheets fall back to biased POT DXT.
        self.assertEqual(rules.decide("SkillsTreeIcon", 524, 156, 4, 1, rules.POINT, source=c2000),
                         ("RGBA8", 524, 156, 1, "glyph-icon"))
        self.assertEqual(rules.decide("Ruby_Small", 88, 100, 4, 1, rules.POINT, source=c2000),
                         ("RGBA8", 88, 100, 1, "small-point"))
        self.assertEqual(rules.decide("Beast_Idle", 507, 338, 4, 1, rules.POINT, source=c2000),
                         ("DXT1A", 512, 512, 1, "pot"))
        self.assertEqual(rules.decide("King", 856, 684, 4, 1, rules.POINT, source=c2000),
                         ("DXT1A", 1024, 1024, 1, "pot"))
        self.assertEqual(rules.decide("Ruby_Get_Thing", 258, 260, 4, 1, rules.POINT, source=c2000),
                         ("DXT1A", 256, 256, 1, "pot"))

    def test_repeat_wrap_avoids_linear_strided_clamp_layouts(self):
        c10 = _many_colors(10, binary_zero=True)
        c60 = _many_colors(60, binary_zero=True)
        # NPOT Repeat textures (e.g. WaterShader caustics, AxisMove/Tentacle scrolling textures) must not emit
        # NPOT P4/P8 or NPOT RGBA8 small-point, which GXM forces to Clamp wrap.
        self.assertEqual(rules.decide("CausticTexture", 350, 350, 4, 1, rules.POINT, source=c60, wrap_repeat=True),
                         ("DXT1A", 512, 512, 1, "pot"))
        self.assertEqual(rules.decide("retrieveFocusLine_GlowOutLine", 144, 36, 4, 1, rules.POINT, source=c60, wrap_repeat=True),
                         ("DXT1A", 128, 32, 1, "pot"))
        self.assertEqual(rules.decide("Chain", 18, 110, 4, 1, rules.POINT, source=c10, wrap_repeat=True),
                         ("DXT1A", 16, 128, 1, "pot"))
        # POT < 8x8 with Repeat cannot use swizzled P8 on GXM -> falls back to POT DXT.
        self.assertEqual(rules.decide("TinyTile", 4, 4, 4, 1, rules.POINT, source=c10, wrap_repeat=True),
                         ("DXT1A", 4, 4, 1, None))
        # POT >= 8x8 with Repeat uses swizzled P8_ABGR (even for <= 16 colors, since P4 is always linear-strided/Clamp).
        self.assertEqual(rules.decide("Tile64", 64, 64, 4, 1, rules.POINT, source=c10, wrap_repeat=True),
                         ("P8_ABGR", 64, 64, 1, "p8"))
        self.assertEqual(rules.decide("Tile256", 256, 256, 4, 1, rules.POINT, source=c60, wrap_repeat=True),
                         ("P8_ABGR", 256, 256, 1, "p8"))
        # Seamless UV-warped sprites (2DxFX/Standard/Liquid on Magma2_Texture) force swizzled POT Repeat even when
        # wrap_repeat=False from same-file Sprite detection.
        self.assertEqual(rules.decide("Magma2_Texture", 132, 132, 4, 1, rules.POINT, source=c60, wrap_repeat=False),
                         ("DXT1A", 128, 128, 1, "pot"))
        # smooth/4 and smooth/8 with wrap_repeat=True (on > 256-color textures that don't fit lossless P8) must not
        # emit NPOT linear-strided RGBA8 (forced Clamp on GXM).
        from unittest.mock import patch
        rich_opaque = _many_colors(2000, alpha=255)
        with patch.object(rules, "smooth_factor", return_value=4):
            fmt, w, h, mips, why = rules.decide("ScrollGlow", 700, 500, 4, 1, rules.POINT,
                                                rgba_at=lambda rw, rh: rich_opaque, source=rich_opaque, wrap_repeat=True)
            self.assertEqual((fmt, w, h, why), ("DXT1", 128, 128, "smooth/4"))
            # POT >= 8x8 smooth/4 stays swizzled RGBA8.
            fmt2, w2, h2, mips2, why2 = rules.decide("ScrollGlowPOT", 256, 256, 4, 1, rules.POINT,
                                                     rgba_at=lambda rw, rh: rich_opaque, source=rich_opaque, wrap_repeat=True)
            self.assertEqual((fmt2, w2, h2, why2), ("RGBA8", 64, 64, "smooth/4"))

    def test_resample_uses_nearest_for_point_textures(self):
        img = np.zeros((16, 16, 4), np.uint8)
        img[:, :8] = (255, 0, 0, 255)
        img[:, 8:] = (0, 255, 0, 255)
        near = rules.resample(img, 10, 10, point=True)
        # NEAREST preserves exact source colors with zero intermediate ringing colors.
        self.assertEqual(rules.unique_colors(near), 2)
        lanczos = rules.resample(img, 10, 10, point=False)
        self.assertGreater(rules.unique_colors(lanczos), 2)

    def test_smooth_factor_2_does_not_clamp_pot_below_target(self):
        # Smooth factor 2 on a > 256-color 436x477 texture halves to 218x238; POT rounding must clamp against the
        # texture cap, not floor 238 to 128.
        from unittest.mock import patch
        rich_opaque = _many_colors(2000, alpha=255)
        with patch.object(rules, "smooth_factor", return_value=2):
            fmt, w, h, mips, why = rules.decide("sprite", 436, 477, 4, 1, rules.POINT,
                                                rgba_at=lambda rw, rh: rich_opaque, source=rich_opaque)
        self.assertEqual((fmt, w, h, why), ("DXT1", 256, 256, "smooth/2"))

    def test_point_paletted_checked_before_smooth_factor(self):
        # Low-color Point emission/dash masks (PerfectDash_Tex, WaterRipple_Tex, Ghost_Prince_*_EmissionMask) must
        # become lossless P4_ABGR/P8_ABGR at native size instead of 2x-8x downscaled DXT/RGBA8, without calling smooth_factor.
        from unittest.mock import patch
        c2 = _many_colors(2, alpha=255)
        c60 = _many_colors(60, binary_zero=True)
        with patch.object(rules, "smooth_factor", side_effect=AssertionError("smooth_factor must not run before lossless paletted")):
            self.assertEqual(rules.decide("Ghost_Prince_Out Red_Second", 774, 1190, 4, 1, rules.POINT,
                                          rgba_at=lambda rw, rh: c2, source=c2),
                             ("P4_ABGR", 774, 1190, 1, "p4"))
            self.assertEqual(rules.decide("PerfectDash_Tex", 200, 200, 4, 1, rules.POINT,
                                          rgba_at=lambda rw, rh: c60, source=c60),
                             ("P8_ABGR", 200, 200, 1, "p8"))
            self.assertEqual(rules.decide("WaterRipple_Tex_Transaprennt", 200, 200, 4, 1, rules.POINT,
                                          rgba_at=lambda rw, rh: c60, source=c60),
                             ("P8_ABGR", 200, 200, 1, "p8"))

    def test_two_color_mipped_point_sprite_emits_1mip_p4(self):
        # Tiny 2-color mipped non-Repeat Point sprites (WhiteLine 2048x16) drop unnecessary mips -> lossless 1-mip P4_ABGR.
        c2 = _many_colors(1, binary_zero=True)  # 1 opaque color + transparent = 2 colors
        c3 = _many_colors(2, binary_zero=True)  # 2 opaque colors + transparent = 3 colors
        self.assertEqual(rules.decide("WhiteLine", 2048, 16, 4, 12, rules.POINT, source=c2),
                         ("P4_ABGR", 2048, 16, 1, "p4"))
        # Repeat-wrapped mipped 2-color Point texture (e.g. InkTexture with negative UV scale) stays POT DXT with mips
        # because P4_ABGR is always linear-strided Clamp on GXM.
        fmt, w, h, mips, why = rules.decide("InkTexture", 650, 81, 4, 10, rules.POINT, source=c2, wrap_repeat=True)
        self.assertEqual((fmt, w, h), ("DXT1A", 1024, 128))
        self.assertGreater(mips, 1)
        # > 2 colors or > P4_MIP_DROP_MAX_PIXELS stay mipped DXT.
        fmt3, _, _, mips3, _ = rules.decide("ThreeColorMipped", 128, 128, 4, 8, rules.POINT, source=c3)
        self.assertEqual(fmt3, "DXT1A")
        self.assertGreater(mips3, 1)
        fmt_big, _, _, mips_big, _ = rules.decide("BigTwoColorMipped", 512, 512, 4, 10, rules.POINT, source=c2)
        self.assertEqual(fmt_big, "DXT1A")
        self.assertGreater(mips_big, 1)

    def test_psnr_gated_p8_quant_and_p8_pixel_budget(self):
        # > 1024-color pixel-art sheet where 256-color median-cut easily exceeds 42 dB and beats POT DXT by >= 3 dB.
        # Construct a 150x100 NPOT pixel-art image with > 1200 colors: 64 crisp high-contrast palette clusters
        # alternating pixel-by-pixel (so NPOT->POT resampling destroys 1-px detail) with +/- 1 LSB RGB perturbations
        # (64 * 27 = 1728 unique colors, median-cut p8-quant > 50 dB vs POT DXT < 30 dB).
        yy, xx = np.mgrid[0:100, 0:150]
        cluster = ((xx % 8) + (yy % 8) * 8).astype(np.int32)
        base_r = ((cluster & 7) * 32 + 16).astype(np.int32)
        base_g = (((cluster >> 3) & 7) * 32 + 16).astype(np.int32)
        base_b = (((cluster & 3) * 64) + 32).astype(np.int32)
        dr = ((xx // 8) % 3) - 1
        dg = ((yy // 8) % 3) - 1
        db = (((xx // 8) + (yy // 8)) % 3) - 1
        # Mix independent third axis via xx // 24 so all 27 (dr, dg, db) triples occur per cluster.
        db = (((xx // 24) + (yy // 8)) % 3) - 1
        img = np.stack([
            (base_r + dr).astype(np.uint8),
            (base_g + dg).astype(np.uint8),
            (base_b + db).astype(np.uint8),
            np.full((100, 150), 255, np.uint8),
        ], axis=-1)
        self.assertGreater(rules.unique_colors(img), 1024)
        p8_cache = {}
        fmt, w, h, mips, why = rules.decide("LOGO_v2_Synth", 150, 100, 4, 1, rules.POINT, source=img, p8_cache=p8_cache)
        self.assertEqual((fmt, w, h, mips, why), ("P8_ABGR", 150, 100, 1, "p8-quant"))
        self.assertGreaterEqual(p8_cache["psnr_p8"], rules.P8_QUANT_MIN_PSNR)
        self.assertGreaterEqual(p8_cache["psnr_p8"] - p8_cache["psnr_dxt"], rules.P8_QUANT_MIN_GAIN_DB)
        self.assertIn("bytes", p8_cache)
        self.assertEqual(len(p8_cache["bytes"]), subst.level_bytes(subst.P8_ABGR, 150, 100))

        # POT texture where BOTH p8-quant and DXT1 exceed 42 dB, but p8-quant does NOT beat DXT1 by >= 3 dB -> stays DXT1.
        # 128x128 5:6:5-aligned 1D-per-block gradient: 17 R columns x 64 G steps = 1088 > 1024 colors on the left 68 px
        # and a solid 5:6:5 color on the right 60 px, so each 4x4 block is a 5:6:5-exact 1D ramp (DXT1 is inf dB) while
        # p8-quant exceeds the 42 dB floor (~44 dB) and is rejected specifically by the +3 dB gain threshold.
        gy, gx = np.mgrid[0:128, 0:128]
        r5 = np.where(gx < 68, gx // 4, 0)
        g6 = np.where(gx < 68, gy // 2, 32)
        grad = np.stack([
            ((r5 << 3) | (r5 >> 2)).astype(np.uint8),
            ((g6 << 2) | (g6 >> 4)).astype(np.uint8),
            np.full((128, 128), 132, np.uint8),
            np.full((128, 128), 255, np.uint8),
        ], axis=-1)
        self.assertGreater(rules.unique_colors(grad), 1024)
        p8_grad = {}
        fmt_g, gw, gh, _, _ = rules.decide("SmoothGradPOT", 128, 128, 4, 1, rules.POINT, source=grad, p8_cache=p8_grad)
        self.assertEqual((fmt_g, gw, gh), ("DXT1", 128, 128))
        self.assertGreaterEqual(p8_grad["psnr_p8"], rules.P8_QUANT_MIN_PSNR)
        self.assertIn("psnr_dxt", p8_grad)
        self.assertLess(p8_grad["psnr_p8"] - p8_grad["psnr_dxt"], rules.P8_QUANT_MIN_GAIN_DB)

        # High-entropy photographic noise (> 1024 colors) fails the 42 dB p8-quant floor and stays on POT DXT1.
        rng = np.random.default_rng(42)
        photo = rng.integers(0, 256, (100, 150, 4), dtype=np.uint8)
        photo[..., 3] = 255
        p8_photo = {}
        fmt_p, pw, ph, _, why_p = rules.decide("UI_MapSelect_Photo", 150, 100, 4, 1, rules.POINT, source=photo, p8_cache=p8_photo)
        self.assertEqual((fmt_p, pw, ph, why_p), ("DXT1", 128, 128, "pot"))
        self.assertLess(p8_photo["psnr_p8"], rules.P8_QUANT_MIN_PSNR)

        # Split P8 caps: P8_QUANT_MAX_PIXELS (4.6M) caps > 256-color p8-quant sheets (CupDogGamesLogo_OpenAni 4.45M
        # stays p8-quant, while 5.0M > 256-color stays on POT DXT); P8_LOSSLESS_MAX_PIXELS (8.1M) upgrades <= 256-color
        # boss/character sheets (including DragonBreath_Tongue 4.66M) to lossless P8_ABGR; ThroneRoom_Curtain (4.56M)
        # remains explicitly capped at 1024 by painted-backdrop.
        c450 = _many_colors(450, binary_zero=True)
        self.assertEqual(rules.decide("CupDogGamesLogo_OpenAni", 3130, 1422, 4, 1, rules.POINT, source=c450),
                         ("P8_ABGR", 3130, 1422, 1, "p8-quant"))
        self.assertEqual(rules.decide("BigQuantSheet", 2500, 2000, 4, 1, rules.POINT, source=c450),
                         ("DXT1A", 2048, 2048, 1, "cap"))
        c60 = _many_colors(60, binary_zero=True)
        self.assertEqual(rules.decide("DragonBreath_Tongue", 1776, 2622, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 1776, 2622, 1, "p8"))

    def test_lossless_p8_cap_split_and_gxm_cdram_budget(self):
        c10 = _many_colors(10, binary_zero=True)
        c60 = _many_colors(60, binary_zero=True)
        c450 = _many_colors(450, binary_zero=True)

        self.assertEqual(rules.P8_LOSSLESS_MAX_PIXELS, 8_100_000)
        self.assertEqual(rules.P8_QUANT_MAX_PIXELS, 4_600_000)
        self.assertEqual(rules.P8_MAX_PIXELS, rules.P8_QUANT_MAX_PIXELS)

        # Boundary checks: 8.0M lossless <= 256-color Point -> P8_ABGR; 8.2M -> DXT1A.
        self.assertEqual(rules.decide("Lossless8M", 4000, 2000, 4, 1, rules.POINT, source=c60),
                         ("P8_ABGR", 4000, 2000, 1, "p8"))
        self.assertEqual(rules.decide("Lossless8_2M", 4000, 2050, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 4096, 2048, 1, "pot"))
        # Quantized p8-quant cap stays strictly at 4.6M (5.0M and 5.2M > 256-color Point stay on DXT1A).
        self.assertEqual(rules.decide("Quant5M", 2500, 2000, 4, 1, rules.POINT, source=c450),
                         ("DXT1A", 2048, 2048, 1, "cap"))
        self.assertEqual(rules.decide("Quant5_2M", 2600, 2000, 4, 1, rules.POINT, source=c450),
                         ("DXT1A", 2048, 2048, 1, "pot"))
        # Repeat-wrapped swizzled POT P8 at 2048x4096 (8.39M > 8.1M) must NOT emit an >= 8 MiB swizzled P8 block.
        self.assertEqual(rules.decide("HugeRepeatP8", 2048, 4096, 4, 1, rules.POINT, source=c60, wrap_repeat=True),
                         ("DXT1A", 2048, 4096, 1, None))
        self.assertEqual(rules.decide("HugeRepeatP4", 2048, 4096, 4, 1, rules.POINT, source=c10, wrap_repeat=True),
                         ("DXT1A", 2048, 4096, 1, None))

        # Every upgraded compacted CLI and uncompacted Web Builder boss/character sheet (<= 8.1M px, <= 256 colors)
        # becomes native lossless P8_ABGR and stays strictly below GxmHeap::needs_own_block (8.00 MiB).
        gxm_own_block = 8 * 1024 * 1024
        upgraded_sheets = [
            # Compacted CLI (+ Web Builder for uncompacted ones):
            ("Alcina_Execution_First_Witch_2", 2667, 2163),
            ("Memory5_CutScene_Execution_01_AlcinaAndDaniel", 2124, 3573),
            ("Nestling_Derived_Grip", 2825, 2856),
            ("DragonBreath_UpperJaw", 2048, 3752),  # compacted GhostLevel sheet (7.68M px, 7.33 MiB)
            # Additional uncompacted Web Builder sheets:
            ("Master_OpeningBattle_Master", 2928, 2336),
            ("Master_OpeningBattle_Puppet", 2466, 2166),
            ("Guardian_Attack2", 2360, 2040),
            ("PB_Execution_PlagueBird", 2660, 1827),
            ("Beast_Execution", 3480, 1881),
            ("DragonBreath_Tongue", 1776, 2622),
        ]
        for name, lw, lh in upgraded_sheets:
            self.assertEqual(rules.decide(name, lw, lh, 4, 1, rules.POINT, source=c60),
                             ("P8_ABGR", lw, lh, 1, "p8"), name)
            stride = (lw + 7) & ~7
            gxm_bytes = 1024 + stride * lh
            self.assertLess(gxm_bytes, gxm_own_block, f"{name} GXM linear-strided P8 must be < 8 MiB")

        # Worst-case linear-strided P8_ABGR at P8_LOSSLESS_MAX_PIXELS and PALETTED_MAX_SIDE stays < 8.00 MiB.
        self.assertLess(1024 + rules.P8_LOSSLESS_MAX_PIXELS + 7 * rules.PALETTED_MAX_SIDE, gxm_own_block)

        # Oversized > 8.1M sheets stay on DXT1A so GhostLevel/NestlingLevel/BeastLevel never allocate >= 8 MiB blocks.
        self.assertEqual(rules.decide("DragonBreath_Base", 2188, 3874, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 2048, 4096, 1, "pot"))
        self.assertEqual(rules.decide("Nestling_ClawStabAttack", 3966, 2310, 4, 1, rules.POINT, source=c60),
                         ("DXT1A", 4096, 2048, 1, "pot"))

        # Per-scene compacted CDRAM budget deltas: verify exact linear-strided GXM P8 delta vs previous POT DXT1A.
        def _delta(lw, lh, dw, dh):
            return (1024 + ((lw + 7) & ~7) * lh) - subst.level_bytes(subst.DXT1A, dw, dh)

        self.assertLess(_delta(2667, 2163, 2048, 2048), 3.6 * 1024 * 1024)  # WitchLevel (+3.51 MiB)
        self.assertLess(_delta(2048, 3752, 2048, 4096), 3.4 * 1024 * 1024)  # GhostLevel (+3.33 MiB)
        self.assertLess(_delta(2825, 2856, 2048, 2048), 5.8 * 1024 * 1024)  # NestlingLevel (+5.71 MiB)
        self.assertLess(_delta(2124, 3573, 2048, 4096), 3.3 * 1024 * 1024)  # Office (+3.25 MiB)

    def test_psnr_rgba_chunked_matches_float64_reference(self):
        rng = np.random.default_rng(99)
        a = rng.integers(0, 256, (137, 53, 4), dtype=np.uint8)
        b = a.copy()
        # Inject non-zero RGB under alpha == 0 (must normalize to (0,0,0,0) in PSNR) and small perturbations elsewhere.
        a[:20, :, 3] = 0
        a[:20, :, :3] = 250
        b[:20, :, 3] = 0
        b[:20, :, :3] = 10
        b[20:, :, :3] = np.clip(b[20:, :, :3].astype(np.int16) + rng.integers(-5, 6, (117, 53, 3)), 0, 255).astype(np.uint8)
        # Full float64 reference
        na, nb = a.copy(), b.copy()
        na[na[..., 3] == 0] = 0
        nb[nb[..., 3] == 0] = 0
        ref_mse = float(np.mean((na.astype(np.float64) - nb.astype(np.float64)) ** 2))
        ref_psnr = 10.0 * np.log10((255.0 ** 2) / ref_mse)
        self.assertAlmostEqual(rules.psnr_rgba(a, b, chunk_rows=7), ref_psnr, places=12)
        self.assertAlmostEqual(rules.psnr_rgba(a, b, chunk_rows=128), ref_psnr, places=12)
        # Identical visible pixels (differing only in alpha == 0 RGB garbage) -> inf dB.
        c = a.copy()
        c[:20, :, :3] = 0
        self.assertEqual(rules.psnr_rgba(a, c, chunk_rows=11), float("inf"))

    def test_p8_quant_dxt_trial_compresses_unnormalized_rgba(self):
        from unittest.mock import patch
        # Construct a > 256-color partial-alpha texture (DXT5 fallback) with high p8-quant PSNR (> 50 dB, so the
        # DXT trial definitely runs) where alpha==0 pixels carry non-zero RGB (255, 0, 255, 0). The DXT trial inside
        # _eval_p8_quant_vs_dxt must pass original un-normalized RGBA to subst.encode (matching build_file fallback).
        yy, xx = np.mgrid[0:64, 0:64]
        img = np.stack([
            ((xx // 8) * 32 + (xx % 4)).astype(np.uint8),
            ((yy // 8) * 32 + (yy % 2)).astype(np.uint8),
            np.full((64, 64), 120, np.uint8),
            np.where(yy < 16, 0, np.where(yy < 32, 128, 255)).astype(np.uint8),
        ], axis=-1)
        img[:16, :, 0] = 255
        img[:16, :, 1] = 0
        img[:16, :, 2] = 255
        self.assertGreater(rules.unique_colors(img), 256)
        seen_transparent_rgb = []
        real_encode = subst.encode

        def spy_encode(rgba, fmt):
            if fmt in (subst.DXT1, subst.DXT1A, subst.DXT5):
                tmask = rgba[..., 3] == 0
                if tmask.any():
                    seen_transparent_rgb.append(int(rgba[tmask][..., :3].max()))
            return real_encode(rgba, fmt)

        p8_cache = {}
        with patch.object(subst, "encode", side_effect=spy_encode):
            rules._eval_p8_quant_vs_dxt(img, 64, 64, "DXT5", 64, 64, p8_cache=p8_cache)
        self.assertGreaterEqual(p8_cache["psnr_p8"], rules.P8_QUANT_MIN_PSNR)
        self.assertTrue(seen_transparent_rgb)
        self.assertEqual(seen_transparent_rgb[0], 255)

    def test_decode_bc3_matches_pillow(self):
        from PIL import Image
        rng = np.random.default_rng(13)
        img = rng.integers(0, 256, (32, 48, 4), dtype=np.uint8)
        img[:8, :, 3] = 200  # solid alpha block
        img[8:16, :16, 3] = 0
        img[8:16, 16:32, 3] = 255  # 6-value alpha interpolation range
        bc3 = subst.encode(img, subst.DXT5)
        got = rules.decode_bc3(bc3, 48, 32)
        pil = np.asarray(Image.frombytes("RGBA", (48, 32), bc3, "bcn", 3), dtype=np.uint8)
        # Allow <= 1 LSB rounding difference in RGB interpolation if Pillow rounds differently; alpha must be exact.
        self.assertTrue(np.array_equal(got[..., 3], pil[..., 3]))
        self.assertLessEqual(int(np.abs(got[..., :3].astype(np.int16) - pil[..., :3].astype(np.int16)).max()), 1)

    def test_mask_outside_rects_zeros_dead_pixels_and_preserves_margin(self):
        # 64x64 texture: active sprite rect [10..20, 10..20] has 2 colors; dead background outside has 2000 colors.
        img = _many_colors(2000, alpha=255)
        img[9:22, 9:22] = (200, 100, 50, 255)
        img[12:18, 12:18] = (255, 255, 255, 255)
        self.assertGreater(rules.unique_colors(img), 1000)
        masked, dead = rules.mask_outside_rects(img, [(10.0, 10.0, 20.0, 20.0)], margin=1)
        self.assertGreater(dead, 0)
        # 1 px outward margin [9..21) is preserved, strictly outside is zeroed -> 2 visible + transparent = 3 colors!
        self.assertEqual(rules.unique_colors(masked), 3)
        self.assertTrue(np.array_equal(masked[9:21, 9:21], img[9:21, 9:21]))
        self.assertTrue((masked[:9, :] == 0).all())
        self.assertTrue((masked[21:, :] == 0).all())
        # Empty box list leaves image untouched.
        same, d0 = rules.mask_outside_rects(img, [])
        self.assertIs(same, img)
        self.assertEqual(d0, 0)

    def test_extract_sprite_uv_box_respects_polygon_uvs_and_uv_transform(self):
        import struct
        tb = build_pack.texture_build
        # 1) Explicit channel-4 UV stream extending past textureRect:
        uvs = struct.pack("<8f", 0.05, 0.10, 0.50, 0.10, 0.50, 0.80, 0.05, 0.80)
        pos = struct.pack("<12f", *([0.0] * 12))  # 4 vertices * 12 bytes = 48 bytes (16-byte aligned)
        sprite_uv = {
            "m_Rect": {"x": 20.0, "y": 20.0, "width": 10.0, "height": 10.0},
            "m_RD": {
                "textureRect": {"x": 20.0, "y": 20.0, "width": 10.0, "height": 10.0},
                "uvTransform": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 0.0},
                "settingsRaw": 0,
                "m_VertexData": {
                    "m_VertexCount": 4,
                    "m_Channels": [
                        {"stream": 0, "offset": 0, "format": 0, "dimension": 3},
                        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
                        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
                        {"stream": 0, "offset": 0, "format": 0, "dimension": 0},
                        {"stream": 1, "offset": 0, "format": 0, "dimension": 2},
                    ],
                    "m_DataSize": pos + uvs,
                },
            },
        }
        box = tb.extract_sprite_uv_box(sprite_uv, tw=100, th=200)
        for got_v, exp_v in zip(box, (5.0, 20.0, 50.0, 160.0)):
            self.assertAlmostEqual(got_v, exp_v, places=4)

        # 2) Position stream + uvTransform extending past textureRect:
        pos2 = struct.pack("<12f", -0.5, -0.5, 0.0, 0.5, -0.5, 0.0, 0.5, 0.5, 0.0, -0.5, 0.5, 0.0)
        sprite_uvt = {
            "m_Rect": {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0},
            "m_RD": {
                "textureRect": {"x": 40.0, "y": 40.0, "width": 10.0, "height": 10.0},
                "uvTransform": {"x": 100.0, "y": 60.0, "z": 100.0, "w": 70.0},
                "settingsRaw": 0,
                "m_VertexData": {
                    "m_VertexCount": 4,
                    "m_Channels": [{"stream": 0, "offset": 0, "format": 0, "dimension": 3}],
                    "m_DataSize": pos2,
                },
            },
        }
        box2 = tb.extract_sprite_uv_box(sprite_uvt, tw=200, th=200)
        # x in [60-50, 60+50] = [10, 110], y in [70-50, 70+50] = [20, 120]
        self.assertEqual(box2, (10.0, 20.0, 110.0, 120.0))

    def test_audit_sprite_textures_rejects_non_sprite_and_readable_and_merges_cross_file(self):
        import struct
        from unittest.mock import patch
        tb = build_pack.texture_build

        class FakeObj:
            def __init__(self, fname, pid, tname, data=None, raw=b"", fail_tt=False, fail_raw=False):
                self.assets_file = SimpleNamespace(name=fname)
                self.path_id = pid
                self.type = SimpleNamespace(name=tname)
                self._data = data
                self._raw = raw
                self._fail_tt = fail_tt
                self._fail_raw = fail_raw

            def read(self):
                return self._data

            def read_typetree(self):
                if self._fail_tt:
                    raise RuntimeError("corrupt typetree")
                return self._data

            def get_raw_data(self):
                if self._fail_raw:
                    raise RuntimeError("corrupt raw payload")
                return self._raw

        def mk_tex(fname, pid, filt=0, readable=False):
            return FakeObj(fname, pid, "Texture2D", SimpleNamespace(
                m_Width=100, m_Height=100, m_IsReadable=readable,
                m_TextureSettings=SimpleNamespace(m_FilterMode=filt),
            ))

        def mk_spr(fname, pid, fid, tpid, x, y, w, h, sec=None):
            rd = {"texture": {"m_FileID": fid, "m_PathID": tpid},
                  "textureRect": {"x": x, "y": y, "width": w, "height": h}}
            if sec:
                rd["secondaryTextures"] = [{"texture": {"m_FileID": sec[0], "m_PathID": sec[1]}}]
            return FakeObj(fname, pid, "Sprite", {"m_RD": rd})

        def mk_image_mb(fname, pid, script_pid, mat_pid, spr_pid):
            # MonoBehaviour header (32B) + m_Material (12B) + Color (16B) + raycastTarget (4B)
            # + raycastPadding (16B) + maskable (4B) + ncalls=0 (4B) + m_Sprite (12B)
            hdr = struct.pack("<iqiiqi", 0, 0, 1, 0, script_pid, 0)
            body = (struct.pack("<iq", 0, mat_pid) + b"\0" * 40 + struct.pack("<i", 0) +
                    struct.pack("<iq", 0, spr_pid))
            return FakeObj(fname, pid, "MonoBehaviour", raw=hdr + body)

        # File A holds 18 textures:
        #   1: Sprite-exclusive Point non-readable with built-in Sprites-Default + null UI Image mat + cross-file Sprite -> ELIGIBLE
        #   2: Referenced by Sprite AND Material -> REJECTED
        #   3: Referenced by Sprite AND MonoBehaviour raw bytes (RawImage / TMP_SpriteAsset) -> REJECTED
        #   4: Readable Point Sprite texture -> REJECTED
        #   5: Bilinear Sprite texture -> REJECTED
        #   6: Referenced by Sprite AND Sprite.secondaryTextures -> REJECTED
        #   7: Referenced by Sprite AND ResourceManager.m_Container -> REJECTED
        #   8: Referenced by Sprite AND AnimationClip direct Texture2D pptrCurveMapping -> REJECTED
        #   9: Referenced by Sprite AND a consumer whose read_typetree() fails (fail-closed raw scan) -> REJECTED
        #  10: Referenced by SpriteRenderer using custom UV-displacing shader (WaterReflection) -> REJECTED
        #  11: Referenced by UI Image MonoBehaviour using custom shader (DoodleDraw) -> REJECTED
        #  12: Referenced by a Sprite whose read_typetree() fails (fail-closed raw scan) -> REJECTED
        #  13: Referenced by Sprite targeted by AnimationClip pptrCurveMapping (may play on custom-mat renderer) -> REJECTED
        #  14: Referenced by Sprite held inside a non-Image custom MonoBehaviour -> REJECTED
        #  15: Referenced by Sprite held inside a UI Image whose MonoScript failed to parse -> REJECTED
        #  16: Referenced by Sprite inside a short (< 32 byte) MonoBehaviour payload -> REJECTED
        #  17: Referenced by SpriteRenderer with Material named "Sprites-Default" but resolved Custom/Displace shader -> REJECTED
        #  18: Referenced by SpriteRenderer with Material named "Sprites-Default" & external unity_builtin_extra shader -> ELIGIBLE
        mb_hdr = struct.pack("<iqiiqi", 0, 0, 1, 0, 0, 0)
        mb_raw = mb_hdr + struct.pack("<iq", 0, 3)
        custom_script_mb_raw = struct.pack("<iqiiqi", 0, 0, 1, 0, 151, 0) + struct.pack("<iq", 0, 114)
        short_mb_raw = b"\0" * 4 + struct.pack("<iq", 0, 116)  # 16 bytes (< 32B)

        file_a_objs = [
            mk_tex("a.assets", 1, filt=0, readable=False),
            mk_tex("a.assets", 2, filt=0, readable=False),
            mk_tex("a.assets", 3, filt=0, readable=False),
            mk_tex("a.assets", 4, filt=0, readable=True),
            mk_tex("a.assets", 5, filt=1, readable=False),
            mk_tex("a.assets", 6, filt=0, readable=False),
            mk_tex("a.assets", 7, filt=0, readable=False),
            mk_tex("a.assets", 8, filt=0, readable=False),
            mk_tex("a.assets", 9, filt=0, readable=False),
            mk_tex("a.assets", 10, filt=0, readable=False),
            mk_tex("a.assets", 11, filt=0, readable=False),
            mk_tex("a.assets", 12, filt=0, readable=False),
            mk_tex("a.assets", 13, filt=0, readable=False),
            mk_tex("a.assets", 14, filt=0, readable=False),
            mk_tex("a.assets", 15, filt=0, readable=False),
            mk_tex("a.assets", 16, filt=0, readable=False),
            mk_tex("a.assets", 17, filt=0, readable=False),
            mk_tex("a.assets", 18, filt=0, readable=False),
            mk_tex("a.assets", 19, filt=0, readable=False),
            mk_tex("a.assets", 20, filt=0, readable=False),
            mk_tex("a.assets", 21, filt=0, readable=False),
            mk_tex("a.assets", 22, filt=0, readable=False),
            mk_tex("a.assets", 23, filt=0, readable=False),
            mk_tex("a.assets", 24, filt=0, readable=False),
            mk_tex("a.assets", 25, filt=0, readable=False),
            mk_tex("a.assets", 26, filt=0, readable=False),
            mk_tex("a.assets", 27, filt=0, readable=False),
            mk_tex("a.assets", 28, filt=0, readable=False),
            mk_spr("a.assets", 101, 0, 1, 10, 10, 20, 20),
            mk_spr("a.assets", 102, 0, 2, 10, 10, 20, 20),
            mk_spr("a.assets", 103, 0, 3, 10, 10, 20, 20),
            mk_spr("a.assets", 104, 0, 4, 10, 10, 20, 20),
            mk_spr("a.assets", 105, 0, 5, 10, 10, 20, 20),
            mk_spr("a.assets", 106, 0, 6, 10, 10, 20, 20, sec=(0, 6)),
            mk_spr("a.assets", 107, 0, 7, 10, 10, 20, 20),
            mk_spr("a.assets", 108, 0, 8, 10, 10, 20, 20),
            mk_spr("a.assets", 109, 0, 9, 10, 10, 20, 20),
            mk_spr("a.assets", 110, 0, 10, 10, 10, 20, 20),
            mk_spr("a.assets", 111, 0, 11, 10, 10, 20, 20),
            mk_spr("a.assets", 112, 0, 12, 10, 10, 20, 20),
            mk_spr("a.assets", 113, 0, 13, 10, 10, 20, 20),
            mk_spr("a.assets", 114, 0, 14, 10, 10, 20, 20),
            mk_spr("a.assets", 115, 0, 15, 10, 10, 20, 20),
            mk_spr("a.assets", 116, 0, 16, 10, 10, 20, 20),
            mk_spr("a.assets", 117, 0, 17, 10, 10, 20, 20),
            mk_spr("a.assets", 118, 0, 18, 15, 25, 10, 10),
            mk_spr("a.assets", 1190, 0, 19, 10, 10, 20, 20),
            mk_spr("a.assets", 1200, 0, 20, 10, 10, 20, 20),
            mk_spr("a.assets", 1210, 0, 21, 10, 10, 20, 20),
            mk_spr("a.assets", 1220, 0, 22, 10, 10, 20, 20),
            mk_spr("a.assets", 1230, 0, 23, 10, 10, 20, 20),
            mk_spr("a.assets", 1240, 0, 24, 10, 10, 20, 20),
            mk_spr("a.assets", 1250, 0, 25, 10, 10, 20, 20),
            mk_spr("a.assets", 1260, 0, 26, 10, 10, 20, 20),
            mk_spr("a.assets", 1270, 0, 27, 10, 10, 20, 20),
            mk_spr("a.assets", 1280, 0, 28, 10, 10, 20, 20),
            # Second Sprite on tex 12 whose typetree fails -> raw bytes contain (0, 12) -> fail closed!
            FakeObj("a.assets", 119, "Sprite", raw=b"\0" * 8 + struct.pack("<iq", 0, 12), fail_tt=True),
            FakeObj("a.assets", 150, "MonoScript", {"m_Namespace": "UnityEngine.UI", "m_ClassName": "Image"}),
            FakeObj("a.assets", 151, "MonoScript", {"m_Namespace": "Game", "m_ClassName": "CustomBanner"}),
            FakeObj("a.assets", 152, "MonoScript", fail_tt=True),  # unparsed MonoScript for tex 15's Image
            FakeObj("a.assets", 153, "MonoScript", {"m_Namespace": "", "m_ClassName": "Image"}),  # empty-namespace Image -> NOT UnityEngine.UI.Image!
            FakeObj("a.assets", 160, "Shader", {"m_ParsedForm": {"m_Name": "Sprites/Default"}}),
            FakeObj("a.assets", 161, "Shader", {"m_ParsedForm": {"m_Name": "Shader Graphs/WaterReflection"}}),
            FakeObj("a.assets", 162, "Shader", {"m_ParsedForm": {"m_Name": "2DxFX_Extra_Shaders/DoodleDraw"}}),
            FakeObj("a.assets", 163, "Shader", {"m_ParsedForm": {"m_Name": "Custom/Displace"}}),
            FakeObj("a.assets", 170, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 0, "m_PathID": 160}}),
            FakeObj("a.assets", 171, "Material", {"m_Name": "WaterReflection", "m_Shader": {"m_FileID": 0, "m_PathID": 161}}),
            FakeObj("a.assets", 172, "Material", {"m_Name": "DoodleDraw", "m_Shader": {"m_FileID": 0, "m_PathID": 162}}),
            # Spoofed material named "Sprites-Default" but bound to resolved Custom/Displace shader -> REJECTED!
            FakeObj("a.assets", 173, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 0, "m_PathID": 163}}),
            # Built-in material referencing external unity_builtin_extra (m_FileID=1 -> externals[0]) -> ELIGIBLE!
            FakeObj("a.assets", 174, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 1, "m_PathID": 10753}}),
            # "Sprites-Default" referencing unresolved custom.assets (m_FileID=2 -> externals[1]) -> REJECTED!
            FakeObj("a.assets", 175, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 2, "m_PathID": 500}}),
            # "Sprites-Default" with invalid out-of-range m_FileID=99 -> REJECTED!
            FakeObj("a.assets", 176, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 99, "m_PathID": 500}}),
            # "Sprites-Default" with non-integer shader IDs (1.5, "bad", None) -> REJECTED without crashing _walk_pptrs!
            FakeObj("a.assets", 177, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": 1.5, "m_PathID": 10753}}),
            FakeObj("a.assets", 178, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": "bad", "m_PathID": 10753}}),
            FakeObj("a.assets", 179, "Material", {"m_Name": "Sprites-Default", "m_Shader": {"m_FileID": None, "m_PathID": 10753}}),
            FakeObj("a.assets", 200, "Material", {
                "m_Name": "DirectTexMat", "m_Shader": {"m_FileID": 0, "m_PathID": 160},
                "m_SavedProperties": {"m_TexEnvs": [("_MainTex", {"m_Texture": {"m_FileID": 0, "m_PathID": 2}})]}
            }),
            FakeObj("a.assets", 201, "MonoBehaviour", raw=mb_raw),
            FakeObj("a.assets", 202, "ResourceManager", {
                "m_Container": [("ui/icon", {"m_FileID": 0, "m_PathID": 7})],
                "m_DependentAssets": [{"m_FileID": 0, "m_PathID": 1}],  # transitive preload must NOT disqualify tex 1
            }),
            FakeObj("a.assets", 203, "AnimationClip", {
                "m_ClipBindingConstant": {"pptrCurveMapping": [
                    {"m_FileID": 0, "m_PathID": 8},    # direct Texture2D ref
                    {"m_FileID": 0, "m_PathID": 113},  # animated Sprite ref (tex 13)
                ]}
            }),
            # Consumer whose typetree fails -> raw bytes contain (0, 9) -> fail closed!
            FakeObj("a.assets", 204, "ParticleSystem", raw=b"\0" * 4 + struct.pack("<iq", 0, 9), fail_tt=True),
            # SpriteRenderer on tex 1 with built-in Sprites-Default -> stays eligible.
            FakeObj("a.assets", 205, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 101},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 170}],
            }),
            # SpriteRenderer on tex 10 with custom WaterReflection material -> REJECTED.
            FakeObj("a.assets", 206, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 110},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 171}],
            }),
            # SpriteRenderer with null initial m_Sprite and custom material (may play AnimationClip on sprite 113).
            FakeObj("a.assets", 2060, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 0},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 171}],
            }),
            # UI Image on tex 1 with null m_Material (default UI/Default) -> stays eligible.
            mk_image_mb("a.assets", 207, 150, 0, 101),
            # UI Image on tex 11 with DoodleDraw material -> REJECTED.
            mk_image_mb("a.assets", 208, 150, 172, 111),
            # Non-Image MonoBehaviour referencing Sprite 114 (tex 14) -> REJECTED.
            FakeObj("a.assets", 209, "MonoBehaviour", raw=custom_script_mb_raw),
            # UI Image whose MonoScript (152) failed to parse -> fail closed -> tex 15 REJECTED.
            mk_image_mb("a.assets", 210, 152, 0, 115),
            # Short (< 32 byte) MonoBehaviour payload referencing Sprite 116 (tex 16) -> REJECTED.
            FakeObj("a.assets", 211, "MonoBehaviour", raw=short_mb_raw),
            # SpriteRenderer on tex 17 with "Sprites-Default" material whose resolved shader is Custom/Displace -> REJECTED.
            FakeObj("a.assets", 212, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 117},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 173}],
            }),
            # SpriteRenderer on tex 18 with "Sprites-Default" material referencing external unity_builtin_extra -> ELIGIBLE.
            FakeObj("a.assets", 213, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 118},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 174}],
            }),
            # Empty-namespace Image referencing Sprite 1190 (tex 19) -> NOT UnityEngine.UI.Image -> REJECTED!
            mk_image_mb("a.assets", 214, 153, 0, 1190),
            # SpriteRenderer with malformed m_Materials [None] (tex 20) and [{}] (tex 21) -> REJECTED!
            FakeObj("a.assets", 215, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1200},
                "m_Materials": [None],
            }),
            FakeObj("a.assets", 216, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1210},
                "m_Materials": [{}],
            }),
            # MonoBehaviour with truncated name alignment padding (n=1 -> padded fields=36, len=33) carrying Sprite 1220 -> REJECTED!
            FakeObj("a.assets", 217, "MonoBehaviour",
                    raw=b"\0" * 16 + struct.pack("<iq", 0, 1220) + struct.pack("<i", 1) + b"x"),
            # SpriteRenderer on tex 23 ("Sprites-Default" + unresolved custom.assets shader) -> REJECTED!
            FakeObj("a.assets", 218, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1230},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 175}],
            }),
            # SpriteRenderer on tex 24 ("Sprites-Default" + invalid shader m_FileID=99) -> REJECTED!
            FakeObj("a.assets", 219, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1240},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 176}],
            }),
            # SpriteRenderer on tex 25 with fractional m_PathID=0.5 in m_Materials -> REJECTED!
            FakeObj("a.assets", 220, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1250},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 0.5}],
            }),
            # SpriteRenderers on tex 26, 27, 28 with non-integer shader IDs (1.5, "bad", None) -> REJECTED!
            FakeObj("a.assets", 221, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1260},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 177}],
            }),
            FakeObj("a.assets", 222, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1270},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 178}],
            }),
            FakeObj("a.assets", 223, "SpriteRenderer", {
                "m_Sprite": {"m_FileID": 0, "m_PathID": 1280},
                "m_Materials": [{"m_FileID": 0, "m_PathID": 179}],
            }),
        ]
        # File B has a cross-file Sprite referencing File A's tex 1 (m_FileID = 1 -> externals[0] = "a.assets")!
        file_b_objs = [
            mk_spr("b.assets", 301, 1, 1, 50, 60, 15, 25),
        ]

        def fake_load(_data_dir, fname):
            if fname == "a.assets":
                return SimpleNamespace(objects=file_a_objs), ["unity_builtin_extra", "custom.assets"]
            return SimpleNamespace(objects=file_b_objs), ["a.assets"]

        with tempfile.TemporaryDirectory() as d:
            with patch.object(subst, "serialized_files", return_value=["a.assets", "b.assets"]), \
                 patch.object(tb, "_load_with_externals", side_effect=fake_load):
                audit_res = tb.audit_sprite_textures(d, jobs=1)
        self.assertEqual(set(audit_res["a.assets"]["mask_boxes"].keys()), {1, 18})
        self.assertEqual(sorted(audit_res["a.assets"]["mask_boxes"][1]),
                         [(10.0, 10.0, 30.0, 30.0), (50.0, 60.0, 65.0, 85.0)])
        self.assertEqual(audit_res["a.assets"]["mask_boxes"][18], [(15.0, 25.0, 25.0, 35.0)])
        self.assertEqual(audit_res["a.assets"]["sprite_ids"], set(range(1, 29)))

        # Failing get_raw_data() on a MonoBehaviour or failed-typetree object must fail closed (taint all candidates).
        for bad_obj in (
            FakeObj("a.assets", 900, "MonoBehaviour", fail_raw=True),
            FakeObj("a.assets", 901, "ParticleSystem", fail_tt=True, fail_raw=True),
        ):
            objs_fail = [
                mk_tex("a.assets", 1, filt=0, readable=False),
                mk_spr("a.assets", 101, 0, 1, 10, 10, 20, 20),
                bad_obj,
            ]
            with tempfile.TemporaryDirectory() as d:
                with patch.object(subst, "serialized_files", return_value=["a.assets"]), \
                     patch.object(tb, "_load_with_externals", return_value=(SimpleNamespace(objects=objs_fail), [])):
                    res_fail = tb.audit_sprite_textures(d, jobs=1)
            self.assertEqual(res_fail["a.assets"]["mask_boxes"], {})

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

    def test_paletted_formats_round_trip_through_subst(self):
        self.assertEqual(build_pack.FORMATS["P4_ABGR"], subst.P4_ABGR)
        self.assertEqual(build_pack.FORMATS["P8_ABGR"], subst.P8_ABGR)
        c10 = _many_colors(10, binary_zero=True)[:15, :17]
        c60 = _many_colors(60, binary_zero=True)[:19, :23]
        c450 = _many_colors(450, binary_zero=True)[:37, :41]
        p4 = subst.mip_chain(c10, build_pack.FORMATS["P4_ABGR"], 1)
        p8 = subst.mip_chain(c60, build_pack.FORMATS["P8_ABGR"], 1)
        p8q = subst.encode_paletted(c450, bits=8, quantize=True)
        # Lossless P4/P8 decode bit-for-bit identical (with alpha==0 normalized).
        c10_norm = c10.copy(); c10_norm[c10_norm[..., 3] == 0] = 0
        c60_norm = c60.copy(); c60_norm[c60_norm[..., 3] == 0] = 0
        self.assertTrue(np.array_equal(subst.decode_paletted(p4, 17, 15, subst.P4_ABGR), c10_norm))
        self.assertTrue(np.array_equal(subst.decode_paletted(p8, 23, 19, subst.P8_ABGR), c60_norm))
        self.assertEqual(len(p8q), subst.level_bytes(subst.P8_ABGR, 41, 37))
        with tempfile.TemporaryDirectory() as d:
            w = subst.Writer("Steam build 1", lz4=True)
            for pid, (nm, img, fmt_id, raw) in enumerate((
                ("p4", c10, subst.P4_ABGR, p4),
                ("p8", c60, subst.P8_ABGR, p8),
                ("p8q", c450, subst.P8_ABGR, p8q),
            ), 1):
                h, wd = img.shape[:2]
                info = subst.AssetInfo(nm, wd, h, 4, 1, wd * h * 4, subst.INLINE, None, 0, wd * h * 4, b"\1" * 32)
                w.add("level0", pid, info, fmt_id, wd, h, 1, raw)
            manifest = w.write(Path(d))
            m, _ = subst.verify_pack(manifest)
            self.assertEqual([r.fmt for r in m.textures], [subst.P4_ABGR, subst.P8_ABGR, subst.P8_ABGR])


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

    def test_substitutes_compacted_serialized_files_and_validates_strictly(self):
        comp_dir = self.pack / "compacted"
        comp_dir.mkdir()
        comp_bytes = b"compacted-sharedassets0"
        comp_file = comp_dir / "sharedassets0.assets"
        comp_file.write_bytes(comp_bytes)
        orig = self.staging["files"]["sharedassets0.assets"]
        self.staging["compacted"] = [{
            "name": "sharedassets0.assets",
            "size": orig["size"],
            "sha256": orig["sha256"],
            "compacted_size": len(comp_bytes),
            "compacted_sha256": hashlib.sha256(comp_bytes).hexdigest(),
        }]
        self.staging["atlas_compact"] = {
            "textures_compacted": 1,
            "written_serialized": ["sharedassets0.assets"],
        }
        self.write_staging()
        files, sizes = stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertEqual(dict((n, f) for f, n in files)["sharedassets0.assets"], comp_file.resolve())
        self.assertEqual(sizes["compacted"], 1)

        # Tampered compacted copy is refused.
        comp_file.write_bytes(b"compacted-sharedassetsX")
        self.refused("isn't the copy")
        comp_file.write_bytes(comp_bytes)

        # Wrong original size or hash is refused.
        self.staging["compacted"][0]["size"] = orig["size"] + 1
        self.write_staging()
        self.refused("another file")
        self.staging["compacted"][0]["size"] = orig["size"]

        # Overlap between compacted and stripped is refused.
        self.staging["compacted"].append({
            "name": "level0",
            "size": self.staging["files"]["level0"]["size"],
            "sha256": self.staging["files"]["level0"]["sha256"],
            "compacted_size": 10,
            "compacted_sha256": "0" * 64,
        })
        self.write_staging()
        self.refused("listed more than once")
        self.staging["compacted"].pop()

        # Overlap between compacted and streams is refused.
        self.staging["compacted"].append({
            "name": "sharedassets0.assets.resS",
            "size": 10,
            "sha256": "0" * 64,
            "compacted_size": 10,
            "compacted_sha256": "0" * 64,
        })
        self.write_staging()
        self.refused("listed in both")
        self.staging["compacted"].pop()

        # Path traversal in compacted name is refused.
        self.staging["compacted"][0]["name"] = "../sharedassets0.assets"
        self.write_staging()
        self.refused("invalid file name")
        self.staging["compacted"][0]["name"] = "sharedassets0.assets"

        # Stray stream not in data folder (e.g. an unstripped .compact.resS) is refused.
        self.staging["streams"].append("sharedassets0.assets.compact.ress")
        self.write_staging()
        self.refused("leaves out")
        self.staging["streams"].pop()

        # Sprite-only rewritten file listed in atlas_compact.written_serialized must be in stripped/compacted.
        self.staging["atlas_compact"] = {
            "textures_compacted": 1,
            "written_serialized": ["sharedassets0.assets", "sharedassets18.assets"],
        }
        self.write_staging()
        self.refused("atlas-compacted file(s) missing")

        # Missing written_serialized when textures_compacted > 0 is refused.
        self.staging["atlas_compact"] = {"textures_compacted": 1}
        self.write_staging()
        self.refused("missing written_serialized")

        # Complete written_serialized (all covered by stripped or compacted) succeeds.
        self.staging["atlas_compact"] = {
            "textures_compacted": 1,
            "written_serialized": ["sharedassets0.assets", "level0"],
        }
        self.write_staging()
        files, sizes = stage.slim(self.listing(), self.pack, "Steam build 1")
        self.assertEqual(sizes["compacted"], 1)

    def test_refuses_manifest_compact_stream_without_replacement_or_metadata(self):
        # A manifest.bin containing a `.compact.resS` texture record must fail closed when:
        # 1) atlas_compact metadata is absent/null (even if the texture-bearing file is replaced in compacted),
        # 2) atlas_compact.written_serialized is empty [], or
        # 3) the texture-bearing file itself is missing from stripped/compacted.
        w = subst.Writer("Steam build 1", lz4=False)
        info = subst.AssetInfo(
            name="t", width=4, height=4, texture_format=4, mip_count=1, complete_image_size=64,
            data_kind=subst.STREAM, stream_path="sharedassets0.assets.compact.resS", data_offset=0,
            data_size=64, source_sha256=b"\x01" * 32,
        )
        w.add("sharedassets0.assets", 10, info, subst.RGBA8, 4, 4, 1, b"\0" * 64)
        manifest = w.write(self.pack)
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        (self.pack / subst.REQUIRED_NAME).write_text(digest + "\n", encoding="ascii")
        self.staging["manifest_sha256"] = digest
        comp_dir = self.pack / "compacted"
        comp_dir.mkdir(exist_ok=True)
        comp_bytes = b"compacted-sa0"
        (comp_dir / "sharedassets0.assets").write_bytes(comp_bytes)
        orig = self.staging["files"]["sharedassets0.assets"]
        self.staging["compacted"] = [{
            "name": "sharedassets0.assets",
            "size": orig["size"],
            "sha256": orig["sha256"],
            "compacted_size": len(comp_bytes),
            "compacted_sha256": hashlib.sha256(comp_bytes).hexdigest(),
        }]
        # 1) Absent or null atlas_compact metadata is refused even when the texture-bearing file is replaced.
        self.staging.pop("atlas_compact", None)
        self.write_staging()
        self.refused("missing atlas_compact metadata")
        self.staging["atlas_compact"] = None
        self.write_staging()
        self.refused("missing atlas_compact metadata")

        # 2) Empty written_serialized list is refused.
        self.staging["atlas_compact"] = {"textures_compacted": 1, "written_serialized": []}
        self.write_staging()
        self.refused("written_serialized is empty")

        # 3) Incomplete written_serialized that omits a manifest-compacted file is refused even when both
        #    replacements exist on disk.
        self.staging["atlas_compact"] = {"textures_compacted": 1, "written_serialized": ["level0"]}
        self.write_staging()
        self.refused("omits compacted file(s)")

        # 4) Texture-bearing file missing from stripped/compacted is refused even when listed in written_serialized.
        self.staging["compacted"] = []
        self.staging["atlas_compact"] = {
            "textures_compacted": 1,
            "written_serialized": ["sharedassets0.assets", "level0"],
        }
        self.write_staging()
        self.refused("atlas-compacted file(s) missing")


class AtlasCompactPackIntegration(unittest.TestCase):
    """build_pack.py helpers for integrating Radical's tools/atlas-compact."""

    def test_overlay_view_overlays_compacted_files_and_resources(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            orig = root / "orig"
            overlay = root / "overlay"
            view = root / "view"
            (orig / "Resources").mkdir(parents=True)
            overlay.mkdir()
            (orig / "sharedassets0.assets").write_bytes(b"orig-sa0")
            (orig / "sharedassets1.assets").write_bytes(b"orig-sa1")
            (orig / "Resources" / "unity_builtin_extra").write_bytes(b"builtin")
            (overlay / "sharedassets0.assets").write_bytes(b"comp-sa0")
            (overlay / "sharedassets0.assets.compact.resS").write_bytes(b"stream-sa0")

            build_pack.build_overlay_view(orig, overlay, view)
            self.assertEqual((view / "sharedassets0.assets").read_bytes(), b"comp-sa0")
            self.assertEqual((view / "sharedassets1.assets").read_bytes(), b"orig-sa1")
            self.assertEqual((view / "sharedassets0.assets.compact.resS").read_bytes(), b"stream-sa0")
            self.assertEqual((view / "Resources" / "unity_builtin_extra").read_bytes(), b"builtin")
            # Original game folder untouched.
            self.assertEqual((orig / "sharedassets0.assets").read_bytes(), b"orig-sa0")

    def test_write_compacted_files_skips_stripped_and_clears_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            comp, orig, out = root / "comp", root / "orig", root / "out"
            comp.mkdir()
            orig.mkdir()
            for name, ob, cb in (
                ("sharedassets1.assets", b"orig-1111", b"comp-11"),
                ("sharedassets2.assets", b"orig-2222", b"comp-22"),
            ):
                (orig / name).write_bytes(ob)
                (comp / name).write_bytes(cb)
            out.mkdir()
            (out / "stale.assets").write_bytes(b"old")

            res = build_pack.write_compacted_files(
                comp, orig, ["sharedassets1.assets", "sharedassets2.assets"], ["SharedAssets1.assets"], out
            )
            self.assertEqual([e["name"] for e in res], ["sharedassets2.assets"])
            self.assertEqual(res[0]["size"], len(b"orig-2222"))
            self.assertEqual(res[0]["sha256"], hashlib.sha256(b"orig-2222").hexdigest())
            self.assertEqual(res[0]["compacted_size"], len(b"comp-22"))
            self.assertEqual(res[0]["compacted_sha256"], hashlib.sha256(b"comp-22").hexdigest())
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["sharedassets2.assets"])

            # Empty serialized_names clears stale files (e.g. --no-atlas-compact over existing pack dir).
            res2 = build_pack.write_compacted_files(comp, orig, [], [], out)
            self.assertEqual(res2, [])
            self.assertEqual(list(out.iterdir()), [])

    def test_reconcile_compact_streams_fail_closed_and_orphaned_orig_streams(self):
        from unittest import mock

        orig_files = {
            "sharedassets1.assets.ress": {"name": "sharedassets1.assets.resS", "size": 100, "sha256": "a" * 64},
            "sharedassets2.assets.ress": {"name": "sharedassets2.assets.resS", "size": 200, "sha256": "b" * 64},
            "sharedassets3.assets.ress": {"name": "sharedassets3.assets.resS", "size": 300, "sha256": "c" * 64},
        }
        # 1) Uncovered .compact.resS fails closed.
        with self.assertRaises(RuntimeError) as e:
            build_pack.reconcile_compact_streams(
                Path("."), [], ["sharedassets1.assets.compact.resS"], [], {"streams": []}, orig_files
            )
        self.assertIn("not fully substituted", str(e.exception))

        # 2) Covered .compact.resS is removed from skippable; orphaned Texture2D-only original stream is added,
        #    while streams still referenced in inv["streams"] or referenced by AudioClip are NOT added.
        def _mk_tex_obj(file_name, stream_path):
            tex = SimpleNamespace(
                m_Name="t", m_Width=4, m_Height=4, m_TextureFormat=4, m_MipCount=1,
                m_CompleteImageSize=64, image_data=b"", m_IsReadable=False,
                m_StreamData=SimpleNamespace(path=stream_path, offset=0, size=64),
            )
            return SimpleNamespace(
                assets_file=SimpleNamespace(name=file_name),
                type=SimpleNamespace(name="Texture2D"),
                read=lambda t=tex: t,
            )

        def _mk_audio_obj(file_name, stream_path):
            return SimpleNamespace(
                assets_file=SimpleNamespace(name=file_name),
                type=SimpleNamespace(name="AudioClip"),
                parse_as_dict=lambda p=stream_path: {"m_Resource": {"m_Source": p, "m_Offset": 0, "m_Size": 32}},
            )

        fake_env = SimpleNamespace(objects=[
            _mk_tex_obj("sharedassets1.assets", "archive:/x/sharedassets1.assets.resS"),
            _mk_tex_obj("sharedassets1.assets", "archive:/x/sharedassets2.assets.resS"),
            _mk_audio_obj("sharedassets1.assets", "archive:/x/sharedassets2.assets.resS"),
            _mk_tex_obj("sharedassets1.assets", "archive:/x/sharedassets3.assets.resS"),
        ])
        inv = {"streams": [
            {"path": "sharedassets1.assets.compact.resS", "class": "Texture2D", "offset": 0, "size": 32},
            # sharedassets3.assets.resS still has another active reader in inv
            {"path": "sharedassets3.assets.resS", "class": "Texture2D", "offset": 0, "size": 64},
        ]}
        with tempfile.TemporaryDirectory() as d, mock.patch("UnityPy.load", return_value=fake_env):
            got = build_pack.reconcile_compact_streams(
                Path(d),
                ["sharedassets1.assets"],
                ["sharedassets1.assets.compact.resS"],
                ["sharedassets1.assets.compact.ress"],
                inv,
                orig_files,
            )
        # sharedassets1.assets.compact.ress removed; sharedassets1.assets.ress added (orphaned Texture2D-only);
        # sharedassets2.assets.ress NOT added (had AudioClip); sharedassets3.assets.ress NOT added (still in inv).
        self.assertEqual(got, ["sharedassets1.assets.ress"])

    def test_run_atlas_compact_parses_written_files_dicts_and_rejects_nested_paths(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            schemas = root / "schemas"
            schemas.mkdir()
            (schemas / f"{build_pack.ATLAS_COMPACT_SCHEMA}.bin").write_bytes(b"rtts")
            fake_ac = SimpleNamespace(
                load_readable_allowlist=lambda p: set(),
                CompactConfig=lambda **kw: SimpleNamespace(**kw),
                compact_game_data=lambda **kw: {
                    "summary": {"textures_compacted": 2},
                    "written_files": [
                        {"name": "sharedassets9.assets", "orig_size": 100, "new_size": 90, "sha256": "a" * 64},
                        {"name": "sharedassets9.assets.compact.resS", "orig_size": 0, "new_size": 50, "sha256": "b" * 64},
                    ],
                },
            )
            with mock.patch.object(build_pack, "load_atlas_compact_tool", return_value=fake_ac):
                rep, ser, streams = build_pack.run_atlas_compact(root / "data", root / "out", schemas)
            self.assertEqual(ser, ["sharedassets9.assets"])
            self.assertEqual(streams, ["sharedassets9.assets.compact.resS"])
            self.assertEqual(rep["summary"]["textures_compacted"], 2)

            # Nested path inside written_files fails closed.
            fake_ac.compact_game_data = lambda **kw: {
                "summary": {},
                "written_files": [{"name": "Resources/unity_builtin_extra"}],
            }
            with mock.patch.object(build_pack, "load_atlas_compact_tool", return_value=fake_ac):
                with self.assertRaises(RuntimeError) as e:
                    build_pack.run_atlas_compact(root / "data", root / "out", schemas)
            self.assertIn("non-top-level", str(e.exception))

    def test_reconcile_compact_streams_audits_resources_and_fails_closed_on_unreadable(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            orig_dir = root / "orig"
            work_dir = root / "view"
            (orig_dir / "Resources" / "sub").mkdir(parents=True)
            work_dir.mkdir(parents=True)
            # Nested file only in orig_dir (not in shallow overlay work_dir).
            extra = orig_dir / "Resources" / "sub" / "nested_extra"
            extra.write_bytes(b"placeholder")
            orig_files = {
                "sharedassets1.assets.ress": {"name": "sharedassets1.assets.resS", "size": 100, "sha256": "a" * 64},
                "sharedassets2.assets.ress": {"name": "sharedassets2.assets.resS", "size": 100, "sha256": "b" * 64},
            }

            def _mk_tex_obj(file_name, stream_path):
                tex = SimpleNamespace(
                    m_Name="t", m_Width=4, m_Height=4, m_TextureFormat=4, m_MipCount=1,
                    m_CompleteImageSize=64, image_data=b"", m_IsReadable=False,
                    m_StreamData=SimpleNamespace(path=stream_path, offset=0, size=64),
                )
                return SimpleNamespace(
                    assets_file=SimpleNamespace(name=file_name),
                    type=SimpleNamespace(name="Texture2D"),
                    read=lambda t=tex: t,
                )

            def _sf_env(name, objs):
                return SimpleNamespace(files={name: SimpleNamespace(objects=objs)}, objects=objs)

            # 1) A surviving reader in nested orig_dir/Resources/sub/nested_extra retains sharedassets1.assets.ress
            #    AND removes sharedassets2.assets.ress even when it was already present in initial skippable!
            def fake_load_surviving(path):
                p = Path(path)
                if p.name == "nested_extra":
                    return _sf_env("nested_extra", [
                        _mk_tex_obj("nested_extra", "sharedassets1.assets.resS"),
                        _mk_tex_obj("nested_extra", "sharedassets2.assets.resS"),
                    ])
                return _sf_env("sharedassets1.assets", [_mk_tex_obj("sharedassets1.assets", "sharedassets1.assets.resS")])

            with mock.patch("UnityPy.load", side_effect=fake_load_surviving):
                got = build_pack.reconcile_compact_streams(
                    orig_dir, ["sharedassets1.assets"], ["sharedassets1.assets.compact.resS"],
                    ["sharedassets1.assets.compact.ress", "sharedassets2.assets.ress"],
                    {"streams": []}, orig_files, work_data_dir=work_dir,
                )
            self.assertEqual(got, [])

            # 2) An extra file that UnityPy loads as a raw non-SerializedFile reader (zero objects, no exception)
            #    fails closed and clears ALL original stream omissions (including those already in skippable).
            def fake_load_raw_reader(path):
                if Path(path).name == "nested_extra":
                    return SimpleNamespace(files={"nested_extra": SimpleNamespace()}, objects=[])
                return _sf_env("sharedassets1.assets", [_mk_tex_obj("sharedassets1.assets", "sharedassets1.assets.resS")])

            with mock.patch("UnityPy.load", side_effect=fake_load_raw_reader):
                got2 = build_pack.reconcile_compact_streams(
                    orig_dir, ["sharedassets1.assets"], ["sharedassets1.assets.compact.resS"],
                    ["sharedassets1.assets.compact.ress", "sharedassets2.assets.ress"],
                    {"streams": []}, orig_files, work_data_dir=work_dir,
                )
            self.assertEqual(got2, [])

            # 3) An unreadable extra file raising an exception fails closed and clears ALL original stream omissions.
            def fake_load_unreadable(path):
                if Path(path).name == "nested_extra":
                    raise ValueError("corrupt serialized file")
                return _sf_env("sharedassets1.assets", [_mk_tex_obj("sharedassets1.assets", "sharedassets1.assets.resS")])

            with mock.patch("UnityPy.load", side_effect=fake_load_unreadable):
                got3 = build_pack.reconcile_compact_streams(
                    orig_dir, ["sharedassets1.assets"], ["sharedassets1.assets.compact.resS"],
                    ["sharedassets1.assets.compact.ress", "sharedassets2.assets.ress"],
                    {"streams": []}, orig_files, work_data_dir=work_dir,
                )
            self.assertEqual(got3, [])

    def test_combined_compaction_and_inline_stripping_path(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            orig_dir = root / "orig"
            comp_dir = root / "comp"
            view_dir = root / "view"
            out_dir = root / "out"
            orig_dir.mkdir()
            comp_dir.mkdir()

            orig_both = b"ORIG-SHARED-9-INLINE-AND-COMPACT"
            comp_both = b"COMP-SHARED-9-WITH-INLINE"
            stripped_both = b"COMP-SHARED-9-STRIPPED"
            orig_only = b"ORIG-SHARED-10-COMPACT-ONLY"
            comp_only = b"COMP-SHARED-10"

            (orig_dir / "sharedassets9.assets").write_bytes(orig_both)
            (orig_dir / "sharedassets10.assets").write_bytes(orig_only)
            (comp_dir / "sharedassets9.assets").write_bytes(comp_both)
            (comp_dir / "sharedassets10.assets").write_bytes(comp_only)

            build_pack.build_overlay_view(orig_dir, comp_dir, view_dir)
            m = SimpleNamespace(textures=[
                SimpleNamespace(
                    file="sharedassets9.assets", path_id=42,
                    asset=SimpleNamespace(data_kind=subst.INLINE),
                ),
            ])
            seen_strip_paths = []

            def fake_strip(src, ids):
                seen_strip_paths.append((Path(src), set(ids), Path(src).read_bytes()))
                return stripped_both, [(42, "tex", len(comp_both) - len(stripped_both))]

            with mock.patch.object(build_pack.strip_inline, "strip", side_effect=fake_strip), \
                    mock.patch.object(build_pack.strip_inline, "verify"):
                stripped = build_pack.strip_files(view_dir, m, out_dir / "stripped", orig_data_dir=orig_dir)

            # strip_files must read the compacted copy from view_dir, but record orig_dir's size/sha256.
            self.assertEqual(len(seen_strip_paths), 1)
            self.assertEqual(seen_strip_paths[0][2], comp_both)
            self.assertEqual(len(stripped), 1)
            self.assertEqual(stripped[0]["name"], "sharedassets9.assets")
            self.assertEqual(stripped[0]["size"], len(orig_both))
            self.assertEqual(stripped[0]["sha256"], hashlib.sha256(orig_both).hexdigest())
            self.assertEqual(stripped[0]["stripped_size"], len(stripped_both))
            self.assertEqual(stripped[0]["stripped_sha256"], hashlib.sha256(stripped_both).hexdigest())
            self.assertEqual((out_dir / "stripped" / "sharedassets9.assets").read_bytes(), stripped_both)

            # write_compacted_files must skip sharedassets9.assets (already in stripped/) and emit only sharedassets10.
            compacted = build_pack.write_compacted_files(
                comp_dir, orig_dir,
                ["sharedassets9.assets", "sharedassets10.assets"],
                [s["name"] for s in stripped],
                out_dir / "compacted",
            )
            self.assertEqual([e["name"] for e in compacted], ["sharedassets10.assets"])
            self.assertEqual((out_dir / "compacted" / "sharedassets10.assets").read_bytes(), comp_only)
            self.assertFalse((out_dir / "compacted" / "sharedassets9.assets").exists())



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
