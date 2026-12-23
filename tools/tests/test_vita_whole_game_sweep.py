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

    log_lines = [f"I host     startup ok scene={scene}"]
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
        if transition_only:
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=transition phase=t1 of=2 "
                "range=hp360-180 state=First frames=20-80 n=60 game_s=5.0 fps=59.9 p50=16.6 p99=18.0 max=19.0"
            )
        else:
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=phase phase=p1 of=2 "
                "range=hp360-180 state=First frames=20-130 n=110 game_s=30.0 fps=59.9 p50=16.6 p99=18.0 max=19.0"
            )
            log_lines.append(
                f"I script   RUB_PERF_SEG seg=2 scene={scene} cut=phases kind=phase phase=p2 of=2 "
                "range=hp180-0 state=Final frames=140-250 n=110 game_s=30.0 fps=40.0 p50=24.0 p99=36.0 max=42.0"
            )
            log_lines.append(f"I script   RUB_PERF_PHASES scene={scene} phases=2 segments=2 n=220 p99=35.0 god=0")
    elif driver == "bench_walk":
        log_lines.append(f"I script   RUB_BENCH_FIGHT init scene={scene} ab=none seg=15s warmup=3s segments=1 quit=1")
        log_lines.append(
            f"I script   RUB_PERF_SEG seg=1/1 scene={scene} cut=none state=ON frames=20-240 n=220 "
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
) -> None:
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
        f"I host     startup ok scene={scene}",
        "I audio    decoded once: 10 clips, 1.00 of 12.00 MiB held, in 10.0 ms; 0 left out, 0 failed, 0 let go",
    ]
    if driver == "bench_phases":
        log_lines.extend(
            [
                f"I script   RUB_BENCH_FIGHT init scene={scene} phases",
                f"I script   RUB_PERF_SEG seg=1 scene={scene} cut=phases kind=phase phase=p1 of=1 "
                f"range=hp200-0 state=StageOne frames=20-{total_frames - 10} n={total_frames - 30} "
                "game_s=30.0 fps=59.9 p50=5.5 p99=6.0 max=7.0",
                f"I script   RUB_PERF_PHASES scene={scene} phases=1 segments=1 n={total_frames - 30} p99=6.0 god=0",
            ]
        )
    elif driver == "bench_walk":
        log_lines.extend(
            [
                f"I script   RUB_BENCH_FIGHT init scene={scene} ab=none seg=5s warmup=1s segments=1 quit=1",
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
    log_lines.append("RESULT exit 0")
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

        # Verify quality_warp rooms run to traversal window (no premature WARP_QUIT_AFTER)
        for spec in sweep.SCENE_MANIFEST:
            if spec.driver == "quality_warp":
                env = sweep.scene_driver_env(spec, target_mode="vita")
                self.assertNotIn("RADICAL_GAME_WARP_QUIT_AFTER", env)
                self.assertIsNotNone(spec.measure_window)
                if spec.pad_script:
                    self.assertEqual(spec.frames, 2200)
                    self.assertEqual(spec.measure_window, (1600, 2199))

        # Verify NamelessChurch has Vita 15s/3000f vs PC 5s/20000f budgets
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
                # Ensure ZERO RUBINITE_* keys appear in any Vita command
                for tok in cmd:
                    self.assertFalse(tok.startswith("RUBINITE_"), f"{sc.scene}: forbidden non-RADICAL env {tok!r}")

                sep = cmd.index("--")
                # After `--`: [python, -I, run.py, --host, ...]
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

            # 1. Worst: GhostLevel (sub-55 FPS in P2, >33ms spikes, audio gap + FMOD steal storm + decode eviction,
            #    low CDRAM 8.5 MiB + texture spill, high draws & buffer writes mean)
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

            # 2. Error + shader miss: MasterLevel
            _make_vita_run_fixture(
                runs / "MasterLevel" / "20261223-101000-console",
                scene="MasterLevel",
                driver="bench_phases",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                runtime_errors=("E script   NullReferenceException: boom",),
                shader_misses=2,
            )

            # 3. Medium bottleneck: PlagueRootLevel (~45 FPS in P2)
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

            # 4. Cleanest: NamelessChurch (steady 60 FPS, NO FMOD trace/decode/tex_spill lines -> None/n/a)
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

            # Absent FMOD trace, decode_cache, and tex_spill must report None (not 0)!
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
        """Overlapping 1s windows must merge to exact (max_end_ms - min_start_ms)/1000, not summed."""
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
            for k in range(21)  # 21 overlapping 1.025s windows spanning 1000ms .. 2525ms -> exact 1.525s
        ]
        eps = sweep._merge_frame_episodes(windows, min_key="fps")
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["start_frame"], 100)
        self.assertEqual(eps[0]["end_frame"], 160)
        self.assertEqual(eps[0]["window_count"], 21)
        self.assertAlmostEqual(eps[0]["duration_s"], 1.525, places=3)

    def test_failing_draw_spike_scene_never_ok_and_ranks_above_pass_scene(self):
        """A 720-draw spike failing preflight_sweep MUST NOT be OK and MUST rank above PASS scenes."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "draw_rank"
            runs = out_dir / "runs"

            # Scene A: 60 FPS steady, but 3 frames hit 720 draws (> 650 max threshold -> preflight FAIL!)
            _make_vita_run_fixture(
                runs / "BeastLevel" / "20261223-100000-console",
                scene="BeastLevel",
                driver="bench_phases",
                p1_frame_ms=16.68,
                p2_frame_ms=16.68,
                draws=120,
                spike_draws_frames={150: 720, 151: 720, 152: 720},
            )
            # Scene B: PASS with 120 draws and steady 60 FPS, slightly higher own_work p90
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
        """quality_warp room ignores GameStartup intro frames and scores f1600-2199."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "WhiteRoom"
            rows = []
            for f in range(2200):
                # Slow intro frame at f500 (should be ignored), smooth traversal at f1600-2199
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


