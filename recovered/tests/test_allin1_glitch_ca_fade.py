"""Tests for Vita AllIn1SpriteShader GLITCH_ON, CHROMABERR_ON, and FADE_ON Cg optimizations."""

import math
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_allin1_changecolor_hsv import f16, f32, preprocess_cg, sat

REPO = Path(__file__).resolve().parents[2]
CG_DIR = REPO / "recovered" / "cg"
ALLIN1_FRAGS = ("allin1.frag.cg",)


def frac32(x: float) -> float:
    xf = f32(x)
    return f32(xf - math.floor(xf))


def glitch_hash12(px: float, py: float) -> float:
    """Float32 simulation of glitchHash12(float2 p) in allin1-*.frag.cg."""
    p3x = frac32(f32(px) * f32(0.1031))
    p3y = frac32(f32(py) * f32(0.1031))
    p3z = p3x
    dot_v = f32(
        f32(p3x * f32(p3y + f32(33.33)))
        + f32(p3y * f32(p3z + f32(33.33)))
        + f32(p3z * f32(p3x + f32(33.33)))
    )
    p3x = f32(p3x + dot_v)
    p3y = f32(p3y + dot_v)
    p3z = f32(p3z + dot_v)
    return frac32(f32(f32(p3x + p3y) * p3z))


def dxbc_sin_hash(px: float, py: float) -> float:
    """Reference DXBC sin-dot hash: frac(sin(dot(p, float2(127.1, 311.7))) * 43758.5453123)."""
    d = f32(f32(f32(px) * f32(127.1)) + f32(f32(py) * f32(311.7)))
    return frac32(f32(math.sin(d) * f32(43758.5453123)))


def dxbc_glitch_x(uv, time_xy, glitch_amount, glitch_size, random_seed=0.0):
    """Reference DXBC GLITCH_ON offset using dxbc_sin_hash."""
    gx, gy = f32(uv[0]), f32(f32(uv[1]) - f32(0.5))
    t2x = math.floor(f32(frac32(time_xy[0]) * f32(12.0) + f32(50.0)))
    t2y = math.floor(f32(frac32(time_xy[1]) * f32(12.0) + f32(50.0)))
    gc = frac32(f32(dxbc_sin_hash(f32(t2x * 2.0), t2y) + f32(random_seed)))
    gscale = f32(f32(glitch_amount) * f32(0.02) * gc)
    c1x = f32(math.floor(f32(gx * f32(f32(24.0) * f32(glitch_size)))) * f32(4.0 * t2x))
    c1y = f32(math.floor(f32(gy * f32(f32(19.0) * f32(glitch_size)))) * f32(4.0 * t2y))
    c2x = f32(math.floor(f32(gx * f32(f32(38.0) * f32(glitch_size)))) * f32(4.0 * t2x))
    c2y = f32(math.floor(f32(gy * f32(f32(14.0) * f32(glitch_size)))) * f32(4.0 * t2y))
    ga = frac32(f32(dxbc_sin_hash(c1x, c1y) + f32(random_seed)))
    gb = frac32(f32(dxbc_sin_hash(c2x, c2y) + f32(random_seed)))
    gab = f32(ga * gb)
    return f32(f32(f32(gab * gab) * gab) * gscale)


def eval_glitch_x(uv, time_xy, glitch_amount, glitch_size, random_seed=0.0):
    """Float32 simulation of the optimized GLITCH_ON offset."""
    if abs(f32(glitch_amount)) <= f32(0.0001):
        return f32(0.0)
    gx, gy = f32(uv[0]), f32(f32(uv[1]) - f32(0.5))
    t2x = math.floor(f32(frac32(time_xy[0]) * f32(12.0) + f32(50.0)))
    t2y = math.floor(f32(frac32(time_xy[1]) * f32(12.0) + f32(50.0)))
    gc = frac32(f32(glitch_hash12(f32(t2x * 2.0), t2y) + f32(random_seed)))
    gscale = f32(f32(glitch_amount) * f32(0.02) * gc)
    c1x = f32(math.floor(f32(gx * f32(f32(24.0) * f32(glitch_size)))) * f32(4.0 * t2x))
    c1y = f32(math.floor(f32(gy * f32(f32(19.0) * f32(glitch_size)))) * f32(4.0 * t2y))
    c2x = f32(math.floor(f32(gx * f32(f32(38.0) * f32(glitch_size)))) * f32(4.0 * t2x))
    c2y = f32(math.floor(f32(gy * f32(f32(14.0) * f32(glitch_size)))) * f32(4.0 * t2y))
    ga = frac32(f32(glitch_hash12(c1x, c1y) + f32(random_seed)))
    gb = frac32(f32(glitch_hash12(c2x, c2y) + f32(random_seed)))
    gab = f32(ga * gb)
    return f32(f32(f32(gab * gab) * gab) * gscale)


