"""Tests for tools/fmod/fmod_bank.py, tools/fmod/fmod_rules.py, and recovered/compat/Fmod*.cs."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools" / "fmod"))
import fmod_bank as fb  # noqa: E402
import fmod_rules as fr  # noqa: E402
import locate  # noqa: E402

CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

EXPECTED_CRCS = {0xC4C30A29, 0x355295CA, 0x20591E7A, 0xD6E0BBD4}


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


class FmodBankExporterTest(unittest.TestCase):
    def setUp(self):
        self.game_dir = locate.default_game()
        self.banks_dir = self.game_dir / "Rubinite_Data" / "StreamingAssets"

    def test_parse_real_banks_and_emit_events_json_only(self):
        if not (self.banks_dir / "Master.bank").is_file():
            self.skipTest(f"Steam Rubinite StreamingAssets not present at {self.banks_dir}")

        project = fb.Project.from_folder(self.banks_dir)
        self.assertEqual(len(project.banks), 16)
        self.assertEqual(project.total_subsounds(), 1638)

        crcs = project.vorbis_setup_crcs()
        self.assertEqual(len(crcs), 4)
        self.assertEqual(set(crcs.keys()), EXPECTED_CRCS)

        # Every bank's FSB5 must use Codec 15 (FMOD Vorbis) at 48 kHz
        for bank in project.banks:
            if bank.subsounds:
                self.assertEqual(bank.codec, 15, f"{bank.name} codec {bank.codec} != 15")
            for sub in bank.subsounds:
                self.assertEqual(sub.rate, 48000, f"{bank.name}#{sub.index} rate {sub.rate} != 48000")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            out_json = out_dir / "events.json"
            data, notes, _ = fr.write_events_json(self.banks_dir, out_json)

            self.assertTrue(out_json.is_file())
            # Zero WAV extraction — only events.json was written.
            self.assertEqual([p.name for p in out_dir.iterdir()], ["events.json"])

            parsed = json.loads(out_json.read_text(encoding="utf-8"))
            named_events = [e for e in parsed["events"] if e["path"].startswith("event:/")]
            self.assertEqual(len(parsed["banks"]), 16)
            self.assertEqual(len(named_events), 966)
            self.assertEqual(len(parsed["snapshots"]), 11)
            self.assertEqual(len(parsed["parameters"]), 37)
            self.assertEqual(len(parsed["vcas"]), 3)
            self.assertEqual(len(parsed["clips"]), 1331)

            # Verify every clip maps directly to a valid (bankFile, subsound, samples, rate, channels, stream)
            bank_subcounts = {b.name: len(b.subsounds) for b in project.banks}
            for clip in parsed["clips"]:
                self.assertEqual(clip["bankFile"], clip["bank"] + ".bank")
                self.assertIn(clip["bank"], bank_subcounts)
                self.assertGreaterEqual(clip["subsound"], 0)
                self.assertLess(clip["subsound"], bank_subcounts[clip["bank"]])
                self.assertGreater(clip["samples"], 0)
                self.assertEqual(clip["rate"], 48000)
                self.assertIn(clip["channels"], (1, 2))
                self.assertIsInstance(clip["stream"], bool)

    def test_fmod_runtime_shim_compiles_csharp5(self):
        csc = find_csc()
        managed = self.game_dir / "Rubinite_Data" / "Managed"
        if csc is None or not (managed / "UnityEngine.CoreModule.dll").is_file():
            self.skipTest("csc.exe or Unity 6000.3 engine DLLs not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            out_dll = Path(tmp) / "RubFmodTest.dll"
            cmd = [
                str(csc),
                "/nologo",
                "/nostdlib+",
                "/noconfig",
                "/target:library",
                "/langversion:5",
                "/unsafe+",
                "/optimize+",
                "/warnaserror+",
                f"/r:{managed / 'mscorlib.dll'}",
                f"/r:{managed / 'netstandard.dll'}",
                f"/r:{managed / 'System.dll'}",
                f"/r:{managed / 'System.Core.dll'}",
                f"/r:{managed / 'UnityEngine.CoreModule.dll'}",
                f"/r:{managed / 'UnityEngine.AudioModule.dll'}",
                f"/r:{managed / 'UnityEngine.JSONSerializeModule.dll'}",
                f"/r:{managed / 'UnityEngine.Physics2DModule.dll'}",
                f"/out:{out_dll}",
                str(compat / "FmodNative.cs"),
                str(compat / "FmodRuntime.cs"),
                str(compat / "FmodInstance.cs"),
                str(compat / "RubFixes.cs"),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            self.assertTrue(out_dll.is_file())


if __name__ == "__main__":
    unittest.main()
