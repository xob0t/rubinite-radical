"""Tests for recovered/build.py's pipeline defaults, Vita options, LiveArea, and trophy wiring."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tools" / "scene_cuts"))
import cuts as scene_cuts  # noqa: E402

sys.path.insert(0, str(_REPO / "scripts"))
import locate  # noqa: E402

build = locate.load_port_build()


class BuildCommand(unittest.TestCase):
    def test_old_pipeline_reports_how_to_update(self):
        with mock.patch.dict(sys.modules, build=object()):
            with self.assertRaisesRegex(SystemExit, "Update Radical or set RADICAL_ROOT"):
                build.main(["--api-version"])

    def _run_main(self, argv, port=None, rc=0):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(locate, "WORK", Path(td)), \
                mock.patch.object(locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(locate, "port", return_value=port), \
                mock.patch.object(locate, "sources", return_value={}), \
                mock.patch.object(build, "export_livearea", return_value=build.LIVEAREA_DIR) as livearea, \
                mock.patch.object(build, "export_trophies", return_value=build.TROPHIES_DIR / "TROPHY.TRP") as trophies, \
                mock.patch.object(build, "export_fmod_events", return_value=None) as fmod, \
                mock.patch.object(build, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}) as skins, \
                mock.patch.object(build, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}) as video, \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}) as cuts, \
                mock.patch.object(build, "subprocess") as process:
            process.run.return_value.returncode = rc
            with self.assertRaises(SystemExit) as e:
                build.main(argv)
        self.assertEqual(e.exception.code, rc)
        process.run.assert_called_once()
        self.pipeline_env = process.run.call_args.kwargs["env"]
        self.loc = loc
        self.livearea, self.trophies = livearea, trophies
        self.post_exports = (fmod, skins, video, cuts)
        return process.run.call_args.args[0]

    def test_pc_defaults_and_cecil_precedence(self):
        locate.radical_tools("recovered", exe=False)
        import build as pipeline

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
                    self.assertNotIn("--backend", cmd)
                    self.assertEqual(cmd[cmd.index("--cecil") + 1], "env.dll")
                    cmd = self._run_main(["--arch", arch, "--cecil=cli.dll", "repair"])
                    self.assertIn("--cecil=cli.dll", cmd)
                    self.assertNotIn("--cecil", cmd)
            for target in ([], ["--arch", "armv7"]):
                for flag in ("--help", "-h", "--api-version"):
                    with self.subTest(target=target, flag=flag):
                        cmd = self._run_main([*target, flag])
                        self.assertEqual(cmd[cmd.index("--work") + 2:], [*target, flag])
                        for export in (self.livearea, self.trophies, *self.post_exports):
                            export.assert_not_called()

    def test_explicit_early_stages_skip_all_exports(self):
        for target in ([], ["--arch", "armv7"]):
            for args in (["--", "recover"], ["--schemas", "package", "recover"],
                         ["--schemas", "package", "--radical-exe", "vpk", "repair"]):
                with self.subTest(target=target, args=args):
                    argv = [*target, *args]
                    cmd = self._run_main(argv)
                    self.assertEqual(cmd[-len(argv):], argv)
                    self.assertNotIn("--precompile-shaders", cmd)
                    for export in (self.livearea, self.trophies, *self.post_exports):
                        export.assert_not_called()

    def test_wrapper_switches_after_separator_are_invalid_stages(self):
        for flag in ("--no-livearea", "--no-trophies", "--no-shaders", "--check-pins", "--export-fmod"):
            with self.subTest(flag=flag), mock.patch.object(sys, "stderr", io.StringIO()), \
                    mock.patch.object(build, "verify_build_pins") as verify, \
                    mock.patch.object(build, "export_fmod_events") as fmod, \
                    mock.patch.object(build, "subprocess") as process:
                with self.assertRaises(SystemExit) as error:
                    build.main(["--", flag])
                self.assertEqual(error.exception.code, 2)
                verify.assert_not_called()
                fmod.assert_not_called()
                process.run.assert_not_called()

    def test_target_defaults_and_explicit_stages(self):
        pc = ("pipeline", "port_helpers")
        vita = (*pc, "vita_target")
        web = (*vita, "web_builder")
        for argv, apis, expected in (
            ([], pc, {"post"}),
            (["tools"], pc, set()),
            (["--arch", "armv7"], web, {"shaders", "livearea", "trophies", "post"}),
            (["--arch=armv7", "link"], vita, set()),
            (["--arch=armv7", "--", "package"], vita, {"shaders", "post"}),
            (["--arch=armv7", "--", "vpk"], web, {"livearea", "trophies", "post"}),
            (["--arch=armv7", "package", "vpk"], web, {"shaders", "livearea", "trophies", "post"}),
            (["--arch=armv7", "--no-livearea"], web, {"shaders", "trophies", "post"}),
            (["--arch=armv7", "--no-trophies"], web, {"shaders", "livearea", "post"}),
            (["--arch=armv7", "--no-trophies", "--no-livearea", "--no-shaders", "--", "vpk"],
             vita, {"post"}),
        ):
            with self.subTest(argv=argv):
                cmd = self._run_main(argv)
                self.loc.assert_called_once_with(needs=apis, exe=False)
                self.assertEqual("--precompile-shaders" in cmd, "shaders" in expected)
                self.assertEqual(self.livearea.call_count, int("livearea" in expected))
                self.assertEqual(self.trophies.call_count, int("trophies" in expected))
                for export in self.post_exports:
                    self.assertEqual(export.call_count, int("post" in expected))
                for flag in ("--no-livearea", "--no-trophies", "--no-shaders"):
                    self.assertNotIn(flag, cmd)
                if "--" in argv:
                    self.assertEqual(cmd[cmd.index("--"):], argv[argv.index("--"):])

    def test_failed_package_skips_post_exports(self):
        self._run_main(["package"], rc=1)
        for export in self.post_exports:
            export.assert_not_called()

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
        cmd_split = self._run_main(["--arch", "armv7", "--no-livearea", "--no-trophies", "--vita-heap-mb", "192", "vpk"])
        self.assertEqual(cmd_split.count("--vita-heap-mb"), 1)
        self.assertEqual(cmd_split[cmd_split.index("--vita-heap-mb") + 1], "192")
        cmd_eq = self._run_main(["--arch=armv7", "--no-livearea", "--no-trophies", "--vita-heap-mb=200", "vpk"])
        self.assertIn("--vita-heap-mb=200", cmd_eq)

    def test_main_generates_and_forwards_livearea_for_vpk(self):
        cmd = self._run_main(["--arch", "armv7", "vpk"])
        self.livearea.assert_called_once_with(Path("C:/rad"))
        self.trophies.assert_called_once_with(Path("C:/rad"))
        self.assertEqual(cmd[cmd.index("--vita-livearea") + 1], str(build.LIVEAREA_DIR))
        self.assertEqual(cmd[cmd.index("--vita-trophy") + 1], f"{build.TROPHIES_COMM_ID}={self.trophies.return_value}")

    def test_main_respects_explicit_vpk_overrides(self):
        for options in (
            ["--vita-livearea", "C:/custom-la", "--vita-trophy", "RUBI00001_00=C:/c.trp"],
            ["--vita-livearea=C:/custom-la", "--vita-trophy=RUBI00001_00=C:/c.trp"],
        ):
            with self.subTest(options=options):
                argv = ["--arch", "armv7", *options, "vpk"]
                cmd = self._run_main(argv)
                self.loc.assert_called_once_with(needs=("pipeline", "port_helpers", "vita_target"), exe=False)
                self.livearea.assert_not_called()
                self.trophies.assert_not_called()
                self.assertEqual(cmd[-len(argv):], argv)
                for flag in ("--vita-livearea", "--vita-trophy"):
                    self.assertEqual(sum(a.split("=")[0] == flag for a in cmd), 1)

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
