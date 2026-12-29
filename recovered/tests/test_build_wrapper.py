"""Tests for recovered/build.py's pipeline defaults, Vita options, LiveArea, and trophy wiring."""

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tools" / "scene_cuts"))
import cuts as scene_cuts  # noqa: E402

_spec = importlib.util.spec_from_file_location("rubinite_build", _REPO / "recovered" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


class BuildCommand(unittest.TestCase):
    def _run_main(self, argv, port=None):
        import tempfile
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(build.locate, "WORK", Path(td)), \
                mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(build.locate, "port", return_value=port), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build, "export_fmod_events", return_value=None), \
                mock.patch.object(build, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                mock.patch.object(build, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                mock.patch.object(build.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            with self.assertRaises(SystemExit) as e:
                build.main(argv)
        self.assertEqual(e.exception.code, 0)
        run.assert_called_once()
        self.pipeline_env = run.call_args.kwargs["env"]
        return run.call_args.args[0]

    def test_pc_defaults_and_cecil_precedence(self):
        root = build.locate.radical(needs=("pipeline",), exe=False)
        spec = importlib.util.spec_from_file_location("radical_build", root / "tools/recovered/build.py")
        pipeline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pipeline)
        port = _REPO / "work/rubinite-vita"
        fallback = port / "tools/external/mono.cecil-0.10.0-beta6/Mono.Cecil.dll"
        for argv, env_cecil, checkout, backend, cecil in (
            ([], "my tools/Mono.Cecil.dll", None, "dn2cpp", "my tools/Mono.Cecil.dll"),
            (["--arch=x64"], "", port, "dn2cpp", fallback),
            (["--arch", "x64", "--", "repair"], "env.dll", port, "dn2cpp", "env.dll"),
            (["--backend", "il2cpp", "--cecil", "cli.dll"], "env.dll", port, "il2cpp", "cli.dll"),
            (["--backend=il2cpp", "--cecil=cli.dll"], "env.dll", None, "il2cpp", "cli.dll"),
        ):
            with self.subTest(argv=argv), mock.patch.dict(os.environ, {"MONO_CECIL": env_cecil}):
                os.environ.pop("RUBINITE_PORT", None)
                cmd = self._run_main(argv, port=checkout)
                args = pipeline.parser().parse_args(cmd[3:])
                paths = pipeline.Paths(args, pipeline.packs.load(args.pack, self.pipeline_env))
                self.assertEqual(paths.backend, backend)
                self.assertEqual(paths.cecil, Path(cecil).resolve())
                for flag in ("--backend", "--cecil"):
                    self.assertLessEqual(sum(a.split("=")[0] == flag for a in cmd), 1)

    def test_other_targets_and_info_keep_pipeline_defaults(self):
        with mock.patch.dict(os.environ, {"MONO_CECIL": "env.dll"}):
            for arch in ("x86", "linux-x64", "armv7", "switch-arm64"):
                with self.subTest(arch=arch):
                    cmd = self._run_main(["--arch", arch, "repair"])
                    self.assertFalse(build._has_opt(cmd, "backend"))
            for flag in ("--help", "-h", "--api-version"):
                with self.subTest(flag=flag):
                    cmd = self._run_main([flag])
                    self.assertFalse(build._has_opt(cmd, "backend"))
                    self.assertFalse(build._has_opt(cmd, "cecil"))

    def test_armv7_does_not_inject_vita_heap_mb_by_default(self):
        self.assertFalse(hasattr(build, "VITA_HEAP_MB"))
        self.assertFalse(hasattr(build, "with_vita_heap"))
        for argv in (
            ["--arch", "armv7", "--no-livearea", "--no-trophies", "vpk"],
            ["--arch=armv7", "--no-livearea", "--no-trophies"],
        ):
            with self.subTest(argv=argv):
                cmd = self._run_main(argv)
                self.assertFalse(any(a == "--vita-heap-mb" or a.startswith("--vita-heap-mb=") for a in cmd))

    def test_explicit_vita_heap_mb_is_passed_through(self):
        self.assertIn("--vita-heap-mb", build._VALUE_OPTS)
        self.assertEqual(build._stages_in(["--arch", "armv7", "--vita-heap-mb", "192", "vpk"]), ["vpk"])
        cmd_split = self._run_main(["--arch", "armv7", "--no-livearea", "--no-trophies", "--vita-heap-mb", "192", "vpk"])
        self.assertEqual(cmd_split.count("--vita-heap-mb"), 1)
        self.assertEqual(cmd_split[cmd_split.index("--vita-heap-mb") + 1], "192")
        cmd_eq = self._run_main(["--arch=armv7", "--no-livearea", "--no-trophies", "--vita-heap-mb=200", "vpk"])
        self.assertIn("--vita-heap-mb=200", cmd_eq)


class VitaLiveArea(unittest.TestCase):
    def test_want_livearea_conditions(self):
        self.assertTrue(build.want_livearea(["--arch", "armv7"]))
        self.assertTrue(build.want_livearea(["--arch=armv7", "vpk"]))
        self.assertTrue(build.want_livearea(["--arch", "armv7", "package", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "link"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "package"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--no-livearea"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--no-livearea", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--vita-livearea", "C:/custom", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--vita-livearea=C:/custom", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "x64"]))
        self.assertFalse(build.want_livearea(["--", "--arch", "armv7"]))

    def test_main_generates_and_forwards_livearea_for_vpk(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0)

        fake_trp = build.TROPHIES_DIR / "TROPHY.TRP"
        import tempfile
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(build.locate, "WORK", Path(td)), \
                mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(build.locate, "port", return_value=None), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build, "export_livearea", return_value=build.LIVEAREA_DIR) as exp_la, \
                mock.patch.object(build, "export_trophies", return_value=fake_trp) as exp_trp, \
                mock.patch.object(build, "export_fmod_events", return_value=None), \
                mock.patch.object(build, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                mock.patch.object(build, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                mock.patch.object(build.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "port_helpers", "vita_target", "web_builder"), exe=False)
        exp_la.assert_called_once_with(Path("C:/rad"))
        exp_trp.assert_called_once_with(Path("C:/rad"))
        self.assertEqual(len(calls), 1)
        cmd = calls[0]
        self.assertIn("--vita-livearea", cmd)
        self.assertEqual(cmd[cmd.index("--vita-livearea") + 1], str(build.LIVEAREA_DIR))
        self.assertIn("--vita-trophy", cmd)
        self.assertEqual(cmd[cmd.index("--vita-trophy") + 1], f"{build.TROPHIES_COMM_ID}={fake_trp}")
        self.assertNotIn("--no-livearea", cmd)
        self.assertNotIn("--no-trophies", cmd)

    def test_main_respects_no_livearea_and_explicit_override(self):
        for argv, expect_la, expect_trp in (
            (["--arch", "armv7", "--no-livearea", "--no-trophies", "vpk"], None, None),
            (["--arch", "armv7", "--vita-livearea", "C:/custom-la", "--vita-trophy", "RUBI00001_00=C:/c.trp", "vpk"],
             "C:/custom-la", "RUBI00001_00=C:/c.trp"),
        ):
            with self.subTest(argv=argv):
                calls = []
                import tempfile
                with tempfile.TemporaryDirectory() as td, \
                        mock.patch.object(build.locate, "WORK", Path(td)), \
                        mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                        mock.patch.object(build.locate, "port", return_value=None), \
                        mock.patch.object(build.locate, "sources", return_value={}), \
                        mock.patch.object(build, "export_livearea") as exp_la, \
                        mock.patch.object(build, "export_trophies") as exp_trp, \
                        mock.patch.object(build, "export_fmod_events", return_value=None), \
                        mock.patch.object(build, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                        mock.patch.object(build, "export_video_stills",
                                          return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                        mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                        mock.patch.object(build.subprocess, "run",
                                          side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                    with self.assertRaises(SystemExit) as e:
                        build.main(argv)
                self.assertEqual(e.exception.code, 0)
                loc.assert_called_once_with(needs=("pipeline", "port_helpers", "vita_target"), exe=False)
                exp_la.assert_not_called()
                exp_trp.assert_not_called()
                cmd = calls[0]
                self.assertNotIn("--no-livearea", cmd)
                self.assertNotIn("--no-trophies", cmd)
                if expect_la is None:
                    self.assertNotIn("--vita-livearea", cmd)
                else:
                    self.assertEqual(cmd.count("--vita-livearea"), 1)
                    self.assertEqual(cmd[cmd.index("--vita-livearea") + 1], expect_la)
                if expect_trp is None:
                    self.assertNotIn("--vita-trophy", cmd)
                else:
                    self.assertEqual(cmd.count("--vita-trophy"), 1)
                    self.assertEqual(cmd[cmd.index("--vita-trophy") + 1], expect_trp)

    def test_help_and_api_version_skip_exports_and_livearea(self):
        for flag in ("--help", "-h", "--api-version"):
            with self.subTest(flag=flag):
                self.assertFalse(build.want_livearea(["--arch", "armv7", flag]))
                self.assertFalse(build.want_trophies(["--arch", "armv7", flag]))
                self.assertFalse(build._should_run_post_exports([flag]))
                self.assertFalse(build._should_run_post_exports(["--arch", "armv7", flag]))

        # Value options taking a path/value must not confuse stage detection.
        self.assertEqual(build._stages_in(["--schemas", "package", "--radical-exe", "vpk", "repair"]), ["repair"])
        self.assertFalse(build._should_run_post_exports(["--schemas", "package", "repair"]))
        self.assertTrue(build._should_run_post_exports(["--schemas", "typetrees", "package"]))


class VitaShaderModes(unittest.TestCase):
    def _run_main(self, argv):
        calls = []
        import tempfile
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(build.locate, "WORK", Path(td)), \
                mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(build.locate, "port", return_value=None), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build, "export_fmod_events", return_value=None), \
                mock.patch.object(build, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                mock.patch.object(build, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(argv)
        self.assertEqual(e.exception.code, 0)
        return calls[0]

    def test_armv7_defaults_to_precompile_shaders_when_package_runs(self):
        for argv in (
            ["--arch", "armv7", "--no-livearea", "--no-trophies"],
            ["--arch=armv7", "--no-livearea", "--no-trophies", "package"],
        ):
            with self.subTest(argv=argv):
                cmd = self._run_main(argv)
                self.assertIn("--precompile-shaders", cmd)
                self.assertNotIn("--first-launch-shaders", cmd)

        # vpk-only, link-only, and x64 builds do not inject --precompile-shaders.
        for argv in (
            ["--arch", "armv7", "--no-livearea", "--no-trophies", "vpk"],
            ["--arch", "armv7", "link"],
            ["--arch", "x64"],
        ):
            with self.subTest(argv=argv):
                cmd = self._run_main(argv)
                self.assertNotIn("--precompile-shaders", cmd)

    def test_explicit_shader_modes_and_conflicts(self):
        cmd_fl = self._run_main(["--arch", "armv7", "--no-livearea", "--no-trophies", "--first-launch-shaders"])
        self.assertIn("--first-launch-shaders", cmd_fl)
        self.assertNotIn("--precompile-shaders", cmd_fl)

        cmd_cache = self._run_main(["--arch", "armv7", "--no-livearea", "--no-trophies", "--vita-shader-cache", "C:/sc"])
        self.assertIn("--vita-shader-cache", cmd_cache)
        self.assertNotIn("--precompile-shaders", cmd_cache)

        cmd_none = self._run_main(["--arch", "armv7", "--no-livearea", "--no-trophies", "--no-shaders"])
        self.assertNotIn("--precompile-shaders", cmd_none)
        self.assertNotIn("--first-launch-shaders", cmd_none)
        self.assertNotIn("--no-shaders", cmd_none)

        with self.assertRaises(SystemExit) as e:
            build.main(["--arch", "armv7", "--precompile-shaders", "--first-launch-shaders"])
        self.assertIn("Choose at most one", str(e.exception.code))


if __name__ == "__main__":
    unittest.main()
