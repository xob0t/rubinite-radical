"""Unit tests for tools/vita_whole_game_sweep.py (no PS Vita hardware required).

    python -I -m unittest discover -s tools/tests -p "test_vita_whole_game_sweep.py" -v
"""

from __future__ import annotations

import importlib.util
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
    driver: str = "bench_phases",
    total_frames: int = 260,
    p1_frame_ms: float = 16.68,
    p2_frame_ms: float = 16.68,
    p1_own_ms: float = 9.0,
    p2_own_ms: float = 9.0,
    p1_gpu_wait: float = 7.0,
    p2_gpu_wait: float = 7.0,
    draws: int = 120,
    spike_draws_frames: dict[int, int] | None = None,
    buffer_writes_log: float | None = 140.0,
    au_out_gaps_at: tuple[int, ...] = (),
    au_start_delay_max: float = 12.0,
    fmod_steals_at: tuple[int, ...] = (),
    decode_evictions: int | None = 0,
    min_cdram_free: float = 34.0,
    cdram_used: float = 48.0,
    tex_spill_mib: float | None = 0.0,
    tex_spill_events: int = 0,
    runtime_errors: tuple[str, ...] = (),
    shader_misses: int = 0,
    transition_only: bool = False,
    result_exit: int | None = 0,
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    spike_draws = spike_draws_frames or {}
    for f in range(total_frames):
        in_p2 = f >= 140
        f_ms = p2_frame_ms if in_p2 else p1_frame_ms
        own = p2_own_ms if in_p2 else p1_own_ms
        gw = p2_gpu_wait if in_p2 else p1_gpu_wait
        w_ms = own + gw
        missed = max(0, int(round(f_ms / 16.683)) - 1)
        d_val = spike_draws.get(f, draws + (30 if in_p2 else 0))
        rows.append(
            {
                "frame": f,
                "work_ms": round(w_ms, 2),
                "frame_ms": round(f_ms, 2),
                "device_draws": d_val,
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
        "I host     startup ok",
        f"I scene    LoadScene(9 '{scene}', mode=Single) -> handle 2 (1000 GameObjects, 100 scripts) [frame 12]",
    ]
    if buffer_writes_log is not None:
        log_lines.append(
            f"I stats    frames 10-{total_frames - 1}: per frame DrawMesh 80.0 (max 150), DrawMeshNow 0.0, "
            f"device draws {draws:.1f} (max {draws + 30}), batches 12.0 of 40.0 draws, "
            f"buffer writes {buffer_writes_log:.1f} (42.5 KiB)"
        )
    if decode_evictions is not None:
        log_lines.append(
            f"I audio    decoded once: 40 clips, 5.20 of 12.00 MiB held, in 100.0 ms; 0 left out, 0 failed, {decode_evictions} let go"
        )
    if tex_spill_mib is not None:
        log_lines.append(
            f"I gxm      peak CDRAM {cdram_used:.1f} MiB, peak LPDDR 12.0 MiB (peak LPDDR tex spill {tex_spill_mib:.1f} MiB); "
            "10 vertex and 10 fragment program variants, 100 scenes, 0 draws testing what was dropped"
        )

    if driver == "bench_phases":
        log_lines.append(f"I script   RUB_BENCH_FIGHT init scene={scene} phases")
        log_lines.append(f"I script   RUB_BENCH_FIGHT scene GameStartup -> {scene} at f=12 rt=0.5")
        if transition_only:
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=transition phase=t1 of=2 "
                "range=hp360-180 state=First frames=20-80 n=60 game_s=5.0 fps=59.9 p50=16.6 p99=18.0 max=19.0"
            )
        else:
            p2_hi = min(250, total_frames)
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=phase phase=p1 of=2 "
                "range=hp360-180 state=First frames=20-130 n=110 game_s=30.0 fps=59.9 p50=16.6 p99=18.0 max=19.0"
            )
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=2 scene={scene} cut=phases kind=phase phase=p2 of=2 "
                f"range=hp180-0 state=Final frames=140-{p2_hi} n={p2_hi - 140} game_s=30.0 fps=40.0 p50=24.0 p99=36.0 max=42.0"
            )
            log_lines.append(
                f"I script   RUB_PERF_PHASES scene={scene} phases=2 segments=2 n=220 p99=35.0 god=0 "
                "| p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0"
            )
    elif driver == "bench_walk":
        log_lines.append(f"I script   RUB_BENCH_FIGHT init scene={scene} ab=none seg=15s warmup=3s segments=1 quit=1")
        log_lines.append(f"I script   RUB_BENCH_FIGHT scene GameStartup -> {scene} at f=12 rt=0.5")
        log_lines.append(
            f"I script   RUB_PERF_SEG seg=1/1 scene={scene} cut=none state=ON frames=20-{min(240, total_frames)} n=220 "
            "fps=59.94 mean=16.50 p50=16.50 p95=16.60 p99=16.80 speed=1.000 speedS=15.0 steps=50.0 clamped=0"
        )
        log_lines.append(f"I script   RUB_PERF_SUMMARY scene={scene} cut=none ON(n=220 mean=16.50 p50=16.50 p95=16.60)")
        log_lines.append("I script   RUB_BENCH_FIGHT done, calling Application.Quit(0)")
    elif driver == "quality_warp":
        if scene != "TitleMenu":
            log_lines.append(f"I script   RUB_QUAL_WARP loading scene={scene} via ApplicationCore.LoadLevel at frame=774")
        log_lines.append(f"I script   RUB_RT [{scene}] scaled 1 RTs")

    for f in fmod_steals_at:
        log_lines.append(f"I script   RUB_FMOD_EV f={f} voice stolen from event:/SFX/Fire (t=3 0.1 < t=2 0.9)")
    for i in range(tex_spill_events):
        log_lines.append(
            f"I mem      LPDDR spill: Texture2D(subst) 'Tex_{i}' 1024x1024 fmt=1 512.0 KiB (origin=load, subst=1, readable=0)"
        )
    for err in runtime_errors:
        log_lines.append(err)
    if shader_misses > 0:
        log_lines.append(f"I shacccg  {shader_misses} compiled at run time ({shader_misses} misses)")
    if result_exit is not None:
        log_lines.append(f"RESULT exit {result_exit}")

    (run_dir / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")


def _make_pc_run_fixture(
    run_dir: Path,
    *,
    scene: str,
    driver: str = "bench_phases",
    total_frames: int = 120,
    with_gpu_cost: bool = True,
    emit_fmod_ev: bool = False,
) -> None:
    """Create a realistic desktop PC host run fixture (NO RESULT exit 0 line — desktop host omits it)."""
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

    log_lines = [
        "I host     startup ok",
        f"I scene    LoadScene(9 '{scene}', mode=Single) -> handle 2 (1000 GameObjects, 100 scripts) [frame 12]",
        "I audio    decoded once: 10 clips, 1.00 of 12.00 MiB held, in 10.0 ms; 0 left out, 0 failed, 0 let go",
    ]
    if driver == "bench_phases":
        log_lines.extend(
            [
                f"I script   RUB_BENCH_FIGHT init scene={scene} phases",
                f"I script   RUB_BENCH_FIGHT scene GameStartup -> {scene} at f=12 rt=0.1",
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=phase phase=p1 of=1 "
                f"range=hp200-0 state=StageOne frames=20-{total_frames - 10} n={total_frames - 30} "
                "game_s=30.0 fps=59.9 p50=5.5 p99=6.0 max=7.0",
                f"I script   RUB_PERF_PHASES scene={scene} phases=1 segments=1 n={total_frames - 30} p99=6.0 god=0 "
                "| p1(StageOne) fps=59.9 p99=6.0",
            ]
        )
    elif driver == "bench_walk":
        log_lines.extend(
            [
                f"I script   RUB_BENCH_FIGHT init scene={scene} ab=none seg=5s warmup=1s segments=1 quit=1",
                f"I script   RUB_BENCH_FIGHT scene GameStartup -> {scene} at f=12 rt=0.1",
                f"I script   RUB_PERF_SEG seg=1/1 scene={scene} cut=none state=ON frames=20-{total_frames - 10} n={total_frames - 30} "
                "fps=59.9 mean=5.5 p50=5.5 p95=6.0 p99=6.5",
                f"I script   RUB_PERF_SUMMARY scene={scene} cut=none ON(n={total_frames - 30} mean=5.5)",
                "I script   RUB_BENCH_FIGHT done, calling Application.Quit(0)",
            ]
        )
    elif driver == "quality_warp":
        if scene != "TitleMenu":
            log_lines.append(f"I script   RUB_QUAL_WARP loading scene={scene} via ApplicationCore.LoadLevel at frame=774")
        log_lines.append(f"I script   RUB_RT [{scene}] scaled 1 RTs")
    if emit_fmod_ev:
        log_lines.append("I script   RUB_FMOD_EV f=40 start event:/SFX/Slash vol=1.0")
    # Intentionally NO `RESULT exit 0`: desktop host (hosts/common/host_common.cpp) never writes it!
    (sub / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")


class TestManifestAndRealRunPyParser(unittest.TestCase):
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

        mirror = sweep.MANIFEST_BY_NAME["MirrorRoom"]
        self.assertEqual(mirror.pad_script, "tools/reference-capture/routes/bench/MirrorRoom.txt")
        self.assertEqual(mirror.measure_window, (1600, 2199))

        for spec in sweep.SCENE_MANIFEST:
            if spec.driver == "quality_warp":
                env = sweep.scene_driver_env(spec, target_mode="vita")
                self.assertNotIn("RADICAL_GAME_WARP_QUIT_AFTER", env)
                self.assertIsNotNone(spec.measure_window)
                if spec.pad_script:
                    self.assertEqual(spec.frames, 2200)
                    self.assertEqual(spec.measure_window, (1600, 2199))

        church = sweep.MANIFEST_BY_NAME["NamelessChurch"]
        self.assertEqual(sweep.scene_driver_env(church, target_mode="vita")["RADICAL_GAME_BENCH_AB"], "none:15:1")
        self.assertEqual(sweep.scene_driver_env(church, target_mode="pc")["RADICAL_GAME_BENCH_AB"], "none:5:1")
        self.assertEqual(sweep._effective_scene_frames(church, mode="vita", max_frames=None), 3000)
        self.assertEqual(sweep._effective_scene_frames(church, mode="pc", max_frames=None), 20000)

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

    def test_all_23_vita_commands_pass_real_run_py_arg_and_env_validation(self):
        """Invoke Radical's real tools/vita-console/run.py parser on ALL 23 Vita commands (console mocked)."""
        rad_root = sweep.resolve_radical_root()
        if rad_root is None or not (rad_root / "tools" / "vita-console" / "run.py").is_file():
            self.skipTest("Radical checkout not present for real run.py parser check")

        run_py_path = rad_root / "tools" / "vita-console" / "run.py"
        spec_mod = importlib.util.spec_from_file_location("radical_vita_run_check", run_py_path)
        assert spec_mod is not None and spec_mod.loader is not None
        run_mod = importlib.util.module_from_spec(spec_mod)
        spec_mod.loader.exec_module(run_mod)

        class _ConsoleBlocked(RuntimeError):
            pass

        with tempfile.TemporaryDirectory() as tmp:
            fake_vpk = Path(tmp) / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")

            for sc in sweep.SCENE_MANIFEST:
                cmd = sweep.build_vita_lock_command(
                    sc,
                    "mock-vita-host",
                    fake_vpk,
                    Path(tmp) / sc.scene,
                    rad_root,
                    REPO_ROOT,
                    deploy="none",
                )
                for tok in cmd:
                    self.assertFalse(tok.startswith("RUBINITE_"), f"{sc.scene}: forbidden non-RADICAL env {tok!r}")

                sep = cmd.index("--")
                run_argv = cmd[sep + 4 :]
                with mock.patch.object(run_mod.device, "Console", side_effect=_ConsoleBlocked("blocked")):
                    with self.assertRaises(_ConsoleBlocked, msg=f"run.py rejected CLI/env for {sc.scene}: {run_argv}"):
                        run_mod.main(run_argv)

    def test_no_local_ips_or_machine_paths_in_script(self):
        src = (TOOLS_DIR / "vita_whole_game_sweep.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b192\.168\.\d+\.\d+\b", src))
        self.assertIsNone(re.search(r"\b10\.\d+\.\d+\.\d+\b", src))
        self.assertIsNone(re.search(r"C:\\Users\\", src, re.IGNORECASE))


class TestRankedScoreboardEpisodesAndSeverity(unittest.TestCase):
    def test_ranked_scoreboard_worst_to_best_and_all_hotspots(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "sweep_out"
            runs = out_dir / "runs"

            _make_vita_run_fixture(
                runs / "GhostLevel" / "20261223-100000-console",
                scene="GhostLevel",
                driver="bench_phases",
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

            _make_vita_run_fixture(
                runs / "MasterLevel" / "20261223-101000-console",
                scene="MasterLevel",
                driver="bench_phases",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                runtime_errors=("E script   NullReferenceException: boom",),
                shader_misses=2,
            )

            _make_vita_run_fixture(
                runs / "PlagueRootLevel" / "20261223-102000-console",
                scene="PlagueRootLevel",
                driver="bench_phases",
                p1_frame_ms=17.0,
                p2_frame_ms=22.0,
                p1_own_ms=13.0,
                p2_own_ms=20.0,
                p1_gpu_wait=3.0,
                p2_gpu_wait=1.0,
                draws=220,
                buffer_writes_log=260.0,
            )

            _make_vita_run_fixture(
                runs / "NamelessChurch" / "20261223-103000-console",
                scene="NamelessChurch",
                driver="bench_walk",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                p1_own_ms=7.0,
                p2_own_ms=7.0,
                p1_gpu_wait=9.0,
                p2_gpu_wait=9.0,
                draws=80,
                buffer_writes_log=90.0,
                decode_evictions=None,
                tex_spill_mib=None,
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
            self.assertEqual(gm["buf_writes_mean"], 620.0)
            self.assertEqual(gm["au_out_gaps_total"], 2)
            self.assertEqual(gm["decode_cache_evictions"], 3)
            self.assertGreater(gm["fmod_steals_per_sec"], 5.0)
            self.assertEqual(gm["min_kernel_cdram_free_mib"], 8.5)
            self.assertEqual(gm["tex_spill_mib"], 2.4)

            church = sb["scenes"][-1]
            cm = church["metrics"]
            self.assertEqual(church["severity"], "OK")
            self.assertEqual(church["status"], "PASS")
            self.assertIsNone(cm["fmod_steals_per_sec"])
            self.assertIsNone(cm["fmod_revives_per_sec"])
            self.assertIsNone(cm["fmod_drops_total"])
            self.assertIsNone(cm["decode_cache_evictions"])
            self.assertIsNone(cm["tex_spill_mib"])
            self.assertIsNone(cm["tex_spill_events"])

            md_text = (out_dir / "whole_game_sweep.md").read_text(encoding="utf-8")
            self.assertIn("Draws max / BufW mean", md_text)
            self.assertIn("n/a", md_text)

    def test_overlapping_sub55_episode_duration_is_true_merged_span(self):
        windows = [
            {
                "start_frame": 100 + k,
                "end_frame": 140 + k,
                "start_ms": 1000.0 + k * 25.0,
                "end_ms": 2025.0 + k * 25.0,
                "frames": 41,
                "fps": 40.0,
                "own_work_p90_ms": 20.0,
                "gpu_wait_p90_ms": 5.0,
            }
            for k in range(21)
        ]
        eps = sweep._merge_frame_episodes(windows, min_key="fps")
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["start_frame"], 100)
        self.assertEqual(eps[0]["end_frame"], 160)
        self.assertEqual(eps[0]["window_count"], 21)
        self.assertAlmostEqual(eps[0]["duration_s"], 1.525, places=3)

    def test_failing_draw_spike_scene_never_ok_and_ranks_above_pass_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "draw_rank"
            runs = out_dir / "runs"

            _make_vita_run_fixture(
                runs / "BeastLevel" / "20261223-100000-console",
                scene="BeastLevel",
                driver="bench_phases",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                draws=120,
                spike_draws_frames={150: 720, 151: 720, 152: 720},
            )
            _make_vita_run_fixture(
                runs / "GuardianLevel" / "20261223-100500-console",
                scene="GuardianLevel",
                driver="bench_phases",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                p1_own_ms=14.5,
                p2_own_ms=14.5,
                p1_gpu_wait=1.5,
                p2_gpu_wait=1.5,
                draws=120,
            )

            selected = sweep.select_scenes(scenes_csv="GuardianLevel,BeastLevel")
            sb = sweep.run_sweep(mode="score", scenes=selected, out_dir=out_dir, tier="all")

            self.assertEqual(sb["scenes"][0]["scene"], "BeastLevel")
            self.assertEqual(sb["scenes"][0]["status"], "FAIL")
            self.assertNotEqual(sb["scenes"][0]["severity"], "OK")
            self.assertEqual(sb["scenes"][1]["scene"], "GuardianLevel")
            self.assertEqual(sb["scenes"][1]["status"], "PASS")

    def test_quality_warp_scores_active_traversal_window_1600_2199(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "WhiteRoom"
            rows = []
            for f in range(2200):
                f_ms = 45.0 if 480 <= f < 560 else 16.68
                rows.append(
                    {
                        "frame": f,
                        "work_ms": 16.0 if f >= 1600 else f_ms,
                        "frame_ms": f_ms,
                        "device_draws": 110,
                        "gpu_wait_ms": 7.0,
                        "disp_flips": 1,
                        "disp_vblanks": 1,
                        "disp_missed": 0,
                        "disp_max_ms": 16.68,
                        "au_out_gaps": 0,
                    }
                )
            _write_frames_tsv(run_dir / "frames.tsv", rows)
            (run_dir / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I script   RUB_QUAL_WARP loading scene=WhiteRoom via ApplicationCore.LoadLevel at frame=774",
                        "I scene    LoadScene(43 'WhiteRoom', mode=Single) -> handle 3 (500 GameObjects, 40 scripts) [frame 775]",
                        "I script   RUB_RT [WhiteRoom] scaled 1 RTs",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["WhiteRoom"], run_dir)
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["metrics"]["measure_window"], [1600, 2199])
            self.assertEqual(res["metrics"]["frames_evaluated"], 600)
            self.assertEqual(res["metrics"]["spikes_over_33ms_count"], 0)


class TestStrictValidationNewerCrashAndCoverage(unittest.TestCase):
    def test_pc_log_without_result_exit_0_passes_validation_and_reports_na_fmod_when_absent(self):
        """Desktop PC host omits RESULT exit 0; must pass cleanly and report FMOD trace as None/n/a when absent."""
        with tempfile.TemporaryDirectory() as tmp:
            pc_dir = Path(tmp) / "BeastLevel"
            _make_pc_run_fixture(pc_dir, scene="BeastLevel", driver="bench_phases", emit_fmod_ev=False)
            log_text = (pc_dir / "run" / "radical.log").read_text(encoding="utf-8")
            self.assertNotIn("RESULT exit", log_text)

            ok, why = sweep.validate_completed_run(sweep.MANIFEST_BY_NAME["BeastLevel"], pc_dir / "run", is_vita=False)
            self.assertTrue(ok, why)

            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["BeastLevel"], pc_dir, is_vita_log=False)
            self.assertEqual(res["status"], "PASS")
            # No RUB_FMOD_EV lines in log -> must report None (not 0!)
            self.assertIsNone(res["metrics"]["fmod_steals_per_sec"])
            self.assertIsNone(res["metrics"]["fmod_revives_per_sec"])
            self.assertIsNone(res["metrics"]["fmod_drops_total"])

    def test_newer_crashed_run_blocks_fallback_to_older_pass_run_in_resume_and_score(self):
        """If newest console subdir crashed (only radical.log, no frames.tsv), never fall back to older PASS."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "sweep_out"
            scene_dir = out_dir / "runs" / "GhostLevel"
            older_pass = scene_dir / "20261223-100000-console"
            newer_crash = scene_dir / "20261223-120000-console"

            _make_vita_run_fixture(older_pass, scene="GhostLevel", driver="bench_phases")
            newer_crash.mkdir(parents=True)
            (newer_crash / "radical.log").write_text("I host startup\nF crash segfault\nRESULT exit 1\n", encoding="utf-8")
            # Ensure newer_crash has strictly newer mtime than older_pass
            old_t = older_pass.stat().st_mtime - 60.0
            os.utime(older_pass, (old_t, old_t))
            os.utime(older_pass / "radical.log", (old_t, old_t))
            os.utime(older_pass / "frames.tsv", (old_t, old_t))

            located = sweep.locate_scene_run_dir(scene_dir)
            self.assertEqual(located, newer_crash)
            # --resume MUST see GhostLevel as NOT complete!
            self.assertIsNone(sweep.is_scene_run_complete(sweep.MANIFEST_BY_NAME["GhostLevel"], scene_dir, is_vita=True))
            # --mode score MUST score GhostLevel as FAIL/CRITICAL (not PASS from older_pass)!
            sb = sweep.run_sweep(
                mode="score",
                scenes=sweep.select_scenes(scenes_csv="GhostLevel"),
                out_dir=out_dir,
            )
            self.assertEqual(sb["status"], "FAIL")
            self.assertEqual(sb["scenes"][0]["severity"], "CRITICAL")
            self.assertTrue(sb["scenes"][0]["metrics"]["execution_failed"])

    def test_rejects_truncated_frames_wrong_load_with_warp_and_malformed_phase_segment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ghost_spec = sweep.MANIFEST_BY_NAME["GhostLevel"]
            white_spec = sweep.MANIFEST_BY_NAME["WhiteRoom"]

            # 1. Truncated frames.tsv missing Phase 2 rows (p2 claims 140-250, frames.tsv ends at 135)
            d_trunc_p2 = tmp_path / "trunc_p2"
            _make_vita_run_fixture(d_trunc_p2, scene="GhostLevel", driver="bench_phases", total_frames=260)
            lines = (d_trunc_p2 / "frames.tsv").read_text(encoding="utf-8").splitlines()
            (d_trunc_p2 / "frames.tsv").write_text("\n".join(lines[:136]) + "\n", encoding="utf-8")
            ok, why = sweep.validate_completed_run(ghost_spec, d_trunc_p2, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("phase p2", why)

            # 2. Truncated 60-row frames.tsv claiming 5450/6000 early Vita quit -> REJECTED!
            d_trunc_early = tmp_path / "trunc_early"
            _make_vita_run_fixture(d_trunc_early, scene="GhostLevel", driver="bench_phases", total_frames=260)
            early_ok, early_why = sweep._is_clean_early_vita_quit(
                ghost_spec,
                "FAIL: the icall report says 5450 frames completed, not 6000\n",
                d_trunc_early,
                requested_frames=6000,
            )
            self.assertFalse(early_ok)
            self.assertIn("does not cover claimed 5450", early_why)

            # 3. quality_warp frames.tsv ending at f1660 (does not cover full f1600-2199 measure_window)
            d_partial_room = tmp_path / "partial_room"
            _make_vita_run_fixture(d_partial_room, scene="WhiteRoom", driver="quality_warp", total_frames=1660)
            ok, why = sweep.validate_completed_run(white_spec, d_partial_room, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("full measurement window", why)

            # 4. Warp requested WhiteRoom, but BeastLevel actually loaded (WhiteRoom never loaded!)
            d_wrong_load = tmp_path / "warp_wrong_load"
            d_wrong_load.mkdir()
            _write_frames_tsv(
                d_wrong_load / "frames.tsv",
                [{"frame": f, "work_ms": 10.0, "frame_ms": 16.68, "disp_missed": 0} for f in range(2200)],
            )
            (d_wrong_load / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I script   RUB_QUAL_WARP loading scene=WhiteRoom via ApplicationCore.LoadLevel at frame=774",
                        "I scene    LoadScene(9 'BeastLevel', mode=Single) -> handle 2 (100 GameObjects, 10 scripts) [frame 775]",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            ok, why = sweep.validate_completed_run(white_spec, d_wrong_load, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("actual scene load", why)

            # 5. Malformed phase segment missing frames= (must NOT raise KeyError!)
            d_malformed = tmp_path / "malformed_seg"
            _make_vita_run_fixture(d_malformed, scene="GhostLevel", driver="bench_phases")
            bad_log = (d_malformed / "radical.log").read_text(encoding="utf-8").replace("frames=20-130", "broken_seg")
            (d_malformed / "radical.log").write_text(bad_log, encoding="utf-8")
            ok, why = sweep.validate_completed_run(ghost_spec, d_malformed, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("malformed phase segment", why)

            # 6. Transition-only, RESULT exit 1, and corrupt NaN frames.tsv
            d_trans = tmp_path / "transition_only"
            _make_vita_run_fixture(d_trans, scene="GhostLevel", driver="bench_phases", transition_only=True)
            self.assertFalse(sweep.validate_completed_run(ghost_spec, d_trans, is_vita=True)[0])

            d_rc1 = tmp_path / "exit1"
            _make_vita_run_fixture(d_rc1, scene="GhostLevel", driver="bench_phases", result_exit=1)
            self.assertFalse(sweep.validate_completed_run(ghost_spec, d_rc1, is_vita=True)[0])

            d_nan = tmp_path / "nan_tsv"
            _make_vita_run_fixture(d_nan, scene="GhostLevel", driver="bench_phases")
            (d_nan / "frames.tsv").write_text("frame\twork_ms\n0\tNaN\n", encoding="utf-8")
            self.assertFalse(sweep.validate_completed_run(ghost_spec, d_nan, is_vita=True)[0])

    def test_resume_skips_valid_pc_without_result_line_and_reruns_wrong_scene(self):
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

            _make_pc_run_fixture(out_dir / "runs" / "BeastLevel", scene="BeastLevel", driver="bench_phases", with_gpu_cost=False)
            _make_pc_run_fixture(out_dir / "runs" / "GhostLevel", scene="BeastLevel", driver="bench_phases", with_gpu_cost=False)

            launched: list[str] = []

            def fake_headless(exe, game_dir, ga, schemas, work_dir, frames, env, timeout=1800):
                launched.append(work_dir.name)
                _make_pc_run_fixture(work_dir, scene=work_dir.name, driver="bench_phases", with_gpu_cost=False)
                return 0

            selected = sweep.select_scenes(scenes_csv="BeastLevel,GhostLevel")
            with mock.patch.object(sweep.ps, "_run_radical_headless", side_effect=fake_headless):
                sb = sweep.run_sweep(
                    mode="pc",
                    scenes=selected,
                    out_dir=out_dir,
                    resume=True,
                    radical_exe=fake_exe,
                    game_dir=fake_game,
                    game_assembly=fake_ga,
                    schemas_dir=fake_schemas,
                )

            self.assertEqual(launched, ["GhostLevel"])
            self.assertEqual(sb["resumed_scenes"], ["BeastLevel"])
            self.assertEqual(sb["status"], "PASS")

    def test_platform_mismatch_sparse_death_early_scoreboard_failed_load_flat_vs_subdir_and_dual_exit(self):
        """Regression suite for platform mismatch, dense segment/death coverage, early scoreboard, failed LoadScene,
        flat-vs-subdir recency, and non-zero RESULT exit followed by RESULT exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ghost_spec = sweep.MANIFEST_BY_NAME["GhostLevel"]
            white_spec = sweep.MANIFEST_BY_NAME["WhiteRoom"]

            # 1. PC resume MUST reject Vita console telemetry (with or without RESULT exit 0)
            d_vita_with = tmp_path / "vita_with_res" / "20261223-100000-console"
            _make_vita_run_fixture(d_vita_with, scene="GhostLevel", driver="bench_phases", result_exit=0)
            ok, why = sweep.validate_completed_run(ghost_spec, d_vita_with, is_vita=False)
            self.assertFalse(ok)
            self.assertIn("platform mismatch", why)
            self.assertIsNone(sweep.is_scene_run_complete(ghost_spec, d_vita_with.parent, is_vita=False))

            d_vita_no_res = tmp_path / "vita_no_res" / "20261223-100500-console"
            _make_vita_run_fixture(d_vita_no_res, scene="GhostLevel", driver="bench_phases", result_exit=None)
            ok, why = sweep.validate_completed_run(ghost_spec, d_vita_no_res, is_vita=False)
            self.assertFalse(ok)
            self.assertIn("platform mismatch", why)

            # And Vita mode MUST reject PC telemetry
            d_pc = tmp_path / "pc_for_vita"
            _make_pc_run_fixture(d_pc, scene="GhostLevel", driver="bench_phases")
            ok, why = sweep.validate_completed_run(ghost_spec, d_pc / "run", is_vita=True)
            self.assertFalse(ok)
            self.assertIn("platform mismatch", why)

            # 2a. Sparse 60-row frames.tsv hitting endpoints of two 110-frame phases -> REJECTED!
            d_sparse = tmp_path / "sparse_phases"
            _make_vita_run_fixture(d_sparse, scene="GhostLevel", driver="bench_phases", total_frames=260)
            sparse_frames = sorted(set(list(range(0, 260, 5)) + [20, 129, 140, 249, 259]))
            _write_frames_tsv(
                d_sparse / "frames.tsv",
                [{"frame": f, "work_ms": 12.0, "frame_ms": 16.68, "disp_missed": 0} for f in sparse_frames],
            )
            ok, why = sweep.validate_completed_run(ghost_spec, d_sparse, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("sparse", why)

            # 2b. Missing death-segment rows (death claims frames=250-300, frames.tsv ends at 259) -> REJECTED!
            d_death = tmp_path / "missing_death"
            _make_vita_run_fixture(d_death, scene="GhostLevel", driver="bench_phases", total_frames=260)
            death_log = (d_death / "radical.log").read_text(encoding="utf-8").replace(
                "RESULT exit 0",
                "I script   RUB_PERF_SEG seg=3 scene=GhostLevel cut=phases kind=death phase=d of=2 "
                "range=dead state=Final frames=250-300 n=50 game_s=10.0 fps=59.9 p50=16.6 p99=17.0 max=18.0\n"
                "RESULT exit 0",
            )
            (d_death / "radical.log").write_text(death_log, encoding="utf-8")
            ok, why = sweep.validate_completed_run(ghost_spec, d_death, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("death d", why)

            # 3. Early RUB_SCOREBOARD_END at f1440 for WhiteRoom MUST NOT bypass full f1600-2199 check!
            d_early_sb = tmp_path / "early_scoreboard"
            d_early_sb.mkdir()
            _write_frames_tsv(
                d_early_sb / "frames.tsv",
                [{"frame": f, "work_ms": 12.0, "frame_ms": 16.68, "disp_missed": 0} for f in range(1450)],
            )
            (d_early_sb / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I script   RUB_QUAL_WARP loading scene=WhiteRoom via ApplicationCore.LoadLevel at frame=774",
                        "I scene    LoadScene(43 'WhiteRoom', mode=Single) -> handle 3 (500 GameObjects, 40 scripts) [frame 775]",
                        "I script   RUB_SCOREBOARD_END scene=WhiteRoom start_frame=840 end_frame=1440 frames=600 dt=10.00s avg_ms=16.67 fps=60.0",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            ok, why = sweep.validate_completed_run(white_spec, d_early_sb, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("full measurement window f1600-2199", why)

            # 4. Failed LoadScene line MUST NOT count as actual scene-load evidence!
            d_failed_load = tmp_path / "failed_load"
            d_failed_load.mkdir()
            _write_frames_tsv(
                d_failed_load / "frames.tsv",
                [{"frame": f, "work_ms": 12.0, "frame_ms": 16.68, "disp_missed": 0} for f in range(2200)],
            )
            (d_failed_load / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I script   RUB_QUAL_WARP loading scene=WhiteRoom via ApplicationCore.LoadLevel at frame=774",
                        "E scene    LoadScene(43 'WhiteRoom'): assets::load_scene failed",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            ok, why = sweep.validate_completed_run(white_spec, d_failed_load, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("missing actual scene load evidence", why)

            # 5. Older flat scene_dir vs newer crashed subdir -> must select newer crashed subdir!
            d_flat_vs_sub = tmp_path / "flat_vs_sub"
            _make_vita_run_fixture(d_flat_vs_sub, scene="GhostLevel", driver="bench_phases")
            old_t = (d_flat_vs_sub / "radical.log").stat().st_mtime - 120.0
            os.utime(d_flat_vs_sub / "radical.log", (old_t, old_t))
            os.utime(d_flat_vs_sub / "frames.tsv", (old_t, old_t))
            newer_sub = d_flat_vs_sub / "20261223-120000-console"
            newer_sub.mkdir()
            (newer_sub / "radical.log").write_text("I host startup\nRESULT exit 1\n", encoding="utf-8")
            self.assertEqual(sweep.locate_scene_run_dir(d_flat_vs_sub), newer_sub)
            self.assertIsNone(sweep.is_scene_run_complete(ghost_spec, d_flat_vs_sub, is_vita=True))

            # 6. RESULT exit 1 followed later by RESULT exit 0 -> REJECTED!
            d_dual_exit = tmp_path / "dual_exit"
            _make_vita_run_fixture(d_dual_exit, scene="GhostLevel", driver="bench_phases", result_exit=0)
            dual_log = (d_dual_exit / "radical.log").read_text(encoding="utf-8").replace(
                "RESULT exit 0",
                "RESULT exit 1\nRESULT exit 0",
            )
            (d_dual_exit / "radical.log").write_text(dual_log, encoding="utf-8")
            ok, why = sweep.validate_completed_run(ghost_spec, d_dual_exit, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("non-zero RESULT exit 1", why)


class TestMockedVitaEarlyQuitAndRestFailure(unittest.TestCase):
    def _make_fake_radical(self, root: Path) -> Path:
        vc = root / "tools" / "vita-console"
        vc.mkdir(parents=True)
        (vc / "lock.py").write_text("# stub\n", encoding="utf-8")
        (vc / "run.py").write_text("# stub\n", encoding="utf-8")
        (vc / "device.py").write_text("# stub\n", encoding="utf-8")
        return root

    def test_vita_accepts_clean_early_bench_quit_and_rejects_crash_and_stale_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_out"

            # Pre-seed stale completed dir under PlagueRootLevel before launch
            _make_vita_run_fixture(
                out_dir / "runs" / "PlagueRootLevel" / "20261222-090000-console",
                scene="PlagueRootLevel",
                driver="bench_phases",
            )

            fake_dev = SimpleNamespace(
                wrapper_env=mock.Mock(side_effect=lambda host: {"VITA_DEVICE_LOCK": f"lock-for-{host}"})
            )

            def fake_subproc_run(cmd, **kwargs):
                if "--out" not in cmd:
                    return SimpleNamespace(returncode=0, stdout="")
                scene_out = Path(cmd[cmd.index("--out") + 1])
                scene_name = scene_out.name
                frames_arg = int(cmd[cmd.index("--frames") + 1])
                if scene_name == "GhostLevel":
                    # Clean early quit at 260/6000 frames with full 260-row frames.tsv -> MUST PASS!
                    _make_vita_run_fixture(
                        scene_out / "20261223-120000-console",
                        scene="GhostLevel",
                        driver="bench_phases",
                        total_frames=260,
                    )
                    return SimpleNamespace(
                        returncode=1,
                        stdout=f"FAIL: the icall report says 260 frames completed, not {frames_arg}\n",
                    )
                if scene_name == "BeastLevel":
                    _make_vita_run_fixture(
                        scene_out / "20261223-120500-console",
                        scene="BeastLevel",
                        driver="bench_phases",
                        result_exit=None,
                    )
                    return SimpleNamespace(
                        returncode=1,
                        stdout="FAIL: the game logged no RESULT line (it crashed or hung)\n",
                    )
                if scene_name == "PlagueRootLevel":
                    # Failed launch created NO fresh dir -> must NOT reuse 20261222-090000-console
                    return SimpleNamespace(
                        returncode=1,
                        stdout=f"FAIL: the icall report says 260 frames completed, not {frames_arg}\n",
                    )
                return SimpleNamespace(returncode=0, stdout="")

            selected = sweep.select_scenes(scenes_csv="GhostLevel,BeastLevel,PlagueRootLevel")
            with mock.patch.object(sweep.subprocess, "run", side_effect=fake_subproc_run):
                sb = sweep.run_sweep(
                    mode="vita",
                    scenes=selected,
                    out_dir=out_dir,
                    radical_root=fake_rad,
                    host="mock-vita-host",
                    vpk=fake_vpk,
                    max_frames=6000,
                    device_mod=fake_dev,
                )

            by_scene = {r["scene"]: r for r in sb["scenes"]}
            self.assertEqual(by_scene["GhostLevel"]["status"], "PASS")
            self.assertFalse(by_scene["GhostLevel"]["metrics"]["execution_failed"])

            self.assertEqual(by_scene["BeastLevel"]["status"], "FAIL")
            self.assertTrue(by_scene["BeastLevel"]["metrics"]["execution_failed"])

            self.assertEqual(by_scene["PlagueRootLevel"]["status"], "FAIL")
            self.assertTrue(by_scene["PlagueRootLevel"]["metrics"]["execution_failed"])
            self.assertIn("fresh run directory", by_scene["PlagueRootLevel"]["errors"][0])

    def test_rest_screen_off_snippet_propagates_failing_cmd_nonzero(self):
        """Executing _REST_SCREEN_OFF_CODE against a failing Console.cmd() MUST exit non-zero (never swallow!)."""
        with tempfile.TemporaryDirectory() as tmp:
            fake_device_py = Path(tmp) / "device.py"
            fake_device_py.write_text(
                "class Console:\n"
                "    def __init__(self, host, screen='off'):\n"
                "        self.closed = False\n"
                "    def cmd(self, chain, timeout=10):\n"
                "        raise OSError('connection refused during screen off')\n"
                "    def rest(self):\n"
                "        pass  # Console.rest() swallows errors; sweep must NOT call rest()!\n"
                "    def close(self):\n"
                "        self.closed = True\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "-I", "-c", sweep._REST_SCREEN_OFF_CODE, str(fake_device_py), "mock-vita-host"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("connection refused during screen off", proc.stderr)

            # Also verify happy path exits 0, calls cmd('nosleep on; screen off'), and closes!
            marker = Path(tmp) / "ok.txt"
            ok_device_py = Path(tmp) / "device_ok.py"
            ok_device_py.write_text(
                f"from pathlib import Path\n"
                f"class Console:\n"
                f"    def __init__(self, host, screen='off'):\n"
                f"        self.events = [f'init:{{host}}:{{screen}}']\n"
                f"    def cmd(self, chain, timeout=10):\n"
                f"        self.events.append(f'cmd:{{chain}}')\n"
                f"        return 'ok'\n"
                f"    def close(self):\n"
                f"        self.events.append('close')\n"
                f"        Path({str(marker)!r}).write_text('\\n'.join(self.events), encoding='utf-8')\n",
                encoding="utf-8",
            )
            proc_ok = subprocess.run(
                [sys.executable, "-I", "-c", sweep._REST_SCREEN_OFF_CODE, str(ok_device_py), "mock-vita-host"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertEqual(
                marker.read_text(encoding="utf-8").splitlines(),
                ["init:mock-vita-host:off", "cmd:nosleep on; screen off", "close"],
            )

    def test_vita_rest_failure_propagates_to_scoreboard_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_rest_fail"

            fake_dev = SimpleNamespace(
                wrapper_env=mock.Mock(return_value={"VITA_DEVICE_LOCK": "lock-1"})
            )

            def fake_run(cmd, **kwargs):
                if "--out" in cmd:
                    scene_out = Path(cmd[cmd.index("--out") + 1])
                    _make_vita_run_fixture(scene_out / "20261223-120000-console", scene="BeastLevel", driver="bench_phases")
                    return SimpleNamespace(returncode=0, stdout="PASS\n")
                return SimpleNamespace(returncode=1, stdout="")

            selected = sweep.select_scenes(scenes_csv="BeastLevel")
            with mock.patch.object(sweep.subprocess, "run", side_effect=fake_run):
                sb = sweep.run_sweep(
                    mode="vita",
                    scenes=selected,
                    out_dir=out_dir,
                    radical_root=fake_rad,
                    host="mock-vita-host",
                    vpk=fake_vpk,
                    device_mod=fake_dev,
                )

            self.assertEqual(sb["status"], "FAIL")
            self.assertTrue(any("screen-off rest failed" in e for e in sb["sweep_errors"]))


class TestMockedPCRelativePaths(unittest.TestCase):
    def test_pc_mode_resolves_relative_paths_and_enforces_headless_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            orig_cwd = os.getcwd()
            try:
                os.chdir(tmp_path)
                Path("bin").mkdir()
                Path("game").mkdir()
                Path("schemas").mkdir()
                Path("bin/radical.exe").write_bytes(b"")
                Path("bin/GameAssembly.dll").write_bytes(b"")
                Path("bin/shader-cache.bin").write_bytes(b"GXP")

                observed: list[dict] = []

                def fake_run(cmd, *, cwd=None, env=None, stdout=None, stderr=None, creationflags=0, timeout=None):
                    observed.append({"cmd": list(cmd), "env": dict(env or {}), "creationflags": creationflags})
                    work_dir = Path(cmd[cmd.index("--work") + 1])
                    sc_name = work_dir.name
                    spec = sweep.MANIFEST_BY_NAME[sc_name]
                    frames_n = 2200 if spec.driver == "quality_warp" else 120
                    _make_pc_run_fixture(
                        work_dir,
                        scene=sc_name,
                        driver=spec.driver,
                        total_frames=frames_n,
                        with_gpu_cost=True,
                        emit_fmod_ev=False,
                    )
                    return SimpleNamespace(returncode=0)

                selected = sweep.select_scenes(scenes_csv="GhostLevel,NamelessChurch,WhiteRoom")
                with mock.patch.object(sweep.ps.subprocess, "run", side_effect=fake_run):
                    sb = sweep.run_sweep(
                        mode="pc",
                        scenes=selected,
                        out_dir=Path("rel_out"),
                        radical_exe=Path("bin/radical.exe"),
                        game_dir=Path("game"),
                        game_assembly=Path("bin/GameAssembly.dll"),
                        schemas_dir=Path("schemas"),
                        shader_cache=Path("bin/shader-cache.bin"),
                        extra_env=["RADICAL_WINDOW=visible", "RADICAL_AUDIO=wasapi"],
                    )
            finally:
                os.chdir(orig_cwd)

            self.assertEqual(sb["status"], "PASS")
            self.assertEqual(len(observed), 3)
            for item in observed:
                cmd = item["cmd"]
                env = item["env"]
                self.assertTrue(Path(cmd[0]).is_absolute())
                for flag in ("--game", "--game-assembly", "--work", "--schemas"):
                    self.assertTrue(Path(cmd[cmd.index(flag) + 1]).is_absolute(), f"{flag} not absolute: {cmd}")
                self.assertTrue(Path(env["RADICAL_GPU_COST_SHADERS"]).is_absolute())
                if "RADICAL_INPUT_SCRIPT" in env:
                    self.assertTrue(Path(env["RADICAL_INPUT_SCRIPT"]).is_absolute())
                self.assertEqual(env["RADICAL_WINDOW"], "hidden")
                self.assertEqual(env["RADICAL_AUDIO"], "null")
                self.assertEqual(env["RUBINITE_FMOD_TRACE"], "1")
                if os.name == "nt":
                    self.assertEqual(item["creationflags"], subprocess.IDLE_PRIORITY_CLASS)

            # Even though RUBINITE_FMOD_TRACE=1 was set on PC, logs had no RUB_FMOD_EV lines -> must report None!
            for r in sb["scenes"]:
                self.assertIsNone(r["metrics"]["fmod_steals_per_sec"])
                self.assertIsNone(r["metrics"]["fmod_revives_per_sec"])
                self.assertIsNone(r["metrics"]["fmod_drops_total"])

            church_cmd = observed[1]["cmd"]
            church_env = observed[1]["env"]
            self.assertEqual(church_cmd[church_cmd.index("--frames") + 1], "20000")
            self.assertEqual(church_env["RADICAL_GAME_BENCH_AB"], "none:5:1")


class TestFailClosedCLI(unittest.TestCase):
    def test_vita_mode_without_host_exits_2(self):
        self.assertEqual(sweep.main(["--mode", "vita", "--tier", "quick"]), 2)

    def test_vita_mode_blank_host_exits_2(self):
        self.assertEqual(sweep.main(["--mode", "vita", "--host", "   ", "--tier", "quick"]), 2)

    def test_unknown_scene_exits_2(self):
        self.assertEqual(sweep.main(["--mode", "score", "--scenes", "NotARealBossScene"]), 2)

    def test_invalid_tier_exits_2(self):
        self.assertEqual(sweep.main(["--mode", "score", "--tier", "nonexistent-tier"]), 2)

    def test_transition_seconds_without_phase_seconds_exits_2(self):
        self.assertEqual(sweep.main(["--mode", "score", "--transition-seconds", "5", "--scenes", "BeastLevel"]), 2)

    def test_score_mode_missing_scene_inputs_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "empty_sweep"
            out_dir.mkdir()
            rc = sweep.main(["--mode", "score", "--out-dir", str(out_dir), "--scenes", "BeastLevel"])
            self.assertEqual(rc, 2)

    def test_vita_device_failed_invalid_host_exits_2_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = tmp_path / "radical"
            vc = fake_rad / "tools" / "vita-console"
            vc.mkdir(parents=True)
            (vc / "run.py").write_text("# stub\n", encoding="utf-8")
            (vc / "device.py").write_text(
                "class Failed(Exception): pass\n"
                "def wrapper_env(host):\n"
                "    raise Failed(f'refusing console {host!r}')\n",
                encoding="utf-8",
            )
            fake_vpk = tmp_path / "game.vpk"
            fake_vpk.write_bytes(b"PK")
            rc = sweep.main(
                [
                    "--mode",
                    "vita",
                    "--host",
                    "unlisted-host",
                    "--radical",
                    str(fake_rad),
                    "--vpk",
                    str(fake_vpk),
                    "--scenes",
                    "BeastLevel",
                ]
            )
            self.assertEqual(rc, 2)

    def test_vita_rejects_non_radical_env_and_screen_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = tmp_path / "radical"
            (fake_rad / "tools" / "vita-console").mkdir(parents=True)
            fake_vpk = tmp_path / "game.vpk"
            fake_vpk.write_bytes(b"PK")
            spec = sweep.MANIFEST_BY_NAME["GhostLevel"]
            with self.assertRaises(ValueError):
                sweep.build_vita_lock_command(
                    spec, "mock-vita-host", fake_vpk, tmp_path / "out", fake_rad, REPO_ROOT,
                    extra_env=["RUBINITE_FMOD_TRACE=1"],
                )
            with self.assertRaises(ValueError):
                sweep.build_vita_lock_command(
                    spec, "mock-vita-host", fake_vpk, tmp_path / "out", fake_rad, REPO_ROOT,
                    extra_env=["RADICAL_VITA_SCREEN=on"],
                )


class TestBootSeparationBenignErrorsAndMirrorRoom(unittest.TestCase):
    def test_bench_phases_excludes_boot_load_transitions_and_death_left_teardown(self):
        """Boot stalls (f36-39), transition stalls (t1/t2), and state=left quit teardown must not poison gameplay FPS."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "MasterLevel"
            rows = []
            # Total 650 frames:
            # - f0-99: boot/scene-load (f36=1800ms, f38=9800ms)
            # - f100-170: t1 transition (f120=2200ms)
            # - f170-320: p1 active combat (smooth 60 FPS)
            # - f320-390: t2 transition (f350=1500ms)
            # - f390-540: p2 active combat (smooth 60 FPS)
            # - f540-650: death d with state=left; terminal f649=1400ms (UnloadUnusedAssets on Quit)
            for f in range(650):
                f_ms = 16.68
                own = 9.0
                gw = 7.0
                if f == 36:
                    f_ms, own, gw = 1800.0, 1799.9, 0.1
                elif f == 38:
                    f_ms, own, gw = 9800.0, 9799.9, 0.1
                elif f == 120:
                    f_ms, own, gw = 2200.0, 2199.9, 0.1
                elif f == 350:
                    f_ms, own, gw = 1500.0, 1499.9, 0.1
                elif f == 649:
                    f_ms, own, gw = 1400.0, 1399.9, 0.1
                missed = max(0, int(round(f_ms / 16.683)) - 1)
                rows.append(
                    {
                        "frame": f,
                        "work_ms": round(own + gw, 2),
                        "frame_ms": round(f_ms, 2),
                        "device_draws": 110,
                        "gpu_wait_ms": round(gw, 2),
                        "disp_flips": 1,
                        "disp_vblanks": 1 + missed,
                        "disp_missed": missed,
                        "disp_max_ms": round(f_ms, 2),
                        "au_out_gaps": 1 if f == 125 else 0,  # transition gap, NOT active combat
                        "au_out_gap_ms": 2.0 if f == 125 else 0.0,
                        "au_start_delay_ms": 2100.0 if f == 120 else 10.0,
                        "cdram_used_mib": 60.0,
                        "kernel_cdram_free_mib": 24.0,
                    }
                )
            _write_frames_tsv(run_dir / "frames.tsv", rows)
            (run_dir / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I scene    LoadScene(21 'MasterLevel', mode=Single) -> handle 2 (1000 GameObjects, 100 scripts) [frame 38]",
                        "I script   RUB_BENCH_FIGHT init scene=MasterLevel phases",
                        "I script   RUB_BENCH_FIGHT scene GameStartup -> MasterLevel at f=38 rt=11.0",
                        "I script   RUB_PERF_SEG seg=1 scene=MasterLevel cut=phases kind=transition phase=t1 of=2 range=hp500-250 state=First frames=100-170 n=70 game_s=5.0 fps=20.0 p50=16.6 p99=2200.0 max=2200.0",
                        "I script   RUB_PERF_SEG seg=2 scene=MasterLevel cut=phases kind=phase phase=p1 of=2 range=hp500-250 state=First frames=170-320 n=150 game_s=30.0 fps=59.9 p50=16.6 p99=16.8 max=17.0",
                        "I script   RUB_PERF_SEG seg=3 scene=MasterLevel cut=phases kind=transition phase=t2 of=2 range=hp250-0 state=Final frames=320-390 n=70 game_s=5.0 fps=25.0 p50=16.6 p99=1500.0 max=1500.0",
                        "I script   RUB_PERF_SEG seg=4 scene=MasterLevel cut=phases kind=phase phase=p2 of=2 range=hp250-0 state=Final frames=390-540 n=150 game_s=30.0 fps=59.9 p50=16.6 p99=16.8 max=17.0",
                        "I Debug    RUB_BENCH_PHASE death: the level left for SceneTransition at f=650",
                        "I script   RUB_PERF_SEG seg=5 scene=MasterLevel cut=phases kind=death phase=d of=2 range=dead state=left frames=540-650 n=109 game_s=21.8 fps=59.9 p50=16.6 p99=16.8 max=17.0",
                        "I script   RUB_PERF_PHASES scene=MasterLevel phases=2 segments=5 n=549 p99=16.8 god=0 | p1(First) fps=59.9 p99=16.8 | p2(Final) fps=59.9 p99=16.8",
                        "W app      Application.Quit(0) [frame 649 Update]",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["MasterLevel"], run_dir, is_vita_log=True)
            m = res["metrics"]
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["severity"], "OK")
            self.assertGreater(m["worst_1s_fps"], 59.0)
            self.assertEqual(m["spikes_over_33ms_count"], 0)
            self.assertEqual(m["au_out_gaps_total"], 0)
            self.assertEqual(m["au_start_delay_ms_max"], 10.0)
            # Boot load and transitions are tracked separately for transparency
            self.assertEqual(m["boot_end_frame"], 100)
            self.assertAlmostEqual(m["boot_load_s"], 11.6, places=1)
            self.assertAlmostEqual(m["boot_max_frame_ms"], 9800.0, places=1)
            self.assertEqual(m["transition_spikes_over_33ms_count"], 2)
            self.assertLess(m["transition_worst_1s_fps"], 2.0)
            # Active ranges merged p2+d (with state=left last frame f649 excluded)
            self.assertEqual(m["active_frame_ranges"], [[170, 319], [390, 648]])
            # Death phase breakdown also excludes f649 teardown stall
            death_p = next(p for p in res["phases"] if p["kind"] == "death")
            self.assertGreater(death_p["fps"], 59.0)

    def test_bench_walk_nameless_church_excludes_boot_load_frames(self):
        """NamelessChurch must score ONLY its RUB_PERF_SEG active walk window, excluding f36-39 load stall."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "NamelessChurch"
            rows = []
            for f in range(520):
                f_ms = 12471.0 if f == 38 else (1854.0 if f == 36 else 16.68)
                own = f_ms - 0.1 if f in (36, 38) else 9.0
                gw = 0.1 if f in (36, 38) else 7.0
                missed = max(0, int(round(f_ms / 16.683)) - 1)
                rows.append(
                    {
                        "frame": f,
                        "work_ms": round(own + gw, 2),
                        "frame_ms": round(f_ms, 2),
                        "device_draws": 75,
                        "gpu_wait_ms": round(gw, 2),
                        "disp_flips": 1,
                        "disp_vblanks": 1 + missed,
                        "disp_missed": missed,
                        "disp_max_ms": round(f_ms, 2),
                        "au_out_gaps": 0,
                        "au_start_delay_ms": 106.7 if f == 183 else 12.0,
                        "cdram_used_mib": 40.0,
                        "kernel_cdram_free_mib": 42.0,
                    }
                )
            _write_frames_tsv(run_dir / "frames.tsv", rows)
            (run_dir / "radical.log").write_text(
                "\n".join(
                    [
                        "I host     startup ok",
                        "I scene    LoadScene(4 'NamelessChurch', mode=Additive) -> handle 3 (1000 GameObjects, 100 scripts) [frame 38]",
                        "I Debug    RUB_BENCH_FIGHT init scene=NamelessChurch ab=none seg=15s warmup=3s segments=1 quit=1",
                        "I Debug    RUB_PERF_SEG seg=1/1 scene=NamelessChurch cut=none state=ON frames=302-520 n=218 fps=59.94 mean=16.68 p50=16.67 p95=17.0 p99=17.2",
                        "I Debug    RUB_PERF_SUMMARY scene=NamelessChurch cut=none ON(n=218 mean=16.68)",
                        "I Debug    RUB_BENCH_FIGHT done, calling Application.Quit(0)",
                        "RESULT exit 0",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["NamelessChurch"], run_dir, is_vita_log=True)
            m = res["metrics"]
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["severity"], "OK")
            self.assertGreater(m["worst_1s_fps"], 59.0)
            self.assertEqual(m["spikes_over_33ms_count"], 0)
            self.assertEqual(m["measure_window"], [302, 519])
            self.assertEqual(m["boot_end_frame"], 302)
            self.assertGreater(m["boot_load_s"], 14.0)
            self.assertEqual(m["au_start_delay_ms_max"], 12.0)

    def test_benign_error_filter_is_narrow_and_preserves_genuine_errors(self):
        """Fresh-sandbox DataSaver + frame<=20 bench ObjectPooler.Start are ignored; genuine errors still trigger CRITICAL."""
        long_pc_datasaver = (
            "E Debug    [DataSaver] 讀取 GameData 主檔失敗，改讀備份：System.IO.FileNotFoundException: "
            "Could not find file 'C:\\very\\long\\windows\\worktree\\path\\"
            + ("segment\\" * 25)
            + "save1\\GameData.json'."
        )
        vita_datasaver_dir = (
            "E Debug    [DataSaver] 讀取 GameData 主檔失敗，改讀備份：System.IO.DirectoryNotFoundException: "
            "Could not find a part of the path 'ux0:data/radical-test/RUBI00001/Rubinite/Release/save0/GameData.json'."
        )
        pooler_f9 = (
            "E managed  exception in ObjectPooler.Start [frame 9 ObjectPooler.Start]: "
            "System.NullReferenceException: Object reference not set to an instance of an object."
        )
        stack_hdr = "E managed    managed stack:"
        pooler_f500 = (
            "E managed  exception in ObjectPooler.Start [frame 500 ObjectPooler.Start]: "
            "System.NullReferenceException: Object reference not set to an instance of an object."
        )
        datasaver_corrupt = (
            "E Debug    [DataSaver] 讀取 GameData 主檔失敗，改讀備份：System.IO.IOException: disk I/O error"
        )
        real_nre = (
            "E managed  exception in BossCore.Update [frame 300 BossCore.Update]: "
            "System.NullReferenceException: Object reference not set to an instance of an object."
        )

        # 1. Long Windows path truncated at 240 chars still matches when full log_lines is passed
        raw_errs = [{"line": 1, "text": long_pc_datasaver[:240]}]
        genuine, ignored = sweep.classify_runtime_errors(
            raw_errs, driver="quality_warp", log_lines=[long_pc_datasaver]
        )
        self.assertEqual(genuine, [])
        self.assertEqual(len(ignored), 1)
        self.assertEqual(ignored[0]["reason"], "fresh_sandbox_missing_gamedata")

        # 2. Bench run ignores DataSaver missing + pre-load GameStartup ObjectPooler f9 + its immediate stack header ONLY
        pooler_ctx = "I Debug    Try to load object pool by ActiveScene Name :GameStartup"
        empty_stack = "  (empty)"
        target_load = "I scene    LoadScene(9 'BeastLevel', mode=Additive) -> handle 3 (1000 GameObjects, 100 scripts) [frame 38]"
        bench_lines = [
            vita_datasaver_dir,
            pooler_ctx,
            pooler_f9,
            stack_hdr,
            empty_stack,
            target_load,
            real_nre,
            stack_hdr,
        ]
        bench_errs = [
            {"line": i + 1, "text": t[:240]}
            for i, t in enumerate(bench_lines)
            if t.startswith("E ")
        ]
        genuine, ignored = sweep.classify_runtime_errors(
            bench_errs, driver="bench_phases", scene="BeastLevel", log_lines=bench_lines
        )
        self.assertEqual(len(ignored), 3)
        self.assertEqual(len(genuine), 2)  # real_nre + its paired stack_hdr MUST NOT be ignored!
        self.assertIn("BossCore.Update", genuine[0]["text"])

        # 3. Late ObjectPooler.Start (f500), quality_warp ObjectPooler.Start (f9), and DataSaver IOException stay genuine!
        for drv, line in (
            ("bench_phases", pooler_f500),
            ("quality_warp", pooler_f9),
            ("quality_warp", datasaver_corrupt),
        ):
            lines_ctx = [pooler_ctx, line, stack_hdr, empty_stack]
            g, ig = sweep.classify_runtime_errors(
                [{"line": 2, "text": line}], driver=drv, scene="BeastLevel", log_lines=lines_ctx
            )
            self.assertEqual(len(g), 1, f"must NOT ignore {line!r} for driver={drv}")
            self.assertEqual(ig, [])

        # 4. End-to-end healthy quality_warp room (Garden) with benign DataSaver error scores OK/PASS!
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "Garden"
            _make_vita_run_fixture(
                run_dir,
                scene="Garden",
                driver="quality_warp",
                total_frames=2200,
                runtime_errors=(vita_datasaver_dir,),
            )
            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["Garden"], run_dir, is_vita_log=True)
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["severity"], "OK")
            self.assertEqual(res["metrics"]["runtime_error_count"], 0)
            self.assertEqual(res["metrics"]["benign_error_count"], 1)

    def test_missing_phase_segment_and_death_left_without_extra_frame_fail_or_keep_real_gap(self):
        """Astra P1 #1: missing p2 fails closed; state=left with hi-lo==n preserves real gap on final frame."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            beast_spec = sweep.MANIFEST_BY_NAME["BeastLevel"]

            # 1a. Missing p2 segment while RUB_PERF_PHASES claims phases=2 segments=2 -> MUST FAIL CLOSED!
            d_missing_p2 = tmp_path / "missing_p2"
            _make_vita_run_fixture(d_missing_p2, scene="BeastLevel", driver="bench_phases", total_frames=260)
            log_p = d_missing_p2 / "radical.log"
            lines_no_p2 = [
                l for l in log_p.read_text(encoding="utf-8").splitlines()
                if "phase=p2" not in l
            ]
            log_p.write_text("\n".join(lines_no_p2) + "\n", encoding="utf-8")
            ok, why = sweep.validate_completed_run(beast_spec, d_missing_p2, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("p2", why)
            with self.assertRaises(ValueError):
                sweep.score_scene_run(beast_spec, d_missing_p2, is_vita_log=True)

            # 1b. Duplicate or misordered segments -> MUST FAIL CLOSED!
            d_dup = tmp_path / "dup_seg"
            _make_vita_run_fixture(d_dup, scene="BeastLevel", driver="bench_phases", total_frames=260)
            dup_log = (d_dup / "radical.log").read_text(encoding="utf-8").replace("phase=p2", "phase=p1")
            (d_dup / "radical.log").write_text(dup_log, encoding="utf-8")
            ok, why = sweep.validate_completed_run(beast_spec, d_dup, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("duplicate", why)

            # 1c. state=left frames=250-260 n=10 (hi-lo == n, all 10 frames are real samples!)
            #     with an audio gap on f=259 -> MUST NOT trim f=259; gap MUST be caught!
            d_left_real = tmp_path / "death_left_real_gap"
            _make_vita_run_fixture(
                d_left_real,
                scene="BeastLevel",
                driver="bench_phases",
                total_frames=260,
                au_out_gaps_at=(259,),
            )
            left_log = (d_left_real / "radical.log").read_text(encoding="utf-8").replace(
                "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 god=0 "
                "| p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0",
                "I script   RUB_PERF_SEG seg=3 scene=BeastLevel cut=phases kind=death phase=d of=2 "
                "range=dead state=left frames=250-260 n=10 game_s=0.2 fps=59.9 p50=16.6 p99=16.8 max=17.0\n"
                "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=3 n=230 p99=35.0 god=0 "
                "| p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0",
            )
            (d_left_real / "radical.log").write_text(left_log, encoding="utf-8")
            res = sweep.score_scene_run(beast_spec, d_left_real, is_vita_log=True)
            self.assertEqual(res["metrics"]["au_out_gaps_total"], 1)
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["severity"], "CRITICAL")

    def test_truncated_bench_walk_range_fails_closed(self):
        """Astra P1 #2: truncated bench_walk frames=20-100 with n=220 (or summary mismatch) MUST fail closed."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            church_spec = sweep.MANIFEST_BY_NAME["NamelessChurch"]

            # 2a. frames=20-100 while n=220 (and audio gap at f=150) -> MUST FAIL CLOSED!
            d_trunc = tmp_path / "trunc_walk"
            _make_vita_run_fixture(
                d_trunc,
                scene="NamelessChurch",
                driver="bench_walk",
                total_frames=260,
                au_out_gaps_at=(150,),
            )
            log_txt = (d_trunc / "radical.log").read_text(encoding="utf-8").replace("frames=20-240", "frames=20-100")
            (d_trunc / "radical.log").write_text(log_txt, encoding="utf-8")
            ok, why = sweep.validate_completed_run(church_spec, d_trunc, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("inconsistent with n=220", why)
            with self.assertRaises(ValueError):
                sweep.score_scene_run(church_spec, d_trunc, is_vita_log=True)

            # 2b. frames=20-100 n=80 while RUB_PERF_SUMMARY claims ON(n=220) -> MUST FAIL CLOSED!
            d_sum_mismatch = tmp_path / "walk_sum_mismatch"
            _make_vita_run_fixture(
                d_sum_mismatch,
                scene="NamelessChurch",
                driver="bench_walk",
                total_frames=260,
                au_out_gaps_at=(150,),
            )
            log_txt2 = (d_sum_mismatch / "radical.log").read_text(encoding="utf-8").replace(
                "frames=20-240 n=220", "frames=20-100 n=80"
            )
            (d_sum_mismatch / "radical.log").write_text(log_txt2, encoding="utf-8")
            ok, why = sweep.validate_completed_run(church_spec, d_sum_mismatch, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("frame count mismatch", why)

    def test_benign_filters_reject_post_load_object_pooler_and_datasaver_bak_save_failed(self):
        """Astra P1 #3: post-load ObjectPooler.Start with BossCore stack & DataSaver .bak/save-failed MUST trigger CRITICAL."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 3a. ObjectPooler.Start NRE at f=15 AFTER BeastLevel loaded at f=12 with BossCore.Spawn() stack -> CRITICAL!
            d_pooler = tmp_path / "post_load_pooler"
            _make_vita_run_fixture(
                d_pooler,
                scene="BeastLevel",
                driver="bench_phases",
                total_frames=260,
                runtime_errors=(
                    "E managed  exception in ObjectPooler.Start [frame 15 ObjectPooler.Start]: "
                    "System.NullReferenceException: Object reference not set to an instance of an object.",
                    "E managed    managed stack:",
                    "  at BossCore.Spawn()",
                ),
            )
            res_pooler = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["BeastLevel"], d_pooler, is_vita_log=True)
            self.assertEqual(res_pooler["status"], "FAIL")
            self.assertEqual(res_pooler["severity"], "CRITICAL")
            self.assertGreaterEqual(res_pooler["metrics"]["runtime_error_count"], 2)
            self.assertEqual(res_pooler["metrics"]["benign_error_count"], 0)

            # 3b. Pre-load f=9 ObjectPooler.Start with GameStartup ctx BUT BossCore.Spawn() on stack -> STILL GENUINE!
            bad_stack_lines = [
                "I Debug    Try to load object pool by ActiveScene Name :GameStartup",
                "E managed  exception in ObjectPooler.Start [frame 9 ObjectPooler.Start]: "
                "System.NullReferenceException: Object reference not set to an instance of an object.",
                "E managed    managed stack:",
                "  at BossCore.Spawn()",
                "I scene    LoadScene(9 'BeastLevel', mode=Additive) -> handle 3 (100 GameObjects, 10 scripts) [frame 38]",
            ]
            g_bad, ig_bad = sweep.classify_runtime_errors(
                [{"line": 2, "text": bad_stack_lines[1]}, {"line": 3, "text": bad_stack_lines[2]}],
                driver="bench_phases",
                scene="BeastLevel",
                log_lines=bad_stack_lines,
            )
            self.assertEqual(len(g_bad), 2)
            self.assertEqual(ig_bad, [])

            # 3c. DataSaver save failed on GameData.json.bak -> MUST NOT be ignored!
            d_bak = tmp_path / "datasaver_bak"
            _make_vita_run_fixture(
                d_bak,
                scene="Garden",
                driver="quality_warp",
                total_frames=2200,
                runtime_errors=(
                    "E Debug    [DataSaver] save failed System.IO.FileNotFoundException: "
                    "Could not find file 'save0/GameData.json.bak'.",
                ),
            )
            res_bak = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["Garden"], d_bak, is_vita_log=True)
            self.assertEqual(res_bak["status"], "FAIL")
            self.assertEqual(res_bak["severity"], "CRITICAL")
            self.assertEqual(res_bak["metrics"]["runtime_error_count"], 1)
            self.assertEqual(res_bak["metrics"]["benign_error_count"], 0)

    def test_fmod_boundary_event_uses_one_based_framecount_to_zero_based_tsv_alignment(self):
        """Astra P2 #4: RUB_FMOD_EV f=130 (1-based Time.frameCount) belongs to TSV frame 129 inside p1 [20, 130)."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "BeastLevel"
            _make_vita_run_fixture(
                run_dir,
                scene="BeastLevel",
                driver="bench_phases",
                total_frames=260,
            )
            # Append a single voice-dropped event at 1-based Time.frameCount=130 (TSV frame 129 = last frame of p1 [20, 130)).
            log_p = run_dir / "radical.log"
            log_txt = log_p.read_text(encoding="utf-8").replace(
                "RESULT exit 0",
                "I script   RUB_FMOD_EV f=130 voice dropped (t=2 gain 0.5000, 16 busy)\nRESULT exit 0",
            )
            log_p.write_text(log_txt, encoding="utf-8")

            res = sweep.score_scene_run(sweep.MANIFEST_BY_NAME["BeastLevel"], run_dir, is_vita_log=True)
            self.assertEqual(res["metrics"]["fmod_drops_total"], 1)
            self.assertTrue(res["metrics"]["audio_storm"])
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["severity"], "CRITICAL")

    def test_astra_rereview_edge_cases_summaries_teardown_boundary_missing_row_and_load_frame(self):
        """Regression tests for all 4 Astra re-review edge cases (summaries, teardown digits, missing TSV row, load frame)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            beast_spec = sweep.MANIFEST_BY_NAME["BeastLevel"]
            church_spec = sweep.MANIFEST_BY_NAME["NamelessChurch"]

            # 1a. Truncated RUB_PERF_PHASES omitting p2 from phase list (despite phases=2 / of=2) -> FAIL CLOSED!
            full_phases_line = (
                "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 god=0 "
                "| p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0"
            )
            d_trunc_sum = tmp_path / "trunc_phases_summary"
            _make_vita_run_fixture(d_trunc_sum, scene="BeastLevel", driver="bench_phases", total_frames=260)
            tlog = (d_trunc_sum / "radical.log").read_text(encoding="utf-8").replace(
                full_phases_line,
                "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 god=0 | p1(First) fps=59.9 p99=18.0",
            )
            (d_trunc_sum / "radical.log").write_text(tlog, encoding="utf-8")
            ok, why = sweep.validate_completed_run(beast_spec, d_trunc_sum, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("p2", why)

            # 1b. Truncated RUB_PERF_PHASES omitting phases=/segments=/n=, truncated before `|`,
            #     truncated after `| p2(`, or duplicating `phases=1 phases=2` -> ALL FAIL CLOSED!
            for label, bad_line, expected_err in (
                (
                    "bare_phases_summary",
                    "I script   RUB_PERF_PHASES scene=BeastLevel",
                    "missing phases=",
                ),
                (
                    "trunc_before_pipe",
                    "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 god=0",
                    "missing '| p1(...)' phase list",
                ),
                (
                    "trunc_after_p2_open",
                    "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 god=0 | p1(First) fps=59.9 p99=18.0 | p2(",
                    "malformed/truncated RUB_PERF_PHASES phase entry",
                ),
                (
                    "dup_header_phases",
                    "I script   RUB_PERF_PHASES scene=BeastLevel phases=1 phases=2 segments=2 n=220 p99=35.0 god=0 | p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0",
                    "duplicate header key(s) phases",
                ),
                (
                    "dup_header_p99_god",
                    "I script   RUB_PERF_PHASES scene=BeastLevel phases=2 segments=2 n=220 p99=35.0 p99=10.0 god=0 god=1 | p1(First) fps=59.9 p99=18.0 | p2(Final) fps=40.0 p99=36.0",
                    "duplicate header key(s) p99, god",
                ),
            ):
                d_bad = tmp_path / label
                _make_vita_run_fixture(d_bad, scene="BeastLevel", driver="bench_phases", total_frames=260)
                blog = (d_bad / "radical.log").read_text(encoding="utf-8").replace(full_phases_line, bad_line)
                (d_bad / "radical.log").write_text(blog, encoding="utf-8")
                ok, why = sweep.validate_completed_run(beast_spec, d_bad, is_vita=True)
                self.assertFalse(ok, f"{label} should fail closed")
                self.assertIn(expected_err, why, f"{label}: unexpected reason {why!r}")

            # 1c. Duplicated or malformed ON(n=...) in bench_walk RUB_PERF_SUMMARY -> ALL FAIL CLOSED!
            for label, bad_on, expected_err in (
                ("dup_walk_block", "ON(n=220 mean=16.50) ON(n=220 mean=16.50)", "duplicate ON"),
                ("missing_n_walk", "ON(mean=16.50)", "malformed/missing n="),
                ("mean_eq_n_spoof", "ON(mean=n=220 p50=16.50)", "malformed/missing n="),
                ("dup_n_walk_adjacent", "ON(n=220 n=1 mean=16.50)", "duplicate key(s) n"),
                ("dup_n_walk_oops", "ON(n=220 n=oops mean=16.50)", "duplicate key(s) n"),
                ("nonint_n_walk", "ON(n=oops mean=16.50)", "malformed/missing n="),
            ):
                d_w = tmp_path / label
                _make_vita_run_fixture(d_w, scene="NamelessChurch", driver="bench_walk", total_frames=260)
                wlog = (d_w / "radical.log").read_text(encoding="utf-8").replace(
                    "ON(n=220 mean=16.50 p50=16.50 p95=16.60)",
                    bad_on,
                )
                (d_w / "radical.log").write_text(wlog, encoding="utf-8")
                ok, why = sweep.validate_completed_run(church_spec, d_w, is_vita=True)
                self.assertFalse(ok, f"{label} should fail closed")
                self.assertIn(expected_err, why, f"{label}: unexpected reason {why!r}")

            # 2. Exact numeric boundary on teardown matching: `stopping after frame 2590` MUST NOT match frame 259!
            seg_259 = {"kind": "death", "state": "left", "lo": 250, "hi": 260, "n_int": 9}
            self.assertFalse(
                sweep._is_death_left_teardown_frame(seg_259, "I player Application.Quit was called: stopping after frame 2590\n")
            )
            self.assertFalse(
                sweep._is_death_left_teardown_frame(seg_259, "W app Application.Quit(0) [frame 2590 Update]\n")
            )
            self.assertTrue(
                sweep._is_death_left_teardown_frame(seg_259, "I player Application.Quit was called: stopping after frame 259, as Unity would\n")
            )

            # 3. Missing single row 129 in frames.tsv with RUB_FMOD_EV f=130 drop -> MUST FAIL CLOSED!
            d_drop_row = tmp_path / "missing_row_129"
            _make_vita_run_fixture(d_drop_row, scene="BeastLevel", driver="bench_phases", total_frames=260)
            tsv_lines = (d_drop_row / "frames.tsv").read_text(encoding="utf-8").splitlines()
            filtered_tsv = [l for l in tsv_lines if not l.startswith("129\t")]
            (d_drop_row / "frames.tsv").write_text("\n".join(filtered_tsv) + "\n", encoding="utf-8")
            log_130 = (d_drop_row / "radical.log").read_text(encoding="utf-8").replace(
                "RESULT exit 0",
                "I script   RUB_FMOD_EV f=130 voice dropped (t=2 gain 0.5000, 16 busy)\nRESULT exit 0",
            )
            (d_drop_row / "radical.log").write_text(log_130, encoding="utf-8")
            ok, why = sweep.validate_completed_run(beast_spec, d_drop_row, is_vita=True)
            self.assertFalse(ok)
            self.assertIn("phase p1", why)
            with self.assertRaises(ValueError):
                sweep.score_scene_run(beast_spec, d_drop_row, is_vita_log=True)

            # 4a. _find_target_scene_first_load MUST capture [frame 12] from LoadScene even before/after NRE!
            #     An f=15 NRE preceding LoadScene [frame 12] MUST be rejected (err_frame=15 >= load_frame=12)!
            lines_order_flip = [
                "I Debug    Try to load object pool by ActiveScene Name :GameStartup",
                "E managed  exception in ObjectPooler.Start [frame 15 ObjectPooler.Start]: "
                "System.NullReferenceException: Object reference not set to an instance of an object.",
                "E managed    managed stack:",
                "  (empty)",
                "I scene    LoadScene(9 'BeastLevel', mode=Single) -> handle 2 (1000 GameObjects, 100 scripts) [frame 12]",
            ]
            load_ln, load_fr = sweep._find_target_scene_first_load(lines_order_flip, "BeastLevel")
            self.assertEqual(load_ln, 5)
            self.assertEqual(load_fr, 12)
            g_flip, ig_flip = sweep.classify_runtime_errors(
                [{"line": 2, "text": lines_order_flip[1]}, {"line": 3, "text": lines_order_flip[2]}],
                driver="bench_phases",
                scene="BeastLevel",
                log_lines=lines_order_flip,
            )
            self.assertEqual(len(g_flip), 2)
            self.assertEqual(ig_flip, [])

            # 4b. Bench scene-change marker at f=12 (without engine LoadScene line) also blocks post-load f=15 NRE!
            lines_bench_arrow = [
                "I script   RUB_BENCH_FIGHT scene GameStartup -> BeastLevel at f=12 rt=0.5",
                "I Debug    Try to load object pool by ActiveScene Name :GameStartup",
                "E managed  exception in ObjectPooler.Start [frame 15 ObjectPooler.Start]: "
                "System.NullReferenceException: Object reference not set to an instance of an object.",
                "E managed    managed stack:",
                "  (empty)",
            ]
            load_ln2, load_fr2 = sweep._find_target_scene_first_load(lines_bench_arrow, "BeastLevel")
            self.assertEqual(load_ln2, 1)
            self.assertEqual(load_fr2, 11)
            g_arr, ig_arr = sweep.classify_runtime_errors(
                [{"line": 3, "text": lines_bench_arrow[2]}, {"line": 4, "text": lines_bench_arrow[3]}],
                driver="bench_phases",
                scene="BeastLevel",
                log_lines=lines_bench_arrow,
            )
            self.assertEqual(len(g_arr), 2)
            self.assertEqual(ig_arr, [])

    def test_sustained_low_fps_boss_outranks_high_fps_boss_with_single_audio_delay(self):
        """A capped au_start_delay weight ensures 45 FPS combat + audio gaps outranks 59 FPS + 1.5s first-decode delay."""
        low_fps_score, _ = sweep._compute_severity_score(
            {
                "worst_1s_fps": 31.5,
                "worst_phase_fps": 44.6,
                "own_work_p90_ms": 24.1,
                "spikes_over_33ms_count": 21,
                "au_out_gaps_total": 4,
                "au_start_delay_ms_max": 427.0,
                "red_flag_window_count": 200,
            },
            preflight_failed=True,
        )
        high_fps_delay_score, _ = sweep._compute_severity_score(
            {
                "worst_1s_fps": 45.0,
                "worst_phase_fps": 58.2,
                "own_work_p90_ms": 16.3,
                "spikes_over_33ms_count": 17,
                "au_out_gaps_total": 0,
                "au_start_delay_ms_max": 1493.0,
                "red_flag_window_count": 50,
            },
            preflight_failed=True,
        )
        self.assertGreater(low_fps_score, high_fps_delay_score)


if __name__ == "__main__":
    unittest.main()
