"""Regression, CPU numerical parity, and psp2shaderperf tests for WhiteRoom & WitchLevel Vita Cg optimizations:
- AllIn1SpriteShader FADE_ON (allin1.{vert,frag}.cg)
- Shader Graphs/WaterCaustic (water-caustic.{vert,frag}.cg)
- Hovl/Particles/{Blend,Add}_CenterGlow (hovl-centerglow.vert.cg + hovl-{blend,add}-centerglow.frag.cg)
- Shader Graphs/Fire_BakedNoise (fire-baked-noise.{vert,frag}.cg)
"""

import math
import os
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
MANIFEST_PATH = CG_DIR / "cg-programs.txt"

PSP2CGC_SHIP_FLAGS = (
    "-entry", "main",
    "-fx",
    "-O3",
    "-nofastmath",
    "-nofastint",
    "-W1",
    "-lang", "en",
    "-nocolor",
)

PSP2CGC_STRICT_FLAGS = (
    "-entry", "main",
    "-fx",
    "-O3",
    "-nofastmath",
    "-nofastint",
    "-W4",
    "-Werror",
    "-lang", "en",
    "-nocolor",
)


def _find_tool(name: str, env_var: str):
    env = os.environ.get(env_var)
    if env and Path(env).is_file():
        return Path(env)
    found = shutil.which(name)
    if found:
        return Path(found)
    cand = Path(rf"C:\vitasdk\sdk\host_tools\bin\{name}.exe")
    if cand.is_file():
        return cand
    return None


def _lin_to_srgb(c: float) -> float:
    if c >= 0.003131:
        return f32((max(abs(c), 1e-6) ** 0.416667) * 1.055 - 0.055)
    return f32(c * 12.92321)


def _frac32(x: float) -> float:
    xf = f32(x)
    return f32(xf - math.floor(xf))


