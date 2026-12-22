"""Tests for Particles/Standard Unlit EFFECT_BUMP distortion handling in particles-unlit.frag.cg."""

import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CG_PATH = REPO / "recovered" / "cg" / "particles-unlit.frag.cg"

PSP2CGC_CANDIDATES = (
    Path(r"C:\vitasdk\sdk\host_tools\bin\psp2cgc.exe"),
)

# Exact 1:1 flags matching Radical runtime/gfx/gxm/shader_compiler.cpp & tools/recovered/precompile_shaders.py.
PSP2CGC_BASE_FLAGS = (
    "-profile", "sce_fp_psp2",
    "-entry", "main",
    "-fx",
    "-O3",
    "-nofastmath",
    "-nofastint",
    "-W1",
    "-lang", "en",
    "-nocolor",
)


def find_psp2cgc():
    env = os.environ.get("PSP2CGC")
    if env and Path(env).is_file():
        return Path(env)
    found = shutil.which("psp2cgc")
    if found:
        return Path(found)
    for cand in PSP2CGC_CANDIDATES:
        if cand.is_file():
            return cand
    return None


def f16(x: float) -> float:
    if x > 65504.0:
        x = 65504.0
    elif x < -65504.0:
        x = -65504.0
    return struct.unpack("<e", struct.pack("<e", float(x)))[0]


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def sat(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def preprocess_cg(source: str, defines: set[str]) -> str:
    """Minimal C preprocessor evaluator for #ifdef/#ifndef/#if/#elif/#else/#endif checks."""
    def eval_expr(expr: str) -> bool:
        expr = expr.split("//", 1)[0].strip()
        expr = re.sub(
            r"defined\s*\(\s*(\w+)\s*\)|defined\s+(\w+)",
            lambda m: "True" if (m.group(1) or m.group(2)) in defines else "False",
            expr,
        )
        expr = expr.replace("&&", " and ").replace("||", " or ").replace("!", " not ")
        return bool(eval(expr, {"__builtins__": {}}, {}))

    out = []
    stack = []
    for line in source.splitlines():
        s = line.strip()
        if s.startswith("#ifdef "):
            sym = s.split()[1]
            parent = all(f[1] for f in stack)
            cond = sym in defines
            stack.append([parent, parent and cond, cond])
        elif s.startswith("#ifndef "):
            sym = s.split()[1]
            parent = all(f[1] for f in stack)
            cond = sym not in defines
            stack.append([parent, parent and cond, cond])
        elif s.startswith("#if "):
            parent = all(f[1] for f in stack)
            cond = eval_expr(s[4:])
            stack.append([parent, parent and cond, cond])
        elif s.startswith("#elif "):
            frame = stack[-1]
            if frame[0] and not frame[2]:
                cond = eval_expr(s[6:])
                frame[1] = cond
                frame[2] = cond
            else:
                frame[1] = False
        elif s == "#else":
            frame = stack[-1]
            frame[1] = frame[0] and not frame[2]
            frame[2] = True
        elif s == "#endif":
            stack.pop()
        else:
            if all(f[1] for f in stack):
                out.append(line)
    assert not stack, "Unbalanced #if/#endif"
    return "\n".join(out)


def dxbc_effect_bump_over_dst(tex_rgba, mat_color, vtx_rgba, distortion_blend, dst_rgb):
    """Exact Unity DXBC (ps_4_0) Particles/Standard Unlit pass 1 with EFFECT_BUMP + _ALPHABLEND_ON,
    composited over dst_rgb with GrabPass == dst_rgb (zero refraction offset)."""
    r1 = [f32(tex_rgba[i] * mat_color[i]) for i in range(4)]
    c_rgb = [f32(r1[i] * vtx_rgba[i]) for i in range(3)]
    alpha = f32(r1[3] * vtx_rgba[3])
    w = sat(f32(alpha - f32(distortion_blend)))
    out_rgb = [f32(w * f32(c_rgb[i] - dst_rgb[i]) + dst_rgb[i]) for i in range(3)]
    # Hardware SrcAlpha OneMinusSrcAlpha blend over dst_rgb:
    return tuple(f32(alpha * out_rgb[i] + f32(1.0 - alpha) * dst_rgb[i]) for i in range(3))


def cg_particles_unlit_eval(
    tex_rgba,
    mat_color,
    vtx_rgba,
    *,
    effect_bump: bool,
    distortion_blend: float = 0.5,
    mode: str = "_ALPHABLEND_ON",
):
    """Half-precision Cg evaluation matching recovered/cg/particles-unlit.frag.cg.
    Returns (rgb, alpha, discarded)."""
    c = [f16(f16(f16(tex_rgba[i]) * f16(mat_color[i])) * f16(vtx_rgba[i])) for i in range(4)]
    if effect_bump:
        w = sat(f16(c[3] - f16(distortion_blend)))
        c[3] = f16(c[3] * w)
        if c[3] <= f16(0.001):
            return (0.0, 0.0, 0.0), 0.0, True
    if mode == "_ALPHAPREMULTIPLY_ON":
        c = [f16(c[0] * c[3]), f16(c[1] * c[3]), f16(c[2] * c[3]), c[3]]
    elif mode not in ("_ALPHABLEND_ON", "_ALPHAMODULATE_ON", "_ALPHATEST_ON"):
        c[3] = f16(1.0)
    return (c[0], c[1], c[2]), c[3], False


def blend_over_dst(src_rgb, src_a, discarded, dst_rgb, mode="_ALPHABLEND_ON"):
    if discarded:
        return tuple(dst_rgb)
    if mode == "_ALPHABLEND_ON":
        return tuple(src_a * src_rgb[i] + (1.0 - src_a) * dst_rgb[i] for i in range(3))
    if mode == "_ALPHAPREMULTIPLY_ON":
        return tuple(src_rgb[i] + (1.0 - src_a) * dst_rgb[i] for i in range(3))
    if mode == "_ALPHAMODULATE_ON":
        return tuple(src_rgb[i] * dst_rgb[i] for i in range(3))
    return tuple(src_rgb)


class ParticlesUnlitDistortionSourceTest(unittest.TestCase):
    def test_balanced_preprocessor_and_precision_rules(self):
        src = CG_PATH.read_text(encoding="utf-8")
        depth = 0
        for ln in src.splitlines():
            s = ln.strip()
            if s.startswith("#if"):
                depth += 1
            elif s.startswith("#endif"):
                depth -= 1
            self.assertGreaterEqual(depth, 0)
        self.assertEqual(depth, 0, "Unbalanced #if/#endif in particles-unlit.frag.cg")

        # Non-EFFECT_BUMP variant must have zero extra code or uniforms (regression guard).
        pp_base = preprocess_cg(src, {"_ALPHABLEND_ON", "HAS__Color"})
        self.assertNotIn("_DistortionBlend", pp_base)
        self.assertNotIn("discard", pp_base)
        self.assertNotIn("saturate", pp_base)

        # EFFECT_BUMP with HAS__DistortionBlend declares a float uniform (Vita precision rule).
        pp_bump = preprocess_cg(src, {"EFFECT_BUMP", "_ALPHABLEND_ON", "HAS__Color", "HAS__DistortionBlend"})
        self.assertIn("uniform float _DistortionBlend;", pp_bump)
        self.assertIn("saturate(c.a - (half)_DistortionBlend)", pp_bump)
        self.assertIn("discard;", pp_bump)

        # EFFECT_BUMP without HAS__DistortionBlend falls back to Unity's default 0.5.
        pp_fallback = preprocess_cg(src, {"EFFECT_BUMP", "_ALPHABLEND_ON", "HAS__Color"})
        self.assertNotIn("uniform float _DistortionBlend;", pp_fallback)
        self.assertIn("#define _DistortionBlend 0.5", pp_fallback)
        self.assertIn("discard;", pp_fallback)


class ParticlesUnlitDistortionMathParityTest(unittest.TestCase):
    def assertRgbClose(self, a, b, tol=0.004, msg=""):
        for ch, va, vb in zip("RGB", a, b):
            self.assertAlmostEqual(va, vb, delta=tol, msg=f"{msg} channel {ch}: {a} vs {b}")

    def test_pure_refraction_discards_black_quad(self):
        """ParticleMat_Distortion / GlitchFrame_Distortion: _DistortionBlend=1.0, _Color=(0,0,0,1)."""
        dst = (0.45, 0.30, 0.65)
        for vtx_a in (0.0, 0.25, 0.5, 0.97, 1.0):
            for mode in ("_ALPHABLEND_ON", "_ALPHAPREMULTIPLY_ON", "_ALPHAMODULATE_ON", "OPAQUE"):
                rgb, a, discarded = cg_particles_unlit_eval(
                    (1.0, 1.0, 1.0, 1.0),
                    (0.0, 0.0, 0.0, 1.0),
                    (1.0, 1.0, 1.0, vtx_a),
                    effect_bump=True,
                    distortion_blend=1.0,
                    mode=mode,
                )
                self.assertTrue(discarded, f"mode={mode} vtx_a={vtx_a} must discard when _DistortionBlend=1.0")
                out = blend_over_dst(rgb, a, discarded, dst, mode=mode)
                self.assertEqual(out, dst, f"mode={mode} must leave dst completely untouched")

    def test_dxbc_parity_across_distortion_blends(self):
        """Matches Unity's DXBC (grab == dst) for _DistortionBlend = 1.0, 0.5, 0.25, 0.0."""
        dsts = ((0.2, 0.5, 0.8), (0.9, 0.1, 0.3), (0.0, 0.0, 0.0))
        tex = (0.85, 0.4, 0.2, 1.0)
        mat_col = (0.9, 0.7, 0.6, 1.0)
        for dblend in (1.0, 0.5, 0.25, 0.0):
            for alpha in (0.0, 0.2, 0.49, 0.5, 0.6, 0.8, 1.0):
                for dst in dsts:
                    dx = dxbc_effect_bump_over_dst(tex, mat_col, (1.0, 1.0, 1.0, alpha), dblend, dst)
                    rgb, a, disc = cg_particles_unlit_eval(
                        tex, mat_col, (1.0, 1.0, 1.0, alpha),
                        effect_bump=True, distortion_blend=dblend, mode="_ALPHABLEND_ON",
                    )
                    cg = blend_over_dst(rgb, a, disc, dst, mode="_ALPHABLEND_ON")
                    self.assertRgbClose(cg, dx, tol=0.004, msg=f"dblend={dblend} alpha={alpha} dst={dst}")

    def test_missing_distortion_blend_fallback_is_half(self):
        dst = (0.3, 0.6, 0.9)
        # With default 0.5: alpha=0.4 discards; alpha=0.8 blends with w=0.3 -> a_eff=0.24.
        _, _, disc_low = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.4),
            effect_bump=True, distortion_blend=0.5,
        )
        self.assertTrue(disc_low)
        rgb, a, disc_hi = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.8),
            effect_bump=True, distortion_blend=0.5,
        )
        self.assertFalse(disc_hi)
        self.assertAlmostEqual(a, 0.24, delta=0.002)
        dx = dxbc_effect_bump_over_dst((1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.8), 0.5, dst)
        self.assertRgbClose(blend_over_dst(rgb, a, disc_hi, dst), dx, tol=0.004)

    def test_non_effect_bump_regression(self):
        rgb, a, disc = cg_particles_unlit_eval(
            (0.8, 0.4, 0.2, 0.5), (1.0, 1.0, 1.0, 1.0), (0.5, 1.0, 1.0, 0.5),
            effect_bump=False, mode="_ALPHABLEND_ON",
        )
        self.assertFalse(disc)
        self.assertRgbClose(rgb, (0.4, 0.4, 0.2), tol=0.003)
        self.assertAlmostEqual(a, 0.25, delta=0.002)


