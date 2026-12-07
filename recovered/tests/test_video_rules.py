"""videos.tsv, as tools/video/video_rules.py writes it and recovered/compat/RubVideo.cs reads it."""

import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "video"))
import video_rules  # noqa: E402

TABLE = {
    "step": video_rules.DEFAULT_STEP,
    "clips": {
        "IntroClip": {"length": 12.0, "frameRate": 60.0, "stills": ["IntroClip.rvid"], "stillCount": 144},
        "LegacyClip": {"length": 4.0, "frameRate": 60.0, "stills": ["LegacyClip/001.jpg", "LegacyClip/002.jpg"]},
        "NoStills": {"length": 4.5, "frameRate": 30.0, "stills": [], "stillCount": 0},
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

    def test_defaults_are_dense_tutorial_rate(self):
        """Tutorial loops default to ~12 fps at Vita's 360px display width (not the old 0.5 fps slideshow)."""
        self.assertLessEqual(video_rules.DEFAULT_STEP, 0.1)
        self.assertGreater(video_rules.DEFAULT_STEP, 0.05)
        self.assertEqual(video_rules.DEFAULT_WIDTH, 360)

    def test_records(self):
        self.assertEqual(self.lines[0], ["step", str(round(video_rules.DEFAULT_STEP, 6))])
        clips = {f[1]: f for f in self.lines if f[0] == "clip"}
        self.assertEqual(clips["IntroClip"], ["clip", "IntroClip", "12.0", "IntroClip.rvid", "60.0"])
        self.assertEqual(clips["LegacyClip"], ["clip", "LegacyClip", "4.0", "LegacyClip/001.jpg,LegacyClip/002.jpg", "60.0"])
        # A clip without stills (no ffmpeg) keeps its length and frame rate: RubVideo's timing needs those.
        self.assertEqual(clips["NoStills"], ["clip", "NoStills", "4.5", "", "30.0"])
        players = [f for f in self.lines if f[0] == "player"]
        self.assertEqual(players[0], ["player", "2", "VideoPlayer", "IntroClip", "0", "-", "MainCamera", "1", "0", "2",
                                      "1.0", "0"])
        self.assertEqual(players[1], ["player", "-1", "Window/Video", "-", "2", "FoucsTutorial", "-", "1", "1", "2",
                                      "1.0", "1"])

    def test_pack_rvid_roundtrip(self):
        """pack_rvid writes the RVID header, offset/size table, and exact frame payloads."""
        frames = [b"\xff\xd8frame0\xff\xd9", b"\xff\xd8frame1-longer\xff\xd9", b"\xff\xd8f2\xff\xd9"]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            paths = []
            for i, data in enumerate(frames):
                f = p / f"{i + 1:05d}.jpg"
                f.write_bytes(data)
                paths.append(f)
            archive = p / "clip.rvid"
            self.assertEqual(video_rules.pack_rvid(paths, archive), len(frames))
            raw = archive.read_bytes()
            magic, count = struct.unpack_from("<4sI", raw, 0)
            self.assertEqual(magic, b"RVID")
            self.assertEqual(count, len(frames))
            for i, expected in enumerate(frames):
                off, size = struct.unpack_from("<II", raw, 8 + i * 8)
                self.assertEqual(raw[off:off + size], expected)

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
