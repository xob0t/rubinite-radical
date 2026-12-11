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
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPAT = REPO / "recovered" / "compat" / "VitaHotScriptCuts.cs"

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


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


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


if __name__ == "__main__":
    unittest.main()
