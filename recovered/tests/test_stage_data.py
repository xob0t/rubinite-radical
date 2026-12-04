"""scripts/vita/stage_data.py and scripts/vita/run.py: the FMOD events table the stager sends, the publish command (one
command under flock on the port's lock, a single stage request, rename-safe repair), and the request a run holds.
Nothing here talks to the Vita host; scripts/vita/publish_check.py runs the publish program there, in a scratch folder."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VITA = Path(__file__).resolve().parents[2] / "scripts" / "vita"
# A placeholder Vita host and folder (Radical's docs/local-config.md): this PC's own local config is never read.
VITA_HOST_ENV = {"RADICAL_VITA_HOST": "vita-host.example", "RADICAL_VITA_ROOT": "/srv/vita-test",
                 "RADICAL_LOCAL_CONFIG": str(Path(tempfile.gettempdir()) / "rubinite-no-such-local-config.json")}
_env = mock.patch.dict(os.environ, VITA_HOST_ENV)
_env.start()  # for the whole module: stage_data reads the Vita host when a path is first asked for


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, VITA / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stage = load("rubinite_stage_data_test", "stage_data.py")
run = load("rubinite_run_test", "run.py")


class VitaHostConfig(unittest.TestCase):
    def test_paths_come_from_the_local_config(self):
        self.assertEqual(stage.HOST, "vita-host.example")
        self.assertEqual(stage.PORT_DEST, "/srv/vita-test/data/Vita3K/ux0/radical-data/rubinite")
        self.assertEqual(stage.lock_path(), "/srv/vita-test/radical/locks/stage-rubinite.lock")

    def test_refused_without_a_vita_host(self):
        with mock.patch.dict(os.environ, {"RADICAL_VITA_HOST": "", "RADICAL_VITA_ROOT": ""}):
            for name in ("HOST", "PORT_DEST"):
                with self.subTest(name=name), self.assertRaises(SystemExit) as e:
                    getattr(stage, name)
                self.assertIn("vita_host.", str(e.exception.code))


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
    def entries(self):
        d = f"{stage.PORT_DEST}/Data"
        return [{"key": "data", "dest": d, "digest": "0123456789abcdef" + "0" * 48,
                 "tmp": f"{d}.v-0123456789abcdef.tmp-aabbccddeeff"},
                {"key": "schemas", "dest": f"{stage.PORT_DEST}/typetrees", "digest": "f" * 64, "tmp": ""}]

    def test_one_command_under_flock_on_the_port_lock(self):
        cmd = stage.publish_command(self.entries())
        # The lock lives as long as the publishing process: flock runs it.
        self.assertIn(f"exec flock -w 1800 {stage.lock_path()} python3 -c", cmd)
        self.assertTrue(stage.lock_path().endswith("/locks/stage-rubinite.lock"))
        self.assertIn("stage.request", cmd)

    def test_bad_entries_refused(self):
        bad = self.entries()
        bad[0]["tmp"] = "/etc"
        with self.assertRaises(SystemExit):
            stage.publish_command(bad)
        bad = self.entries()
        bad[1]["dest"] = "/srv/vita-test/data/Vita3K/ux0/radical-data/t2d/Data"
        with self.assertRaises(SystemExit):
            stage.publish_command(bad)

    def test_the_program_parses_and_never_moves_a_damaged_version_away(self):
        import ast
        ast.parse(stage.PUBLISH)
        # A damaged version folder isn't renamed: the fresh copy goes in under a new name, the request switches, and
        # only then is the old one removed, after an exclusive non-blocking flock on its .hold.
        self.assertIn('name += ".r" + secrets.token_hex(6)', stage.PUBLISH)
        self.assertLess(stage.PUBLISH.index("os.rename(tmp_req, req)"), stage.PUBLISH.index("remove_free(os.path.join"))
        self.assertIn("fcntl.LOCK_EX | fcntl.LOCK_NB", stage.PUBLISH)
        self.assertIn("signal.SIGHUP, signal.SIG_IGN", stage.PUBLISH)


class Verify(unittest.TestCase):
    """The VERIFY snippet the Vita host runs, here on a local folder: a folder it already checked (with its .radical-stage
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

    def test_a_malformed_manifest_is_damage_not_an_error(self):
        # --force repairs a version whose manifest is {} or lost a field: the check says so and fails (the publish
        # then installs the fresh copy), it doesn't raise.
        import json
        import subprocess
        import sys
        good = {"digest": "d" * 64, "files": [{"name": "a.txt", "size": 6, "sha256": "0" * 64}]}
        bad = [{}, [], {"files": []}, {"digest": "d" * 64}, {"digest": "d" * 64, "files": {}},
               {"digest": "d" * 64, "files": [{"name": "a.txt", "size": 6}]},
               {"digest": "d" * 64, "files": ["a.txt"]}, {"digest": 1, "files": good["files"]}]
        scope = {}
        exec(stage.VERIFY_FN, scope)
        for m in bad:
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                (d / "a.txt").write_bytes(b"alpha\n")
                (d / stage.MANIFEST).write_text(json.dumps(m), encoding="utf-8")
                self.assertEqual(scope["verify"](str(d)), "a malformed manifest", m)
                r = subprocess.run([sys.executable, "-I", "-c", stage.VERIFY, str(d)], capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (1, "a malformed manifest", ""), m)
                self.assertFalse((d / stage.RECORD).exists())


class Cleanup(unittest.TestCase):
    def test_a_failed_publish_cleans_up_under_the_staging_lock(self):
        tmp = f"{stage.PORT_DEST}/Data.v-0123456789abcdef.tmp-aabbccddeeff"
        failed = mock.Mock(returncode=255, stdout=b"", stderr=b"Connection reset")
        entries = [{"key": "data", "dest": f"{stage.PORT_DEST}/Data", "digest": "0123456789abcdef" + "0" * 48,
                    "tmp": tmp}]
        with mock.patch.object(stage.subprocess, "run", return_value=failed), \
                mock.patch.object(stage, "ssh", return_value="") as ssh:
            with self.assertRaises(SystemExit):
                stage.publish(entries)
        ssh.assert_called_once()
        cmd = ssh.call_args.args[0]
        self.assertIn(f"exec flock -w 1800 {stage.lock_path()} rm -rf -- {tmp}", cmd)


class Holds(unittest.TestCase):
    def test_vita_path(self):
        self.assertEqual(stage.vita_path(stage.REQUEST), "ux0:radical-data/rubinite/stage.request")

    def test_the_run_gets_the_request_and_the_lock(self):
        cmd = run.command("/r", "a.vpk", "out", ["--frames", "10"], "ux0:radical-data/rubinite/stage.request",
                          "stage-rubinite")
        self.assertEqual(cmd[:6], ["bash", str(Path("/r") / "tools" / "recovered" / "vita_emu.sh"), "--vpk", "a.vpk",
                                   "--out", "out"])
        i = cmd.index("--stage-request")
        self.assertEqual(cmd[i:i + 4], ["--stage-request", "ux0:radical-data/rubinite/stage.request", "--stage-lock",
                                        "stage-rubinite"])
        self.assertEqual(cmd[-2:], ["--frames", "10"])

    def test_a_callers_own_folder_takes_no_request(self):
        self.assertEqual(run.own_envs(["--env", "RADICAL_DATA=x", "--env=RADICAL_FIXED_DT=1", "--frames", "5"]),
                         {"RADICAL_DATA", "RADICAL_FIXED_DT"})
        cmd = run.command("/r", "a.vpk", "out", ["--env", "RADICAL_DATA=x"])
        self.assertNotIn("--stage-request", cmd)


class Console(unittest.TestCase):
    """--console: the paths, what the agent's hashes are checked against, and the run inside the lock."""

    def test_console_paths(self):
        data, schemas = f"{stage.PORT_DEST}/Data", f"{stage.PORT_DEST}/typetrees"
        self.assertEqual(stage.console_path(data), "ux0:radical-data/rubinite/Data")
        self.assertEqual(stage.console_path(schemas), "ux0:radical-data/rubinite/typetrees")

    def test_check_against_the_manifest(self):
        m = {"digest": "d" * 64, "files": [{"name": "a", "size": 1, "sha256": "1" * 64},
                                           {"name": "s/b", "size": 2, "sha256": "2" * 64}]}
        meta = b"{}"
        import hashlib
        own = {stage.MANIFEST: (len(meta), hashlib.sha256(meta).hexdigest()), stage.RECORD: (65, "x"),
               stage.console_device().OWNER_FILE: (10, "y")}
        good = dict(own, **{"a": (1, "1" * 64), "s/b": (2, "2" * 64)})
        self.assertEqual(stage.console_check(m, good, meta), [])
        # A changed file, an extra one, a missing one and a different manifest all count.
        self.assertEqual(stage.console_check(m, dict(good, a=(1, "0" * 64)), meta), ["a"])
        self.assertEqual(stage.console_check(m, dict(good, c=(1, "3" * 64)), meta), ["c"])
        self.assertEqual(stage.console_check(m, {k: v for k, v in good.items() if k != "s/b"}, meta), ["s/b"])
        self.assertEqual(stage.console_check(m, good, b"[]"), [stage.MANIFEST])

    def test_the_run_inside_the_lock_gets_absolute_paths(self):
        a = mock.Mock(console="h", keep=2, schemas="sch", game=None, full=False, texture_pack=Path("pk"),
                      dry_run=False, probe=False, force=True)
        args = stage.console_args(a, Path("ev.json"))
        self.assertEqual(args[:2], ["--console", "h"])
        for flag, rel in (("--fmod-events", "ev.json"), ("--schemas", "sch"), ("--texture-pack", "pk")):
            self.assertEqual(Path(args[args.index(flag) + 1]), Path(rel).resolve())
        self.assertIn("--force", args)
        self.assertNotIn("--full", args)
        a.full = True
        self.assertNotIn("--texture-pack", stage.console_args(a, Path("ev.json")))

    def test_inside_lock_reads_either_receipt(self):
        with mock.patch.dict(stage.os.environ, {"RADICAL_LOCKS": "vita-device"}, clear=True):
            self.assertTrue(stage.inside_lock())
        with mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "vita3k-4,vita-device"}, clear=True):
            self.assertTrue(stage.inside_lock())
        with mock.patch.dict(stage.os.environ, {"RADICAL_LOCKS": "vita3k-4"}, clear=True):
            self.assertFalse(stage.inside_lock())

    def test_option_misuse_stops_before_anything_is_read(self):
        for argv in (["--only", "data"], ["--probe"], ["--console", "h", "--probe"],
                     ["--console", "h", "--local", "x"]):
            with mock.patch.object(stage, "load_pack") as load:
                with self.assertRaises(SystemExit):
                    stage.main(argv)
                load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
