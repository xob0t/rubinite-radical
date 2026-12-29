"""Exercise the matched boss comparison without a game, player, or Windows desktop."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unity_gate as gate


class UnityGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        log = self.root / "work/run/radical.log"
        log.parent.mkdir(parents=True)
        log.write_text("I scene LoadScene(1 'TitleMenu') [frame 20]\n"
                       "I scene LoadScene(18 'PlagueLevel') [frame 40]\n"
                       "I Debug RUB_DET load scene=PlagueLevel f=41 t=0.82\n"
                       "I scene LoadScene(7 'Map') [frame 80]\n"
                       "I stats per-frame record: frames.tsv (100 frames)\n")
        self.route = dict(input="input.txt", calls="calls.txt", frames=100)
        (self.root / "input.txt").write_text("frame 82 tap X 3\n")
        (self.root / "calls.txt").write_text("frame 30 call RubCompat.RubTrace LoadLevel 18\n"
                                             "frame 50 call RubCompat.RubTrace God 2\n")
        env = dict(RADICAL_INPUT_SCRIPT=str(self.root / "input.txt"), RADICAL_FIXED_DT="50",
                   RADICAL_TEST_CALLS=str(self.root / "calls.txt"))
        (self.root / "cmd.json").write_text(json.dumps(dict(cmd=["--frames", "100"], env=env)))
        repo = patch.object(gate.capture, "REPO", self.root)
        repo.start()
        self.addCleanup(repo.stop)

    def test_ending_cannot_withhold_fight_inputs(self):
        plan, level, load, _ = gate.prepare(self.root, self.route, self.root, 50)
        self.assertEqual((level, load), ("PlagueLevel", 41))
        self.assertIn("bosstrace 1 late", plan)
        self.assertIn("load TitleMenu#1 10 PlagueLevel", plan)
        self.assertIn("hook PlagueLevel#1 10 god 2", plan)
        self.assertIn("key PlagueLevel#1 42 down X", plan)
        self.assertIn("quit PlagueLevel#1 59", plan)

    def test_changed_input_or_unknown_hook(self):
        (self.root / "new.txt").write_text("frame 84 tap X 3\n")
        with self.assertRaisesRegex(ValueError, "input changed"):
            gate.prepare(self.root, dict(self.route, input="new.txt"), self.root, 50)
        (self.root / "calls.txt").write_text("frame 2 call RubCompat.RubTrace Unknown 1\n")
        with self.assertRaisesRegex(ValueError, "unsupported"):
            gate.prepare(self.root, self.route, self.root, 50)

    def test_fresh_prefs_and_unknown_identity(self):
        source = b"Cup Dog Games\0\0\0\x08\0\0\0Rubinite"
        for invalid in (b"", source * 2):
            with self.assertRaises(ValueError):
                gate.isolate(self.root, invalid)
        gate.isolate(self.root, source)
        path = self.root / "globalgamemanagers"
        data = path.read_bytes()
        self.assertEqual(len(data), len(source))
        self.assertNotIn(b"Rubinite", data)
        gate.isolate(self.root, source)
        self.assertNotEqual(data, path.read_bytes())

    def test_exact_overlap_and_repeat_spread(self):
        alive = dict(hp=1, player=(0, 0), dead=False)
        dead = dict(hp=0, player=(1, 0), dead=True)
        a = {42: alive, 43: dead}
        b = {42: alive, 43: alive, 44: dead}
        result = gate.report({42: alive, 45: dead}, a, b, 41)
        self.assertEqual(result["death_offsets"], dict(radical=4, unity_a=2, unity_b=3))
        self.assertEqual(result["unity_a_vs_b"]["first_position_over_0.1"], 2)
        self.assertIsNone(result["radical_vs_a"]["first_hp"])
        self.assertEqual(result["radical_vs_a"]["samples"], 1)
        for rows in ({}, {44: alive}, {42: {}}):
            with self.assertRaises(ValueError):
                gate.compare(a, rows, 41)

    def test_reject_early_end_or_failed_hook(self):
        (self.root / "player.log").write_text("Initialize engine version: 6000.3.23f1\n")
        log = self.root / "refcap.log"
        lines = ("patched 7 of 7 methods at boot\npatched 4 of 4 input methods\n-> NOSOUND\n"
                 "Steam API not started\nunscaled lock: ok, 0 failed\n[200] scene loaded 'PlagueLevel' #1\n"
                 "[201] bosstrace player=(0,0) boss=Test (0,0) hp=1 dead=False\n"
                 "[259] quit: quit at PlagueLevel#1+59\n[259] done\n")
        for bad in (lines, lines.replace("dead=False", "dead=True") + "[201] hook bosshp: no level boss\n",
                    lines.replace("quit at PlagueLevel#1+59", "max_frames 259")):
            log.write_text(bad)
            with self.assertRaises(ValueError):
                gate.unity_rows(self.root, "PlagueLevel", 41)
        log.write_text(lines.replace("dead=False", "dead=True") + "[202] hook bosshp: no level boss\n")
        self.assertTrue(gate.unity_rows(self.root, "PlagueLevel", 41)[42]["dead"])


if __name__ == "__main__":
    unittest.main()
