"""Tests for Vita AllIn1SpriteShader CHANGECOLOR_ON (slots 1..10) and HSV_ON Cg programs."""

import math
import re
import struct
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CG_DIR = REPO / "recovered" / "cg"
ALLIN1_FRAGS = ("allin1-base.frag.cg", "allin1-distort.frag.cg")


def f16(x: float) -> float:
    """Round a Python float to IEEE-754 binary16 (Cg half)."""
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
    # Stack frames: [parent_active, this_branch_active, any_branch_taken]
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


def dxbc_changecolor(
    tex_rgb,
    vtx_rgb,
    slots,
    *,
    luminosity: float = 0.0,
    before_tint: float = 0.0,
    master_on: bool = True,
):
    """Exact float32 DXBC ps_4_0 evaluation of AllIn1SpriteShader CHANGECOLOR_ON."""
    c = [f32(tex_rgb[i] * vtx_rgb[i]) for i in range(3)]
    if not master_on:
        return tuple(c)
    tint_div = [
        f32(f32(before_tint) * f32(max(f32(vtx_rgb[i]), f32(0.0001)) - 1.0) + 1.0)
        for i in range(3)
    ]
    rgb = [f32(c[i] / tint_div[i]) for i in range(3)]
    sat_rgb = [sat(rgb[i]) for i in range(3)]
    lum = sat(
        f32(
            f32(sat_rgb[0] * f32(0.30))
            + f32(sat_rgb[1] * f32(0.59))
            + f32(sat_rgb[2] * f32(0.11))
            + f32(luminosity)
        )
    )
    for target, new_col, tol in slots:
        d = [abs(f32(sat_rgb[i] - f32(target[i]))) for i in range(3)]
        s = min(f32(f32(d[0] + d[1]) + d[2]), 1.0)
        m = f32(f32(1.0 - s) - f32(tol))
        mask = 1.0 if m > 0.0 else 0.0
        rgb = [f32(mask * f32(f32(lum * f32(new_col[i])) - rgb[i]) + rgb[i]) for i in range(3)]
    return tuple(f32(rgb[i] * tint_div[i]) for i in range(3))


def cg_changecolor(
    tex_rgb,
    vtx_rgb,
    slots,
    *,
    luminosity: float = 0.0,
    before_tint: float = 0.0,
    master_on: bool = True,
    hdr_normalize: bool = True,
):
    """Half-precision Cg evaluation matching allin1-base.frag.cg / allin1-distort.frag.cg."""
    c = [f16(f16(tex_rgb[i]) * f16(vtx_rgb[i])) for i in range(3)]
    if not master_on:
        return tuple(c)
    bt = f16(before_tint)
    tint_div = [
        max(f16(f16(1.0) + bt * f16(f16(vtx_rgb[i]) - f16(1.0))), f16(0.0001))
        for i in range(3)
    ]
    rgb = [f16(c[i] / tint_div[i]) for i in range(3)]
    sat_rgb = [sat(rgb[i]) for i in range(3)]
    lum = sat(
        f16(
            f16(sat_rgb[0] * f16(0.30))
            + f16(sat_rgb[1] * f16(0.59))
            + f16(sat_rgb[2] * f16(0.11))
            + f16(luminosity)
        )
    )
    for target, new_col, tol in slots:
        d = [abs(f16(sat_rgb[i] - f16(target[i]))) for i in range(3)]
        m = f16(f16(f16(1.0) - min(f16(f16(d[0] + d[1]) + d[2]), f16(1.0))) - f16(tol))
        if m > 0.0:
            rgb = [f16(lum * f16(new_col[i])) for i in range(3)]
    out = [f16(rgb[i] * tint_div[i]) for i in range(3)]
    if hdr_normalize:
        peak = max(f16(1.0), out[0], out[1], out[2])
        out = [f16(x / peak) for x in out]
    return tuple(out)


