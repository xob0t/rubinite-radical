"""Tests for capture.py's --boss-trace plan line and compare_traces.py's reading of bosstrace and RUB_TRACE lines."""

import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from capture import make_plan  # noqa: E402
import compare_traces  # noqa: E402


def plan_args(**kw):
    base = dict(route=None, calls=None, scene_frames="BeastLevel=928", radical_log=None, shots=None, prefix="shot",
                landmarks="", extra=None, fps=50, pace=50, width=1920, height=1080, max_frames=4000)
    base.update(kw)
    return argparse.Namespace(**base)


REFCAP = """\
02:00:00.000 [956] scene loaded 'BeastLevel' #1 (Additive)
02:00:00.000 [3009] bosstrace player=(0.00,-1.00) php=100 st=Idle boss=BeastCore (0.00,3.00) hp=200 dead=False bossnodes=WaitNode;
02:00:00.000 [3010] bosstrace player=(0.00,-1.00) php=100 st=Attack boss=BeastCore (0.00,3.00) hp=200 dead=False bossnodes=WaitNode;
02:00:00.000 [3011] bosstrace player=(0.00,-1.00) php=100 st=Attack boss=BeastCore (0.00,3.00) hp=200 dead=False bossnodes=Attack1;
02:00:00.000 [3012] bosstrace player=(0.00,-0.90) php=100 st=Attack boss=BeastCore (0.00,3.00) hp=198.8 dead=False bossnodes=Attack1;
02:00:00.000 [3013] bosstrace player=(0.00,-0.80) php=100 st=Attack boss=BeastCore (0.00,3.00) hp=-1 dead=True bossnodes=Dead;
"""

RADICAL = """\
I Debug    RUB_TRACE f=2981 t=59.62 scene=BeastLevel player=(0.00,-1.00) hp=100/100 st=Idle bottles=0 boss=BeastCore (0.00,3.00) hp=200 dead=False active=True bossnodes=WaitNode;
I Debug    RUB_TRACE f=2982 t=59.64 scene=BeastLevel player=(0.00,-1.00) hp=100/100 st=Attack bottles=0 boss=BeastCore (0.00,3.00) hp=200 dead=False active=True bossnodes=WaitNode;
I Debug    RUB_TRACE f=2983 t=59.66 scene=BeastLevel player=(0.00,-0.90) hp=100/100 st=Attack bottles=0 boss=BeastCore (0.00,3.00) hp=200 dead=False active=True bossnodes=WaitNode;
I Debug    RUB_TRACE f=2984 t=59.68 scene=BeastLevel player=(0.00,-0.80) hp=100/100 st=Attack bottles=0 boss=BeastCore (0.00,3.00) hp=198.8 dead=False active=True bossnodes=Attack1;
I Debug    RUB_TRACE f=2985 t=59.70 scene=BeastLevel player=(0.00,-0.70) hp=100/100 st=Attack bottles=0 boss=BeastCore (0.00,3.00) hp=198.8 dead=False active=True bossnodes=Attack1;
"""


class BossTrace(unittest.TestCase):
    def test_plan_line(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("bosstrace 3", make_plan(plan_args(boss_trace=3), d, d)[0].splitlines())
            self.assertFalse(any(l.startswith("bosstrace") for l in make_plan(plan_args(), d, d)[0].splitlines()))

    def test_frames_move_onto_radicals(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "refcap.log"
            p.write_text(REFCAP, encoding="utf-8")
            rows, load = compare_traces.real_game(str(p), "BeastLevel", 928)
        self.assertEqual(load, 956)
        self.assertEqual(sorted(rows), [2981, 2982, 2983, 2984, 2985])
        self.assertEqual(rows[2984]["hp"], 198.8)
        self.assertEqual(compare_traces.death(rows), 2985)

    def test_report(self):
        with tempfile.TemporaryDirectory() as d:
            u, r = Path(d) / "refcap.log", Path(d) / "radical.log"
            u.write_text(REFCAP, encoding="utf-8")
            r.write_text(RADICAL, encoding="utf-8")
            out = subprocess.run([sys.executable, "-I", str(HERE / "compare_traces.py"), str(u), "BeastLevel",
                                  "--radical-load", "928", str(r), "--label", "pr"],
                                 capture_output=True, text=True, check=True).stdout
        self.assertIn("boss dead at 2985", out)
        self.assertIn("pr: no kill (boss HP 198.8 at 2985)", out)
        self.assertIn("first node divergence (2983, 'Attack1', 'WaitNode')", out)
        # The real game's attack starts moving 2 frames after it enters Attack, the run's 1.
        self.assertIn("real game [(2982, 2984)]", out)
        self.assertIn("pr [(2982, 2983)]", out)


if __name__ == "__main__":
    unittest.main()
