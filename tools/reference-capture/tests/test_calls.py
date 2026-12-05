"""Tests for tools/reference-capture/capture.py's parse_calls: a route's RubTrace.LoadLevel warps."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture import parse_calls  # noqa: E402


class ParseCalls(unittest.TestCase):
    def test_level_warps_by_build_index_and_the_trace_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "calls.txt"
            p.write_text("# warp\nframe 2 call RubCompat.RubTrace Install 3\n"
                         "frame 900 call RubCompat.RubTrace LoadLevel 9  # BeastLevel\n", encoding="utf-8")
            self.assertEqual(parse_calls(p), [(900, "BeastLevel")])


if __name__ == "__main__":
    unittest.main()