class ManifestAndSourceInvariantsTest(unittest.TestCase):
    def test_manifest_pairs_hoisted_vertex_programs_and_preserves_siblings(self):
        lines = [
            ln.strip().split("\t")
            for ln in MANIFEST_PATH.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#") and ln.startswith("program\t")
        ]
        by_key = {(f[1], f[2], f[3]): (f[4], f[5]) for f in lines}
        self.assertEqual(
            by_key[("Shader Graphs/WaterCaustic", "0", "-")],
            ("water-caustic.vert.cg", "water-caustic.frag.cg"),
        )
        # Other Shader Graphs must remain on shadergraph-unlit.vert.cg.
        self.assertEqual(
            by_key[("Shader Graphs/ColorGradient", "0", "-")],
            ("shadergraph-unlit.vert.cg", "color-gradient.frag.cg"),
        )
        self.assertEqual(
            by_key[("Hovl/Particles/Blend_CenterGlow", "0", "-")],
            ("hovl-centerglow.vert.cg", "hovl-blend-centerglow.frag.cg"),
        )
        self.assertEqual(
            by_key[("Hovl/Particles/Add_CenterGlow", "0", "-")],
            ("hovl-centerglow.vert.cg", "hovl-add-centerglow.frag.cg"),
        )
        # AddTrail does not have _Flow_ST / _Mask_ST and must stay on hovl-particles.vert.cg.
        self.assertEqual(
            by_key[("Hovl/Particles/AddTrail", "0", "-")],
            ("hovl-particles.vert.cg", "hovl-add-trail.frag.cg"),
        )

    def test_allin1_vertex_only_hoists_fade_when_distort_is_off(self):
        vert_src = (CG_DIR / "allin1.vert.cg").read_text(encoding="utf-8")
        strip_comments = lambda s: re.sub(r"//.*", "", s)
        # Plain (no FADE_ON): zero CrossUniforms (keeps GXM UB cache hits).
        pp_plain = strip_comments(preprocess_cg(vert_src, {"HAS__MainTex_ST"}))
        self.assertNotIn("_FadeTex_ST", pp_plain)
        self.assertNotIn("TEXCOORD1", pp_plain)
        # DISTORT_ON + FADE_ON + ATLAS_ON: never hoist fade UVs because DISTORT_ON warps uv per pixel.
        pp_dist = strip_comments(preprocess_cg(vert_src, {"FADE_ON", "ATLAS_ON", "DISTORT_ON", "HAS__MainTex_ST", "HAS__DistortTex_ST"}))
        self.assertNotIn("_FadeTex_ST", pp_dist)
        self.assertNotIn("TEXCOORD1", pp_dist)
        # FADE_ON + ATLAS_ON (no DISTORT_ON), including WAVEUV_ON/ROUNDWAVEUV_ON: hoists fuv & buv with zero-span guard.
        pp_fade = strip_comments(preprocess_cg(vert_src, {"FADE_ON", "ATLAS_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "HAS__MainTex_ST"}))
        self.assertIn("o_fadeuv : TEXCOORD1", pp_fade)
        self.assertIn("o_fadebuv : TEXCOORD2", pp_fade)
        self.assertIn("max(float2(_MaxXUV - _MinXUV, _MaxYUV - _MinYUV), float2(1e-6, 1e-6))", pp_fade)
        # Fragment stage must keep _FadeTex sampling and linear normalization in float32 (no FP16 narrow-transition drift).
        frag_src = (CG_DIR / "allin1.frag.cg").read_text(encoding="utf-8")
        pp_frag = strip_comments(preprocess_cg(frag_src, {"FADE_ON", "ATLAS_ON", "HAS__FadeAmount", "HAS__FadeBurnTransition", "HAS__FadeBurnWidth"}))
        self.assertIn("float ft = tex2D(_FadeTex, fuv).r;", pp_frag)
        self.assertIn("half2 fT = (half2)saturate(ft * fScale - fLoScaled);", pp_frag)


class AllIn1FadeNarrowTransitionParityTest(unittest.TestCase):
    def test_narrow_transition_bilinear_interior_matches_f32(self):
        # WaterGround_R_Color2 shipped params: _FadeAmount=0.592, _FadeBurnWidth=0.0, _FadeBurnTransition=0.01
        # -> ftr = 0.002, 1/ftr = 500. Sweep [0.602, 0.604] including exact bilinear sample 0.603170956.
        amt, bw, bt = 0.592, 0.0, 0.01
        ftr = max(f32(f32(bt) - f32(0.01)), f32(0.002))
        inv_ftr = f32(1.0 / ftr)
        lo_f = f32(f32(amt + 0.01) * inv_ftr)
        lo_b = f32(f32(amt - bw) * 10.0)
        samples = [0.602 + i * 0.00005 for i in range(41)] + [0.6032, 0.603170956]
        max_fa_err = 0.0
        max_bm_err = 0.0
        for ft_raw in samples:
            ft = f32(ft_raw)
            # DXBC FP32 reference
            ft1_ref = sat(f32((ft - f32(amt + 0.01)) / ftr))
            fa_ref = f32(ft1_ref * ft1_ref * (3.0 - 2.0 * ft1_ref))
            bt0_ref = sat(f32((ft - f32(amt - bw)) * 10.0))
            bm_ref = sat(f32(bt0_ref * bt0_ref * (3.0 - 2.0 * bt0_ref) * amt))
            # Optimized FP32 normalize + half2 smoothstep
            ft1_h = f16(sat(f32(f32(ft * inv_ftr) - lo_f)))
            fa_opt = f16(f16(ft1_h * ft1_h) * f16(f16(3.0) - f16(f16(2.0) * ft1_h)))
            bt0_h = f16(sat(f32(f32(ft * 10.0) - lo_b)))
            bm_opt = min(f16(f16(f16(bt0_h * bt0_h) * f16(f16(3.0) - f16(f16(2.0) * bt0_h))) * f16(amt)), f16(1.0))
            max_fa_err = max(max_fa_err, abs(fa_opt - fa_ref))
            max_bm_err = max(max_bm_err, abs(bm_opt - bm_ref))
        self.assertLess(max_fa_err, 3e-3, f"narrow fade transition alpha drift too high: {max_fa_err}")
        self.assertLess(max_bm_err, 3e-3, f"narrow fade transition burn drift too high: {max_bm_err}")


class WaterCausticParityTest(unittest.TestCase):
    def test_hoisted_half4_caustic_matches_f32_reference(self):
        s2 = f16(1.41421356)
        hs2 = f16(0.70710678)
        configs = [
            ((1.0, 1.0), (0.3, -0.2), 1.0, 5.0, 8.0, 1.0, (0.4, 0.8, 1.0, 0.35), 12.5),
            ((2.5, 1.5), (-0.7, 0.4), 2.5, 3.0, 4.0, 1.6, (0.9, 0.95, 1.0, 0.5), 4095.8),
            ((0.5, 0.5), (0.0, 0.0), 0.5, 10.0, 12.0, 0.7, (0.2, 0.6, 0.9, 0.25), 8200.3),
            ((1.0, 1.0), (1.0, -1.0), 1.0, 2.0, 2.0, 2.0, (1.0, 1.0, 1.0, 1.0), -15.2),
        ]
        max_err = 0.0
        for tiling, speed, mov_mul, scale, power, refr, col, time_y in configs:
            mov = f32(_frac32(f32(time_y * mov_mul * 0.000244140625)) * 4096.0)
            for ix in range(16):
                u = (ix - 2) / 11.0  # includes negative and >1 wrapped UVs
                for iy in range(16):
                    v = (iy - 2) / 11.0
                    gx = f32((u * tiling[0] + time_y * speed[0]) * scale)
                    gy = f32((v * tiling[1] + time_y * speed[1]) * scale)
                    p1 = (f32(gx + mov * 0.11), f32(gy + mov * 0.07))
                    p2 = (
                        f32((gx * 0.866 - gy * 0.5) * 1.17 - mov * 0.09),
                        f32((gx * 0.5 + gy * 0.866) * 1.17 + mov * 0.13),
                    )
                    # Original F32 fragment shader
                    f1x, f1y = f32(_frac32(p1[0]) - 0.5), f32(_frac32(p1[1]) - 0.5)
                    f2x, f2y = f32(_frac32(p2[0]) - 0.5), f32(_frac32(p2[1]) - 0.5)
                    d2_ref = min(f32(f1x * f1x + f1y * f1y), f32(f2x * f2x + f2y * f2y))
                    v_ref = f32(max(f32(d2_ref * 2.0), f32(1e-6)) ** f32(power * 0.5))
                    a_ref = min(v_ref, 1.0)
                    a_ref = f32(a_ref * a_ref * (3.0 - 2.0 * a_ref))
                    ref = (
                        f32(col[0] * (v_ref * refr)),
                        f32(col[1] * (v_ref * refr)),
                        f32(col[2] * (v_ref * refr)),
                        f32(a_ref * col[3]),
                    )
                    # Optimized hoisted + sqrt(2) half4 fragment shader
                    h = [f16(f16(f16(_frac32(c)) * s2) - hs2) for c in (p1[0], p1[1], p2[0], p2[1])]
                    h2 = [f16(x * x) for x in h]
                    d2_opt = min(f16(h2[0] + h2[1]), f16(h2[2] + h2[3]))
                    v_opt = f16(max(float(d2_opt), 1e-6) ** f32(power * 0.5))
                    a_opt = min(v_opt, f16(1.0))
                    a_opt = f16(f16(a_opt * a_opt) * f16(f16(3.0) - f16(f16(2.0) * a_opt)))
                    cscale = (f16(col[0] * refr), f16(col[1] * refr), f16(col[2] * refr), f16(col[3]))
                    opt = (
                        f16(v_opt * cscale[0]),
                        f16(v_opt * cscale[1]),
                        f16(v_opt * cscale[2]),
                        f16(a_opt * cscale[3]),
                    )
                    for a, b in zip(opt, ref):
                        max_err = max(max_err, abs(a - b))
        self.assertLess(max_err, 5e-3, f"WaterCaustic parity drift too high: {max_err}")


class HovlCenterGlowParityTest(unittest.TestCase):
    def test_blend_and_add_centerglow_parity(self):
        def tex_noise(u, v):
            return (sat(_frac32(u * 1.3 + 0.1)), sat(_frac32(v * 1.7 + 0.2)), sat(_frac32(u + v)), 0.85)

        def tex_flow(u, v):
            return (round(sat(_frac32(u * 2.1)) * 255) / 255.0, round(sat(_frac32(v * 1.9)) * 255) / 255.0, 0.0, 1.0)

        def tex_mask(u, v):
            r = round(sat(1.0 - abs(u - 0.5) * 2.0) * 255) / 255.0
            g = round(sat(1.0 - abs(v - 0.5) * 2.0) * 255) / 255.0
            b = round(sat(r * g) * 255) / 255.0
            return (r, g, b, round(0.5 * (r + g) * 255) / 255.0)

        def tex_main(u, v):
            return (sat(0.5 + 0.4 * math.sin(u * 6.28)), sat(0.5 + 0.4 * math.cos(v * 6.28)), 0.7, 0.9)

        noise_st = (2.0, 1.5, 0.1, -0.2)
        flow_st = (1.2, 1.2, 0.05, 0.05)
        mask_st = (1.0, 1.0, 0.0, 0.0)
        main_st = (1.5, 1.0, 0.2, 0.0)
        speed_mn = (0.3, -0.2, -0.4, 0.5)
        dist_spd = (0.2, 0.1, 0.35, 0.0)
        mat_col = (0.6, 0.4, 0.8, 0.75)
        vtx_col = (0.9, 0.8, 1.0, 0.7)
        emission = 2.5
        opacity = 0.85
        time_y = 7.25

        max_blend_err = 0.0
        max_add_err = 0.0
        for use_cg in (0.0, 0.5, 1.0):
            for uv_z in (0.0, 0.35, 0.75, 1.0):
                for ix in range(8):
                    u = ix / 7.0
                    for iy in range(8):
                        v = iy / 7.0
                        uv_n = (f32(u * noise_st[0] + noise_st[2] + time_y * speed_mn[2]),
                                f32(v * noise_st[1] + noise_st[3] + time_y * speed_mn[3]))
                        uv_f = (f32(u * flow_st[0] + flow_st[2] + time_y * dist_spd[0]),
                                f32(v * flow_st[1] + flow_st[3] + time_y * dist_spd[1]))
                        uv_m = (f32(u * mask_st[0] + mask_st[2]),
                                f32(v * mask_st[1] + mask_st[3]))
                        uv_main_base = (f32(u * main_st[0] + main_st[2] + time_y * speed_mn[0]),
                                        f32(v * main_st[1] + main_st[3] + time_y * speed_mn[1]))

                        noise = [f16(x) for x in tex_noise(*uv_n)]
                        flow_f = tex_flow(*uv_f)
                        mask_f = tex_mask(*uv_m)
                        # Ref Blend_CenterGlow
                        uvm_ref = (f32(uv_main_base[0] - flow_f[0] * mask_f[0] * dist_spd[2]),
                                   f32(uv_main_base[1] - flow_f[1] * mask_f[1] * dist_spd[2]))
                        mc_ref = [f16(x) for x in tex_main(*uvm_ref)]
                        c_ref = [f16(f16(f16(noise[i] * mc_ref[i]) * f16(mat_col[i])) * f16(vtx_col[i])) for i in range(4)]
                        hm = [f16(x) for x in mask_f]
                        cg_ref = [f16(sat(f16(f16(hm[i] - f16(f16(1.0) - f16(uv_z))) * hm[i]))) for i in range(3)]
                        for i in range(3):
                            c_ref[i] = f16(c_ref[i] + f16(f16(f16(c_ref[i] * cg_ref[i]) - c_ref[i]) * f16(use_cg)))
                        blend_ref = (f16(c_ref[0] * f16(emission)), f16(c_ref[1] * f16(emission)),
                                     f16(c_ref[2] * f16(emission)), f16(c_ref[3] * f16(opacity)))

                        # Opt Blend_CenterGlow
                        flow_h = [f16(x) for x in flow_f[:2]]
                        uvm_opt = (f32(uv_main_base[0] - float(f16(flow_h[0] * hm[0])) * dist_spd[2]),
                                   f32(uv_main_base[1] - float(f16(flow_h[1] * hm[1])) * dist_spd[2]))
                        mc_opt = [f16(x) for x in tex_main(*uvm_opt)]
                        scale = [f16(mat_col[0] * emission), f16(mat_col[1] * emission),
                                 f16(mat_col[2] * emission), f16(mat_col[3] * opacity)]
                        c_opt = [f16(f16(noise[i] * mc_opt[i]) * f16(scale[i] * f16(vtx_col[i]))) for i in range(4)]
                        omz = f16(1.0 - uv_z)
                        if use_cg != 0.0:
                            cg_opt = [f16(sat(f16(f16(hm[i] - omz) * hm[i]))) for i in range(3)]
                            for i in range(3):
                                c_opt[i] = f16(c_opt[i] + f16(f16(f16(c_opt[i] * cg_opt[i]) - c_opt[i]) * f16(use_cg)))
                        for a, b in zip(c_opt, blend_ref):
                            max_blend_err = max(max_blend_err, abs(a - b))

                        # Ref Add_CenterGlow
                        ca_ref = [f16(f16(f16(mc_ref[i] * noise[i]) * f16(mat_col[i])) * f16(vtx_col[i])) for i in range(4)]
                        a_mul = f16(f16(f16(mc_ref[3] * noise[3]) * f16(mat_col[3])) * f16(vtx_col[3]))
                        ca_ref = [f16(x * a_mul) for x in ca_ref]
                        cga_ref = [f16(sat(f16(f16(sat(f16(hm[i] - f16(f16(1.0) - f16(uv_z))))) * hm[i]))) for i in range(4)]
                        ca_ref = [f16(ca_ref[i] + f16(f16(f16(ca_ref[i] * cga_ref[i]) - ca_ref[i]) * f16(use_cg))) for i in range(4)]
                        add_ref = [f16(x * f16(emission)) for x in ca_ref]

                        # Opt Add_CenterGlow
                        ca_opt = [f16(f16(mc_opt[i] * noise[i]) * f16(f16(mat_col[i]) * f16(vtx_col[i]))) for i in range(4)]
                        ca_opt = [f16(x * f16(ca_opt[3] * f16(emission))) for x in ca_opt]
                        if use_cg != 0.0:
                            cga_opt = [f16(f16(sat(f16(hm[i] - omz))) * hm[i]) for i in range(4)]
                            ca_opt = [f16(ca_opt[i] + f16(f16(f16(ca_opt[i] * cga_opt[i]) - ca_opt[i]) * f16(use_cg))) for i in range(4)]
                        for a, b in zip(ca_opt, add_ref):
                            max_add_err = max(max_add_err, abs(a - b))

        self.assertLess(max_blend_err, 8e-3, f"Blend_CenterGlow parity drift: {max_blend_err}")
        self.assertLess(max_add_err, 8e-3, f"Add_CenterGlow parity drift: {max_add_err}")


class FireBakedNoiseParityTest(unittest.TestCase):
    def test_hoisted_half_fire_matches_reference_including_ystretch_and_proj_flip(self):
        def noise_fn(x, y):
            return 0.5 + 0.45 * math.sin(x * 6.2831853) * math.cos(y * 6.2831853)

        configs = [
            (0.0, (0.8, 0.9), (1.0, 1.0), (0.0, 0.0), 50.0, (1.0, 1.0), 1.0, 1.3, 1.0, (0.0, 0.0), 0.4, (1.0, 0.5, 0.1), (0.0, 1.0, 0.0, 1.0), 1.0),
            (30.0, (0.7, 1.1), (1.2, 0.9), (0.1, -0.05), 32.0, (1.5, 2.0), 0.6, 1.8, 1.5, (0.05, -0.1), 0.2, (47.0, 0.43, 0.0), (0.3, 1.6, 0.0, 0.85), -1.0),
            (-45.0, (0.9, 0.8), (1.0, 1.0), (0.0, 0.0), 100.0, (2.0, 1.5), 1.2, 0.7, 2.0, (0.0, 0.0), 0.35, (2.0, 0.3, 0.8), (0.1, 0.75, 0.0, 1.0), 1.0),
        ]
        for ang, sz, sc, off, pix_amt, nsc, dstr, boff, ys, cmo, cadd, mcol, vcol, proj_x in configs:
            total = 0
            mask_diff = 0
            band_diff = 0
            max_col_err = 0.0
            max_ty_err = 0.0
            W, H = 960.0, 544.0
            time_y = 12.34
            seed = 0.5
            for ix in range(25):
                u = (ix + 0.37) / 25.0
                for iy in range(25):
                    v = (iy + 0.61) / 25.0
                    ndc = (u * 1.6 - 0.8, v * 1.6 - 0.8)
                    # Reference
                    inv_sx = f32(1.0 / max(sc[0], 0.0001))
                    inv_sy = f32(1.0 / max(sc[1], 0.0001))
                    bx = f32((inv_sx - 1.0) * -0.5 + off[0])
                    by = f32((inv_sy - 1.0) * 2.0 + off[1])
                    pix = max(f32(pix_amt), 1.0)
                    rad = f32(ang * 0.017444)
                    cs, sn = f32(math.cos(rad)), f32(math.sin(rad))
                    ux_r = f32(math.floor(f32(f32(u * inv_sx + bx) * pix)) * f32(1.0 / pix))
                    uy_r = f32(math.floor(f32(f32(v * inv_sy + by) * pix)) * f32(1.0 / pix))
                    cx, cy = f32(ux_r - 0.5), f32(uy_r - 0.5)
                    ux_r, uy_r = f32(cx * cs + cy * sn + 0.5), f32(-cx * sn + cy * cs + 0.5)
                    wpx = f32((ndc[0] * 0.5 + 0.5) * W)
                    wpy = f32((-ndc[1] * 0.5 + 0.5) * H)
                    flipped = 1.0 if proj_x < 0.0 else 0.0
                    ky = f32(0.888889 / H * (flipped * 2.0 - 1.0))
                    k0 = f32(0.360889 - flipped * 0.888889)
                    sp_r = f32(wpx * (0.888889 / W) + wpy * ky + k0)
                    tx = _frac32(f32(time_y * -0.5))
                    ty_r = f32((sp_r + seed + vcol[0]) * -0.5 + tx)
                    n_r = f32(noise_fn(f32(ux_r * nsc[0] + tx), f32(uy_r * nsc[1] + ty_r)))
                    dist_r = f32((n_r - 0.8) * dstr * (max(uy_r, 0.0001) ** boff))
                    py_r = f32(uy_r * f32(ys * vcol[1]) + dist_r)
                    g_r = f16(sat(f16(1.0 - py_r)))
                    g2_r = f16(g_r * g_r)
                    band_r = f16(math.floor(f16(f16(g2_r + f16(cadd)) * f16(4.5))) * f16(0.333333))
                    iszx, iszy = f32(1.0 / max(sz[0], 0.0001)), f32(1.0 / max(sz[1], 0.0001))
                    edx_r, edy_r = f32((ux_r * 2.0 - 1.0) * iszx), f32((float(g2_r) * 2.0 - 1.0) * iszy)
                    cdx_r, cdy_r = f32((ux_r + cmo[0]) * 2.0 - 1.0), f32((uy_r + cmo[1]) * 2.0 - 1.0)
                    em_r = 1.0 if (edx_r * edx_r + edy_r * edy_r) < 1.0 else 0.0
                    cm_r = 1.0 if (cdx_r * cdx_r + cdy_r * cdy_r) < 4.0 else 0.0
                    uvy = f16(v)
                    a_r = f16(sat(f16(em_r * cm_r * f16(1.0 - f16(f16(uvy * uvy) * uvy)))) * f16(vcol[3]))
                    srgb = [_lin_to_srgb(mcol[k]) for k in range(3)]
                    out_r = (f16(f16(srgb[0]) * band_r), f16(f16(srgb[1]) * band_r), f16(f16(srgb[2]) * band_r), a_r)

                    # Optimized
                    inv_pix = f32(1.0 / pix)
                    qx = f16(math.floor(f32((u * inv_sx + bx) * pix)))
                    qy = f16(math.floor(f32((v * inv_sy + by) * pix)))
                    rxy = (f16(cs * inv_pix), f16(-sn * inv_pix), f16(sn * inv_pix), f16(cs * inv_pix))
                    roff = (f16(0.5 - 0.5 * (cs + sn)), f16(0.5 - 0.5 * (-sn + cs)))
                    ux_o = f16(f16(qx * rxy[0]) + f16(f16(qy * rxy[2]) + roff[0]))
                    uy_o = f16(f16(qx * rxy[1]) + f16(f16(qy * rxy[3]) + roff[1]))
                    sign_y = -1.0 if proj_x < 0.0 else 1.0
                    sp_o = f32(0.360889 + 0.4444445 * (ndc[0] + sign_y * ndc[1]))
                    ty_o = f32(f32((sp_o + seed + vcol[0]) * -0.5) + tx)
                    n_o = f16(noise_fn(f32(float(ux_o) * nsc[0] + tx), f32(float(uy_o) * nsc[1] + ty_o)))
                    pow_y = f16(max(uy_o, f16(0.0001)) ** f16(boff))
                    d_sc = f16(f16(n_o * f16(dstr)) + f16(-0.8 * dstr))
                    ys_o = f16(ys * vcol[1])
                    g_o = f16(sat(f16(f16(1.0 - f16(uy_o * ys_o)) - f16(d_sc * pow_y))))
                    g2_o = f16(g_o * g_o)
                    band_int = f16(math.floor(f16(f16(g2_o * f16(4.5)) + f16(cadd * 4.5))))
                    ed_x = f16(f16(ux_o * f16(2.0 * iszx)) - f16(iszx))
                    ed_y = f16(f16(g2_o * f16(2.0 * iszy)) - f16(iszy))
                    cd_x = f16(ux_o + f16(cmo[0] - 0.5))
                    cd_y = f16(uy_o + f16(cmo[1] - 0.5))
                    d2_e = f16(f16(ed_x * ed_x) + f16(ed_y * ed_y))
                    d2_c = f16(f16(cd_x * cd_x) + f16(cd_y * cd_y))
                    aval = f16(sat(f16(1.0 - f16(f16(uvy * uvy) * uvy))) * f16(vcol[3]))
                    a_o = aval if max(d2_e, d2_c) < f16(1.0) else f16(0.0)
                    srgb3 = [f16(srgb[k] * 0.333333) for k in range(3)]
                    out_o = (f16(srgb3[0] * band_int), f16(srgb3[1] * band_int), f16(srgb3[2] * band_int), a_o)

                    total += 1
                    max_ty_err = max(max_ty_err, abs(ty_r - ty_o))
                    if (out_r[3] > 0) != (out_o[3] > 0):
                        mask_diff += 1
                    elif out_r[3] > 0:
                        ce = max(abs(out_r[k] - out_o[k]) for k in range(4))
                        if ce > 0.05:
                            band_diff += 1
                        else:
                            max_col_err = max(max_col_err, ce)

            self.assertLess(max_ty_err, 1e-5, f"screenPhase ty mismatch: {max_ty_err}")
            self.assertLessEqual(mask_diff / total, 0.005, f"too many mask boundary diffs: {mask_diff}/{total}")
            self.assertLessEqual(band_diff / total, 0.005, f"too many band boundary diffs: {band_diff}/{total}")
            self.assertLess(max_col_err, 1e-3, f"interior colour drift: {max_col_err}")


class VitaShaderPerfBudgetTest(unittest.TestCase):
    def test_compile_strict_and_verify_psp2shaderperf_budgets(self):
        psp2cgc = _find_tool("psp2cgc", "PSP2CGC")
        psp2perf = _find_tool("psp2shaderperf", "PSP2SHADERPERF")
        if psp2cgc is None or psp2perf is None:
            self.skipTest("psp2cgc / psp2shaderperf not available on this host")

        # Verify all modified/added vertex programs compile cleanly with -W4 -Werror and keep POSITION live.
        vert_cases = [
            ("allin1.vert.cg", ["HAS__MainTex_ST"]),
            ("allin1.vert.cg", ["FADE_ON", "HAS__MainTex_ST"]),
            ("allin1.vert.cg", ["FADE_ON", "ATLAS_ON", "HAS__MainTex_ST"]),
            ("allin1.vert.cg", ["FADE_ON", "ATLAS_ON", "DISTORT_ON", "HAS__MainTex_ST", "HAS__DistortTex_ST"]),
            ("water-caustic.vert.cg", []),
            ("hovl-centerglow.vert.cg", []),
            ("fire-baked-noise.vert.cg", []),
        ]

        fade_u = [
            "HAS__Color", "HAS__Alpha", "HAS__MainTex_ST", "HAS__MainTex_TexelSize",
            "HAS__FadeTex_ST", "HAS__FadeBurnTex_ST", "HAS__FadeAmount",
            "HAS__FadeBurnWidth", "HAS__FadeBurnTransition", "HAS__FadeBurnColor", "HAS__FadeBurnGlow",
        ]
        atlas_u = ["HAS__MinXUV", "HAS__MaxXUV", "HAS__MinYUV", "HAS__MaxYUV"]
        wc_u = [
            "DIRECTIONAL", "HAS__Time", "HAS__WaterTiliing", "HAS__RefrectionAmount",
            "HAS__Power", "HAS__Speed", "HAS__Movement", "HAS__Scale", "HAS__Color",
        ]
        hovl_u = [
            "HAS__MainTex_ST", "HAS__Usecenterglow", "HAS__SpeedMainTexUVNoiseZW",
            "HAS__DistortionSpeedXYPowerZ", "HAS__Flow_ST", "HAS__Mask_ST", "HAS__Noise_ST",
            "HAS__Color", "HAS__Emission", "HAS__Opacity", "HAS__Time",
        ]
        fire_u = [
            "DIRECTIONAL", "HAS__Time", "HAS__ProjectionParams", "HAS__ScreenParams",
            "HAS__NoiseScale", "HAS__DistortionStrength", "HAS__FireBottomOffset", "HAS__YStretch",
            "HAS__Color", "HAS__Seed", "HAS__PixelateAmount", "HAS__Angle", "HAS__Size",
            "HAS__Scale", "HAS__Offset", "HAS__CircleMaskOffset", "HAS__ColorAdd",
        ]

        # (filename, defines, max_cycles, max_temps, expected_tex_substr)
        frag_budgets = [
            ("allin1.frag.cg", ["FADE_ON", "ATLAS_ON"] + fade_u + atlas_u, 24.0, 4, "1 non-dependent, dependent: 0 unconditional, 2 conditional"),
            ("allin1.frag.cg", ["FADE_ON"] + fade_u, 24.0, 4, "1 non-dependent, dependent: 0 unconditional, 2 conditional"),
            ("water-caustic.frag.cg", wc_u, 16.0, 0, "0 non-dependent, dependent: 0 unconditional, 0 conditional"),
            ("hovl-blend-centerglow.frag.cg", hovl_u, 15.0, 2, "3 non-dependent, dependent: 1 unconditional, 0 conditional"),
            ("hovl-add-centerglow.frag.cg", hovl_u, 16.0, 0, "3 non-dependent, dependent: 1 unconditional, 0 conditional"),
            ("fire-baked-noise.frag.cg", fire_u, 35.0, 2, "0 non-dependent, dependent: 1 unconditional, 0 conditional"),
        ]

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            for idx, (fname, defs) in enumerate(vert_cases):
                out = tdp / f"v_{idx}.gxp"
                cmd = [str(psp2cgc), "-profile", "sce_vp_psp2", *PSP2CGC_STRICT_FLAGS, "-o", str(out)]
                cmd += [f"-D{d}" for d in defs] + [str(CG_DIR / fname)]
                res = subprocess.run(cmd, capture_output=True, text=True)
                msg = (res.stdout + res.stderr).strip()
                self.assertEqual(res.returncode, 0, f"{fname} {defs} failed:\n{msg}")
                self.assertEqual(msg, "", f"{fname} {defs} emitted warnings:\n{msg}")
                blob = out.read_bytes()
                self.assertEqual(blob[:4], b"GXP\x00")
                self.assertIn(b"position\x00", blob, f"{fname}: POSITION attribute missing")

            for idx, (fname, defs, max_cyc, max_temps, exp_tex) in enumerate(frag_budgets):
                # Strict -W4 -Werror check
                out_strict = tdp / f"fs_{idx}.gxp"
                cmd_s = [str(psp2cgc), "-profile", "sce_fp_psp2", *PSP2CGC_STRICT_FLAGS, "-o", str(out_strict)]
                cmd_s += [f"-D{d}" for d in defs] + [str(CG_DIR / fname)]
                rs = subprocess.run(cmd_s, capture_output=True, text=True)
                msg_s = (rs.stdout + rs.stderr).strip()
                self.assertEqual(rs.returncode, 0, f"strict {fname} failed:\n{msg_s}")
                self.assertEqual(msg_s, "", f"strict {fname} emitted warnings:\n{msg_s}")

                # Shipping-flags psp2shaderperf budget check
                out_ship = tdp / f"f_{idx}.gxp"
                cmd = [str(psp2cgc), "-profile", "sce_fp_psp2", *PSP2CGC_SHIP_FLAGS, "-o", str(out_ship)]
                cmd += [f"-D{d}" for d in defs] + [str(CG_DIR / fname)]
                r = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"ship {fname} failed:\n{r.stdout}\n{r.stderr}")

                pr = subprocess.run([str(psp2perf), str(out_ship)], capture_output=True, text=True)
                self.assertEqual(pr.returncode, 0, pr.stderr)
                m_cyc = re.search(r"Total estimated cost:\s*([0-9.]+) cycles,\s*(.+)", pr.stdout)
                m_reg = re.search(r"Register count:\s*(\d+) PAs,\s*(\d+) temps,\s*(\d+) SAs", pr.stdout)
                m_tex = re.search(r"Texture reads:\s*(.+)", pr.stdout)
                self.assertIsNotNone(m_cyc, pr.stdout)
                self.assertIsNotNone(m_reg, pr.stdout)
                self.assertIsNotNone(m_tex, pr.stdout)
                cyc = float(m_cyc.group(1))
                mode = m_cyc.group(2).strip()
                temps = int(m_reg.group(2))
                tex = m_tex.group(1).strip()
                self.assertEqual(mode, "parallel mode", f"{fname}: regressed out of parallel mode ({mode})")
                self.assertLessEqual(cyc, max_cyc, f"{fname}: {cyc} > {max_cyc} cycles")
                self.assertLessEqual(temps, max_temps, f"{fname}: {temps} > {max_temps} temps")
                self.assertEqual(tex, exp_tex, f"{fname}: texture reads mismatch ({tex})")


if __name__ == "__main__":
    unittest.main()
