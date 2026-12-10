"""Tests for capture.py's exact-trace plan lines (--exact, --seed-on-load, --fixed-dt-at-start, --overlap-log),
det_compare.py and random_draws.py."""

import argparse
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from capture import make_plan  # noqa: E402


def plan_args(**kw):
    base = dict(route=None, calls=None, scene_frames="EyesTreeLevel=928", radical_log=None, shots=None, prefix="shot",
                landmarks="", extra=None, fps=50, pace=50, width=1920, height=1080, max_frames=4000)
    base.update(kw)
    return argparse.Namespace(**base)


# Seed 1234's first UnityEngine.Random values (Xorshift128, Unity's seeding): 0.8695534, 0.7799684, 0.6234385, 0.4297728.
REAL = """\
RUB_DET load scene=EyesTreeLevel f=953 t=19.0599937
RUB_DET fixed f=953 t=19.0479994 dt=0.016 td=19.047999985827662 ftd=19.047999985827662 rnd=0.869553447 pl=0,-0.3
RUB_DET late f=953 t=19.0599937 dt=0.0199999921 td=19.059993442932 ftd=19.047999985827662 rnd=0.869553447 pl=0,-1
RUB_DET fixed f=954 t=19.0639992 dt=0.016 td=19.063999985827662 ftd=19.063999985827662 rnd=0.869553447 pl=0,-1
RUB_DET late f=954 t=19.0799923 dt=0.0199999921 td=19.07999343584583 ftd=19.063999985827662 rnd=0.4297728 pl=0,-1.10000002
"""
RADICAL = """\
I Debug    RUB_DET load scene=EyesTreeLevel f=953 t=19.059994
I Debug    RUB_DET fixed f=953 t=19.047999 dt=0.016 td=19.047999985827666 ftd=19.047999985827666 rnd=0.86955345 pl=0,-0.3
I Debug    RUB_DET late f=953 t=19.059994 dt=0.019999992 td=19.059993442932 ftd=19.047999985827666 rnd=0.86955345 pl=0,-1
I Debug    RUB_DET fixed f=954 t=19.064 dt=0.016 td=19.063999985827662 ftd=19.063999985827662 rnd=0.86955345 pl=0,-1
I Debug    RUB_DET late f=954 t=19.079993 dt=0.019999992 td=19.07999343584583 ftd=19.063999985827662 rnd=0.62343854 pl=0,-1.2
"""


def run(script, *args):
    r = subprocess.run([sys.executable, "-I", str(HERE / script), *map(str, args)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class ExactTrace(unittest.TestCase):
    def test_plan_lines(self):
        with tempfile.TemporaryDirectory() as d:
            lines = make_plan(plan_args(exact=True, seed_on_load="EyesTreeLevel:1234", fixed_dt_at_start=0.016,
                                        overlap_log="1830-1960"), d, d)[0].splitlines()
            for want in ("exact 1", "seed EyesTreeLevel 1234", "fixeddt 0.016", "overlaplog 1830 1960"):
                self.assertIn(want, lines)
            plain = make_plan(plan_args(), d, d)[0].splitlines()
            self.assertFalse(any(l.split()[0] in ("exact", "seed", "fixeddt", "overlaplog") for l in plain if l))

    def test_det_compare(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "det.log", Path(d) / "radical.log"
            a.write_text(REAL, encoding="utf-8")
            b.write_text(RADICAL, encoding="utf-8")
            code, out = run("det_compare.py", a, b, "--level", "EyesTreeLevel")
        self.assertEqual(code, 0, out)
        # Printed digits and the 4e-15 double noise don't count; the probe and the position do, on frame 954.
        self.assertNotIn("td ", out)
        self.assertRegex(out, r"rnd\s+load\+1\s+late")
        self.assertRegex(out, r"pl\s+load\+1\s+late")
        self.assertNotRegex(out, r"rnd\s+load\+0")

    def test_random_draws(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "det.log", Path(d) / "radical.log"
            a.write_text(REAL, encoding="utf-8")
            b.write_text(RADICAL, encoding="utf-8")
            _, real = run("random_draws.py", a, "EyesTreeLevel", 1234)
            _, rad = run("random_draws.py", b, "EyesTreeLevel", 1234)
        self.assertIn("load+1 late: 3 draw(s) (total 3)", real)
        self.assertIn("load+1 late: 2 draw(s) (total 2)", rad)


if __name__ == "__main__":
    unittest.main()
