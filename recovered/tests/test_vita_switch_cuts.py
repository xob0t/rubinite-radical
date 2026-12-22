"""Unit tests for VitaSwitchCuts.ShouldRedrawLightMask motion-threshold rules."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

HARNESS = r"""
using System;
using RubCompat;

static class Harness
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        // First render always draws (production VitaSwitchCuts.ShouldRedrawLightMask).
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(10, -1, 2, false, 0f, 0f, 0f, 0f, 1.0f), "first frame draws");
        // Smooth panning under snap threshold (1.0 world unit) respects every=2 cadence.
        Assert(!VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 0.15f, -0.08f, 0f, 0.02f, 1.0f), "smooth pan skipped on odd frame");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, false, 0.15f, -0.08f, 0f, 0.02f, 1.0f), "smooth pan draws on cadence frame");
        // Large camera cut/teleport (>1.0 unit) or zoom jump (>0.25) forces immediate off-cadence redraw.
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 1.2f, 0f, 0f, 0f, 1.0f), "camera jump redraws immediately");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 0f, 0f, 0f, 0.30f, 1.0f), "zoom jump redraws immediately");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, true, 0f, 0f, 0f, 0f, 1.0f), "RT resize redraws immediately");
        // Legacy snap=0 redraws on any sub-pixel pan.
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 0.001f, 0f, 0f, 0f, 0f), "snap=0 redraws on sub-pixel motion");
        Assert(!VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 0f, 0f, 0f, 0f, 0f), "snap=0 skips still camera");
        // Paused (Time.timeScale == 0): uses bounded refresh cadence (PausedLightMaskEvery=6) when still and not slicing,
        // redraws immediately on first frame, target/mask/RT change, or camera move, and preserves normal cadence during active slices.
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(10, -1, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, false), "paused first frame draws");
        Assert(!VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, false), "paused still camera skips on normal cadence frame");
        Assert(!VitaSwitchCuts.ShouldRedrawLightMask(15, 10, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, false), "paused still camera skips before bounded refresh");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(16, 10, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, false), "paused still camera refreshes at bounded interval");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, true, 0f, 0f, 0f, 0f, 1.0f, true, false), "paused target/mask/RT change redraws immediately");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, false, 0.01f, 0f, 0f, 0f, 1.0f, true, false), "paused camera move redraws");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, false, 0f, 0f, 0f, 0.01f, 1.0f, true, false), "paused ortho zoom change redraws");
        Assert(!VitaSwitchCuts.ShouldRedrawLightMask(11, 10, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, true), "paused active slice keeps normal odd-frame skip");
        Assert(VitaSwitchCuts.ShouldRedrawLightMask(12, 10, 2, false, 0f, 0f, 0f, 0f, 1.0f, true, true), "paused active slice keeps normal every=2 cadence");

        // FireFXController seed-in-color.r, _YStretch-in-color.g & MPB clear math.
        Assert(Math.Abs(VitaSwitchCuts.ComputeFireColorRedForSeed(1.37f, 0f) - 2.37f) < 1e-5f, "seed with baseSeed=0 -> 1 + seed");
        Assert(Math.Abs((0.4f + VitaSwitchCuts.ComputeFireColorRedForSeed(1.37f, 0.4f)) - 2.37f) < 1e-5f, "baseSeed + color.r == 1 + seed");
        Assert(VitaSwitchCuts.CanPackFireYStretchInColor(1.22f), "positive baseYStretch can pack");
        Assert(!VitaSwitchCuts.CanPackFireYStretchInColor(0f), "zero baseYStretch rejected");
        Assert(!VitaSwitchCuts.CanPackFireYStretchInColor(1e-5f), "tiny baseYStretch <= 1e-4 rejected");
        Assert(!VitaSwitchCuts.CanPackFireYStretchInColor(-1f), "negative baseYStretch rejected");
        Assert(!VitaSwitchCuts.CanPackFireYStretchInColor(float.NaN), "NaN baseYStretch rejected");
        Assert(!VitaSwitchCuts.CanPackFireYStretchInColor(float.PositiveInfinity), "Inf baseYStretch rejected");
        Assert(Math.Abs(VitaSwitchCuts.ComputeFireColorGreenForYStretch(1.22f, 1.22f) - 1.0f) < 1e-5f, "steady _YStretch -> color.g = 1.0");
        Assert(Math.Abs(VitaSwitchCuts.ComputeFireColorGreenForYStretch(3.0f, 1.22f) - (3.0f / 1.22f)) < 1e-5f, "ramping _YStretch -> value / baseYStretch");
        Assert(Math.Abs(VitaSwitchCuts.ComputeFireColorGreenForYStretch(2.5f, 0f) - 1.0f) < 1e-5f, "degenerate baseYStretch -> safe fallback 1.0");
        // Default unhooked white sprite (color.g == 1.0) reproduces exact _YStretch = baseYStretch.
        Assert(Math.Abs(VitaSwitchCuts.DecodeFireYStretchFromColorGreen(1.0f, 1.22f) - 1.22f) < 1e-5f, "default white color.g=1.0 -> exact baseYStretch");
        // Round-trip encode/decode across FireFXController's [1.22 .. 3.0] animation range.
        float enc = VitaSwitchCuts.ComputeFireColorGreenForYStretch(2.45f, 1.22f);
        Assert(Math.Abs(VitaSwitchCuts.DecodeFireYStretchFromColorGreen(enc, 1.22f) - 2.45f) < 1e-5f, "round-trip _YStretch via color.g");
        Assert(VitaSwitchCuts.ShouldClearFireYStretchMpb(1.22f, 1.22f), "settled _YStretch clears MPB");
        Assert(VitaSwitchCuts.ShouldClearFireYStretchMpb(1.22005f, 1.22f), "within epsilon clears MPB");
        Assert(!VitaSwitchCuts.ShouldClearFireYStretchMpb(2.5f, 1.22f), "ramping _YStretch keeps MPB");

        // Analytic fire quad cropping (VitaSwitchFireCropRules.cs).
        float u0, v0, u1, v1;
        // GhostLevel Phase 2 FireOnGround prefab: _Size=(0.55,0.80), _Offset=(0,0.39), _CircleMaskOffset=(0,-0.90), _YStretch=1.22..3.0.
        Assert(VitaSwitchCuts.ComputeFireCropUvRect(
            0.55f, 0.80f, 1.0f, 1.0f, 0f, 0.39f, 0f, -0.90f, 0f,
            1.22f, 3.0f, 1.0f, 1.30f, 100f, out u0, out v0, out u1, out v1), "FireOnGround crops");
        float areaGround = (u1 - u0) * (v1 - v0);
        Assert(areaGround < 0.65f && areaGround > 0.55f, "FireOnGround area ~0.62, got " + areaGround);
        Assert(u0 < 0.21f && u1 > 0.80f, "FireOnGround u-bounds conservative");
        // Memory3_MazeFire: flame confined to ~13% of quad -> crops under 20% area.
        Assert(VitaSwitchCuts.ComputeFireCropUvRect(
            0.19f, 0.26f, 1.27f, 1.03f, 0f, -0.15f, 0f, -0.70f, 0f,
            1.28f, 3.0f, 1.05f, 1.27f, 180f, out u0, out v0, out u1, out v1), "Memory3_MazeFire crops");
        float areaMaze = (u1 - u0) * (v1 - v0);
        Assert(areaMaze < 0.22f && areaMaze > 0.12f, "Memory3_MazeFire area in expected tight range, got " + areaMaze);
        Assert(u0 < 0.38f && u1 > 0.62f && v0 < 0.42f && v1 > 0.99f, "Memory3_MazeFire covers full flame");

        // Memory3_Fire (Cut3, animated by FireFXController up to _YStretch=3.0).
        Assert(VitaSwitchCuts.ComputeFireCropUvRect(
            0.19f, 0.26f, 1.27f, 1.03f, 0f, -0.15f, 0f, -0.65f, 0f,
            1.22f, 3.0f, 1.08f, 1.30f, 100f, out u0, out v0, out u1, out v1), "Memory3_Fire crops");
        Assert((u1 - u0) * (v1 - v0) < 0.25f, "Memory3_Fire area < 0.25");

        // Non-zero _Angle must NOT crop.
        Assert(!VitaSwitchCuts.ComputeFireCropUvRect(
            0.19f, 0.26f, 1.27f, 1.03f, 0f, -0.15f, 0f, -0.70f, 15f,
            1.28f, 3.0f, 1.05f, 1.27f, 180f, out u0, out v0, out u1, out v1), "rotated fire rejected");

        // Wide ground fire (>= 0.70 area) stays uncropped.
        Assert(!VitaSwitchCuts.ComputeFireCropUvRect(
            0.96f, 0.86f, 0.93f, 1.0f, 0f, 0.39f, 0f, -0.91f, 0f,
            1.44f, 3.0f, 1.31f, 1.30f, 100f, out u0, out v0, out u1, out v1), "wide ground fire stays uncropped");

        // Cropped Sprite rect & un-clamped pivot preserve exact world bounds & UVs.
        float rx, ry, rw, rh, px, py;
        Assert(VitaSwitchCuts.ComputeCroppedSpriteRectAndPivot(
            256, 256, 0.5f, 0.5f, 0.35f, 0.40f, 0.65f, 1.0f,
            out rx, out ry, out rw, out rh, out px, out py), "rect & pivot valid");
        Assert(rx >= 0f && ry >= 0f && rx + rw <= 256.001f && ry + rh <= 256.001f, "subRect inside texture");
        float ppu = 100f;
        float origW = 256f / ppu, origH = 256f / ppu;
        float x0 = -px * (rw / ppu);
        float y0 = -py * (rh / ppu);
        float x1 = x0 + (rw / ppu);
        float y1 = y0 + (rh / ppu);
        Assert(Math.Abs(x0 - (rx / 256f - 0.5f) * origW) < 1e-4f, "x0 matches original world quad");
        Assert(Math.Abs(x1 - ((rx + rw) / 256f - 0.5f) * origW) < 1e-4f, "x1 matches original world quad");
        Assert(Math.Abs(y0 - (ry / 256f - 0.5f) * origH) < 1e-4f, "y0 matches original world quad");
        Assert(Math.Abs(y1 - ((ry + rh) / 256f - 0.5f) * origH) < 1e-4f, "y1 matches original world quad");
        // Verify un-clamped pivot works when origin (0.5) lies outside [v0..v1] (e.g. v0=0.60..1.00 -> py < 0).
        Assert(VitaSwitchCuts.ComputeCroppedSpriteRectAndPivot(
            256, 256, 0.5f, 0.5f, 0.35f, 0.60f, 0.65f, 1.0f,
            out rx, out ry, out rw, out rh, out px, out py), "off-origin pivot valid");
        Assert(py < 0f, "pivot can be negative (unclamped)");
        Assert(Math.Abs((-py * (rh / ppu)) - (ry / 256f - 0.5f) * origH) < 1e-4f, "negative pivot preserves y0");

        // GameOverEffect single-render culling mask math (matches Rubinite Main Camera 0x07fb6fdf & EffectCamera 0xe7fb6ddf).
        int mainMask = 0x07fb6fdf;
        int effectMask = unchecked((int)0xe7fb6ddf);
        int targetMask = VitaSwitchCuts.ComputeGameOverSingleRenderMask(mainMask, effectMask);
        Assert(targetMask == 0x200, "Main Camera should keep only Enemy layer (0x200), got 0x" + targetMask.ToString("x"));
        Assert(VitaSwitchCuts.ComputeGameOverRestoreMask(targetMask, mainMask, targetMask) == mainMask,
            "normal restore returns exact mainMaskOrigin");
        Assert(VitaSwitchCuts.ComputeGameOverRestoreMask(mainMask, mainMask, targetMask) == mainMask,
            "restore when already at origin returns mainMaskOrigin");
        // External script toggles layer 10 (0x400) while single-render is active -> restore preserves the toggle.
        int toggledCur = targetMask | 0x400;
        int restored = VitaSwitchCuts.ComputeGameOverRestoreMask(toggledCur, mainMask, targetMask);
        Assert(restored == (mainMask ^ 0x400), "external layer toggle preserved on restore");

        // CinemachineCullingMask logical mask resolution during Game Over single-render:
        // Main Camera's actual cullingMask is narrowed to 0x200 (Enemy only), stripping Layer 0 (Default)
        // and Layer 25 (Cinemachine). Cinemachine must still see logical mask 0x07fb6fdf (Layers 0 & 25 set).
        int cmMainLogical = VitaSwitchCuts.ComputeGameOverCinemachineMask(true, targetMask, mainMask, targetMask);
        Assert(cmMainLogical == mainMask, "Cinemachine sees logical mainMask 0x07fb6fdf, got 0x" + cmMainLogical.ToString("x"));
        Assert((cmMainLogical & (1 << 0)) != 0, "Layer 0 (Default) restored for CM vcam ForGameOver");
        Assert((cmMainLogical & (1 << 25)) != 0, "Layer 25 (Cinemachine) restored for CM_Main");
        // External toggle while active is reflected in Cinemachine's logical mask too.
        int cmMainToggled = VitaSwitchCuts.ComputeGameOverCinemachineMask(true, toggledCur, mainMask, targetMask);
        Assert(cmMainToggled == (mainMask ^ 0x400), "Cinemachine logical mask preserves external toggle");
        // After KeepSingleRender folds external toggle into origin and re-applies targetMask:
        int cmMainAfterKeep = VitaSwitchCuts.ComputeGameOverCinemachineMask(true, targetMask, mainMask ^ 0x400, targetMask);
        Assert(cmMainAfterKeep == (mainMask ^ 0x400), "Cinemachine logical mask tracks KeepSingleRender origin update");
        // Unrelated camera (e.g., EffectCamera) or post-restore Main Camera returns raw cullingMask untouched.
        Assert(VitaSwitchCuts.ComputeGameOverCinemachineMask(false, effectMask, mainMask, targetMask) == effectMask,
            "unrelated camera cullingMask untouched");
        Assert(VitaSwitchCuts.ComputeGameOverCinemachineMask(false, mainMask, 0, 0) == mainMask,
            "post-restore Main Camera cullingMask untouched");

        Console.WriteLine("VITA_SWITCH_CUTS_UNIT_OK");
        return 0;
    }
}
"""


class VitaSwitchCutsTest(unittest.TestCase):
    def test_source_and_rules(self):
        src = (REPO / "recovered" / "compat" / "VitaSwitchCuts.cs").read_text(encoding="utf-8")
        self.assertIn("RUBINITE_LIGHTMASK_SNAP", src)
        self.assertIn("RUBINITE_FIRE_CROP", src)
        self.assertIn("RUBINITE_FIRE_BATCH", src)
        self.assertIn("FireSetFloat(", src)
        self.assertIn("FireGetFloat(", src)
        self.assertIn("FireOnEnable(", src)
        self.assertIn("FireShouldSkipUpdate(", src)
        self.assertIn("FireLateUpdate(", src)
        self.assertIn("FireSetSeedStart(", src)
        self.assertIn("GetComponent<MaterialPropertyAnimator>()", src)
        self.assertIn("GetComponent<SpriteFlasher>()", src)
        self.assertIn("TryCropFireSprite(", src)
        fbn_v = (REPO / "recovered" / "cg" / "fire-baked-noise.vert.cg").read_text(encoding="utf-8")
        fbn_f = (REPO / "recovered" / "cg" / "fire-baked-noise.frag.cg").read_text(encoding="utf-8")
        fire_v = (REPO / "recovered" / "cg" / "fire.vert.cg").read_text(encoding="utf-8")
        fire_f = (REPO / "recovered" / "cg" / "fire.frag.cg").read_text(encoding="utf-8")
        self.assertIn("o_srgb = float4(lin_to_srgb(_Color.rgb), color.y);", fbn_v)
        self.assertIn("_YStretch * srgb.w", fbn_f)
        self.assertIn("o_uv1 = float4(texcoord1.xyz, color.y);", fire_v)
        self.assertIn("_YStretch * uv1.w", fire_f)
        self.assertIn("bool paused = Time.timeScale <= 0f;", src)
        self.assertIn("bool sliceActive = SliceScreenCore.IsSliceActive;", src)
        self.assertIn("cullingMask != st.LastCullingMask", src)
        self.assertIn("paused && !st.LastPaused", src)
        self.assertIn("rt.IsCreated()", src)
        self.assertIn("!ReferenceEquals(rt, st.LastTarget)", src)
        self.assertIn("CropFireSprites(", src)
        self.assertIn("ShouldRedrawLightMask(", src)
        self.assertIn("st.LastPos = pos;", src)
        self.assertIn("RUBINITE_GAMEOVER_SINGLE_RENDER", src)
        self.assertIn("GameOverApplySingleRender(", src)
        self.assertIn("GameOverKeepSingleRender(", src)
        self.assertIn("GameOverRestoreSingleRender(", src)
        self.assertIn("CinemachineCullingMask(", src)
        self.assertIn("s_GameOverMainCam", src)
        self.assertIn("!effectCamera.isActiveAndEnabled", src)
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "t.cs"
            exe = Path(td) / "t.exe"
            cs.write_text(HARNESS, encoding="utf-8")
            rules_cs = REPO / "recovered" / "compat" / "VitaSwitchFireCropRules.cs"
            r = subprocess.run(
                [str(csc), "-nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"-out:{exe}", str(rules_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("VITA_SWITCH_CUTS_UNIT_OK", r2.stdout)

    def test_prop_id_cache_and_focus_transition_states(self):
        arena_src = (REPO / "recovered" / "compat" / "VitaArenaScriptCuts.cs").read_text(encoding="utf-8")
        self.assertIn("RUBINITE_ARENA_PROP_ID", arena_src)
        self.assertIn("GetCachedPropertyId(", arena_src)
        self.assertIn("SetMaterialFloatCached(", arena_src)
        self.assertIn("SetMaterialTextureCached(", arena_src)
        self.assertIn("SetMaterialVectorCached(", arena_src)
        self.assertIn("SetMaterialMatrixCached(", arena_src)
        boss_src = (REPO / "recovered" / "compat" / "VitaBossScriptCuts.cs").read_text(encoding="utf-8")
        self.assertIn("IsFocusIconTransitionState(", boss_src)
        hot_src = (REPO / "recovered" / "compat" / "VitaHotScriptCuts.cs").read_text(encoding="utf-8")
        self.assertIn("HandleSortOrderSetterParticleSet(", hot_src)

        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        prop_driver = r"""
