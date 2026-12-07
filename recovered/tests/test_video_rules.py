"""videos.tsv, as tools/video/video_rules.py writes it and recovered/compat/RubVideo.cs reads it."""

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "video"))
import video_rules  # noqa: E402

TABLE = {
    "step": 2.0,
    "clips": {
        "IntroClip": {"length": 12.0, "frameRate": 60.0, "stills": ["IntroClip/001.jpg", "IntroClip/002.jpg"]},
        "NoStills": {"length": 4.5, "frameRate": 30.0, "stills": []},
    },
    "players": [
        {"buildIndex": 2, "path": "VideoPlayer", "clip": "IntroClip", "renderMode": 0, "targetCamera": "MainCamera",
         "playOnAwake": True, "looping": False, "timeUpdateMode": 2, "playbackSpeed": 1.0, "skipOnDrop": False},
        {"buildIndex": -1, "path": "Window/Video", "renderMode": 2, "targetTexture": "FoucsTutorial",
         "playOnAwake": True, "looping": True, "timeUpdateMode": 2, "playbackSpeed": 1.0, "skipOnDrop": True},
    ],
}


class VideosTsvTest(unittest.TestCase):
    def setUp(self):
        self.lines = [line.split("\t") for line in video_rules.tsv(TABLE).splitlines()]

    def test_records(self):
        self.assertEqual(self.lines[0], ["step", "2.0"])
        clips = {f[1]: f for f in self.lines if f[0] == "clip"}
        self.assertEqual(clips["IntroClip"], ["clip", "IntroClip", "12.0", "IntroClip/001.jpg,IntroClip/002.jpg", "60.0"])
        # A clip without stills (no ffmpeg) keeps its length and frame rate: RubVideo's timing needs those.
        self.assertEqual(clips["NoStills"], ["clip", "NoStills", "4.5", "", "30.0"])
        players = [f for f in self.lines if f[0] == "player"]
        self.assertEqual(players[0], ["player", "2", "VideoPlayer", "IntroClip", "0", "-", "MainCamera", "1", "0", "2",
                                      "1.0", "0"])
        self.assertEqual(players[1], ["player", "-1", "Window/Video", "-", "2", "FoucsTutorial", "-", "1", "1", "2",
                                      "1.0", "1"])

    def test_demo_scene_skipped(self):
        """DemoEnd (build index 13) and its launch trailer are demo-only and excluded from export."""
        self.assertIn(13, video_rules.SKIP_BUILD_INDICES)
        self.assertNotIn(2, video_rules.SKIP_BUILD_INDICES)
        self.assertIn("Rubinite_Official Launch Trailer", video_rules.SKIP_CLIP_NAMES)

    def test_field_counts_match_rubvideo(self):
        """RubVideo.LoadTable reads a record only with at least as many fields as these."""
        src = (REPO / "recovered" / "compat" / "RubVideo.cs").read_text(encoding="utf-8")
        need = {kind: int(n) for n, kind in re.findall(r'f\.Length >= (\d+) && f\[0\] == "(\w+)"', src)}
        self.assertEqual(set(need), {"step", "clip", "player"})
        for f in self.lines:
            self.assertGreaterEqual(len(f), need[f[0]], f)
            self.assertEqual(len(f), {"step": 2, "clip": 5, "player": 12}[f[0]], f)


if __name__ == "__main__":
    unittest.main()
