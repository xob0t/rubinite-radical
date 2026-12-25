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


def eval_cg_scalar(expr: str, env: dict[str, float]) -> float:
    """Evaluate a half-precision scalar Cg expression from particles-unlit.frag.cg."""
    py = expr.strip()
    py = re.sub(r"\(\s*half\s*\)\s*(\w+)", r"f16(\1)", py)
    py = re.sub(r"\bhalf\s*\(", "f16(", py)
    py = py.replace("c.a", "c_a")
    ns = {"f16": f16, "saturate": lambda x: sat(f16(x)), **env}
    return f16(eval(py, {"__builtins__": {}}, ns))


def eval_cg_bool(expr: str, env: dict[str, float]) -> bool:
    py = expr.strip()
    py = re.sub(r"\(\s*half\s*\)\s*(\w+)", r"f16(\1)", py)
    py = re.sub(r"\bhalf\s*\(", "f16(", py)
    py = py.replace("c.a", "c_a")
    ns = {"f16": f16, "saturate": lambda x: sat(f16(x)), **env}
    return bool(eval(py, {"__builtins__": {}}, ns))


def extract_preprocessed_main_stmts(source: str, defines: set[str]) -> tuple[dict[str, str], list[str]]:
    """Preprocess particles-unlit.frag.cg and return (#define map, ordered statements in main())."""
    pp = preprocess_cg(source, defines)
    macros: dict[str, str] = {}
    code_lines = []
    for raw in pp.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"#define\s+(\w+)\s+(.*)$", line)
        if m:
            macros[m.group(1)] = m.group(2).strip()
        else:
            code_lines.append(line)
    text = "\n".join(code_lines)
    m_main = re.search(r"half4\s+main\s*\([^)]*\)\s*:\s*COLOR\s*\{([\s\S]*)\}", text)
    if not m_main:
        raise AssertionError(f"Could not find main() in preprocessed Cg:\n{text}")
    body = m_main.group(1)
    stmts = [s.strip() for s in body.split(";") if s.strip()]
    return macros, stmts