class ParticlesUnlitPsp2cgcCompileTest(unittest.TestCase):
    def test_psp2cgc_compiles_all_variants_cleanly(self):
        psp2cgc = find_psp2cgc()
        if psp2cgc is None:
            self.skipTest("psp2cgc not available on this host")

        variants = (
            ("base_no_has", ()),
            ("alphablend", ("_ALPHABLEND_ON", "HAS__Color")),
            ("premult", ("_ALPHAPREMULTIPLY_ON", "HAS__Color")),
            ("modulate", ("_ALPHAMODULATE_ON", "HAS__Color")),
            ("bump_alphablend_has", ("_ALPHABLEND_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_alphablend_no_has", ("_ALPHABLEND_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color")),
            ("bump_premult_has", ("_ALPHAPREMULTIPLY_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_modulate_has", ("_ALPHAMODULATE_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_opaque_has", ("_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_opaque_no_has", ("EFFECT_BUMP",)),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for name, defs in variants:
                out_gxp = Path(tmp) / f"{name}.gxp"
                cmd = [str(psp2cgc), *PSP2CGC_BASE_FLAGS, *(f"-D{d}=1" for d in defs), "-o", str(out_gxp), str(CG_PATH)]
                res = subprocess.run(cmd, capture_output=True, text=True)
                msg = (res.stdout + res.stderr).strip()
                self.assertEqual(res.returncode, 0, f"{name}: psp2cgc failed:\n{msg}")
                self.assertEqual(msg, "", f"{name}: unexpected psp2cgc warning/output:\n{msg}")
                blob = out_gxp.read_bytes()
                self.assertGreaterEqual(len(blob), 156, f"{name}: truncated GXP")
                self.assertEqual(blob[:4], b"GXP\x00", f"{name}: invalid GXP magic")
                if "EFFECT_BUMP" in defs and "HAS__DistortionBlend" in defs:
                    self.assertIn(b"_DistortionBlend\x00", blob, f"{name}: _DistortionBlend uniform missing from GXP")


if __name__ == "__main__":
    unittest.main()
