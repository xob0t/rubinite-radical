"""VitaHotScriptCuts: a handler skips a write only when the target already holds the value.

The game's SetSortOrderByAnotherSpriteRenderer (and SetSpriteByAnotherSpriteRenderer) write every LateUpdate. The
Vita handlers skip redundant writes, and they must decide by the target's current value: an Animator with write
defaults puts its captured default back every frame for a property that only another of its states animates (the
treasure chests' lid, Art/Cover, whose m_SortingOrder the Open/ToOpen clips animate). A handler that compared with its
own last write left the Animator's stale order standing, the lid sorted behind the open box, and closed chests looked
opened on the Vita.

The harness replays that frame order (Update moves the box's order, the Animator writes its default, LateUpdate runs
the handler) with the old rule and the new one, and checks the compat source keeps the new rule.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPAT = REPO / "recovered" / "compat" / "VitaHotScriptCuts.cs"
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

HARNESS = r"""
using System;

static class Harness
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    sealed class Renderer { public int sortingOrder; public int writes; }

    // The old handler: skip when the order equals the one it wrote last.
    sealed class CachedHandler
    {
        int last; bool valid;
        public void Run(Renderer target, Renderer self, int offset)
        {
            int order = target.sortingOrder + offset;
            if (valid && order == last) return;
            self.sortingOrder = order; self.writes++;
            last = order; valid = true;
        }
    }

    // The new handler: skip when the renderer already holds the order.
    static void CurrentValueHandler(Renderer target, Renderer self, int offset)
    {
        int order = target.sortingOrder + offset;
        if (self.sortingOrder != order) { self.sortingOrder = order; self.writes++; }
    }

    // One chest: the box's order (SortOrderSetter) at each frame, the lid's Animator default (captured at bind), the
    // lid's offset. Returns the first frame whose LateUpdate leaves the lid at or below the box, or -1.
    static int Run(bool currentValue, int[] boxOrders, int animatorDefault, int offset, out int writes)
    {
        var box = new Renderer();
        var lid = new Renderer { sortingOrder = animatorDefault };
        var cached = new CachedHandler();
        int bad = -1;
        for (int f = 0; f < boxOrders.Length; f++)
        {
            box.sortingOrder = boxOrders[f];      // Update: SortOrderSetter
            lid.sortingOrder = animatorDefault;   // Animator: write defaults (Lock doesn't animate m_SortingOrder)
            if (currentValue) CurrentValueHandler(box, lid, offset);
            else cached.Run(box, lid, offset);    // LateUpdate: SetSortOrderByAnotherSpriteRenderer
            if (lid.sortingOrder <= box.sortingOrder && bad < 0) bad = f;
        }
        writes = lid.writes;
        return bad;
    }

    public static int Main()
    {
        // Corridor: the Animator captured the lid's order (box + 1) at bind; later the box's order rises (SortOrderSetter
        // re-picks its nearest pivot as the player comes close), the handler writes once, and from the next frame the
        // Animator's stale default stands under the old rule.
        int[] corridor = { -2717, -2717, -2700, -2700, -2700 };
        int w;
        Assert(Run(false, corridor, -2716, 1, out w) == 3, "old rule: the lid falls behind the box once its order is cached");
        Assert(Run(true, corridor, -2716, 1, out w) == -1, "new rule: the lid stays above the box every frame");

        // Default above the box's later orders: the old rule leaves a stale (too high) order; the new one tracks.
        int[] hall = { -4270, -4270, -4255, -4255 };
        Assert(Run(true, hall, -4269, 1, out w) == -1, "new rule: tracks the box when it moves");

        // Nothing else writes: the new rule writes only on change (once here).
        var box = new Renderer { sortingOrder = -100 };
        var lid = new Renderer { sortingOrder = 0 };
        for (int f = 0; f < 5; f++) CurrentValueHandler(box, lid, 1);
        Assert(lid.writes == 1 && lid.sortingOrder == -99, "new rule: one write when nothing else writes");

        Console.WriteLine("VITA_HOT_SCRIPT_CUTS_UNIT_OK");
        return 0;
    }
}
"""


def handler_body(src, name):
    m = re.search(r"public static \w+ " + name + r"\(.*?\n        \}\n", src, re.S)
    if not m:
        raise AssertionError(name + " not found in VitaHotScriptCuts.cs")
    return m.group(0)


class VitaHotScriptCutsTest(unittest.TestCase):
    def test_source_compares_current_values(self):
        src = COMPAT.read_text(encoding="utf-8")
        sort = handler_body(src, "HandleSetSortOrder")
        self.assertIn("sr.sortingOrder != order", sort)
        self.assertIn("psr.sortingOrder != order", sort)
        self.assertNotIn("LastOrder", src)
        self.assertNotIn("OrderValid", src)
        sync = handler_body(src, "HandleSpriteSync")
        for check in ("sr.sprite != targetSprite", "sr.flipX != targetFlipX", "sr.flipY != targetFlipY",
                      "sr.maskInteraction != targetMask", "c.SelfTransform.localPosition != v"):
            self.assertIn(check, sync)
        for stale in ("LastSprite", "LastFlipX", "LastFlipY", "LastMask", "LastLocalY", "c.Valid", "c.Cleared"):
            self.assertNotIn(stale, sync)

    def test_mirror_render_camera_to_sprite_try_finally_cleanup(self):
        src = COMPAT.read_text(encoding="utf-8")
        mirror_render = handler_body(src, "HandleMirrorRenderCameraToSprite")
        self.assertIn("RenderTexture prevCamTarget = cam.targetTexture;", mirror_render)
        self.assertIn("RenderTexture prevActive = RenderTexture.active;", mirror_render)
        self.assertIn("try", mirror_render)
        self.assertIn("finally", mirror_render)
        finally_block = mirror_render.split("finally", 1)[1]
        self.assertIn("cam.targetTexture = prevCamTarget;", finally_block)
        self.assertIn("RenderTexture.active = prevActive;", finally_block)
        self.assertIn("RenderTexture.ReleaseTemporary(temp);", finally_block)
        self.assertIn("UnityEngine.Object.Destroy(createdTex);", finally_block)

    def test_mirror_mpa_and_sort_source_invariants(self):
        src = COMPAT.read_text(encoding="utf-8")
        mirror_late = handler_body(src, "HandleMirrorLateUpdate")
        # Mirror range bounds must be read live (no stale pivot-keyed range cache).
        self.assertIn("c.RangeTransform.position + range.offset", mirror_late)
        self.assertIn("range.size", mirror_late)
        self.assertNotIn("RefreshMirrorRangeCache", src)
        # SetSortOrder must never permanently unregister from FrameCallbackHub.
        sort = handler_body(src, "HandleSetSortOrder")
        self.assertNotIn("FrameCallbackHub.Unregister", sort)
        self.assertIn("ShouldPollStaticSortThisFrame", sort)
        # MaterialPropertyAnimator must enforce exclusive ownership, exclude external MPB writers,
        # demote immediately if an external MPB appears while BlockCleared, and preserve baseMat across VitaLowDistort.
        mpa = handler_body(src, "HandleMaterialPropertyAnimatorApply")
        self.assertIn("IsMaterialPropertyAnimatorExclusive", mpa)
        self.assertIn("GetComponentInParent<ToJ.Mask>(true)", mpa)
        self.assertIn("GetComponentInParent<SpriteFlasher>(true)", mpa)
        self.assertIn("GetComponentInParent<FireFXController>(true)", mpa)
        self.assertIn("GetComponent<ParticleFollowCanvasGroupAlpha>()", mpa)
        self.assertIn("GetComponent<USprite>()", mpa)
        self.assertIn("GetComponent<SlicedSprite>()", mpa)
        self.assertIn("if (c.BlockCleared && r.HasPropertyBlock())", mpa)
        self.assertIn("DemoteRendererMpasToNonExclusive", mpa)
        self.assertIn("IsIdleGlitchClone", mpa)
        self.assertIn("ResolveBaseMaterialForRenderer", src)
        self.assertIn("NotifyRendererBaseMaterialReplaced", src)
        distort_src = (REPO / "recovered" / "compat" / "VitaLowDistort.cs").read_text(encoding="utf-8")
        self.assertIn("ResolveBaseMaterialForRenderer", distort_src)
        self.assertIn("NotifyRendererBaseMaterialReplaced", distort_src)
        self.assertNotIn("DeadKwFade", distort_src)

    def test_frame_order(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "t.cs"
            exe = Path(td) / "t.exe"
            cs.write_text(HARNESS, encoding="utf-8")
            r = subprocess.run([str(csc), "-nologo", f"-out:{exe}", str(cs)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("VITA_HOT_SCRIPT_CUTS_UNIT_OK", r2.stdout)

    def test_mirror_rules_crop_visibility_and_budget(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        mirror_driver = r"""
