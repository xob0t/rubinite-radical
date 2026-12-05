"""Tests for the reference shots' clock: which shots compare.py treats as on Radical's clock (fps and pace), the drift
warning, and capture.py's reading of the shot lines RefCapture logs."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from compare import drift_note, same_time  # noqa: E402  (needs Pillow, as compare.py does)
except ImportError:  # pragma: no cover
    same_time = drift_note = None
from capture import parse_shot_line  # noqa: E402


@unittest.skipIf(same_time is None, "Pillow is not installed")
class SameTime(unittest.TestCase):
    def test_fps_and_pace_both_count(self):
        self.assertTrue(same_time({"fps": 50, "pace": 50}, 50, 50))
        # The same pace at another simulation rate is not Radical's FIXED_DT=50.
        self.assertFalse(same_time({"fps": 25, "pace": 50}, 50, 50))
        self.assertFalse(same_time({"fps": 50, "pace": 100}, 50, 50))

    def test_old_shots_were_fps_50_pace_100(self):
        self.assertFalse(same_time({}, 50, 50))
        self.assertTrue(same_time({}, 50, 100))
        self.assertTrue(same_time({}, 50, 0), "pace 0 takes any pace")
        self.assertFalse(same_time({"fps": 25}, 50, 0), "but never another fps")


@unittest.skipIf(drift_note is None, "Pillow is not installed")
class DriftNote(unittest.TestCase):
    def test_half_a_frame_is_the_threshold(self):
        self.assertIsNone(drift_note({"unscaled_drift_s": 0.0099, "anchor": "Intro#1"}, 50))
        self.assertIsNone(drift_note({"unscaled_drift_s": -0.0099, "anchor": "Intro#1"}, 50))
        note = drift_note({"unscaled_drift_s": 0.03, "anchor": "Intro#1"}, 50)
        self.assertIn("+1.5 frames", note)
        self.assertIn("Intro#1", note)

    def test_unmeasured_shots_get_no_note(self):
        self.assertIsNone(drift_note({}, 50))
        self.assertIsNone(drift_note({"unscaled_drift_s": None}, 50))


class ShotLine(unittest.TestCase):
    LINE = "07:29:11.382 [1546] shot TitleMenu/tm-1523.png (TitleMenu#1+840) 1920x1080 scene 'SceneTransition'"

    def test_with_the_drift(self):
        name, m = parse_shot_line(self.LINE + " drift 0.0040 total 1.2500")
        self.assertEqual(name, "TitleMenu/tm-1523.png")
        self.assertEqual(m["unity_frame"], 1546)
        self.assertEqual(m["size"], [1920, 1080])
        self.assertEqual(m["unity_active_scene"], "SceneTransition")
        self.assertAlmostEqual(m["unscaled_drift_s"], 0.004)
        self.assertAlmostEqual(m["unscaled_drift_total_s"], 1.25)

    def test_unmeasured_and_older_lines(self):
        _, m = parse_shot_line(self.LINE + " drift na total 0.5000")
        self.assertIsNone(m["unscaled_drift_s"])
        _, m = parse_shot_line(self.LINE)
        self.assertIsNone(m["unscaled_drift_s"])
        self.assertIsNone(parse_shot_line("07:29:11.382 [12] scene loaded 'Intro' #1 (Additive)"))


if __name__ == "__main__":
    unittest.main()
