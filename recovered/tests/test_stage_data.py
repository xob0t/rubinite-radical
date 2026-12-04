"""scripts/vita/stage_data.py and scripts/vita/run.py: the FMOD events table the stager sends, the republish of a
version folder already on green, and the holds a run takes. Nothing here talks to green."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VITA = Path(__file__).resolve().parents[2] / "scripts" / "vita"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, VITA / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stage = load("rubinite_stage_data_test", "stage_data.py")
run = load("rubinite_run_test", "run.py")


class FmodEvents(unittest.TestCase):
    def test_made_from_the_install_when_not_given(self):
        with tempfile.TemporaryDirectory() as d:
            made = Path(d) / "events.json"
            made.write_text("{}", encoding="utf-8")
            with mock.patch.object(stage.port_build, "export_fmod_events", return_value=made) as export:
                self.assertEqual(stage.fmod_events(None, Path(d)), made)
                export.assert_called_once_with(Path(d))

    def test_no_banks_stops(self):
        with mock.patch.object(stage.port_build, "export_fmod_events", return_value=None):
            with self.assertRaises(SystemExit) as e:
                stage.fmod_events(None, Path("game"))
        self.assertIn("nothing was sent", str(e.exception))

    def test_a_given_table_must_exist(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                stage.fmod_events(str(Path(d) / "missing.json"), Path(d))
            given = Path(d) / "events.json"
            given.write_text("{}", encoding="utf-8")
            with mock.patch.object(stage.port_build, "export_fmod_events") as export:
                self.assertEqual(stage.fmod_events(str(given), Path(d)), given)
                export.assert_not_called()


class Publish(unittest.TestCase):
    def test_an_existing_version_is_verified_or_replaced(self):
        remote = f"{stage.PORT_DEST}/Data"
        script = stage.publish_script(remote, f"{remote}.v-0123456789abcdef", f"{remote}.v-0123456789abcdef.tmp-aa")
        # The existing folder is checked with the same VERIFY as a fresh copy before the link names it...
        self.assertIn("if python3 -c", script)
        self.assertIn(".radical-stage.json", script)
        # ...and one that fails is swapped for the fresh copy only when no run holds it.
        self.assertIn("flock -n -x 7", script)
        self.assertIn("exit 4", script)
        self.assertLess(script.index("python3 -c"), script.index("ln -sfn"))


class Verify(unittest.TestCase):
    """The VERIFY snippet green runs, here on a local folder: a folder it already checked (with its .radical-stage
    record) checks again, and a changed file doesn't."""

    def verify(self, folder):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-I", "-c", stage.VERIFY, str(folder)], capture_output=True).returncode

    def test_a_checked_folder_checks_again(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.txt").write_bytes(b"alpha\n")
            m = stage.manifest([(d / "a.txt", "a.txt")])
            (d / stage.MANIFEST).write_text(json.dumps(m), encoding="utf-8")
            self.assertEqual(self.verify(d), 0)
            self.assertTrue((d / stage.RECORD).is_file())
            self.assertEqual(self.verify(d), 0)
            (d / "a.txt").write_bytes(b"CORRUPT\n")
            self.assertEqual(self.verify(d), 1)


class Holds(unittest.TestCase):
    def test_vita_path(self):
        self.assertEqual(stage.vita_path(f"{stage.PORT_DEST}/Data.v-0123456789abcdef"),
                         "ux0:radical-data/rubinite/Data.v-0123456789abcdef")

    def test_the_run_gets_the_held_folders(self):
        cmd = run.command("/r", "a.vpk", "out", ["--frames", "10"], "ux0:radical-data/rubinite/Data.v-1",
                          "ux0:radical-data/rubinite/typetrees.v-2")
        self.assertEqual(cmd[:6], ["bash", str(Path("/r") / "tools" / "recovered" / "vita_emu.sh"), "--vpk", "a.vpk",
                                   "--out", "out"])
        self.assertIn("RADICAL_DATA=ux0:radical-data/rubinite/Data.v-1", cmd)
        self.assertIn("RADICAL_SCHEMAS=ux0:radical-data/rubinite/typetrees.v-2", cmd)
        self.assertEqual(cmd[-2:], ["--frames", "10"])

    def test_a_callers_own_folder_takes_no_hold(self):
        self.assertEqual(run.own_envs(["--env", "RADICAL_DATA=x", "--env=RADICAL_FIXED_DT=1", "--frames", "5"]),
                         {"RADICAL_DATA", "RADICAL_FIXED_DT"})


if __name__ == "__main__":
    unittest.main()