def eval_chromaberr(sample_fn, uv, vtx_color, ca_amount, ca_alpha=0.4, main_uv=None, glitch_amount=0.0):
    """Half-precision evaluation of bit-exact guarded CHROMABERR_ON (with optional GLITCH_ON main_uv)."""
    if main_uv is None:
        main_uv = uv
    reads = [0]
    def counted_sample(coord):
        reads[0] += 1
        return sample_fn(coord)

    raw = [f16(x) for x in counted_sample(main_uv)]
    col = [f16(x) for x in vtx_color]
    c = [f16(raw[i] * col[i]) for i in range(4)]
    if f32(ca_amount) != f32(0.0):
        off = f32(f32(ca_amount) * f32(0.1))
        r_tex = [f16(x) for x in counted_sample((f32(uv[0] + off), uv[1]))]
        b_tex = [f16(x) for x in counted_sample((f32(uv[0] - off), uv[1]))]
        ca_r = [f16(r_tex[i] * col[i]) for i in range(4)]
        ca_b = [f16(b_tex[i] * col[i]) for i in range(4)]
        c[0] = f16(ca_r[0] * ca_r[3])
        c[2] = f16(ca_b[2] * ca_b[3])
        c[3] = max(c[3], f16(max(ca_r[3], ca_b[3]) * f16(ca_alpha)))
    else:
        if abs(f32(glitch_amount)) > f32(0.0001):
            u_tex = [f16(x) for x in counted_sample(uv)]
            ca0 = [f16(u_tex[i] * col[i]) for i in range(4)]
        else:
            ca0 = list(c)
        c[0] = f16(ca0[0] * ca0[3])
        c[2] = f16(ca0[2] * ca0[3])
        c[3] = max(c[3], f16(ca0[3] * f16(ca_alpha)))
    return tuple(c), reads[0]


def dxbc_chromaberr(sample_fn, uv, vtx_color, ca_amount, ca_alpha=0.4, main_uv=None):
    """Unoptimized DXBC reference for CHROMABERR_ON (always 2 extra samples at uv +/- caOff)."""
    if main_uv is None:
        main_uv = uv
    raw = [f16(x) for x in sample_fn(main_uv)]
    col = [f16(x) for x in vtx_color]
    c = [f16(raw[i] * col[i]) for i in range(4)]
    off = f32(f32(ca_amount) * f32(0.1))
    r_tex = [f16(x) for x in sample_fn((f32(uv[0] + off), uv[1]))]
    b_tex = [f16(x) for x in sample_fn((f32(uv[0] - off), uv[1]))]
    ca_r = [f16(r_tex[i] * col[i]) for i in range(4)]
    ca_b = [f16(b_tex[i] * col[i]) for i in range(4)]
    c[0] = f16(ca_r[0] * ca_r[3])
    c[2] = f16(ca_b[2] * ca_b[3])
    c[3] = max(c[3], f16(max(ca_r[3], ca_b[3]) * f16(ca_alpha)))
    return tuple(c)


def eval_fade(c_rgba, base_alpha, fade_tex_r, burn_rgba, fade_amount, burn_width=0.025, burn_trans=0.075, burn_col=(1.0, 1.0, 0.0, 1.0), burn_glow=2.0):
    """Exact evaluation of FP32-normalized + half2-smoothstep FADE_ON matching allin1.frag.cg, returning (rgba, sampled_fade, sampled_burn)."""
    ftr = max(f32(f32(burn_trans) - f32(0.01)), f32(0.002))
    inv_ftr = f32(f32(1.0) / ftr)
    fade_lo_scaled = f32(f32(f32(fade_amount) + f32(0.01)) * inv_ftr)
    burn_lo_scaled = f32(f32(f32(fade_amount) - f32(burn_width)) * f32(10.0))
    burn_tint = [
        f16(f32(burn_col[0]) * f32(burn_glow)),
        f16(f32(burn_col[1]) * f32(burn_glow)),
        f16(f32(burn_col[2]) * f32(burn_glow)),
        f16(burn_col[3]),
    ]
    c = [f16(x) for x in c_rgba]
    if f32(fade_amount) <= f32(f32(-0.01) - ftr):
        return tuple(c), False, False
    ft = f32(fade_tex_r)
    ft1 = f16(sat(f32(f32(ft * inv_ftr) - fade_lo_scaled)))
    fa = f16(f16(ft1 * ft1) * f16(f16(3.0) - f16(f16(2.0) * ft1)))
    out_a = f16(c[3] * fa)
    c[3] = out_a
    if f32(fade_amount) <= f32(0.0):
        return tuple(c), True, False
    bt0 = f16(sat(f32(f32(ft * f32(10.0)) - burn_lo_scaled)))
    bm = min(f16(f16(f16(bt0 * bt0) * f16(f16(3.0) - f16(f16(2.0) * bt0))) * f16(fade_amount)), f16(1.0))
    ba = f16(base_alpha)
    burn_w = f16(bm * f16(ba - f16(ba * out_a)))
    btex = [f16(x) for x in burn_rgba]
    out = [f16(c[i] + f16(f16(btex[i] * burn_tint[i]) * burn_w)) for i in range(4)]
    return tuple(out), True, True


