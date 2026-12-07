"""videos.tsv, as tools/video/video_rules.py writes it and recovered/compat/RubVideo.cs reads it."""

import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "video"))
sys.path.insert(0, str(REPO / "scripts" / "vita"))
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

    def test_first_frame_aligned_to_time_zero(self):
        """extract_frames samples at 0, step, 2*step... so still 0 is source frame 0 (never leading time 0)."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not installed")
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            src = p / "src"
            src.mkdir()
            # 12 frames at 60 fps (0.20 s): distinct grayscale luma per frame (frame 0 = 10, frame 5 = 110, frame 10 = 210)
            for i in range(12):
                v = 10 + i * 20
                Image.new("RGB", (32, 32), (v, v, v)).save(src / f"{i:04d}.png")
            movie = p / "clip.webm"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-framerate", "60", "-i", str(src / "%04d.png"),
                            "-c:v", "libvpx", "-b:v", "2M", str(movie)], check=True)
            data_dir = p / "data"
            data_dir.mkdir()
            res = data_dir / "test.resource"
            raw_webm = movie.read_bytes()
            res.write_bytes(raw_webm)
            out_dir = p / "out"
            out_dir.mkdir()
            clip = {"name": "SyncTest", "frameRate": 60.0, "frameCount": 12,
                    "source": res.name, "offset": 0, "size": len(raw_webm)}
            _, stills, count = video_rules.extract_frames(data_dir, clip, out_dir,
                                                          video_rules.DEFAULT_STEP, 32, 2, ffmpeg)
            self.assertEqual(stills, ["SyncTest.rvid"])
            self.assertGreaterEqual(count, 2)
            raw = (out_dir / "SyncTest.rvid").read_bytes()
            off0, sz0 = struct.unpack_from("<II", raw, 8)
            off1, sz1 = struct.unpack_from("<II", raw, 16)
            import io
            f0 = Image.open(io.BytesIO(raw[off0:off0 + sz0])).getpixel((16, 16))[0]
            f1 = Image.open(io.BytesIO(raw[off1:off1 + sz1])).getpixel((16, 16))[0]
            # Source frame 0 has luma 10 (old round=down gave frame 4/5 = luma 90..110); frame 5 has luma 110.
            self.assertLess(abs(f0 - 10), 20, f"expected still 0 to be source frame 0 (luma ~10), got {f0}")
            self.assertLess(abs(f1 - 110), 25, f"expected still 1 to be source frame 5 (luma ~110), got {f1}")

    def test_stage_video_stills_ignores_unreferenced_stale_files(self):
        """stage_data.video_stills stages only videos.tsv and files referenced by its clip records."""
        import stage_data
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "LiveClip.rvid").write_bytes(b"RVID")
            (p / "StaleClip.rvid").write_bytes(b"RVID")
            stale_dir = p / "OldLoose"
            stale_dir.mkdir()
            (stale_dir / "001.jpg").write_bytes(b"\xff\xd8")
            tsv = video_rules.tsv({
                "step": video_rules.DEFAULT_STEP,
                "clips": {
                    "LiveClip": {"length": 2.0, "frameRate": 60.0, "stills": ["LiveClip.rvid"]},
                    "FailedClip": {"length": 2.0, "frameRate": 60.0, "stills": []},
                },
                "players": [],
            })
            (p / "videos.tsv").write_text(tsv, encoding="utf-8")
            staged = [name for _, name in stage_data.video_stills(p)]
            self.assertEqual(staged, [
                f"{stage_data.VIDEO_STILLS_NAME}/videos.tsv",
                f"{stage_data.VIDEO_STILLS_NAME}/LiveClip.rvid",
            ])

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
