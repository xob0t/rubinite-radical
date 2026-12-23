"""Unified automated pre-playtest audit & sweeper for Rubinite on Radical.

Closes the blind spots that previously required manual PS Vita playtesting:

  1. --suite static : Runs tools/audit_game.py (MonoBehaviour messages, shaders/keywords,
                      directly-shown RenderTextures & CDRAM, pooled prefab traps, timelines,
                      and SpriteShapes).
  2. --suite icalls : Static Unity icall-gap allowlist checker comparing compiled dn2cpp
                      generated C++ against Radical's runtime/ icall registry via Radical's
                      macro-aware tools/audit_icalls.py (tracking #ifdef __vita__ /
                      #ifndef __vita__ / RADICAL_PHYSICS3D / RADICAL_NAVMESH) and
                      tools/icall_allowlist.json. Fails loudly on ANY new unreviewed stub,
                      ANY PC-only (#ifndef __vita__) icall hit, or ANY missing radical#935
                      P0/P1 sentinel icall.
  3. --suite perf   : Rolling-window (1-second real-time / stride-1) Performance & Audio
                      Telemetry Sweeper. Runs configurable Rubinite routes headlessly on PC
                      in full Vita-emulated mode (960x544, VitaQuality + VitaSwitchCuts +
                      VitaRenderCuts + VitaLowCuts + RADICAL_GAME_POSTFX=vita +
                      RUBINITE_FMOD_BURST_COALESCE=1 + RADICAL_PROFILE=1 + RADICAL_GPU_COST=1 +
                      RUBINITE_FMOD_TRACE=1, at Windows Idle priority), OR scores a real-Vita
                      --screen off run folder (--vita-log <dir>) with the exact same engine.
  4. --suite visual : Vita-Mode Visual Diff Suite comparing Vita-emulated (960x544) PNGs
                      against PC-default / Unity reference PNGs using four detectors:
                        - Mean/p99 absolute RGB diff & local windowed SSIM
                        - Worst-region bounding box crop (localized UI/geometry regressions)
                        - Laplacian edge-sharpness ratio (half-res blurred/pixelated masks)
                        - Pixel-exact, grid-alignment-independent opaque black-box detector
                      Requires complete, unambiguous PNG coverage and outputs a single compact
                      PNG contact sheet (Reference | Vita-Mode | 4x Amplified Diff) containing
                      ONLY flagged frames + JSON & Markdown.

Usage:
    python -I tools/preflight_sweep.py --suite static,icalls --out-dir work/preflight
    python -I tools/preflight_sweep.py --suite perf --vita-log work/vita-release-smoke/<run>
    python -I tools/preflight_sweep.py --suite visual --ref-dir <ref> --vita-dir <vita> --out-dir work/preflight
"""

from __future__ import annotations

import argparse
import collections
import csv
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

VALID_SUITES = ("static", "icalls", "perf", "visual")
DEFAULT_ALLOWLIST = HERE / "icall_allowlist.json"
VITA_RESOLUTION = (960, 544)

# Current Rubinite Vita target scales for RADICAL_GPU_COST:
# - CharacterMask stays native 960x544 (PR #222)
# - SliceScreenLightMaskTexture (LightMaskRendererCamera) is capped to 480x272 (PR #225)
RUBINITE_GPU_COST_TARGET_SCALE = (
    "LightMaskCamera=240x136,"
    "LightMaskRendererCamera=480x272,"
    "ShadowInWaterMaskCamera=120x68,"
    "ShadowInPlatformMaskCamera=120x68,"
    "PoisonGroundMaskCamera=120x68,"
    "CharacterMaskCamera=960x544"
)

# Default RubTrace allowlist fallback when a calls file does not declare RADICAL_TEST_CALLS_ALLOW.
DEFAULT_TEST_CALLS_ALLOW = (
    "RubCompat.RubTrace.Install(i);"
    "RubCompat.RubTrace.LoadLevel(i);"
    "RubCompat.RubTrace.God(i);"
    "RubCompat.RubTrace.BossHp(i);"
    "RubCompat.RubTrace.NearBoss(i)"
)

# Built-in route presets reusing tools/reference-capture/routes/ and tools/bench_phases.py conventions.
ROUTE_CATALOG = {
    "eyes-tree-1500": {
        "input": "tools/reference-capture/routes/eyes-tree-win.txt",
        "calls": "tools/reference-capture/routes/eyes-tree-win-calls.txt",
        "frames": 1500,
        "shots": [1000, 1499],
    },
    "beast-3200": {
        "input": "tools/reference-capture/routes/beast-win.txt",
        "calls": "tools/reference-capture/routes/beast-win-calls.txt",
        "frames": 3200,
        "shots": [1000, 3199],
    },
    "beast-win": {
        "input": "tools/reference-capture/routes/beast-win.txt",
        "calls": "tools/reference-capture/routes/beast-win-calls.txt",
        "frames": 16025,
        "shots": [1500, 2900],
    },
    "ghost-win": {
        "input": "tools/reference-capture/routes/ghost-win.txt",
        "calls": "tools/reference-capture/routes/ghost-win-calls.txt",
        "frames": 13100,
        "shots": [1500, 7600],
    },
    "queen-win": {
        "input": "tools/reference-capture/routes/queen-win.txt",
        "calls": "tools/reference-capture/routes/queen-win-calls.txt",
        "frames": 10200,
        "shots": [1500, 6100],
    },
    "nestling-win": {
        "input": "tools/reference-capture/routes/nestling-win.txt",
        "calls": "tools/reference-capture/routes/nestling-win-calls.txt",
        "frames": 9200,
        "shots": [1500, 6600],
    },
    "witch-win": {
        "input": "tools/reference-capture/routes/witch-win.txt",
        "calls": "tools/reference-capture/routes/witch-win-calls.txt",
        "frames": 10000,
        "shots": [1500, 6400],
    },
    "witch-first-run-win": {
        "input": "tools/reference-capture/routes/witch-first-run-win.txt",
        "calls": "tools/reference-capture/routes/witch-first-run-win-calls.txt",
        "frames": 10300,
        "shots": [4500, 7400],
    },
    "dark-ruby-win": {
        "input": "tools/reference-capture/routes/dark-ruby-win.txt",
        "calls": "tools/reference-capture/routes/dark-ruby-win-calls.txt",
        "frames": 7600,
        "shots": [4500, 5200],
    },
    "eyes-tree-win": {
        "input": "tools/reference-capture/routes/eyes-tree-win.txt",
        "calls": "tools/reference-capture/routes/eyes-tree-win-calls.txt",
        "frames": 5600,
        "shots": [1500, 3000],
    },
    "master-win": {
        "input": "tools/reference-capture/routes/master-win.txt",
        "calls": "tools/reference-capture/routes/master-win-calls.txt",
        "frames": 8600,
        "shots": [1500, 6600],
    },
    "plague-root-win": {
        "input": "tools/reference-capture/routes/plague-root-win.txt",
        "calls": "tools/reference-capture/routes/plague-root-win-calls.txt",
        "frames": 8000,
        "shots": [1500, 5700],
    },
    "plague-win": {
        "input": "tools/reference-capture/routes/plague-win.txt",
        "calls": "tools/reference-capture/routes/plague-win-calls.txt",
        "frames": 7000,
        "shots": [3000, 5100],
    },
    "cult-win": {
        "input": "tools/reference-capture/routes/cult-win.txt",
        "calls": "tools/reference-capture/routes/cult-win-calls.txt",
        "frames": 8000,
        "shots": [3500, 6000],
    },
    "guardian-win": {
        "input": "tools/reference-capture/routes/guardian-win.txt",
        "calls": "tools/reference-capture/routes/guardian-win-calls.txt",
        "frames": 13100,
        "shots": [1500, 7600],
    },
    "guardian2-win": {
        "input": "tools/reference-capture/routes/guardian2-win.txt",
        "calls": "tools/reference-capture/routes/guardian2-win-calls.txt",
        "frames": 8500,
        "shots": [4000, 6400],
    },
    "church-slash": {
        "input": "tools/reference-capture/routes/church-slash.txt",
        "calls": "tools/reference-capture/routes/church-slash-calls.txt",
        "frames": 2400,
        "shots": [1200, 2000],
    },
    "savemenu-open": {
        "input": "tools/reference-capture/routes/savemenu-open.txt",
        "calls": "tools/reference-capture/routes/savemenu-open-calls.txt",
        "frames": 1600,
        "shots": [600, 1400],
    },
    "story-tutorial": {
        "input": "tools/reference-capture/routes/story-tutorial.txt",
        "calls": "tools/reference-capture/routes/story-tutorial-calls.txt",
        "frames": 4000,
        "shots": [1000, 3000],
    },
}

ROUTE_PRESETS = {
    "quick": ["eyes-tree-1500", "church-slash", "savemenu-open"],
    "bosses": [
        "beast-win",
        "ghost-win",
        "queen-win",
        "nestling-win",
        "witch-first-run-win",
        "dark-ruby-win",
        "eyes-tree-win",
    ],
    "full": list(ROUTE_CATALOG.keys()),
}

# Sentinel P0/P1 icalls implemented in radical#935 (must NEVER regress, even if custom allowlisted).
RADICAL_935_SENTINEL_ICALLS = (
    "UnityEngine.JsonUtility::FromJsonInternal_Injected(UnityEngine.Bindings.ManagedSpanWrapper&,System.Object,System.Type)",
    "UnityEngine.JsonUtility::ToJsonInternal_Injected(System.Object,System.Boolean,UnityEngine.Bindings.ManagedSpanWrapper&)",
    "UnityEngine.Time::get_smoothDeltaTime()",
    "UnityEngine.Gradient::Evaluate_Injected(System.IntPtr,System.Single,UnityEngine.Color&)",
    "UnityEngine.Object::ForceLoadFromInstanceID_Injected(UnityEngine.EntityId&)",
    "UnityEngine.Input::get_anyKey()",
    "UnityEngine.Input::get_anyKeyDown()",
    "Unity.Collections.LowLevel.Unsafe.UnsafeUtility::MallocTracked(System.Int64,System.Int32,Unity.Collections.Allocator,System.Int32,System.IntPtr)",
    "Unity.Collections.LowLevel.Unsafe.UnsafeUtility::FreeTracked(System.Void*,Unity.Collections.Allocator)",
    "Unity.Collections.LowLevel.Unsafe.UnsafeUtility::MemCpy(System.Void*,System.Void*,System.Int64)",
    "Unity.Collections.LowLevel.Unsafe.UnsafeUtility::MemSet(System.Void*,System.Byte,System.Int64)",
    "UnityEngine.Sprite::GetPhysicsShapeCount_Injected(System.IntPtr)",
    "UnityEngine.Tilemaps.Tilemap::Internal_GetUsedTilesNonAlloc_Injected(System.IntPtr,UnityEngine.Object[])",
    "UnityEngine.Mesh::GetIndicesImpl_Injected(System.IntPtr,System.Int32,System.Boolean,System.Int32,UnityEngine.Bindings.BlittableArrayWrapper&)",
    "UnityEngine.Mesh::GetLodCount_Injected(System.IntPtr)",
    "UnityEngine.Mesh::GetTrianglesImpl_Injected(System.IntPtr,System.Int32,System.Boolean,System.Int32,UnityEngine.Bindings.BlittableArrayWrapper&)",
)
RADICAL_935_SENTINEL_SET = frozenset(RADICAL_935_SENTINEL_ICALLS)

DEFAULT_PERF_THRESHOLDS = {
    "device_draws_p90": 450.0,
    "device_draws_max": 650.0,
    "gpu_est_ms_p90": 14.0,
    "gpu_est_ms_max": 20.0,
    "work_ms_p90": 16.67,
    "pc_work_ms_p90": 14.0,
    "vita_disp_missed_per_window": 3.0,
    "overlap_collider_per_frame": 50.0,
    "property_block_per_frame": 250.0,
    "property_to_id_per_frame": 100.0,
    "particles_ms_per_frame": 3.0,
    "animators_ms_per_frame": 3.0,
    "fmod_steals_per_sec": 5.0,
    "fmod_revives_per_sec": 5.0,
    "fmod_drops_per_window": 0,
    "au_out_gaps_per_window": 0,
    "decode_cache_evictions": 0,
    "runtime_errors": 0,
    "shader_compile_misses": 0,
    "gpu_default_weight_frames": 0,
}

DEFAULT_VISUAL_THRESHOLDS = {
    "mean_abs_rgb": 12.0,
    "p99_abs_rgb": 65.0,
    "min_ssim": 0.88,
    "worst_region_mean_diff": 35.0,
    "min_laplacian_ratio": 0.65,
    "max_laplacian_ratio": 1.85,
    "black_box_min_area_px": 256,
    "black_box_min_fill": 0.50,
}


def configure_stdio() -> None:
    """Configure UTF-8 stdout/stderr with replacement so Windows consoles never raise."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def quantile(values: list[float], q: float) -> float:
    """Nearest-rank quantile matching tools/frames.py."""
    if not values:
        return 0.0
    s = sorted(values)
    return float(s[int(q * (len(s) - 1) + 0.5)])


def _fmt_opt(val, fmt: str = "{:.2f}") -> str:
    if val is None:
        return "n/a"
    return fmt.format(val)


def _load_module_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load Python module from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _import_locate():
    scripts_dir = str(REPO / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import locate  # type: ignore
    return locate


# ====================================================================================================
# Suite 1: --suite static (delegates cleanly to tools/audit_game.py)
# ====================================================================================================


def run_static_suite(
    game_dir: Path,
    radical_root: Path,
    *,
    repo_root: Path = REPO,
    sections: list[str] | None = None,
) -> dict:
    """Run tools/audit_game.py and normalize its results for the unified preflight report."""
    t0 = time.perf_counter()
    audit_game_path = HERE / "audit_game.py"
    if not audit_game_path.is_file():
        raise FileNotFoundError(f"missing static auditor: {audit_game_path}")
    ag = _load_module_by_path("rubinite_audit_game", audit_game_path)

    if sections is not None:
        unknown = sorted(set(sections) - set(ag.VALID_SECTIONS))
        if unknown:
            raise ValueError(
                f"unknown --static-sections value(s): {', '.join(unknown)} "
                f"(valid: {', '.join(ag.VALID_SECTIONS)})"
            )

    report = ag.run_audit(game_dir, radical_root, repo_root=repo_root, sections=sections)
    md = ag.format_report_markdown(report)
    errors = list(report.get("issues_summary", {}).get("errors", []))
    warnings = list(report.get("issues_summary", {}).get("warnings", []))
    return {
        "suite": "static",
        "status": "FAIL" if errors else "PASS",
        "elapsed_seconds": round(time.perf_counter() - t0, 3),
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "error_count": len(errors),
            "warning_count": len(warnings),
            "sections_run": sorted(report.get("sections", {}).keys()),
        },
        "report": report,
        "markdown": md,
    }


# ====================================================================================================
# Suite 2: --suite icalls (Macro-aware Unity icall-gap allowlist & #ifdef __vita__ parity checker)
# ====================================================================================================


def load_icall_allowlist(path: Path) -> dict:
    """Load structured JSON icall allowlist (tools/icall_allowlist.json)."""
    if not path.is_file():
        raise ValueError(f"icall allowlist file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in icall allowlist {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        raise ValueError(f"icall allowlist {path} must be a JSON object with an 'entries' dict")
    return data


def _load_radical_audit_icalls(radical_root: Path):
    """Load Radical's macro-aware tools/audit_icalls.py; fail closed if unavailable."""
    if not (radical_root / "runtime").is_dir():
        raise ValueError(f"--radical has no runtime/ directory: {radical_root}")
    upstream = radical_root / "tools" / "audit_icalls.py"
    if not upstream.is_file():
        raise ValueError(
            f"missing Radical macro-aware icall auditor: {upstream} "
            "(fail-closed: refusing lossy regex fallback)"
        )
    return _load_module_by_path("radical_audit_icalls", upstream)