def dxbc_fade(c_rgba, base_alpha, fade_tex_r, burn_rgba, fade_amount, burn_width=0.025, burn_trans=0.075, burn_col=(1.0, 1.0, 0.0, 1.0), burn_glow=2.0):
    """Unoptimized DXBC reference for FADE_ON (always evaluates both fade and burn)."""
    ftr = max(f32(f32(burn_trans) - f32(0.01)), f32(0.002))
    c = [f16(x) for x in c_rgba]
    ft = f32(fade_tex_r)
    bt0 = sat(f32(f32(ft - f32(f32(fade_amount) - f32(burn_width))) * f32(10.0)))
    bm = f16(sat(f32(f32(bt0 * bt0 * f32(3.0 - 2.0 * bt0)) * f32(fade_amount))))
    btex = [f16(f16(burn_rgba[i]) * bm) for i in range(4)]
    ba = f16(base_alpha)
    bcol = [
        f16(f16(btex[0] * f16(burn_col[0] * burn_glow)) * ba),
        f16(f16(btex[1] * f16(burn_col[1] * burn_glow)) * ba),
        f16(f16(btex[2] * f16(burn_col[2] * burn_glow)) * ba),
        f16(f16(btex[3] * f16(burn_col[3])) * ba),
    ]
    ft1 = sat(f32(f32(ft - f32(f32(fade_amount) + f32(0.01))) / ftr))
    fa = f16(ft1 * ft1 * (3.0 - 2.0 * ft1))
    out_a = f16(c[3] * fa)
    inv_a = f16(f16(1.0) - out_a)
    return tuple(
        f16((c[i] if i < 3 else out_a) + f16(bcol[i] * inv_a)) for i in range(4)
    )


