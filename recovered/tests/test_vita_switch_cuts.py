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

        // Analytic invisible-quad proof for FireOnGround_End zombie culling (_YStretch=2.50, _Offset.y=0.39, _Size.y=0.80).
        Assert(!VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(1.22f, 0.80f, 1.0f, 0.39f, 0f, 1.0f, 1.30f, 100f),
            "FireOnGround at steady _YStretch=1.22 is visible");
        Assert(!VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(2.00f, 0.80f, 1.0f, 0.39f, 0f, 1.0f, 1.30f, 100f),
            "FireOnGround at start _YStretch=2.00 is visible");
        Assert(VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(2.50f, 0.80f, 1.0f, 0.39f, 0f, 1.0f, 1.30f, 100f),
            "FireOnGround at end _YStretch=2.50 is completely invisible");
        Assert(VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(3.00f, 0.80f, 1.0f, 0.39f, 0f, 1.0f, 1.30f, 100f),
            "FireOnGround at _YStretch=3.00 is completely invisible");
        Assert(!VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(2.50f, 0.80f, 1.0f, 0.39f, 15f, 1.0f, 1.30f, 100f),
            "rotated fire conservatively treated as visible");
        Assert(!VitaSwitchCuts.IsFireFullyInvisibleAtYStretch(2.50f, 0.80f, 1.0f, 0.0f, 0f, 1.0f, 1.30f, 100f),
            "zero-offset fire (uv.y reaches 0) conservatively treated as visible");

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
        batch_src = (REPO / "recovered" / "compat" / "VitaSwitchFireBatch.cs").read_text(encoding="utf-8")
        self.assertIn("RUBINITE_LIGHTMASK_SNAP", src)
        self.assertIn("RUBINITE_FIRE_CROP", src)
        self.assertIn("RUBINITE_FIRE_BATCH", src)
        self.assertIn("FireOnEnable(", src)
        self.assertIn("FireSetSeedStart(", src)
        self.assertIn("TryCropFireSprite(", src)
        self.assertIn("FireSetFloat(", batch_src)
        self.assertIn("FireGetFloat(", batch_src)
        self.assertIn("FireShouldSkipUpdate(", batch_src)
        self.assertIn("FireLateUpdate(", batch_src)
        self.assertIn("GetComponent<MaterialPropertyAnimator>()", batch_src)
        self.assertIn("GetComponent<SpriteFlasher>()", batch_src)
        self.assertIn("GetComponent<PlayableDirector>()", batch_src)
        self.assertIn("HasExternalFireAnimationConflict(", batch_src)
        fbn_v = (REPO / "recovered" / "cg" / "fire-baked-noise.vert.cg").read_text(encoding="utf-8")
        fbn_f = (REPO / "recovered" / "cg" / "fire-baked-noise.frag.cg").read_text(encoding="utf-8")
        fire_v = (REPO / "recovered" / "cg" / "fire.vert.cg").read_text(encoding="utf-8")
        fire_f = (REPO / "recovered" / "cg" / "fire.frag.cg").read_text(encoding="utf-8")
        self.assertIn("o_srgbYs = float4(lin_to_srgb(_Color.rgb) * 0.333333, _YStretch * color.y);", fbn_v)
        self.assertIn("uv.y * srgbYs.w", fbn_f)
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
        self.assertIn("PrepareSceneForLoad(", src)
        # PrepareSceneForLoad must skip empty 0-GO SceneTransition before any scene-wide scans.
        ps_idx = src.index("internal static void PrepareSceneForLoad(")
        ps_end = src.index("\n        }\n", ps_idx)
        ps_body = src[ps_idx:ps_end]
        self.assertIn('"SceneTransition"', ps_body)
        self.assertLess(ps_body.index('"SceneTransition"'), ps_body.index("BakeFire("))
        # Sibling compat hooks that scan or rescan on sceneLoaded must also skip SceneTransition.
        for fname in ("FmodRuntime.cs", "RubVideo.cs", "VitaArenaScriptCuts.cs", "VitaQuality.cs",
                      "VitaFontAtlases.cs", "TimelineFmod.cs", "TimelineCameras.cs", "VitaScriptCuts.cs"):
            sibling = (REPO / "recovered" / "compat" / fname).read_text(encoding="utf-8")
            self.assertIn('"SceneTransition"', sibling, f"{fname} must skip SceneTransition on sceneLoaded")
        self.assertNotIn("ClampRingThetaScale", src)
        # MaskThrottleEntry must guard against Unity fake-null RenderTexture before querying width/height (PR #234 review).
        mte_idx = src.index("public static void MaskThrottleEntry(")
        mte_end = src.index("\n        }\n", mte_idx)
        mte_body = src[mte_idx:mte_end]
        self.assertIn("if (t != null)", mte_body)
        self.assertLess(mte_body.index("if (t != null)"), mte_body.index("int w = t.width;"))
        self.assertIn("lastTarget = null;", mte_body)
        ss_src = (REPO / "recovered" / "compat" / "VitaStaticSprites.cs").read_text(encoding="utf-8")
        self.assertIn("VitaSwitchCuts.PrepareSceneForLoad(scene);", ss_src)
        self.assertIn("c is ParallaxObject", ss_src)
        self.assertIn("AllowParentMove", ss_src)
        self.assertIn("RelToParent", ss_src)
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

    def test_production_fire_batch_timeline_and_animator_conflicts(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Playables;
using RubCompat;

public class MaterialPropertyAnimator : Component { }
public class SpriteFlasher : Component { }

namespace ToJ
{
    public class Mask : UnityEngine.Component { }
}

namespace RubCompat
{
    public static class FrameClock { public static int Count; }
}

namespace UnityEngine
{
    public struct Color
    {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a) { this.r = r; this.g = g; this.b = b; this.a = a; }
    }

    public static class Time
    {
        public static float time;
        public static float deltaTime = 0.02f;
    }

    public class Shader
    {
        public string name;
        static readonly Dictionary<string, int> s_Ids = new Dictionary<string, int>(StringComparer.Ordinal);
        public static int PropertyToID(string name)
        {
            int id;
            if (!s_Ids.TryGetValue(name, out id)) { id = 100 + s_Ids.Count; s_Ids[name] = id; }
            return id;
        }
    }

    public struct Vector4
    {
        public float x, y, z, w;
        public Vector4(float x, float y, float z, float w) { this.x = x; this.y = y; this.z = z; this.w = w; }
    }

    public class Material
    {
        public Shader shader;
        readonly Dictionary<int, float> m_Floats = new Dictionary<int, float>();
        readonly Dictionary<int, Vector4> m_Vectors = new Dictionary<int, Vector4>();
        public void SetFloat(int id, float v) { m_Floats[id] = v; }
        public void SetVector(int id, Vector4 v) { m_Vectors[id] = v; }
        public bool HasProperty(int id) { return m_Floats.ContainsKey(id) || m_Vectors.ContainsKey(id); }
        public float GetFloat(int id) { float v; return m_Floats.TryGetValue(id, out v) ? v : 0f; }
        public Vector4 GetVector(int id) { Vector4 v; return m_Vectors.TryGetValue(id, out v) ? v : new Vector4(0f, 0f, 0f, 0f); }
    }

    public class MaterialPropertyBlock
    {
        public readonly Dictionary<int, float> Floats = new Dictionary<int, float>();
        public readonly Dictionary<int, Vector4> Vectors = new Dictionary<int, Vector4>();
        public void SetFloat(int id, float v) { Floats[id] = v; }
        public void SetVector(int id, Vector4 v) { Vectors[id] = v; }
        public float GetFloat(int id) { float v; return Floats.TryGetValue(id, out v) ? v : 0f; }
        public bool HasFloat(int id) { return Floats.ContainsKey(id); }
        public bool HasVector(int id) { return Vectors.ContainsKey(id); }
        public bool HasProperty(int id) { return Floats.ContainsKey(id) || Vectors.ContainsKey(id); }
        public void Clear() { Floats.Clear(); Vectors.Clear(); }
        public void CopyFrom(MaterialPropertyBlock other)
        {
            Floats.Clear();
            Vectors.Clear();
            if (other == null) return;
            foreach (var kv in other.Floats) Floats[kv.Key] = kv.Value;
            foreach (var kv in other.Vectors) Vectors[kv.Key] = kv.Value;
        }
    }

    public class GameObject
    {
        public bool activeInHierarchy = true;
        public readonly Transform transform;
        readonly List<Component> m_Comps = new List<Component>();
        public GameObject()
        {
            transform = new Transform();
            transform.gameObject = this;
            m_Comps.Add(transform);
        }
        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T();
            c.gameObject = this;
            c.transform = transform;
            m_Comps.Add(c);
            return c;
        }
        public T GetComponent<T>() where T : class
        {
            for (int i = 0; i < m_Comps.Count; i++)
            {
                var t = m_Comps[i] as T;
                if (t != null) return t;
            }
            return null;
        }
    }

    public class Component
    {
        public GameObject gameObject;
        public Transform transform;
        public T GetComponent<T>() where T : class { return gameObject.GetComponent<T>(); }
    }

    public class Transform : Component
    {
        public Transform parent;
    }

    public enum AnimatorUpdateMode { Normal = 0, UnscaledTime = 2 }

    public class RuntimeAnimatorController { public string name; }

    public struct AnimatorStateInfo
    {
        public int shortNameHash;
        public float normalizedTime;
        public bool loop;
    }

    public class Animator : Component
    {
        public bool enabled = true;
        public bool isActiveAndEnabled { get { return enabled && gameObject.activeInHierarchy; } }
        public AnimatorUpdateMode updateMode = AnimatorUpdateMode.Normal;
        public RuntimeAnimatorController runtimeAnimatorController;
        public bool InTransition;
        public AnimatorStateInfo CurrentState;
        public bool IsInTransition(int layer) { return InTransition; }
        public AnimatorStateInfo GetCurrentAnimatorStateInfo(int layer) { return CurrentState; }
    }

    public class SpriteRenderer : Component
    {
        public bool enabled = true;
        public Material sharedMaterial;
        public Color color = new Color(1f, 1f, 1f, 1f);
        MaterialPropertyBlock m_Mpb;
        public int ClearCalls;
        public int HasMpbCalls;
        public bool HasPropertyBlock() { HasMpbCalls++; return m_Mpb != null && (m_Mpb.Floats.Count > 0 || m_Mpb.Vectors.Count > 0); }
        public void GetPropertyBlock(MaterialPropertyBlock dst) { dst.CopyFrom(m_Mpb); }
        public void SetPropertyBlock(MaterialPropertyBlock src)
        {
            if (src == null || (src.Floats.Count == 0 && src.Vectors.Count == 0)) { m_Mpb = null; ClearCalls++; return; }
            if (m_Mpb == null) m_Mpb = new MaterialPropertyBlock();
            m_Mpb.CopyFrom(src);
        }
    }
}