def dxbc_hsv(rgb, shift: float, saturation: float, bright: float):
    """Exact float32 DXBC ps_4_0 evaluation of AllIn1SpriteShader HSV_ON."""
    rad = f32(f32(shift) * f32(0.0174532925))
    s = f32(math.sin(rad))
    co = f32(math.cos(rad))
    v = f32(bright)
    sb = f32(f32(saturation) * v)
    u = f32(co * sb)
    w = f32(s * sb)
    r, g, b = (f32(rgb[0]), f32(rgb[1]), f32(rgb[2]))
    m00 = f32(f32(v * f32(0.299) + u * f32(0.701)) + w * f32(0.168))
    m01 = f32(f32(v * f32(0.587) - u * f32(0.587)) + w * f32(0.330))
    m02 = f32(f32(v * f32(0.114) - u * f32(0.114)) - w * f32(0.497))
    m10 = f32(f32(v * f32(0.299) - u * f32(0.299)) - w * f32(0.328))
    m11 = f32(f32(v * f32(0.587) + u * f32(0.413)) + w * f32(0.035))
    m12 = f32(f32(v * f32(0.114) - u * f32(0.114)) + w * f32(0.292))
    m20 = f32(f32(v * f32(0.299) - u * f32(0.300)) + w * f32(1.250))
    m21 = f32(f32(v * f32(0.587) - u * f32(0.588)) - w * f32(1.050))
    m22 = f32(f32(v * f32(0.114) + u * f32(0.886)) - w * f32(0.203))
    return (
        f32(f32(m00 * r + m01 * g) + m02 * b),
        f32(f32(m10 * r + m11 * g) + m12 * b),
        f32(f32(m20 * r + m21 * g) + m22 * b),
    )


def cg_hsv(rgb, shift: float, saturation: float, bright: float, *, hdr_normalize: bool = False):
    """Cg evaluation: float uniform trig/matrix setup, half3 dot products."""
    rad = f32(f32(shift) * f32(0.0174532925))
    s = f32(math.sin(rad))
    co = f32(math.cos(rad))
    v = f32(bright)
    sb = f32(f32(saturation) * v)
    u = f32(co * sb)
    w = f32(s * sb)
    rows = (
        (
            f16(0.299 * v + 0.701 * u + 0.168 * w),
            f16(0.587 * v - 0.587 * u + 0.330 * w),
            f16(0.114 * v - 0.114 * u - 0.497 * w),
        ),
        (
            f16(0.299 * v - 0.299 * u - 0.328 * w),
            f16(0.587 * v + 0.413 * u + 0.035 * w),
            f16(0.114 * v - 0.114 * u + 0.292 * w),
        ),
        (
            f16(0.299 * v - 0.300 * u + 1.250 * w),
            f16(0.587 * v - 0.588 * u - 1.050 * w),
            f16(0.114 * v + 0.886 * u - 0.203 * w),
        ),
    )
    c = (f16(rgb[0]), f16(rgb[1]), f16(rgb[2]))
    out = [f16(f16(f16(row[0] * c[0]) + f16(row[1] * c[1])) + f16(row[2] * c[2])) for row in rows]
    if hdr_normalize:
        peak = max(f16(1.0), out[0], out[1], out[2])
        out = [f16(x / peak) for x in out]
    return tuple(out)