class TestStrictValidationAndResume(unittest.TestCase):
    def test_rejects_wrong_scene_transition_only_corrupt_and_result_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ghost_spec = sweep.MANIFEST_BY_NAME["GhostLevel"]

            # 1. Wrong scene (BeastLevel logged under GhostLevel)
            d_wrong = tmp_path / "wrong_scene"
            _make_vita_run_fixture(d_wrong, scene="BeastLevel", driver="bench_phases")
            ok, why = sweep.validate_completed_run(ghost_spec, d_wrong)
            self.assertFalse(ok)
            self.assertIn("scene mismatch", why)
            self.assertIsNone(sweep.is_scene_run_complete(ghost_spec, d_wrong))

            # 2. Transition-only segments (no kind=phase, no RUB_PERF_PHASES)
            d_trans = tmp_path / "transition_only"
            _make_vita_run_fixture(d_trans, scene="GhostLevel", driver="bench_phases", transition_only=True)
            ok, why = sweep.validate_completed_run(ghost_spec, d_trans)
            self.assertFalse(ok)
            self.assertIn("RUB_PERF_PHASES", why)

            # 3. RESULT exit 1
            d_rc1 = tmp_path / "exit1"
            _make_vita_run_fixture(d_rc1, scene="GhostLevel", driver="bench_phases", result_exit=1)
            ok, why = sweep.validate_completed_run(ghost_spec, d_rc1)
            self.assertFalse(ok)
            self.assertIn("RESULT exit 1", why)

            # 4. Corrupt frames.tsv (NaN value)
            d_bad = tmp_path / "corrupt"
            _make_vita_run_fixture(d_bad, scene="GhostLevel", driver="bench_phases")
            (d_bad / "frames.tsv").write_text("frame\twork_ms\n0\tNaN\n", encoding="utf-8")
            ok, why = sweep.validate_completed_run(ghost_spec, d_bad)
            self.assertFalse(ok)
            self.assertIn("invalid frames.tsv", why)

            # 5. Premature quality_warp ending before traversal window
            d_early_room = tmp_path / "early_room"
            _make_vita_run_fixture(d_early_room, scene="WhiteRoom", driver="quality_warp", total_frames=400)
            ok, why = sweep.validate_completed_run(sweep.MANIFEST_BY_NAME["WhiteRoom"], d_early_room)
            self.assertFalse(ok)
            self.assertIn("before measurement window", why)

    def test_resume_skips_valid_and_reruns_wrong_scene(self):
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

            # Valid BeastLevel -> should be skipped
            _make_pc_run_fixture(out_dir / "runs" / "BeastLevel", scene="BeastLevel", driver="bench_phases", with_gpu_cost=False)
            # Wrong-scene BeastLevel inside GhostLevel dir -> MUST NOT resume, MUST re-run!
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