def resolve_default_cpp_dir(repo_root: Path = REPO) -> Path | None:
    """Locate the port's compiled dn2cpp cpp/ directory (preferring armv7-dn2cpp)."""
    candidates = (
        repo_root / "work" / "recovered-build" / "armv7-dn2cpp" / "cpp",
        repo_root / "work" / "recovered-build" / "x64-dn2cpp" / "cpp",
        repo_root / "work" / "recovered" / "x64-release-dn2cpp" / "il2cpp" / "cpp",
    )
    for c in candidates:
        if c.is_dir():
            return c
    return None


def run_icalls_suite(
    radical_root: Path,
    *,
    cpp_dir: Path | None = None,
    icall_list: Path | None = None,
    allowlist_path: Path = DEFAULT_ALLOWLIST,
    physics3d: bool | None = None,
    navmesh: bool | None = None,
    backend: str = "auto",
) -> dict:
    """Audit dn2cpp-referenced Unity icalls against Radical's macro-aware PC/Vita registry and allowlist."""
    t0 = time.perf_counter()
    ai = _load_radical_audit_icalls(radical_root)

    allowlist = load_icall_allowlist(allowlist_path)
    build_flags = allowlist.get("build_flags", {})
    use_p3d = bool(build_flags.get("physics3d", False)) if physics3d is None else bool(physics3d)
    use_nav = bool(build_flags.get("navmesh", False)) if navmesh is None else bool(navmesh)
    allow_entries: dict = allowlist["entries"]

    if cpp_dir is not None and icall_list is not None:
        raise ValueError("pass only one of --cpp-dir or --icall-list")
    if icall_list is not None:
        refs, source_files = ai.extract_list_icalls(icall_list)
        source_desc = str(icall_list)
    else:
        if cpp_dir is None:
            raise ValueError(
                "no dn2cpp cpp/ directory found; build dn2cpp or pass --cpp-dir / --icall-list"
            )
        refs, source_files = ai.extract_cpp_icalls(cpp_dir)
        source_desc = str(cpp_dir)

    if not refs:
        raise ValueError(f"0 icall references extracted from {source_desc} (fail-closed)")

    pc_reg, vita_reg, used_backend = ai.extract_registered_icalls(
        radical_root, physics3d=use_p3d, navmesh=use_nav, backend=backend
    )
    if not use_p3d or not use_nav:
        all_pc, all_vita, _ = ai.extract_registered_icalls(
            radical_root, physics3d=True, navmesh=True, backend=backend
        )
        all_reg = dict(all_pc)
        all_reg.update(all_vita)
    else:
        all_reg = dict(pc_reg)
        all_reg.update(vita_reg)

    by_base: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for ic in pc_reg:
        by_base[ai.base_key(ic)].add(ic)
    for ic in vita_reg:
        by_base[ai.base_key(ic)].add(ic)

    implemented_both: list[str] = []
    implemented_vita_only: list[str] = []
    pc_only_vita_gaps: list[dict] = []
    unreviewed_stubs: list[dict] = []
    allowlisted_stubs: list[dict] = []
    feature_guarded_off: list[dict] = []

    for ic in sorted(refs):
        meta = refs[ic]
        in_pc = ai.is_implemented(ic, pc_reg)
        in_vita = ai.is_implemented(ic, vita_reg)
        if in_pc and in_vita:
            implemented_both.append(ic)
            continue
        if in_pc and not in_vita:
            # PC-only (#ifndef __vita__) icall hit -> ALWAYS a hard failure!
            pc_only_vita_gaps.append({
                "icall": ic,
                "pc_file": ai.registered_source(ic, pc_reg),
                "occurrences": meta["occurrences"],
                "files": meta["files"],
            })
            continue
        if in_vita and not in_pc:
            implemented_vita_only.append(ic)
            continue

        # Not implemented under active build flags. Classify cause & check allowlist.
        in_all = ai.is_implemented(ic, all_reg)
        related = sorted(by_base.get(ai.base_key(ic), set()))
        if in_all:
            kind = "feature_guarded_off"
        elif related:
            kind = "signature_mismatch"
        else:
            kind = "unimplemented"

        allow_meta = allow_entries.get(ic)
        entry = {
            "icall": ic,
            "kind": kind,
            "occurrences": meta["occurrences"],
            "files": meta["files"],
        }
        if related:
            entry["related"] = related[:4]
        if in_all:
            entry["feature_file"] = ai.registered_source(ic, all_reg)
            feature_guarded_off.append(entry)

        # Sentinel P0/P1 icalls implemented in radical#935 can NEVER be allowlisted away.
        if allow_meta is None or ic in RADICAL_935_SENTINEL_SET:
            unreviewed_stubs.append(entry)
        else:
            entry["tier"] = allow_meta.get("tier", "Reviewed")
            entry["group"] = allow_meta.get("group", "Reviewed")
            allowlisted_stubs.append(entry)

    implemented_set = set(implemented_both)
    stale_allowlist = sorted(ic for ic in allow_entries if ic in implemented_set)

    # Mandatory enforcement of ALL 16 radical#935 P0/P1 sentinel icalls against Radical's registry!
    sentinel_implemented = [
        ic for ic in RADICAL_935_SENTINEL_ICALLS
        if ai.is_implemented(ic, pc_reg) and ai.is_implemented(ic, vita_reg)
    ]
    sentinel_missing = [ic for ic in RADICAL_935_SENTINEL_ICALLS if ic not in sentinel_implemented]
    sentinel_referenced = [ic for ic in RADICAL_935_SENTINEL_ICALLS if ic in refs]

    errors: list[str] = []
    warnings: list[str] = []
    if pc_only_vita_gaps:
        errors.append(
            f"{len(pc_only_vita_gaps)} PC-only (#ifndef __vita__) icall(s) referenced by game "
            f"(first: {pc_only_vita_gaps[0]['icall']})"
        )
    if sentinel_missing:
        errors.append(
            f"{len(sentinel_missing)}/{len(RADICAL_935_SENTINEL_ICALLS)} mandatory radical#935 P0/P1 "
            f"sentinel icall(s) missing from PC+Vita registry (first: {sentinel_missing[0]})"
        )
    if unreviewed_stubs:
        errors.append(
            f"{len(unreviewed_stubs)} unreviewed stubbed icall(s) not in allowlist "
            f"(first: {unreviewed_stubs[0]['icall']})"
        )
    if stale_allowlist:
        warnings.append(
            f"{len(stale_allowlist)} allowlisted icall(s) are now implemented in Radical and can be pruned"
        )

    group_counts: dict[str, int] = collections.Counter(e["group"] for e in allowlisted_stubs)

    return {
        "suite": "icalls",
        "status": "FAIL" if errors else "PASS",
        "elapsed_seconds": round(time.perf_counter() - t0, 3),
        "errors": errors,
        "warnings": warnings,
        "config": {
            "source": source_desc,
            "source_files": source_files,
            "allowlist": str(allowlist_path),
            "physics3d": use_p3d,
            "navmesh": use_nav,
            "backend": f"radical/audit_icalls:{used_backend}",
        },
        "summary": {
            "referenced_total": len(refs),
            "implemented_both": len(implemented_both),
            "implemented_vita_only": len(implemented_vita_only),
            "pc_only_vita_gaps": len(pc_only_vita_gaps),
            "unreviewed_stubs": len(unreviewed_stubs),
            "allowlisted_stubs": len(allowlisted_stubs),
            "feature_guarded_off": len(feature_guarded_off),
            "stale_allowlist_now_implemented": len(stale_allowlist),
            "registered_pc": len(pc_reg),
            "registered_vita": len(vita_reg),
            "radical_935_sentinels_total": len(RADICAL_935_SENTINEL_ICALLS),
            "radical_935_sentinels_referenced": len(sentinel_referenced),
            "radical_935_sentinels_implemented": len(sentinel_implemented),
            "radical_935_sentinels_missing": len(sentinel_missing),
        },
        "pc_only_vita_gaps": pc_only_vita_gaps,
        "unreviewed_stubs": unreviewed_stubs,
        "allowlisted_by_group": dict(sorted(group_counts.items())),
        "stale_allowlist": stale_allowlist,
        "radical_935_sentinels": {
            "implemented": sentinel_implemented,
            "missing": sentinel_missing,
        },
    }


# ====================================================================================================
# Suite 3: --suite perf (Rolling-Window Performance & Audio Telemetry Sweeper)
# ====================================================================================================

_RADICAL_LOG_RECOGNIZED_RE = re.compile(
    r"^(?:"
    r"[IWEF]\s+(?:host|shader|shacccg|icalls|audio|profile|script|scene|progress|mem|player|"
    r"render|physics|physics2d|physics3d|particles|ui|anim|animator|input|gxm|d3d11|vk|runtime|"
    r"assets|asset|save|tp|texture|gc|video|fmod|core|vita|crash|il2cpp|dn2cpp|debug|bench|"
    r"console|log)\b"
    r"|RESULT\s+exit\s+\d+"
    r"|RUB_[A-Z0-9_]+\b"
    r"|\[frame\s+\d+\]\s+\S"
    r")"
)
_FMOD_EV_RE = re.compile(r"RUB_FMOD_EV\s+f=(\d+)\s+(.*)$")
_FMOD_PLAYING_SILENTLY_RE = re.compile(r"playing silently", re.IGNORECASE)
_DECODE_CACHE_RE = re.compile(r"decoded once:.*?(\d+)\s+let go", re.IGNORECASE)
_DECODE_EVICT_ALT_RE = re.compile(r"decode_cache[^\n]*?evict\w*[\s:=]+(\d+)", re.IGNORECASE)
_PROFILE_FRAME_HDR_RE = re.compile(r"\bprofile\s+frame\s+(\d+):\s+([0-9.]+)\s+ms\s+of\s+work")
_PROFILE_COUNTER_ROW_RE = re.compile(
    r"^\s*(?:[IWD]\s+profile\s+)?([0-9.]+)\s+ms\s+self\s+([0-9.]+)\s+ms\s+total\s+(\d+)\s+calls\s+(.+?)\s*$"
)
_PROFILE_WINDOW_HDR_RE = re.compile(r"^#\s*frames\s+(\d+)-(\d+):\s+(\d+)\s+frames\b")
_LOG_ERROR_PREFIX_RE = re.compile(r"^(?:[EF]\s+\S+|\[[EF]\])")
_MANAGED_EXCEPTION_RE = re.compile(
    r"(?:Unhandled\s+exception|NullReferenceException|MissingReferenceException|"
    r"IndexOutOfRangeException|ArgumentOutOfRangeException|InvalidOperationException|"
    r"DivideByZeroException|StackOverflowException|ExecutionEngineException|"
    r"TypeInitializationException|TargetInvocationException|KeyNotFoundException)"
)
_SHADER_MISS_WARN_RE = re.compile(r"shader cache miss\s*\(", re.IGNORECASE)
_SHADER_SUMMARY_RE = re.compile(
    r"(\d+)\s+compiled at run time(?:\s*\((\d+)\s+misses?\))?",
    re.IGNORECASE,
)
_TEST_CALLS_ALLOW_RE = re.compile(r'RADICAL_TEST_CALLS_ALLOW\s*=\s*"([^"]+)"')
_ROUTE_END_RE = re.compile(r"^\s*frame\s+(\d+)\s+end\b")

_REQUIRED_FRAMES_COLS = frozenset({"frame", "work_ms"})


def parse_frames_tsv(path: Path) -> list[dict[str, float]]:
    """Strictly parse frames.tsv; fail closed on missing columns, malformed rows, or NaN/Inf."""
    if not path.is_file():
        raise ValueError(f"frames.tsv not found: {path}")
    rows: list[dict[str, float]] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = next(reader, None)
        if not header or header == [""]:
            raise ValueError(f"frames.tsv has no header (empty): {path}")
        missing_cols = sorted(_REQUIRED_FRAMES_COLS - set(header))
        if missing_cols:
            raise ValueError(
                f"frames.tsv missing required column(s) {', '.join(missing_cols)}: {path}"
            )
        ncols = len(header)
        prev_frame: int | None = None
        for lineno, values in enumerate(reader, 2):
            if not values:
                continue
            if len(values) != ncols:
                raise ValueError(
                    f"frames.tsv:{lineno}: malformed row ({len(values)} cols, expected {ncols}): {path}"
                )
            rec: dict[str, float] = {}
            for k, v in zip(header, values):
                try:
                    fv = float(v)
                except ValueError as exc:
                    raise ValueError(
                        f"frames.tsv:{lineno}: non-numeric value {v!r} in column {k!r}: {path}"
                    ) from exc
                if not math.isfinite(fv):
                    raise ValueError(
                        f"frames.tsv:{lineno}: non-finite value {v!r} in column {k!r}: {path}"
                    )
                rec[k] = fv
            fr_val = rec["frame"]
            fr_int = int(fr_val)
            if fr_val != fr_int:
                raise ValueError(
                    f"frames.tsv:{lineno}: non-integer frame index {fr_val!r}: {path}"
                )
            if prev_frame is not None and fr_int <= prev_frame:
                raise ValueError(
                    f"frames.tsv:{lineno}: non-increasing/duplicate frame index {fr_int} "
                    f"(previous {prev_frame}): {path}"
                )
            prev_frame = fr_int
            rows.append(rec)
    if not rows:
        raise ValueError(f"frames.tsv has no valid frame rows: {path}")
    return rows