namespace UnityEngine.Playables
{
    public class PlayableDirector : UnityEngine.Component { }
}

static class FireBatchDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static Material MakeFireMat(float baseSeed, float baseYStretch)
    {
        var mat = new Material { shader = new Shader { name = "Shader Graphs/Fire_BakedNoise" } };
        mat.SetFloat(Shader.PropertyToID("_Seed"), baseSeed);
        mat.SetFloat(Shader.PropertyToID("_YStretch"), baseYStretch);
        return mat;
    }

    public static int Main()
    {
        VitaSwitchCuts.s_FireBatch = true;
        int seedId = Shader.PropertyToID("_Seed");
        int yId = Shader.PropertyToID("_YStretch");
        int sizeId = Shader.PropertyToID("_Size");
        int distId = Shader.PropertyToID("_DistortionStrength");

        // 1. P1 regression: level31 Timeline-driven fire (withoutAnimator=true, ancestor Animator writes
        //    _YStretch + _Size + _DistortionStrength into MPB alongside FireFXController coroutine).
        {
            var root = new GameObject();
            root.AddComponent<Animator>(); // ancestor Animator driving Recorded (3)
            var fireGo = new GameObject();
            fireGo.transform.parent = root.transform;
            var ctrl = fireGo.AddComponent<Component>();
            var sr = fireGo.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);

            // Timeline writes _YStretch, _Size, _DistortionStrength into MPB.
            var tlMpb = new MaterialPropertyBlock();
            tlMpb.SetFloat(yId, 1.13f);
            tlMpb.SetFloat(sizeId, 0.75f);
            tlMpb.SetFloat(distId, 0.42f);
            sr.SetPropertyBlock(tlMpb);

            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            bool handled = VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.45f, ref cache);
            Assert(!handled, "level31 ancestor-Animator fire must NOT pack _YStretch into color.g");
            Assert(Math.Abs(sr.color.g - 1.0f) < 1e-6f, "level31 color.g must remain 1.0 (no double _YStretch)");
            Assert(sr.HasPropertyBlock() && sr.ClearCalls == 0, "level31 MPB must NOT be cleared");
            var check = new MaterialPropertyBlock();
            sr.GetPropertyBlock(check);
            Assert(Math.Abs(check.GetFloat(yId) - 1.13f) < 1e-6f, "Timeline _YStretch preserved in MPB");
            Assert(Math.Abs(check.GetFloat(sizeId) - 0.75f) < 1e-6f, "Timeline _Size preserved in MPB");
            Assert(Math.Abs(check.GetFloat(distId) - 0.42f) < 1e-6f, "Timeline _DistortionStrength preserved in MPB");
            // Effective shader _YStretch = mpb._YStretch * color.g == 1.13 (NOT 2.269!).
            Assert(Math.Abs(check.GetFloat(yId) * sr.color.g - 1.13f) < 1e-6f, "effective _YStretch not doubled");

            float got;
            Assert(!VitaSwitchCuts.FireGetFloat(sr, ctrl, true, seedId, yId, yId, ref cache, out got),
                "level31 FireGetFloat falls back to MPB");
            VitaSwitchCuts.FireLateUpdate(sr, ctrl, null, true, yId, ref cache);
            Assert(sr.HasPropertyBlock() && Math.Abs(sr.color.g - 1.0f) < 1e-6f,
                "level31 FireLateUpdate leaves MPB and color.g untouched");
        }

        // 2. P1 regression: ancestor PlayableDirector also excludes packing even when withoutAnimator=false.
        {
            var dirRoot = new GameObject();
            dirRoot.AddComponent<PlayableDirector>();
            var fireGo = new GameObject();
            fireGo.transform.parent = dirRoot.transform;
            var ownAnim = fireGo.AddComponent<Animator>();
            var sr = fireGo.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);
            var tlMpb = new MaterialPropertyBlock();
            tlMpb.SetFloat(yId, 1.5f);
            tlMpb.SetFloat(sizeId, 0.9f);
            sr.SetPropertyBlock(tlMpb);

            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ownAnim, false, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.0f, ref cache),
                "PlayableDirector ancestor excludes FireSetFloat");
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(sr.HasPropertyBlock() && Math.Abs(sr.color.g - 1.0f) < 1e-6f,
                "PlayableDirector ancestor preserves MPB and color.g=1.0 in LateUpdate");
        }

        // 3. P1 regression: withoutAnimator=false with an extra ancestor Animator distinct from own Animator.
        {
            var outer = new GameObject();
            outer.AddComponent<Animator>();
            var fireGo = new GameObject();
            fireGo.transform.parent = outer.transform;
            var ownAnim = fireGo.AddComponent<Animator>();
            var sr = fireGo.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);
            var mpb = new MaterialPropertyBlock();
            mpb.SetFloat(yId, 1.8f);
            sr.SetPropertyBlock(mpb);
            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ownAnim, false, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.5f, ref cache),
                "distinct ancestor Animator excludes FireSetFloat");
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(sr.HasPropertyBlock() && Math.Abs(sr.color.g - 1.0f) < 1e-6f,
                "distinct ancestor Animator preserves MPB in LateUpdate");
        }

        // 4. Eligible GhostLevel FireOnGround: parent has FireFXController + own Animator, child has Fire SR,
        //    no ancestor Animator/PlayableDirector -> packs _YStretch in color.g and clears MPB!
        {
            var pool = new GameObject();
            var fireOnGround = new GameObject();
            fireOnGround.transform.parent = pool.transform;
            var ownAnim = fireOnGround.AddComponent<Animator>();
            var fireChild = new GameObject();
            fireChild.transform.parent = fireOnGround.transform;
            var sr = fireChild.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);

            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            // OnEnable sets YStretchMax=3.0 before this.animator field is populated (controller still has Animator component).
            Assert(VitaSwitchCuts.FireSetFloat(sr, ownAnim, false, ref ctrlMpb, seedId, yId, 1.22f, yId, 3.0f, ref cache),
                "FireOnGround FireSetFloat packs _YStretch");
            Assert(Math.Abs(sr.color.g - (3.0f / 1.22f)) < 1e-5f, "FireOnGround color.g == 3.0/1.22");
            Assert(!sr.HasPropertyBlock(), "FireOnGround has no MPB after FireSetFloat");

            // Animator curve writes _YStretch=2.44 into MPB -> FireLateUpdate drains into color.g and clears MPB.
            var animMpb = new MaterialPropertyBlock();
            animMpb.SetFloat(yId, 2.44f);
            sr.SetPropertyBlock(animMpb);
            FrameClock.Count = 10;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(!sr.HasPropertyBlock(), "FireLateUpdate cleared Animator MPB");
            Assert(Math.Abs(sr.color.g - 2.0f) < 1e-5f, "FireLateUpdate packed 2.44/1.22 == 2.0");

            // Next frame Animator returns to sharedMaterial._YStretch (writes no MPB) -> LateUpdate resets color.g=1.0.
            FrameClock.Count = 11;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(Math.Abs(sr.color.g - 1.0f) < 1e-5f, "FireLateUpdate reset settled color.g to 1.0");
        }

        // 5. Eligible coroutine fire (withoutAnimator=true, NO ancestor Animator/PlayableDirector):
        //    FireSetFloat + FireGetFloat round-trip through color.g with 0 MPB.
        {
            var go = new GameObject();
            var ctrl = go.AddComponent<Component>();
            var sr = go.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.4f, 1.22f);
            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.45f, ref cache),
                "unconflicted coroutine fire packs _YStretch");
            float decoded;
            Assert(VitaSwitchCuts.FireGetFloat(sr, ctrl, true, seedId, yId, yId, ref cache, out decoded),
                "FireGetFloat decodes packed _YStretch");
            Assert(Math.Abs(decoded - 2.45f) < 1e-5f, "decoded _YStretch matches 2.45");
        }

        // 6. MaterialPropertyAnimator / SpriteFlasher on SR excluded.
        {
            var go = new GameObject();
            var ctrl = go.AddComponent<Component>();
            var sr = go.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.4f, 1.22f);
            go.AddComponent<MaterialPropertyAnimator>();
            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.0f, ref cache),
                "MaterialPropertyAnimator excludes packing");
            Assert(Math.Abs(sr.color.g - 1.0f) < 1e-6f, "MPA color.g stays 1.0");
        }

        // 7. RandomDownArrow embedded FireOnGroundNoEndTime: withoutAnimator=false, ownAnim != null,
        //    ancestor Animator has a real RuntimeAnimatorController (DownArrowWithFire) and no PlayableDirector ->
        //    packs _YStretch into color.g and clears MPB!
        {
            var arrowAnimGo = new GameObject();
            var arrowAnim = arrowAnimGo.AddComponent<Animator>();
            arrowAnim.runtimeAnimatorController = new RuntimeAnimatorController { name = "DownArrowWithFire" };
            var fireGo = new GameObject();
            fireGo.transform.parent = arrowAnimGo.transform;
            var ownAnim = fireGo.AddComponent<Animator>();
            ownAnim.runtimeAnimatorController = new RuntimeAnimatorController { name = "FireOnGround" };
            var srGo = new GameObject();
            srGo.transform.parent = fireGo.transform;
            var sr = srGo.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);

            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(VitaSwitchCuts.FireSetFloat(sr, ownAnim, false, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.44f, ref cache),
                "RandomDownArrow embedded fire packs _YStretch");
            Assert(Math.Abs(sr.color.g - 2.0f) < 1e-5f, "RandomDownArrow color.g == 2.0");
            Assert(!sr.HasPropertyBlock(), "RandomDownArrow has 0 MPB");
        }

        // 8. Conflicted withoutAnimator fires (AllFire / level31 Timeline) MUST NEVER clear their MPB,
        //    even when _YStretch settles at sharedMaterial._YStretch, so unrelated MPB properties (_Color,
        //    _Size, _DistortionStrength, etc.) are always preserved untouched.
        {
            var allFire = new GameObject();
            allFire.AddComponent<Animator>(); // null controller
            var child = new GameObject();
            child.transform.parent = allFire.transform;
            var ctrl = child.AddComponent<Component>();
            var sr = child.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.33f, 1.22f);
            int colorId = Shader.PropertyToID("_Color");
            var mpbWithColor = new MaterialPropertyBlock();
            mpbWithColor.SetFloat(yId, 1.5f);
            mpbWithColor.SetVector(colorId, new Vector4(1f, 0.2f, 0.2f, 0.5f));
            sr.SetPropertyBlock(mpbWithColor);

            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            // Mid-ramp returns false (keeps color.g == 1.0 and MPB intact).
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 1.5f, ref cache),
                "conflicted withoutAnimator mid-ramp does not pack color.g");
            // Settled at exact baseYStretch with unrelated _Color on the MPB -> MUST NOT clear MPB!
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 1.22f, ref cache),
                "conflicted withoutAnimator settled _YStretch must fall through and preserve MPB");
            Assert(sr.HasPropertyBlock() && Math.Abs(sr.color.g - 1.0f) < 1e-6f,
                "unrelated _Color on MPB preserved untouched and color.g remains 1.0");

            // Also verify level31 _Size vector MPB stays preserved untouched.
            var tlMpb = new MaterialPropertyBlock();
            tlMpb.SetFloat(yId, 1.22f);
            tlMpb.SetVector(sizeId, new Vector4(0.5f, 0.8f, 0f, 0f));
            sr.SetPropertyBlock(tlMpb);
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ctrl, true, ref ctrlMpb, seedId, yId, 1.22f, yId, 1.22f, ref cache),
                "level31 fire with _Size in MPB MUST NOT clear MPB");
            Assert(sr.HasPropertyBlock(), "level31 MPB preserved untouched");
        }

        // 9. Zombie FireOnGround_End Animator parking + invisible quad hiding + clean pool reuse re-enable!
        {
            var fireOnGround = new GameObject();
            var ownAnim = fireOnGround.AddComponent<Animator>();
            ownAnim.CurrentState = new AnimatorStateInfo { shortNameHash = 1001, normalizedTime = 1.5f, loop = false };
            var fireChild = new GameObject();
            fireChild.transform.parent = fireOnGround.transform;
            var sr = fireChild.AddComponent<SpriteRenderer>();
            Material mat = MakeFireMat(0.66f, 1.22f);
            mat.SetVector(Shader.PropertyToID("_Size"), new Vector4(0.55f, 0.80f, 0f, 0f));
            mat.SetVector(Shader.PropertyToID("_Scale"), new Vector4(1f, 1f, 0f, 0f));
            mat.SetVector(Shader.PropertyToID("_Offset"), new Vector4(0f, 0.39f, 0f, 0f));
            mat.SetFloat(Shader.PropertyToID("_Angle"), 0f);
            mat.SetFloat(Shader.PropertyToID("_DistortionStrength"), 1.0f);
            mat.SetFloat(Shader.PropertyToID("_FireBottomOffset"), 1.30f);
            mat.SetFloat(Shader.PropertyToID("_PixelateAmount"), 100f);
            sr.sharedMaterial = mat;

            object cache = null;
            // EndSent triggered at t=2.01 > startTime(0) + endTime(2.0).
            Time.time = 2.01f; FrameClock.Count = 100;
            Assert(!VitaSwitchCuts.FireShouldSkipUpdate(0f, 2.0f, false, false, ref cache), "SetEnd fires once");
            Assert(VitaSwitchCuts.FireShouldSkipUpdate(0f, 2.0f, false, false, ref cache), "subsequent Update skipped");

            // First LateUpdate while still in FireOnGround_Start (hash 1001, nt=1.5) -> MUST NOT park yet!
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(ownAnim.enabled && sr.enabled, "must not park while still in FireOnGround_Start");

            // Animator transitions to FireOnGround_End (hash 2002, nt=0.5 -> playing)
            ownAnim.CurrentState = new AnimatorStateInfo { shortNameHash = 2002, normalizedTime = 0.5f, loop = false };
            var endMpb = new MaterialPropertyBlock(); endMpb.SetFloat(yId, 1.80f); sr.SetPropertyBlock(endMpb);
            FrameClock.Count = 110;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(ownAnim.enabled && sr.enabled, "must not park mid-FireOnGround_End");

            // FireOnGround_End reaches nt=1.0 with _YStretch=2.50 -> 1st settled frame drains MPB, 2nd parks Animator & hides invisible SR!
            ownAnim.CurrentState = new AnimatorStateInfo { shortNameHash = 2002, normalizedTime = 1.0f, loop = false };
            var finalMpb = new MaterialPropertyBlock(); finalMpb.SetFloat(yId, 2.50f); sr.SetPropertyBlock(finalMpb);
            FrameClock.Count = 120;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(ownAnim.enabled, "waits 1 settled frame before parking");
            Assert(!sr.HasPropertyBlock(), "drained final _YStretch=2.50 MPB");

            FrameClock.Count = 121;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(!ownAnim.enabled, "zombie FireOnGround Animator parked after FireOnGround_End finished");
            Assert(!sr.enabled, "mathematically invisible Fire SR hidden during 7.58s zombie tail");

            // Subsequent zombie frames do 0 HasPropertyBlock icalls!
            int mpbChecksBefore = sr.HasMpbCalls;
            FrameClock.Count = 122;
            VitaSwitchCuts.FireLateUpdate(sr, ownAnim, ownAnim, false, yId, ref cache);
            Assert(sr.HasMpbCalls == mpbChecksBefore, "parked zombie does 0 HasPropertyBlock calls");

            // Pool reuse (ResetFireBatchState called by FireOnEnable): cleanly re-enables both Animator & SR!
            VitaSwitchCuts.ResetFireBatchState(ref cache);
            Assert(ownAnim.enabled && sr.enabled, "pool reuse cleanly re-enables parked Animator and hidden SR");
        }

        // 10. P1 regression: external non-_YStretch/_Seed MPB properties (_Color, _DistortionStrength, _WorldToMask)
        //     on an otherwise unconflicted fire MUST NEVER be wiped by FireSetFloat or FireLateUpdate!
        {
            var fireGo = new GameObject();
            var ownAnim = fireGo.AddComponent<Animator>();
            var sr = fireGo.AddComponent<SpriteRenderer>();
            sr.sharedMaterial = MakeFireMat(0.66f, 1.22f);
            int colorId = Shader.PropertyToID("_Color");
            int maskId = Shader.PropertyToID("_WorldToMask");

            // (a) FireSetFloat sees _Color on MPB -> must NOT call SetPropertyBlock(null) and must keep color.g = 1.0.
            var extMpb = new MaterialPropertyBlock();
            extMpb.SetFloat(yId, 1.8f);
            extMpb.SetVector(colorId, new Vector4(0.5f, 0.8f, 1f, 1f));
            sr.SetPropertyBlock(extMpb);
            MaterialPropertyBlock ctrlMpb = null;
            object cache = null;
            Assert(!VitaSwitchCuts.FireSetFloat(sr, ownAnim, false, ref ctrlMpb, seedId, yId, 1.22f, yId, 2.44f, ref cache),
                "FireSetFloat must refuse to wipe MPB containing _Color");
            Assert(sr.HasPropertyBlock() && sr.ClearCalls == 0, "FireSetFloat preserved MPB with _Color");
            Assert(Math.Abs(sr.color.g - 1.0f) < 1e-6f, "FireSetFloat kept color.g == 1.0 on external MPB");

            // (b) FireLateUpdate sees _WorldToMask on MPB after previous color.g pack -> must preserve MPB and reset color.g = 1.0.
            var fireGo2 = new GameObject();
            var ownAnim2 = fireGo2.AddComponent<Animator>();
            var sr2 = fireGo2.AddComponent<SpriteRenderer>();
            sr2.sharedMaterial = MakeFireMat(0.66f, 1.22f);
            object cache2 = null;
            MaterialPropertyBlock ctrlMpb2 = null;
            Assert(VitaSwitchCuts.FireSetFloat(sr2, ownAnim2, false, ref ctrlMpb2, seedId, yId, 1.22f, yId, 2.44f, ref cache2),
                "clean fire initially packs _YStretch");
            Assert(Math.Abs(sr2.color.g - 2.0f) < 1e-5f, "initial color.g == 2.0");
            var maskMpb = new MaterialPropertyBlock();
            maskMpb.SetFloat(yId, 1.5f);
            maskMpb.SetFloat(maskId, 1f);
            sr2.SetPropertyBlock(maskMpb);
            FrameClock.Count = 200;
            VitaSwitchCuts.FireLateUpdate(sr2, ownAnim2, ownAnim2, false, yId, ref cache2);
            Assert(sr2.HasPropertyBlock() && sr2.ClearCalls == 0, "FireLateUpdate preserved MPB containing _WorldToMask");
            Assert(Math.Abs(sr2.color.g - 1.0f) < 1e-6f, "FireLateUpdate reset color.g to 1.0 when external MPB appeared");

            // (c) Ancestor ToJ.Mask and ancestor SpriteFlasher both exclude packing upfront.
            var maskRoot = new GameObject();
            maskRoot.AddComponent<ToJ.Mask>();
            var maskedFire = new GameObject();
            maskedFire.transform.parent = maskRoot.transform;
            var maskedCtrl = maskedFire.AddComponent<Component>();
            var maskedSr = maskedFire.AddComponent<SpriteRenderer>();
            maskedSr.sharedMaterial = MakeFireMat(0.4f, 1.22f);
            object cache3 = null;
            MaterialPropertyBlock ctrlMpb3 = null;
            Assert(!VitaSwitchCuts.FireSetFloat(maskedSr, maskedCtrl, true, ref ctrlMpb3, seedId, yId, 1.22f, yId, 2.0f, ref cache3),
                "ancestor ToJ.Mask excludes fire batching");

            var flashRoot = new GameObject();
            flashRoot.AddComponent<SpriteFlasher>();
            var flashedFire = new GameObject();
            flashedFire.transform.parent = flashRoot.transform;
            var flashedCtrl = flashedFire.AddComponent<Component>();
            var flashedSr = flashedFire.AddComponent<SpriteRenderer>();
            flashedSr.sharedMaterial = MakeFireMat(0.4f, 1.22f);
            object cache4 = null;
            MaterialPropertyBlock ctrlMpb4 = null;
            Assert(!VitaSwitchCuts.FireSetFloat(flashedSr, flashedCtrl, true, ref ctrlMpb4, seedId, yId, 1.22f, yId, 2.0f, ref cache4),
                "ancestor SpriteFlasher excludes fire batching");
        }

        Console.WriteLine("FIRE_BATCH_PRODUCTION_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "fb.cs"
            exe = Path(td) / "fb.exe"
            cs.write_text(driver, encoding="utf-8")
            rules_cs = REPO / "recovered" / "compat" / "VitaSwitchFireCropRules.cs"
            batch_cs = REPO / "recovered" / "compat" / "VitaSwitchFireBatch.cs"
            r = subprocess.run(
                [str(csc), "-nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"-out:{exe}",
                 str(rules_cs), str(batch_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("FIRE_BATCH_PRODUCTION_OK", r2.stdout)

    def test_production_prop_id_cache_and_focus_transition_states(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using RubCompat;

namespace UnityEngine
{
    public class Texture { }
    public struct Vector4 { public float x, y, z, w; }
    public struct Matrix4x4 { public float m00; }

    public static class Shader
    {
        public static int PropertyToIdCalls;
        static readonly Dictionary<string, int> s_Ids = new Dictionary<string, int>(StringComparer.Ordinal);
        public static int PropertyToID(string name)
        {
            PropertyToIdCalls++;
            if (name == null) return 0;
            int id;
            if (!s_Ids.TryGetValue(name, out id)) { id = 100 + s_Ids.Count; s_Ids[name] = id; }
            return id;
        }
    }

    public class Material
    {
        public int StringCalls;
        public int IntCalls;
        public int LastId;
        public float LastFloat;
        public Texture LastTex;
        public Vector4 LastVec;
        public Matrix4x4 LastMat;

        public void SetFloat(string n, float v) { StringCalls++; LastId = Shader.PropertyToID(n); LastFloat = v; }
        public void SetFloat(int id, float v) { IntCalls++; LastId = id; LastFloat = v; }
        public void SetTexture(string n, Texture v) { StringCalls++; LastId = Shader.PropertyToID(n); LastTex = v; }
        public void SetTexture(int id, Texture v) { IntCalls++; LastId = id; LastTex = v; }
        public void SetVector(string n, Vector4 v) { StringCalls++; LastId = Shader.PropertyToID(n); LastVec = v; }
        public void SetVector(int id, Vector4 v) { IntCalls++; LastId = id; LastVec = v; }
        public void SetMatrix(string n, Matrix4x4 v) { StringCalls++; LastId = Shader.PropertyToID(n); LastMat = v; }
        public void SetMatrix(int id, Matrix4x4 v) { IntCalls++; LastId = id; LastMat = v; }
    }
}

static class ProdPropAndFocusDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        var mat = new Material();
        var tex = new Texture();
        var vec = new Vector4 { x = 1f, y = 2f, z = 3f, w = 4f };
        var mtx = new Matrix4x4 { m00 = 5f };

        // 1. Production VitaArenaScriptCuts.s_PropIdCache = true: caches PropertyToID across all 4 setters.
        VitaArenaScriptCuts.s_PropIdCache = true;
        Shader.PropertyToIdCalls = 0;
        VitaArenaScriptCuts.SetMaterialFloatCached(mat, "_LerpAmount", 0.5f);
        VitaArenaScriptCuts.SetMaterialTextureCached(mat, "_RgbTex", tex);
        VitaArenaScriptCuts.SetMaterialVectorCached(mat, "_MaskRect", vec);
        VitaArenaScriptCuts.SetMaterialMatrixCached(mat, "_WorldToMask", mtx);
        Assert(Shader.PropertyToIdCalls == 4, "4 cold misses call Shader.PropertyToID 4 times");
        Assert(mat.IntCalls == 4 && mat.StringCalls == 0, "cached path uses int overloads");

        int expectedLerpId = VitaArenaScriptCuts.GetCachedPropertyId("_LerpAmount");
        for (int i = 0; i < 500; i++)
        {
            VitaArenaScriptCuts.SetMaterialFloatCached(mat, "_LerpAmount", i);
            VitaArenaScriptCuts.SetMaterialTextureCached(mat, "_RgbTex", tex);
            VitaArenaScriptCuts.SetMaterialVectorCached(mat, "_MaskRect", vec);
            VitaArenaScriptCuts.SetMaterialMatrixCached(mat, "_WorldToMask", mtx);
        }
        Assert(Shader.PropertyToIdCalls == 4, "2000 repeated setter calls cause 0 extra PropertyToID calls");
        Assert(mat.IntCalls == 2004 && mat.StringCalls == 0, "all repeated calls used int overloads");
        VitaArenaScriptCuts.SetMaterialFloatCached(mat, "_LerpAmount", 0.75f);
        Assert(mat.LastId == expectedLerpId && Math.Abs(mat.LastFloat - 0.75f) < 1e-6f, "float value and id forwarded");

        // 2. Production s_PropIdCache = false: PC default passes through to string overloads.
        VitaArenaScriptCuts.s_PropIdCache = false;
        VitaArenaScriptCuts.SetMaterialFloatCached(mat, "_LerpAmount", 0.25f);
        Assert(mat.StringCalls == 1 && Math.Abs(mat.LastFloat - 0.25f) < 1e-6f, "flag off uses string overload");

        // 3. Production VitaBossScriptCuts.IsFocusIconTransitionState: exact {4, 5, 7, 8, 11, 13}.
        int[] trans = { 4, 5, 7, 8, 11, 13 };
        for (int s = -2; s < 24; s++)
        {
            bool expected = Array.IndexOf(trans, s) >= 0;
            Assert(VitaBossScriptCuts.IsFocusIconTransitionState(s) == expected,
                "production IsFocusIconTransitionState(" + s + ") != " + expected);
        }

        Console.WriteLine("PROD_PROP_AND_FOCUS_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "pf.cs"
            exe = Path(td) / "pf.exe"
            cs.write_text(driver, encoding="utf-8")
            prop_cs = REPO / "recovered" / "compat" / "VitaArenaPropIdCache.cs"
            focus_cs = REPO / "recovered" / "compat" / "VitaBossFocusRules.cs"
            r = subprocess.run(
                [str(csc), "-nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"-out:{exe}",
                 str(prop_cs), str(focus_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("PROD_PROP_AND_FOCUS_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
