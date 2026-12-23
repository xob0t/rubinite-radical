"""Unit tests for tools/preflight_sweep.py (synthetic fixtures; no game install or Vita hardware required).

    python -I -m unittest discover -s tools/tests -p "test_preflight_sweep.py" -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preflight_sweep as ps  # noqa: E402


def _write_frames_tsv(path: Path, rows: list[dict[str, float | int]]) -> None:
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
    # Crisp high-contrast character silhouette & UI details (1-2px edges)
    draw.ellipse([85, 22, 155, 114], fill=(235, 225, 210), outline=(20, 15, 25), width=2)
    draw.polygon([(120, 18), (95, 68), (145, 68)], fill=(210, 45, 65), outline=(10, 10, 15))
    for i in range(0, 48, 4):
        draw.line([(92 + i, 74), (92 + i, 104)], fill=(30, 25, 40), width=1)
    draw.rectangle([10, 10, 42, 34], fill=(240, 200, 70), outline=(15, 15, 15), width=2)
    return img


class TestRollingWindowPerfAndAudio(unittest.TestCase):
    def test_one_second_spike_fails_even_when_whole_run_average_passes(self):
        """A 50-frame (1s) combat spike in a 600-frame run MUST fail even though whole-run mean is well below limits."""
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

            # Inject a 1-second FMOD burst (8 steals + 6 revives in f=310..340) + slow-frame OverlapCollider spike
            log_lines = ["I host     startup ok"]
            for i in range(8):
                log_lines.append(f"I script   RUB_FMOD_EV f={310 + i * 3} voice stolen from event:/SFX/Hit (t=3 0.1 < t=2 0.9)")
            for i in range(6):
                log_lines.append(f"I script   RUB_FMOD_EV f={312 + i * 3} voice revived event:/AMB/Wind pl=0 sample=0")
            log_lines.extend([
                "I profile  frame 325: 18.5 ms of work; 15.0 ms in timed scopes, 3.5 ms outside them; 3 counters, by self time:",
                "I profile     6.40 ms self     6.40 ms total     120 calls  UnityEngine.Physics2D::OverlapCollider_Injected(System.IntPtr)",
                "I profile     4.20 ms self     4.20 ms total       1 calls  render: scene_particles",
                "I audio    decoded once: 40 clips, 5.20 of 12.00 MiB held, in 120.0 ms; 0 left out for the budget or the heap, 0 failed, 0 let go",
            ])
            (run_dir / "radical.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

            res = ps.evaluate_perf_run(run_dir, label="boss-spike", window_frames=50, window_step=10, warmup_frames=10)

            # Verify whole-run averages ARE comfortably healthy (proving average-only gating would have missed this!)
            self.assertLess(res["whole_run"]["mean_device_draws"], 200.0)
            self.assertLess(res["whole_run"]["mean_gpu_est_ms"], 9.0)
            self.assertLess(res["whole_run"]["mean_work_ms"], 6.0)

            # Yet the rolling-window sweeper MUST FAIL and pinpoint the spike window!
            self.assertEqual(res["status"], "FAIL")
            self.assertGreater(res["red_flag_window_count"], 0)
            all_reasons = " ".join(r for w in res["red_flag_windows"] for r in w["reasons"])
            self.assertIn("device_draws_p90", all_reasons)
            self.assertIn("gpu_est_ms_p90", all_reasons)
            self.assertIn("work_ms_p90", all_reasons)
            self.assertIn("fmod_steals/s", all_reasons)
            self.assertIn("fmod_revives/s", all_reasons)
            self.assertIn("OverlapCollider/f", all_reasons)
            self.assertIn("particles_ms/f", all_reasons)

    def test_clean_vita_log_passes_and_audio_errors_or_shader_miss_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Clean real-Vita console log
            clean_dir = Path(tmp) / "vita_clean"
            clean_dir.mkdir()
            rows = [
                {
                    "frame": f,
                    "work_ms": 8.5,
                    "frame_ms": 16.68,
                    "device_draws": 180,
                    "au_out_gaps": 0,
                    "disp_missed": 0,
                    "cdram_used_mib": 14.5,
                    "gpu_wait_ms": 2.1,
                }
                for f in range(120)
            ]
            _write_frames_tsv(clean_dir / "frames.tsv", rows)
            (clean_dir / "radical.log").write_text(
                "I host     pre-compiled GXP shader cache: app0:shader-cache.bin\n"
                "I shacccg  shader cache at frame 0 end: 717 precompiled, 0 runtime cache, 0 compiled at run time (0 misses); libshacccg.suprx not loaded\n"
                "I audio    decoded once: 20 clips, 3.00 of 12.00 MiB held, in 50.0 ms; 0 left out, 0 failed, 0 let go\n",
                encoding="utf-8",
            )
            ok = ps.evaluate_perf_run(clean_dir, window_frames=50, window_step=10, warmup_frames=10)
            self.assertEqual(ok["mode"], "vita-console")
            self.assertEqual(ok["status"], "PASS")
            self.assertEqual(ok["red_flag_window_count"], 0)

            # 2) Same run with au_out_gaps, FMOD drop, decode_cache eviction, runtime E error, and shader cache miss
            bad_dir = Path(tmp) / "vita_bad"
            bad_dir.mkdir()
            rows[80]["au_out_gaps"] = 2
            rows[80]["disp_missed"] = 5
            _write_frames_tsv(bad_dir / "frames.tsv", rows)
            (bad_dir / "radical.log").write_text(
                "I script   RUB_FMOD_EV f=82 voice dropped (t=2 gain 0.8500, 16 busy)\n"
                "W shader   shader cache miss (0123456789abcdef): Custom/Broken pass 0 frag (cg) compiled at run time in 45.2 ms (defines: )\n"
                "E script   NullReferenceException: Object reference not set to an instance of an object\n"
                "I audio    decoded once: 20 clips, 11.90 of 12.00 MiB held, in 90.0 ms; 1 left out, 0 failed, 3 let go\n",
                encoding="utf-8",
            )
            (bad_dir / "profile.tsv").write_text(
                "name\tcalls\ttotal_ms\tself_ms\n"
                "UnityEngine.Shader::PropertyToID(System.String)\t24000\t120.0\t120.0\n"
                "UnityEngine.Renderer::SetPropertyBlock_Injected(System.IntPtr,System.IntPtr)\t36000\t150.0\t150.0\n"
                "anim: animators\t120\t480.0\t480.0\n",
                encoding="utf-8",
            )
            bad = ps.evaluate_perf_run(bad_dir, window_frames=50, window_step=10, warmup_frames=10)
            self.assertEqual(bad["status"], "FAIL")
            joined = "\n".join(bad["errors"])
            self.assertIn("decode_cache evictions=3", joined)
            self.assertIn("runtime E/F", joined)
            self.assertIn("shader compile/cache misses=1", joined)
            self.assertIn("PropertyToID/f", joined)
            self.assertIn("PropertyBlock/f", joined)
            self.assertIn("animators_ms/f", joined)
            win_reasons = " ".join(r for w in bad["red_flag_windows"] for r in w["reasons"])
            self.assertIn("au_out_gaps", win_reasons)
            self.assertIn("fmod_drops", win_reasons)
            self.assertIn("disp_missed", win_reasons)

    def test_vita_emulated_env_sets_all_required_knobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "recovered" / "cg").mkdir(parents=True)
            (root / "recovered" / "cg" / "cg-programs.txt").write_text("radical-cg-programs 1\n", encoding="utf-8")
            sc = root / "shader-cache.bin"
            sc.write_bytes(b"GXP0")
            spec = {"name": "test", "kind": "route", "input_path": None, "calls_path": None, "frames": 100}
            env, gpu_on = ps.build_vita_emulated_env(root, spec, shader_cache=sc, vita_emulated=True)
            self.assertTrue(gpu_on)
            self.assertEqual(env["RADICAL_WINDOW"], "hidden")
            self.assertEqual(env["RADICAL_AUDIO"], "null")
            self.assertEqual(env["RADICAL_FIXED_DISPLAY"], "960x544")
            self.assertEqual(env["RUBINITE_LOW_PRESET"], "on")
            self.assertEqual(env["RADICAL_GAME_POSTFX"], "vita")
            self.assertEqual(env["RUBINITE_FMOD_BURST_COALESCE"], "1")
            self.assertEqual(env["RADICAL_PROFILE"], "1")
            self.assertEqual(env["RADICAL_GPU_COST"], "1")
            self.assertEqual(env["RUBINITE_FMOD_TRACE"], "1")


class TestStaticIcallAllowlist(unittest.TestCase):
    def _build_synthetic_radical(self, root: Path) -> Path:
        rad = root / "radical"
        bindings = rad / "runtime" / "bindings"
        bindings.mkdir(parents=True)
        (bindings / "core.cpp").write_text(
            'RADICAL_ICALL("UnityEngine.Time::get_smoothDeltaTime()", float, fn_dt, ());\n'
            'RADICAL_ICALL("UnityEngine.GameObject::SetActive(System.Boolean)", void, fn_act, ());\n'
            '#ifndef __vita__\n'
            'RADICAL_ICALL("UnityEngine.Screen::PcOnlyFeature()", void, fn_pc, ());\n'
            '#endif\n'
            '#ifdef RADICAL_PHYSICS3D\n'
            'RADICAL_ICALL("UnityEngine.Physics::Raycast3D()", bool, fn_p3d, ());\n'
            '#endif\n',
            encoding="utf-8",
        )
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

    def test_passes_when_implemented_or_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rad = self._build_synthetic_radical(root)
            cpp_dir = root / "cpp"
            cpp_dir.mkdir()
            (cpp_dir / "generated_0.cpp").write_text(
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
            res = ps.run_icalls_suite(rad, cpp_dir=cpp_dir, allowlist_path=allow, backend="builtin")
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["summary"]["implemented_both"], 2)
            self.assertEqual(res["summary"]["allowlisted_stubs"], 2)
            self.assertEqual(res["summary"]["feature_guarded_off"], 1)
            self.assertEqual(res["summary"]["unreviewed_stubs"], 0)
            self.assertEqual(res["summary"]["pc_only_vita_gaps"], 0)
            self.assertEqual(res["summary"]["radical_935_sentinels_implemented"], 1)

    def test_catches_new_unreviewed_stub_and_pc_only_ifndef_vita(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rad = self._build_synthetic_radical(root)
            cpp_dir = root / "cpp"
            cpp_dir.mkdir()
            (cpp_dir / "generated_0.cpp").write_text(
                'dn2cpp_radical_resolve_icall("UnityEngine.Time::get_smoothDeltaTime()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.Screen::PcOnlyFeature()");\n'
                'dn2cpp_radical_resolve_icall("UnityEngine.AudioSource::BrandNewUnreviewedStub()");\n',
                encoding="utf-8",
            )
            # Even if PcOnlyFeature were mistakenly placed in allowlist, #ifndef __vita__ MUST still fail loudly!
            allow = self._write_allowlist(
                root / "allow.json",
                {
                    "UnityEngine.Screen::PcOnlyFeature()": {"tier": "Benign", "group": "Oops"},
                },
            )
            res = ps.run_icalls_suite(rad, cpp_dir=cpp_dir, allowlist_path=allow, backend="builtin")
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["summary"]["pc_only_vita_gaps"], 1)
            self.assertEqual(res["pc_only_vita_gaps"][0]["icall"], "UnityEngine.Screen::PcOnlyFeature()")
            self.assertEqual(res["summary"]["unreviewed_stubs"], 1)
            self.assertEqual(
                res["unreviewed_stubs"][0]["icall"],
                "UnityEngine.AudioSource::BrandNewUnreviewedStub()",
            )


class TestVisualDiffDetectorsAndContactSheet(unittest.TestCase):
    def test_all_four_detectors_and_flagged_only_contact_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref_dir = root / "ref"
            vita_dir = root / "vita"
            out_dir = root / "out"
            ref_dir.mkdir()
            vita_dir.mkdir()

            base_img = _make_detailed_scene_image(240, 136)

            # Pair 1: Clean (high-res 480x272 ref vs 240x136 Vita -> downsampled cleanly, should PASS!)
            hi_ref = base_img.resize((480, 272), Image.Resampling.LANCZOS)
            hi_ref.save(ref_dir / "shot-100-clean.png")
            hi_ref.resize((240, 136), Image.Resampling.LANCZOS).save(vita_dir / "shot-100-clean.png")

            # Pair 2: SSIM & global luminance regression (darkened screen like dark Queen arena)
            base_img.save(ref_dir / "shot-200-dark.png")
            dark_arr = (np.asarray(base_img, dtype=np.float32) * 0.35).astype(np.uint8)
            Image.fromarray(dark_arr, mode="RGB").save(vita_dir / "shot-200-dark.png")

            # Pair 3: Localized worst-region bbox bug (shifted/corrupted small UI Talisman icon; whole-frame SSIM stays high!)
            base_img.save(ref_dir / "shot-300-local.png")
            local_img = base_img.copy()
            d_loc = ImageDraw.Draw(local_img)
            d_loc.rectangle([10, 10, 42, 34], fill=(40, 50, 90))
            d_loc.rectangle([48, 10, 80, 34], fill=(240, 200, 70), outline=(15, 15, 15), width=2)
            local_img.save(vita_dir / "shot-300-local.png")

            # Pair 4: Synthetic 2x pixelated/half-res blurred silhouette (CharacterMask 480x272 -> 960x544 regression!)
            base_img.save(ref_dir / "shot-400-halfres-bilinear.png")
            half_bilin = base_img.resize((120, 68), Image.Resampling.BILINEAR).resize((240, 136), Image.Resampling.BILINEAR)
            half_bilin.save(vita_dir / "shot-400-halfres-bilinear.png")

            # Pair 5: Synthetic 2x nearest-neighbor blocky silhouette
            base_img.save(ref_dir / "shot-450-halfres-nearest.png")
            half_near = base_img.resize((120, 68), Image.Resampling.NEAREST).resize((240, 136), Image.Resampling.NEAREST)
            half_near.save(vita_dir / "shot-450-halfres-nearest.png")

            # Pair 6: Unexpected opaque black square (EFFECT_BUMP Ghost Scream black-quad bug!)
            base_img.save(ref_dir / "shot-500-blackbox.png")
            bb_img = base_img.copy()
            d_bb = ImageDraw.Draw(bb_img)
            d_bb.rectangle([100, 40, 144, 84], fill=(0, 0, 0))
            bb_img.save(vita_dir / "shot-500-blackbox.png")

            res = ps.run_visual_suite(ref_dir=ref_dir, vita_dir=vita_dir, out_dir=out_dir)
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["summary"]["pairs_compared"], 6)
            self.assertEqual(res["summary"]["passed_count"], 1)
            self.assertEqual(res["summary"]["flagged_count"], 5)

            by_label = {f["label"]: f for f in res["frames"]}
            # Clean frame passed
            self.assertFalse(by_label["shot-100-clean"]["flagged"])

            # Dark frame caught by SSIM & mean_abs_rgb
            dark_reasons = " ".join(by_label["shot-200-dark"]["reasons"])
            self.assertTrue(by_label["shot-200-dark"]["flagged"])
            self.assertIn("ssim=", dark_reasons)
            self.assertIn("mean_abs_rgb=", dark_reasons)

            # Localized UI shift caught by worst_region bbox even though whole-frame mean RGB is small
            loc = by_label["shot-300-local"]
            self.assertTrue(loc["flagged"])
            self.assertLess(loc["metrics"]["mean_abs_rgb"], 12.0)
            self.assertIn("worst_region=", " ".join(loc["reasons"]))
            bx0, by0, bx1, by1 = loc["metrics"]["worst_region_bbox"]
            self.assertLessEqual(bx0, 55)
            self.assertLessEqual(by0, 20)

            # Half-res bilinear & nearest silhouettes BOTH caught by Laplacian edge-sharpness ratio!
            for lbl in ("shot-400-halfres-bilinear", "shot-450-halfres-nearest"):
                item = by_label[lbl]
                self.assertTrue(item["flagged"], f"{lbl} should be flagged")
                self.assertLess(item["metrics"]["laplacian_ratio"], 0.65, f"{lbl} laplacian_ratio too high")
                self.assertIn("laplacian_blur=", " ".join(item["reasons"]))

            # Black square caught by unexpected black-box detector!
            bb = by_label["shot-500-blackbox"]
            self.assertTrue(bb["flagged"])
            self.assertIn("black_box=", " ".join(bb["reasons"]))
            self.assertGreaterEqual(bb["metrics"]["black_box"]["area_px"], 1600)
            self.assertGreaterEqual(bb["metrics"]["black_box"]["fill_ratio"], 0.90)

            # Contact sheet exists and contains ONLY the 5 flagged frames (panel_size=(480, 272), caption=34 -> 5 * 306)
            sheet_path = Path(res["summary"]["contact_sheet"])
            self.assertTrue(sheet_path.is_file())
            with Image.open(sheet_path) as sheet:
                self.assertEqual(sheet.size, (480 * 3, 5 * (272 + 34)))


class TestFailClosedCli(unittest.TestCase):
    def test_unknown_empty_suites_and_missing_inputs_exit_2(self):
        # Unknown suite -> exit 2
        self.assertEqual(ps.main(["--suite", "bogus"]), 2)
        # Empty / comma-only suite -> exit 2
        self.assertEqual(ps.main(["--suite", ""]), 2)
        self.assertEqual(ps.main(["--suite", ","]), 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "does_not_exist"

            # Missing --radical / --cpp-dir for icalls -> exit 2 (and does NOT touch locate.py!)
            self.assertEqual(
                ps.main(["--suite", "icalls", "--radical", str(missing), "--cpp-dir", str(missing)]), 2
            )

            # Empty cpp-dir (0 .cpp files) -> exit 2
            empty_cpp = root / "empty_cpp"
            empty_cpp.mkdir()
            fake_rad = root / "fake_rad"
            (fake_rad / "runtime").mkdir(parents=True)
            allow = root / "allow.json"
            allow.write_text(json.dumps({"format": 1, "entries": {}}), encoding="utf-8")
            self.assertEqual(
                ps.main([
                    "--suite", "icalls",
                    "--radical", str(fake_rad),
                    "--cpp-dir", str(empty_cpp),
                    "--allowlist", str(allow),
                    "--icall-backend", "builtin",
                ]),
                2,
            )

            # Missing --vita-log -> exit 2
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(missing)]), 2)

            # Empty frames.tsv -> exit 2
            empty_perf = root / "empty_perf"
            empty_perf.mkdir()
            (empty_perf / "frames.tsv").write_text("", encoding="utf-8")
            self.assertEqual(ps.main(["--suite", "perf", "--vita-log", str(empty_perf)]), 2)

            # Missing --ref-dir / --vita-dir -> exit 2
            self.assertEqual(
                ps.main(["--suite", "visual", "--ref-dir", str(missing), "--vita-dir", str(missing)]), 2
            )

            # Empty --ref-dir / --vita-dir (0 PNGs) -> exit 2
            d1, d2 = root / "img1", root / "img2"
            d1.mkdir()
            d2.mkdir()
            self.assertEqual(ps.main(["--suite", "visual", "--ref-dir", str(d1), "--vita-dir", str(d2)]), 2)

            # Missing --game for static -> exit 2
            self.assertEqual(
                ps.main(["--suite", "static", "--game", str(missing), "--radical", str(fake_rad)]), 2
            )


if __name__ == "__main__":
    unittest.main()