def cg_particles_unlit_eval(
    tex_rgba,
    mat_color,
    vtx_rgba,
    *,
    effect_bump: bool,
    distortion_blend: float | None = 0.5,
    mode: str = "_ALPHABLEND_ON",
    cutoff: float | None = None,
    shader_mode: float | None = None,
    source: str | None = None,
):
    """Execute the actual preprocessed recovered/cg/particles-unlit.frag.cg main() body in half precision.
    Returns (rgb, alpha, discarded)."""
    if source is None:
        source = CG_PATH.read_text(encoding="utf-8")
    defines = {"HAS__Color"}
    if mode not in ("OPAQUE", "ADDITIVE"):
        defines.add(mode)
    if effect_bump:
        defines.add("EFFECT_BUMP")
        if distortion_blend is not None:
            defines.add("HAS__DistortionBlend")
    if mode == "_ALPHATEST_ON" and cutoff is not None:
        defines.add("HAS__Cutoff")
    if shader_mode is not None:
        defines.add("HAS__Mode")

    macros, stmts = extract_preprocessed_main_stmts(source, defines)
    env: dict[str, float] = {}
    if distortion_blend is not None:
        env["_DistortionBlend"] = f32(distortion_blend)
    elif "_DistortionBlend" in macros:
        env["_DistortionBlend"] = float(macros["_DistortionBlend"])
    if cutoff is not None:
        env["_Cutoff"] = f32(cutoff)
    elif "_Cutoff" in macros:
        env["_Cutoff"] = float(macros["_Cutoff"])
    if shader_mode is not None:
        env["_Mode"] = f32(shader_mode)

    c: list[float] | None = None
    for stmt in stmts:
        if stmt == "half4 c = (half4)tex2D(_MainTex, texcoord) * _Color * color":
            c = [f16(f16(f16(tex_rgba[i]) * f16(mat_color[i])) * f16(vtx_rgba[i])) for i in range(4)]
            env["c_a"] = c[3]
            continue
        assert c is not None, f"Statement before c initialization: {stmt}"

        m_decl = re.match(r"^half\s+(\w+)\s*=\s*(.+)$", stmt)
        if m_decl:
            env[m_decl.group(1)] = eval_cg_scalar(m_decl.group(2), env)
            continue

        m_clip = re.match(r"^clip\((.+)\)$", stmt)
        if m_clip:
            if eval_cg_scalar(m_clip.group(1), env) < 0.0:
                return (0.0, 0.0, 0.0), 0.0, True
            continue

        m_ca_mul = re.match(r"^c\.a\s*\*=\s*(.+)$", stmt)
        if m_ca_mul:
            c[3] = f16(c[3] * eval_cg_scalar(m_ca_mul.group(1), env))
            env["c_a"] = c[3]
            continue

        m_if_ca = re.match(r"^if\s*\((.+)\)\s*c\.a\s*=\s*(.+)$", stmt)
        if m_if_ca:
            if eval_cg_bool(m_if_ca.group(1), env):
                c[3] = eval_cg_scalar(m_if_ca.group(2), env)
                env["c_a"] = c[3]
            continue

        m_ca_set = re.match(r"^c\.a\s*=\s*(.+)$", stmt)
        if m_ca_set:
            c[3] = eval_cg_scalar(m_ca_set.group(1), env)
            env["c_a"] = c[3]
            continue

        if stmt == "c.rgb = lerp(half3(1.0, 1.0, 1.0), c.rgb, c.a)":
            a = c[3]
            c = [f16(f16(1.0) + a * f16(c[i] - f16(1.0))) for i in range(3)] + [a]
            continue

        m_rgb_mul = re.match(r"^c\.rgb\s*\*=\s*(.+)$", stmt)
        if m_rgb_mul:
            factor = eval_cg_scalar(m_rgb_mul.group(1), env)
            c = [f16(c[0] * factor), f16(c[1] * factor), f16(c[2] * factor), c[3]]
            continue

        m_disc = re.match(r"^if\s*\((.+)\)\s*discard$", stmt)
        if m_disc:
            if eval_cg_bool(m_disc.group(1), env):
                return (0.0, 0.0, 0.0), 0.0, True
            continue

        if stmt == "return c":
            return (c[0], c[1], c[2]), c[3], False

        raise AssertionError(f"Unsupported statement in particles-unlit.frag.cg: {stmt}")

    raise AssertionError("main() ended without return c")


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

        # EFFECT_BUMP with HAS__DistortionBlend declares a float uniform (Vita precision rule)
        # and executes weight -> alpha multiply -> discard -> blend mode -> return in exact order.
        pp_bump = preprocess_cg(src, {"EFFECT_BUMP", "_ALPHABLEND_ON", "HAS__Color", "HAS__DistortionBlend"})
        self.assertIn("uniform float _DistortionBlend;", pp_bump)
        _, stmts_ab = extract_preprocessed_main_stmts(
            src, {"EFFECT_BUMP", "_ALPHABLEND_ON", "HAS__Color", "HAS__DistortionBlend"}
        )
        self.assertEqual(stmts_ab, [
            "half4 c = (half4)tex2D(_MainTex, texcoord) * _Color * color",
            "half w = saturate(c.a - (half)_DistortionBlend)",
            "c.a *= w",
            "if (c.a <= half(0.001)) discard",
            "return c",
        ])

        # Premultiply & opaque branches must run strictly AFTER the EFFECT_BUMP discard.
        _, stmts_pm = extract_preprocessed_main_stmts(
            src, {"EFFECT_BUMP", "_ALPHAPREMULTIPLY_ON", "HAS__Color", "HAS__DistortionBlend"}
        )
        self.assertEqual(stmts_pm[-2:], ["c.rgb *= c.a", "return c"])
        self.assertLess(stmts_pm.index("if (c.a <= half(0.001)) discard"), stmts_pm.index("c.rgb *= c.a"))

        # Additive / un-keyworded without HAS__Mode must NOT clobber c.a = 1.0 (breaks SrcAlpha Additive blend!).
        _, stmts_add = extract_preprocessed_main_stmts(
            src, {"EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend"}
        )
        self.assertEqual(stmts_add[-2:], ["if (c.a <= half(0.001)) discard", "return c"])

        # Opaque with HAS__Mode gates c.a = half(1.0) on _Mode < 0.5, strictly after EFFECT_BUMP discard.
        _, stmts_op = extract_preprocessed_main_stmts(
            src, {"EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend", "HAS__Mode"}
        )
        self.assertEqual(stmts_op[-2:], ["if (_Mode < 0.5) c.a = half(1.0)", "return c"])
        self.assertLess(stmts_op.index("if (c.a <= half(0.001)) discard"), stmts_op.index("if (_Mode < 0.5) c.a = half(1.0)"))

        # _ALPHATEST_ON clips by _Cutoff; _ALPHAMODULATE_ON lerps RGB toward white by c.a.
        _, stmts_at = extract_preprocessed_main_stmts(src, {"_ALPHATEST_ON", "HAS__Color", "HAS__Cutoff"})
        self.assertIn("clip(c.a - (half)_Cutoff)", stmts_at)
        _, stmts_mod = extract_preprocessed_main_stmts(src, {"_ALPHAMODULATE_ON", "HAS__Color"})
        self.assertIn("c.rgb = lerp(half3(1.0, 1.0, 1.0), c.rgb, c.a)", stmts_mod)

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
        # Exercise the actual !HAS__DistortionBlend (#define _DistortionBlend 0.5) path.
        _, _, disc_low = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.4),
            effect_bump=True, distortion_blend=None,
        )
        self.assertTrue(disc_low)
        rgb, a, disc_hi = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.8),
            effect_bump=True, distortion_blend=None,
        )
        self.assertFalse(disc_hi)
        self.assertAlmostEqual(a, 0.24, delta=0.002)
        dx = dxbc_effect_bump_over_dst((1.0, 0.5, 0.2, 1.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.8), 0.5, dst)
        self.assertRgbClose(blend_over_dst(rgb, a, disc_hi, dst), dx, tol=0.004)

    def test_mutated_shader_weight_or_discard_is_caught(self):
        """Meta-test: inverted weight or flipped discard comparison must fail evaluation."""
        src = CG_PATH.read_text(encoding="utf-8")
        inv_src = src.replace("c.a *= w;", "c.a *= (half(1.0) - w);")
        self.assertNotEqual(inv_src, src)
        _, _, disc_inv = cg_particles_unlit_eval(
            (1.0, 1.0, 1.0, 1.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0, 0.97),
            effect_bump=True, distortion_blend=1.0, source=inv_src,
        )
        self.assertFalse(disc_inv, "inverted weight must reproduce the opaque black quad")

        flip_src = src.replace("if (c.a <= half(0.001)) discard;", "if (c.a >= half(0.001)) discard;")
        self.assertNotEqual(flip_src, src)
        _, _, disc_flip = cg_particles_unlit_eval(
            (1.0, 1.0, 1.0, 1.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0, 0.97),
            effect_bump=True, distortion_blend=1.0, source=flip_src,
        )
        self.assertFalse(disc_flip, "flipped discard comparison must fail to discard pure refraction")

    def test_non_effect_bump_regression(self):
        rgb, a, disc = cg_particles_unlit_eval(
            (0.8, 0.4, 0.2, 0.5), (1.0, 1.0, 1.0, 1.0), (0.5, 1.0, 1.0, 0.5),
            effect_bump=False, mode="_ALPHABLEND_ON",
        )
        self.assertFalse(disc)
        self.assertRgbClose(rgb, (0.4, 0.4, 0.2), tol=0.003)
        self.assertAlmostEqual(a, 0.25, delta=0.002)

    def test_alphatest_alphamodulate_and_additive_preserve_alpha(self):
        # _ALPHATEST_ON clips pixels below _Cutoff and keeps pixels at/above _Cutoff.
        _, _, disc_lo = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 0.3), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="_ALPHATEST_ON", cutoff=0.5,
        )
        self.assertTrue(disc_lo, "_ALPHATEST_ON must clip c.a < _Cutoff")
        rgb_hi, a_hi, disc_hi = cg_particles_unlit_eval(
            (1.0, 0.5, 0.2, 0.7), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="_ALPHATEST_ON", cutoff=0.5,
        )
        self.assertFalse(disc_hi)
        self.assertAlmostEqual(a_hi, 0.7, delta=0.002)

        # _ALPHAMODULATE_ON lerps RGB toward white (1,1,1) as alpha -> 0 so transparent margins don't darken dst.
        rgb_m0, _, disc_m0 = cg_particles_unlit_eval(
            (0.2, 0.4, 0.6, 0.0), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="_ALPHAMODULATE_ON",
        )
        self.assertFalse(disc_m0)
        self.assertRgbClose(rgb_m0, (1.0, 1.0, 1.0), tol=0.002)
        rgb_m5, _, _ = cg_particles_unlit_eval(
            (0.2, 0.4, 0.6, 0.5), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="_ALPHAMODULATE_ON",
        )
        self.assertRgbClose(rgb_m5, (0.6, 0.7, 0.8), tol=0.003)

        # Additive mode (no blend keywords) MUST preserve c.a for SrcAlpha hardware blending.
        _, a_add, disc_add = cg_particles_unlit_eval(
            (1.0, 0.8, 0.4, 0.25), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 0.5),
            effect_bump=False, mode="ADDITIVE",
        )
        self.assertFalse(disc_add)
        self.assertAlmostEqual(a_add, 0.125, delta=0.002)

        # With HAS__Mode: Opaque (_Mode=0) forces c.a = 1.0, while Additive (_Mode=4) preserves c.a!
        _, a_op_mode, _ = cg_particles_unlit_eval(
            (1.0, 0.8, 0.4, 0.25), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="OPAQUE", shader_mode=0.0,
        )
        self.assertAlmostEqual(a_op_mode, 1.0, delta=0.001)
        _, a_add_mode, _ = cg_particles_unlit_eval(
            (1.0, 0.8, 0.4, 0.25), (1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0),
            effect_bump=False, mode="ADDITIVE", shader_mode=4.0,
        )
        self.assertAlmostEqual(a_add_mode, 0.25, delta=0.002)


