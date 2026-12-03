"""Tests for scripts/locate.py."""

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


class LocateTest(unittest.TestCase):
    def test_finds_radical_and_verifies_api(self):
        root = locate.radical(needs=("pipeline", "vita_target"), exe=False)
        self.assertTrue((root / "tools" / "api.json").is_file())
        self.assertTrue((root / "tools" / "recovered" / "build.py").is_file())

    def test_optional_port_returns_none_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "isolated" / "rubinite-radical"
            fake_repo.mkdir(parents=True)
            env = {k: v for k, v in os.environ.items() if k not in ("RUBINITE_PORT", "RUBINITE_VITA_PORT")}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(locate, "REPO", fake_repo):
                self.assertIsNone(locate.port(required=False))

    def test_optional_port_respects_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_port = Path(tmp) / "rubinite-vita"
            fake_port.mkdir()
            (fake_port / "port.toml").write_text("title_id = 'RUBI00001'\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"RUBINITE_PORT": str(fake_port)}, clear=False):
                self.assertEqual(locate.port(required=False), fake_port.resolve())

    def test_conflicting_radical_env_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            a.mkdir()
            b.mkdir()
            with mock.patch.dict(os.environ, {"RADICAL_ROOT": str(a), "RADICAL": str(b)}, clear=False):
                with self.assertRaises(SystemExit):
                    locate.radical_env()

    def test_api_version_mismatch_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_rad = Path(tmp) / "radical"
            (fake_rad / "tools" / "recovered").mkdir(parents=True)
            (fake_rad / "tools" / "recovered" / "build.py").write_text("# stub\n", encoding="utf-8")
            (fake_rad / "tools" / "api.json").write_text(json.dumps({"pipeline": 999}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                locate.radical(needs=("pipeline",), exe=False, root=fake_rad)

    def test_sources_contains_expected_keys(self):
        info = locate.sources()
        self.assertIn("rubinite-radical", info)
        self.assertIn("radical", info)
        self.assertIn("api", info["radical"])


if __name__ == "__main__":
    unittest.main()