class AllIn1GlitchCaFadeSourceTest(unittest.TestCase):
    def test_glitch_uses_transcendental_free_hash_and_uniform_guard(self):
        for fname in ALLIN1_FRAGS:
            src = (CG_DIR / fname).read_text(encoding="utf-8")
            pp = preprocess_cg(src, {"GLITCH_ON", "HAS__Time", "HAS__RandomSeed", "HAS__GlitchAmount", "HAS__GlitchSize"})
            code_only = re.sub(r"//.*", "", pp)
            self.assertIn("glitchHash12", code_only, fname)
            self.assertNotIn("sin(", code_only, f"{fname} GLITCH_ON must not use transcendental sin()")
            self.assertIn("if (abs(_GlitchAmount) > 0.0001)", code_only, fname)

    def test_chromaberr_uniform_guard_and_fade_basealpha_inside_branch(self):
        base_src = (CG_DIR / "allin1.frag.cg").read_text(encoding="utf-8")
        ca_pp = preprocess_cg(base_src, {"CHROMABERR_ON", "HAS__ChromAberrAmount", "HAS__ChromAberrAlpha"})
        self.assertIn("if (_ChromAberrAmount != 0.0)", ca_pp)

        # DISTORT_ON must allow CHROMABERR_ON and COLORRAMP_ON (no !defined(DISTORT_ON) suppression).
        dist_ca_pp = preprocess_cg(base_src, {
            "DISTORT_ON", "CHROMABERR_ON", "COLORRAMP_ON",
            "HAS__ChromAberrAmount", "HAS__ChromAberrAlpha",
            "HAS__ColorRampLuminosity", "HAS__ColorRampBlend",
        })
        self.assertIn("_ChromAberrAmount", dist_ca_pp)
        self.assertIn("_ColorRampTex", dist_ca_pp)
        self.assertIn("caOff", dist_ca_pp)
        self.assertIn("crLum", dist_ca_pp)

        # AllIn1SpriteShaderUiMask: UNITY_UI_CLIP_RECT and UNITY_UI_ALPHACLIP across plain, DISTORT_ON, and FADE_ON.
        vert_src = (CG_DIR / "allin1.vert.cg").read_text(encoding="utf-8")
        for combo, expected_slot in (
            ({"UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect", "HAS__ScreenParams", "HAS_glstate_matrix_projection"}, "TEXCOORD1"),
            ({"DISTORT_ON", "UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"}, "TEXCOORD1"),
            ({"FADE_ON", "UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"}, "TEXCOORD3"),
        ):
            v_pp = preprocess_cg(vert_src, combo)
            f_pp = preprocess_cg(base_src, combo)
            self.assertIn(f"o_mask : {expected_slot}", v_pp)
            self.assertIn(f"uiMask : {expected_slot}", f_pp)
            self.assertIn("c.a *= (half)(uiM.x * uiM.y);", f_pp)
            self.assertIn("clip(c.a - half(0.001));", f_pp)
        plain_v_pp = preprocess_cg(vert_src, {"HAS__MainTex_ST"})
        self.assertNotIn("o_mask", plain_v_pp)
        plain_f_pp = preprocess_cg(base_src, {"HAS__Color", "HAS__Alpha"})
        self.assertNotIn("uiMask", plain_f_pp)

        # TextMeshPro/Bitmap straight-alpha clip: col.a *= clipMul (never premultiply col.rgb *= clipMul).
        tmp_src = (CG_DIR / "tmp-bitmap.frag.cg").read_text(encoding="utf-8")
        tmp_pp = preprocess_cg(tmp_src, {"UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"})
        self.assertIn("col.a *= clipMul;", tmp_pp)
        self.assertNotIn("col *= clipMul;", tmp_pp)

        for fname in ALLIN1_FRAGS:
            src = (CG_DIR / fname).read_text(encoding="utf-8")
            # GLITCH_ON + FADE_ON (no OUTBASE_ON): baseAlpha must NOT be sampled outside FADE_ON's if block,
            # and _FadeBurnTex must be guarded by if (_FadeAmount > 0.0).
            gf_pp = preprocess_cg(src, {"GLITCH_ON", "FADE_ON", "HAS__GlitchAmount", "HAS__FadeAmount", "HAS__FadeBurnTransition"})
            before_fade, after_fade = gf_pp.split("if (_FadeAmount > -0.01 - ftr)", 1)
            self.assertNotIn("baseAlpha", before_fade, f"{fname} must not sample baseAlpha before active FADE_ON guard")
            self.assertIn("if (_FadeAmount > 0.0)", after_fade, f"{fname} must guard _FadeBurnTex fetch with _FadeAmount > 0.0")
            before_burn, after_burn = after_fade.split("if (_FadeAmount > 0.0)", 1)
            self.assertNotIn("_FadeBurnTex", re.sub(r"//.*", "", before_burn), f"{fname} must not sample _FadeBurnTex before _FadeAmount > 0.0")
            self.assertIn("fadeBaseAlpha", after_burn, f"{fname} must compute fadeBaseAlpha inside _FadeAmount > 0.0 guard")

            # When DISTORT_ON is off, FADE_ON + ATLAS_ON UV normalization is hoisted into allin1.vert.cg
            # with a defensive zero-span guard; when DISTORT_ON is on, it stays inside if (_FadeAmount > -0.01 - ftr)
            # in allin1.frag.cg with the same zero-span guard.
            vert_src = (CG_DIR / "allin1.vert.cg").read_text(encoding="utf-8")
            va_pp = preprocess_cg(vert_src, {"FADE_ON", "ATLAS_ON", "HAS__MainTex_ST"})
            self.assertIn("max(float2(_MaxXUV - _MinXUV, _MaxYUV - _MinYUV), float2(1e-6, 1e-6))", va_pp,
                          "allin1.vert.cg FADE_ON ATLAS_ON must guard zero-span UV divisions")
            fa_pp = preprocess_cg(src, {
                "FADE_ON", "ATLAS_ON", "HAS__FadeAmount", "HAS__FadeBurnTransition",
                "HAS__MinXUV", "HAS__MaxXUV", "HAS__MinYUV", "HAS__MaxYUV",
            })
            self.assertNotIn("fadeAtlasInv", re.sub(r"//.*", "", fa_pp),
                             f"{fname} non-DISTORT FADE_ON ATLAS_ON must hoist atlas UV math to vertex stage")
            fad_pp = preprocess_cg(src, {
                "DISTORT_ON", "FADE_ON", "ATLAS_ON", "HAS__FadeAmount", "HAS__FadeBurnTransition",
                "HAS__MinXUV", "HAS__MaxXUV", "HAS__MinYUV", "HAS__MaxYUV",
            })
            fad_before, fad_after = fad_pp.split("if (_FadeAmount > -0.01 - ftr)", 1)
            self.assertNotIn("fadeAtlasInv", re.sub(r"//.*", "", fad_before),
                             f"{fname} DISTORT_ON must keep ATLAS_ON division inside FADE_ON guard")
            self.assertIn("max(float2(_MaxXUV - _MinXUV, _MaxYUV - _MinYUV), float2(1e-6, 1e-6))", fad_after,
                          f"{fname} DISTORT_ON FADE_ON ATLAS_ON must guard zero-span UV divisions")

            # Plain variant (no keywords): no baseAlpha declaration, no glitchHash12, no extra tex2D.
            plain_pp = preprocess_cg(src, {"HAS__Color", "HAS__Alpha"})
            self.assertNotIn("baseAlpha", plain_pp, f"{fname} plain variant must not declare unreferenced baseAlpha")
            self.assertNotIn("glitchHash12", plain_pp, f"{fname} plain variant must not include glitchHash12")