using System;
using System.Collections.Generic;

namespace UnityEngine
{
    public static class Shader
    {
        public static int PropertyToIdCalls;
        static readonly Dictionary<string, int> s_Ids = new Dictionary<string, int>(StringComparer.Ordinal);
        public static int PropertyToID(string name)
        {
            PropertyToIdCalls++;
            int id;
            if (!s_Ids.TryGetValue(name, out id)) { id = 100 + s_Ids.Count; s_Ids[name] = id; }
            return id;
        }
    }
}

static class PropCacheDriver
{
    static readonly Dictionary<string, int> s_Cache = new Dictionary<string, int>(64, StringComparer.Ordinal);
    static int GetCachedPropertyId(string name)
    {
        if (name == null) return 0;
        int id;
        if (s_Cache.TryGetValue(name, out id)) return id;
        id = UnityEngine.Shader.PropertyToID(name);
        s_Cache[name] = id;
        return id;
    }

    static bool IsFocusIconTransitionState(int state)
    {
        return state == 4 || state == 5 || state == 7 || state == 8 || state == 11 || state == 13;
    }

    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        int a1 = GetCachedPropertyId("_LerpAmount");
        int b1 = GetCachedPropertyId("_RgbTex");
        int c1 = GetCachedPropertyId("_MaskTex");
        Assert(UnityEngine.Shader.PropertyToIdCalls == 3, "3 cold misses call PropertyToID 3 times");
        for (int i = 0; i < 1000; i++)
        {
            Assert(GetCachedPropertyId("_LerpAmount") == a1, "cached _LerpAmount");
            Assert(GetCachedPropertyId("_RgbTex") == b1, "cached _RgbTex");
            Assert(GetCachedPropertyId("_MaskTex") == c1, "cached _MaskTex");
        }
        Assert(UnityEngine.Shader.PropertyToIdCalls == 3, "1000 repeated lookups cause 0 extra PropertyToID calls");
        Assert(GetCachedPropertyId(null) == 0, "null property name returns 0");

        int[] trans = { 4, 5, 7, 8, 11, 13 };
        for (int s = 0; s < 20; s++)
        {
            bool expected = Array.IndexOf(trans, s) >= 0;
            Assert(IsFocusIconTransitionState(s) == expected, "FocusIconState " + s);
        }
        Console.WriteLine("PROP_CACHE_AND_FOCUS_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "p.cs"
            exe = Path(td) / "p.exe"
            cs.write_text(prop_driver, encoding="utf-8")
            r = subprocess.run([str(csc), "-nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"-out:{exe}", str(cs)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("PROP_CACHE_AND_FOCUS_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
