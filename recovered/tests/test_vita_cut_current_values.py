"""Vita boss/arena script cuts: a handler skips a write only when the target already holds the value.

The rule port#153 gave VitaHotScriptCuts, applied to VitaBossScriptCuts and VitaArenaScriptCuts. The game's scripts
write every frame; the Vita handlers skip redundant writes and must decide by the target's current value, not by what
they wrote last or by the inputs they last wrote from. Something else can change the target between two calls:
- an Animator (481 LightFlash objects' clips animate the light's m_Color.a; once the Animator stops writing, the
  game's next HubUpdate puts its own alpha back, a handler that compared with its last alpha didn't);
- for a world position, any ancestor that moves (the player's screen fire, GamePlayCore/Player/Debuffs/Combustion/
  ScreenFX, under the player's Rigidbody2D; the mask cameras CameraSizeSetFromMain aligns under WitchCore's and
  MasterCore's; ParallaxObjects under an animated parent; the witch cutscenes' PlayerTransforms);
- another script (ControlTipSpacingSet.Update sizes texts TextAutoSetRectSize also sizes).

The harness replays those frame orders with the old rule and the new one, and the source checks keep the new rule.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOSS = REPO / "recovered" / "compat" / "VitaBossScriptCuts.cs"
ARENA = REPO / "recovered" / "compat" / "VitaArenaScriptCuts.cs"

CSC_PATHS = (
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
)

HARNESS = r"""
using System;

