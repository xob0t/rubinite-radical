"""Unit tests for tools/reference-capture/pad_route.py."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pad_route  # noqa: E402


def lines(text):
    return [l for l in pad_route.convert(text.strip().splitlines()) if not l.startswith("#")]


class PadRouteTest(unittest.TestCase):
    def test_connects_the_vita_pad_first(self):
        self.assertEqual(lines("frame 5 tap Space")[0], 'frame -1 connect joystick1 "PS Vita"')

    def test_wasd_drives_the_left_stick(self):
        out = lines("frame 10 down W\nframe 10 down A\nframe 20 up A\nframe 30 up W")
        self.assertEqual(out[1:], [
            "frame 10 axis joystick1 0 -0.707", "frame 10 axis joystick1 1 -0.707",
            "frame 20 axis joystick1 0 0.0", "frame 20 axis joystick1 1 -1.0",
            "frame 30 axis joystick1 1 0.0",
        ])

    def test_taps_become_button_presses(self):
        out = lines("frame 10 tap LeftShift 5\nframe 12 tap E")
        self.assertEqual(out[1:], [
            "frame 10 button joystick1 4 down", "frame 12 button joystick1 3 down",
            "frame 14 button joystick1 3 up", "frame 15 button joystick1 4 up",
        ])

    def test_attacks_aim_the_stick_at_the_pointer(self):
        # Window pixels from the bottom left: (960, 750) is above the screen centre.
        out = lines("frame 10 mouse 960 750\nframe 10 mousedown 0\nframe 13 mouseup 0")
        self.assertEqual(out[1:], [
            "frame 10 axis joystick1 1 -1.0", "frame 10 button joystick1 2 down",
            "frame 13 button joystick1 2 up", "frame 13 axis joystick1 1 0.0",
        ])

    def test_calls_and_end_pass_through(self):
        out = lines("frame 10 down D\nframe 20 call RubCompat.RubTrace God 2\nframe 30 end")
        self.assertIn("frame 20 call RubCompat.RubTrace God 2", out)
        self.assertEqual(out[-1], "frame 30 end")

    def test_unknown_key_is_refused(self):
        with self.assertRaises(SystemExit):
            lines("frame 10 tap Q")


if __name__ == "__main__":
    unittest.main()
