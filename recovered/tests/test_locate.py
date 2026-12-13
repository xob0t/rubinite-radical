"""Tests for scripts/locate.py (this repo's description of itself to Radical's tools/port_locate.py)."""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402


def _locator(repo, env):
    return locate.port_locate.Locator(repo, locate.API, checkouts=[locate.PORT], env=env, stream=io.StringIO())


class LocateTest(unittest.TestCase):
    def test_finds_radical_and_verifies_api(self):
        root = locate.radical(needs=("pipeline", "vita_target", "port_helpers"), exe=False)
        self.assertTrue((root / "tools" / "api.json").is_file())
        self.assertTrue((root / "tools" / "recovered" / "build.py").is_file())
        self.assertTrue((root / "tools" / "port_locate.py").is_file())
        self.assertTrue((root / "tools" / "recovered" / "engine" / "Engine.cs").is_file())

    def test_written_for_dn2cpp_vita_and_port_helpers(self):
        self.assertEqual(locate.API["vita_target"], 10)
        self.assertEqual(locate.API["port_helpers"], 1)
        self.assertEqual(locate.API["texture_subst"], 3)
        self.assertNotIn("run_harness", locate.API)  # no tool here uses tools/coverage

    def test_unlisted_api_is_an_error(self):
        with self.assertRaises(locate.port_locate.LocateError):
            locate.radical(needs=("run_harness",), exe=False)

    def test_optional_port_returns_none_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "isolated" / "rubinite-radical"
            fake_repo.mkdir(parents=True)
            env = {k: v for k, v in os.environ.items() if k not in ("RUBINITE_PORT", "RUBINITE_VITA_PORT")}
            self.assertIsNone(_locator(fake_repo, env).checkout("rubinite-vita"))

    def test_optional_port_respects_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_port = Path(tmp) / "rubinite-vita"
            fake_port.mkdir()
            (fake_port / "port.toml").write_text("title_id = 'RUBI00001'\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"RUBINITE_PORT": str(fake_port)}, clear=False):
                self.assertEqual(locate.port(required=False), fake_port.resolve())

    def test_deprecated_port_alias_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_port = Path(tmp) / "rubinite-vita"
            fake_port.mkdir()
            (fake_port / "port.toml").write_text("", encoding="utf-8")
            loc = _locator(REPO, {"RUBINITE_VITA_PORT": str(fake_port)})
            self.assertEqual(loc.checkout("rubinite-vita"), fake_port.resolve())
            self.assertIn("RUBINITE_VITA_PORT is deprecated", loc.stream.getvalue())

    def test_conflicting_radical_env_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            a.mkdir()
            b.mkdir()
            with self.assertRaises(SystemExit):
                _locator(REPO, {"RADICAL_ROOT": str(a), "RADICAL": str(b)}).radical_root()

    def test_api_version_mismatch_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_rad = Path(tmp) / "radical"
            (fake_rad / "tools" / "recovered").mkdir(parents=True)
            (fake_rad / "tools" / "recovered" / "build.py").write_text("# stub\n", encoding="utf-8")
            (fake_rad / "tools" / "api.json").write_text(json.dumps({"pipeline": 999}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                locate.radical(needs=("pipeline",), exe=False, root=fake_rad)

    def test_default_game_respects_env(self):
        with mock.patch.dict(os.environ, {"RUBINITE_GAME": "C:/custom/Rubinite"}, clear=False):
            self.assertEqual(locate.default_game(), Path("C:/custom/Rubinite").resolve())

    def test_sources_contains_expected_keys(self):
        info = locate.sources()
        self.assertIn("rubinite-radical", info)
        self.assertIn("radical", info)
        self.assertIn("api", info["radical"])


if __name__ == "__main__":
    unittest.main()
