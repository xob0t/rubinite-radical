"""Tests for Vita memory-transition & glitch post-processing shaders, PostFx whitelist, and C# 5 compilation."""

import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CG_DIR = REPO / "recovered" / "cg"
MANIFEST = CG_DIR / "cg-programs.txt"
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

EXPECTED_MANIFEST_ENTRIES = {
    ("Hidden/Pug-PostProcessing/EdgeDetectionRoberts", "0", "-"),
    ("Hidden/Pug-PostProcessing/EdgeDetectionRoberts", "1", "-"),
    ("Hidden/X-PostProcessing/Glitch/AnalogNoise", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/DigitalStripe", "0", "NEED_TRASH_FRAME"),
    ("Hidden/X-PostProcessing/Glitch/DigitalStripe", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlock", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlock", "1", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlockV4", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ScanLineJitter", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ScanLineJitter", "1", "-"),
    ("Hidden/X-PostProcessing/Glitch/TileJitter", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/TileJitter", "1", "-"),
}

POSTFX_CG_FILES = [
    "postfx-fullscreen.vert.cg",
    "edge-detection-roberts.frag.cg",
    "edge-detection-roberts-wide.frag.cg",
    "glitch-analog-noise.frag.cg",
    "glitch-digital-stripe.frag.cg",
    "glitch-image-block.frag.cg",
    "glitch-image-block-debug.frag.cg",
    "glitch-image-block-v4.frag.cg",
    "glitch-scanline-jitter.frag.cg",
    "glitch-scanline-jitter-v.frag.cg",
    "glitch-tile-jitter.frag.cg",
    "glitch-tile-jitter-v.frag.cg",
]

EXPECTED_VITA_WHITELIST = [
    "Vignette",
    "RapidVignetteV2",
    "EdgeDetectionRoberts",
    "GlitchAnalogNoise",
    "GlitchDigitalStripe",
    "GlitchImageBlock",
    "GlitchImageBlockV4",
    "GlitchScanLineJitter",
    "GlitchTileJitter",
]


class VitaPostFxTest(unittest.TestCase):
    def test_cg_manifest_registers_edge_and_glitch_programs(self):
        rows = {}
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("radical-cg-programs"):
                continue
            parts = line.split("\t")
            self.assertGreaterEqual(len(parts), 6, line)
            self.assertEqual(parts[0], "program", line)
            key = (parts[1], parts[2], parts[3])
            rows[key] = (parts[4], parts[5])
        for key in EXPECTED_MANIFEST_ENTRIES:
            self.assertIn(key, rows, f"Missing cg-programs.txt entry: {key}")
            vs, fs = rows[key]
            self.assertTrue((CG_DIR / vs).is_file(), f"Missing vertex Cg file: {vs}")
            self.assertTrue((CG_DIR / fs).is_file(), f"Missing fragment Cg file: {fs}")

    def test_postfx_cg_sources_syntax_and_has_guards(self):
        for fn in POSTFX_CG_FILES:
            text = (CG_DIR / fn).read_text(encoding="utf-8")
            self.assertIn("main(", text, fn)
            depth = 0
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("#if"):
                    depth += 1
                elif s.startswith("#endif"):
                    depth -= 1
                self.assertGreaterEqual(depth, 0, f"{fn}: negative #if depth")
            self.assertEqual(depth, 0, f"{fn}: unbalanced #if/#endif")
            uniforms = re.findall(r"uniform\s+(?!sampler2D)\S+\s+(\w+)\s*;", text)
            for u in uniforms:
                self.assertIn(f"#ifdef HAS_{u}", text, f"{fn}: uniform {u} missing HAS_ guard")
                self.assertIn(f"#define {u} ", text, f"{fn}: uniform {u} missing #define fallback")
            if fn.endswith(".vert.cg"):
                self.assertIn("_RenderViewportScaleFactor < 0.0", text, f"{fn}: missing Vita V-flip support")

    def test_postfx_vita_registration_and_direct_backbuffer(self):
        postfx = (REPO / "recovered" / "compat" / "PostFx.cs").read_text(encoding="utf-8")
        postfxx = (REPO / "recovered" / "compat" / "PostFxX.cs").read_text(encoding="utf-8")
        for eff in EXPECTED_VITA_WHITELIST:
            self.assertIn(f'"{eff}"', postfx, f"{eff} missing from PostFx.cs Vita whitelist")
        self.assertNotIn("PostFxEffects.edgeEnabled = false", postfx)
        self.assertIn("PostFxEffects.Register(new EdgeDetectionRobertsEffect());", postfx)
        self.assertIn("Prewarm();", postfx)
        self.assertIn("HideFlags.HideAndDontSave", postfx)
        self.assertIn("PostFxX.RegisterVita();", postfx)
        self.assertIn("CanDrawDirectToBackbuffer", postfx)
        self.assertIn("ViewportScale(dst)", postfx)

        self.assertIn("internal static void RegisterVita()", postfxx)
        reg_vita = postfxx.split("internal static void RegisterVita()", 1)[1]
        for cls in (
            "RapidVignetteV2Effect",
            "GlitchAnalogNoiseEffect",
            "GlitchDigitalStripeEffect",
            "GlitchImageBlockEffect",
            "GlitchImageBlockV4Effect",
            "GlitchScanLineJitterEffect",
            "GlitchTileJitterEffect",
        ):
            self.assertIn(f"new {cls}()", reg_vita, f"{cls} missing from PostFxX.RegisterVita()")
        self.assertNotIn("ColorReplaceEffect", reg_vita, "ColorReplaceEffect must stay PC-only")

        # Every Glitch* effect must override Active(T s) so zero-intensity profiles (e.g. MemorySceneGrayScale
        # GlitchScanLineJitter JitterIndensity=0) skip full-screen GXM passes. RapidVignetteV2 must NOT gate on
        # vignetteIndensity > 0 because off-center + positive sharpness still shades pixels when intensity == 0.
        rapid_cls = postfxx.split("sealed class RapidVignetteV2Effect", 1)[1].split("sealed class ColorReplaceEffect", 1)[0]
        self.assertNotIn("protected override bool Active(RapidVignetteV2", rapid_cls)
        for active_sig in (
            "protected override bool Active(GlitchAnalogNoise s)",
            "protected override bool Active(GlitchDigitalStripe s)",
            "protected override bool Active(GlitchImageBlock s)",
            "protected override bool Active(GlitchImageBlockV4 s)",
            "protected override bool Active(GlitchScanLineJitter s)",
            "protected override bool Active(GlitchTileJitter s)",
        ):
            self.assertIn(active_sig, postfxx, f"Missing Active() gating: {active_sig}")
        # GlitchAnalogNoise must skip pure film-grain (LuminanceJitterThreshold >= 1) on Vita unless forced via ONLY/TEST.
        analog_cls = postfxx.split("sealed class GlitchAnalogNoiseEffect", 1)[1].split("sealed class GlitchDigitalStripeEffect", 1)[0]
        self.assertIn("PostFxEffects.skipEmpty && PostFx.SkipGrainOnlyAnalogNoise && s.LuminanceJitterThreshold.value >= 1f", analog_cls)
        self.assertIn("SkipGrainOnlyAnalogNoise = false;", postfx)
        self.assertIn("SkipGrainOnlyAnalogNoise = string.IsNullOrEmpty(envOnly) && string.IsNullOrEmpty(PostFxEffects.test);", postfx)
        # GlitchDigitalStripe preserves UnityEngine.Random on PC (!skipEmpty) and uses xorshift32 + 32x64 cap on Vita.
        stripe_cls = postfxx.split("sealed class GlitchDigitalStripeEffect", 1)[1].split("sealed class GlitchImageBlockEffect", 1)[0]
        self.assertIn("UnityEngine.Random.value", stripe_cls, "PC profile must preserve UnityEngine.Random draws")
        self.assertIn("if (vitaFast)", stripe_cls)
        self.assertIn("VitaMaxNoiseWidth = 32", stripe_cls)
        self.assertIn("VitaMaxNoiseHeight = 64", stripe_cls)
        # EdgeDetectionRoberts must gate guaranteed no-op states and Vita must cap stacked Glitch passes.
        self.assertIn("e.edgeWidth.value > 0f || e.backgroundFade.value > 0f", postfx)
        self.assertIn("PostFxEffects.maxGlitchPasses", postfx)

        # PostProcessLayer must preserve quadVignette when after-stack effects also run (e.g. Vignette + GlitchAnalogNoise),
        # match m_QuadAfterEffect by reference before skipping in Render(), and request ARGB32 temp RTs on Vita.
        layer = (REPO / "recovered" / "postprocessing" / "PostProcessLayer.cs").read_text(encoding="utf-8")
        self.assertIn("TryUpdateQuadVignette(out int quadMode, out PostFxEffect quadAfterEffect)", layer)
        self.assertIn("PostFxEffect m_QuadAfterEffect;", layer)
        self.assertIn("if (m_ActiveAfter[i] == quadAfter)", layer)
        self.assertIn("m_ActiveUber.Count == 1", layer)
        self.assertIn("m_ActiveUber.Count == 0 && m_ActiveAfter.Count >= 1", layer)
        self.assertIn("bool needRender = quadMode == 1 ? (m_ActiveAfter.Count > 0) : (m_ActiveAfter.Count > 1);", layer)
        self.assertIn("int glitchCap = PostFxEffects.maxGlitchPasses;", layer)
        self.assertIn("RenderTextureFormat tempFormat = PostFxEffects.vitaDirectFlip ? RenderTextureFormat.ARGB32 : src.format;", layer)
        vita_branch = layer.split("if (PostFxEffects.skipEmpty)", 1)[1].split("PostFxEffects.EnsureBuiltins();", 1)[0]
        self.assertNotIn("GetTemporary(src.width, src.height, 0, src.format)", vita_branch)

        # QuadVignette Kind 1 (PPv2 Classic) must use multiplicative Blend DstColor Zero via AllIn1SpriteShader
        # (single-pass Transparent sprite shader, no GrabPass, precompiled on Vita) while Kind 2 (RapidVignetteV2)
        # keeps Sprites/Default alpha blending, with clean material switching and disposal.
        self.assertIn('Shader.Find("AllIn1SpriteShader/AllIn1SpriteShader")', layer)
        self.assertIn('m_QuadMulMat.SetFloat("_MySrcMode", 2f);', layer)
        self.assertIn('m_QuadMulMat.SetFloat("_MyDstMode", 0f);', layer)
        self.assertIn('m_QuadMulMat.SetFloat("_ColorMask", 14f);', layer)
        self.assertIn("Material targetMat = qp.Kind == 1 ? mulMat : m_QuadAlphaMat;", layer)
        self.assertIn("if (m_QuadSr.sharedMaterial != targetMat) m_QuadSr.sharedMaterial = targetMat;", layer)
        self.assertIn("if (m_QuadMulMat != null) Destroy(m_QuadMulMat);", layer)
        self.assertNotIn("Destroy(m_QuadAlphaMat)", layer)
        self.assertIn("QuadVignetteBake.FillRgba(", layer)
        self.assertIn("QuadVignetteBake.ShouldBakeQuadVignette(", layer)
        self.assertIn("if (m_Cam != null && m_Cam.targetTexture != null) return;", layer)
        blit_fn = layer.split("public static void BlitFullscreenTriangle(Texture src, RenderTexture dst, Material material, int pass, float viewportScale)", 1)[1].split("public sealed class PostProcessLayer", 1)[0]
        self.assertNotIn("GL.Clear(", blit_fn, "BlitFullscreenTriangle draws opaque fullscreen triangle and must not run redundant GL.Clear")
        edge_cg = (CG_DIR / "edge-detection-roberts.frag.cg").read_text(encoding="utf-8")
        edge_code = "\n".join(ln.split("//", 1)[0] for ln in edge_cg.splitlines())
        wide_cg = (CG_DIR / "edge-detection-roberts-wide.frag.cg").read_text(encoding="utf-8")
        wide_code = "\n".join(ln.split("//", 1)[0] for ln in wide_cg.splitlines())
        self.assertNotIn("if (_Params.x", edge_code, "pass 0 fast shader must not branch on _Params.x")
        self.assertNotIn("if (_Params.x", wide_code, "pass 1 wide shader must not branch on _Params.x")
        self.assertNotIn("sqrt(", edge_code, "pass 0 fast shader must be sqrt()-free")
        self.assertNotIn("sqrt(", wide_code, "pass 1 wide shader must be sqrt()-free")
        self.assertEqual(edge_code.count("tex2D("), 4, "pass 0 fast shader must use exactly 4 tex2D calls (src+mask+2-tap)")
        self.assertEqual(wide_code.count("tex2D("), 6, "pass 1 wide shader must use exactly 6 tex2D calls (src+mask+4-tap)")
        self.assertIn("0.6666667", edge_code, "pass 0 fast shader must fold 2/3 (= sqrt(2/3)^2) into ec_sq")
        self.assertIn("0.33333334", wide_code, "pass 1 wide shader must fold 1/3 (= (1/sqrt(3))^2) into ec_sq")
        self.assertIn("SelectEdgeDetectionRobertsPass(e.edgeWidth.value, PostFxEffects.vitaDirectFlip)", postfx)

        # Signed-squared threshold parity across normal, HDR, negative/zero thresholds, zero/negative edge color,
        # iso-luminant colored edges, and shipped MemoryTransitionPostProcess (0.29 / 15.029 / 0.84 / 0.40).
        def ref_roberts_channel(gx, gy, k, ec, t1, t2, i1, i2, bg):
            edge = math.sqrt((gx * gx + gy * gy) * k)
            sc = edge * ec
            return ec * i1 if sc > t1 else (ec * i2 if sc > t2 else bg)

        def sq_roberts_channel(gx, gy, k, ec, t1, t2, i1, i2, bg):
            edge2 = gx * gx + gy * gy
            ec_sq = max(-30000.0, min(30000.0, ec * abs(ec) * k))
            t1_s = max(-30000.0, min(30000.0, t1 * abs(t1)))
            t2_s = max(-30000.0, min(30000.0, t2 * abs(t2)))
            sc2 = edge2 * ec_sq
            return ec * i1 if sc2 > t1_s else (ec * i2 if sc2 > t2_s else bg)

        for k in (2.0 / 3.0, 1.0 / 3.0):
            for gx, gy in ((0.0, 0.0), (0.01, 0.0), (0.0348, 0.0), (0.15, -0.2), (1.5, 1.5)):
                for ec in (-2.0, 0.0, 0.5, 1.0, 15.029):
                    for t1, t2 in ((0.84, 0.4), (0.15, 0.08), (0.0, -0.1), (-0.05, -0.2)):
                        r_val = ref_roberts_channel(gx, gy, k, ec, t1, t2, 0.5, 0.2, 0.33)
                        s_val = sq_roberts_channel(gx, gy, k, ec, t1, t2, 0.5, 0.2, 0.33)
                        self.assertAlmostEqual(s_val, r_val, delta=1e-6,
                                               msg=f"sq mismatch for k={k} g=({gx},{gy}) ec={ec} t=({t1},{t2})")

        # Iso-luminant colored-edge regression: (0.3, 0.1, 0.1) vs (0.1, 0.3, 0.1) must yield 0 in both passes.
        c_left = (0.3, 0.1, 0.1)
        c_right = (0.1, 0.3, 0.1)
        wide_gx = sum(c_right[i] - c_left[i] for i in range(3))
        wide_gy = sum(c_left[i] - c_right[i] for i in range(3))
        self.assertAlmostEqual(wide_gx * wide_gx + wide_gy * wide_gy, 0.0, delta=1e-6)
        fast_gx = sum(c_right) - sum(c_left)
        self.assertAlmostEqual(fast_gx * fast_gx, 0.0, delta=1e-6)

        # Numerical magnitude parity on shipped MemoryTransitionPostProcess settings
        # (edge width 0.29, edge RGB ~15.029, thresholds 0.84 / 0.4) on a 0.02/px linear grayscale ramp.
        ramp_step = 0.02 * (2.0 * 0.29)
        roberts_mag = ((3.0 * ramp_step * ramp_step) * 2.0) ** 0.5
        fast_edge2 = (3.0 * ramp_step) ** 2
        fast_mag = (fast_edge2 * (2.0 / 3.0)) ** 0.5
        self.assertAlmostEqual(fast_mag * 15.029, roberts_mag * 15.029, delta=1e-3,
                               msg="fast pass must match Roberts cross scaled edge magnitude (0.427 > 0.4 threshold)")
        self.assertGreater(fast_edge2 * (15.029 * 15.029 * 0.6666667), 0.4 * 0.4)
        self.assertLess(fast_edge2 * (15.029 * 15.029 * 0.6666667), 0.84 * 0.84)
        manifest_text = MANIFEST.read_text(encoding="utf-8")
        self.assertIn("program\tAllIn1SpriteShader/AllIn1SpriteShader\t0\t-\tallin1.vert.cg\tallin1.frag.cg", manifest_text)

    def test_edge_and_fire_cg_compile_with_psp2cgc(self):
        cgc = shutil.which("psp2cgc")
        if cgc is None:
            self.skipTest("psp2cgc not available")
        edge_defines = [
            "-DHAS__ScreenParams", "-DHAS__Params", "-DHAS__EdgeColor",
            "-DHAS__BackgroundColor", "-DHAS__Threshold1", "-DHAS__Threshold2",
            "-DHAS__Intensity1", "-DHAS__Intensity2",
        ]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for fname, max_instr in (
                ("edge-detection-roberts.frag.cg", 32),
                ("edge-detection-roberts-wide.frag.cg", 40),
            ):
                out_gxp = td_path / f"{fname}.gxp"
                r = subprocess.run(
                    [cgc, "-profile", "sce_fp_psp2", "-O3", "-W4", "-Werror"]
                    + edge_defines
                    + ["-o", str(out_gxp), str(CG_DIR / fname)],
                    capture_output=True, text=True,
                )
                self.assertEqual(r.returncode, 0, f"{fname} psp2cgc failed:\n{r.stdout}\n{r.stderr}")
                blob = out_gxp.read_bytes()
                self.assertGreater(len(blob), 64)
                instr = struct.unpack_from("<I", blob, 60)[0]
                self.assertLessEqual(
                    instr, max_instr,
                    f"{fname}: {instr} > {max_instr} SGX543 primary instructions ({len(blob)} B)",
                )

            fire_vs_gxp = td_path / "fire_v.gxp"
            r2 = subprocess.run(
                [cgc, "-profile", "sce_vp_psp2", "-o", str(fire_vs_gxp), str(CG_DIR / "fire-baked-noise.vert.cg")],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, f"fire-baked-noise.vert.cg psp2cgc failed:\n{r2.stdout}\n{r2.stderr}")
            fire_fs_gxp = td_path / "fire_f.gxp"
            r3 = subprocess.run(
                [
                    cgc, "-profile", "sce_fp_psp2",
                    "-DHAS__Time", "-DHAS__ProjectionParams", "-DHAS__ScreenParams",
                    "-DHAS__NoiseScale", "-DHAS__DistortionStrength", "-DHAS__FireBottomOffset",
                    "-DHAS__YStretch", "-DHAS__PixelateAmount", "-DHAS__CircleMaskOffset", "-DHAS__ColorAdd",
                    "-o", str(fire_fs_gxp), str(CG_DIR / "fire-baked-noise.frag.cg"),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(r3.returncode, 0, f"fire-baked-noise.frag.cg psp2cgc failed:\n{r3.stdout}\n{r3.stderr}")

    def test_glitch_cg_shaders_avoid_transcendental_sin_and_pow17(self):
        for fn in (
            "glitch-analog-noise.frag.cg",
            "glitch-image-block.frag.cg",
            "glitch-image-block-v4.frag.cg",
            "glitch-scanline-jitter.frag.cg",
            "glitch-scanline-jitter-v.frag.cg",
        ):
            code = "\n".join(
                ln.split("//", 1)[0] for ln in (CG_DIR / fn).read_text(encoding="utf-8").splitlines()
            )
            self.assertNotIn("sin(", code, f"{fn} should use transcendental-free hash instead of sin()")
            self.assertIn("float3(seed.xyx) * 0.1031", code, f"{fn} should use Dave Hoskins hash12")
            self.assertIn("dot(p3, p3.yzx + 33.33)", code, f"{fn} should use Dave Hoskins hash12")
            self.assertIn("frac((p3.x + p3.y) * p3.z)", code, f"{fn} should use Dave Hoskins hash12")
        v4_code = "\n".join(
            ln.split("//", 1)[0] for ln in (CG_DIR / "glitch-image-block-v4.frag.cg").read_text(encoding="utf-8").splitlines()
        )
        self.assertNotIn("pow(", v4_code, "glitch-image-block-v4.frag.cg should expand p^17 via multiplies")
        analog_code = "\n".join(
            ln.split("//", 1)[0] for ln in (CG_DIR / "glitch-analog-noise.frag.cg").read_text(encoding="utf-8").splitlines()
        )
        self.assertIn("if (_Params.z < 1.0", analog_code, "glitch-analog-noise.frag.cg should guard uniform luminance jitter")

    def test_glitch_shader_hash12_float32_distribution(self):
        """Simulate the exact float32 Dave Hoskins hash12 across integer ticks and spatial UV sweeps."""
        def f32(x):
            return struct.unpack("<f", struct.pack("<f", float(x)))[0]

        def frac32(x):
            x = f32(x)
            return f32(x - f32(math.floor(x)))

        def hash12(sx, sy):
            sx, sy = f32(sx), f32(sy)
            k, c = f32(0.1031), f32(33.33)
            p3x = frac32(f32(sx * k))
            p3y = frac32(f32(sy * k))
            p3z = frac32(f32(sx * k))
            d = f32(f32(f32(p3x * f32(p3y + c)) + f32(p3y * f32(p3z + c))) + f32(p3z * f32(p3x + c)))
            p3x, p3y, p3z = f32(p3x + d), f32(p3y + d), f32(p3z + d)
            return frac32(f32(f32(p3x + p3y) * p3z))

        def lag1_corr(vals):
            n = len(vals)
            m = sum(vals) / n
            num = sum((vals[i] - m) * (vals[i + 1] - m) for i in range(n - 1))
            den = sum((v - m) ** 2 for v in vals)
            return num / den if den > 0.0 else 0.0

        # Exact integer-tick seed expressions from glitch-image-block and glitch-image-block-v4 over 3,000 ticks.
        integer_cases = [
            ("image-block off_g (7,1)*t", [hash12(7.0 * t, 1.0 * t) for t in range(1, 3001)], 1900),
            ("image-block off_b (23,1)*t", [hash12(23.0 * t, 1.0 * t) for t in range(1, 3001)], 1900),
            ("image-block split (5.1379,1)*t", [hash12(f32(5.1379) * t, 1.0 * t) for t in range(1, 3001)], 1900),
            ("image-block-v4 off_x (13,1)*t", [hash12(13.0 * t, 1.0 * t) for t in range(1, 3001)], 1900),
            ("image-block-v4 p (7.2341,1)*t", [hash12(f32(7.2341) * t, 1.0 * t) for t in range(1, 3001)], 1900),
            ("1D integer (t,0)", [hash12(float(t), 0.0) for t in range(1, 3001)], 2000),
            ("1D integer (0,t)", [hash12(0.0, float(t)) for t in range(1, 3001)], 2000),
        ]
        for label, vals, min_uniq in integer_cases:
            zeros = sum(1 for v in vals if v == 0.0)
            mean = sum(vals) / len(vals)
            std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
            uniq = len(set(vals))
            self.assertLessEqual(zeros, 10, f"{label}: too many exact zeros ({zeros}/3000)")
            self.assertTrue(0.45 <= mean <= 0.55, f"{label}: mean {mean:.4f} outside [0.45, 0.55]")
            self.assertTrue(0.26 <= std <= 0.32, f"{label}: std {std:.4f} outside [0.26, 0.32]")
            self.assertGreaterEqual(uniq, min_uniq, f"{label}: low unique count {uniq}/3000")
            self.assertLess(abs(lag1_corr(vals)), 0.10, f"{label}: correlated ticks")

        # Spatial sweeps for glitch-analog-noise & glitch-scanline-jitter (must not band across adjacent pixels).
        spatial_cases = [
            ("analog-noise X 960px", [hash12(f32((x / 960.0) * -960.0 + 1.23 * 17.3), f32(0.5 * 544.0 + 1.23 * 31.7)) for x in range(960)]),
            ("analog-noise Y 544px", [hash12(f32(0.5 * -960.0 + 1.23 * 17.3), f32((y / 544.0) * 544.0 + 1.23 * 31.7)) for y in range(544)]),
            ("scanline-jitter H 544 rows", [hash12(f32((y / 544.0) * 544.0), f32((1.23 / 20.0) * 137.0)) for y in range(544)]),
            ("scanline-jitter V 960 cols", [hash12(f32((x / 960.0) * 960.0), f32((1.23 / 20.0) * 137.0)) for x in range(960)]),
        ]
        for label, vals in spatial_cases:
            mean = sum(vals) / len(vals)
            std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
            self.assertTrue(0.44 <= mean <= 0.56, f"{label}: mean {mean:.4f}")
            self.assertTrue(0.25 <= std <= 0.32, f"{label}: std {std:.4f}")
            self.assertLess(abs(lag1_corr(vals)), 0.10, f"{label}: spatial banding corr={lag1_corr(vals):.3f}")

    def test_postfxx_behavioral_gating_and_rng_isolation(self):
        """Compile and execute the real recovered/compat/PostFxX.cs against managed stubs to verify behavior."""
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        harness = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering.PostProcessing;
using XPostProcessing;

namespace UnityEngine
{
    public class Object
    {
        public string name;
        public static void Destroy(Object obj) { }
    }
    public class ScriptableObject : Object
    {
        public static T CreateInstance<T>() where T : ScriptableObject { return Activator.CreateInstance<T>(); }
    }
    public enum TextureFormat { ARGB32 = 5 }
    public enum TextureWrapMode { Clamp = 1 }
    public enum FilterMode { Point = 0 }
    public class Texture : Object
    {
        public int width;
        public int height;
        public TextureWrapMode wrapMode;
        public FilterMode filterMode;
    }
    public class Texture2D : Texture
    {
        public Color32[] Pixels;
        public bool Applied;
        public Texture2D(int w, int h, TextureFormat fmt, bool mipmap) { width = w; height = h; }
        public void SetPixels32(Color32[] pixels) { Pixels = (Color32[])pixels.Clone(); }
        public void Apply() { Applied = true; }
    }
    public class RenderTexture : Texture { }
    public class Shader : Object
    {
        public static int PropertyToIdCalls;
        public static Shader Find(string name) { return new Shader { name = name }; }
        public static int PropertyToID(string name) { PropertyToIdCalls++; return name == null ? 0 : name.GetHashCode(); }
    }
    public struct Color
    {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a) { this.r = r; this.g = g; this.b = b; this.a = a; }
        public static Color black { get { return new Color(0f, 0f, 0f, 1f); } }
    }
    public struct Color32
    {
        public byte r, g, b, a;
        public Color32(byte r, byte g, byte b, byte a) { this.r = r; this.g = g; this.b = b; this.a = a; }
    }
    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
    }
    public struct Vector4
    {
        public float x, y, z, w;
        public Vector4(float x, float y, float z, float w) { this.x = x; this.y = y; this.z = z; this.w = w; }
        public static implicit operator Vector4(Vector2 v) { return new Vector4(v.x, v.y, 0f, 0f); }
    }
    public class Material : Object
    {
        public static Texture LastTexture;
        public Material(Shader s) { }
        public void SetFloat(string k, float v) { }
        public void SetFloat(int id, float v) { }
        public void SetVector(string k, Vector4 v) { }
        public void SetVector(int id, Vector4 v) { }
        public void SetColor(string k, Color c) { }
        public void SetColor(int id, Color c) { }
        public void SetTexture(string k, Texture t) { LastTexture = t; }
        public void SetTexture(int id, Texture t) { LastTexture = t; }
        public void EnableKeyword(string k) { }
        public void DisableKeyword(string k) { }
    }
    public static class Time
    {
        public static float deltaTime = 0.016f;
        public static int frameCount = 0;
    }
    public static class Mathf
    {
        public static int Max(int a, int b) { return a > b ? a : b; }
        public static float Clamp01(float v) { return v < 0f ? 0f : (v > 1f ? 1f : v); }
        public static float Pow(float a, float b) { return (float)Math.Pow(a, b); }
    }
    public static class Random
    {
        public static uint State = 0x12345678u;
        public static int CallCount = 0;
        public static void Reset(uint seed) { State = seed; CallCount = 0; }
        public static float value
        {
            get
            {
                CallCount++;
                State = State * 1664525u + 1013904223u;
                return (State >> 8) / 16777216f;
            }
        }
        public static float Range(float min, float max) { return min + value * (max - min); }
    }
}

namespace UnityEngine.Rendering.PostProcessing
{
    public class ParameterOverride { public bool overrideState; }
    public class ParameterOverride<T> : ParameterOverride { public T value; }
    public class BoolParameter : ParameterOverride<bool> { }
    public class IntParameter : ParameterOverride<int> { }
    public class FloatParameter : ParameterOverride<float> { }
    public class Vector2Parameter : ParameterOverride<Vector2> { }
    public class ColorParameter : ParameterOverride<Color> { }
    public class PostProcessEffectSettings : ScriptableObject { public BoolParameter enabled = new BoolParameter(); }
    public struct QuadVignetteParams { public int Kind; public Color Color; public Vector2 Center; public float A, B, C, D; }
    public abstract class PostFxEffect
    {
        public abstract Type SettingsType { get; }
        public abstract PostProcessEffectSettings CreateSettings();
        public abstract ParameterOverride[] Parameters(PostProcessEffectSettings settings);
        public abstract bool IsActive(PostProcessEffectSettings blended);
        public abstract PostProcessEffectSettings TestSettings();
        public abstract void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst);
        public virtual bool CanDrawDirectToBackbuffer { get { return false; } }
        public virtual bool IsGlitch { get { return false; } }
        public virtual bool TryGetQuadVignette(PostProcessEffectSettings blended, out QuadVignetteParams p) { p = default(QuadVignetteParams); return false; }
    }
    public static class PostFxEffects
    {
        public static bool skipEmpty;
        public static bool vitaDirectFlip;
        public static readonly List<PostFxEffect> Registered = new List<PostFxEffect>();
        public static void Register(PostFxEffect e) { Registered.Add(e); }
        public static void BlitFullscreenTriangle(RenderTexture src, RenderTexture dst, Material m, int pass, float scale) { }
    }
}

namespace XPostProcessing
{
    public enum VignetteType { ClassicMode = 0, ColorMode = 1 }
    public enum IntervalType { Infinite = 0, Random = 1 }
    public enum Direction { Horizontal = 0, Vertical = 1 }
    public class VignetteTypeParameter : ParameterOverride<VignetteType> { }
    public class IntervalTypeParameter : ParameterOverride<IntervalType> { }
    public class DirectionParameter : ParameterOverride<Direction> { }

    public class RapidVignetteV2 : PostProcessEffectSettings
    {
        public VignetteTypeParameter vignetteType = new VignetteTypeParameter();
        public FloatParameter vignetteIndensity = new FloatParameter();
        public FloatParameter vignetteSharpness = new FloatParameter();
        public Vector2Parameter vignetteCenter = new Vector2Parameter();
        public ColorParameter vignetteColor = new ColorParameter();
        public ParameterOverride grident1 = new ParameterOverride();
    }
    public class ColorReplace : PostProcessEffectSettings
    {
        public ColorParameter FromColor = new ColorParameter();
        public ColorParameter ToColor = new ColorParameter();
        public FloatParameter Range = new FloatParameter();
        public FloatParameter Fuzziness = new FloatParameter();
    }
    public class GlitchAnalogNoise : PostProcessEffectSettings
    {
        public FloatParameter NoiseSpeed = new FloatParameter();
        public FloatParameter NoiseFading = new FloatParameter();
        public FloatParameter LuminanceJitterThreshold = new FloatParameter();
    }
    public class GlitchDigitalStripe : PostProcessEffectSettings
    {
        public FloatParameter intensity = new FloatParameter();
        public IntParameter frequncy = new IntParameter();
        public FloatParameter stripeLength = new FloatParameter();
        public IntParameter noiseTextureWidth = new IntParameter();
        public IntParameter noiseTextureHeight = new IntParameter();
        public BoolParameter needStripColorAdjust = new BoolParameter();
        public ColorParameter StripColorAdjustColor = new ColorParameter();
        public FloatParameter StripColorAdjustIndensity = new FloatParameter();
    }
    public class GlitchImageBlock : PostProcessEffectSettings
    {
        public FloatParameter Fade = new FloatParameter();
        public FloatParameter Speed = new FloatParameter();
        public FloatParameter Amount = new FloatParameter();
        public FloatParameter BlockLayer1_U = new FloatParameter();
        public FloatParameter BlockLayer1_V = new FloatParameter();
        public FloatParameter BlockLayer2_U = new FloatParameter();
        public FloatParameter BlockLayer2_V = new FloatParameter();
        public FloatParameter BlockLayer1_Indensity = new FloatParameter();
        public FloatParameter BlockLayer2_Indensity = new FloatParameter();
        public FloatParameter RGBSplitIndensity = new FloatParameter();
        public BoolParameter BlockVisualizeDebug = new BoolParameter();
    }
    public class GlitchImageBlockV4 : PostProcessEffectSettings
    {
        public FloatParameter Speed = new FloatParameter();
        public FloatParameter BlockSize = new FloatParameter();
        public FloatParameter MaxRGBSplitX = new FloatParameter();
        public FloatParameter MaxRGBSplitY = new FloatParameter();
    }
    public class GlitchScanLineJitter : PostProcessEffectSettings
    {
        public DirectionParameter JitterDirection = new DirectionParameter();
        public IntervalTypeParameter intervalType = new IntervalTypeParameter();
        public FloatParameter frequency = new FloatParameter();
        public FloatParameter JitterIndensity = new FloatParameter();
    }
    public class GlitchTileJitter : PostProcessEffectSettings
    {
        public DirectionParameter jitterDirection = new DirectionParameter();
        public IntervalTypeParameter intervalType = new IntervalTypeParameter();
        public FloatParameter frequency = new FloatParameter();
        public DirectionParameter splittingDirection = new DirectionParameter();
        public FloatParameter splittingNumber = new FloatParameter();
        public FloatParameter amount = new FloatParameter();
        public FloatParameter speed = new FloatParameter();
    }
}

namespace RubCompat
{
    public static class PostFx
    {
        internal static bool SkipGrainOnlyAnalogNoise;
    }

    static class PostFxXBehavioralDriver
    {
        static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        public static int Main()
        {
            // 1. RapidVignetteV2 stays active when enabled even at vignetteIndensity == 0 (off-center + sharpness still shades).
            var rv = new RapidVignetteV2Effect();
            var rvs = new RapidVignetteV2();
            rvs.enabled.value = false;
            rvs.vignetteIndensity.value = 1f;
            Assert(!rv.IsActive(rvs), "RapidVignetteV2 disabled -> inactive");
            rvs.enabled.value = true;
            rvs.vignetteIndensity.value = 0f;
            rvs.vignetteSharpness.value = 0.8f;
            rvs.vignetteCenter.value = new Vector2(0f, 0f);
            Assert(rv.IsActive(rvs), "RapidVignetteV2 enabled with intensity==0 must stay active");

            // 2. GlitchAnalogNoise zero-intensity & grain-only Vita vs PC gating.
            var an = new GlitchAnalogNoiseEffect();
            var ans = new GlitchAnalogNoise();
            ans.enabled.value = true;
            ans.NoiseFading.value = 0f;
            ans.LuminanceJitterThreshold.value = 0.5f;
            PostFxEffects.skipEmpty = false;
            PostFx.SkipGrainOnlyAnalogNoise = false;
            Assert(an.IsActive(ans), "PC AnalogNoise enabled with NoiseFading==0 stays active to preserve clocks/RNG");
            PostFxEffects.skipEmpty = true;
            Assert(!an.IsActive(ans), "Vita AnalogNoise NoiseFading==0 -> inactive");
            ans.NoiseFading.value = 0.5f;
            ans.LuminanceJitterThreshold.value = 1f;
            PostFxEffects.skipEmpty = false;
            Assert(an.IsActive(ans), "AnalogNoise grain-only active on PC");
            PostFxEffects.skipEmpty = true;
            PostFx.SkipGrainOnlyAnalogNoise = true;
            Assert(!an.IsActive(ans), "AnalogNoise grain-only skipped on Vita default");

            // 2b. Verify PostFxX caches Shader.PropertyToID once across repeated Render() calls.
            Shader.PropertyToIdCalls = 0;
            rv.Render(rvs, null, null);
            int afterFirst = Shader.PropertyToIdCalls;
            Assert(afterFirst > 0, "first Render resolves cached PropertyToIDs");
            rv.Render(rvs, null, null);
            rv.Render(rvs, null, null);
            Assert(Shader.PropertyToIdCalls == afterFirst, "subsequent Render() calls do zero Shader.PropertyToID calls");
            PostFx.SkipGrainOnlyAnalogNoise = false;
            Assert(an.IsActive(ans), "AnalogNoise grain-only active on Vita when forced via ONLY/TEST");
            PostFx.SkipGrainOnlyAnalogNoise = true;
            ans.LuminanceJitterThreshold.value = 0.922f;
            Assert(an.IsActive(ans), "AnalogNoise real luminance jitter (<1) active on Vita");

            // 3. GlitchDigitalStripe zero-intensity gating + PC UnityEngine.Random preservation vs Vita xorshift32 & 32x64 cap.
            var ds = new GlitchDigitalStripeEffect();
            var dss = new GlitchDigitalStripe();
            dss.enabled.value = true;
            dss.intensity.value = 0f;
            PostFxEffects.skipEmpty = false;
            Assert(ds.IsActive(dss), "PC DigitalStripe enabled with intensity==0 stays active");
            PostFxEffects.skipEmpty = true;
            Assert(!ds.IsActive(dss), "Vita DigitalStripe intensity==0 -> inactive");
            dss.intensity.value = 0.4f;
            Assert(ds.IsActive(dss), "Vita DigitalStripe intensity>0 -> active");

            dss.frequncy.value = 1;
            dss.stripeLength.value = 0.89f;
            dss.noiseTextureWidth.value = 160;
            dss.noiseTextureHeight.value = 256;

            // PC path: uses UnityEngine.Random and keeps full 160x256 dimensions.
            PostFxEffects.skipEmpty = false;
            UnityEngine.Random.Reset(0xCAFEBABEu);
            Time.frameCount = 1;
            Material.LastTexture = null;
            Assert(ds.IsActive(dss), "PC DigitalStripe active before render");
            ds.Render(dss, null, null);
            int pcRngCalls = UnityEngine.Random.CallCount;
            uint pcRngEndState = UnityEngine.Random.State;
            var pcTex = Material.LastTexture as Texture2D;
            Assert(pcTex != null && pcTex.width == 160 && pcTex.height == 256 && pcTex.Applied,
                "PC DigitalStripe must keep full 160x256 noise texture");
            Assert(pcRngCalls >= 160 * 256 + 4, "PC DigitalStripe must draw from UnityEngine.Random, got " + pcRngCalls);

            // Re-run reference upstream RNG loop with identical seed to confirm exact call count & end state.
            UnityEngine.Random.Reset(0xCAFEBABEu);
            for (int c = 0; c < 4; c++) { float _ = UnityEngine.Random.value; }
            for (int i = 0; i < 160 * 256; i++)
            {
                if (UnityEngine.Random.value > 0.89f)
                    for (int c = 0; c < 4; c++) { float _ = UnityEngine.Random.value; }
            }
            Assert(UnityEngine.Random.CallCount == pcRngCalls && UnityEngine.Random.State == pcRngEndState,
                "PC DigitalStripe must advance UnityEngine.Random bit-identically to upstream");

            // Vita path: zero UnityEngine.Random calls (xorshift32 only) + 32x64 noise cap.
            var dsVita = new GlitchDigitalStripeEffect();
            PostFxEffects.skipEmpty = true;
            UnityEngine.Random.Reset(0xDEADBEEFu);
            Time.frameCount = 2;
            Material.LastTexture = null;
            dsVita.Render(dss, null, null);
            var vitaTex = Material.LastTexture as Texture2D;
            Assert(vitaTex != null && vitaTex.width == 32 && vitaTex.height == 64 && vitaTex.Applied,
                "Vita DigitalStripe must cap noise texture to 32x64");
            Assert(UnityEngine.Random.CallCount == 0 && UnityEngine.Random.State == 0xDEADBEEFu,
                "Vita DigitalStripe must not touch UnityEngine.Random");
            bool hasDiff = false;
            for (int i = 1; i < vitaTex.Pixels.Length; i++)
            {
                if (vitaTex.Pixels[i].r != vitaTex.Pixels[0].r || vitaTex.Pixels[i].g != vitaTex.Pixels[0].g)
                {
                    hasDiff = true;
                    break;
                }
            }
            Assert(hasDiff, "Vita DigitalStripe xorshift32 must produce non-constant stripe pattern");

            // 4. GlitchImageBlock zero-intensity & BlockVisualizeDebug override (Vita-gated, PC stays active).
            var ib = new GlitchImageBlockEffect();
            var ibs = new GlitchImageBlock();
            ibs.enabled.value = true;
            ibs.Fade.value = 0f;
            ibs.BlockVisualizeDebug.value = false;
            PostFxEffects.skipEmpty = false;
            Assert(ib.IsActive(ibs), "PC ImageBlock Fade==0 stays active");
            PostFxEffects.skipEmpty = true;
            Assert(!ib.IsActive(ibs), "Vita ImageBlock Fade==0 & !debug -> inactive");
            ibs.BlockVisualizeDebug.value = true;
            Assert(ib.IsActive(ibs), "Vita ImageBlock debug==true -> active even at Fade==0");
            ibs.BlockVisualizeDebug.value = false;
            ibs.Fade.value = 0.25f;
            Assert(ib.IsActive(ibs), "Vita ImageBlock Fade>0 -> active");

            // 5. GlitchImageBlockV4 gating (Vita-gated, PC stays active).
            var ib4 = new GlitchImageBlockV4Effect();
            var ib4s = new GlitchImageBlockV4();
            ib4s.enabled.value = true;
            ib4s.Speed.value = 0f;
            ib4s.BlockSize.value = 8f;
            PostFxEffects.skipEmpty = false;
            Assert(ib4.IsActive(ib4s), "PC ImageBlockV4 Speed==0 stays active");
            PostFxEffects.skipEmpty = true;
            Assert(!ib4.IsActive(ib4s), "Vita ImageBlockV4 Speed==0 -> inactive");
            ib4s.Speed.value = 5f;
            ib4s.BlockSize.value = 0f;
            ib4s.MaxRGBSplitX.value = 0f;
            ib4s.MaxRGBSplitY.value = 0f;
            Assert(!ib4.IsActive(ib4s), "Vita ImageBlockV4 all zero sizes/splits -> inactive");
            ib4s.MaxRGBSplitX.value = 0.2f;
            Assert(ib4.IsActive(ib4s), "Vita ImageBlockV4 Speed!=0 & MaxRGBSplitX!=0 -> active");

            // 6. GlitchScanLineJitter & GlitchTileJitter gating + 60-frame PC MemorySceneGrayScale RNG preservation.
            var sl = new GlitchScanLineJitterEffect();
            var sls = new GlitchScanLineJitter();
            sls.enabled.value = true;
            sls.intervalType.value = IntervalType.Random;
            sls.frequency.value = 25f;
            sls.JitterIndensity.value = 0f;
            PostFxEffects.skipEmpty = false;
            UnityEngine.Random.Reset(0xCAFEBABEu);
            for (int f = 0; f < 60; f++)
            {
                if (sl.IsActive(sls)) sl.Render(sls, null, null);
            }
            int slPcCalls = UnityEngine.Random.CallCount;
            uint slPcEnd = UnityEngine.Random.State;
            Assert(slPcCalls == 60, "PC MemorySceneGrayScale ScanLineJitter must consume 60 Random.Range calls, got " + slPcCalls);
            UnityEngine.Random.Reset(0xCAFEBABEu);
            for (int f = 0; f < 60; f++) { float _ = UnityEngine.Random.Range(0f, 25f); }
            Assert(UnityEngine.Random.State == slPcEnd, "PC ScanLineJitter RNG end state must match upstream");

            PostFxEffects.skipEmpty = true;
            UnityEngine.Random.Reset(0xCAFEBABEu);
            Assert(!sl.IsActive(sls), "Vita ScanLineJitter JitterIndensity==0 -> inactive");
            if (sl.IsActive(sls)) sl.Render(sls, null, null);
            Assert(UnityEngine.Random.CallCount == 0, "Vita zero-intensity ScanLineJitter skips render");
            sls.JitterIndensity.value = 0.1f;
            Assert(sl.IsActive(sls), "Vita ScanLineJitter JitterIndensity>0 -> active");

            var tj = new GlitchTileJitterEffect();
            var tjs = new GlitchTileJitter();
            tjs.enabled.value = true;
            tjs.amount.value = 0f;
            PostFxEffects.skipEmpty = false;
            Assert(tj.IsActive(tjs), "PC TileJitter amount==0 stays active");
            PostFxEffects.skipEmpty = true;
            Assert(!tj.IsActive(tjs), "Vita TileJitter amount==0 -> inactive");
            tjs.amount.value = 1f;
            Assert(tj.IsActive(tjs), "Vita TileJitter amount!=0 -> active");

            Console.WriteLine("VITA_POSTFXX_BEHAVIORAL_OK");
            return 0;
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            driver = td_path / "PostFxXDriver.cs"
            exe = td_path / "PostFxXDriver.exe"
            driver.write_text(harness, encoding="utf-8")
            postfxx_cs = REPO / "recovered" / "compat" / "PostFxX.cs"
            cmd = [
                str(csc), "/nologo", "/langversion:5", "/warnaserror+",
                f"/out:{exe}", str(postfxx_cs), str(driver),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"PostFxX behavioral compile failed:\n{res.stdout}\n{res.stderr}")
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"PostFxX behavioral run failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("VITA_POSTFXX_BEHAVIORAL_OK", run.stdout)

    def test_postprocessing_and_rubcompat_compile_csharp5(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        import sys
        sys.path.insert(0, str(REPO / "scripts"))
        import locate  # noqa: E402
        managed = locate.default_game() / "Rubinite_Data" / "Managed"
        if not (managed / "Assembly-CSharp.dll").is_file():
            self.skipTest(f"Rubinite Managed dir not present at {managed}")

        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            built = {}
            for name in ("Unity.Postprocessing.Runtime", "RubCompat"):
                entry = [a for a in pack["assemblies"] if a["name"] == name][0]["replacement"]
                srcs = []
                for pat in entry["sources"]:
                    srcs.extend(sorted((REPO / "recovered").glob(pat)))
                out = td_path / f"{name}.dll"
                cmd = [str(csc), "/nologo", "/nostdlib+", "/noconfig", "/langversion:5", "/target:library", f"/out:{out}"]
                if entry.get("unsafe"):
                    cmd.append("/unsafe+")
                for ref in entry["references"]:
                    rp = built.get(ref) or (managed / ref)
                    cmd.append(f"/r:{rp}")
                cmd.extend(str(s) for s in srcs)
                res = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{name} compile failed:\n{res.stdout}\n{res.stderr}")
                built[f"{name}.dll"] = out

            # Execute PostFx.SelectEdgeDetectionRobertsPass directly from the compiled RubCompat.dll.
            pass_drv = td_path / "EdgePassDriver.cs"
            pass_exe = td_path / "EdgePassDriver.exe"
            pass_drv.write_text(
                "using System; using RubCompat;\n"
                "static class EdgePassDriver {\n"
                "  static void A(bool c, string m) { if (!c) throw new Exception(m); }\n"
                "  public static int Main() {\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(0.29f, true) == 0, \"Vita 0.29 -> pass 0\");\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(1.0f, true) == 0, \"Vita 1.0 -> pass 0\");\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(1.01f, true) == 1, \"Vita 1.01 -> pass 1\");\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(3.08f, true) == 1, \"Vita Mirra 3.08 -> pass 1\");\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(3.08f, false) == 0, \"PC 3.08 -> pass 0\");\n"
                "    A(PostFx.SelectEdgeDetectionRobertsPass(0.29f, false) == 0, \"PC 0.29 -> pass 0\");\n"
                "    Console.WriteLine(\"EDGE_PASS_OK\"); return 0;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            pcmd = [str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{pass_exe}", f"/r:{built['RubCompat.dll']}", str(pass_drv)]
            pres = subprocess.run(pcmd, capture_output=True, text=True)
            self.assertEqual(pres.returncode, 0, f"EdgePassDriver compile failed:\n{pres.stdout}\n{pres.stderr}")
            prun = subprocess.run([str(pass_exe)], capture_output=True, text=True)
            self.assertEqual(prun.returncode, 0, f"EdgePassDriver failed:\n{prun.stdout}\n{prun.stderr}")
            self.assertIn("EDGE_PASS_OK", prun.stdout)


if __name__ == "__main__":
    unittest.main()