static class Harness
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    // A child transform whose world x is parent + local (enough for a translation-only parent).
    sealed class Tr
    {
        public float parent, local;
        public float World { get { return parent + local; } set { local = value - parent; } }
    }

    // Combustion screen fire / CameraSizeSetFromMain / PlayerTransform: copy a source's world x to a child of a
    // moving parent. Returns the largest gap between the target and the source over the frames.
    static float Follow(bool current, float[] source, float[] parent)
    {
        var t = new Tr();
        float last = 0f; bool has = false;
        float worst = 0f;
        for (int f = 0; f < source.Length; f++)
        {
            t.parent = parent[f];                 // physics / Animator moves the parent
            float want = source[f];               // LateUpdate: the main camera's (or player's) position
            if (current) { if (t.World != want) t.World = want; }
            else if (!has || want != last) { t.World = want; last = want; has = true; }
            worst = Math.Max(worst, Math.Abs(t.World - want));
        }
        return worst;
    }

    // LightFlash: the game's HubUpdate writes alpha; the light's Animator (write defaults) writes its own alpha after it
    // while it runs, then stops (the cutscene's art Animator turned off). Returns the alpha drawn on the last frame.
    static float Light(bool current, float lightAlpha, float animAlpha, int animFrames, int frames)
    {
        float a = 1f, last = 0f; bool has = false;
        for (int f = 0; f < frames; f++)
        {
            if (current) { if (a != lightAlpha) a = lightAlpha; }
            else if (!has || lightAlpha != last) { a = lightAlpha; last = lightAlpha; has = true; }
            if (f < animFrames) a = animAlpha;    // Animator update, after Update
        }
        return a;
    }

    // TextAutoSetRectSize: another script sets the text's bare size in Update; the game's LateUpdate puts the padded size
    // back. Returns the size drawn on the last frame.
    static float Text(bool current, int frames)
    {
        float size = 0f, applied = 0f; int stable = 0;
        const float bare = 100f, padded = 120f;
        for (int f = 0; f < frames; f++)
        {
            size = bare;                                    // ControlTipSpacingSet.Update
            bool skip = stable >= 2 && (!current || size == applied);
            if (!skip)
            {
                if (size != padded) size = padded;          // LateUpdate
                stable = applied == padded ? stable + 1 : 0;
                applied = padded;
            }
        }
        return size;
    }

    public static int Main()
    {
        // The player walks while burning; the camera is held at the arena's edge.
        float[] cam = { 0f, 0f, 0f, 0f, 0f, 0f };
        float[] player = { 0f, 0.5f, 1f, 1.5f, 2f, 2.5f };
        Assert(Follow(false, cam, player) > 2f, "old rule: the screen fire walks off with the player");
        Assert(Follow(true, cam, player) == 0f, "new rule: the screen fire stays on the camera");

        // The camera moves and the parent doesn't: both rules follow.
        float[] still = { 0f, 0f, 0f, 0f, 0f, 0f };
        Assert(Follow(false, player, still) == 0f && Follow(true, player, still) == 0f, "both follow a moving source");

        Assert(Light(false, 0.3f, 0.9f, 3, 6) == 0.9f, "old rule: the Animator's alpha stands once it stops");
        Assert(Light(true, 0.3f, 0.9f, 3, 6) == 0.3f, "new rule: the game's alpha comes back");

        Assert(Text(false, 6) == 100f, "old rule: the other script's size stands once the text is steady");
        Assert(Text(true, 6) == 120f, "new rule: the game's size comes back every frame");

        Console.WriteLine("VITA_CUT_CURRENT_VALUES_OK");
        return 0;
    }
}
"""


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


def handler_body(src, name):
    m = re.search(r"public static \w+ " + name + r"\(.*?\n        \}\n", src, re.S)
    if not m:
        raise AssertionError(name + " not found")
    return m.group(0)


def class_body(src, name):
    m = re.search(r"sealed class " + name + r"\s*\{.*?\n        \}\n", src, re.S)
    if not m:
        raise AssertionError(name + " not found")
    return m.group(0)


class VitaCutCurrentValuesTest(unittest.TestCase):
    def test_boss_cuts_compare_current_values(self):
        src = BOSS.read_text(encoding="utf-8")
        light = handler_body(src, "HandleLightFlashHubUpdate")
        self.assertIn("Color col = lightRenderer.color;", light)
        self.assertIn("if (col.a != a)", light)
        for stale in ("BaseR", "LastAlpha", "HasColor"):
            self.assertNotIn(stale, src)

        parallax = handler_body(src, "HandleParallaxLateUpdate")
        self.assertIn("Vec3Exact(c.SelfTr.position, want)", parallax)
        self.assertNotIn("LastPos", class_body(src, "ParallaxCache"))

        fx = handler_body(src, "SyncCombustionScreenFX")
        self.assertIn("Vec3Exact(tr.position, wantPos)", fx)
        self.assertIn("Vec3Exact(tr.localScale, wantScale)", fx)
        self.assertNotIn("LastPos", class_body(src, "CombustionCache"))

        text = handler_body(src, "HandleTextAutoSizeLateUpdate")
        self.assertIn("Vec2Exact(target.sizeDelta, c.LastApplied)", text)

    def test_arena_cuts_compare_current_values(self):
        src = ARENA.read_text(encoding="utf-8")
        for name, checks in (
            ("HandleGameOverLateUpdate", ("Vec3Exact(c.CamTr.position, mainPos)", "cam.fieldOfView != mainFov",
                                          "Vec3Exact(c.FollowPlayerTr.position, pPos)",
                                          "Vec3Exact(c.FollowCamTr.position, mainPos)")),
            ("HandleGameWinLateUpdate", ("Vec3Exact(c.CamTr.position, mainPos)", "cam.fieldOfView != mainFov")),
            ("HandleSliceScreenLateUpdate", ("Vec3Exact(fp.position, fpPos)", "Vec3Exact(c.PlayerCamTr.position, mainPos)",
                                             "Vec3Exact(c.EnemyCamTr.position, mainPos)")),
            ("HandleCameraSizeSetLateUpdate", ("camField.orthographicSize != mainOrtho", "c.CamTr.position != mainPos")),
            ("HandlePlayerTransformLateUpdate", ("Vec3Exact(selfTr.position, targetPos)",
                                                 "Vec3Exact(selfTr.localScale, newScale)")),
        ):
            body = handler_body(src, name)
            for check in checks:
                self.assertIn(check, body, name)
            for stale in ("c.Last", "c.Has"):
                self.assertNotIn(stale, body, name)
        for cls in ("GameOverCache", "GameWinCache", "SliceScreenCache", "CamSizeCache", "PlayerTransformCache"):
            self.assertNotIn("Last", class_body(src, cls), cls)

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
            self.assertIn("VITA_CUT_CURRENT_VALUES_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
