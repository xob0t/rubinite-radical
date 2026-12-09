"""Tests for capture.py's --pulses / --quit-after plan lines and pulse_report.py's reading of a PulseWatch log."""

import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from capture import make_plan  # noqa: E402


def plan_args(**kw):
    base = dict(route=None, calls=None, scene_frames="BeastLevel=928", radical_log=None, shots=None, prefix="shot",
                landmarks="", extra=None, fps=20, pace=20, width=1920, height=1080, max_frames=4000)
    base.update(kw)
    return argparse.Namespace(**base)


class PlanLines(unittest.TestCase):
    def test_pulses_and_quit_after(self):
        with tempfile.TemporaryDirectory() as d:
            tsv = Path(d) / "pulses.tsv"
            tsv.write_text("", encoding="utf-8")
            lines = make_plan(plan_args(pulses=str(tsv), quit_after="BeastLevel#1+1468"), d, d)[0].splitlines()
            self.assertIn(f"pulses {tsv.resolve()}", lines)
            self.assertIn("quit BeastLevel#1 1468", lines)

    def test_quit_after_must_name_an_anchor(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            make_plan(plan_args(quit_after="1468"), d, d)


LOG = """\
0\twatch R/Player/Animator controller 'LittleGirl' updateMode Normal culling AlwaysAnimate speed 1 clips Girl_Attack_S targets 1
\t  target R/Player/Animator/Sounds/Swing [self 0 hier 0 StudioEventEmitter=1] Girl_Attack_S:Sounds/Swing.m_IsActive=1@0.0000-0.0167
\t  target R/Boss/Animator/Sound/Move [self 0 hier 0 StudioEventEmitter=1] 0_Move:Sound/Move.m_IsActive=0@0.6667-0.6833
100\tfmod Play R/Player/Animator/Sounds/Swing event event:/Swing phase update caller DynamicMethodDefinition.Play_Patch2
100\tprobe OnEnable R/Player/Animator/Sounds/Swing phase update caller native
100\tstate R/Player/Animator/Sounds/Swing [self 0 hier 0 StudioEventEmitter=1] -> [self 1 hier 1 StudioEventEmitter=1]
100\tanim R/Player/Animator L0 ENTER Girl_Attack_S h 1 nt 0.0000 t 0.0000 len 0.3833 spd 1 w 1.00
101\tprobe OnDisable R/Player/Animator/Sounds/Swing phase update caller native
101\tanim R/Player/Animator L0 Girl_Attack_S h 1 nt 0.1304 t 0.0500 len 0.3833 spd 1 w 1.00
200\tanim R/Boss/Animator L0 0_Move h 2 nt 0.5185 t 0.7000 len 1.3500 spd 1 w 1.00
"""

TSV = "Girl_Attack_S\tSounds/Swing\tm_IsActive\t0.0\t0.016667\t1\n0_Move\tSound/Move\tm_IsActive\t0.666667\t0.683333\t0\n"


class Report(unittest.TestCase):
    def test_entry_pulse_fired_and_mid_pulse_jumped(self):
        with tempfile.TemporaryDirectory() as d:
            log, tsv = Path(d) / "pulses.log", Path(d) / "pulses.tsv"
            log.write_text(LOG, encoding="utf-8")
            tsv.write_text(TSV, encoding="utf-8")
            out = subprocess.run([sys.executable, "-I", str(HERE / "pulse_report.py"), str(log), "20", "--tsv", str(tsv)],
                                 capture_output=True, text=True, check=True).stdout
            self.assertIn("before=off t=0.0000 f0:[fmod]E f1:D f2:-", out)
            self.assertIn("jumped  f0:- f1:-", out)


if __name__ == "__main__":
    unittest.main()
