"""scripts/vita/stage_data.py and scripts/vita/run.py: the FMOD events table the stager sends, the publish command (one
command under flock on the port's lock, a single stage request, rename-safe repair), and the request a run holds.
Nothing here talks to the Vita host; scripts/vita/publish_check.py runs the publish program there, in a scratch folder."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VITA = Path(__file__).resolve().parents[2] / "scripts" / "vita"
# A placeholder Vita host and folder (Radical's docs/local-config.md): this PC's own local config is never read.
VITA_HOST_ENV = {"RADICAL_VITA_HOST": "vita-host.example", "RADICAL_VITA_ROOT": "/srv/vita-test",
                 "RADICAL_LOCAL_CONFIG": str(Path(tempfile.gettempdir()) / "rubinite-no-such-local-config.json")}
_env = None


def setUpModule():
    global _env
    _env = mock.patch.dict(os.environ, VITA_HOST_ENV)
    _env.start()


def tearDownModule():
    global _env
    if _env is not None:
        _env.stop()
        _env = None


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, VITA / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


with mock.patch.dict(os.environ, VITA_HOST_ENV):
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


class FirstUseList(unittest.TestCase):
    def test_the_repos_list_goes_in_as_radical_first_use(self):
        got = stage.first_use_list(None)
        self.assertEqual(got, [((stage.REPO / "recovered" / "first-use.txt").resolve(), "radical-first-use.txt")])

    def test_a_given_list_and_a_missing_one(self):
        with tempfile.TemporaryDirectory() as d:
            given = Path(d) / "list.txt"
            given.write_text("# radical first-use v1\n", encoding="utf-8")
            self.assertEqual(stage.first_use_list(str(given)), [(given.resolve(), stage.FIRST_USE_NAME)])
            self.assertEqual(stage.first_use_list(str(Path(d) / "missing.txt")), [])


class PortFilesAfterSlimming(unittest.TestCase):
    def test_the_pack_checks_the_games_files_only_and_the_ports_files_still_go_in(self):
        # The texture pack records the game's own files; a port file right in the data folder (the first-use list)
        # given to slim() made every staging with a pack stop ("the data's files aren't the ones ...").
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            game_file, events, first_use = d / "globalgamemanagers", d / "events.json", d / "first-use.txt"
            for f in (game_file, events, first_use):
                f.write_text("x", encoding="utf-8")
            seen = {}

            def slim(files, pack, build):
                seen["slim"] = [n for _, n in files]
                return list(files), {"after": 0, "before": 0, "left_out": 0, "stripped": 0, "pack": 0, "textures": 0}

            def write_local(files, folder):
                seen["staged"] = [n for _, n in files]

            with mock.patch.object(stage.port_build, "verify_build_pins", return_value=("Steam build test", None)), \
                    mock.patch.object(stage, "fmod_events", return_value=events), \
                    mock.patch.object(stage, "data_files", return_value=[(game_file, "globalgamemanagers")]), \
                    mock.patch.object(stage, "sprite_skins", return_value=[]), \
                    mock.patch.object(stage, "video_stills", return_value=[]), \
                    mock.patch.object(stage, "slim", side_effect=slim), \
                    mock.patch.object(stage, "unplayed_banks", side_effect=lambda files, ev: (files, 0)), \
                    mock.patch.object(stage, "write_local", side_effect=write_local):
                stage.main(["--game", str(d), "--first-use", str(first_use), "--local", str(d / "out"),
                            "--no-scene-cuts"])
            self.assertEqual(seen["slim"], ["globalgamemanagers"])
            self.assertEqual(sorted(seen["staged"]),
                             sorted(["globalgamemanagers", stage.FMOD_EVENTS_NAME, stage.FIRST_USE_NAME]))


class SceneCuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name)
        self.level = self.game / "Rubinite_Data" / "level23"
        self.level.parent.mkdir()
        self.level.write_bytes(b"whole level")
        self.cuts = self.game / "cuts"
        self.args = ["--game", str(self.game), "--schemas", str(self.game)]
        for ver in stage.SCHEMAS:
            (self.game / (ver + ".bin")).write_bytes(b"schema")

    def test_missing_manifest_stops_before_publish_or_version_reuse(self):
        sizes = dict.fromkeys(("after", "before", "left_out", "stripped", "pack", "textures"), 0)
        with mock.patch.object(stage, "SCENE_CUTS", self.cuts), \
                mock.patch.object(stage.port_build, "verify_build_pins", return_value=("test", {})), \
                mock.patch.object(stage, "fmod_events"), mock.patch.object(stage, "port_files", return_value=[]), \
                mock.patch.object(stage, "slim", side_effect=lambda files, *args: (files, sizes)), \
                mock.patch.object(stage, "unplayed_banks", side_effect=lambda files, ev: (files, 0)), \
                mock.patch.object(stage.staging, "inside_lock", return_value=True), mock.patch.object(stage.staging.Host, "stage") as send, \
                mock.patch.object(stage.staging, "console_stage") as console, mock.patch.object(stage, "write_local") as local:
            for args in (["--dry-run"], ["--console", "h", "--probe", "--dry-run"],
                         ["--local", "out", "--full", "--scene-cuts", str(self.game / "missing")]):
                with self.subTest(args=args), self.assertRaisesRegex(SystemExit, "scene-cuts.json"):
                    stage.main(self.args + args)
            send.assert_not_called()
            console.assert_not_called()
            local.assert_not_called()
            stage.main(self.args + ["--local", "out", "--no-scene-cuts"])
            self.assertEqual(local.call_args.args[0], [(self.level.resolve(), "level23")])
            stage.main(self.args + ["--console", "h", "--only", "schemas"])
            console.assert_called_once()

    def test_proof_and_both_hashes_still_required(self):
        copy = self.cuts / "files" / "level23"
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"cut")
        files = [(self.level, "level23")]
        entry = dict(stage.staging.manifest(files)["files"][0], objects=3, cut=2,
                     cut_size=3, cut_sha256=stage.file_sha256(copy))
        manifest = self.cuts / "scene-cuts.json"
        tool = mock.Mock()
        tool.stale_inputs.return_value = []
        with mock.patch.dict(sys.modules, {"cuts": mock.Mock(tool=mock.Mock(return_value=tool))}):
            manifest.write_text('{"files":[]}', encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "level23"):
                stage.scene_cuts(files, self.cuts, self.game)
            unchanged = dict(entry, cut_size=entry["size"], cut_sha256=entry["sha256"])
            manifest.write_text(json.dumps({"files": [unchanged]}), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "level23"):
                stage.scene_cuts(files, self.cuts, self.game)
            manifest.write_text(json.dumps({"files": [entry]}), encoding="utf-8")
            out, _ = stage.scene_cuts(files, self.cuts, self.game)
            self.assertEqual(out, [(copy.resolve(), "level23")])
            self.assertNotEqual(stage.staging.manifest(out)["digest"], stage.staging.manifest(files)["digest"])
            tool.stale_inputs.return_value = ["rules"]
            with self.assertRaisesRegex(SystemExit, "rules"):
                stage.scene_cuts(files, self.cuts, self.game)
            tool.stale_inputs.return_value = []
            copy.write_bytes(b"bad")
            with self.assertRaisesRegex(SystemExit, "isn't the copy"):
                stage.scene_cuts(files, self.cuts, self.game)
            self.level.write_bytes(b"other level")
            with self.assertRaisesRegex(SystemExit, "isn't the file"):
                stage.scene_cuts(files, self.cuts, self.game)


def host():
    return stage.staging.Host(stage.vita_host(), stage.port_dest(), stage.lock_path())


class Publish(unittest.TestCase):
    def entries(self):
        d = f"{stage.PORT_DEST}/Data"
        return [{"key": "data", "dest": d, "digest": "0123456789abcdef" + "0" * 48,
                 "tmp": f"{d}.v-0123456789abcdef.tmp-aabbccddeeff"},
                {"key": "schemas", "dest": f"{stage.PORT_DEST}/typetrees", "digest": "f" * 64, "tmp": ""}]

    def test_one_command_under_flock_on_the_port_lock(self):
        cmd = host().publish_command(self.entries())
        # The lock lives as long as the publishing process: flock runs it.
        self.assertIn(f"exec flock -w 1800 {stage.lock_path()} python3 -c", cmd)
        self.assertTrue(stage.lock_path().endswith("/locks/stage-rubinite.lock"))
        self.assertIn("stage.request", cmd)

    def test_bad_entries_refused(self):
        bad = self.entries()
        bad[0]["tmp"] = "/etc"
        with self.assertRaises(SystemExit):
            host().publish_command(bad)
        bad = self.entries()
        bad[1]["dest"] = "/srv/vita-test/data/Vita3K/ux0/radical-data/t2d/Data"
        with self.assertRaises(SystemExit):
            host().publish_command(bad)

    def test_the_program_parses_and_never_moves_a_damaged_version_away(self):
        import ast
        ast.parse(stage.staging.PUBLISH)
        # A damaged version folder isn't renamed: the fresh copy goes in under a new name, the request switches, and
        # only then is the old one removed, after an exclusive non-blocking flock on its .hold.
        self.assertIn('name += ".r" + secrets.token_hex(6)', stage.staging.PUBLISH)
        self.assertLess(stage.staging.PUBLISH.index("os.rename(tmp_req, req)"), stage.staging.PUBLISH.index("remove_free(os.path.join"))
        self.assertIn("fcntl.LOCK_EX | fcntl.LOCK_NB", stage.staging.PUBLISH)
        self.assertIn("signal.SIGHUP, signal.SIG_IGN", stage.staging.PUBLISH)


class Verify(unittest.TestCase):
    """The VERIFY snippet the Vita host runs, here on a local folder: a folder it already checked (with its .radical-stage
    record) checks again, and a changed file doesn't."""

    def verify(self, folder):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-I", "-c", stage.staging.VERIFY, str(folder)], capture_output=True).returncode

    def test_a_checked_folder_checks_again(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.txt").write_bytes(b"alpha\n")
            m = stage.staging.manifest([(d / "a.txt", "a.txt")])
            (d / stage.staging.MANIFEST).write_text(json.dumps(m), encoding="utf-8")
            self.assertEqual(self.verify(d), 0)
            self.assertTrue((d / stage.staging.RECORD).is_file())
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
        exec(stage.staging.VERIFY_FN, scope)
        for m in bad:
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                (d / "a.txt").write_bytes(b"alpha\n")
                (d / stage.staging.MANIFEST).write_text(json.dumps(m), encoding="utf-8")
                self.assertEqual(scope["verify"](str(d)), "a malformed manifest", m)
                r = subprocess.run([sys.executable, "-I", "-c", stage.staging.VERIFY, str(d)], capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (1, "a malformed manifest", ""), m)
                self.assertFalse((d / stage.staging.RECORD).exists())


class Cleanup(unittest.TestCase):
    def test_a_failed_publish_cleans_up_under_the_staging_lock(self):
        tmp = f"{stage.PORT_DEST}/Data.v-0123456789abcdef.tmp-aabbccddeeff"
        failed = mock.Mock(returncode=255, stdout=b"", stderr=b"Connection reset")
        entries = [{"key": "data", "dest": f"{stage.PORT_DEST}/Data", "digest": "0123456789abcdef" + "0" * 48,
                    "tmp": tmp}, {"key": "schemas", "dest": f"{stage.PORT_DEST}/typetrees", "digest": "f" * 64, "tmp": ""}]
        with mock.patch.object(stage.staging.subprocess, "run", return_value=failed), \
                mock.patch.object(stage.staging, "ssh", return_value="") as ssh:
            with self.assertRaises(SystemExit):
                host().publish(entries)
        ssh.assert_called_once()
        cmd = ssh.call_args.args[1]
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

    def test_console_paths_need_no_vita_host(self):
        pack = mock.Mock()
        pack.vita.data = "ux0:radical-data/rubinite/Data"
        # No Vita host in the environment or the local config: a console's paths come from the pack alone.
        with mock.patch.dict(os.environ, {"RADICAL_VITA_HOST": "", "RADICAL_VITA_ROOT": ""}):
            self.assertEqual(stage.console_destinations(pack),
                             ("ux0:radical-data/rubinite/Data", "ux0:radical-data/rubinite/typetrees"))
            for bad in ("ux0:radical-data/other/Data", "ux0:radical-data/rubinite/../x/Data", "ux0:radical-data/rubinite/D"):
                pack.vita.data = bad
                with self.subTest(bad=bad), self.assertRaises(SystemExit):
                    stage.console_destinations(pack)

    def fake_console(self, tree, record=None, marker=b"m", hashes=None):
        """A console with `tree` ({console path: {name: size}}) whose writes and agent fail the test, except `hash`
        when hashes is given."""
        c = mock.Mock(host="h")
        for write in ("put", "put_bytes", "mkdirs", "remove", "rename", "rmdir", "remove_tree", "install", "cmd",
                      "agent", "df", "ensure_agent"):
            getattr(c, write).side_effect = AssertionError(f"{write} on the console")
        if hashes is None:
            c.hash.side_effect = AssertionError("hash on the console")
        else:
            c.hash.return_value = (hashes, [], 0.1)

        def listing(folder):
            names = tree.get(folder.rstrip("/"))
            return None if names is None else [(n, False, s) for n, s in names.items()]
        c.listing.side_effect = listing
        c.get_or_none.side_effect = lambda p: (record.encode() if p.endswith(stage.staging.RECORD) and record else
                                               marker if p.endswith(stage.subst.REQUIRED_NAME) else None)
        return c

    def staged(self, d):
        import hashlib
        files = []
        for name, data in (("level0", b"L" * 10), (stage.subst.REQUIRED_NAME, b"m")):
            f = Path(d) / name.replace("/", "_")
            f.write_bytes(data)
            files.append((f, name))
        m = stage.staging.manifest(files)
        sha = {n: hashlib.sha256(f.read_bytes()).hexdigest() for f, n in files}
        return files, m, sha

    def test_dry_run_probe_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            files, m, _ = self.staged(d)
            dest = "ux0:radical-data/rubinite/Data"
            # Nothing staged yet: it lists, says what is needed, and asks the agent for nothing.
            c = self.fake_console({})
            with mock.patch.object(stage.staging, "console_device", return_value=mock.Mock(OWNER_FILE=".owner",
                                                                                    plain_name=lambda n: True)):
                stage.staging.console_send(c, files, dest, dry_run=True, owner=stage.CONSOLE_OWNER)
                # Already staged by size: reported as such, still without the agent.
                c = self.fake_console({dest: {"level0": 10, stage.subst.REQUIRED_NAME: 1}}, record=m["digest"])
                stage.staging.console_send(c, files, dest, dry_run=True, owner=stage.CONSOLE_OWNER)

    def test_staging_again_checks_the_live_tree(self):
        with tempfile.TemporaryDirectory() as d:
            files, m, sha = self.staged(d)
            dest = "ux0:radical-data/rubinite/Data"
            device = mock.Mock(OWNER_FILE=".owner", plain_name=lambda n: True)
            pack = (stage.TEXTURES_DIR, stage.subst.REQUIRED_NAME)
            with mock.patch.object(stage.staging, "console_device", return_value=device):
                tree = {dest: {"level0": 10, stage.subst.REQUIRED_NAME: 1}}
                c = self.fake_console(tree, record=m["digest"], hashes={})
                self.assertEqual(stage.staging.console_staged(c, dest, m, False, pack), (True, ""))
                # A file of another size, or a marker whose bytes changed, isn't staged.
                c = self.fake_console({dest: {"level0": 9, stage.subst.REQUIRED_NAME: 1}}, record=m["digest"], hashes={})
                self.assertFalse(stage.staging.console_staged(c, dest, m, False, pack)[0])
                c = self.fake_console(tree, record=m["digest"], marker=b"x", hashes={})
                ok, why = stage.staging.console_staged(c, dest, m, False, pack)
                self.assertFalse(ok)
                self.assertIn(stage.subst.REQUIRED_NAME, why)

    def test_check_against_the_manifest(self):
        m = {"digest": "d" * 64, "files": [{"name": "a", "size": 1, "sha256": "1" * 64},
                                           {"name": "s/b", "size": 2, "sha256": "2" * 64}]}
        meta = b"{}"
        import hashlib
        own = {stage.staging.MANIFEST: (len(meta), hashlib.sha256(meta).hexdigest()), stage.staging.RECORD: (65, "x"),
               stage.staging.console_device().OWNER_FILE: (10, "y")}
        good = dict(own, **{"a": (1, "1" * 64), "s/b": (2, "2" * 64)})
        self.assertEqual(stage.staging.console_check(m, good, meta), [])
        # A changed file, an extra one, a missing one and a different manifest all count.
        self.assertEqual(stage.staging.console_check(m, dict(good, a=(1, "0" * 64)), meta), ["a"])
        self.assertEqual(stage.staging.console_check(m, dict(good, c=(1, "3" * 64)), meta), ["c"])
        self.assertEqual(stage.staging.console_check(m, {k: v for k, v in good.items() if k != "s/b"}, meta), ["s/b"])
        self.assertEqual(stage.staging.console_check(m, good, b"[]"), [stage.staging.MANIFEST])

    def test_the_run_inside_the_lock_gets_absolute_paths(self):
        a = mock.Mock(console="h", keep=2, schemas="sch", game=None, full=False, texture_pack=Path("pk"),
                      sprite_skins=None, first_use=None, video_stills=None, scene_cuts=Path("cuts"), no_scene_cuts=False,
                      dry_run=False, probe=False, force=True)
        args = stage.console_args(a, Path("ev.json"))
        self.assertEqual(args[:2], ["--console", "h"])
        for flag, rel in (("--fmod-events", "ev.json"), ("--schemas", "sch"), ("--texture-pack", "pk"),
                          ("--scene-cuts", "cuts")):
            self.assertEqual(Path(args[args.index(flag) + 1]), Path(rel).resolve())
        self.assertIn("--force", args)
        self.assertNotIn("--full", args)
        self.assertNotIn("--no-scene-cuts", args)
        a.full = a.no_scene_cuts = True
        args = stage.console_args(a, Path("ev.json"))
        self.assertNotIn("--texture-pack", args)
        self.assertIn("--no-scene-cuts", args)

    def test_inside_lock_reads_either_receipt(self):
        with mock.patch.dict(stage.os.environ, {"RADICAL_LOCKS": "vita-device"}, clear=True):
            self.assertTrue(stage.staging.inside_lock())
        with mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "vita3k-4,vita-device"}, clear=True):
            self.assertTrue(stage.staging.inside_lock())
        with mock.patch.dict(stage.os.environ, {"RADICAL_LOCKS": "vita3k-4"}, clear=True):
            self.assertFalse(stage.staging.inside_lock())

    def test_option_misuse_stops_before_anything_is_read(self):
        for argv in (["--only", "data"], ["--probe"], ["--console", "h", "--probe"],
                     ["--console", "h", "--local", "x"]):
            with mock.patch.object(stage, "load_pack") as load:
                with self.assertRaises(SystemExit):
                    stage.main(argv)
                load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
