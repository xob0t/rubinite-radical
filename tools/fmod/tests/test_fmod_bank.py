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

            # Volume automation replaces the target's static volume (not added on top of it).
            by_path = {e["path"]: e for e in parsed["events"] if e["path"]}
            title = by_path["event:/2D/Music/TitleMenu"]
            self.assertEqual(title["placements"][1]["volume"], 0.0)
            self.assertTrue(title["placements"][1]["automation"])
            beast = by_path["event:/2D/Music/Beast_LevelBGM"]
            self.assertEqual(beast["placements"][0]["volume"], 0.0)
            self.assertTrue(beast["placements"][0]["automation"])
            fei = by_path["event:/2D/Music/Fei_LevelBGM"]
            self.assertEqual(fei["placements"][0]["volume"], 0.0)
            master_ph1 = by_path["event:/2D/Music/Master_LevelBGM/Master_LevelBGM_PH1"]
            self.assertEqual(master_ph1["volume"], 0.0)
            self.assertEqual(master_ph1["placements"][0]["volume"], 0.0)
            # Unautomated muted nested tracks (-80 dB) are pruned during export like muted single/multi instruments.
            focus = by_path["event:/2D/SoundEvents/Ruby/Focus/FocusItem_start"]
            self.assertEqual(len(focus["placements"]), 2)
            self.assertEqual(focus["placements"][0]["volume"], 0.0)
            self.assertTrue(all(pl["volume"] > -79.5 for pl in focus["placements"]))

    def test_fmod_runtime_shim_compiles_csharp5(self):
        csc = find_csc()
        managed = self.game_dir / "Rubinite_Data" / "Managed"
        if csc is None or not (managed / "UnityEngine.CoreModule.dll").is_file():
            self.skipTest("csc.exe or Unity 6000.3 engine DLLs not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dll = tmp_path / "RubFmodTest.dll"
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
                f"/r:{managed / 'UnityEngine.Physics2DModule.dll'}",
                f"/out:{out_dll}",
                str(compat / "FmodJson.cs"),
                str(compat / "FmodNative.cs"),
                str(compat / "FmodRuntime.cs"),
                str(compat / "FmodInstance.cs"),
                str(compat / "RubFixes.cs"),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            self.assertTrue(out_dll.is_file())

            # Exercise FmodJson.Deserialize against partial JSON, trailing garbage, and real exported events.json.
            out_json = tmp_path / "events.json"
            fr.write_events_json(self.banks_dir, out_json)
            driver_cs = tmp_path / "FmodJsonTest.cs"
            driver_exe = tmp_path / "FmodJsonTest.exe"
            driver_cs.write_text(
                r"""
using System;
using System.IO;
using RubFmod;

static class FmodJsonTest
{
    static void Assert(bool cond, string msg) { if (!cond) throw new Exception("ASSERT: " + msg); }
    static int Main(string[] args)
    {
        // Partial JSON normalizes every omitted array to non-null empty arrays
        FmodData partial = FmodJson.Deserialize("{\"events\":[]}");
        Assert(partial.banks != null && partial.banks.Length == 0, "banks non-null");
        Assert(partial.events != null && partial.events.Length == 0, "events non-null");
        Assert(partial.snapshots != null && partial.snapshots.Length == 0, "snapshots non-null");
        Assert(partial.buses != null && partial.buses.Length == 0, "buses non-null");
        Assert(partial.vcas != null && partial.vcas.Length == 0, "vcas non-null");
        Assert(partial.parameters != null && partial.parameters.Length == 0, "parameters non-null");
        Assert(partial.instruments != null && partial.instruments.Length == 0, "instruments non-null");
        Assert(partial.clips != null && partial.clips.Length == 0, "clips non-null");

        // Trailing garbage rejected (including after null)
        bool threw = false;
        try { FmodJson.Deserialize("{\"events\":[]} junk"); }
        catch (FormatException) { threw = true; }
        Assert(threw, "trailing garbage must throw");
        threw = false;
        try { FmodJson.Deserialize("null junk"); }
        catch (FormatException) { threw = true; }
        Assert(threw, "trailing garbage after null must throw");

        // Partial nested event placement and instrument normalize nested arrays non-null
        FmodData nested = FmodJson.Deserialize("{\"events\":[{\"placements\":[{}],\"transitions\":[{}],\"automation\":[{}],\"markers\":[{}],\"tempos\":[{}]}],\"instruments\":[{}]}");
        Assert(nested.events[0].placements[0].parameters != null && nested.events[0].placements[0].parameters.Length == 0, "placement.parameters non-null");
        Assert(nested.events[0].placements[0].automation != null && nested.events[0].placements[0].minimum != null && nested.events[0].placements[0].maximum != null, "placement arrays non-null");
        Assert(nested.events[0].transitions[0].parameters != null && nested.events[0].transitions[0].minimum != null && nested.events[0].transitions[0].maximum != null, "transition arrays non-null");
        Assert(nested.events[0].automation[0].x != null && nested.events[0].automation[0].y != null && nested.events[0].automation[0].step != null, "automation arrays non-null");
        Assert(nested.events[0].markers[0].name != null, "marker.name non-null");
        Assert(nested.instruments[0].children != null && nested.instruments[0].children.Length == 0, "instrument.children non-null");
        Assert(nested.instruments[0].weights != null && nested.instruments[0].weights.Length == 0, "instrument.weights non-null");

        // Real Rubinite events.json round-trip
        FmodData full = FmodJson.Deserialize(File.ReadAllText(args[0]));
        Assert(full.banks.Length == 16, "banks=" + full.banks.Length);
        int named = 0;
        for (int i = 0; i < full.events.Length; i++)
            if (full.events[i].path.StartsWith("event:/", StringComparison.Ordinal)) named++;
        Assert(named == 966, "named events=" + named);
        Assert(full.snapshots.Length == 11, "snapshots=" + full.snapshots.Length);
        Assert(full.parameters.Length == 37, "parameters=" + full.parameters.Length);
        Assert(full.vcas.Length == 3, "vcas=" + full.vcas.Length);
        Assert(full.clips.Length == 1331, "clips=" + full.clips.Length);
        Assert(full.clips[0].samples > 0 && full.clips[0].rate == 48000, "clip metadata");
        Console.WriteLine("FMOD_JSON_OK");
        return 0;
    }
}
""",
                encoding="utf-8",
            )
            # Compile FmodJson.cs (self-contained pure C# 5) directly into a .NET Framework exe (zero Unity dependency).
            driver_cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{driver_exe}",
                str(compat / "FmodJson.cs"),
                str(driver_cs),
            ]
            dres = subprocess.run(driver_cmd, capture_output=True, text=True)
            self.assertEqual(dres.returncode, 0, f"FmodJsonTest csc failed:\n{dres.stdout}\n{dres.stderr}")
            drun = subprocess.run([str(driver_exe), str(out_json)], capture_output=True, text=True)
            self.assertEqual(drun.returncode, 0, f"FmodJsonTest failed:\n{drun.stdout}\n{drun.stderr}")
            self.assertIn("FMOD_JSON_OK", drun.stdout)


if __name__ == "__main__":
    unittest.main()
