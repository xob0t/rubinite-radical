"""Unit tests for tools/vita_whole_game_sweep.py (no PS Vita hardware required).

    python -I -m unittest discover -s tools/tests -p "test_vita_whole_game_sweep.py" -v
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import bench_phases as bp  # noqa: E402
import vita_whole_game_sweep as sweep  # noqa: E402


def _write_frames_tsv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0].keys())
    lines = ["\t".join(cols)]
    for r in rows:
        lines.append("\t".join(str(r[c]) for c in cols))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_gpu_cost_tsv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ["frame", "est_ms", "draws", "mpx_default", "top"]
    lines = ["\t".join(cols)]
    for r in rows:
        lines.append("\t".join(str(r.get(c, "")) for c in cols))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_vita_run_fixture(
    run_dir: Path,
    *,
    scene: str,
    total_frames: int = 260,
    p1_frame_ms: float = 16.68,
    p2_frame_ms: float = 16.68,
    p1_own_ms: float = 9.0,
    p2_own_ms: float = 9.0,
    p1_gpu_wait: float = 7.0,
    p2_gpu_wait: float = 7.0,
    draws: int = 120,
    buffer_writes_log: float = 140.0,
    au_out_gaps_at: tuple[int, ...] = (),
    au_start_delay_max: float = 12.0,
    fmod_steals_at: tuple[int, ...] = (),
    decode_evictions: int = 0,
    min_cdram_free: float = 34.0,
    cdram_used: float = 48.0,
    tex_spill_mib: float = 0.0,
    tex_spill_events: int = 0,
    runtime_errors: tuple[str, ...] = (),
    shader_misses: int = 0,
    include_phases: bool = True,
    result_exit: int | None = 0,
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for f in range(total_frames):
        in_p2 = f >= 140
        f_ms = p2_frame_ms if in_p2 else p1_frame_ms
        own = p2_own_ms if in_p2 else p1_own_ms
        gw = p2_gpu_wait if in_p2 else p1_gpu_wait
        w_ms = own + gw
        missed = max(0, int(round(f_ms / 16.683)) - 1)
        rows.append(
            {
                "frame": f,
                "work_ms": round(w_ms, 2),
                "frame_ms": round(f_ms, 2),
                "device_draws": draws + (30 if in_p2 else 0),
                "gpu_wait_ms": round(gw, 2),
                "disp_flips": 1,
                "disp_vblanks": 1 + missed,
                "disp_missed": missed,
                "disp_max_ms": round(f_ms, 2),
                "au_out_gaps": 1 if f in au_out_gaps_at else 0,
                "au_out_gap_ms": 18.5 if f in au_out_gaps_at else 0.0,
                "au_start_delay_ms": au_start_delay_max if f == 150 else 5.0,
                "cdram_used_mib": cdram_used,
                "lpddr_used_mib": 12.0,
                "kernel_cdram_free_mib": min_cdram_free if f == 155 else max(min_cdram_free, 30.0),
                "kernel_user_free_mib": 120.0,
                "c_heap_used_mib": 68.0,
            }
        )
    _write_frames_tsv(run_dir / "frames.tsv", rows)

    log_lines = [
        f"I host     startup ok scene={scene}",
        f"I script   RUB_BENCH_FIGHT init scene={scene} phases",
        f"I stats    frames 10-{total_frames - 1}: per frame DrawMesh 80.0 (max 150), DrawMeshNow 0.0, "
        f"device draws {draws:.1f} (max {draws + 30}), batches 12.0 of 40.0 draws, "
        f"buffer writes {buffer_writes_log:.1f} (42.5 KiB)",
        f"I audio    decoded once: 40 clips, 5.20 of 12.00 MiB held, in 100.0 ms; 0 left out, 0 failed, {decode_evictions} let go",
        f"I gxm      peak CDRAM {cdram_used:.1f} MiB, peak LPDDR 12.0 MiB (peak LPDDR tex spill {tex_spill_mib:.1f} MiB); "
        "10 vertex and 10 fragment program variants, 100 scenes, 0 draws testing what was dropped",
    ]
    if include_phases:
        log_lines.append(
            f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=phase phase=p1 of=2 "
            "range=hp360-180 state=First frames=20-130 n=110 game_s=30.0 fps=59.9 p50=16.6 p99=18.0 max=19.0"
        )
        log_lines.append(
            f"I script   RUB_PERF_SEG seg=2 scene={scene} cut=phases kind=phase phase=p2 of=2 "
            "range=hp180-0 state=Final frames=140-250 n=110 game_s=30.0 fps=40.0 p50=24.0 p99=36.0 max=42.0"
        )
        log_lines.append(f"I script   RUB_PERF_PHASES scene={scene} phases=2 segments=2 n=220 p99=35.0 god=0")
    for f in fmod_steals_at:
        log_lines.append(f"I script   RUB_FMOD_EV f={f} voice stolen from event:/SFX/Fire (t=3 0.1 < t=2 0.9)")
    for i in range(tex_spill_events):
        log_lines.append(f"I mem      LPDDR spill: Texture2D(subst) 'Tex_{i}' 1024x1024 fmt=1 512.0 KiB (origin=load, subst=1, readable=0)")
    for err in runtime_errors:
        log_lines.append(err)
    if shader_misses > 0:
        log_lines.append(f"I shacccg  {shader_misses} compiled at run time ({shader_misses} misses)")
    if result_exit is not None:
        log_lines.append(f"RESULT exit {result_exit}")

    (run_dir / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")


def _make_pc_run_fixture(run_dir: Path, *, scene: str, total_frames: int = 120, with_gpu_cost: bool = True) -> None:
    sub = run_dir / "run"
    sub.mkdir(parents=True, exist_ok=True)
    rows = []
    gpu_rows = []
    for f in range(total_frames):
        rows.append(
            {
                "frame": f,
                "work_ms": 5.5,
                "device_draws": 110,
                "au_out_gaps": 0,
                "au_start_delay_ms": 4.0,
            }
        )
        gpu_rows.append(
            {
                "frame": f,
                "est_ms": 8.2,
                "draws": 110,
                "mpx_default": 0.0,
                "top": "Sprites/Default#0 1.0ms",
            }
        )
    _write_frames_tsv(sub / "frames.tsv", rows)
    if with_gpu_cost:
        _write_gpu_cost_tsv(sub / "gpu-cost.tsv", gpu_rows)
    (sub / "radical.log").write_text(
        "\n".join(
            [
                f"I host     startup ok scene={scene}",
                f"I script   RUB_BENCH_FIGHT init scene={scene} phases",
                "I audio    decoded once: 10 clips, 1.00 of 12.00 MiB held, in 10.0 ms; 0 left out, 0 failed, 0 let go",
                "RESULT exit 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


class TestManifestAndValidation(unittest.TestCase):
    def test_manifest_covers_all_14_bosses_and_key_heavy_rooms(self):
        names = [s.scene for s in sweep.SCENE_MANIFEST]
        self.assertEqual(len(names), len(set(names)), "manifest contains duplicate scene names")

        bosses = [s.scene for s in sweep.SCENE_MANIFEST if s.category == "boss"]
        self.assertEqual(set(bosses), set(bp.FIGHTS))
        self.assertEqual(len(bosses), 14)

        for room in ("NamelessChurch", "WhiteRoom", "ChallengeArea", "MirrorRoom", "Garden", "TutorialSpecialAttackLevel"):
            self.assertIn(room, sweep.MANIFEST_BY_NAME)

        ghost = sweep.MANIFEST_BY_NAME["GhostLevel"]
        self.assertEqual(ghost.bench_phases, "70:5")
        self.assertEqual(ghost.pad_script, "tools/reference-capture/routes/bench/GhostLevel.txt")

    def test_manifest_pad_scripts_exist_in_repo(self):
        for spec in sweep.SCENE_MANIFEST:
            if spec.pad_script:
                self.assertTrue(
                    (REPO_ROOT / spec.pad_script).is_file(),
                    f"missing pad script for {spec.scene}: {spec.pad_script}",
                )

    def test_manifest_validates_against_shipped_globalgamemanagers_if_game_present(self):
        try:
            game_dir = Path(bp.default_game())
        except Exception:
            self.skipTest("Rubinite game install not configured on this machine")
        if not game_dir.is_dir():
            self.skipTest(f"game directory not present: {game_dir}")

        res = sweep.validate_manifest_against_game(game_dir, repo_root=REPO_ROOT)
        self.assertTrue(res["valid"], f"manifest validation failed: {res}")
        self.assertEqual(res["missing_scenes"], [])
        self.assertEqual(res["missing_pad_scripts"], [])
        self.assertEqual(res["manifest_count"], len(sweep.SCENE_MANIFEST))

    def test_no_local_ips_or_machine_paths_in_script(self):
        src = (TOOLS_DIR / "vita_whole_game_sweep.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b192\.168\.\d+\.\d+\b", src))
        self.assertIsNone(re.search(r"\b10\.\d+\.\d+\.\d+\b", src))
        self.assertIsNone(re.search(r"C:\\Users\\", src, re.IGNORECASE))

    def test_select_scenes_tiers_and_csv(self):
        quick = sweep.select_scenes(tier="quick")
        bosses = sweep.select_scenes(tier="bosses")
        all_scenes = sweep.select_scenes(tier="all")
        self.assertGreaterEqual(len(quick), 5)
        self.assertIn("GhostLevel", [s.scene for s in quick])
        self.assertEqual(len(bosses), 14)
        self.assertEqual(len(all_scenes), len(sweep.SCENE_MANIFEST))

        explicit = sweep.select_scenes(scenes_csv="GhostLevel, WhiteRoom, GhostLevel")
        self.assertEqual([s.scene for s in explicit], ["GhostLevel", "WhiteRoom"])

        with self.assertRaises(ValueError) as ctx:
            sweep.select_scenes(scenes_csv="Witch2Level")
        self.assertIn("Unused/unloaded", str(ctx.exception))


class TestRankedScoreboardAndAggregation(unittest.TestCase):
    def test_ranked_scoreboard_worst_to_best_and_all_hotspots(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "sweep_out"
            runs = out_dir / "runs"

            # 1. Worst: GhostLevel (sub-55 FPS in P2, >33ms spikes, audio gap + FMOD steal storm + decode eviction,
            #    low CDRAM 8.5 MiB + texture spill, high draws & buffer writes)
            _make_vita_run_fixture(
                runs / "GhostLevel" / "20261223-100000-console",
                scene="GhostLevel",
                p1_frame_ms=17.2,
                p2_frame_ms=36.0,
                p1_own_ms=11.0,
                p2_own_ms=22.0,
                p1_gpu_wait=6.0,
                p2_gpu_wait=14.0,
                draws=480,
                buffer_writes_log=620.0,
                au_out_gaps_at=(160, 175),
                au_start_delay_max=95.0,
                fmod_steals_at=(150, 152, 154, 156, 158, 160, 162, 164),
                decode_evictions=3,
                min_cdram_free=8.5,
                cdram_used=71.2,
                tex_spill_mib=2.4,
                tex_spill_events=2,
            )

            # 2. Error + shader miss: MasterLevel (60 FPS otherwise, but 1 runtime E + 2 shader misses)
            _make_vita_run_fixture(
                runs / "MasterLevel" / "20261223-101000-console",
                scene="MasterLevel",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                runtime_errors=("E script   NullReferenceException: boom",),
                shader_misses=2,
            )

            # 3. Medium bottleneck: PlagueRootLevel (drops to ~45 FPS in P2, no audio/CDRAM errors)
            _make_vita_run_fixture(
                runs / "PlagueRootLevel" / "20261223-102000-console",
                scene="PlagueRootLevel",
                p1_frame_ms=17.0,
                p2_frame_ms=22.0,
                p1_own_ms=13.0,
                p2_own_ms=20.0,
                p1_gpu_wait=3.0,
                p2_gpu_wait=1.0,
                draws=220,
                buffer_writes_log=260.0,
            )

            # 4. Cleanest: NamelessChurch (steady 60 FPS, 0 spikes, 0 audio gaps, plenty CDRAM)
            _make_vita_run_fixture(
                runs / "NamelessChurch" / "20261223-103000-console",
                scene="NamelessChurch",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                p1_own_ms=7.0,
                p2_own_ms=7.0,
                p1_gpu_wait=9.0,
                p2_gpu_wait=9.0,
                draws=80,
                buffer_writes_log=90.0,
                include_phases=False,
            )

            selected = sweep.select_scenes(scenes_csv="NamelessChurch,PlagueRootLevel,MasterLevel,GhostLevel")
            sb = sweep.run_sweep(
                mode="score",
                scenes=selected,
                out_dir=out_dir,
                tier="all",
            )

            self.assertEqual(sb["status"], "FAIL")
            ranked_names = [r["scene"] for r in sb["scenes"]]
            self.assertEqual(ranked_names[0], "GhostLevel")
            self.assertEqual(ranked_names[-1], "NamelessChurch")
            self.assertEqual([r["rank"] for r in sb["scenes"]], [1, 2, 3, 4])

            ghost = sb["scenes"][0]
            gm = ghost["metrics"]
            self.assertEqual(ghost["severity"], "CRITICAL")
            self.assertLess(gm["worst_1s_fps"], 35.0)
            self.assertGreater(gm["sub_55_fps_window_count"], 0)
            self.assertGreater(gm["spikes_over_33ms_count"], 50)
            self.assertIsNotNone(gm["phase1_fps"])
            self.assertIsNotNone(gm["phase2_fps"])
            self.assertLess(gm["phase2_fps"], 35.0)
            self.assertGreaterEqual(gm["own_work_p90_ms"], 21.0)
            self.assertGreaterEqual(gm["gpu_wait_p90_ms"], 13.0)
            self.assertEqual(gm["device_draws_max"], 510.0)
            self.assertEqual(gm["buffer_writes_peak"], 620.0)
            self.assertEqual(gm["au_out_gaps_total"], 2)
            self.assertEqual(gm["au_start_delay_ms_max"], 95.0)
            self.assertEqual(gm["decode_cache_evictions"], 3)
            self.assertGreater(gm["fmod_steals_per_sec"], 5.0)
            self.assertEqual(gm["min_kernel_cdram_free_mib"], 8.5)
            self.assertEqual(gm["max_cdram_used_mib"], 71.2)
            self.assertEqual(gm["tex_spill_mib"], 2.4)
            self.assertEqual(gm["tex_spill_events"], 2)
            self.assertTrue(gm["low_cdram_spot"])
            self.assertTrue(gm["audio_storm"])

            master = next(r for r in sb["scenes"] if r["scene"] == "MasterLevel")
            self.assertEqual(master["metrics"]["runtime_error_count"], 1)
            self.assertEqual(master["metrics"]["shader_compile_miss_count"], 2)

            church = sb["scenes"][-1]
            self.assertEqual(church["severity"], "OK")
            self.assertEqual(church["status"], "PASS")

            # Verify hotspots and written artifacts
            self.assertEqual([x["scene"] for x in sb["hotspots"]["low_cdram"]], ["GhostLevel"])
            self.assertEqual([x["scene"] for x in sb["hotspots"]["audio_storms"]], ["GhostLevel"])
            self.assertEqual([x["scene"] for x in sb["hotspots"]["errors_and_shader_misses"]], ["MasterLevel"])

            md_path = out_dir / "whole_game_sweep.md"
            json_path = out_dir / "whole_game_sweep.json"
            self.assertTrue(md_path.is_file())
            self.assertTrue(json_path.is_file())
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Ranked Bottleneck Scoreboard", md_text)
            self.assertIn("`GhostLevel`", md_text)
            self.assertIn("Low-CDRAM & Texture Spill Spots", md_text)
            self.assertIn("Per-Boss Phase Breakdown", md_text)
            parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed_json["summary"]["scenes_total"], 4)


class TestResumeBehavior(unittest.TestCase):
    def test_resume_skips_completed_and_reruns_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "resume_sweep"
            fake_exe = tmp_path / "radical.exe"
            fake_ga = tmp_path / "GameAssembly.dll"
            fake_game = tmp_path / "game"
            fake_schemas = tmp_path / "schemas"
            fake_exe.write_bytes(b"")
            fake_ga.write_bytes(b"")
            fake_game.mkdir()
            fake_schemas.mkdir()

            # Pre-populate BeastLevel as COMPLETED (RESULT exit 0)
            _make_pc_run_fixture(out_dir / "runs" / "BeastLevel", scene="BeastLevel", with_gpu_cost=False)
            # Pre-populate WhiteRoom as INCOMPLETE (RESULT exit 1) -> must be re-run!
            bad_sub = out_dir / "runs" / "WhiteRoom" / "run"
            bad_sub.mkdir(parents=True)
            _write_frames_tsv(bad_sub / "frames.tsv", [{"frame": 0, "work_ms": 5.0}])
            (bad_sub / "radical.log").write_text("I host startup\nRESULT exit 1\n", encoding="utf-8")

            launched_scenes: list[str] = []

            def fake_headless(exe, game_dir, ga, schemas, work_dir, frames, env, timeout=1800):
                scene = work_dir.name
                launched_scenes.append(scene)
                _make_pc_run_fixture(work_dir, scene=scene, with_gpu_cost=False)
                return 0

            selected = sweep.select_scenes(scenes_csv="BeastLevel,WhiteRoom")
            with mock.patch.object(sweep.ps, "_run_radical_headless", side_effect=fake_headless):
                sb = sweep.run_sweep(
                    mode="pc",
                    scenes=selected,
                    out_dir=out_dir,
                    tier="all",
                    resume=True,
                    radical_exe=fake_exe,
                    game_dir=fake_game,
                    game_assembly=fake_ga,
                    schemas_dir=fake_schemas,
                )

            self.assertEqual(launched_scenes, ["WhiteRoom"])
            self.assertEqual(sb["resumed_scenes"], ["BeastLevel"])
            self.assertEqual(sb["summary"]["scenes_total"], 2)
            self.assertEqual(sb["status"], "PASS")

    def test_vita_resume_skips_completed_console_subdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = tmp_path / "radical"
            vc = fake_rad / "tools" / "vita-console"
            vc.mkdir(parents=True)
            (vc / "lock.py").write_text("# stub\n", encoding="utf-8")
            (vc / "run.py").write_text("# stub\n", encoding="utf-8")
            (vc / "device.py").write_text("# stub\n", encoding="utf-8")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_resume"

            _make_vita_run_fixture(
                out_dir / "runs" / "GhostLevel" / "20261223-110000-console",
                scene="GhostLevel",
            )
            fake_dev = SimpleNamespace(wrapper_env=mock.Mock(return_value={"VITA_DEVICE_LOCK": "lock-1"}))
            ran_cmds: list[list[str]] = []

            def fake_run(cmd, **kwargs):
                ran_cmds.append(list(cmd))
                if "--out" in cmd:
                    scene_out = Path(cmd[cmd.index("--out") + 1])
                    _make_vita_run_fixture(scene_out / "20261223-120000-console", scene=scene_out.name, include_phases=False)
                return SimpleNamespace(returncode=0)

            selected = sweep.select_scenes(scenes_csv="GhostLevel,NamelessChurch")
            with mock.patch.object(sweep.subprocess, "run", side_effect=fake_run):
                sb = sweep.run_sweep(
                    mode="vita",
                    scenes=selected,
                    out_dir=out_dir,
                    resume=True,
                    radical_root=fake_rad,
                    host="mock-vita-host",
                    vpk=fake_vpk,
                    device_mod=fake_dev,
                )

            # Only NamelessChurch ran (+ 1 rest call), GhostLevel was resumed!
            self.assertEqual(len(ran_cmds), 2)
            self.assertIn("NamelessChurch", " ".join(ran_cmds[0]))
            self.assertEqual(sb["resumed_scenes"], ["GhostLevel"])
            self.assertEqual(sb["summary"]["scenes_total"], 2)

    def test_vita_mode_rejects_screen_on_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = tmp_path / "radical"
            (fake_rad / "tools" / "vita-console").mkdir(parents=True)
            fake_vpk = tmp_path / "game.vpk"
            fake_vpk.write_bytes(b"PK")
            spec = sweep.MANIFEST_BY_NAME["GhostLevel"]
            with self.assertRaises(ValueError):
                sweep.build_vita_lock_command(
                    spec,
                    "mock-vita-host",
                    fake_vpk,
                    tmp_path / "out",
                    fake_rad,
                    REPO_ROOT,
                    extra_env=["RADICAL_VITA_SCREEN=on"],
                )


class TestFailClosedCLI(unittest.TestCase):
    def test_vita_mode_without_host_exits_2(self):
        rc = sweep.main(["--mode", "vita", "--tier", "quick"])
        self.assertEqual(rc, 2)

    def test_vita_mode_blank_host_exits_2(self):
        rc = sweep.main(["--mode", "vita", "--host", "   ", "--tier", "quick"])
        self.assertEqual(rc, 2)

    def test_unknown_scene_exits_2(self):
        rc = sweep.main(["--mode", "score", "--scenes", "NotARealBossScene"])
        self.assertEqual(rc, 2)

    def test_invalid_tier_exits_2(self):
        rc = sweep.main(["--mode", "score", "--tier", "nonexistent-tier"])
        self.assertEqual(rc, 2)

    def test_missing_vpk_in_vita_mode_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_rad = Path(tmp) / "radical"
            (fake_rad / "tools" / "vita-console").mkdir(parents=True)
            (fake_rad / "tools" / "vita-console" / "run.py").write_text("# stub\n", encoding="utf-8")
            rc = sweep.main(
                [
                    "--mode",
                    "vita",
                    "--host",
                    "test-console",
                    "--radical",
                    str(fake_rad),
                    "--vpk",
                    str(Path(tmp) / "missing.vpk"),
                    "--scenes",
                    "BeastLevel",
                ]
            )
            self.assertEqual(rc, 2)

    def test_missing_out_dir_in_score_mode_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = sweep.main(["--mode", "score", "--out-dir", str(Path(tmp) / "missing_dir"), "--scenes", "BeastLevel"])
            self.assertEqual(rc, 2)

    def test_conflicting_resume_and_out_dir_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = sweep.main(
                [
                    "--mode",
                    "score",
                    "--resume",
                    str(Path(tmp) / "dir_a"),
                    "--out-dir",
                    str(Path(tmp) / "dir_b"),
                    "--scenes",
                    "BeastLevel",
                ]
            )
            self.assertEqual(rc, 2)


class TestMockedVitaMode(unittest.TestCase):
    def _make_fake_radical(self, root: Path) -> Path:
        vc = root / "tools" / "vita-console"
        vc.mkdir(parents=True)
        (vc / "lock.py").write_text("# stub\n", encoding="utf-8")
        (vc / "run.py").write_text("# stub\n", encoding="utf-8")
        (vc / "device.py").write_text("# stub\n", encoding="utf-8")
        return root

    def test_vita_mode_invokes_lock_screen_off_deploy_none_never_real_saves_and_rests_on_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_out"

            fake_dev = SimpleNamespace(
                wrapper_env=mock.Mock(side_effect=lambda host: {"VITA_DEVICE_LOCK": f"lock-for-{host}"})
            )
            recorded_calls: list[tuple[list[str], dict, int]] = []

            def fake_subproc_run(cmd, *, env=None, creationflags=0, timeout=None, **kwargs):
                recorded_calls.append((list(cmd), dict(env or {}), creationflags))
                if "--out" in cmd:
                    scene_out = Path(cmd[cmd.index("--out") + 1])
                    scene_name = scene_out.name
                    _make_vita_run_fixture(
                        scene_out / "20261223-120000-console",
                        scene=scene_name,
                        include_phases=(scene_name == "GhostLevel"),
                    )
                return SimpleNamespace(returncode=0)

            selected = sweep.select_scenes(scenes_csv="GhostLevel,WhiteRoom")
            with mock.patch.object(sweep.subprocess, "run", side_effect=fake_subproc_run):
                sb = sweep.run_sweep(
                    mode="vita",
                    scenes=selected,
                    out_dir=out_dir,
                    tier="all",
                    radical_root=fake_rad,
                    host="mock-vita-host",
                    vpk=fake_vpk,
                    deploy="none",
                    device_mod=fake_dev,
                )

            # 2 scene runs + 1 guaranteed rest_vita_console call in finally
            self.assertEqual(len(recorded_calls), 3)
            self.assertEqual(fake_dev.wrapper_env.call_count, 3)
            fake_dev.wrapper_env.assert_called_with("mock-vita-host")

            ghost_cmd, ghost_env, ghost_flags = recorded_calls[0]
            self.assertIn("lock.py", ghost_cmd[2])
            self.assertEqual(ghost_cmd[3:5], ["run", "vita-device"])
            self.assertEqual(ghost_env["VITA_DEVICE_LOCK"], "lock-for-mock-vita-host")
            self.assertIn("--host", ghost_cmd)
            self.assertEqual(ghost_cmd[ghost_cmd.index("--host") + 1], "mock-vita-host")
            self.assertEqual(ghost_cmd[ghost_cmd.index("--deploy") + 1], "none")
            self.assertEqual(ghost_cmd[ghost_cmd.index("--screen") + 1], "off")
            self.assertIn("--clear-saves", ghost_cmd)
            self.assertNotIn("--real-saves", ghost_cmd)
            self.assertNotIn("--clear-real-saves", ghost_cmd)
            self.assertIn("RADICAL_GAME_BENCH_SCENE=GhostLevel", ghost_cmd)
            self.assertIn("RADICAL_GAME_BENCH_PHASES=70:5", ghost_cmd)
            self.assertIn("--input", ghost_cmd)
            self.assertTrue(ghost_cmd[ghost_cmd.index("--input") + 1].endswith("GhostLevel.txt"))
            if os.name == "nt":
                self.assertEqual(ghost_flags, subprocess.IDLE_PRIORITY_CLASS)

            white_cmd, _, _ = recorded_calls[1]
            self.assertIn("RADICAL_GAME_QUALITY_BENCH=1", white_cmd)
            self.assertIn("RADICAL_GAME_WARP_SCENE=WhiteRoom", white_cmd)
            self.assertTrue(white_cmd[white_cmd.index("--input") + 1].endswith("traversal.txt"))
            self.assertNotIn("--real-saves", white_cmd)

            rest_cmd, rest_env, _ = recorded_calls[2]
            self.assertIn("lock.py", rest_cmd[2])
            self.assertEqual(rest_env["VITA_DEVICE_LOCK"], "lock-for-mock-vita-host")
            self.assertIn("screen='off'", " ".join(rest_cmd))
            self.assertEqual(sb["summary"]["scenes_total"], 2)

    def test_vita_mode_rests_console_screen_off_even_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_err_out"

            fake_dev = SimpleNamespace(
                wrapper_env=mock.Mock(side_effect=lambda host: {"VITA_DEVICE_LOCK": f"lock-for-{host}"})
            )
            calls: list[list[str]] = []

            def flaky_run(cmd, **kwargs):
                calls.append(list(cmd))
                if "--out" in cmd:
                    raise KeyboardInterrupt("simulated user abort mid-run")
                return SimpleNamespace(returncode=0)

            selected = sweep.select_scenes(scenes_csv="GhostLevel")
            with mock.patch.object(sweep.subprocess, "run", side_effect=flaky_run):
                with self.assertRaises(KeyboardInterrupt):
                    sweep.run_sweep(
                        mode="vita",
                        scenes=selected,
                        out_dir=out_dir,
                        radical_root=fake_rad,
                        host="mock-vita-host",
                        vpk=fake_vpk,
                        device_mod=fake_dev,
                    )

            # Even on KeyboardInterrupt, finally MUST have rested the console screen off!
            self.assertEqual(len(calls), 2)
            self.assertIn("rest screen off", " ".join(calls[1]))
            self.assertIn("screen='off'", " ".join(calls[1]))


class TestMockedPCMode(unittest.TestCase):
    def test_pc_mode_enforces_hidden_null_frames_gpu_cost_and_idle_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "pc_out"
            fake_exe = tmp_path / "radical.exe"
            fake_ga = tmp_path / "GameAssembly.dll"
            fake_game = tmp_path / "game"
            fake_schemas = tmp_path / "schemas"
            fake_cache = tmp_path / "shader-cache.bin"
            fake_exe.write_bytes(b"")
            fake_ga.write_bytes(b"")
            fake_cache.write_bytes(b"GXP")
            fake_game.mkdir()
            fake_schemas.mkdir()

            observed: list[dict] = []

            def fake_subproc_run(cmd, *, cwd=None, env=None, stdout=None, stderr=None, creationflags=0, timeout=None):
                observed.append({"cmd": list(cmd), "env": dict(env or {}), "creationflags": creationflags})
                work_dir = Path(cmd[cmd.index("--work") + 1])
                _make_pc_run_fixture(work_dir, scene=work_dir.name, with_gpu_cost=True)
                return SimpleNamespace(returncode=0)

            selected = sweep.select_scenes(scenes_csv="GhostLevel,NamelessChurch,WhiteRoom")
            with mock.patch.object(sweep.ps.subprocess, "run", side_effect=fake_subproc_run):
                sb = sweep.run_sweep(
                    mode="pc",
                    scenes=selected,
                    out_dir=out_dir,
                    tier="all",
                    radical_exe=fake_exe,
                    game_dir=fake_game,
                    game_assembly=fake_ga,
                    schemas_dir=fake_schemas,
                    shader_cache=fake_cache,
                    extra_env=["RADICAL_WINDOW=visible", "RADICAL_AUDIO=wasapi"],
                )

            self.assertEqual(sb["status"], "PASS")
            self.assertEqual(len(observed), 3)

            for idx, item in enumerate(observed):
                cmd = item["cmd"]
                env = item["env"]
                self.assertEqual(env["RADICAL_WINDOW"], "hidden")
                self.assertEqual(env["RADICAL_AUDIO"], "null")
                self.assertEqual(env["RADICAL_FIXED_DT"], "50")
                self.assertEqual(env["RADICAL_FIXED_DISPLAY"], "960x544")
                self.assertEqual(env["RADICAL_GAME_POSTFX"], "vita")
                self.assertEqual(env["RUBINITE_FMOD_BURST_COALESCE"], "1")
                self.assertEqual(env["RADICAL_GPU_COST"], "1")
                self.assertEqual(env["RADICAL_GPU_COST_SHADERS"], str(fake_cache))
                self.assertIn("--frames", cmd)
                self.assertGreater(int(cmd[cmd.index("--frames") + 1]), 0)
                if os.name == "nt":
                    self.assertEqual(item["creationflags"], subprocess.IDLE_PRIORITY_CLASS)

            # GhostLevel: extended P1 70:5 + joystick connect wrapper script
            ghost_env = observed[0]["env"]
            self.assertEqual(ghost_env["RADICAL_GAME_BENCH_SCENE"], "GhostLevel")
            self.assertEqual(ghost_env["RADICAL_GAME_BENCH_PHASES"], "70:5")
            ghost_input = Path(ghost_env["RADICAL_INPUT_SCRIPT"]).read_text(encoding="utf-8")
            self.assertTrue(ghost_input.startswith('frame -1 connect joystick1 "PS Vita"\n'))

            # NamelessChurch: bench_walk mode (no PHASES)
            church_env = observed[1]["env"]
            self.assertEqual(church_env["RADICAL_GAME_BENCH_SCENE"], "NamelessChurch")
            self.assertNotIn("RADICAL_GAME_BENCH_PHASES", church_env)
            self.assertEqual(church_env["RADICAL_GAME_BENCH_SLASH"], "0.8")

            # WhiteRoom: quality_warp + traversal script
            white_env = observed[2]["env"]
            self.assertEqual(white_env["RADICAL_GAME_QUALITY_BENCH"], "1")
            self.assertEqual(white_env["RADICAL_GAME_WARP_SCENE"], "WhiteRoom")
            self.assertNotIn("RADICAL_GAME_BENCH_SCENE", white_env)
            white_input = Path(white_env["RADICAL_INPUT_SCRIPT"]).read_text(encoding="utf-8")
            self.assertTrue(white_input.startswith('frame -1 connect joystick1 "PS Vita"\n'))


if __name__ == "__main__":
    unittest.main()