class AllIn1ChangeColorHsvSourceTest(unittest.TestCase):
    def test_balanced_preprocessor_and_stage_order(self):
        for fn in ALLIN1_FRAGS:
            text = (CG_DIR / fn).read_text(encoding="utf-8")
            depth = 0
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("#if"):
                    depth += 1
                elif s.startswith("#endif"):
                    depth -= 1
                self.assertGreaterEqual(depth, 0, f"{fn}: negative #if depth")
            self.assertEqual(depth, 0, f"{fn}: unbalanced #if/#endif")

            main_body = text.split("half4 main(", 1)[1]
            # Verify exact DXBC pipeline order in main():
            # raw * color -> CHANGECOLOR_ON -> GREYSCALE_ON -> HITEFFECT_ON -> GRADIENT_ON -> HSV_ON -> FADE_ON -> GLOW_ON -> _Alpha -> _Color -> hdrPeak
            ordered_markers = [
                "half4 c = raw * color;",
                "#ifdef CHANGECOLOR_ON",
                "#ifdef GREYSCALE_ON",
                "#ifdef HITEFFECT_ON",
                "#ifdef GRADIENT_ON",
                "#ifdef HSV_ON",
                "#ifdef FADE_ON",
                "#ifdef GLOW_ON",
                "c.a *= (half)_Alpha;",
                "c *= (half4)_Color;",
                "half hdrPeak =",
            ]
            positions = [main_body.find(m) for m in ordered_markers]
            for m, pos in zip(ordered_markers, positions):
                self.assertGreaterEqual(pos, 0, f"{fn}: missing stage marker {m!r}")
            self.assertEqual(positions, sorted(positions), f"{fn}: pipeline stages out of DXBC order")

    def test_zero_overhead_when_changecolor_and_hsv_disabled(self):
        for fn in ALLIN1_FRAGS:
            text = (CG_DIR / fn).read_text(encoding="utf-8")
            base_defs = {"HAS__Color", "HAS__Alpha"}
            pp = preprocess_cg(text, base_defs)
            for forbidden in (
                "_ColorChange",
                "_ChangeColorBeforeTint",
                "apply_cc",
                "_HsvShift",
                "_HsvSaturation",
                "_HsvBright",
                "hsvRad",
                "hdrPeak",
            ):
                self.assertNotIn(forbidden, pp, f"{fn}: base variant leaked {forbidden}")

    def test_master_gate_blocks_orphan_slot_defines(self):
        """Ruby_Red / Ruby_Dark have CHANGECOLOR2_ON.. without CHANGECOLOR_ON and must NOT swap."""
        orphan_defs = {
            "HAS__Color",
            "HAS__Alpha",
            "CHANGECOLOR1_ON",
            "CHANGECOLOR2_ON",
            "CHANGECOLOR3_ON",
            "HAS__ColorChangeTarget",
            "HAS__ColorChangeNewCol",
            "HAS__ColorChangeTolerance",
            "HAS__ColorChangeTarget2",
            "HAS__ColorChangeNewCol2",
            "HAS__ColorChangeTolerance2",
        }
        for fn in ALLIN1_FRAGS:
            pp = preprocess_cg((CG_DIR / fn).read_text(encoding="utf-8"), orphan_defs)
            self.assertNotIn("apply_cc", pp, f"{fn}: orphan slot defines leaked apply_cc without CHANGECOLOR_ON")
            self.assertNotIn("_ColorChangeTarget", pp, f"{fn}: orphan slot defines declared uniforms")

    def test_slot_gating_and_naming_conventions(self):
        """Slot 1 is unsuffixed (_ColorChangeTarget); slots 2..10 are suffixed; sparse slots (Explosion) work."""
        explosion_defs = {
            "CHANGECOLOR_ON",
            "CHANGECOLOR2_ON",
            "CHANGECOLOR3_ON",
            "HAS__ColorChangeLuminosity",
            "HAS__ChangeColorBeforeTint",
            "HAS__ColorChangeTarget2",
            "HAS__ColorChangeNewCol2",
            "HAS__ColorChangeTolerance2",
            "HAS__ColorChangeTarget3",
            "HAS__ColorChangeNewCol3",
            "HAS__ColorChangeTolerance3",
            "HAS__Color",
            "HAS__Alpha",
        }
        for fn in ALLIN1_FRAGS:
            pp = preprocess_cg((CG_DIR / fn).read_text(encoding="utf-8"), explosion_defs)
            self.assertNotIn("_ColorChangeTarget,", pp)
            self.assertNotIn("_ColorChangeTarget;", pp)
            self.assertIn("_ColorChangeTarget2", pp)
            self.assertIn("_ColorChangeTarget3", pp)
            self.assertNotIn("_ColorChangeTarget4", pp)
            self.assertIn("hdrPeak", pp)

        # Verify all 10 slots can be enabled together and use exact Radical HAS_ uniform names.
        all10_defs = {
            "CHANGECOLOR_ON",
            "HAS__ColorChangeLuminosity",
            "HAS__ChangeColorBeforeTint",
        }
        for n in range(1, 11):
            sfx = "" if n == 1 else str(n)
            all10_defs |= {
                f"CHANGECOLOR{n}_ON",
                f"HAS__ColorChangeTarget{sfx}",
                f"HAS__ColorChangeNewCol{sfx}",
                f"HAS__ColorChangeTolerance{sfx}",
            }
        for fn in ALLIN1_FRAGS:
            pp = preprocess_cg((CG_DIR / fn).read_text(encoding="utf-8"), all10_defs)
            self.assertEqual(pp.count("ccRgb = apply_cc("), 10, f"{fn}: expected 10 apply_cc calls")

    def test_hsv_has_guards_and_hdr_peak(self):
        hsv_defs = {"HSV_ON", "HAS__HsvShift", "HAS__HsvSaturation", "HAS__HsvBright", "HAS__Color", "HAS__Alpha"}
        hsv_no_has = {"HSV_ON", "HAS__Color", "HAS__Alpha"}
        for fn in ALLIN1_FRAGS:
            text = (CG_DIR / fn).read_text(encoding="utf-8")
            pp = preprocess_cg(text, hsv_defs)
            for u in ("uniform float _HsvShift;", "uniform float _HsvSaturation;", "uniform float _HsvBright;"):
                self.assertIn(u, pp, f"{fn}: missing {u}")
            self.assertIn("hdrPeak", pp, f"{fn}: HSV_ON missing hdrPeak guard")

            pp_fallback = preprocess_cg(text, hsv_no_has)
            self.assertIn("#define _HsvShift 0.0", pp_fallback)
            self.assertIn("#define _HsvSaturation 1.0", pp_fallback)
            self.assertIn("#define _HsvBright 1.0", pp_fallback)


