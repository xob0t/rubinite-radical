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

            # All mixer and event compressors/limiters are exported (none left out).
            self.assertFalse(any("compressor" in k or "limiter" in k for k in notes))
            bus_by_path = {b["path"]: (i, b) for i, b in enumerate(parsed["buses"])}
            sc_focus_idx, sc_focus = bus_by_path["bus:/SFX/SFX_UIOnly/SFX_UI_Focus"]
            sc_skill_idx, sc_skill = bus_by_path["bus:/SFX/SFX_ExceptUI/GamePlay/SkillHit"]
            self.assertTrue(sc_focus["sidechainSender"])
            self.assertTrue(sc_skill["sidechainSender"])
            _, sfx_ex = bus_by_path["bus:/SFX/SFX_ExceptUI"]
            # Its inline SFX reverb (after the compressor, dry -4.5 dB) and its sends to the rooms' reverb returns, which
            # the room snapshots turn up (Space_Sanctuary: the send to reverb_Sanctuary from -80 to -12 dB).
            self.assertEqual(len(sfx_ex["reverbs"]), 15)
            self.assertEqual(sfx_ex["reverbs"][0], 1.0)
            self.assertAlmostEqual(sfx_ex["reverbs"][2], 950.0, places=3)
            self.assertAlmostEqual(sfx_ex["reverbs"][2 + 12], -4.5, places=3)
            sanct_idx, sanct = bus_by_path["bus:/SFX/reverb_Sanctuary"]
            self.assertAlmostEqual(sanct["reverbs"][2], 4300.0, places=3)
            sends = sfx_ex["sends"]
            send_targets = {int(sends[i + 1]): sends[i + 2] for i in range(0, len(sends), 3)}
            self.assertEqual(send_targets[sanct_idx], -80.0)
            snaps = {sn["path"]: sn for sn in parsed["snapshots"]}
            sanctuary = snaps["snapshot:/Space_Sanctuary"]
            sfx_ex_idx = bus_by_path["bus:/SFX/SFX_ExceptUI"][0]
            at = [i for i, prop in enumerate(sanctuary["properties"]) if prop == fr.SNAP_SEND + sanct_idx]
            self.assertEqual(len(at), 1)
            self.assertEqual(sanctuary["buses"][at[0]], sfx_ex_idx)
            self.assertAlmostEqual(sanctuary["values"][at[0]], -12.0, places=3)
            self.assertEqual(len(sfx_ex["dynamics"]), 1)
            self.assertEqual(sfx_ex["dynamics"][0]["kind"], 0)
            self.assertAlmostEqual(sfx_ex["dynamics"][0]["threshold"], -22.5, places=3)
            self.assertAlmostEqual(sfx_ex["dynamics"][0]["ratio"], 2.5, places=3)
            self.assertTrue(sfx_ex["dynamics"][0]["useSidechain"])
            self.assertEqual(sfx_ex["dynamics"][0]["sidechainBus"], sc_focus_idx)
            for bpath in ("bus:/SFX/SFX_ExceptUI/GamePlay/Player", "bus:/SFX/SFX_ExceptUI/GamePlay/Enemy"):
                _, b = bus_by_path[bpath]
                self.assertEqual(len(b["dynamics"]), 1)
                self.assertAlmostEqual(b["dynamics"][0]["threshold"], -9.0, places=3)
                self.assertEqual(b["dynamics"][0]["sidechainBus"], sc_skill_idx)
            slash = by_path["event:/2D/SoundEvents/Ruby/Attack/SlashHit"]
            self.assertEqual(len(slash["trackDynamics"]), 1)
            self.assertEqual(slash["trackDynamics"][0]["dynamics"][0]["kind"], 1)
            self.assertAlmostEqual(slash["trackDynamics"][0]["dynamics"][0]["ceiling"], -11.0, places=3)
            self.assertEqual([pl["trackDynamics"] for pl in slash["placements"]], [-1, -1, 0])
            # The critical strike (VitalStrike): its tracks' Gain effects are in their placements' levels, and their
            # sends go to the mixer's returns at their level relative to the placement's (the send comes before the
            # Gain: a track at +10 dB with Gain -3.5 dB plays at +6.5 dB and sends at +3.5 dB above that).
            vital = by_path["event:/2D/SoundEvents/Ruby/Attack/VitalStrike"]
            self.assertEqual(vital["sends"], [])
            vital_sends = {}
            for pl in vital["placements"]:
                td = vital["trackDynamics"][pl["trackDynamics"]] if pl["trackDynamics"] >= 0 else {"sends": []}
                for k in range(0, len(td["sends"]), 2):
                    vital_sends[parsed["buses"][int(td["sends"][k])]["path"].rsplit("/", 1)[1]] = (
                        pl["volume"], td["sends"][k + 1])
            self.assertEqual(vital_sends, {
                "reverb_VitalStrike_Audio1Return": (6.5, 3.5),
                "reverb_VitalStrike_Audio2Return": (2.5, 3.0),
                "reverb_VitalStrike_Audio4Return": (-8.5, -5.5),
                "reverb_VitalStrike_Audio5Return": (-9.5, 6.5),
                "reverb_VitalStrike_Audio8Return": (-7.5, 3.0),
            })
            a1 = bus_by_path["bus:/SFX/SFX_ExceptUI/GamePlay/SkillHit/reverb_VitalStrike_Audio1Return"][1]
            self.assertEqual(a1["parent"], sc_skill_idx)
            self.assertAlmostEqual(a1["reverbs"][2], 4500.0, places=3)
            # Every event send is exported, none left out.
            self.assertEqual([k for k in notes if "send" in k], ["event send to the event's own return track left out"])
            self.assertFalse(any("fader" in k for k in notes))
            pb_bypass = by_path["event:/2D/SoundEvents/Enemy/PlagueBird/PlagueBird_Item_PustuleBomb"]
            self.assertTrue(pb_bypass["dynamics"][0]["bypass"])
            pb_active = by_path["event:/2D/SoundEvents/Enemy/PlagueBird/PlagueBird_Item_PustuleBomb_1"]
            self.assertFalse(pb_active["dynamics"][0]["bypass"])

    def test_muted_nested_pruning_preserves_recursive_snapshots(self):
        def g(n):
            return n.to_bytes(16, "little")

        bank = fb.Bank("Synthetic", g(1), [], 15)
        # Buses: root mixer bus, parent event master/input + 3 muted tracks (-80 dB)
        root_bus = g(10)
        p_in, p_master = g(11), g(12)
        t_plain, t_direct_snap, t_nested_snap = g(13), g(14), g(15)
        for bg, kind, parent, vol in (
            (root_bus, "MBSB", fb.ZERO, 0.0),
            (p_in, "IBSB", root_bus, 0.0),
            (p_master, "GBSB", p_in, 0.0),
            (t_plain, "GBSB", p_master, -80.0),
            (t_direct_snap, "GBSB", p_master, -80.0),
            (t_nested_snap, "GBSB", p_master, -80.0),
        ):
            bank.buses[bg] = fb.Bus(bg, kind, parent, 2, [], 0, vol, 0.0, [], 0)

        snap_guid = g(20)
        bank.snapshots[snap_guid] = fb.Snapshot(snap_guid, 1, [], 100.0, b"")

        # Snapshot event
        ev_snap = g(30)
        bank.events[ev_snap] = fb.Event(ev_snap, snap_guid, fb.ZERO, fb.ZERO, fb.ZERO, 0, [], 0, 0.0, [], [], 0.0, 0.0, {})
        # Plain nested event (no snapshots)
        ev_plain = g(31)
        tl_plain = g(41)
        bank.timelines[tl_plain] = fb.Timeline(tl_plain, [], [], [], [], [], [])
        bank.events[ev_plain] = fb.Event(ev_plain, fb.ZERO, tl_plain, fb.ZERO, fb.ZERO, 0, [], 0, 0.0, [], [], 0.0, 0.0, {})
        # Mid nested event that contains a snapshot instrument
        ev_mid = g(32)
        tl_mid = g(42)
        inst_mid_snap = g(52)
        bank.instruments[inst_mid_snap] = fb.Instrument(
            inst_mid_snap, "event", ev_mid, 0.0, 0.0, 0, 100.0, (0.0, 0.0), 0, fb.ZERO, 2, 0, 0.0, fb.Condition([]), {},
            event=ev_snap,
        )
        bank.timelines[tl_mid] = fb.Timeline(tl_mid, [fb.Placement(inst_mid_snap, 0, 48000, False)], [], [], [], [], [])
        bank.events[ev_mid] = fb.Event(ev_mid, fb.ZERO, tl_mid, fb.ZERO, fb.ZERO, 0, [], 0, 0.0, [], [], 0.0, 0.0, {})

        # Parent event placing all three on muted (-80 dB) tracks
        ev_parent = g(33)
        tl_parent = g(43)
        i_plain, i_direct, i_nested = g(61), g(62), g(63)
        for ig, tbus, target_ev in (
            (i_plain, t_plain, ev_plain),
            (i_direct, t_direct_snap, ev_snap),
            (i_nested, t_nested_snap, ev_mid),
        ):
            bank.instruments[ig] = fb.Instrument(
                ig, "event", ev_parent, 0.0, 0.0, 0, 100.0, (0.0, 0.0), 0, tbus, 2, 0, 0.0, fb.Condition([]), {},
                event=target_ev,
            )
        bank.timelines[tl_parent] = fb.Timeline(
            tl_parent,
            [
                fb.Placement(i_plain, 0, 48000, False),
                fb.Placement(i_direct, 0, 48000, False),
                fb.Placement(i_nested, 0, 48000, False),
            ],
            [], [], [], [], [],
        )
        bank.events[ev_parent] = fb.Event(
            ev_parent, fb.ZERO, tl_parent, p_in, p_master, 0, [], 0, 0.0,
            [t_plain, t_direct_snap, t_nested_snap], [], 0.0, 0.0, {},
        )
        bank.strings = {
            root_bus: "bus:/",
            ev_snap: "snapshot:/TestSnap",
            ev_parent: "event:/TestParent",
        }
        proj = fb.Project([bank], bank.strings, {k: getattr(bank, k) for k in fb.KINDS})
        data = fr.Builder(proj).build()
        parent = next(e for e in data["events"] if e["path"] == "event:/TestParent")
        # Plain muted nested event is pruned; direct snapshot and recursive-snapshot nested event are kept.
        self.assertEqual(len(parent["placements"]), 2)
        kinds = sorted(data["instruments"][pl["instrument"]]["kind"] for pl in parent["placements"])
        self.assertEqual(kinds, [3, 4])

    def test_resume_during_or_after_fade(self):
        csc = find_csc()
        managed = self.game_dir / "Rubinite_Data" / "Managed"
        refs = ["netstandard.dll", "UnityEngine.CoreModule.dll", "UnityEngine.AudioModule.dll"]
        if csc is None or not all((managed / name).is_file() for name in refs):
            self.skipTest("csc.exe or Unity engine DLLs not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "ResumeFade.exe"
            # Use the desktop CLR, with inlining disabled so it never imports unused engine icalls.
            cmd = [str(csc), "/nologo", "/langversion:5", "/unsafe+", "/debug+", "/optimize-", f"/out:{exe}"]
            for name in refs:
                shutil.copyfile(managed / name, exe.parent / name)
                cmd.append(f"/r:{exe.parent / name}")
            cmd.extend(str(compat / f"Fmod{name}.cs") for name in ("Json", "Runtime", "Native", "Instance"))
            cmd.append(str(Path(__file__).with_name("ResumeFade.cs")))
            for args in (cmd, [str(exe)]):
                result = subprocess.run(args, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_voice_theft_virtualization_and_revival(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "VoiceRevive.exe"
            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/unsafe+",
                "/debug+",
                "/optimize-",
                "/warnaserror+",
                f"/out:{exe}",
            ]
            cmd.extend(str(compat / f"Fmod{name}.cs") for name in ("Json", "Runtime", "Native", "Instance"))
            cmd.append(str(Path(__file__).with_name("VoiceRevive.cs")))
            for args in (cmd, [str(exe)]):
                result = subprocess.run(args, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("VOICE_REVIVE_OK", result.stdout)

    def test_timeline_fmod_root_speed_pause_and_resume(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "TimelineFmodPause.exe"
            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/debug+",
                "/optimize-",
                "/warnaserror+",
                f"/out:{exe}",
                str(compat / "TimelineFmod.cs"),
                str(Path(__file__).with_name("TimelineFmodPause.cs")),
            ]
            for args in (cmd, [str(exe)]):
                result = subprocess.run(args, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("TIMELINE_FMOD_PAUSE_OK", result.stdout)

    def test_fmod_runtime_shim_compiles_csharp5(self):
        csc = find_csc()
        managed = self.game_dir / "Rubinite_Data" / "Managed"
        if csc is None or not (managed / "UnityEngine.CoreModule.dll").is_file():
            self.skipTest("csc.exe or Unity 6000.3 engine DLLs not present")

        compat = REPO / "recovered" / "compat"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub_cs = tmp_path / "HotCutsStub.cs"
            stub_cs.write_text("namespace RubCompat { public static class VitaHotScriptCuts { public static bool s_Fmod; } }\n", encoding="utf-8")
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
                f"/r:{managed / 'UnityEngine.PhysicsModule.dll'}",
                f"/r:{managed / 'UnityEngine.Physics2DModule.dll'}",
                f"/r:{managed / 'UnityEngine.DirectorModule.dll'}",
                f"/r:{managed / 'UnityEngine.UI.dll'}",
                f"/r:{managed / 'Unity.Timeline.dll'}",
                f"/r:{managed / 'FMODUnity.dll'}",
                f"/r:{managed / 'Assembly-CSharp.dll'}",
                f"/out:{out_dll}",
                str(compat / "FmodJson.cs"),
                str(compat / "FmodNative.cs"),
                str(compat / "FmodRuntime.cs"),
                str(compat / "FmodInstance.cs"),
                str(compat / "TimelineFmod.cs"),
                str(compat / "RubFixes.cs"),
                str(stub_cs),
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
        int busDyn = 0, scSenders = 0, evDyn = 0, trDyn = 0;
        for (int i = 0; i < full.buses.Length; i++)
        {
            if (full.buses[i].dynamics != null) busDyn += full.buses[i].dynamics.Length;
            if (full.buses[i].sidechainSender) scSenders++;
        }
        for (int i = 0; i < full.events.Length; i++)
        {
            if (full.events[i].dynamics != null) evDyn += full.events[i].dynamics.Length;
            if (full.events[i].trackDynamics != null)
                for (int j = 0; j < full.events[i].trackDynamics.Length; j++)
                    trDyn += full.events[i].trackDynamics[j].dynamics.Length;
        }
        Assert(busDyn == 4, "busDyn=" + busDyn);
        Assert(scSenders == 2, "scSenders=" + scSenders);
        Assert(evDyn == 11, "evDyn=" + evDyn);
        Assert(trDyn == 5, "trDyn=" + trDyn);  // GP_Puppet_Attack_Bow's limited track plays nothing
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
