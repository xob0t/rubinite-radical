"""Unit tests for tools/reference-capture/capture.py startup, mute, and run-isolation guards."""

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import capture  # noqa: E402


class CaptureGuardsTest(unittest.TestCase):
    def test_boot_confirmation_requires_both_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "refcap.log"
            plog = Path(tmp) / "player.log"

            self.assertFalse(capture.has_boot_confirmation(log, plog))

            log.write_text("prefix FMOD.System.setOutput\n", encoding="utf-8")
            self.assertFalse(capture.has_boot_confirmation(log, plog))

            log.write_text("patched 7 of 7 methods at boot\n", encoding="utf-8")
            self.assertFalse(capture.has_boot_confirmation(log, plog))

            log.write_text(
                "prefix FMOD.System.setOutput\npatched 7 of 7 methods at boot\n",
                encoding="utf-8",
            )
            self.assertTrue(capture.has_boot_confirmation(log, plog))

            # Also passes when the two lines are split across refcap.log and player.log.
            log.write_text("prefix FMOD.System.setOutput\n", encoding="utf-8")
            plog.write_text("[RefCapture] patched 6 of 7 methods at boot\n", encoding="utf-8")
            self.assertTrue(capture.has_boot_confirmation(log, plog))

    def test_boot_failure_reason_detects_fatal_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "refcap.log"
            plog = Path(tmp) / "player.log"

            self.assertIsNone(capture.boot_failure_reason(log, plog))

            log.write_text("prefix FMOD.System.setOutput\npatched 7 of 7 methods at boot\n", encoding="utf-8")
            self.assertIsNone(capture.boot_failure_reason(log, plog))

            log.write_text("patch target missing for SetOutputPrefix\n", encoding="utf-8")
            self.assertIn("SetOutputPrefix", capture.boot_failure_reason(log, plog))

            log.write_text("patch target missing for setOutput\n", encoding="utf-8")
            self.assertIn("setOutput", capture.boot_failure_reason(log, plog))

            log.unlink()
            plog.write_text("RefCapture boot failed: System.TypeLoadException\n", encoding="utf-8")
            self.assertIn("boot failed", capture.boot_failure_reason(log, plog))

    def test_mute_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "refcap.log"
            self.assertFalse(capture.has_mute_confirmation(log))

            log.write_text("FMOD setOutput WASAPI -> NOSOUND\n", encoding="utf-8")
            self.assertTrue(capture.has_mute_confirmation(log))

            log.write_text("AudioListener master muted\n", encoding="utf-8")
            self.assertTrue(capture.has_mute_confirmation(log))

    def test_allocate_run_dir_is_unique_and_clear_run_logs_removes_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            d1, s1 = capture.allocate_run_dir(out, "20261206-120000")
            d2, s2 = capture.allocate_run_dir(out, "20261206-120000")
            d3, s3 = capture.allocate_run_dir(out, "20261206-120000")

            self.assertEqual(s1, "20261206-120000")
            self.assertEqual(s2, "20261206-120000-1")
            self.assertEqual(s3, "20261206-120000-2")
            self.assertEqual(len({d1, d2, d3}), 3)

            (d1 / "refcap.log").write_text("stale\n", encoding="utf-8")
            (d1 / "player.log").write_text("stale\n", encoding="utf-8")
            (d1 / "plan.txt").write_text("keep\n", encoding="utf-8")
            capture.clear_run_logs(d1)
            self.assertFalse((d1 / "refcap.log").exists())
            self.assertFalse((d1 / "player.log").exists())
            self.assertTrue((d1 / "plan.txt").exists())

    def test_foreign_relaunch_detection(self):
        self.assertFalse(capture.foreign_relaunch_detected(None, {1234}))
        self.assertFalse(capture.foreign_relaunch_detected(0, set()))
        self.assertTrue(capture.foreign_relaunch_detected(0, {1234}))
        self.assertTrue(capture.foreign_relaunch_detected(1, {1234, 5678}))


if __name__ == "__main__":
    unittest.main()