def parse_gpu_cost_tsv(path: Path, *, required: bool = False) -> dict[int, dict] | None:
    """Parse gpu-cost.tsv keyed by frame number; fail closed if required & missing or corrupt."""
    if not path.is_file():
        if required:
            raise ValueError(f"expected gpu-cost.tsv not found (RADICAL_GPU_COST=1 was active): {path}")
        return None
    out: dict[int, dict] = {}
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        if not reader.fieldnames or "frame" not in reader.fieldnames or "est_ms" not in reader.fieldnames:
            raise ValueError(f"gpu-cost.tsv missing required columns ('frame', 'est_ms'): {path}")
        for lineno, row in enumerate(reader, 2):
            try:
                frame = int(float(row["frame"]))
                est_ms = float(row["est_ms"])
                draws = float(row.get("draws", 0.0) or 0.0)
                mpx_default = float(row.get("mpx_default", 0.0) or 0.0)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"gpu-cost.tsv:{lineno}: malformed numeric row: {path}") from exc
            if not (math.isfinite(est_ms) and math.isfinite(draws) and math.isfinite(mpx_default)):
                raise ValueError(f"gpu-cost.tsv:{lineno}: non-finite value in row: {path}")
            out[frame] = {
                "est_ms": est_ms,
                "draws": draws,
                "mpx_default": mpx_default,
                "top": (row.get("top") or "").strip(),
            }
    if not out:
        raise ValueError(f"gpu-cost.tsv has no frame rows: {path}")
    return out


def parse_profile_tsv(path: Path, *, require_window_header: bool = False) -> dict | None:
    """Parse profile-window.tsv or profile.tsv, extracting optional '# frames A-B: N frames' header."""
    if not path.is_file():
        return None
    rows: list[dict] = []
    header_frames: int | None = None
    frame_range: list[int] | None = None
    header: list[str] | None = None
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.rstrip("\r\n")
            if not line:
                continue
            if line.startswith("#"):
                m = _PROFILE_WINDOW_HDR_RE.match(line)
                if m:
                    frame_range = [int(m.group(1)), int(m.group(2))]
                    header_frames = int(m.group(3))
                    if header_frames <= 0:
                        raise ValueError(f"{path}:{lineno}: invalid included frame count {header_frames}")
                continue
            parts = line.split("\t")
            if header is None:
                if len(parts) < 4 or parts[:4] != ["name", "calls", "total_ms", "self_ms"]:
                    raise ValueError(f"{path}:{lineno}: unexpected profile TSV header: {parts}")
                header = parts
                continue
            if len(parts) < 4:
                raise ValueError(f"{path}:{lineno}: malformed profile TSV row: {line!r}")
            try:
                calls = int(parts[1])
                total_ms = float(parts[2])
                self_ms = float(parts[3])
            except ValueError as exc:
                raise ValueError(f"{path}:{lineno}: non-numeric profile TSV row: {line!r}") from exc
            if not (math.isfinite(total_ms) and math.isfinite(self_ms)):
                raise ValueError(f"{path}:{lineno}: non-finite profile TSV value: {line!r}")
            rows.append({
                "name": parts[0],
                "calls": calls,
                "total_ms": total_ms,
                "self_ms": self_ms,
            })
    if header is None:
        raise ValueError(f"profile TSV is empty or missing header: {path}")
    if require_window_header and header_frames is None:
        raise ValueError(
            f"{path}: missing required '# frames <first>-<last>: <N> frames' header"
        )
    return {
        "path": str(path),
        "rows": rows,
        "header_frames": header_frames,
        "frame_range": frame_range,
    }


def _classify_profile_counter(name: str) -> str | None:
    """Map a Radical profile counter name to one of the 5 tracked hot icall/subsystem buckets."""
    if "OverlapCollider" in name or "Collider2D::Overlap" in name:
        return "overlap_collider"
    if (
        "HasPropertyBlock" in name
        or "GetPropertyBlock" in name
        or "SetPropertyBlock" in name
        or "MaterialPropertyBlock::" in name
        or "MaterialPropertyBlock." in name
    ):
        return "property_block"
    if "Shader::PropertyToID" in name or "Shader.PropertyToID" in name:
        return "property_to_id"
    low = name.lower()
    if "scene_particles" in low or "particles:" in low or "particlesystem" in low:
        return "particles"
    if "anim: animators" in low or "animator::" in low:
        return "animators"
    return None


def parse_radical_log_telemetry(path: Path) -> dict:
    """Strictly parse radical.log; fail closed on missing, empty, or unrecognizable logs."""
    if not path.is_file():
        raise ValueError(f"radical.log not found: {path}")

    res = {
        "fmod_steals_by_frame": collections.defaultdict(int),
        "fmod_revives_by_frame": collections.defaultdict(int),
        "fmod_drops_by_frame": collections.defaultdict(int),
        "fmod_silent_lines": [],
        "decode_cache_evictions": 0,
        "profile_by_frame": collections.defaultdict(
            lambda: {
                "overlap_collider_calls": 0,
                "property_block_calls": 0,
                "property_to_id_calls": 0,
                "particles_ms": 0.0,
                "animators_ms": 0.0,
            }
        ),
        "runtime_errors": [],
        "shader_compile_miss_warnings": [],
        "shader_compile_miss_summary": 0,
        "shader_compile_miss_summary_lines": [],
    }

    non_empty_lines = 0
    recognized_lines = 0
    cur_profile_frame: int | None = None
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.rstrip("\r\n")
            if not line.strip():
                cur_profile_frame = None
                continue
            non_empty_lines += 1
            if _RADICAL_LOG_RECOGNIZED_RE.search(line):
                recognized_lines += 1

            # FMOD trace events (RUBINITE_FMOD_TRACE=1)
            fm = _FMOD_EV_RE.search(line)
            if fm:
                fr = int(fm.group(1))
                body = fm.group(2)
                if body.startswith("voice stolen from") or body.startswith("steal "):
                    res["fmod_steals_by_frame"][fr] += 1
                elif body.startswith("voice revived"):
                    res["fmod_revives_by_frame"][fr] += 1
                elif body.startswith("voice dropped"):
                    res["fmod_drops_by_frame"][fr] += 1

            # FMOD silent fallback diagnostic ("RUB_FMOD no event data ...: playing silently")
            if _FMOD_PLAYING_SILENTLY_RE.search(line):
                res["fmod_silent_lines"].append({"line": lineno, "text": line[:240]})

            # Decode cache evictions
            dm = _DECODE_CACHE_RE.search(line)
            if dm:
                res["decode_cache_evictions"] = max(res["decode_cache_evictions"], int(dm.group(1)))
            else:
                dm2 = _DECODE_EVICT_ALT_RE.search(line)
                if dm2:
                    res["decode_cache_evictions"] = max(res["decode_cache_evictions"], int(dm2.group(1)))

            # Slow-frame profile breakdowns (RADICAL_PROFILE=1)
            pm = _PROFILE_FRAME_HDR_RE.search(line)
            if pm:
                cur_profile_frame = int(pm.group(1))
            elif cur_profile_frame is not None:
                cm = _PROFILE_COUNTER_ROW_RE.match(line)
                if cm:
                    self_ms = float(cm.group(1))
                    calls = int(cm.group(3))
                    cname = cm.group(4)
                    bucket = _classify_profile_counter(cname)
                    if bucket == "overlap_collider":
                        res["profile_by_frame"][cur_profile_frame]["overlap_collider_calls"] += calls
                    elif bucket == "property_block":
                        res["profile_by_frame"][cur_profile_frame]["property_block_calls"] += calls
                    elif bucket == "property_to_id":
                        res["profile_by_frame"][cur_profile_frame]["property_to_id_calls"] += calls
                    elif bucket == "particles":
                        res["profile_by_frame"][cur_profile_frame]["particles_ms"] += self_ms
                    elif bucket == "animators":
                        res["profile_by_frame"][cur_profile_frame]["animators_ms"] += self_ms
                elif "more counters)" not in line:
                    cur_profile_frame = None

            # Runtime E/F errors and managed exceptions
            if _LOG_ERROR_PREFIX_RE.match(line) or _MANAGED_EXCEPTION_RE.search(line):
                if not line.startswith("I icalls") and not line.startswith("W icalls"):
                    res["runtime_errors"].append({"line": lineno, "text": line[:240]})

            # Shader compile misses: separate warning lines from cumulative shacccg summary lines
            if _SHADER_MISS_WARN_RE.search(line):
                res["shader_compile_miss_warnings"].append({"line": lineno, "text": line[:240]})
            else:
                sm = _SHADER_SUMMARY_RE.search(line)
                if sm:
                    compiled_cnt = int(sm.group(1))
                    misses_cnt = int(sm.group(2)) if sm.group(2) is not None else 0
                    # Benign ONLY when BOTH compiled == 0 and misses == 0!
                    if compiled_cnt > 0 or misses_cnt > 0:
                        reported = max(compiled_cnt, misses_cnt)
                        res["shader_compile_miss_summary"] = max(
                            res["shader_compile_miss_summary"], reported
                        )
                        res["shader_compile_miss_summary_lines"].append(
                            {"line": lineno, "compiled": compiled_cnt, "misses": misses_cnt, "text": line[:240]}
                        )

    if non_empty_lines == 0:
        raise ValueError(f"radical.log is empty: {path}")
    if recognized_lines == 0:
        raise ValueError(
            f"radical.log contains no recognizable Radical log lines ({non_empty_lines} line(s)): {path}"
        )
    return res


def _compute_profile_rates(prof_data: dict | None, fallback_frames: int) -> tuple[dict[str, float | None], str, int | None]:
    """Compute per-frame hot icall/subsystem rates from profile-window.tsv or profile.tsv."""
    if prof_data is None:
        return (
            {
                "overlap_collider_per_f": None,
                "property_block_per_f": None,
                "property_to_id_per_f": None,
                "particles_ms_per_f": None,
                "animators_ms_per_f": None,
            },
            "unavailable",
            None,
        )
    denom = prof_data["header_frames"] if prof_data["header_frames"] is not None else max(1, fallback_frames)
    rates: dict[str, float | None] = {
        "overlap_collider_per_f": 0.0,
        "property_block_per_f": 0.0,
        "property_to_id_per_f": 0.0,
        "particles_ms_per_f": 0.0,
        "animators_ms_per_f": 0.0,
    }
    for pr in prof_data["rows"]:
        bucket = _classify_profile_counter(pr["name"])
        if bucket == "overlap_collider":
            rates["overlap_collider_per_f"] += pr["calls"] / denom
        elif bucket == "property_block":
            rates["property_block_per_f"] += pr["calls"] / denom
        elif bucket == "property_to_id":
            rates["property_to_id_per_f"] += pr["calls"] / denom
        elif bucket == "particles":
            rates["particles_ms_per_f"] += pr["self_ms"] / denom
        elif bucket == "animators":
            rates["animators_ms_per_f"] += pr["self_ms"] / denom
    src = Path(prof_data["path"]).name
    return rates, src, denom