using System;
using RubCompat;

static class MirrorRulesDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        // 1. Resolution defaults & clamping.
        Assert(VitaMirrorRules.ResolveMirrorSize(true, null) == 192, "Vita default Mirror size = 192");
        Assert(VitaMirrorRules.ResolveMirrorSize(false, null) == 500, "PC default Mirror size = 500");
        Assert(VitaMirrorRules.ResolveMirrorSize(true, "256") == 256, "Explicit env size 256");
        Assert(VitaMirrorRules.ResolveMirrorSize(true, "16") == 64, "Min clamp 64");
        Assert(VitaMirrorRules.ResolveMirrorSize(true, "999") == 500, "Max clamp 500");
        Assert(VitaMirrorRules.ResolveMirrorSize(true, "bogus") == 192, "Invalid env falls back");

        // 2. Crop & PPU math preserves exact world-space size across all real level35 BGSize shapes.
        float[,] shapes = {
            { 500f, 500f }, { 250f, 500f }, { 150f, 150f }, { 300f, 500f },
            { 200f, 280f }, { 200f, 200f }, { 200f, 450f }, { 500f, 250f }
        };
        for (int i = 0; i < shapes.GetLength(0); i++)
        {
            float bx = shapes[i, 0], by = shapes[i, 1];
            int cw, ch, x0, y0;
            float ppu;
            VitaMirrorRules.ComputeMirrorCrop(bx, by, 192, out cw, out ch, out x0, out y0, out ppu);
            Assert(cw >= 1 && cw <= 192 && ch >= 1 && ch <= 192, "crop in bounds");
            Assert(x0 >= 0 && x0 + cw <= 192 && y0 >= 0 && y0 + ch <= 192, "ReadPixels rect inside 192x192 RT");
            Assert(Math.Abs(ppu - 38.4f) < 1e-4f, "192px PPU = 38.4");
            float worldW = cw / ppu;
            float worldH = ch / ppu;
            Assert(Math.Abs(worldW - bx / 100f) <= (1f / ppu) + 1e-4f, "world width matches BGSize.x/100");
            Assert(Math.Abs(worldH - by / 100f) <= (1f / ppu) + 1e-4f, "world height matches BGSize.y/100");
        }

        // 3. Visibility classification (Main Camera ortho 5.5 -> halfH=5.5, halfW=9.78).
        float hw = 9.78f, hh = 5.5f;
        Assert(VitaMirrorRules.ClassifyMirrorVisibility(0f, 0f, 0f, 0f, hw, hh) == VitaMirrorRules.VisibilityOnScreen,
            "center mirror is OnScreen");
        Assert(VitaMirrorRules.ClassifyMirrorVisibility(12.0f, 8.0f, 0f, 0f, hw, hh) == VitaMirrorRules.VisibilityOnScreen,
            "mirror within +3.0u tight margin is OnScreen");
        Assert(VitaMirrorRules.ClassifyMirrorVisibility(14.5f, 0f, 0f, 0f, hw, hh) == VitaMirrorRules.VisibilityWarmMargin,
            "mirror at +4.7u outside frustum is WarmMargin");
        Assert(VitaMirrorRules.ClassifyMirrorVisibility(20.0f, 0f, 0f, 0f, hw, hh) == VitaMirrorRules.VisibilityOffCamera,
            "mirror in next room (+10.2u outside frustum) is OffCamera");
        Assert(VitaMirrorRules.ClassifyMirrorVisibility(0f, 15.0f, 0f, 0f, hw, hh) == VitaMirrorRules.VisibilityOffCamera,
            "mirror above room (+9.5u outside frustum) is OffCamera");

        // 4. Per-frame capture budgets.
        Assert(!VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityOffCamera, 0), "OffCamera never captures");
        Assert(VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityWarmMargin, 0), "WarmMargin captures #0");
        Assert(VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityWarmMargin, 1), "WarmMargin captures #1");
        Assert(!VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityWarmMargin, 2), "WarmMargin stops at budget=2");
        Assert(VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityOnScreen, 3), "OnScreen captures up to budget=4");
        Assert(!VitaMirrorRules.CanCaptureMirror(VitaMirrorRules.VisibilityOnScreen, 4), "OnScreen stops at budget=4");

        // 5. Reflection inRange check matches Mirror.LateUpdate exactly (pivotY * 2 - playerY + centerOffY),
        //    and responds immediately to independent range movement or collider resize.
        // Mirror at pivot=(10, 5), centerOff=(0, 0.429), rangeCenter=(10.0387, 6.6742), half=(0.9926, 1.7681).
        Assert(VitaMirrorRules.ComputeMirrorInRange(10.0f, 4.0f, 5.0f, 0f, 0.429f, 10.0387f, 6.6742f, 0.9926f, 1.7681f),
            "player directly in front of mirror is inRange");
        Assert(!VitaMirrorRules.ComputeMirrorInRange(13.0f, 4.0f, 5.0f, 0f, 0.429f, 10.0387f, 6.6742f, 0.9926f, 1.7681f),
            "player 3u right of mirror is out of range");
        Assert(VitaMirrorRules.ComputeMirrorInRange(13.0f, 4.0f, 5.0f, 0f, 0.429f, 13.0387f, 6.6742f, 0.9926f, 1.7681f),
            "moving range independently of pivot brings player into range");
        Assert(VitaMirrorRules.ComputeMirrorInRange(13.0f, 4.0f, 5.0f, 0f, 0.429f, 10.0387f, 6.6742f, 4.0f, 1.7681f),
            "resizing range collider independently of pivot brings player into range");
        Assert(!VitaMirrorRules.ComputeMirrorInRange(10.0f, 1.0f, 5.0f, 0f, 0.429f, 10.0387f, 6.6742f, 0.9926f, 1.7681f),
            "player far below mirror (reflY=9, cy=9.429 > 6.674+1.768) is out of range");
        // Strict inequality (<, matching Mirror.LateUpdate clt/bge.un): exact boundary is out of range.
        Assert(!VitaMirrorRules.ComputeMirrorInRange(11.0f, 4.0f, 5.0f, 0f, 0.5f, 10.0f, 6.5f, 1.0f, 1.5f),
            "exact half-width boundary is strictly out of range");

        // 6. Static-target SetSortOrder staggered throttle state machine (never permanently unregistered).
        bool settled = false;
        int sOrder = 0, sFrame = -1, sStable = 0, sEpoch = 0;
        // Dynamic target (eligible == false): never settles.
        Assert(!VitaMirrorRules.UpdateStaticSortState(false, false, -100, 1, 0, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled,
            "ineligible target never settles");

        // Static target: writes on frame 10, stable on frames 11 & 12 -> enters staggered throttle on frame 12.
        settled = false; sFrame = -1; sStable = 0; sEpoch = 0;
        Assert(VitaMirrorRules.UpdateStaticSortState(true, true, -500, 10, 1, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled && sStable == 0,
            "frame 10 initial write resets stable count");
        // Same-frame duplicate call must not advance stable count.
        Assert(VitaMirrorRules.UpdateStaticSortState(true, false, -500, 10, 1, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled && sStable == 0,
            "same-frame call does not advance stable count");
        Assert(VitaMirrorRules.UpdateStaticSortState(true, false, -500, 11, 1, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled && sStable == 1,
            "frame 11 stable -> count 1");
        Assert(VitaMirrorRules.UpdateStaticSortState(true, false, -500, 12, 1, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && settled && sStable == 2 && sEpoch == 1,
            "frame 12 stable -> enters staggered throttle");

        // Staggered throttle polls exactly 1 out of every 16 frames while epoch is unchanged.
        int polled = 0;
        for (int f = 13; f < 13 + 16; f++)
            if (VitaMirrorRules.ShouldPollStaticSortThisFrame(settled, f, 3, 1, sEpoch)) polled++;
        Assert(polled == 1, "settled follower polls exactly 1/16 frames");

        // SortOrderSetter.OnEnable() bumps epoch -> wakes immediately on the very next frame regardless of stagger!
        Assert(VitaMirrorRules.ShouldPollStaticSortThisFrame(settled, 14, 3, 2, sEpoch),
            "epoch bump wakes settled follower with 0-frame latency");
        // If target order stayed unchanged after epoch wake, follower updates epoch and stays settled.
        Assert(VitaMirrorRules.UpdateStaticSortState(true, false, -500, 14, 2, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && settled && sEpoch == 2,
            "unchanged target stays settled after epoch check");
        // If a late mutation occurs on a subsequent poll (or epoch wake), follower immediately leaves throttle!
        Assert(!VitaMirrorRules.UpdateStaticSortState(true, true, -480, 29, 2, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled,
            "late target mutation wakes settled follower back to full-rate");
        Assert(VitaMirrorRules.ShouldPollStaticSortThisFrame(settled, 30, 3, 2, sEpoch),
            "unsettled follower polls every frame");

        // External writer (e.g. Animator write-defaults) overwrites on frame 12 after frame 11 was stable -> cancels throttling!
        settled = false; sFrame = -1; sStable = 0; sEpoch = 0;
        Assert(VitaMirrorRules.UpdateStaticSortState(true, true, -500, 10, 0, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled, "f10 init");
        Assert(VitaMirrorRules.UpdateStaticSortState(true, false, -500, 11, 0, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled && sStable == 1, "f11 stable");
        Assert(!VitaMirrorRules.UpdateStaticSortState(true, true, -500, 12, 0, ref settled, ref sOrder, ref sFrame, ref sStable, ref sEpoch) && !settled,
            "external write on frame 12 cancels throttling");

        // 7. MaterialPropertyAnimator exclusive ownership rule (protects multi-MPA renderers like Level 26 renderer 6756).
        Assert(VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 1, false, false, false),
            "single MPA with clean renderer is exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(2, 1, false, false, false),
            "multiple active MPAs targeting same renderer across objects is non-exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 4, false, false, false),
            "multiple MPA components on same renderer is non-exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 1, true, false, false),
            "renderer with pre-existing external PropertyBlock is non-exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 1, false, true, false),
            "renderer with SpriteFlasher is non-exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 1, false, false, true),
            "renderer with FireFXController is non-exclusive");
        Assert(!VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(1, 1, false, false, false, true),
            "renderer with ToJ.Mask/ParticleFollowCanvasGroupAlpha/USprite/SlicedSprite is non-exclusive");

        Console.WriteLine("VITA_MIRROR_RULES_UNIT_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "m.cs"
            exe = Path(td) / "m.exe"
            cs.write_text(mirror_driver, encoding="utf-8")
            rules_cs = REPO / "recovered" / "compat" / "VitaMirrorRules.cs"
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{exe}", str(rules_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("VITA_MIRROR_RULES_UNIT_OK", r2.stdout)

    def test_sort_order_setter_particle_reacquires_destroyed_psr(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using UnityEngine;
using RubCompat;

namespace UnityEngine
{
    public struct Vector3 { public float x, y, z; }

    public class Object
    {
        public bool Destroyed;
        public static implicit operator bool(Object o) { return !ReferenceEquals(o, null) && !o.Destroyed; }
    }

    public class Transform : Object
    {
        public Vector3 position;
    }

    public class ParticleSystemRenderer : Object
    {
        public bool enabled = true;
        int m_Order;
        public int OrderWrites;
        public int OrderReads;
        public int sortingOrder
        {
            get { OrderReads++; return m_Order; }
            set { m_Order = value; OrderWrites++; }
        }
    }

    public class ParticleSystem : Object
    {
        public ParticleSystemRenderer ActivePsr;
        public int GetComponentCalls;
        public T GetComponent<T>() where T : class
        {
            GetComponentCalls++;
            return ActivePsr as T;
        }
    }
}

public class SortOrderSetterParticle
{
    public Transform transform = new Transform();
    public int offset;
    public ParticleSystem ActivePs;
    public int GetComponentCalls;
    public T GetComponent<T>() where T : class
    {
        GetComponentCalls++;
        return ActivePs as T;
    }
}

static class SortParticleDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        var psr1 = new ParticleSystemRenderer();
        var ps = new ParticleSystem { ActivePsr = psr1 };
        var setter = new SortOrderSetterParticle { ActivePs = ps, offset = 5 };
        setter.transform.position = new Vector3 { y = 2.0f };

        ParticleSystemRenderer fieldPsr = null;
        object cache = null;

        // 1. Initial call acquires psr1 and sets sortingOrder = (int)(2.0 * -100) + 5 = -195.
        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(ReferenceEquals(fieldPsr, psr1), "acquired psr1");
        Assert(psr1.sortingOrder == -195 && psr1.OrderWrites == 1, "initial sortingOrder set once");
        Assert(setter.GetComponentCalls == 1 && ps.GetComponentCalls == 1, "1 GetComponent pair on init");

        // 2. Repeated call at same position does 0 GetComponent calls, 0 redundant sortingOrder reads or writes.
        int readsBefore = psr1.OrderReads;
        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(setter.GetComponentCalls == 1 && ps.GetComponentCalls == 1, "0 GetComponent on steady live psr");
        Assert(psr1.OrderWrites == 1 && psr1.OrderReads == readsBefore, "0 redundant sortingOrder reads/writes when stationary");

        // 2b. Disabled ParticleSystemRenderer early-outs without writing.
        psr1.enabled = false;
        setter.transform.position = new Vector3 { y = 9.0f };
        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(psr1.OrderWrites == 1, "disabled psr skips sortingOrder write");
        psr1.enabled = true;

        // 3. P2 regression: destroy psr1 and replace it on the ParticleSystem with psr2.
        psr1.Destroyed = true;
        var psr2 = new ParticleSystemRenderer();
        ps.ActivePsr = psr2;
        setter.transform.position = new Vector3 { y = 3.5f };

        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(ReferenceEquals(fieldPsr, psr2), "reacquired replacement psr2 after psr1 destruction");
        Assert(psr2.sortingOrder == -345 && psr2.OrderWrites == 1, "updated replacement psr2 sortingOrder");
        Assert(setter.GetComponentCalls == 2 && ps.GetComponentCalls == 2, "reacquired via GetComponent once");

        // 4. Steady call with live psr2 skips GetComponent again.
        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(setter.GetComponentCalls == 2 && ps.GetComponentCalls == 2, "0 GetComponent on steady live psr2");
        Assert(psr2.OrderWrites == 1, "0 redundant writes on steady psr2");

        // 5. Destroy psr2 with NO replacement -> returns cleanly without throwing.
        psr2.Destroyed = true;
        ps.ActivePsr = null;
        VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setter, ref fieldPsr, ref cache);
        Assert(!fieldPsr, "null/destroyed psr handled safely");

        // 6. A/B revert pool lifecycle + ordering regression (Finding 4):
        //    (a) An emitter that was active-at-cut, stopped (psr.enabled = false), and returned to
        //        its pool (activeInHierarchy = false) before revert MUST still restore psr.enabled = true!
        //    (b) Re-enabling psr BEFORE re-enabling SortOrderSetterParticle ensures OnlySetOnStart=true
        //        sparks synchronously recompute sortingOrder in OnEnable() (reversing the order skips it).
        {
            var psrPool = new ParticleSystemRenderer();
            var psPool = new ParticleSystem { ActivePsr = psrPool };
            var setterPool = new SortOrderSetterParticle { ActivePs = psPool, offset = 3 };
            setterPool.transform.position = new Vector3 { y = 1.0f };
            ParticleSystemRenderer poolField = null;
            object poolCache = null;

            // Initial pre-cut sort at y=1.0 -> -97.
            VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setterPool, ref poolField, ref poolCache);
            Assert(psrPool.sortingOrder == -97, "initial pooled spark order -97");

            // Cut stops psr and disables SortOrderSetterParticle; emitter later moves to y=4.0 and
            // returns to pool (activeInHierarchy=false) before revert.
            psrPool.enabled = false;
            setterPool.transform.position = new Vector3 { y = 4.0f };

            // First verify the old buggy order (SortOrderSetterParticle.OnEnable BEFORE psr.enabled=true)
            // fails to update sortingOrder:
            VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setterPool, ref poolField, ref poolCache);
            Assert(psrPool.sortingOrder == -97, "OnEnable while psr still disabled leaves sortingOrder stale");

            // Now apply the fixed RevertLow() rule + order:
            // Step 1: restore psr.enabled unconditionally even though the pooled GO is inactive!
            Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, false, false),
                "active-at-cut pooled emitter returned to pool before revert MUST restore psr.enabled");
            psrPool.enabled = true;
            // Step 2: re-enable SortOrderSetterParticle -> synchronous OnEnable() -> HandleSortOrderSetterParticleSet
            VitaHotScriptCuts.HandleSortOrderSetterParticleSet(setterPool, ref poolField, ref poolCache);
            Assert(psrPool.sortingOrder == -397,
                "restoring psr.enabled BEFORE SortOrderSetterParticle updates sortingOrder synchronously on revert, got " + psrPool.sortingOrder);
        }

        Console.WriteLine("SORT_PARTICLE_PROD_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "sp.cs"
            exe = Path(td) / "sp.exe"
            cs.write_text(driver, encoding="utf-8")
            prod_cs = REPO / "recovered" / "compat" / "VitaHotSortParticle.cs"
            rules_cs = REPO / "recovered" / "compat" / "VitaLowRules.cs"
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{exe}", str(prod_cs), str(rules_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("SORT_PARTICLE_PROD_OK", r2.stdout)

    def test_plague_fmod_movewater_rules_and_invariants(self):
        src = COMPAT.read_text(encoding="utf-8")
        pw = handler_body(src, "HandlePoisonWaterUpdate")
        # PoisonWaterLifecycle must compare against live target values (port#153 rule).
        self.assertIn("c.SelfTransform.localScale != wantScale", pw)
        self.assertIn("Color col = mask.color;", pw)
        self.assertIn("if (col.a != a)", pw)
        self.assertNotIn("LastScale", pw)
        self.assertNotIn("LastAlpha", pw)

        # PlagueRootBody.LateUpdate must check frame count BEFORE reading Animator.enabled.
        late = handler_body(src, "HandlePlagueBodyLateUpdate")
        self.assertLess(late.index("ShouldSleepPlagueAnimator"), late.index("anim.enabled"))

        # HandlePlagueBodyUpdate must short-circuit !isMoveing BEFORE dereferencing self.bodyManager (PR #234 review).
        body_upd = handler_body(src, "HandlePlagueBodyUpdate")
        self.assertIn("if (!isMoveing || (moveSpeed = self.bodyManager.moveSpeed) == 0f)", body_upd)

        # SetPlagueBodyFlipCached must guard NaN identically to shipped IL via ComputePlagueFlipSign.
        self.assertIn("int sign = ComputePlagueFlipSign(x);", src)

        # VitaSwitchCuts must clear camera-kind reference cache and logged owner on scene load.
        sw_src = (REPO / "recovered" / "compat" / "VitaSwitchCuts.cs").read_text(encoding="utf-8")
        self.assertIn("s_MaskCamRefCount = 0;", sw_src)
        self.assertIn("s_MaskLoggedOwner = null;", sw_src)

        # first-use.txt: Round (resources.assets:662) must be prewarmed via `tex` rows (not `obj` rows),
        # and 8 MiB defeat-screen BlackBlockAround_MissionFailed (resources.assets:280) must NOT be prewarmed in WitchLevel.
        fu_lines = (REPO / "recovered" / "first-use.txt").read_text(encoding="utf-8").splitlines()
        fu_set = set(fu_lines)
        for sc in ("BeastLevel", "CultLevel", "DarkRubyLevel", "EyesTreeLevel", "PlagueRootLevel", "WitchLevel", "Witch_FirstRunLevel"):
            self.assertIn(f"{sc}\ttex\tresources.assets\t662\tL\t28\t144\tRound", fu_set, f"{sc} missing Round tex prewarm")
            self.assertNotIn(f"{sc}\tobj\tresources.assets\t662\tL\t28\t144\tRound", fu_set, f"{sc} must not use obj L row for Round")
        self.assertNotIn("WitchLevel\ttex\tresources.assets\t280\tL\t28\t168\tBlackBlockAround_MissionFailed", fu_set)
        # Boss audio banks and combat VFX textures must be preopened/prewarmed via L (not LP) so mid-fight loads never stall.
        for row in (
            "MasterLevel\tbank\tMasterMT.bank\t0\tL\t0\t74\tMasterMT.bank",
            "MasterLevel\tbank\tWitchCore.bank\t0\tL\t0\t114\tWitchCore.bank",
            "MasterLevel\ttex\tsharedassets21.assets\t89\tL\t28\t152\tSmoke_10-1",
            "MasterLevel\ttex\tsharedassets21.assets\t90\tL\t28\t152\tSmoke_10-2",
            "MasterLevel\ttex\tsharedassets21.assets\t23\tL\t28\t152\tSmoke_10_1-1",
            "MasterLevel\ttex\tsharedassets21.assets\t84\tL\t28\t152\tSmoke_10_1-2",
            "MasterLevel\ttex\tsharedassets21.assets\t50\tL\t28\t152\tBigCircle",
            "EyesTreeLevel\tbank\tEyesTree.bank\t0\tL\t0\t36\t",
            "EyesTreeLevel\ttex\tresources.assets\t583\tL\t28\t148\tpalette-cool",
            "EyesTreeLevel\ttex\tresources.assets\t542\tL\t28\t160\tUI_DistanceWarningArc",
            "EyesTreeLevel\ttex\tresources.assets\t259\tL\t28\t148\tRock_Crack",
            "BeastLevel\tbank\tBeast.bank\t0\tL\t0\t86\tBeast.bank",
            "NestlingLevel\tbank\tNestling.bank\t0\tL\t0\t95\tNestling.bank",
            "CultLevel\tbank\tPriestCore.bank\t0\tL\t0\t23\tPriestCore.bank",
            "DarkRubyLevel\tbank\tCampfire.bank\t0\tL\t0\t49\tCampfire.bank",
        ):
            self.assertIn(row, fu_set, f"first-use.txt missing required boss prewarm row: {row!r}")
        for lp_row in (
            "MasterLevel\ttex\tsharedassets21.assets\t89\tLP\t28\t152\tSmoke_10-1",
            "MasterLevel\ttex\tsharedassets21.assets\t90\tLP\t28\t152\tSmoke_10-2",
        ):
            self.assertNotIn(lp_row, fu_set, f"first-use.txt must prewarm as L (not LP): {lp_row!r}")

        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using RubCompat;

static class PlagueRulesDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        // 1. FMOD distance pan 30Hz staggered cadence: never skips when forced or uncached;
        //    alternates 1-on/1-off after initial sync across staggered emitters.
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanFrame(true, true, 101, 0), "forced update never skipped");
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanFrame(false, false, 101, 0), "uncached emitter never skipped");
        int ran0 = 0, ran1 = 0;
        for (int f = 100; f < 120; f++)
        {
            if (!VitaHotScriptCuts.ShouldSkipFmodPanFrame(false, true, f, 0)) ran0++;
            if (!VitaHotScriptCuts.ShouldSkipFmodPanFrame(false, true, f, 1)) ran1++;
        }
        Assert(ran0 == 10 && ran1 == 10, "staggered cadence runs exactly 50% of frames");
        Assert(VitaHotScriptCuts.ShouldSkipFmodPanFrame(false, true, 100, 0) !=
               VitaHotScriptCuts.ShouldSkipFmodPanFrame(false, true, 100, 1),
            "adjacent stagger offsets run on opposite frames");

        // 2. FMOD pan movement deadband (0.05 world units).
        Assert(VitaHotScriptCuts.ShouldSkipFmodPanMove(false, true, true, 0.01f, -0.02f, 0.03f, 0.01f),
            "sub-0.05u drift skips");
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanMove(false, true, true, 0.06f, 0f, 0f, 0f),
            ">=0.05u self move updates");
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanMove(false, true, true, 0f, 0f, 0f, -0.06f),
            ">=0.05u player move updates");
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanMove(true, true, true, 0f, 0f, 0f, 0f),
            "forced never skips");
        Assert(!VitaHotScriptCuts.ShouldSkipFmodPanMove(false, true, false, 0f, 0f, 0f, 0f),
            "handle change never skips");

        // 3. MoveOnWaterFX rotation math parity (threshold 0.02u + Atan2 * Rad2Deg).
        float deg;
        Assert(!VitaHotScriptCuts.ComputeMoveOnWaterRotationZ(0.01f, 0.01f, out deg), "dist ~0.014 <= 0.02 skips");
        Assert(!VitaHotScriptCuts.ComputeMoveOnWaterRotationZ(0.02f, 0f, out deg), "exact boundary 0.02 skips");
        Assert(VitaHotScriptCuts.ComputeMoveOnWaterRotationZ(1f, 0f, out deg) && Math.Abs(deg - 0f) < 1e-4f, "+X -> 0 deg");
        Assert(VitaHotScriptCuts.ComputeMoveOnWaterRotationZ(0f, 1f, out deg) && Math.Abs(deg - 90f) < 1e-4f, "+Y -> 90 deg");
        Assert(VitaHotScriptCuts.ComputeMoveOnWaterRotationZ(-1f, -1f, out deg) && Math.Abs(deg - (-135f)) < 1e-3f, "-X,-Y -> -135 deg");

        // 4. PlagueRootBody.LateUpdate animator sleep check & SetFlip NaN guard.
        Assert(!VitaHotScriptCuts.ShouldSleepPlagueAnimator(50, 50), "same frame stays awake");
        Assert(!VitaHotScriptCuts.ShouldSleepPlagueAnimator(49, 50), "earlier frame stays awake");
        Assert(VitaHotScriptCuts.ShouldSleepPlagueAnimator(51, 50), "next frame sleeps");
        Assert(VitaHotScriptCuts.ComputePlagueFlipSign(1.5f) == 1, "+x -> +1");
        Assert(VitaHotScriptCuts.ComputePlagueFlipSign(-0.25f) == -1, "-x -> -1");
        Assert(VitaHotScriptCuts.ComputePlagueFlipSign(0f) == 0, "+0 -> 0");
        Assert(VitaHotScriptCuts.ComputePlagueFlipSign(-0f) == 0, "-0 -> 0");
        Assert(VitaHotScriptCuts.ComputePlagueFlipSign(float.NaN) == 0, "NaN must be a no-op");

        // 5. Single-pass SamplePathSpacing matches naive per-segment walk.
        float[] xs = { 0f, 1f, 1f, 4f };
        float[] ys = { 0f, 0f, 2f, 2f };
        // Segment lengths: 1.0, 2.0, 3.0 -> cumulative: 0, 1, 3, 6.
        int si = 0; float sd = 0f; float ox, oy;
        VitaHotScriptCuts.SamplePathSpacing(xs, ys, 4, 0.5f, ref si, ref sd, out ox, out oy);
        Assert(si == 0 && Math.Abs(ox - 0.5f) < 1e-5f && Math.Abs(oy - 0f) < 1e-5f, "s=0.5");
        VitaHotScriptCuts.SamplePathSpacing(xs, ys, 4, 2.0f, ref si, ref sd, out ox, out oy);
        Assert(si == 1 && Math.Abs(ox - 1.0f) < 1e-5f && Math.Abs(oy - 1.0f) < 1e-5f, "s=2.0");
        VitaHotScriptCuts.SamplePathSpacing(xs, ys, 4, 4.5f, ref si, ref sd, out ox, out oy);
        Assert(si == 2 && Math.Abs(ox - 2.5f) < 1e-5f && Math.Abs(oy - 2.0f) < 1e-5f, "s=4.5");
        VitaHotScriptCuts.SamplePathSpacing(xs, ys, 4, 9.0f, ref si, ref sd, out ox, out oy);
        Assert(si == 3 && Math.Abs(ox - 4.0f) < 1e-5f && Math.Abs(oy - 2.0f) < 1e-5f, "s=9.0 clamps to last point");

        Console.WriteLine("PLAGUE_RULES_PROD_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "pr.cs"
            exe = Path(td) / "pr.exe"
            cs.write_text(driver, encoding="utf-8")
            rules_cs = REPO / "recovered" / "compat" / "VitaHotPlagueRules.cs"
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{exe}", str(rules_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("PLAGUE_RULES_PROD_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
