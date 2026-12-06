"""Tests for tools/reference-capture/capture.py's parse_calls (a route's RubTrace.LoadLevel warps) and make_plan."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import argparse  # noqa: E402

from capture import make_plan, parse_calls  # noqa: E402


class ParseCalls(unittest.TestCase):
    def test_level_warps_by_build_index_and_the_trace_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "calls.txt"
            p.write_text("# warp\nframe 2 call RubCompat.RubTrace Install 3\n"
                         "frame 900 call RubCompat.RubTrace LoadLevel 9  # BeastLevel\n", encoding="utf-8")
            self.assertEqual(parse_calls(p), [(900, "BeastLevel")])

    def test_a_warp_is_anchored_on_the_scene_before_the_level_it_loads(self):
        # BeastLevel's own load lands right after the call (928 for a call at 900): the warp can't wait for it.
        with tempfile.TemporaryDirectory() as d:
            calls = Path(d) / "calls.txt"
            calls.write_text("frame 900 call RubCompat.RubTrace LoadLevel 9\n", encoding="utf-8")
            args = argparse.Namespace(route=None, calls=str(calls), scene_frames="TitleMenu=683,BeastLevel=900",
                                      radical_log=None, shots="1500", prefix="bf", landmarks="", extra=None, fps=50,
                                      pace=50, width=1920, height=1080, max_frames=4000)
            text = make_plan(args, d, d)[0]
            self.assertIn("load TitleMenu#1 217 BeastLevel", text.splitlines())

    def test_hide_and_probe_one_name_a_line(self):
        # Names hold spaces ("light (3)"): each is a line of its own.
        with tempfile.TemporaryDirectory() as d:
            args = argparse.Namespace(route=None, calls=None, scene_frames="Hall=928", radical_log=None, shots="1628",
                                      prefix="lm", landmarks="", extra=None, fps=50, pace=50, width=1920, height=1080,
                                      max_frames=4000, hide=["Floor/light (3)/light_mask", "CharacterLightMask"],
                                      probe=["camera:LightMaskCamera"], perf=500)
            lines = make_plan(args, d, d)[0].splitlines()
            self.assertIn("hide Floor/light (3)/light_mask", lines)
            self.assertIn("hide CharacterLightMask", lines)
            self.assertIn("probe camera:LightMaskCamera", lines)
            self.assertIn("perf 500", lines)


if __name__ == "__main__":
    unittest.main()