def evaluate_perf_run(
    run_dir: Path,
    *,
    label: str | None = None,
    window_frames: int = 50,
    window_seconds: float = 1.0,
    window_step: int = 1,
    warmup_frames: int = 10,
    fps: float = 50.0,
    thresholds: dict | None = None,
    is_vita_log: bool | None = None,
    expect_shader_cache: bool = False,
) -> dict:
    """Evaluate a PC Vita-emulated OR real PS Vita run folder using stride-1 rolling 1s windows."""
    if not run_dir.is_dir():
        raise ValueError(f"perf run directory not found: {run_dir}")
    if window_frames <= 0:
        raise ValueError(f"--window-frames must be positive, got {window_frames}")
    if window_step <= 0:
        raise ValueError(f"--window-step must be positive, got {window_step}")

    # Support passing either <work> or <work>/run
    base_dir = run_dir / "run" if (run_dir / "run" / "frames.tsv").is_file() else run_dir
    frames_path = base_dir / "frames.tsv"
    log_path = base_dir / "radical.log"
    gpu_cost_path = base_dir / "gpu-cost.tsv"
    prof_win_path = base_dir / "profile-window.tsv"
    prof_all_path = base_dir / "profile.tsv"

    rows = parse_frames_tsv(frames_path)
    log_tel = parse_radical_log_telemetry(log_path)
    gpu_cost = parse_gpu_cost_tsv(gpu_cost_path, required=expect_shader_cache)
    prof_win_data = parse_profile_tsv(prof_win_path, require_window_header=True)
    prof_all_data = parse_profile_tsv(prof_all_path)

    th = dict(DEFAULT_PERF_THRESHOLDS)
    if thresholds:
        th.update(thresholds)

    # Auto-detect real Vita console logs from Vita-only columns in frames.tsv.
    first_keys = set(rows[0].keys())
    if is_vita_log is None:
        is_vita_log = bool({"disp_missed", "cdram_used_mib", "gpu_wait_ms"} & first_keys)

    work_ms_p90_limit = float(th["work_ms_p90"] if is_vita_log else th["pc_work_ms_p90"])

    # Fail closed on insufficient frame coverage (never shrink a 1-row file into a passing 1-frame window).
    eval_rows = [r for r in rows if int(r["frame"]) >= warmup_frames]
    if len(eval_rows) < window_frames:
        raise ValueError(
            f"insufficient frame coverage in {frames_path}: "
            f"{len(eval_rows)} frame(s) after warmup={warmup_frames} (total={len(rows)}), "
            f"need at least window_frames={window_frames}"
        )

    if expect_shader_cache and gpu_cost is not None:
        covered = sum(1 for r in eval_rows if int(r["frame"]) in gpu_cost)
        if covered < max(1, len(eval_rows) // 2):
            raise ValueError(
                f"incomplete gpu-cost.tsv coverage: {covered}/{len(eval_rows)} eval frames present in {gpu_cost_path}"
            )

    n = len(eval_rows)
    frame_ids = [int(r["frame"]) for r in eval_rows]
    # Use wall-clock frame_ms ONLY on real-time Vita console logs. On fixed-dt headless PC runs
    # (RADICAL_FIXED_DT=50), unpaced wall frame_ms is ~1-2ms while simulated game/audio time advances
    # at 1/fps (20ms per frame), so use simulated fixed-dt timestamps there.
    use_wall_frame_ms = bool(is_vita_log and ("frame_ms" in first_keys))
    cum_ms = [0.0] * (n + 1)
    default_dt = 1000.0 / max(fps, 1.0)
    for idx, r in enumerate(eval_rows):
        if use_wall_frame_ms:
            dt = float(r["frame_ms"])
            if dt <= 0.0:
                dt = default_dt
        else:
            delta_frames = (frame_ids[idx] - frame_ids[idx - 1]) if idx > 0 else 1
            dt = max(1, delta_frames) * default_dt
        cum_ms[idx + 1] = cum_ms[idx] + dt

    # Build stride-1 rolling windows:
    # - On real-time Vita logs (use_wall_frame_ms), each window spans >= window_seconds real seconds
    #   (e.g. ~60 frames at 60 fps -> 1.0s), catching 6 steals in 1 real second cleanly!
    # - On fixed-dt PC runs, each window spans window_frames simulated frames (50 frames = 1.0s at 50 Hz).
    win_spans: list[tuple[int, int, float]] = []
    if use_wall_frame_ms:
        target_ms = window_seconds * 1000.0
        j = 0
        for i in range(0, n, window_step):
            if j < i + 1:
                j = i + 1
            while j < n and (cum_ms[j] - cum_ms[i]) < target_ms:
                j += 1
            dur_ms = cum_ms[j] - cum_ms[i]
            if dur_ms < target_ms and i > 0:
                # Include one trailing window (normalized by >= window_seconds below) so tail bursts aren't lost.
                win_spans.append((i, j, max(dur_ms / 1000.0, 1e-6)))
                break
            win_spans.append((i, j, max(dur_ms / 1000.0, 1e-6)))
        if not win_spans:
            win_spans.append((0, n, max((cum_ms[n] - cum_ms[0]) / 1000.0, 1e-6)))
    else:
        for i in range(0, n - window_frames + 1, window_step):
            j = i + window_frames
            win_spans.append((i, j, max((cum_ms[j] - cum_ms[i]) / 1000.0, 1e-6)))
        last_i = n - window_frames
        if win_spans[-1][0] != last_i:
            win_spans.append((last_i, n, max((cum_ms[n] - cum_ms[last_i]) / 1000.0, 1e-6)))

    fmod_steals = log_tel["fmod_steals_by_frame"]
    fmod_revives = log_tel["fmod_revives_by_frame"]
    fmod_drops = log_tel["fmod_drops_by_frame"]
    prof_by_frame = log_tel["profile_by_frame"]

    draw_col = "device_draws" if "device_draws" in first_keys else (
        "draw_mesh" if "draw_mesh" in first_keys else None
    )
    has_gpu_cost = gpu_cost is not None and bool(gpu_cost)
    has_disp = "disp_missed" in first_keys
    has_au_gaps = "au_out_gaps" in first_keys

    # Prefix sums for O(1) per-window audio/display aggregation even at stride=1!
    p_steals = [0] * (n + 1)
    p_revives = [0] * (n + 1)
    p_drops = [0] * (n + 1)
    p_au_gaps = [0] * (n + 1)
    p_disp = [0] * (n + 1)
    draws_arr = [float(r[draw_col]) for r in eval_rows] if draw_col else None
    work_arr = [float(r["work_ms"]) for r in eval_rows]
    est_arr = [gpu_cost[f]["est_ms"] if (has_gpu_cost and f in gpu_cost) else None for f in frame_ids]

    for idx, f in enumerate(frame_ids):
        # Include any events between previous eval frame and this frame (handles skipped frame numbers cleanly).
        prev_f = frame_ids[idx - 1] + 1 if idx > 0 else f
        st_c = rev_c = drp_c = 0
        for ff in range(prev_f, f + 1):
            st_c += fmod_steals.get(ff, 0)
            rev_c += fmod_revives.get(ff, 0)
            drp_c += fmod_drops.get(ff, 0)
        p_steals[idx + 1] = p_steals[idx] + st_c
        p_revives[idx + 1] = p_revives[idx] + rev_c
        p_drops[idx + 1] = p_drops[idx] + drp_c
        p_au_gaps[idx + 1] = p_au_gaps[idx] + (int(eval_rows[idx]["au_out_gaps"]) if has_au_gaps else 0)
        p_disp[idx + 1] = p_disp[idx] + (int(eval_rows[idx]["disp_missed"]) if has_disp else 0)

    red_flag_windows: list[dict] = []
    worst_summary: dict[str, float | int | None] = {
        "device_draws_p90": 0.0 if draw_col else None,
        "device_draws_max": 0.0 if draw_col else None,
        "gpu_est_ms_p90": 0.0 if has_gpu_cost else None,
        "gpu_est_ms_max": 0.0 if has_gpu_cost else None,
        "work_ms_p90": 0.0,
        "work_ms_max": 0.0,
        "fmod_steals_per_sec": 0.0,
        "fmod_revives_per_sec": 0.0,
        "fmod_drops_window_max": 0,
        "au_out_gaps_window_max": 0 if has_au_gaps else None,
        "disp_missed_window_max": 0 if has_disp else None,
        "overlap_collider_per_f": None,
        "property_block_per_f": None,
        "property_to_id_per_f": None,
        "particles_ms_per_f": None,
        "animators_ms_per_f": None,
    }

    for i, j, w_sec in win_spans:
        f_lo = frame_ids[i]
        f_hi = frame_ids[j - 1]
        draws_p90: float | None = None
        draws_max: float | None = None
        if draws_arr is not None:
            dv = draws_arr[i:j]
            draws_p90 = quantile(dv, 0.90)
            draws_max = max(dv)
            worst_summary["device_draws_p90"] = max(float(worst_summary["device_draws_p90"]), draws_p90)
            worst_summary["device_draws_max"] = max(float(worst_summary["device_draws_max"]), draws_max)

        wv = work_arr[i:j]
        work_p90 = quantile(wv, 0.90)
        work_max = max(wv)
        worst_summary["work_ms_p90"] = max(float(worst_summary["work_ms_p90"]), work_p90)
        worst_summary["work_ms_max"] = max(float(worst_summary["work_ms_max"]), work_max)

        au_gaps = (p_au_gaps[j] - p_au_gaps[i]) if has_au_gaps else None
        if au_gaps is not None:
            worst_summary["au_out_gaps_window_max"] = max(int(worst_summary["au_out_gaps_window_max"]), au_gaps)

        disp_missed = (p_disp[j] - p_disp[i]) if has_disp else None
        if disp_missed is not None:
            worst_summary["disp_missed_window_max"] = max(int(worst_summary["disp_missed_window_max"]), disp_missed)

        est_p90: float | None = None
        est_max: float | None = None
        est_top = ""
        if has_gpu_cost:
            ev = [x for x in est_arr[i:j] if x is not None]
            if ev:
                est_p90 = quantile(ev, 0.90)
                est_max = max(ev)
                worst_summary["gpu_est_ms_p90"] = max(float(worst_summary["gpu_est_ms_p90"]), est_p90)
                worst_summary["gpu_est_ms_max"] = max(float(worst_summary["gpu_est_ms_max"]), est_max)
                worst_f = max((f for f in frame_ids[i:j] if f in gpu_cost), key=lambda f: gpu_cost[f]["est_ms"])
                est_top = gpu_cost[worst_f].get("top", "")

        steals_cnt = p_steals[j] - p_steals[i]
        revives_cnt = p_revives[j] - p_revives[i]
        drops_cnt = p_drops[j] - p_drops[i]
        # Floor rate denominator to the target window duration (1.0s for real-time wall-clock windows,
        # window_frames / fps for fixed-dt windows) so partial trailing windows never inflate rates
        # while shorter fixed-dt windows (e.g. --window-frames 25 at 50 Hz = 0.50s) report true /sec rates.
        target_rate_sec = window_seconds if use_wall_frame_ms else (window_frames / max(fps, 1.0))
        rate_denom = max(w_sec, target_rate_sec)
        steals_per_s = steals_cnt / rate_denom
        revives_per_s = revives_cnt / rate_denom
        worst_summary["fmod_steals_per_sec"] = max(float(worst_summary["fmod_steals_per_sec"]), steals_per_s)
        worst_summary["fmod_revives_per_sec"] = max(float(worst_summary["fmod_revives_per_sec"]), revives_per_s)
        worst_summary["fmod_drops_window_max"] = max(int(worst_summary["fmod_drops_window_max"]), drops_cnt)

        # Per-frame slow-frame profile breakdowns inside this window
        ov_max = pb_max = pt_max = pa_max = an_max = None
        if prof_by_frame:
            sampled = [prof_by_frame[f] for f in frame_ids[i:j] if f in prof_by_frame]
            if sampled:
                ov_max = float(max(s["overlap_collider_calls"] for s in sampled))
                pb_max = float(max(s["property_block_calls"] for s in sampled))
                pt_max = float(max(s["property_to_id_calls"] for s in sampled))
                pa_max = float(max(s["particles_ms"] for s in sampled))
                an_max = float(max(s["animators_ms"] for s in sampled))
                for key, val in (
                    ("overlap_collider_per_f", ov_max),
                    ("property_block_per_f", pb_max),
                    ("property_to_id_per_f", pt_max),
                    ("particles_ms_per_f", pa_max),
                    ("animators_ms_per_f", an_max),
                ):
                    cur = worst_summary[key]
                    worst_summary[key] = val if cur is None else max(float(cur), val)

        reasons: list[str] = []
        if draws_p90 is not None and draws_p90 > th["device_draws_p90"]:
            reasons.append(f"device_draws_p90={draws_p90:.0f}>{th['device_draws_p90']:.0f}")
        if draws_max is not None and draws_max > th["device_draws_max"]:
            reasons.append(f"device_draws_max={draws_max:.0f}>{th['device_draws_max']:.0f}")
        if est_p90 is not None and est_p90 > th["gpu_est_ms_p90"]:
            reasons.append(f"gpu_est_ms_p90={est_p90:.2f}>{th['gpu_est_ms_p90']:.1f}")
        if est_max is not None and est_max > th["gpu_est_ms_max"]:
            reasons.append(f"gpu_est_ms_max={est_max:.2f}>{th['gpu_est_ms_max']:.1f}")
        if work_p90 > work_ms_p90_limit:
            reasons.append(f"work_ms_p90={work_p90:.2f}>{work_ms_p90_limit:.2f}")
        if is_vita_log and disp_missed is not None and disp_missed > th["vita_disp_missed_per_window"]:
            reasons.append(f"disp_missed={disp_missed}>{int(th['vita_disp_missed_per_window'])}")
        if steals_per_s > th["fmod_steals_per_sec"]:
            reasons.append(f"fmod_steals/s={steals_per_s:.1f}>{th['fmod_steals_per_sec']:.1f}")
        if revives_per_s > th["fmod_revives_per_sec"]:
            reasons.append(f"fmod_revives/s={revives_per_s:.1f}>{th['fmod_revives_per_sec']:.1f}")
        if drops_cnt > th["fmod_drops_per_window"]:
            reasons.append(f"fmod_drops={drops_cnt}>{int(th['fmod_drops_per_window'])}")
        if au_gaps is not None and au_gaps > th["au_out_gaps_per_window"]:
            reasons.append(f"au_out_gaps={au_gaps}>{int(th['au_out_gaps_per_window'])}")
        if ov_max is not None and ov_max > th["overlap_collider_per_frame"]:
            reasons.append(f"OverlapCollider/f={ov_max:.0f}>{th['overlap_collider_per_frame']:.0f}")
        if pb_max is not None and pb_max > th["property_block_per_frame"]:
            reasons.append(f"PropertyBlock/f={pb_max:.0f}>{th['property_block_per_frame']:.0f}")
        if pt_max is not None and pt_max > th["property_to_id_per_frame"]:
            reasons.append(f"PropertyToID/f={pt_max:.0f}>{th['property_to_id_per_frame']:.0f}")
        if pa_max is not None and pa_max > th["particles_ms_per_frame"]:
            reasons.append(f"particles_ms/f={pa_max:.2f}>{th['particles_ms_per_frame']:.1f}")
        if an_max is not None and an_max > th["animators_ms_per_frame"]:
            reasons.append(f"animators_ms/f={an_max:.2f}>{th['animators_ms_per_frame']:.1f}")

        if reasons:
            win_rec: dict = {
                "frames": [f_lo, f_hi],
                "duration_s": round(w_sec, 3),
                "reasons": reasons,
                "device_draws_p90": round(draws_p90, 1) if draws_p90 is not None else None,
                "device_draws_max": round(draws_max, 1) if draws_max is not None else None,
                "gpu_est_ms_p90": round(est_p90, 2) if est_p90 is not None else None,
                "gpu_est_ms_max": round(est_max, 2) if est_max is not None else None,
                "work_ms_p90": round(work_p90, 2),
                "fmod_steals_per_sec": round(steals_per_s, 2),
                "fmod_revives_per_sec": round(revives_per_s, 2),
                "fmod_drops": drops_cnt,
                "au_out_gaps": au_gaps,
            }
            if est_top:
                win_rec["gpu_top"] = est_top
            if disp_missed is not None:
                win_rec["disp_missed"] = disp_missed
            red_flag_windows.append(win_rec)

    # Evaluate profile-window.tsv (with exact header included-frame count) and/or profile.tsv
    prof_sources: list[tuple[dict[str, float | None], str, int | None]] = []
    if prof_win_data is not None:
        prof_sources.append(_compute_profile_rates(prof_win_data, len(eval_rows)))
    if prof_all_data is not None:
        prof_sources.append(_compute_profile_rates(prof_all_data, len(rows)))
    if not prof_sources:
        primary_rates, primary_src, primary_denom = _compute_profile_rates(None, len(rows))
    else:
        primary_rates, primary_src, primary_denom = prof_sources[0]

    run_errors: list[str] = []
    for rates, src_name, _ in prof_sources:
        if rates["overlap_collider_per_f"] is not None and rates["overlap_collider_per_f"] > th["overlap_collider_per_frame"]:
            run_errors.append(
                f"{src_name} OverlapCollider/f={rates['overlap_collider_per_f']:.1f}"
                f">{th['overlap_collider_per_frame']:.0f}"
            )
        if rates["property_block_per_f"] is not None and rates["property_block_per_f"] > th["property_block_per_frame"]:
            run_errors.append(
                f"{src_name} PropertyBlock/f={rates['property_block_per_f']:.1f}"
                f">{th['property_block_per_frame']:.0f}"
            )
        if rates["property_to_id_per_f"] is not None and rates["property_to_id_per_f"] > th["property_to_id_per_frame"]:
            run_errors.append(
                f"{src_name} PropertyToID/f={rates['property_to_id_per_f']:.1f}"
                f">{th['property_to_id_per_frame']:.0f}"
            )
        if rates["particles_ms_per_f"] is not None and rates["particles_ms_per_f"] > th["particles_ms_per_frame"]:
            run_errors.append(
                f"{src_name} particles_ms/f={rates['particles_ms_per_f']:.2f}"
                f">{th['particles_ms_per_frame']:.1f}"
            )
        if rates["animators_ms_per_f"] is not None and rates["animators_ms_per_f"] > th["animators_ms_per_frame"]:
            run_errors.append(
                f"{src_name} animators_ms/f={rates['animators_ms_per_f']:.2f}"
                f">{th['animators_ms_per_frame']:.1f}"
            )

    if log_tel["fmod_silent_lines"]:
        run_errors.append(
            f"FMOD playing silently diagnostic ({len(log_tel['fmod_silent_lines'])}x, "
            f"first: {log_tel['fmod_silent_lines'][0]['text']})"
        )

    decode_evictions = int(log_tel["decode_cache_evictions"])
    if decode_evictions > th["decode_cache_evictions"]:
        run_errors.append(
            f"decode_cache evictions={decode_evictions}>{int(th['decode_cache_evictions'])}"
        )

    err_count = len(log_tel["runtime_errors"])
    if err_count > th["runtime_errors"]:
        run_errors.append(
            f"{err_count} runtime E/F or exception line(s) (first: {log_tel['runtime_errors'][0]['text']})"
        )

    # Shader compile miss accounting (never double-count warning lines + cumulative shacccg summary).
    shader_warn_cnt = len(log_tel["shader_compile_miss_warnings"])
    shader_sum_cnt = int(log_tel["shader_compile_miss_summary"])
    shader_compile_misses = max(shader_warn_cnt, shader_sum_cnt)
    if shader_compile_misses > th["shader_compile_misses"]:
        detail = (
            log_tel["shader_compile_miss_warnings"][0]["text"]
            if shader_warn_cnt
            else log_tel["shader_compile_miss_summary_lines"][0]["text"]
        )
        run_errors.append(f"shader compile misses={shader_compile_misses} ({detail})")

    # Separate GPU default-weight fallback metric (distinct from shader compile misses).
    gpu_default_weight_frames: int | None = (
        sum(1 for v in gpu_cost.values() if v.get("mpx_default", 0.0) > 0.0)
        if (expect_shader_cache and has_gpu_cost)
        else None
    )
    if gpu_default_weight_frames is not None and gpu_default_weight_frames > th["gpu_default_weight_frames"]:
        run_errors.append(
            f"gpu-cost default-weight fallback on {gpu_default_weight_frames} frame(s) "
            "(mpx_default>0 with shader-cache.bin active)"
        )

    if red_flag_windows:
        run_errors.append(
            f"{len(red_flag_windows)}/{len(win_spans)} rolling 1s window(s) exceeded thresholds "
            f"(first f{red_flag_windows[0]['frames'][0]}-{red_flag_windows[0]['frames'][1]}: "
            f"{', '.join(red_flag_windows[0]['reasons'][:3])})"
        )

    whole_run = {
        "frames": len(rows),
        "eval_frames": len(eval_rows),
        "windows_evaluated": len(win_spans),
        "mean_work_ms": round(sum(work_arr) / len(work_arr), 2),
        "mean_device_draws": round(sum(draws_arr) / len(draws_arr), 1) if draws_arr is not None else None,
        "mean_gpu_est_ms": round(sum(v["est_ms"] for v in gpu_cost.values()) / len(gpu_cost), 2) if has_gpu_cost else None,
        "total_au_out_gaps": int(p_au_gaps[n]) if has_au_gaps else None,
        "total_fmod_steals": int(sum(fmod_steals.values())),
        "total_fmod_revives": int(sum(fmod_revives.values())),
        "total_fmod_drops": int(sum(fmod_drops.values())),
        "fmod_playing_silently": len(log_tel["fmod_silent_lines"]),
        "decode_cache_evictions": decode_evictions,
        "runtime_error_count": err_count,
        "shader_compile_miss_count": shader_compile_misses,
        "shader_compile_miss_warnings": shader_warn_cnt,
        "shader_compile_miss_summary": shader_sum_cnt,
        "gpu_default_weight_frames": gpu_default_weight_frames,
    }

    return {
        "label": label or run_dir.name,
        "dir": str(base_dir),
        "mode": "vita-console" if is_vita_log else "pc-vita-emulated",
        "status": "FAIL" if run_errors else "PASS",
        "errors": run_errors,
        "whole_run": whole_run,
        "worst_window": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in worst_summary.items()},
        "profile_source": primary_src,
        "profile_frames": primary_denom,
        "profile_tsv_rates": {
            k: (round(v, 2) if isinstance(v, float) else v) for k, v in primary_rates.items()
        },
        "red_flag_windows": red_flag_windows[:50],
        "red_flag_window_count": len(red_flag_windows),
        "runtime_errors": log_tel["runtime_errors"][:20],
        "shader_compile_misses": (
            log_tel["shader_compile_miss_warnings"][:20]
            or log_tel["shader_compile_miss_summary_lines"][:20]
        ),
    }