class AllIn1ChangeColorHsvMathParityTest(unittest.TestCase):
    def assertRgbClose(self, a, b, tol=0.003, msg=""):
        for ch, va, vb in zip("RGB", a, b):
            self.assertAlmostEqual(va, vb, delta=tol, msg=f"{msg} channel {ch}: {a} vs {b}")

    def test_ruby_purple_blue_green_yellow_mirror_swaps(self):
        """Verify MirrorRoom Ruby reflections swap red cape to exact purple/blue/green/yellow."""
        ruby_targets = (
            (0.7961, 0.0, 0.0),
            (0.5843, 0.0627, 0.0627),
            (0.3922, 0.0784, 0.0784),
        )
        materials = {
            "Ruby_Purple": (
                (0.7708, 0.45, 1.0),
                (0.6037, 0.3328, 0.7961),
                (0.4375, 0.21, 0.6),
            ),
            "Ruby_Blue": (
                (0.5834, 0.8246, 0.831),
                (0.3857, 0.5909, 0.598),
                (0.2524, 0.4107, 0.42),
            ),
            "Ruby_Green": (
                (0.5669, 0.773, 0.4677),
                (0.3667, 0.55, 0.275),
                (0.2761, 0.4235, 0.2024),
            ),
            "Ruby_Yellow": (
                (1.0, 0.7636, 0.043),
                (0.702, 0.5187, 0.0147),
                (0.545, 0.3815, 0.0),
            ),
        }
        for mat_name, new_cols in materials.items():
            slots = [(t, nc, 0.97) for t, nc in zip(ruby_targets, new_cols)]
            for idx, (px, want_nc) in enumerate(zip(ruby_targets, new_cols)):
                dx = dxbc_changecolor(px, (1.0, 1.0, 1.0), slots, luminosity=1.0, before_tint=0.0)
                cg = cg_changecolor(px, (1.0, 1.0, 1.0), slots, luminosity=1.0, before_tint=0.0)
                self.assertRgbClose(cg, dx, tol=0.002, msg=f"{mat_name} slot {idx + 1} DXBC parity")
                self.assertRgbClose(cg, want_nc, tol=0.002, msg=f"{mat_name} slot {idx + 1} swapped color")
            # Non-matching skin pixel must remain untouched
            skin = (1.0, 0.8471, 0.749)
            dx_skin = dxbc_changecolor(skin, (1.0, 1.0, 1.0), slots, luminosity=1.0, before_tint=0.0)
            cg_skin = cg_changecolor(skin, (1.0, 1.0, 1.0), slots, luminosity=1.0, before_tint=0.0)
            self.assertRgbClose(cg_skin, dx_skin, tol=0.002, msg=f"{mat_name} non-matching skin pixel")
            self.assertRgbClose(cg_skin, skin, tol=0.002, msg=f"{mat_name} skin pixel untouched")

    def test_changecolor_before_tint_and_luminosity(self):
        slots = [((0.8, 0.0, 0.0), (0.2, 0.5, 1.0), 0.95)]
        # With before_tint=1.0, vertex color is divided out before target match and re-applied after!
        tex = (0.8, 0.0, 0.0)
        vtx = (0.5, 0.25, 0.8)
        dx_bt1 = dxbc_changecolor(tex, vtx, slots, luminosity=1.0, before_tint=1.0)
        cg_bt1 = cg_changecolor(tex, vtx, slots, luminosity=1.0, before_tint=1.0)
        self.assertRgbClose(cg_bt1, dx_bt1, tol=0.002, msg="before_tint=1")
        # Expected: newCol (0.2, 0.5, 1.0) * vtx (0.5, 0.25, 0.8) = (0.1, 0.125, 0.8)
        self.assertRgbClose(cg_bt1, (0.1, 0.125, 0.8), tol=0.002, msg="before_tint=1 re-applies vertex tint")

        # With before_tint=0.0, tex*vtx = (0.4, 0.0, 0.0) does NOT match target (0.8, 0.0, 0.0) at tol=0.95!
        dx_bt0 = dxbc_changecolor(tex, vtx, slots, luminosity=1.0, before_tint=0.0)
        cg_bt0 = cg_changecolor(tex, vtx, slots, luminosity=1.0, before_tint=0.0)
        self.assertRgbClose(cg_bt0, dx_bt0, tol=0.002, msg="before_tint=0")
        self.assertRgbClose(cg_bt0, (0.4, 0.0, 0.0), tol=0.002, msg="before_tint=0 no match")

        # Zero vertex tint must not produce NaN (guarded by max(color.rgb, 0.0001)).
        cg_zero = cg_changecolor(tex, (0.0, 0.0, 0.0), slots, luminosity=1.0, before_tint=1.0)
        self.assertTrue(all(math.isfinite(x) for x in cg_zero))

        # Luminosity = 0.0 (e.g. Crow): output scales by dot(satRgb, (0.30, 0.59, 0.11)).
        crow_px = (0.9059, 0.6784, 0.2353)
        crow_slots = [(crow_px, (0.8491, 0.8491, 0.8491), 0.92)]
        dx_l0 = dxbc_changecolor(crow_px, (1.0, 1.0, 1.0), crow_slots, luminosity=0.0)
        cg_l0 = cg_changecolor(crow_px, (1.0, 1.0, 1.0), crow_slots, luminosity=0.0)
        expected_lum = 0.9059 * 0.30 + 0.6784 * 0.59 + 0.2353 * 0.11
        self.assertRgbClose(cg_l0, dx_l0, tol=0.002, msg="luminosity=0 DXBC parity")
        self.assertRgbClose(cg_l0, (expected_lum * 0.8491,) * 3, tol=0.002, msg="luminosity=0 scaling")

    def test_changecolor_master_gate_off_and_sequential_precedence(self):
        slots = [
            ((0.8, 0.0, 0.0), (0.0, 0.8, 0.0), 0.9),
            ((0.0, 0.8, 0.0), (0.0, 0.0, 0.8), 0.9),
        ]
        # Master gate off: no swap even when slots match
        self.assertRgbClose(
            cg_changecolor((0.8, 0.0, 0.0), (1.0, 1.0, 1.0), slots, luminosity=1.0, master_on=False),
            (0.8, 0.0, 0.0),
            tol=0.002,
        )
        # Slot 1 outputs (0, 0.8, 0) which equals slot 2's target, but slot 2 matches against ORIGINAL satRgb (0.8, 0, 0)!
        dx = dxbc_changecolor((0.8, 0.0, 0.0), (1.0, 1.0, 1.0), slots, luminosity=1.0, master_on=True)
        cg = cg_changecolor((0.8, 0.0, 0.0), (1.0, 1.0, 1.0), slots, luminosity=1.0, master_on=True)
        self.assertRgbClose(cg, dx, tol=0.002)
        self.assertRgbClose(cg, (0.0, 0.8, 0.0), tol=0.002, msg="slot 2 must compare original satRgb, not slot 1 output")

    def test_explosion_slots_2_3_and_hdr_hue_preservation(self):
        """Explosion uses slots 2-3 without slot 1, and slot 2 has HDR newCol (4.0, 0.8717, 0.0)."""
        explosion_slots = [
            ((1.0, 0.7608, 0.2588), (4.0, 0.8717, 0.0), 0.9),
            ((0.4, 0.3294, 0.298), (0.7547, 0.6563, 0.5589), 0.9),
        ]
        # Slot 1 pixel (0.9333, 0.4431, 0.1843) must NOT be swapped since slot 1 is off
        slot1_px = (0.9333, 0.4431, 0.1843)
        cg_s1 = cg_changecolor(slot1_px, (1.0, 1.0, 1.0), explosion_slots, luminosity=0.0)
        self.assertRgbClose(cg_s1, slot1_px, tol=0.002, msg="Explosion slot 1 disabled")

        # Slot 2 HDR pixel: DXBC produces HDR (3.11, 0.68, 0.0); Vita hdrPeak preserves exact 0.8717/4.0 hue ratio!
        slot2_px = (1.0, 0.7608, 0.2588)
        dx_hdr = dxbc_changecolor(slot2_px, (1.0, 1.0, 1.0), explosion_slots, luminosity=0.0)
        self.assertGreater(dx_hdr[0], 3.0)
        cg_norm = cg_changecolor(slot2_px, (1.0, 1.0, 1.0), explosion_slots, luminosity=0.0, hdr_normalize=True)
        self.assertAlmostEqual(cg_norm[0], 1.0, delta=0.002)
        self.assertAlmostEqual(cg_norm[1] / cg_norm[0], 0.8717 / 4.0, delta=0.002, msg="HDR hue ratio preserved")
        self.assertAlmostEqual(cg_norm[2], 0.0, delta=0.001)

    def test_hsv_dxbc_parity_and_edge_cases(self):
        sample_colors = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
            (0.7961, 0.25, 0.45),
            (0.5, 0.5, 0.5),
            (1.0, 1.0, 1.0),
        )
        # Identity, Rock (shift=42), hue wraps (0/360/720, -180/180), Ruby_Dark (sat=0, bright=0.47),
        # Ruby_Death/Ruby_ReversalDark (sat=0, bright=2.0), RubiniteTransform (sat=2.0, bright=0.98)
        params = (
            (0.0, 1.0, 1.0),
            (360.0, 1.0, 1.0),
            (720.0, 1.0, 1.0),
            (42.0, 1.0, 1.0),
            (120.0, 1.0, 1.0),
            (180.0, 1.0, 1.0),
            (-180.0, 1.0, 1.0),
            (240.0, 1.0, 1.0),
            (180.0, 0.0, 0.47),
            (180.0, 0.0, 2.0),
            (0.0, 2.0, 0.98),
            (90.0, 1.5, 1.5),
        )
        for shift, sat_v, bright in params:
            for col in sample_colors:
                dx = dxbc_hsv(col, shift, sat_v, bright)
                cg = cg_hsv(col, shift, sat_v, bright, hdr_normalize=False)
                self.assertRgbClose(cg, dx, tol=0.004, msg=f"HSV({shift},{sat_v},{bright}) on {col}")

        # Hue wrap equivalence: 0 == 360 == 720, and 180 == -180
        for col in sample_colors:
            self.assertRgbClose(cg_hsv(col, 0.0, 1.0, 1.0), cg_hsv(col, 360.0, 1.0, 1.0), tol=0.002)
            self.assertRgbClose(cg_hsv(col, 0.0, 1.0, 1.0), cg_hsv(col, 720.0, 1.0, 1.0), tol=0.002)
            self.assertRgbClose(cg_hsv(col, 180.0, 1.0, 1.0), cg_hsv(col, -180.0, 1.0, 1.0), tol=0.002)

        # Ruby_Dark (sat=0, bright=0.47) and Ruby_ReversalDark (sat=0, bright=2.0) greyscale luminance
        for bright in (0.47, 2.0):
            col = (0.7961, 0.2, 0.1)
            lum = (0.299 * col[0] + 0.587 * col[1] + 0.114 * col[2]) * bright
            cg = cg_hsv(col, 180.0, 0.0, bright, hdr_normalize=False)
            self.assertRgbClose(cg, (lum, lum, lum), tol=0.003)

        # HDR bright > 1 hue preservation on saturated color vs greyscale clamp equivalence
        cg_bright_color = cg_hsv((0.8, 0.2, 0.1), 0.0, 1.0, 2.0, hdr_normalize=True)
        self.assertAlmostEqual(cg_bright_color[0], 1.0, delta=0.002)
        self.assertAlmostEqual(cg_bright_color[1] / cg_bright_color[0], 0.2 / 0.8, delta=0.005)
        cg_bright_grey = cg_hsv((0.8, 0.8, 0.8), 180.0, 0.0, 2.0, hdr_normalize=True)
        self.assertRgbClose(cg_bright_grey, (1.0, 1.0, 1.0), tol=0.002)


if __name__ == "__main__":
    unittest.main()
