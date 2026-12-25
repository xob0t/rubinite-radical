"""Tests for tools/determinism.py environment construction (RADICAL_SYSTEM_LANGUAGE pinning)."""

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("rubinite_determinism", REPO / "tools" / "determinism.py")
det = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(det)


class DeterminismEnvTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rub-det-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.route = self.tmp / "route.txt"
        self.route.write_text("frame 1 end\n", encoding="utf-8")
        self.calls = self.tmp / "calls.txt"
        self.calls.write_text('# RADICAL_TEST_CALLS_ALLOW="RubCompat.RubTrace.Install()"\n', encoding="utf-8")

    def test_defaults_to_english_and_allows_override_or_disable(self):
        env_default = det.build_env(self.route, self.calls, base_env={})
        self.assertEqual(env_default["RADICAL_SYSTEM_LANGUAGE"], "English")
        self.assertEqual(env_default["RADICAL_WINDOW"], "hidden")
        self.assertEqual(env_default["RADICAL_AUDIO"], "null")

        env_ja = det.build_env(self.route, self.calls, system_language="Japanese", base_env={})
        self.assertEqual(env_ja["RADICAL_SYSTEM_LANGUAGE"], "Japanese")

        env_none = det.build_env(
            self.route, self.calls, system_language="none", base_env={"RADICAL_SYSTEM_LANGUAGE": "Russian"}
        )
        self.assertNotIn("RADICAL_SYSTEM_LANGUAGE", env_none)

        env_flag = det.build_env(
            self.route, self.calls, no_system_language=True, base_env={"RADICAL_SYSTEM_LANGUAGE": "Russian"}
        )
        self.assertNotIn("RADICAL_SYSTEM_LANGUAGE", env_flag)


if __name__ == "__main__":
    unittest.main()
