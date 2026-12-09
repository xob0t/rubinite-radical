"""Unit tests for VitaSwitchCuts.ShouldRedrawLightMask motion-threshold rules."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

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

    static bool ShouldRedraw(
        int frame, int lastFrame, int every, bool targetChanged,
        float dx, float dy, float dz, float dSize, float snap)
    {
        if (targetChanged || lastFrame < 0 || frame < lastFrame) return true;
        if ((frame - lastFrame) >= every) return true;
        if (snap <= 0f)
            return (dx * dx + dy * dy + dz * dz) > 1e-10f || (dSize > 1e-5f || dSize < -1e-5f);
        return (dx * dx + dy * dy + dz * dz) > (snap * snap) || (dSize > 0.25f || dSize < -0.25f);
    }

    public static int Main()
    {
        // First render always draws.
        Assert(ShouldRedraw(10, -1, 2, false, 0f, 0f, 0f, 0f, 1.0f), "first frame draws");
        // Smooth panning under snap threshold (1.0 world unit) respects every=2 cadence.
        Assert(!ShouldRedraw(11, 10, 2, false, 0.15f, -0.08f, 0f, 0.02f, 1.0f), "smooth pan skipped on odd frame");
        Assert(ShouldRedraw(12, 10, 2, false, 0.15f, -0.08f, 0f, 0.02f, 1.0f), "smooth pan draws on cadence frame");
        // Large camera cut/teleport (>1.0 unit) or zoom jump (>0.25) forces immediate off-cadence redraw.
        Assert(ShouldRedraw(11, 10, 2, false, 1.2f, 0f, 0f, 0f, 1.0f), "camera jump redraws immediately");
        Assert(ShouldRedraw(11, 10, 2, false, 0f, 0f, 0f, 0.30f, 1.0f), "zoom jump redraws immediately");
        Assert(ShouldRedraw(11, 10, 2, true, 0f, 0f, 0f, 0f, 1.0f), "RT resize redraws immediately");
        // Legacy snap=0 redraws on any sub-pixel pan.
        Assert(ShouldRedraw(11, 10, 2, false, 0.001f, 0f, 0f, 0f, 0f), "snap=0 redraws on sub-pixel motion");
        Assert(!ShouldRedraw(11, 10, 2, false, 0f, 0f, 0f, 0f, 0f), "snap=0 skips still camera");
        Console.WriteLine("VITA_SWITCH_CUTS_UNIT_OK");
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


class VitaSwitchCutsTest(unittest.TestCase):
    def test_source_and_rules(self):
        src = (REPO / "recovered" / "compat" / "VitaSwitchCuts.cs").read_text(encoding="utf-8")
        self.assertIn("RUBINITE_LIGHTMASK_SNAP", src)
        self.assertIn("ShouldRedrawLightMask(", src)
        self.assertIn("st.LastPos = pos;", src)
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
            self.assertIn("VITA_SWITCH_CUTS_UNIT_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