class ParticlesUnlitPsp2cgcCompileTest(unittest.TestCase):
    def test_psp2cgc_compiles_all_variants_cleanly(self):
        psp2cgc = find_psp2cgc()
        if psp2cgc is None:
            self.skipTest("psp2cgc not available on this host")

        variants = (
            ("base_no_has", ()),
            ("alphablend", ("_ALPHABLEND_ON", "HAS__Color")),
            ("alphatest_has", ("_ALPHATEST_ON", "HAS__Color", "HAS__Cutoff")),
            ("alphatest_default", ("_ALPHATEST_ON", "HAS__Color")),
            ("premult", ("_ALPHAPREMULTIPLY_ON", "HAS__Color")),
            ("modulate", ("_ALPHAMODULATE_ON", "HAS__Color")),
            ("mode_opaque_additive", ("HAS__Color", "HAS__Mode")),
            ("bump_alphablend_has", ("_ALPHABLEND_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_alphablend_no_has", ("_ALPHABLEND_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color")),
            ("bump_alphatest_has", ("_ALPHATEST_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend", "HAS__Cutoff")),
            ("bump_premult_has", ("_ALPHAPREMULTIPLY_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_modulate_has", ("_ALPHAMODULATE_ON", "_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend")),
            ("bump_opaque_has", ("_NORMALMAP", "EFFECT_BUMP", "HAS__Color", "HAS__DistortionBlend", "HAS__Mode")),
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