class AllIn1GlitchCaFadeParityTest(unittest.TestCase):
    def test_glitch_zero_is_exact_identity_and_hash_matches_sin_distribution(self):
        # Zero _GlitchAmount produces exact 0.0 UV offset across all UVs/times/seeds.
        for u in (0.0, 0.25, 0.5, 0.73, 1.0):
            for v in (0.0, 0.2, 0.5, 0.85, 1.0):
                self.assertEqual(eval_glitch_x((u, v), (12.34, 246.8), 0.0, 1.0, 0.0), 0.0)
                self.assertEqual(eval_glitch_x((u, v), (12.34, 246.8), 0.0, 0.0, 7.5), 0.0)

        # Direct hash12 statistical distribution over 10,000+ integer-scaled grid inputs vs DXBC sin hash.
        # glitchHash12 is intentionally a transcendental-free pseudo-random approximation (not per-cell
        # seed-identical to sin()), so validate uniform [0, 1) mean (~0.5) and std (~0.289).
        h_vals = []
        for ix in range(-50, 51):
            for iy in range(-50, 51):
                if (ix, iy) == (0, 0):
                    continue
                h_vals.append(glitch_hash12(float(ix * 4 * 53), float(iy * 4 * 57)))
        self.assertGreaterEqual(len(h_vals), 10000)
        self.assertTrue(all(0.0 <= v < 1.0 for v in h_vals))
        h_mean = sum(h_vals) / len(h_vals)
        h_std = math.sqrt(sum((v - h_mean) ** 2 for v in h_vals) / len(h_vals))
        self.assertAlmostEqual(h_mean, 0.5, delta=0.03)
        self.assertAlmostEqual(h_std, 1.0 / math.sqrt(12.0), delta=0.03)

        # Compare glitchX distribution across 10,000+ (uv, time) samples at ShowScaryMira params (6.0, 1.0)
        # against the reference DXBC sin-hash formula: matching mean, std, non-zero trigger rate, and max bound.
        opt_samples = []
        ref_samples = []
        for ti in range(40):
            tx = 0.05 + ti * 0.025
            ty = tx * 20.0
            for ix in range(1, 17):
                u = ix / 17.0
                for iy in range(1, 17):
                    v = iy / 17.0
                    opt_samples.append(eval_glitch_x((u, v), (tx, ty), 6.0, 1.0, 0.0))
                    ref_samples.append(dxbc_glitch_x((u, v), (tx, ty), 6.0, 1.0, 0.0))
        self.assertGreaterEqual(len(opt_samples), 10000)

        def summarize(xs):
            n = len(xs)
            mu = sum(xs) / n
            sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / n)
            trig = sum(1 for x in xs if x > 1e-4) / n
            return mu, sd, trig, max(xs)

        opt_mu, opt_sd, opt_trig, opt_max = summarize(opt_samples)
        ref_mu, ref_sd, ref_trig, ref_max = summarize(ref_samples)
        self.assertAlmostEqual(opt_mu, ref_mu, delta=0.0025)
        self.assertAlmostEqual(opt_sd, ref_sd, delta=0.004)
        self.assertAlmostEqual(opt_trig, ref_trig, delta=0.05)
        self.assertGreater(opt_max, 0.05)
        self.assertLessEqual(opt_max, 6.0 * 0.02 + 1e-5)
        self.assertLessEqual(ref_max, 6.0 * 0.02 + 1e-5)

    def test_chromaberr_zero_and_active_parity(self):
        def gradient_tex(uv):
            u = sat(uv[0])
            return (u, 0.5, 1.0 - u, 1.0)

        def translucent_tex(uv):
            u = sat(uv[0])
            return (u, 0.7, 1.0 - u, 0.5)

        # 1. Idle FakeGlitch_FinalMirror (_GlitchAmount == 0, explicit glitch_x == 0.0, _ChromAberrAmount == 0):
        #    0 extra tex2D samples (1 total) and bit-exact match with unoptimized DXBC on both opaque & translucent pixels!
        uv = (0.4, 0.5)
        for tex_fn in (gradient_tex, translucent_tex):
            out0, reads0 = eval_chromaberr(tex_fn, uv, (1.0, 1.0, 1.0, 1.0), 0.0, 0.4, main_uv=uv, glitch_amount=0.0)
            ref0 = dxbc_chromaberr(tex_fn, uv, (1.0, 1.0, 1.0, 1.0), 0.0, 0.4, main_uv=uv)
            self.assertEqual(reads0, 1, "idle CHROMABERR_ON must perform 0 extra tex2D reads")
            self.assertEqual(out0, ref0, "idle CHROMABERR_ON must be bit-exact to DXBC")

        # 2. Active FakeGlitch_FinalMirror ShowScaryMira (_GlitchAmount == 6.0, _ChromAberrAmount == 0.0):
        #    Test explicit non-zero glitch_x values (independent of hash) against exact DXBC formula:
        #    Only 1 extra tex2D sample (2 total, not 3) and bit-exact magenta/green RGB-split parity with DXBC!
        for gx in (0.015, 0.045, 0.11):
            main_uv = (f32(0.37 + gx), 0.62)
            for tex_fn in (gradient_tex, translucent_tex):
                out_g, reads_g = eval_chromaberr(tex_fn, (0.37, 0.62), (1.0, 1.0, 1.0, 1.0), 0.0, 0.4, main_uv=main_uv, glitch_amount=6.0)
                ref_g = dxbc_chromaberr(tex_fn, (0.37, 0.62), (1.0, 1.0, 1.0, 1.0), 0.0, 0.4, main_uv=main_uv)
                self.assertEqual(reads_g, 2, "active glitch + ca==0 must share 1 unglitched tex2D read")
                self.assertEqual(out_g, ref_g, "active glitch + ca==0 must preserve exact RGB-split glitch")

        # 3. Active _ChromAberrAmount (including tiny nonzero 0.00009 and standard 0.1): 3 total reads, exact DXBC match.
        for ca_amt in (0.00009, 0.1):
            for gx, ga in ((0.0, 0.0), (0.04, 6.0)):
                main_uv = (f32(uv[0] + gx), uv[1])
                out_act, reads_act = eval_chromaberr(gradient_tex, uv, (1.0, 1.0, 1.0, 1.0), ca_amt, 0.4, main_uv=main_uv, glitch_amount=ga)
                ref_act = dxbc_chromaberr(gradient_tex, uv, (1.0, 1.0, 1.0, 1.0), ca_amt, 0.4, main_uv=main_uv)
                self.assertEqual(reads_act, 3)
                self.assertEqual(out_act, ref_act)
        self.assertAlmostEqual(eval_chromaberr(gradient_tex, uv, (1.0, 1.0, 1.0, 1.0), 0.1, 0.4)[0][0], f16(0.41), places=3)
        self.assertAlmostEqual(eval_chromaberr(gradient_tex, uv, (1.0, 1.0, 1.0, 1.0), 0.1, 0.4)[0][1], f16(0.50), places=3)
        self.assertAlmostEqual(eval_chromaberr(gradient_tex, uv, (1.0, 1.0, 1.0, 1.0), 0.1, 0.4)[0][2], f16(0.61), places=3)

    def test_fade_idle_skips_extra_samples_and_active_matches(self):
        base_col = (0.8, 0.4, 0.2, 1.0)
        out_idle, s_fade, s_burn = eval_fade(base_col, 1.0, 0.5, (1.0, 0.5, 0.0, 1.0), -0.1)
        self.assertFalse(s_fade, "_FadeAmount == -0.1 must skip _FadeTex read")
        self.assertFalse(s_burn, "_FadeAmount == -0.1 must skip _FadeBurnTex read")
        self.assertEqual(out_idle, tuple(f16(x) for x in base_col))

        # WhiteRoom WaterColor_2_2 (_FadeAmount = -0.03, _FadeBurnWidth = 0.0, _FadeBurnTransition = 0.5):
        # _FadeTex dissolve is active, while _FadeBurnTex is mathematically 0 and skipped bit-identically!
        for ft in (0.0, 0.1608, 0.35, 0.4863, 0.8706, 1.0):
            out_wc, sf_wc, sb_wc = eval_fade(
                (1.0, 0.0, 0.0, 0.36), 1.0, ft, (1.0, 0.8, 0.2, 1.0),
                fade_amount=-0.03, burn_width=0.0, burn_trans=0.5,
                burn_col=(0.245, 0.02, 0.0, 1.0), burn_glow=1.0,
            )
            ref_wc = dxbc_fade(
                (1.0, 0.0, 0.0, 0.36), 1.0, ft, (1.0, 0.8, 0.2, 1.0),
                fade_amount=-0.03, burn_width=0.0, burn_trans=0.5,
                burn_col=(0.245, 0.02, 0.0, 1.0), burn_glow=1.0,
            )
            self.assertTrue(sf_wc, "WaterColor_2_2 must still evaluate _FadeTex dissolve")
            self.assertFalse(sb_wc, "WaterColor_2_2 (_FadeAmount=-0.03 <= 0) must skip _FadeBurnTex fetch")
            for a, b in zip(out_wc, ref_wc):
                self.assertAlmostEqual(a, b, delta=2e-3, msg=f"WaterColor_2_2 fade parity mismatch at ft={ft}")

        # Boundary _FadeAmount == 0.0: burn is still 0 (skipped), fade alpha matches DXBC.
        out_z, sf_z, sb_z = eval_fade(base_col, 1.0, 0.02, (1.0, 0.5, 0.0, 1.0), 0.0)
        ref_z = dxbc_fade(base_col, 1.0, 0.02, (1.0, 0.5, 0.0, 1.0), 0.0)
        self.assertTrue(sf_z)
        self.assertFalse(sb_z)
        for a, b in zip(out_z, ref_z):
            self.assertAlmostEqual(a, b, delta=2e-3)

        # Active fade + burn (e.g. WaterColor_2 _FadeAmount=0.592 and generic 0.4): both reads run and match DXBC.
        for fade_amt, bw, bt, ft in ((0.4, 0.025, 0.075, 0.3), (0.592, 0.0, 0.01, 0.595), (0.592, 0.0, 0.01, 0.65)):
            out_act, sf_act, sb_act = eval_fade(base_col, 1.0, ft, (1.0, 0.5, 0.0, 1.0), fade_amt, bw, bt)
            ref_act = dxbc_fade(base_col, 1.0, ft, (1.0, 0.5, 0.0, 1.0), fade_amt, bw, bt)
            self.assertTrue(sf_act and sb_act, "active fade must evaluate both dissolve and burn")
            for a, b in zip(out_act, ref_act):
                self.assertAlmostEqual(a, b, delta=3e-3, msg=f"active fade parity mismatch at amt={fade_amt} ft={ft}")

        # Narrow dissolve transition interior sweep (WaterGround_R_Color2: _FadeAmount=0.592, _FadeBurnWidth=0.0,
        # _FadeBurnTransition=0.01 -> ftr=0.002, 1/ftr=500) across bilinearly filtered texels in [0.602, 0.604],
        # including ft=0.6032 and seamlessNoise ft=0.603170956 where FP16 ft would drift by ~0.16 alpha.
        narrow_fts = [0.602 + i * 0.0001 for i in range(21)] + [0.6032, 0.603170956]
        for ft in narrow_fts:
            out_n, sf_n, sb_n = eval_fade(base_col, 1.0, ft, (1.0, 0.5, 0.0, 1.0), 0.592, 0.0, 0.01)
            ref_n = dxbc_fade(base_col, 1.0, ft, (1.0, 0.5, 0.0, 1.0), 0.592, 0.0, 0.01)
            self.assertTrue(sf_n and sb_n)
            for a, b in zip(out_n, ref_n):
                self.assertAlmostEqual(a, b, delta=3e-3, msg=f"narrow transition drift at ft={ft}: {out_n} vs {ref_n}")
        out_act0, _, _ = eval_fade(base_col, 1.0, 0.3, (1.0, 0.5, 0.0, 1.0), 0.4)
        self.assertLess(out_act0[3], f16(1.0), "active fade reduces alpha where fadeTex < fadeAmount")


