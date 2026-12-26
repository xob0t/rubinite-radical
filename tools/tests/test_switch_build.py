"""Switch CLI integration tests using a synthetic install and stand-ins for the external toolchains."""

import contextlib
import hashlib
import importlib.util
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("switch_build", ROOT / "scripts/switch/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class SwitchBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.game = self.root / "PC game"
        self.work = self.root / "Switch build"
        self.out = self.work / "sdmc/switch/rubinite"
        self.data = self.game / "Rubinite_Data"
        self.nro = self.root / "radical_switch.nro"
        self.nro.write_bytes(bytes(16) + b"NRO0fixture")
        self.schema = self.root / "6000.3.23f1.bin"
        self.schema.write_bytes(struct.pack("<4sII", b"RTTS", 1, len(build.UNITY)) + build.UNITY.encode())
        self.assets = list(build.data_names())
        for name in self.assets + ["Managed/Assembly-CSharp.dll", "Plugins/x86_64/Steam.dll", "../Rubinite.exe",
                                   "steam_api64.dll", "StreamingAssets/Plugins/x.dll", "StreamingAssets/helper.exe",
                                   "StreamingAssets/FmodData/events.json", "radical-textures.required",
                                   "level99", "StreamingAssets/Extra.bank"]:
            path = self.data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        pin = hashlib.sha256(b"globalgamemanagers").hexdigest()
        manifest = {"game": {"builds": [{"name": "fixture", "files": {"Rubinite_Data/globalgamemanagers": pin}}]}}
        self.replace(build.locate.load_port_build(), "load_manifest", return_value=manifest)
        self.replace(build.locate, "radical", return_value=self.root)
        self.paths = ["--game", str(self.game), "--work", str(self.work)]
        self.stage = ["stage", *self.paths, "--nro", str(self.nro), "--schemas", str(self.root)]
        self.prep = ["prepare", *self.paths, "--cecil", str(self.root / "Mono.Cecil.dll")]

    def replace(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def refusal(self, argv, message):
        with contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as result:
            build.main(argv)
        self.assertNotEqual(result.exception.code, 0)
        self.assertIn(message, stderr.getvalue())

    def test_prepare(self):
        run = self.replace(subprocess, "run")
        cpp = self.work / "recovered-build/switch-arm64-dn2cpp/cpp"
        self.refusal(self.prep, "missing generated.cpp")
        cpp.mkdir(parents=True)
        (cpp / "generated.cpp").touch()
        build.main([*self.prep, "--dn2cpp", str(self.root)])
        self.assertEqual(run.call_args.args[0], [
            sys.executable, "-I", str(self.root / "tools/recovered/build.py"),
            "--pack", str(ROOT / "recovered"), "--work", str(self.work), "--arch", "switch-arm64",
            "--backend", "dn2cpp", "--game", str(self.game), "--cecil", str(self.root / "Mono.Cecil.dll"),
            "--dn2cpp", str(self.root), "recover", "repair", "link", "il2cpp", "package",
        ])
        self.assertTrue(run.call_args.kwargs["check"])

    def test_empty_cecil_uses_port_fallback(self):
        self.replace(build.locate, "port", return_value=None)
        with patch.dict(os.environ, {"MONO_CECIL": ""}):
            self.refusal(["prepare", *self.paths], "MONO_CECIL")

    def test_reject_wrong_schema_and_missing_assets(self):
        self.assertEqual(len(set(self.assets)), 183)
        original = self.schema.read_bytes()
        self.schema.write_bytes(original[:-1] + b"9")
        self.refusal(self.stage, "type-tree schema")
        self.schema.write_bytes(original)
        for name in ("Resources/unity default resources", "globalgamemanagers.assets", "sharedassets49.assets.resS"):
            path = self.data / name
            path.unlink()
            self.refusal(self.stage, path.name)
            path.touch()
        self.assertFalse(self.out.exists())

    def test_install_is_verified_and_read_only(self):
        self.refusal([*self.prep, "--work", str(ROOT)], "under work/")
        self.refusal([*self.prep, "--work", str(self.game / "output")], "read-only")
        (self.data / "globalgamemanagers").write_bytes(b"changed")
        for args in (self.prep, self.stage):
            self.refusal(args, "build identity check failed")
        self.assertFalse(self.work.exists())

    def test_stage(self):
        def fmod(banks, dest):
            self.assertTrue((banks / "Master.bank").is_file())
            dest.parent.mkdir()
            dest.write_bytes(b"metadata")

        def skins(game, dest):
            dest.mkdir()
            (dest / "skins.tsv").touch()
            return {"sprites": 1}

        def video(game, dest):
            dest.mkdir()
            for name in ("videos.tsv", "videos.json", "clip.rvid"):
                (dest / name).touch()
            return {"summary": {"stills": 42, "problems": []}}

        with patch.dict(sys.modules, {"fmod_rules": SimpleNamespace(write_events_json=fmod),
                                      "skin_rules": SimpleNamespace(export=skins),
                                      "video_rules": SimpleNamespace(export=video)}):
            build.main(self.stage)
        extras = {"radical-first-use.txt", "StreamingAssets/FmodData/events.json", "StreamingAssets/RubSpriteSkin/skins.tsv",
                  "StreamingAssets/RubVideo/videos.tsv", "StreamingAssets/RubVideo/clip.rvid"}
        expected = {"Data/" + name for name in set(self.assets) | extras}
        expected.update({"radical.nro", "schemas/6000.3.23f1.bin"})
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()}, expected)
        self.assertEqual((self.out / "radical.nro").read_bytes(), self.nro.read_bytes())
        self.assertEqual((self.out / "Data/StreamingAssets/FmodData/events.json").read_bytes(), b"metadata")
        for name in self.assets:
            self.assertEqual((self.out / "Data" / name).read_bytes(), (self.data / name).read_bytes())
        self.refusal(self.stage, "already exists")

    def test_no_partial_stage(self):
        self.schema.unlink()
        self.refusal(self.stage, self.schema.name)
        self.assertEqual(list(self.out.parent.iterdir()), [])
        self.nro.write_bytes(b"MZ")
        self.refusal(self.stage, "NRO0")

    def test_generate_schema_and_abort_on_missing_bank(self):
        run = self.replace(subprocess, "run")
        (self.data / "StreamingAssets/Master.bank").unlink()
        self.refusal(self.stage[:-2], "Master.bank")
        self.assertEqual(run.call_args.args[0][:5], [
            sys.executable, "-I", str(self.root / "tools/typetrees/gen_schema.py"), "6000.3.23f1", "--out"])
        self.assertEqual(list(self.out.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
