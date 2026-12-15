"""Tests for Rubinite's PS Vita native trophy support (`RUBI00001_00`).

Covers:
  - `trophies.lock` <-> `recovered/compat/RubTrophies.cs` 1:1 exact parity (zero drift).
  - `fit_grades` budget invariants, rarity monotonicity, and determinism.
  - Steam SSR parser + mocked HTTP fetch + offline fallback.
  - `TROPHY.TRP` packing, unpacking, dump, verification, and `meta` <-> web-builder round-trip.
  - `Platform.cs` IL rewrites on `AchievementManager` & `TitleMenu` (verifying trophies fire even when
    `SteamManager.Initialized == false`, and save-load / TitleMenu catch-up sync hooks are wired).
  - `recovered/build.py` wrapper (`want_trophies`, `--no-trophies`, `--vita-trophy`, `--export-trophies`).
"""

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools"))

import locate  # noqa: E402

locate.radical_tools("web-builder", exe=False, needs=("web_builder",))
import rubinite_trophies  # noqa: E402
import trp  # noqa: E402

_build_spec = importlib.util.spec_from_file_location("rubinite_build_trp_test", REPO / "recovered" / "build.py")
build_wrapper = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(build_wrapper)

CSC_PATHS = (
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
)


def _make_png(size, color):
    im = Image.new("RGBA", size, color)
    ImageDraw.Draw(im).rectangle([4, 4, size[0] - 5, size[1] - 5], outline=(240, 220, 230, 255), width=2)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpg(size, color):
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).ellipse([8, 8, size[0] - 9, size[1] - 9], fill=(220, 45, 90))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class _FakeResp:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LockAndCSharpParityTest(unittest.TestCase):
    def test_trophies_lock_and_rub_trophies_cs_exact_parity(self):
        lock_rows = rubinite_trophies.load_lock()
        self.assertEqual(len(lock_rows), 38)
        lock_map = {api_name: tid for tid, api_name in lock_rows}
        self.assertNotIn("Achievement_30", lock_map)
        self.assertEqual(sorted(lock_map.values()), list(range(1, 39)))

        cs_text = (REPO / "recovered" / "compat" / "RubTrophies.cs").read_text(encoding="utf-8")
        cases = re.findall(r'case\s+"([^"]+)":\s*return\s+(\d+)\s*;', cs_text)
        self.assertEqual(len(cases), len(lock_rows), "RubTrophies.cs case count differs from trophies.lock")
        cs_map = {k: int(v) for k, v in cases}
        self.assertEqual(cs_map, lock_map, "RubTrophies.cs mapping drifted from trophies.lock")

    def test_load_lock_rejects_gaps_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.lock"
            p.write_text("1\tAchievement_01\n3\tAchievement_03\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                rubinite_trophies.load_lock(p)

            p.write_text("1\tAchievement_01\n2\tAchievement_01\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                rubinite_trophies.load_lock(p)

            p.write_text("0\tPlatinum\n1\tAchievement_01\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                rubinite_trophies.load_lock(p)


class FitGradesTest(unittest.TestCase):
    def test_large_policy_budget_monotonicity_and_determinism(self):
        items = [{"id": i, "percent": 15.0 + i * 2.1} for i in range(1, 39)]
        g1 = rubinite_trophies.fit_grades(items, policy="large")
        g2 = rubinite_trophies.fit_grades(list(reversed(items)), policy="large")
        self.assertEqual(g1, g2)

        pts = sum(rubinite_trophies.TROPHY_POINTS[g] for g in g1.values())
        self.assertGreaterEqual(pts, 950)
        self.assertLessEqual(pts, 1050)

        # Rarer achievements (lower id here) must never have a lower grade than more common ones.
        rank = {"G": 3, "S": 2, "B": 1}
        for i in range(1, 38):
            self.assertGreaterEqual(rank[g1[i]], rank[g1[i + 1]])

    def test_offline_none_percentages_still_fit_budget_deterministically(self):
        items = [{"id": i, "percent": None} for i in range(1, 39)]
        g1 = rubinite_trophies.fit_grades(items, policy="large")
        g2 = rubinite_trophies.fit_grades(items, policy="large")
        self.assertEqual(g1, g2)
        pts = sum(rubinite_trophies.TROPHY_POINTS[g] for g in g1.values())
        self.assertTrue(950 <= pts <= 1050, pts)

    def test_small_policy_and_impossible_counts(self):
        items = [{"id": i, "percent": float(i * 5)} for i in range(1, 16)]
        grades = rubinite_trophies.fit_grades(items, policy="small")
        pts = sum(rubinite_trophies.TROPHY_POINTS[g] for g in grades.values())
        self.assertTrue(285 <= pts <= 315, pts)

        with self.assertRaises(ValueError):
            rubinite_trophies.fit_grades([{"id": i, "percent": 50.0} for i in range(1, 5)], policy="large")


class PackVerifyAndFetchTest(unittest.TestCase):
    def _mock_steam_cache(self, cache_dir: Path, lock_rows):
        icons_dir = cache_dir / "icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        achs = {}
        for tid, api_name in lock_rows:
            icon_file = f"{api_name}.jpg"
            (icons_dir / icon_file).write_bytes(_make_jpg((256, 256), (40 + tid * 4, 30, 80)))
            achs[api_name] = {
                "api_name": api_name,
                "name": f"Title {tid}",
                "detail": " " if tid % 3 == 0 else f"Description for trophy {tid}.",
                "hidden": (tid % 5 == 0),
                "percent": round(18.0 + tid * 2.0, 2),
                "icon_achieved": f"hash{tid:02d}.jpg",
                "icon_file": icon_file,
            }
        doc = {"format": 1, "steam_app_id": rubinite_trophies.STEAM_APP_ID, "achievements": achs}
        (cache_dir / "steam_achievements.json").write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def test_offline_build_without_cache_uses_placeholders_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            trp_path = rubinite_trophies.build_trophies(
                out_dir=out_dir,
                store_dir=Path(tmp) / "missing-store",
                offline=True,
                log=None,
            )
            self.assertTrue(trp_path.is_file())
            self.assertTrue((out_dir / "trophies.tsv").is_file())

            info = rubinite_trophies.verify_trp_file(trp_path, use_pubcmd=False, log=None)
            self.assertEqual(info["comm_id"], "RUBI00001_00")
            self.assertEqual(info["trophies"], 39)
            self.assertTrue(950 <= info["points"] <= 1050)
            self.assertEqual(info["entries"], 42)

            dump_dir = Path(tmp) / "dump"
            entries = rubinite_trophies.dump_trp_file(trp_path, extract_dir=dump_dir, log=None)
            self.assertIn("TROPCONF.SFM", entries)
            self.assertIn("TROP.SFM", entries)
            self.assertIn("ICON0.PNG", entries)
            self.assertIn("TROP038.PNG", entries)
            self.assertTrue((dump_dir / "TROP000.PNG").is_file())

    def test_mocked_cache_build_is_deterministic_and_non_blank_details(self):
        lock_rows = rubinite_trophies.load_lock()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            self._mock_steam_cache(cache, lock_rows)
            store = root / "store"
            store.mkdir()
            cap_bytes = _make_jpg((616, 353), (35, 18, 42))
            (store / "capsule.jpg").write_bytes(cap_bytes)
            import hashlib
            syn_la = root / "livearea.json"
            syn_la.write_text(
                json.dumps({"sources": {"capsule.jpg": ["capsule_616x353.jpg", hashlib.sha256(cap_bytes).hexdigest()]}}),
                encoding="utf-8",
            )

            with mock.patch.object(rubinite_trophies, "DEFAULT_LIVEAREA_CFG", syn_la):
                p1 = rubinite_trophies.build_trophies(
                    out_dir=root / "b1", cache_dir=cache, store_dir=store, offline=True, log=None
                )
                p2 = rubinite_trophies.build_trophies(
                    out_dir=root / "b2", cache_dir=cache, store_dir=store, offline=True, log=None
                )
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

            entries = trp.verify_trp_comm_id(p1.read_bytes(), "RUBI00001_00")
            trop_root = ET.fromstring(entries["TROP.SFM"])
            for node in trop_root.findall("trophy"):
                detail = (node.findtext("detail") or "").strip()
                self.assertTrue(detail, f"trophy {node.attrib['id']} has blank <detail>")

            # Export meta + trophy_icons.zip and rebuild through the Pyodide web-base path.
            web_base = root / "web_base"
            (web_base / "store").mkdir(parents=True)
            (web_base / "store" / "capsule.jpg").write_bytes((store / "capsule.jpg").read_bytes())
            rubinite_trophies.export_meta(
                web_base / "trophies.json",
                icons_zip_path=web_base / "trophy_icons.zip",
                cache_dir=cache,
                offline=True,
                log=None,
            )
            web_trp = rubinite_trophies.build_trp_from_web_base(web_base, log=None)
            self.assertEqual(web_trp, p1.read_bytes())

    def test_fetch_steam_cache_parses_ssr_and_downloads_icons(self):
        ssr_query = {
            "queries": [
                {
                    "queryKey": ["achievements", 1845250, "schema_v2"],
                    "state": {
                        "data": {
                            "groups": [
                                {
                                    "achievements": [
                                        {
                                            "internal_key": 256,
                                            "api_name": "Achievement_01",
                                            "name": "Sample Trophy One",
                                            "description": " ",
                                            "hidden": False,
                                            "icon_achieved": "aaa.jpg",
                                        },
                                        {
                                            "internal_key": 257,
                                            "api_name": "Achievement_02",
                                            "name": "Sample Trophy Two",
                                            "description": "Win",
                                            "hidden": True,
                                            "icon_achieved": "bbb.jpg",
                                        },
                                    ]
                                }
                            ]
                        }
                    },
                },
                {
                    "queryKey": ["achievements", 1845250, "globalpercentages"],
                    "state": {"data": {"percentages": {"256": 88.5, "257": 42.1}}},
                },
            ]
        }
        ssr_doc = {"renderContext": {"queryData": json.dumps(ssr_query)}}
        html = f'<html><script id="valve-ssr-data">{json.dumps(ssr_doc)}</script></html>'.encode("utf-8")
        pct_api = json.dumps({
            "achievementpercentages": {
                "achievements": [
                    {"name": "Achievement_01", "percent": 89.7},
                    {"name": "Achievement_02", "percent": 41.0},
                ]
            }
        }).encode("utf-8")
        icon_bytes = _make_jpg((256, 256), (90, 20, 40))

        def opener(req, timeout=20):
            url = req.full_url
            if "steamcommunity.com/stats/" in url:
                return _FakeResp(html)
            if "GetGlobalAchievementPercentagesForApp" in url:
                return _FakeResp(pct_api)
            if url.endswith(("/aaa.jpg", "/bbb.jpg")):
                return _FakeResp(icon_bytes)
            raise AssertionError(f"unexpected URL {url}")

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            res = rubinite_trophies.fetch_steam_cache(cache, log=None, opener=opener)
            self.assertEqual(set(res["achievements"]), {"Achievement_01", "Achievement_02"})
            self.assertEqual(res["achievements"]["Achievement_01"]["percent"], 89.7)
            self.assertTrue(res["achievements"]["Achievement_02"]["hidden"])
            self.assertTrue((cache / "icons" / "Achievement_01.jpg").is_file())
            self.assertTrue((cache / "icons" / "Achievement_02.jpg").is_file())


class BuildWrapperTrophiesTest(unittest.TestCase):
    def test_want_trophies_conditions(self):
        self.assertTrue(build_wrapper.want_trophies(["--arch", "armv7"]))
        self.assertTrue(build_wrapper.want_trophies(["--arch=armv7", "vpk"]))
        self.assertTrue(build_wrapper.want_trophies(["--arch", "armv7", "package", "vpk"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "link"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "package"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "--no-trophies"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "--no-trophies", "vpk"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "--vita-trophy", "RUBI00001_00=x.trp", "vpk"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "armv7", "--vita-trophy=RUBI00001_00=x.trp", "vpk"]))
        self.assertFalse(build_wrapper.want_trophies(["--arch", "x64"]))
        self.assertFalse(build_wrapper.want_trophies(["--", "--arch", "armv7"]))

    def test_main_generates_and_forwards_trophy_flag(self):
        calls = []
        fake_trp = build_wrapper.TROPHIES_DIR / "TROPHY.TRP"
        sys.path.insert(0, str(REPO / "tools" / "scene_cuts"))
        import cuts as scene_cuts  # noqa: E402

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(build_wrapper.locate, "WORK", Path(td)), \
                mock.patch.object(build_wrapper.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(build_wrapper.locate, "port", return_value=None), \
                mock.patch.object(build_wrapper.locate, "sources", return_value={}), \
                mock.patch.object(build_wrapper, "export_livearea", return_value=build_wrapper.LIVEAREA_DIR), \
                mock.patch.object(build_wrapper, "export_trophies", return_value=fake_trp) as exp_trp, \
                mock.patch.object(build_wrapper, "export_fmod_events", return_value=None), \
                mock.patch.object(build_wrapper, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                mock.patch.object(build_wrapper, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                mock.patch.object(build_wrapper.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build_wrapper.main(["--arch", "armv7", "--no-livearea", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "port_helpers", "vita_target", "web_builder"), exe=False)
        exp_trp.assert_called_once_with(Path("C:/rad"))
        cmd = calls[0]
        self.assertIn("--vita-trophy", cmd)
        self.assertEqual(cmd[cmd.index("--vita-trophy") + 1], f"RUBI00001_00={fake_trp}")
        self.assertNotIn("--no-trophies", cmd)

    def test_export_trophies_combined_with_vpk_exports_once(self):
        calls = []
        fake_trp = build_wrapper.TROPHIES_DIR / "TROPHY.TRP"
        sys.path.insert(0, str(REPO / "tools" / "scene_cuts"))
        import cuts as scene_cuts  # noqa: E402

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(build_wrapper.locate, "WORK", Path(td)), \
                mock.patch.object(build_wrapper.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(build_wrapper.locate, "port", return_value=None), \
                mock.patch.object(build_wrapper.locate, "sources", return_value={}), \
                mock.patch.object(build_wrapper, "export_livearea", return_value=build_wrapper.LIVEAREA_DIR), \
                mock.patch.object(build_wrapper, "export_trophies", return_value=fake_trp) as exp_trp, \
                mock.patch.object(build_wrapper, "export_fmod_events", return_value=None), \
                mock.patch.object(build_wrapper, "export_sprite_skins", return_value={"sprites": 0, "bytes": 0}), \
                mock.patch.object(build_wrapper, "export_video_stills",
                                  return_value={"clips": 0, "stills": 0, "bytes": 0, "problems": []}), \
                mock.patch.object(scene_cuts, "export", return_value={"files": []}), \
                mock.patch.object(build_wrapper.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build_wrapper.main(["--export-trophies", "--arch", "armv7", "--no-livearea", "vpk"])
        self.assertEqual(e.exception.code, 0)
        exp_trp.assert_called_once()
        self.assertEqual(calls[0].count("--vita-trophy"), 1)

    def test_tropconf_identical_between_cached_and_offline_and_strict_verify(self):
        lock_specs = rubinite_trophies.load_lock_specs(REPO / "trophies.lock")
        fake_cache = {
            "achievements": {
                row["api_name"]: {
                    "name": f"Cached Title {row['id']}",
                    "detail": f"Cached Detail {row['id']}",
                    "hidden": not bool(row["hidden"]),
                    "percent": float(100 - row["id"]),
                    "icon_file": "",
                }
                for row in lock_specs
            }
        }
        meta_cached = rubinite_trophies.build_meta_dict(lock_specs, fake_cache)
        meta_offline = rubinite_trophies.build_meta_dict(lock_specs, None)
        trp_cached, _ = rubinite_trophies.build_trp_from_meta(meta_cached, {}, log=None)
        trp_offline, _ = rubinite_trophies.build_trp_from_meta(meta_offline, {}, log=None)
        trp_mod = rubinite_trophies._load_radical_trp()
        self.assertEqual(
            trp_mod.unpack_trp(trp_cached)["TROPCONF.SFM"],
            trp_mod.unpack_trp(trp_offline)["TROPCONF.SFM"],
        )

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            # Tampered cached store image must be rejected against livearea.json SHA-256 pin.
            bad_store = tdp / "store"
            bad_store.mkdir()
            (bad_store / "capsule.jpg").write_bytes(
                rubinite_trophies._encode_rgba_png(rubinite_trophies.Image.new("RGBA", (64, 64), (1, 2, 3, 255)))
            )
            loaded = rubinite_trophies._load_store_sources_local(bad_store, offline=True, log=None)
            self.assertNotIn("capsule.jpg", loaded)

            # Duplicate ID in TROP.SFM must fail verify_trp_file.
            entries = trp_mod.unpack_trp(trp_offline)
            bad_trop = dict(entries)
            bad_trop["TROP.SFM"] = bad_trop["TROP.SFM"].replace(b'id="002"', b'id="001"', 1)
            p_bad = tdp / "dup_id.trp"
            p_bad.write_bytes(trp_mod.pack_trp(list(bad_trop.items())))
            with self.assertRaises(trp_mod.TrpError):
                rubinite_trophies.verify_trp_file(p_bad, use_pubcmd=False, log=None)

            # [Fatal] or abnormal exit code from psp2pubcmd must fail even when unsigned notice is present.
            p_ok = tdp / "ok.trp"
            p_ok.write_bytes(trp_offline)
            fake_pub = tdp / "psp2pubcmd.exe"
            fake_pub.write_bytes(b"")
            for rc, out in (
                (1, "[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n[Fatal]\tCannot parse trophy definitions\n"),
                (-1, "[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n"),
            ):
                with mock.patch.object(rubinite_trophies, "find_psp2pubcmd", return_value=fake_pub), \
                        mock.patch.object(rubinite_trophies.subprocess, "run", return_value=mock.Mock(returncode=rc, stdout=out, stderr="")):
                    with self.assertRaises(RuntimeError):
                        rubinite_trophies.verify_trp_file(p_ok, use_pubcmd=True, log=None)


TROPHY_PASS_DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class TrophyPassDriver
{
    static int Main(string[] args)
    {
        string managed = args[0];
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(managed);
        var mod = ModuleDefinition.ReadModule(System.IO.Path.Combine(managed, "Assembly-CSharp.dll"), new ReaderParameters {
            AssemblyResolver = resolver,
            ReadingMode = ReadingMode.Immediate,
            InMemory = true,
        });

        var log = new List<string>();
        var errors = new List<string>();
        Platform.Run(mod, log, errors);
        if (errors.Count > 0)
            throw new Exception("Platform.Run errors: " + string.Join("; ", errors));

        // 1. SteamManager.get_Initialized() is stubbed to false.
        var sm = mod.GetType("SteamManager");
        var getInit = sm.Methods.Single(m => m.Name == "get_Initialized");
        if (getInit.Body.Instructions.Count != 2 || getInit.Body.Instructions[0].OpCode != OpCodes.Ldc_I4_0)
            throw new Exception("SteamManager.get_Initialized must be stubbed to false");

        // 2. AchievementManager.UnlockAchievement bypasses SteamManager.get_Initialized (no call remains!)
        //    and calls RubCompat.RubTrophies::Unlock(string) unconditionally after TestSteamAchievement (stubbed false).
        var am = mod.GetType("AchievementManager");
        var unlock = am.Methods.Single(m => m.Name == "UnlockAchievement");
        bool hasSteamInit = unlock.Body.Instructions.Any(i =>
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.Name == "SteamManager" &&
            ((MethodReference)i.Operand).Name == "get_Initialized");
        if (hasSteamInit)
            throw new Exception("UnlockAchievement still calls SteamManager.get_Initialized() — trophies would never fire!");

        bool unlockHasAvail = unlock.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).FullName == "System.Boolean RubCompat.RubTrophies::Available()");
        if (!unlockHasAvail)
            throw new Exception("UnlockAchievement must gate on RubCompat.RubTrophies::Available()");

        bool hasRubUnlock = unlock.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).FullName == "System.Boolean RubCompat.RubTrophies::Unlock(System.String)");
        if (!hasRubUnlock)
            throw new Exception("UnlockAchievement missing call to RubCompat.RubTrophies::Unlock(System.String)");

        // 3. AchievementManager.RegisterAllAchievements calls RubTrophies.SyncAchievement(AchievementData).
        var regAll = am.Methods.Single(m => m.Name == "RegisterAllAchievements");
        bool hasSync = regAll.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).FullName == "System.Void RubCompat.RubTrophies::SyncAchievement(AchievementData)");
        if (!hasSync)
            throw new Exception("RegisterAllAchievements missing call to RubCompat.RubTrophies::SyncAchievement(AchievementData)");

        // 4. TitleMenu.ReissueSteamAchievementsAcrossAllSaves calls RubTrophies.Available() instead of SteamManager.get_Initialized().
        var tm = mod.GetType("TitleMenu");
        var reissue = tm.Methods.Single(m => m.Name == "ReissueSteamAchievementsAcrossAllSaves");
        bool reissueHasSteamInit = reissue.Body.Instructions.Any(i =>
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.Name == "SteamManager" &&
            ((MethodReference)i.Operand).Name == "get_Initialized");
        if (reissueHasSteamInit)
            throw new Exception("ReissueSteamAchievementsAcrossAllSaves still calls SteamManager.get_Initialized()");
        bool reissueHasAvail = reissue.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).FullName == "System.Boolean RubCompat.RubTrophies::Available()");
        if (!reissueHasAvail)
            throw new Exception("ReissueSteamAchievementsAcrossAllSaves missing call to RubCompat.RubTrophies::Available()");

        // 5. Verify RubTrophies.MapSteamId runtime mapping for all 38 IDs and unknown keys.
        string[] expectedKeys = {
            "Achievement_01","Achievement_02","Achievement_03","Achievement_04","Achievement_05",
            "Achievement_06","Achievement_07","Achievement_08","Achievement_09","Achievement_10",
            "Achievement_11","Achievement_12","Achievement_13","Achievement_14","Achievement_15",
            "Achievement_16","Achievement_17","Achievement_18","Achievement_19","Achievement_20",
            "Achievement_21","Achievement_22","Achievement_23","Achievement_24","Achievement_25",
            "Achievement_26","Achievement_27","Achievement_28","Achievement_29","Achievement_31",
            "Achievement_32","Achievement_33","Achievement_34","Achievement_35","Achievement_36",
            "Achievement_37","Achievement_38","Achievement_39"
        };
        for (int i = 0; i < expectedKeys.Length; i++)
        {
            int got = RubCompat.RubTrophies.MapSteamId(expectedKeys[i]);
            if (got != i + 1)
                throw new Exception("MapSteamId(" + expectedKeys[i] + ") = " + got + ", expected " + (i + 1));
        }
        if (RubCompat.RubTrophies.MapSteamId("Achievement_30") != -1)
            throw new Exception("Achievement_30 must map to -1");
        if (RubCompat.RubTrophies.MapSteamId(null) != -1)
            throw new Exception("null must map to -1");
        if (RubCompat.RubTrophies.MapSteamId("1") != -1)
            throw new Exception("raw numeric string must not map");
        if (RubCompat.RubTrophies.IsChallengeEligible(true, false))
            throw new Exception("Challenge save must NOT sync achievements with canUnlockInChallengeSave=false");
        if (!RubCompat.RubTrophies.IsChallengeEligible(true, true))
            throw new Exception("Challenge save must allow achievements with canUnlockInChallengeSave=true");
        if (!RubCompat.RubTrophies.IsChallengeEligible(false, false))
            throw new Exception("Normal save must allow achievements with canUnlockInChallengeSave=false");

        Console.WriteLine("TROPHY_PASS_OK");
        return 0;
    }
}
"""


def _find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


def _find_cecil():
    env = os.environ.get("MONO_CECIL")
    if env and Path(env).is_file():
        return Path(env)
    port = locate.port(required=False)
    if port is not None:
        cand = port / "tools" / "external" / "mono.cecil-0.10.0-beta6" / "Mono.Cecil.dll"
        if cand.is_file():
            return cand
    return None


class PlatformTrophyILTest(unittest.TestCase):
    def test_platform_pass_trophy_wiring_on_real_assembly(self):
        csc = _find_csc()
        cecil = _find_cecil()
        managed = locate.default_game() / "Rubinite_Data" / "Managed"
        if csc is None or cecil is None or not (managed / "Assembly-CSharp.dll").is_file():
            self.skipTest("csc.exe, Mono.Cecil.dll, or Rubinite install not available")

        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            driver = tp / "TrophyPassDriver.cs"
            exe = tp / "TrophyPassDriver.exe"
            driver.write_text(TROPHY_PASS_DRIVER_CS, encoding="utf-8")
            shutil.copy2(cecil, tp / "Mono.Cecil.dll")
            # Copy RubTrophies.cs stripped of AchievementData reference? No, reference Assembly-CSharp directly!
            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/r:{cecil}",
                f"/r:{managed / 'netstandard.dll'}",
                f"/r:{managed / 'Assembly-CSharp.dll'}",
                f"/r:{managed / 'PugTool.dll'}",
                f"/r:{managed / 'UnityEngine.CoreModule.dll'}",
                f"/out:{exe}",
                str(REPO / "recovered" / "passes" / "Platform.cs"),
                str(REPO / "recovered" / "compat" / "RubTrophies.cs"),
                str(driver),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            run = subprocess.run([str(exe), str(managed)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"TrophyPassDriver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("TROPHY_PASS_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