class AllIn1Psp2cgcCompileTest(unittest.TestCase):
    def test_psp2cgc_compile_and_instruction_budgets(self):
        psp2cgc = shutil.which("psp2cgc")
        if not psp2cgc:
            self.skipTest("psp2cgc not on PATH")

        base_u = ["HAS__Color", "HAS__Alpha", "HAS__MainTex_ST", "HAS__MainTex_TexelSize"]
        glitch_u = ["HAS__Time", "HAS__RandomSeed", "HAS__GlitchAmount", "HAS__GlitchSize"]
        ca_u = ["HAS__ChromAberrAmount", "HAS__ChromAberrAlpha"]
        fade_u = [
            "HAS__FadeTex_ST", "HAS__FadeBurnTex_ST", "HAS__FadeAmount",
            "HAS__FadeBurnWidth", "HAS__FadeBurnTransition", "HAS__FadeBurnColor", "HAS__FadeBurnGlow",
        ]
        dist_u = ["HAS__DistortAmount", "HAS__DistortTexXSpeed", "HAS__DistortTexYSpeed"]
        blur_u = ["HAS__BlurIntensity", "HAS__BlurHD"]
        atlas_u = ["HAS__MinXUV", "HAS__MaxXUV", "HAS__MinYUV", "HAS__MaxYUV"]

        # Actual shipped AllIn1SpriteShader fragment blobs selected by Radical in MirrorRoom 5_Room_doff & WhiteRoom:
        #   - Blob 344: FADE_ON + CHROMABERR_ON (FakeGlitch_FinalMirror idle clone, GLITCH_ON disabled)
        #   - Blob 352: FADE_ON + CHROMABERR_ON + GLITCH_ON (FakeGlitch_FinalMirror active ShowScaryMira)
        #   - WhiteRoom WaterColor_2 / WaterColor_2_2: FADE_ON + ATLAS_ON (hoisted ATLAS_ON reciprocal + burn guard)
        #   - Mira_InfiniteCorridor (low preset): BLURISHD_ON + BLUR_ON + GLITCH_ON
        #   - Mira_InfiniteCorridor (full): BLURISHD_ON + BLUR_ON + DISTORT_ON + GLITCH_ON
        cases = [
            ("allin1.frag.cg", base_u, 3, 1),
            ("allin1.frag.cg", ["FADE_ON", "ATLAS_ON"] + base_u + fade_u + atlas_u, 31, 3),
            ("allin1.frag.cg", ["FADE_ON", "CHROMABERR_ON"] + base_u + ca_u + fade_u, 52, 3),
            ("allin1.frag.cg", ["FADE_ON", "CHROMABERR_ON", "GLITCH_ON"] + base_u + glitch_u + ca_u + fade_u, 108, 3),
            ("allin1.frag.cg", ["BLURISHD_ON", "BLUR_ON", "GLITCH_ON"] + base_u + blur_u + glitch_u, 40, 1),
            ("allin1.frag.cg", ["DISTORT_ON"] + base_u + dist_u, 10, 2),
            ("allin1.frag.cg", ["DISTORT_ON", "CHROMABERR_ON", "COLORRAMP_ON"] + base_u + dist_u + ca_u + ["HAS__ColorRampLuminosity", "HAS__ColorRampBlend"], 60, 3),
            ("allin1.frag.cg", ["BLURISHD_ON", "BLUR_ON", "DISTORT_ON", "GLITCH_ON"] + base_u + blur_u + dist_u + glitch_u, 45, 2),
            ("allin1.frag.cg", ["UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"] + base_u, 20, 1),
            ("allin1.frag.cg", ["DISTORT_ON", "UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"] + base_u + dist_u, 28, 2),
            ("allin1.frag.cg", ["FADE_ON", "UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"] + base_u + fade_u, 45, 3),
            ("tmp-bitmap.frag.cg", ["UNITY_UI_CLIP_RECT", "UNITY_UI_ALPHACLIP", "HAS__ClipRect"], 25, 2),
        ]

        with tempfile.TemporaryDirectory() as td:
            for fname, defs, max_instr, exp_samp in cases:
                out = Path(td) / "out.gxp"
                cmd = [psp2cgc, "-profile", "sce_fp_psp2", "-O3", "-W4", "-Werror", "-o", str(out)]
                cmd += [f"-D{d}" for d in defs]
                cmd.append(str(CG_DIR / fname))
                r = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{fname} {defs} failed:\n{r.stdout}\n{r.stderr}")
                blob = out.read_bytes()
                instr = struct.unpack_from("<I", blob, 60)[0]
                npar = struct.unpack_from("<I", blob, 36)[0]
                tab = 40 + struct.unpack_from("<I", blob, 40)[0]
                samp = sum(
                    1 for i in range(npar)
                    if (struct.unpack_from("<H", blob, tab + i * 16 + 4)[0] & 15) == 2
                )
                self.assertLessEqual(instr, max_instr, f"{fname} {defs}: {instr} > {max_instr} SGX543 instructions")
                self.assertEqual(samp, exp_samp, f"{fname} {defs}: expected {exp_samp} samplers, got {samp}")

            # Verify allin1.vert.cg compiles cleanly under UNITY_UI_CLIP_RECT for plain, DISTORT_ON, and FADE_ON.
            ui_vert_u = ["HAS__MainTex_ST", "HAS__ClipRect", "HAS__ScreenParams", "HAS_glstate_matrix_projection",
                         "HAS__UIMaskSoftnessX", "HAS__UIMaskSoftnessY"]
            for vdefs in (
                ["UNITY_UI_CLIP_RECT"] + ui_vert_u,
                ["DISTORT_ON", "UNITY_UI_CLIP_RECT", "HAS__DistortTex_ST"] + ui_vert_u,
                ["FADE_ON", "UNITY_UI_CLIP_RECT"] + ui_vert_u,
            ):
                out_v = Path(td) / "out_v.gxp"
                vcmd = [psp2cgc, "-profile", "sce_vp_psp2", "-O3", "-W4", "-Werror", "-o", str(out_v)]
                vcmd += [f"-D{d}" for d in vdefs]
                vcmd.append(str(CG_DIR / "allin1.vert.cg"))
                vr = subprocess.run(vcmd, capture_output=True, text=True)
                self.assertEqual(vr.returncode, 0, f"allin1.vert.cg {vdefs} failed:\n{vr.stdout}\n{vr.stderr}")

            # Also verify shipping precompile_shaders.py flags (-nofastmath -nofastint) stay within budget.
            ship_cases = [
                ("allin1.frag.cg", ["FADE_ON", "ATLAS_ON"] + base_u + fade_u + atlas_u, 28, 3),
                ("allin1.frag.cg", ["FADE_ON", "CHROMABERR_ON", "GLITCH_ON"] + base_u + glitch_u + ca_u + fade_u, 106, 3),
            ]
            for fname, defs, max_instr, exp_samp in ship_cases:
                out = Path(td) / "out_ship.gxp"
                cmd = [
                    psp2cgc, "-profile", "sce_fp_psp2", "-entry", "main", "-fx", "-O3",
                    "-nofastmath", "-nofastint", "-W1", "-lang", "en", "-nocolor",
                    "-o", str(out),
                ] + [f"-D{d}" for d in defs] + [str(CG_DIR / fname)]
                r = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"shipping {fname} {defs} failed:\n{r.stdout}\n{r.stderr}")
                blob = out.read_bytes()
                instr = struct.unpack_from("<I", blob, 60)[0]
                npar = struct.unpack_from("<I", blob, 36)[0]
                tab = 40 + struct.unpack_from("<I", blob, 40)[0]
                samp = sum(
                    1 for i in range(npar)
                    if (struct.unpack_from("<H", blob, tab + i * 16 + 4)[0] & 15) == 2
                )
                self.assertLessEqual(instr, max_instr, f"shipping {fname} {defs}: {instr} > {max_instr} SGX543 instructions")
                self.assertEqual(samp, exp_samp, f"shipping {fname} {defs}: expected {exp_samp} samplers, got {samp}")


if __name__ == "__main__":
    unittest.main()
