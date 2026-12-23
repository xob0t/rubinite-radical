"""Unit tests for tools/preflight_sweep.py (synthetic fixtures; no game install or Vita hardware required).

    python -I -m unittest discover -s tools/tests -p "test_preflight_sweep.py" -v
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preflight_sweep as ps  # noqa: E402


def _find_radical_audit_icalls() -> Path | None:
    """Locate Radical's tools/audit_icalls.py via RADICAL_ROOT or standard sibling/projects layout."""
    env_root = os.environ.get("RADICAL_ROOT") or os.environ.get("RADICAL")
    if env_root:
        cand = Path(env_root) / "tools" / "audit_icalls.py"
        if cand.is_file():
            return cand
    repo = Path(__file__).resolve().parents[2]
    for parent in repo.parents:
        for base in (parent / "radical", parent / "projects" / "radical"):
            cand = base / "tools" / "audit_icalls.py"
            if cand.is_file():
                return cand
    return None


def _write_frames_tsv(path: Path, rows: list[dict[str, float | int | str]]) -> None:
    cols = list(rows[0].keys())
    lines = ["\t".join(cols)]
    for r in rows:
        lines.append("\t".join(str(r[c]) for c in cols))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_gpu_cost_tsv(path: Path, rows: list[dict]) -> None:
    cols = ["frame", "est_ms", "draws", "mpx_default", "top"]
    lines = ["\t".join(cols)]
    for r in rows:
        lines.append("\t".join(str(r.get(c, "")) for c in cols))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_detailed_scene_image(width: int = 240, height: int = 136) -> Image.Image:
    """Create a synthetic crisp game-like image with gradient background + sharp character silhouette."""
    yy, xx = np.mgrid[0:height, 0:width]
    r = np.clip(60 + (xx * 110) // max(1, width), 0, 255).astype(np.uint8)
    g = np.clip(50 + (yy * 100) // max(1, height), 0, 255).astype(np.uint8)
    b = np.clip(80 + ((xx + yy) * 60) // max(1, width + height), 0, 255).astype(np.uint8)
    img = Image.fromarray(np.stack([r, g, b], axis=2), mode="RGB")
    draw = ImageDraw.Draw(img)
    draw.ellipse([85, 22, 155, 114], fill=(235, 225, 210), outline=(20, 15, 25), width=2)
    draw.polygon([(120, 18), (95, 68), (145, 68)], fill=(210, 45, 65), outline=(10, 10, 15))
    for i in range(0, 48, 4):
        draw.line([(92 + i, 74), (92 + i, 104)], fill=(30, 25, 40), width=1)
    draw.rectangle([4, 4, 28, 24], fill=(240, 200, 70), outline=(15, 15, 15), width=2)
    return img


class TestRollingWindowPerfAndAudio(unittest.TestCase):
    def test_one_second_spike_fails_even_when_whole_run_average_passes(self):
        """A 50-frame (1s) combat spike in a 600-frame run MUST fail even though whole-run mean passes."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "boss_spike"
            run_dir.mkdir()
            frame_rows = []
            gpu_rows = []
            for f in range(600):
                in_spike = 300 <= f < 350
                frame_rows.append({
                    "frame": f,
                    "work_ms": 18.5 if in_spike else 4.2,
                    "device_draws": 720 if in_spike else 120,
                    "au_out_gaps": 0,
                })
                gpu_rows.append({
                    "frame": f,
                    "est_ms": 26.4 if in_spike else 6.5,
                    "draws": 720 if in_spike else 120,
                    "mpx_default": 0.0,
                    "top": "Shader Graphs/Fire#0 @Main Camera 2100kpx 22.1ms" if in_spike else "Sprites/Default#0 1.2ms",
                })
            _write_frames_tsv(run_dir / "frames.tsv", frame_rows)
            _write_gpu_cost_tsv(run_dir / "gpu-cost.tsv", gpu_rows)

            log_lines = ["I host     startup ok"]
            for i in range(8):
                log_lines.append(
                    f"I script   RUB_FMOD_EV f={310 + i * 3} voice stolen from event:/SFX/Hit (t=3 0.1 < t=2 0.9)"
                )
            for i in range(6):
                log_lines.append(
                    f"I script   RUB_FMOD_EV f={312 + i * 3} voice revived event:/AMB/Wind pl=0 sample=0"
                )
            log_lines.extend([
                "I profile  frame 325: 18.5 ms of work; 15.0 ms in timed scopes, 3.5 ms outside them; 2 counters, by self time:",
                "I profile     6.40 ms self     6.40 ms total     120 calls  UnityEngine.Physics2D::OverlapCollider_Injected(System.IntPtr)",
                "I profile     4.20 ms self     4.20 ms total       1 calls  render: scene_particles",
                "I audio    decoded once: 40 clips, 5.20 of 12.00 MiB held, in 120.0 ms; 0 left out, 0 failed, 0 let go",
            ])
            (run_dir / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

            res = ps.evaluate_perf_run(run_dir, label="boss-spike", window_frames=50, warmup_frames=10)

            self.assertLess(res["whole_run"]["mean_device_draws"], 200.0)
            self.assertLess(res["whole_run"]["mean_gpu_est_ms"], 9.0)
            self.assertLess(res["whole_run"]["mean_work_ms"], 6.0)

            self.assertEqual(res["status"], "FAIL")
            self.assertGreater(res["red_flag_window_count"], 0)
            all_reasons = " ".join(r for w in res["red_flag_windows"] for r in w["reasons"])
            for tok in (
                "device_draws_p90",
                "gpu_est_ms_p90",
                "work_ms_p90",
                "fmod_steals/s",
                "fmod_revives/s",
                "OverlapCollider/f",
                "particles_ms/f",
            ):
                self.assertIn(tok, all_reasons)

    def test_60fps_real_time_stride1_catches_six_steals_in_one_real_second(self):
        """6 steals across 55 frames at 60 fps (0.917s real elapsed) MUST exceed 5.0 steals/s."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "vita_60fps"
            run_dir.mkdir()
            rows = [
                {
                    "frame": f,
                    "work_ms": 8.0,
                    "frame_ms": 16.67,
                    "device_draws": 150,
                    "au_out_gaps": 0,
                    "disp_missed": 0,
                    "cdram_used_mib": 12.0,
                }
                for f in range(180)
            ]
            _write_frames_tsv(run_dir / "frames.tsv", rows)
            # Place 6 steals spanning frames 60..114 (55 frames * 16.67ms = 0.917s < 1.0s!)
            log_lines = ["I host     startup ok"]
            for fr in (60, 71, 82, 93, 104, 114):
                log_lines.append(
                    f"I script   RUB_FMOD_EV f={fr} voice stolen from event:/SFX/Slash (t=3 0.1 < t=2 0.8)"
                )
            (run_dir / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

            res = ps.evaluate_perf_run(run_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(res["status"], "FAIL")
            self.assertGreater(res["worst_window"]["fmod_steals_per_sec"], 5.0)
            # Unavailable GPU cost and profile TSV must report None / "unavailable", NOT 0.0!
            self.assertIsNone(res["worst_window"]["gpu_est_ms_p90"])
            self.assertIsNone(res["whole_run"]["mean_gpu_est_ms"])
            self.assertEqual(res["profile_source"], "unavailable")
            self.assertIsNone(res["profile_tsv_rates"]["property_to_id_per_f"])

            # 5 trailing steals in the last 0.90s at 60 fps MUST be normalized to 5.0/s (PASS, NOT 5/0.90 = 5.55/s!)
            tail_dir = Path(tmp) / "vita_tail5"
            tail_dir.mkdir()
            _write_frames_tsv(tail_dir / "frames.tsv", rows)
            tail_log = ["I host     startup ok"]
            for fr in (128, 140, 152, 164, 176):
                tail_log.append(
                    f"I script   RUB_FMOD_EV f={fr} voice stolen from event:/SFX/Slash (t=3 0.1 < t=2 0.8)"
                )
            (tail_dir / "radical.log").write_text("\n".join(tail_log) + "\n", encoding="utf-8")
            tail_res = ps.evaluate_perf_run(tail_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(tail_res["status"], "PASS")
            self.assertLessEqual(tail_res["worst_window"]["fmod_steals_per_sec"], 5.0)

            # Fixed-dt headless PC run with unpaced wall frame_ms (~1.5 ms) uses simulated 50 Hz time, NOT wall frame_ms!
            pc_dir = Path(tmp) / "pc_fixed_dt"
            pc_dir.mkdir()
            pc_rows = [
                {"frame": f, "work_ms": 1.4, "frame_ms": 1.5, "device_draws": 100, "au_out_gaps": 0}
                for f in range(150)
            ]
            _write_frames_tsv(pc_dir / "frames.tsv", pc_rows)
            pc_log = ["I host     startup ok"]
            # 4 steals across 50 simulated frames (1.0s at 50 Hz) -> 4.0/s <= 5.0 (PASS, NOT 4/0.075s = 53.3/s!)
            for fr in (50, 65, 80, 95):
                pc_log.append(
                    f"I script   RUB_FMOD_EV f={fr} voice stolen from event:/SFX/Slash (t=3 0.1 < t=2 0.8)"
                )
            (pc_dir / "radical.log").write_text("\n".join(pc_log) + "\n", encoding="utf-8")
            pc_res = ps.evaluate_perf_run(pc_dir, window_frames=50, warmup_frames=10, is_vita_log=False)
            self.assertEqual(pc_res["status"], "PASS")
            self.assertAlmostEqual(pc_res["worst_window"]["fmod_steals_per_sec"], 4.0)

            # Fixed-dt shorter window (--window-frames 25 at 50 Hz = 0.50s): 5 steals in 25 frames = 10.0/s -> FAIL!
            pc25_dir = Path(tmp) / "pc_fixed_dt_25"
            pc25_dir.mkdir()
            _write_frames_tsv(pc25_dir / "frames.tsv", pc_rows)
            pc25_log = ["I host     startup ok"]
            for fr in (50, 55, 60, 65, 70):
                pc25_log.append(
                    f"I script   RUB_FMOD_EV f={fr} voice stolen from event:/SFX/Slash (t=3 0.1 < t=2 0.8)"
                )
            (pc25_dir / "radical.log").write_text("\n".join(pc25_log) + "\n", encoding="utf-8")
            pc25_res = ps.evaluate_perf_run(pc25_dir, window_frames=25, warmup_frames=10, is_vita_log=False)
            self.assertEqual(pc25_res["status"], "FAIL")
            self.assertAlmostEqual(pc25_res["worst_window"]["fmod_steals_per_sec"], 10.0)

    def test_profile_window_tsv_uses_header_frame_count(self):
        """profile-window.tsv with 11,000 PropertyToID calls over 50 header frames (= 220/f > 100/f) MUST fail."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "prof_win"
            run_dir.mkdir()
            # 1,000 frames total so naive total-frames division (11000/1000 = 11/f) would wrongly pass!
            rows = [{"frame": f, "work_ms": 5.0, "device_draws": 100, "au_out_gaps": 0} for f in range(1000)]
            _write_frames_tsv(run_dir / "frames.tsv", rows)
            (run_dir / "radical.log").write_text("I host     startup ok\n", encoding="utf-8")
            (run_dir / "profile-window.tsv").write_text(
                "# frames 200-250: 50 frames, 250.000 ms of work; 0 frames left out as load stalls\n"
                "name\tcalls\ttotal_ms\tself_ms\n"
                "UnityEngine.Shader::PropertyToID(System.String)\t11000\t40.0\t40.0\n",
                encoding="utf-8",
            )
            res = ps.evaluate_perf_run(run_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["profile_source"], "profile-window.tsv")
            self.assertEqual(res["profile_frames"], 50)
            self.assertAlmostEqual(res["profile_tsv_rates"]["property_to_id_per_f"], 220.0)
            self.assertTrue(any("profile-window.tsv PropertyToID/f=220.0" in e for e in res["errors"]))

            # MaterialPropertyBlock::SetFloatImpl_Injected at 400/f MUST trigger PropertyBlock/f breach!
            mpb_dir = Path(tmp) / "prof_mpb"
            mpb_dir.mkdir()
            _write_frames_tsv(mpb_dir / "frames.tsv", rows[:120])
            (mpb_dir / "radical.log").write_text("I host     startup ok\n", encoding="utf-8")
            (mpb_dir / "profile-window.tsv").write_text(
                "# frames 20-70: 50 frames, 200.000 ms of work; 0 frames left out as load stalls\n"
                "name\tcalls\ttotal_ms\tself_ms\n"
                "UnityEngine.MaterialPropertyBlock::SetFloatImpl_Injected(System.IntPtr,System.Int32,System.Single)\t20000\t35.0\t35.0\n",
                encoding="utf-8",
            )
            mpb_res = ps.evaluate_perf_run(mpb_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(mpb_res["status"], "FAIL")
            self.assertAlmostEqual(mpb_res["profile_tsv_rates"]["property_block_per_f"], 400.0)
            self.assertTrue(any("PropertyBlock/f=400.0" in e for e in mpb_res["errors"]))

            # Headerless profile-window.tsv MUST fail closed with exit 2 (never silently fall back to whole-run denominator!)
            nohdr_dir = Path(tmp) / "prof_nohdr"
            nohdr_dir.mkdir()
            _write_frames_tsv(nohdr_dir / "frames.tsv", rows[:120])
            (nohdr_dir / "radical.log").write_text("I host     startup ok\n", encoding="utf-8")
            (nohdr_dir / "profile-window.tsv").write_text(
                "name\tcalls\ttotal_ms\tself_ms\n"
                "UnityEngine.Shader::PropertyToID(System.String)\t500\t2.0\t2.0\n",
                encoding="utf-8",
            )
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(nohdr_dir)]), 2)

    def test_shader_miss_accounting_playing_silently_and_gpu_fallback_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Clean Vita log with '0 compiled at run time (0 misses)' -> PASS
            clean_dir = Path(tmp) / "vita_clean"
            clean_dir.mkdir()
            rows = [
                {"frame": f, "work_ms": 8.0, "frame_ms": 16.67, "device_draws": 120, "au_out_gaps": 0, "disp_missed": 0}
                for f in range(120)
            ]
            _write_frames_tsv(clean_dir / "frames.tsv", rows)
            (clean_dir / "radical.log").write_text(
                "I host     pre-compiled GXP shader cache: app0:shader-cache.bin\n"
                "I shacccg  shader cache at frame 0 end: 717 precompiled, 0 runtime cache, 0 compiled at run time (0 misses); libshacccg.suprx not loaded\n"
                "I audio    decoded once: 20 clips, 3.00 of 12.00 MiB held, in 50.0 ms; 0 left out, 0 failed, 0 let go\n",
                encoding="utf-8",
            )
            ok = ps.evaluate_perf_run(clean_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(ok["status"], "PASS")
            self.assertEqual(ok["whole_run"]["shader_compile_miss_count"], 0)

            # 2) '0 compiled at run time (1 misses)' MUST FAIL!
            miss_dir = Path(tmp) / "vita_miss_summary"
            miss_dir.mkdir()
            _write_frames_tsv(miss_dir / "frames.tsv", rows)
            (miss_dir / "radical.log").write_text(
                "I shacccg  shader cache at frame 0 end: 716 precompiled, 0 runtime cache, 0 compiled at run time (1 misses)\n",
                encoding="utf-8",
            )
            miss = ps.evaluate_perf_run(miss_dir, window_frames=50, warmup_frames=10)
            self.assertEqual(miss["status"], "FAIL")
            self.assertEqual(miss["whole_run"]["shader_compile_miss_count"], 1)

            # 3) Warning + cumulative summary must NOT double-count (max(1, 1) == 1),
            #    AND 'playing silently' MUST FAIL, AND mpx_default>0 is reported separately!
            combo_dir = Path(tmp) / "combo"
            combo_dir.mkdir()
            _write_frames_tsv(combo_dir / "frames.tsv", rows)
            gpu_rows = [
                {"frame": f, "est_ms": 6.0, "draws": 100, "mpx_default": 0.5 if f == 50 else 0.0, "top": ""}
                for f in range(120)
            ]
            _write_gpu_cost_tsv(combo_dir / "gpu-cost.tsv", gpu_rows)
            (combo_dir / "radical.log").write_text(
                "I script   RUB_FMOD no event data (FmodData/events.json): playing silently\n"
                "W shader   shader cache miss (0123456789abcdef): Custom/Foo pass 0 frag compiled at run time in 20 ms\n"
                "I shacccg  shader cache at end: 716 precompiled, 0 runtime cache, 1 compiled at run time (1 misses)\n",
                encoding="utf-8",
            )
            combo = ps.evaluate_perf_run(combo_dir, window_frames=50, warmup_frames=10, expect_shader_cache=True)
            self.assertEqual(combo["status"], "FAIL")
            self.assertEqual(combo["whole_run"]["shader_compile_miss_count"], 1)  # NOT 2!
            self.assertEqual(combo["whole_run"]["gpu_default_weight_frames"], 1)
            self.assertEqual(combo["whole_run"]["fmod_playing_silently"], 1)
            joined = "\n".join(combo["errors"])
            self.assertIn("playing silently", joined)
            self.assertIn("gpu-cost default-weight fallback", joined)

    def test_fail_closed_on_missing_corrupt_or_incomplete_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_rows = [{"frame": f, "work_ms": 5.0, "device_draws": 100} for f in range(80)]

            # Missing radical.log -> exit 2
            d_nolog = root / "nolog"
            d_nolog.mkdir()
            _write_frames_tsv(d_nolog / "frames.tsv", good_rows)
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_nolog)]), 2)

            # Empty radical.log -> exit 2
            d_emptylog = root / "emptylog"
            d_emptylog.mkdir()
            _write_frames_tsv(d_emptylog / "frames.tsv", good_rows)
            (d_emptylog / "radical.log").write_text("   \n\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_emptylog)]), 2)

            # Unrecognizable garbage radical.log (including 'I am garbage', 'I am  garbage', unclosed '[frame 123') -> exit 2
            for idx, bad_text in enumerate((
                "hello world not a radical log\n",
                "I am garbage\n",
                "I am  garbage\n",
                "[frame 123\n",
            )):
                d_garbagelog = root / f"garbagelog_{idx}"
                d_garbagelog.mkdir()
                _write_frames_tsv(d_garbagelog / "frames.tsv", good_rows)
                (d_garbagelog / "radical.log").write_text(bad_text, encoding="utf-8")
                self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_garbagelog)]), 2)

            # 50 duplicate rows for frame 10 -> exit 2 (requires strictly increasing unique frame indices)
            d_dup = root / "dup_frames"
            d_dup.mkdir()
            _write_frames_tsv(d_dup / "frames.tsv", [{"frame": 10, "work_ms": 5.0, "device_draws": 100}] * 50)
            (d_dup / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_dup)]), 2)

            # frames.tsv missing required 'frame' column -> exit 2 (no KeyError!)
            d_noframe = root / "noframe"
            d_noframe.mkdir()
            _write_frames_tsv(d_noframe / "frames.tsv", [{"work_ms": 5.0} for _ in range(80)])
            (d_noframe / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_noframe)]), 2)

            # frames.tsv with NaN -> exit 2
            d_nan = root / "nan"
            d_nan.mkdir()
            nan_rows = list(good_rows)
            nan_rows[20] = {"frame": 20, "work_ms": "nan", "device_draws": 100}
            _write_frames_tsv(d_nan / "frames.tsv", nan_rows)
            (d_nan / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_nan)]), 2)

            # frames.tsv with malformed truncated row -> exit 2
            d_mal = root / "malformed"
            d_mal.mkdir()
            _write_frames_tsv(d_mal / "frames.tsv", good_rows)
            with (d_mal / "frames.tsv").open("a", encoding="utf-8") as fh:
                fh.write("80\t5.0\n")  # missing 3rd column
            (d_mal / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_mal)]), 2)

            # frames.tsv with only 1 row (< window_frames=50) -> exit 2
            d_short = root / "short"
            d_short.mkdir()
            _write_frames_tsv(d_short / "frames.tsv", [{"frame": 10, "work_ms": 5.0, "device_draws": 100}])
            (d_short / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(d_short)]), 2)

            # Missing expected gpu-cost.tsv when expect_shader_cache=True -> ValueError
            d_nogpu = root / "nogpu"
            d_nogpu.mkdir()
            _write_frames_tsv(d_nogpu / "frames.tsv", good_rows)
            (d_nogpu / "radical.log").write_text("I host     ok\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                ps.evaluate_perf_run(d_nogpu, expect_shader_cache=True)

            # Stale perf outputs in run dir + mocked runner writing nothing MUST fail (never pass on stale files!)
            out_stale = root / "out_stale"
            stale_run = out_stale / "perf_runs" / "savemenu-open" / "run"
            stale_run.mkdir(parents=True)
            _write_frames_tsv(stale_run / "frames.tsv", good_rows)
            (stale_run / "radical.log").write_text("I host     stale ok\n", encoding="utf-8")
            fake_exe = root / "radical.exe"
            fake_ga = root / "GameAssembly.dll"
            fake_game = root / "game"
            fake_schemas = root / "schemas"
            fake_exe.write_bytes(b"MZ")
            fake_ga.write_bytes(b"MZ")
            fake_game.mkdir()
            fake_schemas.mkdir()
            with mock.patch.object(ps, "_run_radical_headless", return_value=0):
                with self.assertRaises(ValueError):
                    ps.run_perf_suite(
                        routes=["savemenu-open"],
                        out_dir=out_stale,
                        radical_exe=fake_exe,
                        game_dir=fake_game,
                        game_assembly=fake_ga,
                        schemas_dir=fake_schemas,
                    )

            # Explicit missing --shader-cache MUST fail with exit 2 (never silently disable GPU cost validation)
            rc_missing_sc = ps.main([
                "--suite", "perf",
                "--routes", "savemenu-open",
                "--out-dir", str(out_stale),
                "--radical", str(root),
                "--radical-exe", str(fake_exe),
                "--game", str(fake_game),
                "--game-assembly", str(fake_ga),
                "--schemas", str(fake_schemas),
                "--shader-cache", str(root / "nonexistent-shader-cache.bin"),
            ])
            self.assertEqual(rc_missing_sc, 2)

    def test_vita_emulated_env_sets_full_vita_graphics_and_current_rt_scales(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "recovered" / "cg").mkdir(parents=True)
            (root / "recovered" / "cg" / "cg-programs.txt").write_text("radical-cg-programs 1\n", encoding="utf-8")
            sc = root / "shader-cache.bin"
            sc.write_bytes(b"GXP0")
            spec = {"name": "test", "kind": "route", "input_path": None, "calls_path": None, "frames": 100}
            env, gpu_on = ps.build_vita_emulated_env(root, spec, shader_cache=sc, vita_emulated=True)
            self.assertTrue(gpu_on)
            for k, expected in (
                ("RADICAL_WINDOW", "hidden"),
                ("RADICAL_AUDIO", "null"),
                ("RADICAL_FIXED_DISPLAY", "960x544"),
                ("RUBINITE_GRAPHIC_QUALITY", "low"),
                ("RUBINITE_PC_SETTINGS", "0"),
                ("RUBINITE_RT_CAP", "1"),
                ("RUBINITE_RT_HALF", "1"),
                ("RUBINITE_RT_SHOWN", "1"),
                ("RUBINITE_UI_PIXEL_SNAP", "1"),
                ("RUBINITE_LOW_PRESET", "on"),
                ("RADICAL_GAME_POSTFX", "vita"),
                ("RUBINITE_MASK_THROTTLE", "switch"),
                ("RUBINITE_FIRE_BATCH", "1"),
                ("RUBINITE_FIRE_CROP", "1"),
                ("RUBINITE_FMOD_BURST_COALESCE", "1"),
                ("RADICAL_PROFILE", "1"),
                ("RADICAL_GPU_COST", "1"),
                ("RUBINITE_FMOD_TRACE", "1"),
            ):
                self.assertEqual(env.get(k), expected, f"env[{k!r}] mismatch")
            scale = env["RADICAL_GPU_COST_TARGET_SCALE"]
            self.assertIn("CharacterMaskCamera=960x544", scale)
            self.assertIn("LightMaskRendererCamera=480x272", scale)


class TestStaticIcallAllowlist(unittest.TestCase):
    def _build_synthetic_radical(self, root: Path, *, include_all_sentinels: bool = True, omit_sentinel: str | None = None) -> Path:
        upstream_ai = _find_radical_audit_icalls()
        if upstream_ai is None:
            self.skipTest("radical/tools/audit_icalls.py not found in workspace")
        rad = root / "radical"
        (rad / "tools").mkdir(parents=True)
        shutil.copy2(upstream_ai, rad / "tools" / "audit_icalls.py")
        bindings = rad / "runtime" / "bindings"
        bindings.mkdir(parents=True)

        lines = [
            '#define ANIM_CALL(name) RADICAL_ICALL("UnityEngine.Animator::" #name "()", void, fn_##name, ());',
            '#define FLAG_OFF 0',
            'ANIM_CALL(MacroExpandedCall)',
            '#if FLAG_OFF',
            'RADICAL_ICALL("UnityEngine.Time::NeverCompiledBecauseFlagOff()", void, fn_off, ());',
            '#endif',
            'RADICAL_ICALL("UnityEngine.GameObject::SetActive(System.Boolean)", void, fn_act, ());',
            '#ifndef __vita__',
            'RADICAL_ICALL("UnityEngine.Screen::PcOnlyFeature()", void, fn_pc, ());',
            '#endif',
            '#ifdef RADICAL_PHYSICS3D',
            'RADICAL_ICALL("UnityEngine.Physics::Raycast3D()", bool, fn_p3d, ());',
            '#endif',
        ]
        if include_all_sentinels:
            for idx, ic in enumerate(ps.RADICAL_935_SENTINEL_ICALLS):
                if ic == omit_sentinel:
                    continue
                lines.append(f'RADICAL_ICALL("{ic}", void, fn_s{idx}, ());')
        (bindings / "core.cpp").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return rad

    def _write_allowlist(self, path: Path, entries: dict) -> Path:
        data = {
            "format": 1,
            "build_flags": {"physics3d": False, "navmesh": False},
            "groups": {},
            "entries": entries,
        }
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return path

    def test_macro_aware_backend_passes_when_implemented_or_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rad = self._build_synthetic_radical(root)
            cpp_dir = root / "cpp"
            cpp_dir.mkdir()
            (cpp_dir / "generated_0.cpp").write_text(
                'dn2cpp_radical_resolve_icall("UnityEngine.Animator::MacroExpandedCall()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.Time::get_smoothDeltaTime()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.GameObject::SetActive(System.Boolean)");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.Physics::Raycast3D()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.GUI::Label()");\n',
                encoding="utf-8",
            )
            allow = self._write_allowlist(
                root / "allow.json",
                {
                    "UnityEngine.Physics::Raycast3D()": {"tier": "Benign", "group": "Benign-Physics3D"},
                    "UnityEngine.GUI::Label()": {"tier": "Benign", "group": "Benign-IMGUI"},
                },
            )
            res = ps.run_icalls_suite(rad, cpp_dir=cpp_dir, allowlist_path=allow, backend="python")
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["summary"]["implemented_both"], 3)
            self.assertEqual(res["summary"]["allowlisted_stubs"], 2)
            self.assertEqual(res["summary"]["feature_guarded_off"], 1)
            self.assertEqual(res["summary"]["radical_935_sentinels_implemented"], 16)
            self.assertEqual(res["summary"]["radical_935_sentinels_missing"], 0)

    def test_catches_flag_off_unreviewed_stub_pc_only_and_allowlisted_p0_sentinel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_p0 = ps.RADICAL_935_SENTINEL_ICALLS[0]
            rad = self._build_synthetic_radical(root, omit_sentinel=missing_p0)
            cpp_dir = root / "cpp"
            cpp_dir.mkdir()
            (cpp_dir / "generated_0.cpp").write_text(
                'dn2cpp_radical_resolve_icall("UnityEngine.Time::NeverCompiledBecauseFlagOff()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.Screen::PcOnlyFeature()");\n'
                f'dn2cpp_radical_resolve_icall("{missing_p0}");\n',
                encoding="utf-8",
            )
            # Even if a custom allowlist tries to allowlist the missing P0 sentinel and PcOnlyFeature, MUST FAIL!
            allow = self._write_allowlist(
                root / "allow.json",
                {
                    "UnityEngine.Screen::PcOnlyFeature()": {"tier": "Benign", "group": "Oops"},
                    missing_p0: {"tier": "P0", "group": "Oops"},
                },
            )
            res = ps.run_icalls_suite(rad, cpp_dir=cpp_dir, allowlist_path=allow, backend="python")
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["summary"]["pc_only_vita_gaps"], 1)
            self.assertEqual(res["summary"]["radical_935_sentinels_missing"], 1)
            self.assertIn(missing_p0, res["radical_935_sentinels"]["missing"])
            unrev_names = {u["icall"] for u in res["unreviewed_stubs"]}
            self.assertIn("UnityEngine.Time::NeverCompiledBecauseFlagOff()", unrev_names)
            self.assertIn(missing_p0, unrev_names)

    def test_missing_radical_audit_icalls_fails_closed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_rad = root / "radical_no_tool"
            (fake_rad / "runtime" / "bindings").mkdir(parents=True)
            cpp_dir = root / "cpp"
            cpp_dir.mkdir()
            (cpp_dir / "gen.cpp").write_text('dn2cpp_radical_resolve_icall("A::B()");\n', encoding="utf-8")
            allow = self._write_allowlist(root / "allow.json", {})
            rc = ps.main([
                "--suite", "icalls",
                "--radical", str(fake_rad),
                "--cpp-dir", str(cpp_dir),
                "--allowlist", str(allow),
            ])
            self.assertEqual(rc, 2)


class TestVisualDiffDetectorsAndContactSheet(unittest.TestCase):
    def test_all_four_detectors_alignment_invariance_and_contact_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref_dir = root / "ref"
            vita_dir = root / "vita"
            out_dir = root / "out"
            ref_dir.mkdir()
            vita_dir.mkdir()

            base_img = _make_detailed_scene_image(240, 136)

            # Pair 1: Clean (480x272 ref downsampled to 240x136 Vita)
            hi_ref = base_img.resize((480, 272), Image.Resampling.LANCZOS)
            hi_ref.save(ref_dir / "shot-100-clean.png")
            hi_ref.resize((240, 136), Image.Resampling.LANCZOS).save(vita_dir / "shot-100-clean.png")

            # Pair 2: SSIM & luminance drop
            base_img.save(ref_dir / "shot-200-dark.png")
            dark_arr = (np.asarray(base_img, dtype=np.float32) * 0.35).astype(np.uint8)
            Image.fromarray(dark_arr, mode="RGB").save(vita_dir / "shot-200-dark.png")

            # Pair 3: Localized worst-region bbox shift
            base_img.save(ref_dir / "shot-300-local.png")
            local_img = base_img.copy()
            d_loc = ImageDraw.Draw(local_img)
            d_loc.rectangle([4, 4, 28, 24], fill=(40, 50, 90))
            d_loc.rectangle([48, 4, 72, 24], fill=(240, 200, 70), outline=(15, 15, 15), width=2)
            local_img.save(vita_dir / "shot-300-local.png")

            # Pair 4 & 5: Half-res bilinear and nearest-neighbor silhouettes
            base_img.save(ref_dir / "shot-400-halfres-bilinear.png")
            base_img.resize((120, 68), Image.Resampling.BILINEAR).resize((240, 136), Image.Resampling.BILINEAR).save(
                vita_dir / "shot-400-halfres-bilinear.png"
            )
            base_img.save(ref_dir / "shot-450-halfres-nearest.png")
            base_img.resize((120, 68), Image.Resampling.NEAREST).resize((240, 136), Image.Resampling.NEAREST).save(
                vita_dir / "shot-450-halfres-nearest.png"
            )

            # Pair 6 & 7: Grid-alignment-independent 16x16 black box at (32, 32) AND (36, 36)
            for label, (x0, y0) in (("shot-500-bb-32", (32, 32)), ("shot-501-bb-36", (36, 36))):
                base_img.save(ref_dir / f"{label}.png")
                bb_img = base_img.copy()
                # PIL rectangle coordinates are inclusive, so (x0, y0) to (x0+15, y0+15) is exact 16x16 = 256 px
                ImageDraw.Draw(bb_img).rectangle([x0, y0, x0 + 15, y0 + 15], fill=(0, 0, 0))
                bb_img.save(vita_dir / f"{label}.png")

            res = ps.run_visual_suite(ref_dir=ref_dir, vita_dir=vita_dir, out_dir=out_dir)
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["summary"]["pairs_compared"], 7)
            self.assertEqual(res["summary"]["passed_count"], 1)
            self.assertEqual(res["summary"]["flagged_count"], 6)

            by_label = {f["label"]: f for f in res["frames"]}
            self.assertFalse(by_label["shot-100-clean"]["flagged"])
            self.assertIn("ssim=", " ".join(by_label["shot-200-dark"]["reasons"]))
            self.assertIn("worst_region=", " ".join(by_label["shot-300-local"]["reasons"]))
            self.assertIn("laplacian_blur=", " ".join(by_label["shot-400-halfres-bilinear"]["reasons"]))
            self.assertIn("laplacian_blur=", " ".join(by_label["shot-450-halfres-nearest"]["reasons"]))

            # Verify EXACT grid-alignment invariance between (32, 32) and (36, 36)!
            bb32 = by_label["shot-500-bb-32"]["metrics"]["black_box"]
            bb36 = by_label["shot-501-bb-36"]["metrics"]["black_box"]
            self.assertEqual(bb32["area_px"], 256)
            self.assertEqual(bb36["area_px"], 256)
            self.assertEqual(bb36["bbox"], [36, 36, 52, 52])
            self.assertAlmostEqual(bb36["fill_ratio"], 1.0)
            self.assertIn("black_box=", " ".join(by_label["shot-501-bb-36"]["reasons"]))

            sheet_path = Path(res["summary"]["contact_sheet"])
            self.assertTrue(sheet_path.is_file())
            with Image.open(sheet_path) as sheet:
                self.assertEqual(sheet.size, (480 * 3, 6 * (272 + 34)))

    def test_missing_candidate_png_fails_and_no_cross_route_mismatch(self):
        """2 ref PNGs + 1 candidate PNG MUST fail (never exit 0); nested routes must not cross-pair."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref_dir = root / "ref"
            vita_dir = root / "vita"
            ref_dir.mkdir()
            vita_dir.mkdir()
            img = _make_detailed_scene_image(128, 72)

            img.save(ref_dir / "shot-100.png")
            img.save(ref_dir / "shot-200.png")
            img.save(vita_dir / "shot-100.png")  # shot-200 missing!

            rc = ps.main(["--suite", "visual", "--ref-dir", str(ref_dir), "--vita-dir", str(vita_dir)])
            self.assertEqual(rc, 1)

            # Nested routes: ref has routeA/shot-100.png, vita has routeB/shot-100.png -> must NOT cross-pair!
            ref_nested = root / "ref_nested" / "routeA"
            vita_nested = root / "vita_nested" / "routeB"
            ref_nested.mkdir(parents=True)
            vita_nested.mkdir(parents=True)
            img.save(ref_nested / "shot-100.png")
            img.save(vita_nested / "shot-100.png")
            rc_cross = ps.main([
                "--suite", "visual",
                "--ref-dir", str(root / "ref_nested"),
                "--vita-dir", str(root / "vita_nested"),
            ])
            self.assertEqual(rc_cross, 2)

            # Duplicate candidate reuse guard: ref has BOTH shot-100-backbuffer.png & shot-100.png,
            # vita has ONLY shot-100.png -> shot-100.png must be matched ONCE and shot-100-backbuffer.png reported MISSING!
            ref_dup = root / "ref_dup"
            vita_dup = root / "vita_dup"
            ref_dup.mkdir()
            vita_dup.mkdir()
            img.save(ref_dup / "shot-100-backbuffer.png")
            img.save(ref_dup / "shot-100.png")
            img.save(vita_dup / "shot-100.png")
            dup_res = ps.run_visual_suite(ref_dir=ref_dup, vita_dir=vita_dup)
            self.assertEqual(dup_res["status"], "FAIL")
            self.assertEqual(dup_res["summary"]["pairs_compared"], 1)
            self.assertEqual(dup_res["summary"]["missing_candidate_count"], 1)
            self.assertEqual(dup_res["missing_candidates"], ["shot-100-backbuffer.png"])


class TestFailClosedCli(unittest.TestCase):
    def test_unknown_all_typo_locate_systemexit_and_missing_inputs_exit_2(self):
        # Unknown suite, empty suite, and --suite all,typo -> exit 2
        self.assertEqual(ps.main(["--suite", "bogus"]), 2)
        self.assertEqual(ps.main(["--suite", ""]), 2)
        self.assertEqual(ps.main(["--suite", ","]), 2)
        self.assertEqual(ps.main(["--suite", "all,typo"]), 2)

        # SystemExit raised by scripts/locate.py maps cleanly to exit 2
        with mock.patch.object(ps, "_import_locate", side_effect=SystemExit("can't find radical")):
            self.assertEqual(ps.main(["--suite", "icalls"]), 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "does_not_exist"
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(missing)]), 2)
            self.assertEqual(ps.main(["--suite", "visual", "--ref-dir", str(missing), "--vita-dir", str(missing)]), 2)
            self.assertEqual(ps.main(["--suite", "static", "--game", str(missing), "--radical", str(missing)]), 2)


if __name__ == "__main__":
    unittest.main()