def _read_calls_allowlist(calls_path: Path) -> str:
    if calls_path.is_file():
        for line in calls_path.read_text(encoding="utf-8", errors="replace").splitlines()[:20]:
            m = _TEST_CALLS_ALLOW_RE.search(line)
            if m:
                return m.group(1)
    return DEFAULT_TEST_CALLS_ALLOW


def _infer_route_frames(input_path: Path, default_frames: int = 3000) -> int:
    if input_path.is_file():
        for line in input_path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _ROUTE_END_RE.match(line)
            if m:
                return int(m.group(1))
    return default_frames


def resolve_route_spec(name: str, repo_root: Path = REPO) -> dict:
    """Resolve a route name from ROUTE_CATALOG, tools/reference-capture/routes/<name>.txt, or bench:<Scene>."""
    if name.startswith("bench:"):
        scene = name.split(":", 1)[1].strip()
        if not scene:
            raise ValueError("bench:<Scene> route requires a scene name")
        pad_path = repo_root / "tools" / "reference-capture" / "routes" / "bench" / f"{scene}.txt"
        return {
            "name": name,
            "kind": "bench",
            "scene": scene,
            "pad_script": pad_path if pad_path.is_file() else None,
            "frames": 15000,
            "shots": [1000, 3000],
        }
    if name in ROUTE_CATALOG:
        spec = dict(ROUTE_CATALOG[name])
        spec["name"] = name
        spec["kind"] = "route"
        spec["input_path"] = repo_root / spec["input"]
        spec["calls_path"] = (repo_root / spec["calls"]) if spec.get("calls") else None
        return spec

    rdir = repo_root / "tools" / "reference-capture" / "routes"
    inp = rdir / f"{name}.txt"
    if not inp.is_file():
        raise ValueError(
            f"unknown route {name!r} (not in presets/catalog and {inp} does not exist)"
        )
    calls = rdir / f"{name}-calls.txt"
    frames = _infer_route_frames(inp)
    return {
        "name": name,
        "kind": "route",
        "input_path": inp,
        "calls_path": calls if calls.is_file() else None,
        "frames": frames,
        "shots": [max(1, frames // 3), max(1, frames - 10)],
    }


def build_vita_emulated_env(
    repo_root: Path,
    route_spec: dict,
    *,
    shader_cache: Path | None = None,
    vita_emulated: bool = True,
    shots: list[int] | None = None,
    probe_dir: Path | None = None,
    bench_phases: str = "15:5",
    work_dir: Path | None = None,
) -> tuple[dict[str, str], bool]:
    """Construct clean child environment for headless PC runs (full Vita-emulated or PC-default)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RADICAL_", "RUBINITE_"))}
    env.update({
        "RADICAL_WINDOW": "hidden",
        "RADICAL_AUDIO": "null",
        "RADICAL_FIXED_DT": "50",
        "RADICAL_SYSTEM_LANGUAGE": "English",
    })

    staged = {
        "RUBINITE_FMOD_EVENTS": repo_root / "work" / "fmod" / "events.json",
        "RUBINITE_SPRITESKIN": repo_root / "work" / "spriteskin",
        "RUBINITE_VIDEO": repo_root / "work" / "video",
        "RADICAL_DATA_OVERLAY": repo_root / "work" / "scene-cuts" / "files",
    }
    for key, path in staged.items():
        if path.exists():
            env[key] = str(path)

    gpu_cost_enabled = False
    if vita_emulated:
        env.update({
            # Display & VitaQuality (recovered/compat/VitaQuality.cs:137-146)
            "RADICAL_FIXED_DISPLAY": f"{VITA_RESOLUTION[0]}x{VITA_RESOLUTION[1]}",
            "RUBINITE_GRAPHIC_QUALITY": "low",
            "RUBINITE_PC_SETTINGS": "0",
            "RUBINITE_RT_CAP": "1",
            "RUBINITE_RT_HALF": "1",
            "RUBINITE_RT_SHOWN": "1",
            "RUBINITE_UI_PIXEL_SNAP": "1",
            # Low preset & Vita PostFX (VitaLowCuts.cs, PostFx.cs)
            "RUBINITE_LOW_PRESET": "on",
            "RADICAL_GAME_POSTFX": "vita",
            # Switch / Fire / Render / Static / Arena cuts (VitaSwitchCuts.cs, VitaRenderCuts.cs, etc.)
            "RUBINITE_LIGHTMASK_EVERY": "2",
            "RUBINITE_LIGHTMASK_SNAP": "1",
            "RUBINITE_MASK_THROTTLE": "switch",
            "RUBINITE_FOCUS_THROTTLE": "1",
            "RUBINITE_IDLE_SLEEP": "1",
            "RUBINITE_ANIM_HALFRATE": "1",
            "RUBINITE_CAUSTIC_DISABLE": "1",
            "RUBINITE_CROPPED_QUAD": "1",
            "RUBINITE_FIRE_BAKED": "1",
            "RUBINITE_FIRE_CROP": "1",
            "RUBINITE_FIRE_BATCH": "1",
            "RUBINITE_RING_TOLERANCE": "1",
            "RUBINITE_GAMEOVER_SINGLE_RENDER": "1",
            "RUBINITE_GRASS_SHARE": "static",
            "RUBINITE_STATIC_SPRITES": "1",
            "RUBINITE_STATIC_COSMETICS": "1",
            "RUBINITE_ARENA_SCRIPTS": "1",
            # Audio & Profiling Telemetry
            "RUBINITE_FMOD_BURST_COALESCE": "1",
            "RUBINITE_FMOD_TRACE": "1",
            "RADICAL_PROFILE": "1",
            "RADICAL_PROFILE_SLOW_MS": "10",
        })
        cg_manifest = repo_root / "recovered" / "cg" / "cg-programs.txt"
        if cg_manifest.is_file():
            env["RADICAL_CG_PROGRAMS"] = str(cg_manifest)
        if shader_cache and shader_cache.is_file():
            env["RADICAL_GPU_COST"] = "1"
            env["RADICAL_GPU_COST_SHADERS"] = str(shader_cache)
            env["RADICAL_GPU_COST_TARGET_SCALE"] = RUBINITE_GPU_COST_TARGET_SCALE
            gpu_cost_enabled = True

    if route_spec["kind"] == "bench":
        env["RADICAL_GAME_BENCH_SCENE"] = route_spec["scene"]
        env["RADICAL_GAME_BENCH_PHASES"] = bench_phases
        if route_spec.get("pad_script") and work_dir is not None:
            script = work_dir / "bench-input.txt"
            work_dir.mkdir(parents=True, exist_ok=True)
            script.write_text(
                'frame -1 connect joystick1 "PS Vita"\n'
                + Path(route_spec["pad_script"]).read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            env["RADICAL_INPUT_SCRIPT"] = str(script)
    else:
        inp = route_spec.get("input_path")
        if inp and Path(inp).is_file():
            env["RADICAL_INPUT_SCRIPT"] = str(inp)
        calls = route_spec.get("calls_path")
        if calls and Path(calls).is_file():
            env["RADICAL_TEST_CALLS"] = str(calls)
            env["RADICAL_TEST_CALLS_ALLOW"] = _read_calls_allowlist(Path(calls))

    if shots and probe_dir is not None:
        probe_dir.mkdir(parents=True, exist_ok=True)
        env["RADICAL_RENDER_SHOT"] = ",".join(str(s) for s in shots)
        env["RADICAL_RENDER_PROBE_DIR"] = str(probe_dir)

    return env, gpu_cost_enabled


def _run_radical_headless(
    exe: Path,
    game_dir: Path,
    game_assembly: Path,
    schemas_dir: Path,
    work_dir: Path,
    frames: int,
    env: dict[str, str],
    timeout: int = 1800,
) -> int:
    """Launch radical.exe headlessly at Windows Idle priority and bounded by --frames."""
    for p, label in (
        (exe, "radical.exe"),
        (game_assembly, "GameAssembly.dll"),
    ):
        if not p.is_file():
            raise ValueError(f"{label} not found: {p}")
    if not game_dir.is_dir():
        raise ValueError(f"--game directory not found: {game_dir}")
    if not schemas_dir.is_dir():
        raise ValueError(f"--schemas directory not found: {schemas_dir}")
    if frames <= 0:
        raise ValueError(f"--frames must be positive, got {frames}")

    work_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(exe),
        "--game",
        str(game_dir),
        "--game-assembly",
        str(game_assembly),
        "--work",
        str(work_dir),
        "--schemas",
        str(schemas_dir),
        "--frames",
        str(frames),
    ]
    creationflags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    with (work_dir / "stdout.txt").open("wb") as so:
        proc = subprocess.run(
            cmd,
            cwd=work_dir,
            env=env,
            stdout=so,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            timeout=timeout,
        )
    return proc.returncode


def run_perf_suite(
    *,
    vita_log_dirs: list[Path] | None = None,
    routes: list[str] | None = None,
    out_dir: Path | None = None,
    repo_root: Path = REPO,
    radical_exe: Path | None = None,
    game_dir: Path | None = None,
    game_assembly: Path | None = None,
    schemas_dir: Path | None = None,
    shader_cache: Path | None = None,
    window_frames: int = 50,
    window_step: int = 1,
    warmup_frames: int = 10,
    max_frames: int | None = None,
    timeout: int = 1800,
    thresholds: dict | None = None,
) -> dict:
    """Run rolling-window perf & audio telemetry checks on PC routes and/or real Vita log dirs."""
    t0 = time.perf_counter()
    runs_out: list[dict] = []

    if vita_log_dirs:
        for d in vita_log_dirs:
            runs_out.append(
                evaluate_perf_run(
                    d,
                    window_frames=window_frames,
                    window_step=window_step,
                    warmup_frames=warmup_frames,
                    thresholds=thresholds,
                    is_vita_log=True,
                )
            )
    else:
        route_names = routes or ROUTE_PRESETS["quick"]
        if not route_names:
            raise ValueError("no routes specified for --suite perf")
        if out_dir is None:
            raise ValueError("--out-dir is required when running live PC routes in --suite perf")
        if radical_exe is None or game_dir is None or game_assembly is None or schemas_dir is None:
            raise ValueError(
                "missing required PC runner paths (radical.exe, --game, --game-assembly, --schemas)"
            )
        if shader_cache is not None:
            if not shader_cache.is_file():
                raise ValueError(f"--shader-cache file not found: {shader_cache}")
        else:
            cand = repo_root / "work" / "recovered-build" / "armv7-dn2cpp" / "shader-cache.bin"
            shader_cache = cand if cand.is_file() else None

        stale_telemetry_files = (
            "frames.tsv",
            "radical.log",
            "gpu-cost.tsv",
            "profile-window.tsv",
            "profile.tsv",
        )
        for rname in route_names:
            spec = resolve_route_spec(rname, repo_root=repo_root)
            frames = min(spec["frames"], max_frames) if max_frames else spec["frames"]
            rwork = out_dir / "perf_runs" / re.sub(r"[^A-Za-z0-9_.-]+", "_", rname)
            # Clean stale telemetry files BEFORE launching so a no-output run can NEVER pass on stale files.
            for base in (rwork, rwork / "run"):
                for fname in stale_telemetry_files:
                    fp = base / fname
                    if fp.is_file():
                        fp.unlink()
            env, gpu_cost_on = build_vita_emulated_env(
                repo_root,
                spec,
                shader_cache=shader_cache,
                vita_emulated=True,
                work_dir=rwork,
            )
            rc = _run_radical_headless(
                radical_exe, game_dir, game_assembly, schemas_dir, rwork, frames, env, timeout=timeout
            )
            ev = evaluate_perf_run(
                rwork,
                label=rname,
                window_frames=window_frames,
                window_step=window_step,
                warmup_frames=warmup_frames,
                thresholds=thresholds,
                is_vita_log=False,
                expect_shader_cache=gpu_cost_on,
            )
            ev["exit_code"] = rc
            if rc != 0:
                ev["errors"].insert(0, f"radical.exe exited with code {rc}")
                ev["status"] = "FAIL"
            runs_out.append(ev)

    errors = [f"[{r['label']}] {e}" for r in runs_out for e in r["errors"]]
    return {
        "suite": "perf",
        "status": "FAIL" if errors else "PASS",
        "elapsed_seconds": round(time.perf_counter() - t0, 3),
        "errors": errors,
        "warnings": [],
        "summary": {
            "runs_evaluated": len(runs_out),
            "runs_passed": sum(1 for r in runs_out if r["status"] == "PASS"),
            "runs_failed": sum(1 for r in runs_out if r["status"] == "FAIL"),
            "total_red_flag_windows": sum(r["red_flag_window_count"] for r in runs_out),
        },
        "runs": runs_out,
    }


# ====================================================================================================
# Suite 4: --suite visual (Vita-Mode Visual Diff Suite — 4 complementary detectors + contact sheet)
# ====================================================================================================


def _import_pil_numpy():
    try:
        import numpy as np  # type: ignore
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Pillow and NumPy are required for --suite visual (pip install pillow numpy)"
        ) from exc
    return np, Image, ImageDraw


def _box_mean_2d(arr, k: int):
    """Exact 2D uniform k x k box filter using integral image (pure NumPy, zero SciPy)."""
    import numpy as np  # type: ignore

    h, w = arr.shape
    k = max(1, min(k, h, w))
    if k == 1:
        return arr.astype(np.float64, copy=False)
    pad = k // 2
    padded = np.pad(arr.astype(np.float64, copy=False), ((pad, k - 1 - pad), (pad, k - 1 - pad)), mode="edge")
    cs = np.pad(padded, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    total = cs[k : k + h, k : k + w] - cs[:h, k : k + w] - cs[k : k + h, :w] + cs[:h, :w]
    return total / float(k * k)


def _compute_windowed_ssim(y_ref, y_cand, win: int = 7) -> float:
    """Compute Wang et al. local windowed SSIM over luminance arrays in [0, 255]."""
    import numpy as np  # type: ignore

    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_x = _box_mean_2d(y_ref, win)
    mu_y = _box_mean_2d(y_cand, win)
    sig_x2 = np.maximum(0.0, _box_mean_2d(y_ref * y_ref, win) - mu_x * mu_x)
    sig_y2 = np.maximum(0.0, _box_mean_2d(y_cand * y_cand, win) - mu_y * mu_y)
    sig_xy = _box_mean_2d(y_ref * y_cand, win) - mu_x * mu_y
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * sig_xy + c2)
    den = (mu_x * mu_x + mu_y * mu_y + c1) * (sig_x2 + sig_y2 + c2)
    return float(np.mean(num / np.maximum(den, 1e-12)))


def _compute_worst_region(pixel_diff) -> tuple[list[int], float, float]:
    """Find localized worst-diff bounding box via spatial tile grid + tight hot-pixel crop."""
    import numpy as np  # type: ignore

    h, w = pixel_diff.shape
    tile_h = max(8, min(32, h // 4 if h >= 32 else h))
    tile_w = max(8, min(32, w // 4 if w >= 32 else w))
    stride_y = max(4, tile_h // 2)
    stride_x = max(4, tile_w // 2)

    best_mean = -1.0
    best_box = [0, 0, tile_w, tile_h]
    for y0 in range(0, max(1, h - tile_h + 1), stride_y):
        y1 = min(h, y0 + tile_h)
        for x0 in range(0, max(1, w - tile_w + 1), stride_x):
            x1 = min(w, x0 + tile_w)
            m = float(pixel_diff[y0:y1, x0:x1].mean())
            if m > best_mean:
                best_mean = m
                best_box = [x0, y0, x1, y1]

    bx0, by0, bx1, by1 = best_box
    sx0, sy0 = max(0, bx0 - tile_w), max(0, by0 - tile_h)
    sx1, sy1 = min(w, bx1 + tile_w), min(h, by1 + tile_h)
    sub = pixel_diff[sy0:sy1, sx0:sx1]
    hot_thresh = max(20.0, best_mean * 0.5)
    ys, xs = np.where(sub >= hot_thresh)
    if ys.size > 0:
        crop_box = [int(sx0 + xs.min()), int(sy0 + ys.min()), int(sx0 + xs.max()) + 1, int(sy0 + ys.max()) + 1]
    else:
        crop_box = best_box
    region_max = float(pixel_diff[by0:by1, bx0:bx1].max()) if (by1 > by0 and bx1 > bx0) else 0.0
    return crop_box, best_mean, region_max


def _compute_laplacian_sharpness(y_ref, y_cand) -> tuple[float, float, float]:
    """Compute discrete 2D Laplacian edge-sharpness ratio (cand / ref)."""
    import numpy as np  # type: ignore

    if y_ref.shape[0] < 3 or y_ref.shape[1] < 3:
        return 1.0, 0.0, 0.0
    lap_ref = (
        -4.0 * y_ref[1:-1, 1:-1]
        + y_ref[:-2, 1:-1]
        + y_ref[2:, 1:-1]
        + y_ref[1:-1, :-2]
        + y_ref[1:-1, 2:]
    )
    lap_cand = (
        -4.0 * y_cand[1:-1, 1:-1]
        + y_cand[:-2, 1:-1]
        + y_cand[2:, 1:-1]
        + y_cand[1:-1, :-2]
        + y_cand[1:-1, 2:]
    )

    ref_abs = np.abs(lap_ref)
    edge_mask = ref_abs >= 12.0
    if int(edge_mask.sum()) >= 32:
        ref_energy = float(np.mean(lap_ref[edge_mask] ** 2))
        cand_energy = float(np.mean(lap_cand[edge_mask] ** 2))
    else:
        ref_energy = float(np.mean(lap_ref ** 2))
        cand_energy = float(np.mean(lap_cand ** 2))

    if ref_energy < 10.0:
        return 1.0, ref_energy, cand_energy
    return float(cand_energy / ref_energy), ref_energy, cand_energy


def _detect_unexpected_black_box(y_ref, y_cand) -> dict:
    """Pixel-exact, grid-alignment-independent connected-component detector for unexpected opaque black boxes.

    Uses scanline run-length union-find on dark-delta pixels so a 16x16 black square at (36, 36)
    reports the exact same 256 px area and 1.000 fill ratio as one at (32, 32).
    """
    import numpy as np  # type: ignore

    h, w = y_ref.shape
    new_black = (y_cand <= 12.0) & (y_ref >= 28.0) & ((y_ref - y_cand) >= 25.0)
    total_px = int(new_black.sum())
    frac = float(total_px) / float(max(1, h * w))
    if total_px < 16:
        return {
            "area_px": 0,
            "bbox": None,
            "fill_ratio": 0.0,
            "black_delta_fraction": round(frac, 5),
        }

    # Scanline run-length extraction + union-find (4-connectivity, exact at every pixel coordinate).
    parent: list[int] = []
    comp_area: list[int] = []
    comp_bbox: list[list[int]] = []  # [x0, y0, x1, y1]

    def find(u: int) -> int:
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u

    def union(a: int, b: int) -> int:
        ra, rb = find(a), find(b)
        if ra == rb:
            return ra
        if comp_area[ra] < comp_area[rb]:
            ra, rb = rb, ra
        parent[rb] = ra
        comp_area[ra] += comp_area[rb]
        ba, bb = comp_bbox[ra], comp_bbox[rb]
        if bb[0] < ba[0]:
            ba[0] = bb[0]
        if bb[1] < ba[1]:
            ba[1] = bb[1]
        if bb[2] > ba[2]:
            ba[2] = bb[2]
        if bb[3] > ba[3]:
            ba[3] = bb[3]
        return ra

    row_has = new_black.any(axis=1)
    prev_runs: list[tuple[int, int, int]] = []  # (x0, x1, comp_id)
    prev_y = -2

    for y in np.flatnonzero(row_has):
        yi = int(y)
        row = new_black[yi]
        # Extract contiguous [x0, x1) runs in this row
        padded = np.empty(w + 2, dtype=np.int8)
        padded[0] = 0
        padded[1 : w + 1] = row
        padded[w + 1] = 0
        diffs = np.diff(padded)
        starts = np.flatnonzero(diffs == 1)
        ends = np.flatnonzero(diffs == -1)

        cur_runs: list[tuple[int, int, int]] = []
        p_idx = 0
        p_len = len(prev_runs) if prev_y == yi - 1 else 0

        for sx, ex in zip(starts, ends):
            x0, x1 = int(sx), int(ex)
            cid = len(parent)
            parent.append(cid)
            comp_area.append(x1 - x0)
            comp_bbox.append([x0, yi, x1, yi + 1])

            if p_len:
                while p_idx < p_len and prev_runs[p_idx][1] <= x0:
                    p_idx += 1
                k = p_idx
                while k < p_len and prev_runs[k][0] < x1:
                    cid = union(cid, prev_runs[k][2])
                    k += 1
            cur_runs.append((x0, x1, cid))

        prev_runs = cur_runs
        prev_y = yi

    best_area = 0
    best_bbox: list[int] | None = None
    best_fill = 0.0
    for idx in range(len(parent)):
        if parent[idx] != idx:
            continue
        area = comp_area[idx]
        if area > best_area:
            box = comp_bbox[idx]
            box_area = max(1, (box[2] - box[0]) * (box[3] - box[1]))
            best_area = area
            best_bbox = box
            best_fill = float(area) / float(box_area)

    return {
        "area_px": best_area,
        "bbox": best_bbox,
        "fill_ratio": round(best_fill, 3),
        "black_delta_fraction": round(frac, 5),
    }


def _load_normalized_pair(ref_path: Path, cand_path: Path, target_size: tuple[int, int] | None = VITA_RESOLUTION):
    """Load RGB (ref, cand) PIL Images, downsampling with LANCZOS if sizes differ or exceed target_size."""
    _, Image, _ = _import_pil_numpy()
    if not ref_path.is_file():
        raise ValueError(f"reference image not found: {ref_path}")
    if not cand_path.is_file():
        raise ValueError(f"Vita-mode image not found: {cand_path}")
    ref_img = Image.open(ref_path).convert("RGB")
    cand_img = Image.open(cand_path).convert("RGB")
    resample = getattr(Image, "Resampling", Image).LANCZOS

    if ref_img.size != cand_img.size:
        dst_size = target_size if (target_size and cand_img.size[0] > target_size[0]) else cand_img.size
        if ref_img.size != dst_size:
            ref_img = ref_img.resize(dst_size, resample)
        if cand_img.size != dst_size:
            cand_img = cand_img.resize(dst_size, resample)
    elif target_size and (ref_img.size[0] > target_size[0] or ref_img.size[1] > target_size[1]):
        ref_img = ref_img.resize(target_size, resample)
        cand_img = cand_img.resize(target_size, resample)
    return ref_img, cand_img


def compare_image_pair(
    ref_path: Path,
    cand_path: Path,
    *,
    label: str | None = None,
    thresholds: dict | None = None,
    target_size: tuple[int, int] | None = VITA_RESOLUTION,
) -> dict:
    """Compare a Reference PNG against a Vita-mode PNG using all four detectors."""
    np, _, _ = _import_pil_numpy()
    th = dict(DEFAULT_VISUAL_THRESHOLDS)
    if thresholds:
        th.update(thresholds)

    ref_img, cand_img = _load_normalized_pair(ref_path, cand_path, target_size=target_size)
    ref_arr = np.asarray(ref_img, dtype=np.float32)
    cand_arr = np.asarray(cand_img, dtype=np.float32)

    abs_diff = np.abs(cand_arr - ref_arr)
    pixel_diff = abs_diff.mean(axis=2)
    mean_abs_rgb = float(abs_diff.mean())
    p99_abs_rgb = float(np.percentile(pixel_diff, 99))

    y_ref = 0.299 * ref_arr[:, :, 0] + 0.587 * ref_arr[:, :, 1] + 0.114 * ref_arr[:, :, 2]
    y_cand = 0.299 * cand_arr[:, :, 0] + 0.587 * cand_arr[:, :, 1] + 0.114 * cand_arr[:, :, 2]

    ssim = _compute_windowed_ssim(y_ref, y_cand, win=7)
    worst_bbox, worst_mean, worst_max = _compute_worst_region(pixel_diff)
    lap_ratio, ref_lap_e, cand_lap_e = _compute_laplacian_sharpness(y_ref, y_cand)
    black_box = _detect_unexpected_black_box(y_ref, y_cand)

    reasons: list[str] = []
    if mean_abs_rgb > th["mean_abs_rgb"]:
        reasons.append(f"mean_abs_rgb={mean_abs_rgb:.2f}>{th['mean_abs_rgb']:.1f}")
    if p99_abs_rgb > th["p99_abs_rgb"]:
        reasons.append(f"p99_abs_rgb={p99_abs_rgb:.1f}>{th['p99_abs_rgb']:.1f}")
    if ssim < th["min_ssim"]:
        reasons.append(f"ssim={ssim:.4f}<{th['min_ssim']:.2f}")
    if worst_mean > th["worst_region_mean_diff"]:
        reasons.append(
            f"worst_region={worst_mean:.1f}>{th['worst_region_mean_diff']:.1f}@{worst_bbox}"
        )
    if lap_ratio < th["min_laplacian_ratio"]:
        reasons.append(f"laplacian_blur={lap_ratio:.3f}<{th['min_laplacian_ratio']:.2f}")
    elif lap_ratio > th["max_laplacian_ratio"]:
        reasons.append(f"laplacian_alias={lap_ratio:.3f}>{th['max_laplacian_ratio']:.2f}")
    if (
        black_box["area_px"] >= th["black_box_min_area_px"]
        and black_box["fill_ratio"] >= th["black_box_min_fill"]
    ):
        reasons.append(
            f"black_box={black_box['area_px']}px(fill={black_box['fill_ratio']:.2f})@{black_box['bbox']}"
        )

    return {
        "label": label or cand_path.stem,
        "ref_path": str(ref_path),
        "vita_path": str(cand_path),
        "compared_size": list(cand_img.size),
        "flagged": bool(reasons),
        "reasons": reasons,
        "metrics": {
            "mean_abs_rgb": round(mean_abs_rgb, 3),
            "p99_abs_rgb": round(p99_abs_rgb, 2),
            "ssim": round(ssim, 4),
            "worst_region_bbox": worst_bbox,
            "worst_region_mean_diff": round(worst_mean, 2),
            "worst_region_max_diff": round(worst_max, 2),
            "laplacian_ratio": round(lap_ratio, 4),
            "ref_laplacian_energy": round(ref_lap_e, 2),
            "cand_laplacian_energy": round(cand_lap_e, 2),
            "black_box": black_box,
        },
    }


def build_contact_sheet(
    flagged_results: list[dict],
    out_path: Path,
    *,
    panel_size: tuple[int, int] = (480, 272),
    target_size: tuple[int, int] | None = VITA_RESOLUTION,
) -> Path | None:
    """Build a compact PNG contact sheet (Reference | Vita-Mode | 4x Amplified Diff) for ONLY flagged frames."""
    if not flagged_results:
        return None
    np, Image, ImageDraw = _import_pil_numpy()
    resample = getattr(Image, "Resampling", Image).LANCZOS

    pw, ph = panel_size
    caption_h = 34
    row_h = caption_h + ph
    sheet = Image.new("RGB", (pw * 3, row_h * len(flagged_results)), (20, 20, 24))
    draw = ImageDraw.Draw(sheet)

    for idx, item in enumerate(flagged_results):
        ref_img, cand_img = _load_normalized_pair(
            Path(item["ref_path"]), Path(item["vita_path"]), target_size=target_size
        )
        ref_arr = np.asarray(ref_img, dtype=np.float32)
        cand_arr = np.asarray(cand_img, dtype=np.float32)
        diff_4x = np.clip(np.abs(cand_arr - ref_arr) * 4.0, 0.0, 255.0).astype(np.uint8)
        diff_img = Image.fromarray(diff_4x, mode="RGB")

        overlay = cand_img.copy()
        ov_draw = ImageDraw.Draw(overlay)
        m = item["metrics"]
        wbox = m.get("worst_region_bbox")
        if wbox and m.get("worst_region_mean_diff", 0.0) > 15.0:
            ov_draw.rectangle(wbox, outline=(255, 64, 64), width=2)
        bbox = m.get("black_box", {}).get("bbox")
        if bbox:
            ov_draw.rectangle(bbox, outline=(255, 0, 255), width=2)

        y_top = idx * row_h
        draw.rectangle([0, y_top, pw * 3, y_top + caption_h], fill=(32, 34, 42))
        cap = (
            f"{item['label']}  |  SSIM={m['ssim']:.3f}  mean={m['mean_abs_rgb']:.1f}  "
            f"lap={m['laplacian_ratio']:.2f}  |  {'; '.join(item['reasons'][:3])}"
        )
        draw.text((8, y_top + 4), cap[:180], fill=(240, 240, 240))
        draw.text((8, y_top + 19), "Reference", fill=(160, 220, 160))
        draw.text((pw + 8, y_top + 19), "Vita-Mode (red=worst, magenta=black-box)", fill=(240, 200, 140))
        draw.text((pw * 2 + 8, y_top + 19), "4x Amplified Diff", fill=(255, 160, 160))

        sheet.paste(ref_img.resize(panel_size, resample), (0, y_top + caption_h))
        sheet.paste(overlay.resize(panel_size, resample), (pw, y_top + caption_h))
        sheet.paste(diff_img.resize(panel_size, resample), (pw * 2, y_top + caption_h))
        draw.line([(pw, y_top + caption_h), (pw, y_top + row_h)], fill=(90, 90, 110), width=1)
        draw.line([(pw * 2, y_top + caption_h), (pw * 2, y_top + row_h)], fill=(90, 90, 110), width=1)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


_SHOT_FRAME_RE = re.compile(r"^shot-(\d+)(?:-backbuffer)?\.png$", re.IGNORECASE)


def discover_visual_pairs(ref_dir: Path, vita_dir: Path) -> tuple[list[tuple[Path, Path, str]], list[str], list[str]]:
    """Pair reference and Vita-mode PNGs unambiguously and report missing/extra coverage.

    Matches by exact relative POSIX path. Only when BOTH directories are flat (no nested subdirs)
    and no exact relative match exists for a shot, allows 1-to-1 matching on canonical
    `shot-<frame>.png` <-> `shot-<frame>-backbuffer.png` within the same flat directory.
    Never performs cross-route basename/frame-number fallback.
    """
    if not ref_dir.is_dir():
        raise ValueError(f"--ref-dir is not a directory: {ref_dir}")
    if not vita_dir.is_dir():
        raise ValueError(f"--vita-dir is not a directory: {vita_dir}")

    ref_pngs = sorted(p for p in ref_dir.rglob("*.png") if "rt-" not in p.name.lower())
    vita_pngs = sorted(p for p in vita_dir.rglob("*.png") if "rt-" not in p.name.lower())
    if not ref_pngs:
        raise ValueError(f"no .png files found under --ref-dir: {ref_dir}")
    if not vita_pngs:
        raise ValueError(f"no .png files found under --vita-dir: {vita_dir}")

    ref_by_rel = {p.relative_to(ref_dir).as_posix(): p for p in ref_pngs}
    vita_by_rel = {p.relative_to(vita_dir).as_posix(): p for p in vita_pngs}

    both_flat = all("/" not in k for k in ref_by_rel) and all("/" not in k for k in vita_by_rel)
    vita_by_shot: dict[str, list[tuple[str, Path]]] = collections.defaultdict(list)
    if both_flat:
        for rel, vp in vita_by_rel.items():
            m = _SHOT_FRAME_RE.match(vp.name)
            if m:
                vita_by_shot[m.group(1)].append((rel, vp))

    pairs: list[tuple[Path, Path, str]] = []
    matched_vita_rels: set[str] = set()
    unmatched_refs: list[tuple[str, Path]] = []

    # Pass 1: exact relative-path matches first (mark used_candidates so no candidate PNG is ever reused).
    for r_rel, rp in sorted(ref_by_rel.items()):
        if r_rel in vita_by_rel and r_rel not in matched_vita_rels:
            vp = vita_by_rel[r_rel]
            pairs.append((rp, vp, Path(r_rel).with_suffix("").as_posix()))
            matched_vita_rels.add(r_rel)
        else:
            unmatched_refs.append((r_rel, rp))

    # Pass 2: only for flat single-route directories, allow unambiguous 1:1 shot-<N> fallback on UNUSED candidates.
    missing_candidates: list[str] = []
    for r_rel, rp in unmatched_refs:
        if both_flat:
            m = _SHOT_FRAME_RE.match(rp.name)
            if m:
                unused_cands = [
                    (v_rel, vp)
                    for v_rel, vp in vita_by_shot.get(m.group(1), [])
                    if v_rel not in matched_vita_rels
                ]
                if len(unused_cands) > 1:
                    raise ValueError(
                        f"ambiguous shot-{m.group(1)} match in --vita-dir: {[c[0] for c in unused_cands]}"
                    )
                if len(unused_cands) == 1:
                    v_rel, vp = unused_cands[0]
                    pairs.append((rp, vp, Path(r_rel).with_suffix("").as_posix()))
                    matched_vita_rels.add(v_rel)
                    continue
        missing_candidates.append(r_rel)

    pairs.sort(key=lambda item: item[2])
    extra_candidates = sorted(k for k in vita_by_rel if k not in matched_vita_rels)

    if not pairs:
        raise ValueError(
            f"0 unambiguous matched PNG pairs between --ref-dir ({ref_dir}) and --vita-dir ({vita_dir})"
        )
    return pairs, missing_candidates, extra_candidates


def run_visual_suite(
    *,
    ref_dir: Path | None = None,
    vita_dir: Path | None = None,
    explicit_pairs: list[tuple[Path, Path, str]] | None = None,
    out_dir: Path | None = None,
    routes: list[str] | None = None,
    repo_root: Path = REPO,
    radical_exe: Path | None = None,
    game_dir: Path | None = None,
    game_assembly: Path | None = None,
    schemas_dir: Path | None = None,
    max_frames: int | None = None,
    timeout: int = 1800,
    thresholds: dict | None = None,
    target_size: tuple[int, int] | None = VITA_RESOLUTION,
) -> dict:
    """Run all 4 visual diff detectors with strict coverage validation and flagged-only contact sheet."""
    t0 = time.perf_counter()
    pairs: list[tuple[Path, Path, str]] = []
    missing_candidates: list[str] = []
    extra_candidates: list[str] = []

    if explicit_pairs:
        pairs.extend(explicit_pairs)
    elif ref_dir is not None or vita_dir is not None:
        if ref_dir is None or vita_dir is None:
            raise ValueError("--ref-dir and --vita-dir must be provided together")
        pairs, missing_candidates, extra_candidates = discover_visual_pairs(ref_dir, vita_dir)
    else:
        route_names = routes or ["eyes-tree-1500"]
        if out_dir is None:
            raise ValueError("--out-dir is required for live visual capture (or pass --ref-dir & --vita-dir)")
        if radical_exe is None or game_dir is None or game_assembly is None or schemas_dir is None:
            raise ValueError(
                "missing PC runner paths for live visual capture (pass --ref-dir & --vita-dir for offline diff)"
            )
        for rname in route_names:
            spec = resolve_route_spec(rname, repo_root=repo_root)
            frames = min(spec["frames"], max_frames) if max_frames else spec["frames"]
            shots = [s for s in spec.get("shots", []) if s < frames] or [max(1, frames - 1)]
            safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", rname)
            ref_work = out_dir / "visual_runs" / safe_name / "pc_ref"
            vita_work = out_dir / "visual_runs" / safe_name / "vita_emu"
            ref_shots = ref_work / "shots"
            vita_shots = vita_work / "shots"

            # Clean/isolate shot output dirs before capture so stale PNGs can never masquerade as fresh!
            for sdir in (ref_shots, vita_shots):
                if sdir.exists():
                    shutil.rmtree(sdir)
                sdir.mkdir(parents=True, exist_ok=True)

            ref_env, _ = build_vita_emulated_env(
                repo_root, spec, vita_emulated=False, shots=shots, probe_dir=ref_shots, work_dir=ref_work
            )
            vita_env, _ = build_vita_emulated_env(
                repo_root, spec, vita_emulated=True, shots=shots, probe_dir=vita_shots, work_dir=vita_work
            )
            rc_ref = _run_radical_headless(
                radical_exe, game_dir, game_assembly, schemas_dir, ref_work, frames, ref_env, timeout=timeout
            )
            rc_vita = _run_radical_headless(
                radical_exe, game_dir, game_assembly, schemas_dir, vita_work, frames, vita_env, timeout=timeout
            )
            if rc_ref != 0 or rc_vita != 0:
                raise RuntimeError(
                    f"live visual capture failed for route {rname} (pc_ref rc={rc_ref}, vita_emu rc={rc_vita})"
                )

            # Verify every requested shot frame was freshly written on BOTH sides!
            for s in shots:
                expected_name = f"shot-{s}-backbuffer.png"
                rp = ref_shots / expected_name
                vp = vita_shots / expected_name
                if not rp.is_file() or rp.stat().st_size == 0:
                    raise RuntimeError(f"live visual capture missing fresh PC reference shot: {rp}")
                if not vp.is_file() or vp.stat().st_size == 0:
                    missing_candidates.append(f"{rname}/{expected_name}")
                    continue
                pairs.append((rp, vp, f"{rname}/shot-{s}"))

    if not pairs and not missing_candidates:
        raise ValueError("0 image pairs to compare in --suite visual")

    results = [
        compare_image_pair(rp, vp, label=lbl, thresholds=thresholds, target_size=target_size)
        for rp, vp, lbl in pairs
    ]
    flagged = [r for r in results if r["flagged"]]
    sheet_path: Path | None = None
    if flagged and out_dir is not None:
        sheet_path = build_contact_sheet(
            flagged, out_dir / "visual_contact_sheet.png", target_size=target_size
        )

    errors = [f"[{r['label']}] {', '.join(r['reasons'])}" for r in flagged]
    for mrel in missing_candidates:
        errors.append(f"missing Vita-mode candidate PNG for reference: {mrel}")
    warnings = [f"unmatched extra Vita-mode PNG: {erel}" for erel in extra_candidates]

    return {
        "suite": "visual",
        "status": "FAIL" if errors else "PASS",
        "elapsed_seconds": round(time.perf_counter() - t0, 3),
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "pairs_compared": len(results),
            "flagged_count": len(flagged),
            "passed_count": len(results) - len(flagged),
            "missing_candidate_count": len(missing_candidates),
            "extra_candidate_count": len(extra_candidates),
            "contact_sheet": str(sheet_path) if sheet_path else None,
        },
        "missing_candidates": missing_candidates,
        "extra_candidates": extra_candidates,
        "frames": results,
    }


# ====================================================================================================
# Unified Markdown Report Formatter & Fail-Closed CLI
# ====================================================================================================


def format_preflight_markdown(report: dict) -> str:
    """Format the unified preflight report as compact, actionable Markdown."""
    lines = [
        "# Rubinite Unified Preflight Audit Report",
        "",
        f"- **Overall status:** **{report['status']}**",
        f"- **Suites run:** {', '.join(report['suites_run'])}",
        f"- **Elapsed:** {report['elapsed_seconds']:.2f}s",
        "",
        "| Suite | Status | Errors | Warnings | Elapsed |",
        "|---|---|---:|---:|---:|",
    ]
    for sname in report["suites_run"]:
        s = report["suites"][sname]
        lines.append(
            f"| `{sname}` | **{s['status']}** | {len(s.get('errors', []))} | "
            f"{len(s.get('warnings', []))} | {s.get('elapsed_seconds', 0.0):.2f}s |"
        )
    lines.append("")

    if "static" in report["suites"]:
        st = report["suites"]["static"]
        lines.append("## 1. Static Whole-Game Audit (`audit_game.py`)")
        lines.append(
            f"- Status: **{st['status']}** "
            f"(errors={st['summary']['error_count']}, warnings={st['summary']['warning_count']})"
        )
        for e in st["errors"]:
            lines.append(f"- **[ERROR]** {e}")
        for w in st["warnings"][:10]:
            lines.append(f"- **[WARN]** {w}")
        lines.append("")

    if "icalls" in report["suites"]:
        ic = report["suites"]["icalls"]
        sm = ic["summary"]
        lines.append("## 2. Static Unity Icall Allowlist & Vita Parity Check")
        lines.append(
            f"- Referenced: **{sm['referenced_total']}** | "
            f"Implemented (PC + Vita): **{sm['implemented_both']}** | "
            f"PC-only Vita gaps (`#ifndef __vita__`): **{sm['pc_only_vita_gaps']}** | "
            f"Unreviewed stubs: **{sm['unreviewed_stubs']}** | "
            f"Allowlisted stubs: **{sm['allowlisted_stubs']}** "
            f"(feature-guarded off: {sm['feature_guarded_off']})"
        )
        lines.append(
            f"- `radical#935` P0/P1 sentinels implemented: "
            f"**{sm['radical_935_sentinels_implemented']}/{sm['radical_935_sentinels_total']}**"
        )
        if ic["pc_only_vita_gaps"]:
            lines.append("### PC-Only (`#ifndef __vita__`) Vita Parity Failures")
            for gap in ic["pc_only_vita_gaps"][:25]:
                lines.append(f"- `[VITA-GAP]` `{gap['icall']}` (PC: `{gap['pc_file']}`)")
        if ic["unreviewed_stubs"]:
            lines.append("### Unreviewed Stubbed Icalls")
            for st_item in ic["unreviewed_stubs"][:25]:
                lines.append(f"- `[{st_item['kind']}]` `{st_item['icall']}` ({st_item['occurrences']}x)")
        if ic["stale_allowlist"]:
            lines.append(
                f"- Allowlisted icalls now implemented ({len(ic['stale_allowlist'])}): "
                + ", ".join(f"`{x}`" for x in ic["stale_allowlist"][:8])
            )
        lines.append("")

    if "perf" in report["suites"]:
        pf = report["suites"]["perf"]
        lines.append("## 3. Rolling-Window Performance & Audio Telemetry")
        lines.append(
            f"- Runs evaluated: **{pf['summary']['runs_evaluated']}** "
            f"(PASS={pf['summary']['runs_passed']}, FAIL={pf['summary']['runs_failed']}, "
            f"red-flag 1s windows={pf['summary']['total_red_flag_windows']})"
        )
        lines.append("")
        lines.append(
            "| Run | Mode | Status | Worst 1s `draws` p90/max | Worst 1s `est_ms` p90/max | "
            "Worst 1s `work_ms` p90 | FMOD steals/revives/drops | `au_out_gaps` | Profile | Red-flag windows |"
        )
        lines.append("|---|---|---|---:|---:|---:|---|---:|---|---:|")
        for r in pf["runs"]:
            ww = r["worst_window"]
            wr = r["whole_run"]
            draws_str = f"{_fmt_opt(ww['device_draws_p90'], '{:.0f}')} / {_fmt_opt(ww['device_draws_max'], '{:.0f}')}"
            gpu_str = f"{_fmt_opt(ww['gpu_est_ms_p90'], '{:.1f}')} / {_fmt_opt(ww['gpu_est_ms_max'], '{:.1f}')}"
            gaps_str = str(wr["total_au_out_gaps"]) if wr["total_au_out_gaps"] is not None else "n/a"
            lines.append(
                f"| `{r['label']}` | {r['mode']} | **{r['status']}** | "
                f"{draws_str} | {gpu_str} | {ww['work_ms_p90']:.2f} | "
                f"{ww['fmod_steals_per_sec']:.1f}/s / {ww['fmod_revives_per_sec']:.1f}/s / {wr['total_fmod_drops']} | "
                f"{gaps_str} | {r['profile_source']} | {r['red_flag_window_count']} |"
            )
        for r in pf["runs"]:
            for err in r["errors"][:10]:
                lines.append(f"- `[{r['label']}]` {err}")
        lines.append("")

    if "visual" in report["suites"]:
        vi = report["suites"]["visual"]
        sm = vi["summary"]
        lines.append("## 4. Vita-Mode Visual Diff Suite")
        lines.append(
            f"- Pairs compared: **{sm['pairs_compared']}** | "
            f"Flagged: **{sm['flagged_count']}** | Passed: **{sm['passed_count']}** | "
            f"Missing candidates: **{sm['missing_candidate_count']}**"
        )
        if sm.get("contact_sheet"):
            lines.append(f"- Contact sheet (flagged frames only): `{sm['contact_sheet']}`")
        lines.append("")
        lines.append("| Frame | Status | SSIM | Mean/p99 RGB | Worst Region | Laplacian Ratio | Black Box | Reasons |")
        lines.append("|---|---|---:|---:|---:|---:|---|---|")
        for f in vi["frames"]:
            m = f["metrics"]
            bb = m["black_box"]
            bb_str = f"{bb['area_px']}px ({bb['fill_ratio']:.2f})" if bb["area_px"] else "-"
            lines.append(
                f"| `{f['label']}` | **{'FLAG' if f['flagged'] else 'OK'}** | {m['ssim']:.4f} | "
                f"{m['mean_abs_rgb']:.2f} / {m['p99_abs_rgb']:.1f} | {m['worst_region_mean_diff']:.1f} | "
                f"{m['laplacian_ratio']:.3f} | {bb_str} | {', '.join(f['reasons']) or '-'} |"
            )
        for mrel in vi.get("missing_candidates", []):
            lines.append(f"- **[MISSING]** `{mrel}` has no matching Vita-mode candidate PNG")
        lines.append("")

    return "\n".join(lines)


def _parse_suites_arg(raw: str) -> list[str]:
    tokens = [s.strip().lower() for s in raw.split(",") if s.strip()]
    if not tokens:
        raise ValueError(f"--suite must name at least one suite (valid: {', '.join(VALID_SUITES)}, all)")
    # Validate EVERY token BEFORE expanding 'all' so '--suite all,typo' always exits 2!
    allowed = set(VALID_SUITES) | {"all"}
    unknown = sorted(set(tokens) - allowed)
    if unknown:
        raise ValueError(
            f"unknown --suite value(s): {', '.join(unknown)} (valid: {', '.join(VALID_SUITES)}, all)"
        )
    if "all" in tokens:
        return list(VALID_SUITES)
    return [s for s in VALID_SUITES if s in tokens]


def _parse_routes_arg(raw: str) -> list[str]:
    tokens = [s.strip() for s in raw.split(",") if s.strip()]
    if not tokens:
        raise ValueError("--routes must not be empty")
    expanded: list[str] = []
    for tok in tokens:
        if tok in ROUTE_PRESETS:
            expanded.extend(ROUTE_PRESETS[tok])
        else:
            expanded.append(tok)
    return list(dict.fromkeys(expanded))


def _parse_pair_specs(specs: list[str]) -> list[tuple[Path, Path, str]]:
    out: list[tuple[Path, Path, str]] = []
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"invalid --pair {spec!r}; expected <ref.png>=<vita.png>[:<label>]")
        left, right = spec.split("=", 1)
        label: str | None = None
        if ":" in right:
            head, tail = right.rsplit(":", 1)
            if head and not (len(head) == 1 and head.isalpha()):
                right, label = head, tail
        rp, vp = Path(left), Path(right)
        out.append((rp, vp, label or vp.stem))
    return out


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Unified automated pre-playtest audit & sweeper for Rubinite on Radical."
    )
    ap.add_argument(
        "--suite",
        default="static,icalls",
        help=f"Comma-separated suites to run: {','.join(VALID_SUITES)} or all (default: static,icalls)",
    )
    ap.add_argument("--out-dir", type=Path, default=None, help="Directory for JSON/Markdown reports and artifacts")
    ap.add_argument("--json", dest="json_path", type=Path, default=None, help="Optional explicit JSON report path")
    ap.add_argument("--md", dest="md_path", type=Path, default=None, help="Optional explicit Markdown report path")

    # Shared checkout/build inputs (scripts/locate.py is deferred until needed)
    ap.add_argument("--game", type=Path, default=None, help="Rubinite game install folder")
    ap.add_argument("--radical", type=Path, default=None, help="Radical checkout root")
    ap.add_argument("--radical-exe", type=Path, default=None, help="Path to radical.exe")
    ap.add_argument("--game-assembly", type=Path, default=None, help="Path to dn2cpp x64 GameAssembly.dll")
    ap.add_argument("--schemas", type=Path, default=None, help="Path to typetree schemas directory")

    # Static suite options
    ap.add_argument("--static-sections", type=str, default=None, help="Optional subset for audit_game.py --sections")

    # Icalls suite options
    ap.add_argument("--cpp-dir", type=Path, default=None, help="dn2cpp generated cpp/ directory")
    ap.add_argument("--icall-list", type=Path, default=None, help="Plain text icall list file (alternative to --cpp-dir)")
    ap.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST, help="Path to icall_allowlist.json")
    ap.add_argument("--physics3d", action=argparse.BooleanOptionalAction, default=None, help="Override RADICAL_PHYSICS3D")
    ap.add_argument("--navmesh", action=argparse.BooleanOptionalAction, default=None, help="Override RADICAL_NAVMESH")
    ap.add_argument(
        "--icall-backend",
        choices=("auto", "cpp", "python"),
        default="auto",
        help="Preprocessor backend for Radical tools/audit_icalls.py (default: auto)",
    )

    # Perf suite options
    ap.add_argument("--routes", type=str, default=None, help="Comma-separated route names or presets (quick, bosses, full)")
    ap.add_argument("--vita-log", type=Path, action="append", default=None, help="Real Vita --screen off run folder to score")
    ap.add_argument("--shader-cache", type=Path, default=None, help="Path to Vita shader-cache.bin for RADICAL_GPU_COST=1")
    ap.add_argument("--window-frames", type=int, default=50, help="Rolling window size in frames for fixed-dt runs (default: 50)")
    ap.add_argument("--window-step", type=int, default=1, help="Rolling window slide step in frames (default: 1 = stride-1)")
    ap.add_argument("--warmup-frames", type=int, default=10, help="Initial frames skipped before rolling windows (default: 10)")
    ap.add_argument("--max-frames", type=int, default=None, help="Optional frame cap for live PC route runs")
    ap.add_argument("--timeout", type=int, default=1800, help="Per-route subprocess timeout in seconds (default: 1800)")
    ap.add_argument("--thresholds", type=Path, default=None, help="Optional JSON file overriding perf thresholds")

    # Visual suite options
    ap.add_argument("--ref-dir", type=Path, default=None, help="Reference PNG directory (PC-default or Unity)")
    ap.add_argument("--vita-dir", type=Path, default=None, help="Vita-emulated (960x544) PNG directory")
    ap.add_argument("--pair", action="append", default=None, help="Explicit PNG pair: <ref.png>=<vita.png>[:<label>]")
    ap.add_argument("--visual-thresholds", type=Path, default=None, help="Optional JSON overriding visual thresholds")

    return ap


def _load_optional_json_dict(path: Path | None, flag_name: str) -> dict | None:
    if path is None:
        return None
    if not path.is_file():
        raise ValueError(f"{flag_name} file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {flag_name} ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{flag_name} must contain a JSON object")
    return data


def _find_schemas(radical_root: Path | None) -> Path | None:
    if radical_root is None:
        return None
    cand = radical_root / "work" / "typetrees"
    return cand if cand.is_dir() else None


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        suites = _parse_suites_arg(args.suite)
        perf_thresholds = _load_optional_json_dict(args.thresholds, "--thresholds")
        visual_thresholds = _load_optional_json_dict(args.visual_thresholds, "--visual-thresholds")
        routes = _parse_routes_arg(args.routes) if args.routes is not None else None
        explicit_pairs = _parse_pair_specs(args.pair) if args.pair else None

        static_sections: list[str] | None = None
        if args.static_sections is not None:
            static_sections = [s.strip() for s in args.static_sections.split(",") if s.strip()]
            if not static_sections:
                raise ValueError("--static-sections must name at least one section")

        need_live_pc_perf = ("perf" in suites) and not args.vita_log
        need_live_pc_visual = (
            ("visual" in suites) and not explicit_pairs and args.ref_dir is None and args.vita_dir is None
        )
        need_game = ("static" in suites) or need_live_pc_perf or need_live_pc_visual
        need_radical = ("static" in suites) or ("icalls" in suites) or need_live_pc_perf or need_live_pc_visual

        game_dir = args.game.resolve() if args.game is not None else None
        radical_root = args.radical.resolve() if args.radical is not None else None

        if (need_game and game_dir is None) or (need_radical and radical_root is None):
            try:
                loc = _import_locate()
                if need_game and game_dir is None:
                    game_dir = Path(loc.default_game()).resolve()
                if need_radical and radical_root is None:
                    radical_root = Path(loc.LOCATOR.radical_root()).resolve()
            except SystemExit as exc:
                msg = str(exc.code) if exc.code not in (None, 0) else "auto-discovery failed"
                raise ValueError(f"auto-discovery via scripts/locate.py failed: {msg}") from exc

        radical_exe = args.radical_exe.resolve() if args.radical_exe is not None else (
            (radical_root / "build" / "radical.exe") if radical_root is not None else None
        )
        game_assembly = args.game_assembly.resolve() if args.game_assembly is not None else (
            REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll"
        )
        schemas_dir = args.schemas.resolve() if args.schemas is not None else _find_schemas(radical_root)

        out_dir = args.out_dir.resolve() if args.out_dir is not None else None

        t0 = time.perf_counter()
        suite_results: dict[str, dict] = {}

        if "static" in suites:
            assert game_dir is not None and radical_root is not None
            suite_results["static"] = run_static_suite(
                game_dir, radical_root, repo_root=REPO, sections=static_sections
            )

        if "icalls" in suites:
            assert radical_root is not None
            cpp_dir = args.cpp_dir.resolve() if args.cpp_dir is not None else None
            icall_list = args.icall_list.resolve() if args.icall_list is not None else None
            if cpp_dir is None and icall_list is None:
                cpp_dir = resolve_default_cpp_dir(REPO)
            suite_results["icalls"] = run_icalls_suite(
                radical_root,
                cpp_dir=cpp_dir,
                icall_list=icall_list,
                allowlist_path=args.allowlist.resolve(),
                physics3d=args.physics3d,
                navmesh=args.navmesh,
                backend=args.icall_backend,
            )

        if "perf" in suites:
            vita_dirs = [p.resolve() for p in args.vita_log] if args.vita_log else None
            suite_results["perf"] = run_perf_suite(
                vita_log_dirs=vita_dirs,
                routes=routes,
                out_dir=out_dir,
                repo_root=REPO,
                radical_exe=radical_exe,
                game_dir=game_dir,
                game_assembly=game_assembly,
                schemas_dir=schemas_dir,
                shader_cache=args.shader_cache.resolve() if args.shader_cache else None,
                window_frames=args.window_frames,
                window_step=args.window_step,
                warmup_frames=args.warmup_frames,
                max_frames=args.max_frames,
                timeout=args.timeout,
                thresholds=perf_thresholds,
            )

        if "visual" in suites:
            suite_results["visual"] = run_visual_suite(
                ref_dir=args.ref_dir.resolve() if args.ref_dir else None,
                vita_dir=args.vita_dir.resolve() if args.vita_dir else None,
                explicit_pairs=explicit_pairs,
                out_dir=out_dir,
                routes=routes,
                repo_root=REPO,
                radical_exe=radical_exe,
                game_dir=game_dir,
                game_assembly=game_assembly,
                schemas_dir=schemas_dir,
                max_frames=args.max_frames,
                timeout=args.timeout,
                thresholds=visual_thresholds,
            )

        overall_fail = any(r["status"] != "PASS" for r in suite_results.values())
        report = {
            "format": 1,
            "status": "FAIL" if overall_fail else "PASS",
            "elapsed_seconds": round(time.perf_counter() - t0, 3),
            "suites_run": suites,
            "suites": suite_results,
        }
        md = format_preflight_markdown(report)

        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "preflight_report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            (out_dir / "preflight_report.md").write_text(md + "\n", encoding="utf-8")
        if args.json_path is not None:
            args.json_path.parent.mkdir(parents=True, exist_ok=True)
            args.json_path.write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        if args.md_path is not None:
            args.md_path.parent.mkdir(parents=True, exist_ok=True)
            args.md_path.write_text(md + "\n", encoding="utf-8")

        print(md)
        return 1 if overall_fail else 0

    except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
        print(f"preflight_sweep: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