class TestMockedVitaEarlyQuitAndSafety(unittest.TestCase):
    def _make_fake_radical(self, root: Path) -> Path:
        vc = root / "tools" / "vita-console"
        vc.mkdir(parents=True)
        (vc / "lock.py").write_text("# stub\n", encoding="utf-8")
        (vc / "run.py").write_text("# stub\n", encoding="utf-8")
        (vc / "device.py").write_text("# stub\n", encoding="utf-8")
        return root

    def test_vita_accepts_clean_early_bench_quit_and_rejects_real_crash_and_stale_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            out_dir = tmp_path / "vita_out"

            # Pre-seed a STALE completed run under PlagueRootLevel before launch to prove failed launch never reuses it!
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
                    # Clean early quit: Application.Quit(0) at 5450 < frames_arg -> MUST PASS!
                    _make_vita_run_fixture(
                        scene_out / "20261223-120000-console",
                        scene="GhostLevel",
                        driver="bench_phases",
                    )
                    return SimpleNamespace(
                        returncode=1,
                        stdout=f"FAIL: the icall report says 5450 frames completed, not {frames_arg}\n",
                    )
                if scene_name == "BeastLevel":
                    # Real crash -> MUST FAIL!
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
                    # Failed launch produced NO fresh directory -> MUST NOT reuse 20261222-090000-console!
                    return SimpleNamespace(
                        returncode=1,
                        stdout=f"FAIL: the icall report says 5450 frames completed, not {frames_arg}\n",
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
                # Rest call fails with exit 75 (lock held / console unreachable)
                return SimpleNamespace(returncode=75, stdout="")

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

    def test_vita_rests_screen_off_even_on_interrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_rad = self._make_fake_radical(tmp_path / "radical")
            fake_vpk = tmp_path / "radical_vita_game.vpk"
            fake_vpk.write_bytes(b"PK\x03\x04")
            fake_dev = SimpleNamespace(wrapper_env=mock.Mock(return_value={"VITA_DEVICE_LOCK": "lock-1"}))
            calls: list[list[str]] = []

            def flaky(cmd, **kwargs):
                calls.append(list(cmd))
                if "--out" in cmd:
                    raise KeyboardInterrupt("abort")
                return SimpleNamespace(returncode=0, stdout="")

            with mock.patch.object(sweep.subprocess, "run", side_effect=flaky):
                with self.assertRaises(KeyboardInterrupt):
                    sweep.run_sweep(
                        mode="vita",
                        scenes=sweep.select_scenes(scenes_csv="GhostLevel"),
                        out_dir=tmp_path / "out",
                        radical_root=fake_rad,
                        host="mock-vita-host",
                        vpk=fake_vpk,
                        device_mod=fake_dev,
                    )

            self.assertEqual(len(calls), 2)
            self.assertIn("screen='off'", " ".join(calls[1]))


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
                    _make_pc_run_fixture(work_dir, scene=sc_name, driver=spec.driver, total_frames=frames_n, with_gpu_cost=True)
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
                # Every path passed to radical.exe MUST be absolute (survives chdir into work_dir)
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

            # NamelessChurch PC budget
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


if __name__ == "__main__":
    unittest.main()
