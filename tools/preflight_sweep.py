"""Unified automated pre-playtest audit & sweeper for Rubinite on Radical.

Closes the blind spots that previously required manual PS Vita playtesting:

  1. --suite static : Runs tools/audit_game.py (MonoBehaviour messages, shaders/keywords,
                      directly-shown RenderTextures & CDRAM, pooled prefab traps, timelines,
                      and SpriteShapes).
  2. --suite icalls : Static Unity icall-gap allowlist checker comparing compiled dn2cpp
                      generated C++ against Radical's runtime/ icall registry (tracking
                      #ifdef __vita__ / #ifndef __vita__ / RADICAL_PHYSICS3D / RADICAL_NAVMESH)
                      and tools/icall_allowlist.json. Fails loudly on ANY new unreviewed stub
                      or ANY PC-only (#ifndef __vita__) icall hit.
  3. --suite perf   : Rolling-window (1-second / 50-frame) Performance & Audio Telemetry Sweeper.
                      Runs configurable Rubinite routes headlessly on PC in Vita-emulated mode
                      (960x544, RUBINITE_LOW_PRESET=on, RADICAL_GAME_POSTFX=vita,
                      RUBINITE_FMOD_BURST_COALESCE=1, RADICAL_PROFILE=1, RADICAL_GPU_COST=1,
                      RUBINITE_FMOD_TRACE=1, at Windows Idle priority), OR scores a real-Vita
                      --screen off run folder (--vita-log <dir>) with the exact same engine.
  4. --suite visual : Vita-Mode Visual Diff Suite comparing Vita-emulated (960x544) PNGs
                      against PC-default / Unity reference PNGs using four detectors:
                        - Mean/p99 absolute RGB diff & local windowed SSIM
                        - Worst-region bounding box crop (localized UI/geometry regressions)
                        - Laplacian edge-sharpness ratio (half-res blurred/pixelated masks)
                        - Unexpected opaque black-box / dark-quad delta detector (EFFECT_BUMP)
                      Outputs a single compact PNG contact sheet (Reference | Vita-Mode |
                      4x Amplified Diff) containing ONLY flagged frames + JSON & Markdown.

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
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

VALID_SUITES = ("static", "icalls", "perf", "visual")
DEFAULT_ALLOWLIST = HERE / "icall_allowlist.json"
VITA_RESOLUTION = (960, 544)

# Standard Rubinite target scales for RADICAL_GPU_COST (matches radical/tools/gate/games.json).
RUBINITE_GPU_COST_TARGET_SCALE = (
    "LightMaskCamera=240x136,"
    "ShadowInWaterMaskCamera=120x68,"
    "ShadowInPlatformMaskCamera=120x68,"
    "PoisonGroundMaskCamera=120x68,"
    "CharacterMaskCamera=480x272"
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

# Sentinel P0/P1 icalls implemented in radical#935 (must NEVER regress into stubbed state).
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
# Suite 2: --suite icalls (Static Unity icall-gap allowlist & #ifdef __vita__ parity checker)
# ====================================================================================================

_RESOLVE_NEEDLE = b'dn2cpp_radical_resolve_icall("'
_CPP_SUFFIXES = frozenset({".cpp", ".h", ".hpp"})
_PHYSICS3D_FILES = frozenset({
    "runtime/bindings/character_joint.cpp",
    "runtime/bindings/rigidbody.cpp",
    "runtime/bindings/physics3d.cpp",
    "runtime/bindings/physics3d_queries.cpp",
})
_NAVMESH_FILES = frozenset({
    "runtime/navigation/bindings.cpp",
    "runtime/bindings/navmesh_agent.cpp",
})
_UNESCAPE = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ICALL_REG_TOKEN_RE = re.compile(
    r"\bRADICAL_ICALL\s*\("
    r"|\bRADICAL_DIRECT_[A-Z0-9_]+\s*\("
    r"|\b\w*Registration\b"
)


def _short_icall(icall: str) -> str:
    lp = icall.find("(")
    return icall[:lp] if lp != -1 else icall


def _base_icall_key(icall: str) -> tuple[str, str]:
    sn = _short_icall(icall)
    if "::" not in sn:
        return (sn, "")
    cls, meth = sn.split("::", 1)
    if meth.endswith("_Injected"):
        meth = meth[: -len("_Injected")]
    return (cls, meth)


def _is_registered(icall: str, reg: dict[str, str]) -> bool:
    return icall in reg or _short_icall(icall) in reg


def _reg_source(icall: str, reg: dict[str, str]) -> str:
    return reg.get(icall) or reg.get(_short_icall(icall), "")


def _unescape_c_str(s: str) -> str:
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 1
            out.append(_UNESCAPE.get(s[i], s[i]))
        else:
            out.append(s[i])
        i += 1
    return "".join(out)


def _parse_c_string_at(text: str, i: int) -> tuple[str | None, int]:
    n = len(text)
    parts: list[str] = []
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n or text[i] != '"':
            break
        i += 1
        buf: list[str] = []
        while i < n and text[i] != '"':
            if text[i] == "\\" and i + 1 < n:
                i += 1
                buf.append(_UNESCAPE.get(text[i], text[i]))
            else:
                buf.append(text[i])
            i += 1
        if i < n and text[i] == '"':
            i += 1
        parts.append("".join(buf))
    return ("".join(parts) if parts else None), i


def _strip_cpp_comments(src: str) -> str:
    src = src.replace("\r\n", "\n").replace("\r", "\n")
    src = re.sub(r"\\\n", "", src)
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch in ('"', "'"):
            q = ch
            start = i
            i += 1
            while i < n and src[i] != q:
                i += 2 if (src[i] == "\\" and i + 1 < n) else 1
            if i < n:
                i += 1
            out.append(src[start:i])
        elif ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            if nl == -1:
                break
            i = nl
        elif ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = src.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _eval_cpp_cond(expr: str, defines: set[str]) -> bool:
    s = expr.strip()
    if not s:
        return False
    s = re.sub(
        r"\bdefined\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)",
        lambda m: " 1 " if m.group(1) in defines else " 0 ",
        s,
    )
    s = re.sub(
        r"\bdefined\s+([A-Za-z_][A-Za-z0-9_]*)",
        lambda m: " 1 " if m.group(1) in defines else " 0 ",
        s,
    )
    s = _IDENT_RE.sub(lambda m: "1" if m.group(0) in defines else "0", s)
    s = re.sub(r"\b(\d+)[uUlL]+\b", r"\1", s)
    s = s.replace("&&", " and ").replace("||", " or ")
    s = re.sub(r"!(?!=)", " not ", s)
    safe = re.sub(r"\b(?:and|or|not)\b", "", s)
    if re.search(r"[^0-9xXa-fA-F()+\-*/%<>=!&|^~\s]", safe):
        return False
    try:
        return bool(eval(s, {"__builtins__": {}}, {}))
    except Exception:
        return False


def _filter_cpp_conditionals(src: str, initial_defines: set[str]) -> str:
    """Evaluate #ifdef/#ifndef/#if/#elif/#else/#endif blocks cleanly for standalone fixtures."""
    defines = set(initial_defines)
    stack: list[tuple[bool, bool, bool]] = []
    kept: list[str] = []

    def is_active() -> bool:
        return all(item[1] for item in stack)

    for line in _strip_cpp_comments(src).split("\n"):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            m = re.match(r"#\s*([a-z]+)\b(.*)$", stripped)
            if m:
                kw, rest = m.group(1), m.group(2)
                if kw == "ifdef":
                    parent = is_active()
                    ident = rest.strip().split()[0] if rest.strip() else ""
                    cond = parent and (ident in defines)
                    stack.append((parent, cond, cond))
                elif kw == "ifndef":
                    parent = is_active()
                    ident = rest.strip().split()[0] if rest.strip() else ""
                    cond = parent and (ident not in defines)
                    stack.append((parent, cond, cond))
                elif kw == "if":
                    parent = is_active()
                    cond = parent and _eval_cpp_cond(rest, defines)
                    stack.append((parent, cond, cond))
                elif kw == "elif" and stack:
                    parent, _, taken = stack.pop()
                    cond = parent and (not taken) and _eval_cpp_cond(rest, defines)
                    stack.append((parent, cond, taken or cond))
                elif kw == "else" and stack:
                    parent, _, taken = stack.pop()
                    stack.append((parent, parent and (not taken), True))
                elif kw == "endif" and stack:
                    stack.pop()
                elif is_active():
                    if kw == "define":
                        dm = _IDENT_RE.match(rest.lstrip())
                        if dm:
                            defines.add(dm.group(0))
                    elif kw == "undef":
                        um = _IDENT_RE.match(rest.lstrip())
                        if um:
                            defines.discard(um.group(0))
            continue
        if is_active():
            kept.append(line)
    return "\n".join(kept)


def _extract_registered_builtin(
    radical_root: Path,
    *,
    vita: bool,
    physics3d: bool,
    navmesh: bool,
) -> dict[str, str]:
    """Self-contained fallback scanner for Radical runtime/ icall bindings."""
    runtime_dir = radical_root / "runtime"
    if not runtime_dir.is_dir():
        raise ValueError(f"radical root has no runtime/ directory: {radical_root}")
    defines: set[str] = set()
    if vita:
        defines.add("__vita__")
    if physics3d:
        defines.add("RADICAL_PHYSICS3D")
    if navmesh:
        defines.add("RADICAL_NAVMESH")

    icalls: dict[str, str] = {}
    for p in sorted(runtime_dir.rglob("*.cpp")):
        rel = p.relative_to(radical_root).as_posix()
        if rel == "runtime/scripting/icalls.cpp" or rel.startswith("runtime/dn2cpp/"):
            continue
        if rel in _PHYSICS3D_FILES and not physics3d:
            continue
        if rel in _NAVMESH_FILES and vita and not navmesh:
            continue
        raw = p.read_bytes()
        if b"RADICAL_ICALL" not in raw and b"RADICAL_DIRECT_" not in raw and b"Registration" not in raw:
            continue
        active_src = _filter_cpp_conditionals(raw.decode("utf-8", errors="replace"), defines)
        n = len(active_src)
        for m in _ICALL_REG_TOKEN_RE.finditer(active_src):
            tok = m.group(0)
            i = m.end()
            if tok.startswith("RADICAL_ICALL") or tok.startswith("RADICAL_DIRECT_"):
                name, _ = _parse_c_string_at(active_src, i)
                if name and "::" in name:
                    icalls[name] = rel
            else:
                while i < n and active_src[i].isspace():
                    i += 1
                if i < n and active_src[i] == "<":
                    depth = 0
                    while i < n:
                        if active_src[i] == "<":
                            depth += 1
                        elif active_src[i] == ">":
                            depth -= 1
                            if depth == 0:
                                i += 1
                                break
                        i += 1
                while i < n and active_src[i].isspace():
                    i += 1
                if i < n and (active_src[i].isalpha() or active_src[i] == "_"):
                    while i < n and (active_src[i].isalnum() or active_src[i] == "_"):
                        i += 1
                    while i < n and active_src[i].isspace():
                        i += 1
                if i < n and active_src[i] == "(":
                    name, _ = _parse_c_string_at(active_src, i + 1)
                    if name and "::" in name:
                        icalls[name] = rel
    return icalls


def extract_dn2cpp_icalls(cpp_dir: Path) -> tuple[dict[str, dict], int]:
    """Scan generated dn2cpp C++ files for dn2cpp_radical_resolve_icall(\"...\") entries."""
    if not cpp_dir.is_dir():
        raise ValueError(f"--cpp-dir is not a directory: {cpp_dir}")
    files = sorted(
        p for p in cpp_dir.rglob("*") if p.is_file() and p.suffix.lower() in _CPP_SUFFIXES
    )
    if not files:
        raise ValueError(f"no .cpp/.h/.hpp files found under --cpp-dir: {cpp_dir}")

    counts: dict[str, int] = collections.defaultdict(int)
    file_map: dict[str, set[str]] = collections.defaultdict(set)
    nlen = len(_RESOLVE_NEEDLE)
    for p in files:
        data = p.read_bytes()
        if _RESOLVE_NEEDLE not in data:
            continue
        rel = p.relative_to(cpp_dir).as_posix()
        pos = 0
        dlen = len(data)
        while True:
            idx = data.find(_RESOLVE_NEEDLE, pos)
            if idx == -1:
                break
            start = idx + nlen
            end = start
            while end < dlen:
                q = data.find(b'"', end)
                if q == -1:
                    end = -1
                    break
                bs = 0
                k = q - 1
                while k >= start and data[k] == 0x5C:
                    bs += 1
                    k -= 1
                if bs % 2 == 0:
                    end = q
                    break
                end = q + 1
            if end == -1:
                break
            raw = data[start:end].decode("utf-8", errors="replace")
            if "\\" in raw:
                raw = _unescape_c_str(raw)
            if raw:
                counts[raw] += 1
                file_map[raw].add(rel)
            pos = end + 1

    refs = {
        ic: {"occurrences": counts[ic], "files": sorted(file_map[ic])}
        for ic in sorted(counts)
    }
    return refs, len(files)


def extract_icall_list_file(list_path: Path) -> tuple[dict[str, dict], int]:
    """Read newline-separated icall signatures from a plain text file (# comments supported)."""
    if not list_path.is_file():
        raise ValueError(f"--icall-list file not found: {list_path}")
    counts: dict[str, int] = collections.defaultdict(int)
    for raw in list_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            counts[line] += 1
    refs = {ic: {"occurrences": counts[ic], "files": [list_path.name]} for ic in sorted(counts)}
    return refs, 1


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


def _extract_radical_registries(
    radical_root: Path,
    *,
    physics3d: bool,
    navmesh: bool,
    backend: str = "auto",
) -> tuple[dict[str, str], dict[str, str], dict[str, str], str]:
    """Extract (pc_reg, vita_reg, all_features_reg, backend_used) from radical_root/runtime."""
    upstream = radical_root / "tools" / "audit_icalls.py"
    if upstream.is_file() and backend != "builtin":
        ai = _load_module_by_path("radical_audit_icalls", upstream)
        pc_reg, vita_reg, used = ai.extract_registered_icalls(
            radical_root, physics3d=physics3d, navmesh=navmesh, backend=backend
        )
        if not physics3d or not navmesh:
            all_pc, all_vita, _ = ai.extract_registered_icalls(
                radical_root, physics3d=True, navmesh=True, backend=backend
            )
            all_reg = dict(all_pc)
            all_reg.update(all_vita)
        else:
            all_reg = dict(pc_reg)
            all_reg.update(vita_reg)
        return pc_reg, vita_reg, all_reg, f"radical/audit_icalls:{used}"

    pc_reg = _extract_registered_builtin(
        radical_root, vita=False, physics3d=physics3d, navmesh=navmesh
    )
    vita_reg = _extract_registered_builtin(
        radical_root, vita=True, physics3d=physics3d, navmesh=navmesh
    )
    all_reg = _extract_registered_builtin(
        radical_root, vita=False, physics3d=True, navmesh=True
    )
    all_reg.update(
        _extract_registered_builtin(radical_root, vita=True, physics3d=True, navmesh=True)
    )
    return pc_reg, vita_reg, all_reg, "builtin"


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
    """Audit dn2cpp-referenced Unity icalls against Radical's PC/Vita registry and allowlist."""
    t0 = time.perf_counter()
    if not (radical_root / "runtime").is_dir():
        raise ValueError(f"--radical has no runtime/ directory: {radical_root}")

    allowlist = load_icall_allowlist(allowlist_path)
    build_flags = allowlist.get("build_flags", {})
    use_p3d = bool(build_flags.get("physics3d", False)) if physics3d is None else bool(physics3d)
    use_nav = bool(build_flags.get("navmesh", False)) if navmesh is None else bool(navmesh)
    allow_entries: dict = allowlist["entries"]

    if cpp_dir is not None and icall_list is not None:
        raise ValueError("pass only one of --cpp-dir or --icall-list")
    if icall_list is not None:
        refs, source_files = extract_icall_list_file(icall_list)
        source_desc = str(icall_list)
    else:
        if cpp_dir is None:
            raise ValueError(
                "no dn2cpp cpp/ directory found; build dn2cpp or pass --cpp-dir / --icall-list"
            )
        refs, source_files = extract_dn2cpp_icalls(cpp_dir)
        source_desc = str(cpp_dir)

    if not refs:
        raise ValueError(f"0 icall references extracted from {source_desc} (fail-closed)")

    pc_reg, vita_reg, all_reg, backend_used = _extract_radical_registries(
        radical_root, physics3d=use_p3d, navmesh=use_nav, backend=backend
    )

    by_base: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for ic in pc_reg:
        by_base[_base_icall_key(ic)].add(ic)
    for ic in vita_reg:
        by_base[_base_icall_key(ic)].add(ic)

    implemented_both: list[str] = []
    implemented_vita_only: list[str] = []
    pc_only_vita_gaps: list[dict] = []
    unreviewed_stubs: list[dict] = []
    allowlisted_stubs: list[dict] = []
    feature_guarded_off: list[dict] = []

    for ic in sorted(refs):
        meta = refs[ic]
        in_pc = _is_registered(ic, pc_reg)
        in_vita = _is_registered(ic, vita_reg)
        if in_pc and in_vita:
            implemented_both.append(ic)
            continue
        if in_pc and not in_vita:
            # PC-only (#ifndef __vita__) icall hit -> ALWAYS a hard failure!
            pc_only_vita_gaps.append({
                "icall": ic,
                "pc_file": _reg_source(ic, pc_reg),
                "occurrences": meta["occurrences"],
                "files": meta["files"],
            })
            continue
        if in_vita and not in_pc:
            implemented_vita_only.append(ic)
            continue

        # Not implemented under active build flags. Classify cause & check allowlist.
        in_all = _is_registered(ic, all_reg)
        related = sorted(by_base.get(_base_icall_key(ic), set()))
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
            entry["feature_file"] = _reg_source(ic, all_reg)
            feature_guarded_off.append(entry)

        if allow_meta is None:
            unreviewed_stubs.append(entry)
        else:
            entry["tier"] = allow_meta.get("tier", "Reviewed")
            entry["group"] = allow_meta.get("group", "Reviewed")
            allowlisted_stubs.append(entry)

    # Check if any allowlisted entries have since been implemented on both PC & Vita.
    implemented_set = set(implemented_both)
    stale_allowlist = sorted(ic for ic in allow_entries if ic in implemented_set)

    # Sentinel verification for P0/P1 icalls implemented in radical#935.
    sentinel_referenced = [ic for ic in RADICAL_935_SENTINEL_ICALLS if ic in refs]
    sentinel_implemented = [ic for ic in sentinel_referenced if ic in implemented_set]
    sentinel_missing = [ic for ic in sentinel_referenced if ic not in implemented_set]

    errors: list[str] = []
    warnings: list[str] = []
    if pc_only_vita_gaps:
        errors.append(
            f"{len(pc_only_vita_gaps)} PC-only (#ifndef __vita__) icall(s) referenced by game "
            f"(first: {pc_only_vita_gaps[0]['icall']})"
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
            "backend": backend_used,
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

_FMOD_EV_RE = re.compile(r"RUB_FMOD_EV\s+f=(\d+)\s+(.*)$")
_DECODE_CACHE_RE = re.compile(r"decoded once:.*?(\d+)\s+let go", re.IGNORECASE)
_DECODE_EVICT_ALT_RE = re.compile(r"decode_cache[^\n]*?evict\w*[\s:=]+(\d+)", re.IGNORECASE)
_PROFILE_FRAME_HDR_RE = re.compile(r"\bprofile\s+frame\s+(\d+):\s+([0-9.]+)\s+ms\s+of\s+work")
_PROFILE_COUNTER_ROW_RE = re.compile(
    r"^\s*(?:[IWD]\s+profile\s+)?([0-9.]+)\s+ms\s+self\s+([0-9.]+)\s+ms\s+total\s+(\d+)\s+calls\s+(.+?)\s*$"
)
_LOG_ERROR_PREFIX_RE = re.compile(r"^(?:[EF]\s+\S+|\[[EF]\])")
_MANAGED_EXCEPTION_RE = re.compile(
    r"(?:Unhandled\s+exception|NullReferenceException|MissingReferenceException|"
    r"IndexOutOfRangeException|ArgumentOutOfRangeException|InvalidOperationException|"
    r"DivideByZeroException|StackOverflowException|ExecutionEngineException|"
    r"TypeInitializationException|TargetInvocationException|KeyNotFoundException)"
)
_SHADER_MISS_RE = re.compile(
    r"shader cache miss\s*\(|\b[1-9]\d*\s+compiled at run time\b",
    re.IGNORECASE,
)
_TEST_CALLS_ALLOW_RE = re.compile(r'RADICAL_TEST_CALLS_ALLOW\s*=\s*"([^"]+)"')
_ROUTE_END_RE = re.compile(r"^\s*frame\s+(\d+)\s+end\b")


def parse_frames_tsv(path: Path) -> list[dict[str, float]]:
    """Parse frames.tsv into a list of float dicts (skipping truncated final crash row if any)."""
    if not path.is_file():
        raise ValueError(f"frames.tsv not found: {path}")
    rows: list[dict[str, float]] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = next(reader, None)
        if not header or header == [""]:
            raise ValueError(f"frames.tsv has no header (empty): {path}")
        for values in reader:
            if not values or len(values) != len(header):
                continue
            try:
                rows.append({k: float(v) for k, v in zip(header, values)})
            except ValueError:
                continue
    if not rows:
        raise ValueError(f"frames.tsv has no valid frame rows: {path}")
    return rows


def parse_gpu_cost_tsv(path: Path) -> dict[int, dict]:
    """Parse gpu-cost.tsv keyed by frame number."""
    if not path.is_file():
        return {}
    out: dict[int, dict] = {}
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        if not reader.fieldnames or "frame" not in reader.fieldnames:
            return {}
        for row in reader:
            try:
                frame = int(float(row["frame"]))
                est_ms = float(row.get("est_ms", 0.0) or 0.0)
                draws = float(row.get("draws", 0.0) or 0.0)
                mpx_default = float(row.get("mpx_default", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            out[frame] = {
                "est_ms": est_ms,
                "draws": draws,
                "mpx_default": mpx_default,
                "top": (row.get("top") or "").strip(),
            }
    return out


def parse_profile_tsv(path: Path) -> list[dict]:
    """Parse RADICAL_PROFILE profile.tsv (name, calls, total_ms, self_ms)."""
    if not path.is_file():
        return []
    rows: list[dict] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        header: list[str] | None = None
        for raw in fh:
            line = raw.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            if len(parts) < 4:
                continue
            try:
                rows.append({
                    "name": parts[0],
                    "calls": int(parts[1]),
                    "total_ms": float(parts[2]),
                    "self_ms": float(parts[3]),
                })
            except ValueError:
                continue
    return rows


def _classify_profile_counter(name: str) -> str | None:
    """Map a Radical profile counter name to one of the 5 tracked hot icall/subsystem buckets."""
    if "OverlapCollider" in name or "Collider2D::Overlap" in name:
        return "overlap_collider"
    if (
        "HasPropertyBlock" in name
        or "GetPropertyBlock" in name
        or "SetPropertyBlock" in name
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
    """Extract per-frame FMOD events, slow-frame profile counters, decode evictions, errors, and shader misses."""
    res = {
        "fmod_steals_by_frame": collections.defaultdict(int),
        "fmod_revives_by_frame": collections.defaultdict(int),
        "fmod_drops_by_frame": collections.defaultdict(int),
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
        "shader_compile_misses": [],
    }
    if not path.is_file():
        return res

    cur_profile_frame: int | None = None
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.rstrip("\r\n")
            if not line:
                cur_profile_frame = None
                continue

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
                # Ignore benign info/debug lines that merely mention an exception class name in metadata
                if not line.startswith("I icalls") and not line.startswith("W icalls"):
                    res["runtime_errors"].append({"line": lineno, "text": line[:240]})

            # Shader compile misses (GXM / shader-cache.bin misses)
            if _SHADER_MISS_RE.search(line):
                res["shader_compile_misses"].append({"line": lineno, "text": line[:240]})

    return res


def evaluate_perf_run(
    run_dir: Path,
    *,
    label: str | None = None,
    window_frames: int = 50,
    window_step: int = 10,
    warmup_frames: int = 10,
    fps: float = 50.0,
    thresholds: dict | None = None,
    is_vita_log: bool | None = None,
    expect_shader_cache: bool = False,
) -> dict:
    """Evaluate a PC Vita-emulated OR real PS Vita run folder using 1-second rolling windows."""
    if not run_dir.is_dir():
        raise ValueError(f"perf run directory not found: {run_dir}")
    if window_frames <= 0:
        raise ValueError(f"--window-frames must be positive, got {window_frames}")

    # Support passing either <work> or <work>/run
    base_dir = run_dir / "run" if (run_dir / "run" / "frames.tsv").is_file() else run_dir
    frames_path = base_dir / "frames.tsv"
    log_path = base_dir / "radical.log"
    gpu_cost_path = base_dir / "gpu-cost.tsv"
    profile_tsv_path = base_dir / "profile.tsv"

    rows = parse_frames_tsv(frames_path)
    gpu_cost = parse_gpu_cost_tsv(gpu_cost_path)
    profile_rows = parse_profile_tsv(profile_tsv_path)
    log_tel = parse_radical_log_telemetry(log_path)

    th = dict(DEFAULT_PERF_THRESHOLDS)
    if thresholds:
        th.update(thresholds)

    # Auto-detect real Vita console logs from Vita-only columns in frames.tsv.
    if is_vita_log is None:
        first_keys = set(rows[0].keys())
        is_vita_log = bool({"disp_missed", "cdram_used_mib", "gpu_wait_ms"} & first_keys)

    work_ms_p90_limit = float(th["work_ms_p90"] if is_vita_log else th["pc_work_ms_p90"])

    # Skip initial startup warmup only when the run has enough frames beyond warmup + 1 window.
    eff_warmup = warmup_frames if len(rows) > (warmup_frames + window_frames) else 0
    eval_rows = [r for r in rows if int(r["frame"]) >= eff_warmup]
    if not eval_rows:
        eval_rows = rows

    # Build sliding windows of length `window_frames` (always covering the final tail window).
    n = len(eval_rows)
    eff_win = min(window_frames, n)
    step = max(1, min(window_step, eff_win))
    starts = list(range(0, max(1, n - eff_win + 1), step))
    last_start = max(0, n - eff_win)
    if starts[-1] != last_start:
        starts.append(last_start)

    fmod_steals = log_tel["fmod_steals_by_frame"]
    fmod_revives = log_tel["fmod_revives_by_frame"]
    fmod_drops = log_tel["fmod_drops_by_frame"]
    prof_by_frame = log_tel["profile_by_frame"]

    draw_col = "device_draws" if "device_draws" in eval_rows[0] else (
        "draw_mesh" if "draw_mesh" in eval_rows[0] else None
    )
    has_gpu_cost = bool(gpu_cost)
    has_disp = "disp_missed" in eval_rows[0]

    red_flag_windows: list[dict] = []
    worst_summary = {
        "device_draws_p90": 0.0,
        "device_draws_max": 0.0,
        "gpu_est_ms_p90": 0.0,
        "gpu_est_ms_max": 0.0,
        "work_ms_p90": 0.0,
        "work_ms_max": 0.0,
        "fmod_steals_per_sec": 0.0,
        "fmod_revives_per_sec": 0.0,
        "fmod_drops_window_max": 0,
        "au_out_gaps_window_max": 0,
        "disp_missed_window_max": 0,
        "overlap_collider_per_f": 0.0,
        "property_block_per_f": 0.0,
        "property_to_id_per_f": 0.0,
        "particles_ms_per_f": 0.0,
        "animators_ms_per_f": 0.0,
    }

    for s_idx in starts:
        w = eval_rows[s_idx : s_idx + eff_win]
        f_lo = int(w[0]["frame"])
        f_hi = int(w[-1]["frame"])
        frame_ids = [int(r["frame"]) for r in w]
        w_sec = max(len(w) / fps, 1e-6)

        draws_vals = [float(r.get(draw_col, 0.0)) for r in w] if draw_col else [0.0]
        draws_p90 = quantile(draws_vals, 0.90)
        draws_max = max(draws_vals)

        work_vals = [float(r.get("work_ms", 0.0)) for r in w]
        work_p90 = quantile(work_vals, 0.90)
        work_max = max(work_vals)

        au_gaps = int(sum(r.get("au_out_gaps", 0.0) for r in w))
        disp_missed = int(sum(r.get("disp_missed", 0.0) for r in w)) if has_disp else 0

        # GPU cost metrics over frames present in gpu-cost.tsv
        est_vals = [gpu_cost[f]["est_ms"] for f in frame_ids if f in gpu_cost]
        est_p90 = quantile(est_vals, 0.90) if est_vals else 0.0
        est_max = max(est_vals) if est_vals else 0.0
        est_top = ""
        if est_vals:
            worst_f = max((f for f in frame_ids if f in gpu_cost), key=lambda f: gpu_cost[f]["est_ms"])
            est_top = gpu_cost[worst_f].get("top", "")

        # Audio telemetry over [f_lo..f_hi]
        steals_cnt = sum(fmod_steals.get(f, 0) for f in range(f_lo, f_hi + 1))
        revives_cnt = sum(fmod_revives.get(f, 0) for f in range(f_lo, f_hi + 1))
        drops_cnt = sum(fmod_drops.get(f, 0) for f in range(f_lo, f_hi + 1))
        steals_per_s = steals_cnt / w_sec
        revives_per_s = revives_cnt / w_sec

        # Per-frame profile breakdowns inside this window (if any slow frames logged in window)
        ov_vals = [prof_by_frame[f]["overlap_collider_calls"] for f in frame_ids if f in prof_by_frame]
        pb_vals = [prof_by_frame[f]["property_block_calls"] for f in frame_ids if f in prof_by_frame]
        pt_vals = [prof_by_frame[f]["property_to_id_calls"] for f in frame_ids if f in prof_by_frame]
        pa_vals = [prof_by_frame[f]["particles_ms"] for f in frame_ids if f in prof_by_frame]
        an_vals = [prof_by_frame[f]["animators_ms"] for f in frame_ids if f in prof_by_frame]

        ov_max = float(max(ov_vals, default=0))
        pb_max = float(max(pb_vals, default=0))
        pt_max = float(max(pt_vals, default=0))
        pa_max = float(max(pa_vals, default=0.0))
        an_max = float(max(an_vals, default=0.0))

        # Update worst-window high-water marks
        worst_summary["device_draws_p90"] = max(worst_summary["device_draws_p90"], draws_p90)
        worst_summary["device_draws_max"] = max(worst_summary["device_draws_max"], draws_max)
        worst_summary["gpu_est_ms_p90"] = max(worst_summary["gpu_est_ms_p90"], est_p90)
        worst_summary["gpu_est_ms_max"] = max(worst_summary["gpu_est_ms_max"], est_max)
        worst_summary["work_ms_p90"] = max(worst_summary["work_ms_p90"], work_p90)
        worst_summary["work_ms_max"] = max(worst_summary["work_ms_max"], work_max)
        worst_summary["fmod_steals_per_sec"] = max(worst_summary["fmod_steals_per_sec"], steals_per_s)
        worst_summary["fmod_revives_per_sec"] = max(worst_summary["fmod_revives_per_sec"], revives_per_s)
        worst_summary["fmod_drops_window_max"] = max(worst_summary["fmod_drops_window_max"], drops_cnt)
        worst_summary["au_out_gaps_window_max"] = max(worst_summary["au_out_gaps_window_max"], au_gaps)
        worst_summary["disp_missed_window_max"] = max(worst_summary["disp_missed_window_max"], disp_missed)
        worst_summary["overlap_collider_per_f"] = max(worst_summary["overlap_collider_per_f"], ov_max)
        worst_summary["property_block_per_f"] = max(worst_summary["property_block_per_f"], pb_max)
        worst_summary["property_to_id_per_f"] = max(worst_summary["property_to_id_per_f"], pt_max)
        worst_summary["particles_ms_per_f"] = max(worst_summary["particles_ms_per_f"], pa_max)
        worst_summary["animators_ms_per_f"] = max(worst_summary["animators_ms_per_f"], an_max)

        reasons: list[str] = []
        if draw_col and draws_p90 > th["device_draws_p90"]:
            reasons.append(f"device_draws_p90={draws_p90:.0f}>{th['device_draws_p90']:.0f}")
        if draw_col and draws_max > th["device_draws_max"]:
            reasons.append(f"device_draws_max={draws_max:.0f}>{th['device_draws_max']:.0f}")
        if has_gpu_cost and est_p90 > th["gpu_est_ms_p90"]:
            reasons.append(f"gpu_est_ms_p90={est_p90:.2f}>{th['gpu_est_ms_p90']:.1f}")
        if has_gpu_cost and est_max > th["gpu_est_ms_max"]:
            reasons.append(f"gpu_est_ms_max={est_max:.2f}>{th['gpu_est_ms_max']:.1f}")
        if work_p90 > work_ms_p90_limit:
            reasons.append(f"work_ms_p90={work_p90:.2f}>{work_ms_p90_limit:.2f}")
        if is_vita_log and has_disp and disp_missed > th["vita_disp_missed_per_window"]:
            reasons.append(f"disp_missed={disp_missed}>{int(th['vita_disp_missed_per_window'])}")
        if steals_per_s > th["fmod_steals_per_sec"]:
            reasons.append(f"fmod_steals/s={steals_per_s:.1f}>{th['fmod_steals_per_sec']:.1f}")
        if revives_per_s > th["fmod_revives_per_sec"]:
            reasons.append(f"fmod_revives/s={revives_per_s:.1f}>{th['fmod_revives_per_sec']:.1f}")
        if drops_cnt > th["fmod_drops_per_window"]:
            reasons.append(f"fmod_drops={drops_cnt}>{int(th['fmod_drops_per_window'])}")
        if au_gaps > th["au_out_gaps_per_window"]:
            reasons.append(f"au_out_gaps={au_gaps}>{int(th['au_out_gaps_per_window'])}")
        if ov_max > th["overlap_collider_per_frame"]:
            reasons.append(f"OverlapCollider/f={ov_max:.0f}>{th['overlap_collider_per_frame']:.0f}")
        if pb_max > th["property_block_per_frame"]:
            reasons.append(f"PropertyBlock/f={pb_max:.0f}>{th['property_block_per_frame']:.0f}")
        if pt_max > th["property_to_id_per_frame"]:
            reasons.append(f"PropertyToID/f={pt_max:.0f}>{th['property_to_id_per_frame']:.0f}")
        if pa_max > th["particles_ms_per_frame"]:
            reasons.append(f"particles_ms/f={pa_max:.2f}>{th['particles_ms_per_frame']:.1f}")
        if an_max > th["animators_ms_per_frame"]:
            reasons.append(f"animators_ms/f={an_max:.2f}>{th['animators_ms_per_frame']:.1f}")

        if reasons:
            win_rec = {
                "frames": [f_lo, f_hi],
                "reasons": reasons,
                "device_draws_p90": round(draws_p90, 1),
                "device_draws_max": round(draws_max, 1),
                "gpu_est_ms_p90": round(est_p90, 2),
                "gpu_est_ms_max": round(est_max, 2),
                "work_ms_p90": round(work_p90, 2),
                "fmod_steals_per_sec": round(steals_per_s, 2),
                "fmod_revives_per_sec": round(revives_per_s, 2),
                "fmod_drops": drops_cnt,
                "au_out_gaps": au_gaps,
            }
            if est_top:
                win_rec["gpu_top"] = est_top
            if has_disp:
                win_rec["disp_missed"] = disp_missed
            red_flag_windows.append(win_rec)

    # Run-level hot icall/subsystem averages from profile.tsv (catches steady-state bloat too)
    total_frames = max(1, len(rows))
    prof_rates = {
        "overlap_collider_per_f": 0.0,
        "property_block_per_f": 0.0,
        "property_to_id_per_f": 0.0,
        "particles_ms_per_f": 0.0,
        "animators_ms_per_f": 0.0,
    }
    for pr in profile_rows:
        bucket = _classify_profile_counter(pr["name"])
        if bucket == "overlap_collider":
            prof_rates["overlap_collider_per_f"] += pr["calls"] / total_frames
        elif bucket == "property_block":
            prof_rates["property_block_per_f"] += pr["calls"] / total_frames
        elif bucket == "property_to_id":
            prof_rates["property_to_id_per_f"] += pr["calls"] / total_frames
        elif bucket == "particles":
            prof_rates["particles_ms_per_f"] += pr["self_ms"] / total_frames
        elif bucket == "animators":
            prof_rates["animators_ms_per_f"] += pr["self_ms"] / total_frames

    run_errors: list[str] = []
    if prof_rates["overlap_collider_per_f"] > th["overlap_collider_per_frame"]:
        run_errors.append(
            f"profile.tsv OverlapCollider/f={prof_rates['overlap_collider_per_f']:.1f}"
            f">{th['overlap_collider_per_frame']:.0f}"
        )
    if prof_rates["property_block_per_f"] > th["property_block_per_frame"]:
        run_errors.append(
            f"profile.tsv PropertyBlock/f={prof_rates['property_block_per_f']:.1f}"
            f">{th['property_block_per_frame']:.0f}"
        )
    if prof_rates["property_to_id_per_f"] > th["property_to_id_per_frame"]:
        run_errors.append(
            f"profile.tsv PropertyToID/f={prof_rates['property_to_id_per_f']:.1f}"
            f">{th['property_to_id_per_frame']:.0f}"
        )
    if prof_rates["particles_ms_per_f"] > th["particles_ms_per_frame"]:
        run_errors.append(
            f"profile.tsv particles_ms/f={prof_rates['particles_ms_per_f']:.2f}"
            f">{th['particles_ms_per_frame']:.1f}"
        )
    if prof_rates["animators_ms_per_f"] > th["animators_ms_per_frame"]:
        run_errors.append(
            f"profile.tsv animators_ms/f={prof_rates['animators_ms_per_f']:.2f}"
            f">{th['animators_ms_per_frame']:.1f}"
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

    shader_miss_count = len(log_tel["shader_compile_misses"])
    gpu_default_miss_frames = (
        sum(1 for v in gpu_cost.values() if v.get("mpx_default", 0.0) > 0.0)
        if expect_shader_cache and has_gpu_cost
        else 0
    )
    total_shader_misses = shader_miss_count + (1 if gpu_default_miss_frames > 0 else 0)
    if total_shader_misses > th["shader_compile_misses"]:
        detail = (
            log_tel["shader_compile_misses"][0]["text"]
            if shader_miss_count
            else f"{gpu_default_miss_frames} frame(s) with uncached shader-cache.bin programs (mpx_default>0)"
        )
        run_errors.append(f"shader compile/cache misses={total_shader_misses} ({detail})")

    if red_flag_windows:
        run_errors.append(
            f"{len(red_flag_windows)}/{len(starts)} rolling {eff_win}-frame window(s) exceeded thresholds "
            f"(worst f{red_flag_windows[0]['frames'][0]}-{red_flag_windows[0]['frames'][1]}: "
            f"{', '.join(red_flag_windows[0]['reasons'][:3])})"
        )

    # Whole-run averages are reported for context ONLY — verdict is always driven by rolling windows + run errors.
    whole_run = {
        "frames": len(rows),
        "eval_frames": len(eval_rows),
        "windows_evaluated": len(starts),
        "mean_work_ms": round(sum(r.get("work_ms", 0.0) for r in eval_rows) / len(eval_rows), 2),
        "mean_device_draws": round(
            (sum(r.get(draw_col, 0.0) for r in eval_rows) / len(eval_rows)) if draw_col else 0.0,
            1,
        ),
        "mean_gpu_est_ms": round(
            (sum(v["est_ms"] for v in gpu_cost.values()) / len(gpu_cost)) if gpu_cost else 0.0,
            2,
        ),
        "total_au_out_gaps": int(sum(r.get("au_out_gaps", 0.0) for r in eval_rows)),
        "total_fmod_steals": int(sum(fmod_steals.values())),
        "total_fmod_revives": int(sum(fmod_revives.values())),
        "total_fmod_drops": int(sum(fmod_drops.values())),
        "decode_cache_evictions": decode_evictions,
        "runtime_error_count": err_count,
        "shader_compile_miss_count": shader_miss_count,
    }

    return {
        "label": label or run_dir.name,
        "dir": str(base_dir),
        "mode": "vita-console" if is_vita_log else "pc-vita-emulated",
        "status": "FAIL" if run_errors else "PASS",
        "errors": run_errors,
        "whole_run": whole_run,
        "worst_window": {k: round(v, 2) if isinstance(v, float) else v for k, v in worst_summary.items()},
        "profile_tsv_rates": {k: round(v, 2) for k, v in prof_rates.items()},
        "red_flag_windows": red_flag_windows[:50],
        "red_flag_window_count": len(red_flag_windows),
        "runtime_errors": log_tel["runtime_errors"][:20],
        "shader_compile_misses": log_tel["shader_compile_misses"][:20],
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

    # Allow arbitrary route stem under tools/reference-capture/routes/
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
    """Construct clean child environment for headless PC runs (Vita-emulated or PC-default)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RADICAL_", "RUBINITE_"))}
    env.update({
        "RADICAL_WINDOW": "hidden",
        "RADICAL_AUDIO": "null",
        "RADICAL_FIXED_DT": "50",
        "RADICAL_SYSTEM_LANGUAGE": "English",
    })

    # Staged Rubinite runtime assets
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
            "RADICAL_FIXED_DISPLAY": f"{VITA_RESOLUTION[0]}x{VITA_RESOLUTION[1]}",
            "RUBINITE_LOW_PRESET": "on",
            "RADICAL_GAME_POSTFX": "vita",
            "RUBINITE_FMOD_BURST_COALESCE": "1",
            "RADICAL_PROFILE": "1",
            "RADICAL_PROFILE_SLOW_MS": "10",
            "RUBINITE_FMOD_TRACE": "1",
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
    window_step: int = 10,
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
        if shader_cache is None:
            cand = repo_root / "work" / "recovered-build" / "armv7-dn2cpp" / "shader-cache.bin"
            shader_cache = cand if cand.is_file() else None

        for rname in route_names:
            spec = resolve_route_spec(rname, repo_root=repo_root)
            frames = min(spec["frames"], max_frames) if max_frames else spec["frames"]
            rwork = out_dir / "perf_runs" / re.sub(r"[^A-Za-z0-9_.-]+", "_", rname)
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

    # Expand slightly around the worst tile to capture the tight bounding box of the contiguous bug.
    bx0, by0, bx1, by1 = best_box
    pad_x, pad_y = tile_w, tile_h
    sx0, sy0 = max(0, bx0 - pad_x), max(0, by0 - pad_y)
    sx1, sy1 = min(w, bx1 + pad_x), min(h, by1 + pad_y)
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
    """Compute discrete 2D Laplacian edge-sharpness ratio (cand / ref).

    Explicitly catches half-resolution blurred or 2x pixelated silhouettes (e.g. 480x272 CharacterMask):
    both bilinear blur and 2x nearest-neighbor upsampling lose odd-pixel high-frequency Laplacian energy.
    """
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

    # Measure energy on reference edge pixels so large flat backgrounds don't dilute the signal.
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
    """Detect contiguous unexpected opaque black-box / dark-quad deltas (e.g. EFFECT_BUMP)."""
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

    # Group pixels into coarse cells (4x4 for small images, 8x8 for full 960x544) for fast connected components.
    cell = 8 if min(h, w) >= 256 else 4
    gh = (h + cell - 1) // cell
    gw = (w + cell - 1) // cell
    padded = np.zeros((gh * cell, gw * cell), dtype=np.uint8)
    padded[:h, :w] = new_black.astype(np.uint8)
    cell_counts = padded.reshape(gh, cell, gw, cell).sum(axis=(1, 3))
    cell_thresh = max(1, int(math.ceil(0.60 * cell * cell)))
    solid_cells = cell_counts >= cell_thresh

    visited = np.zeros((gh, gw), dtype=bool)
    best_area = 0
    best_bbox: list[int] | None = None
    best_fill = 0.0

    for gy in range(gh):
        for gx in range(gw):
            if not solid_cells[gy, gx] or visited[gy, gx]:
                continue
            q = collections.deque([(gy, gx)])
            visited[gy, gx] = True
            min_y, max_y, min_x, max_x = gy, gy, gx, gx
            comp_px = 0
            while q:
                cy, cx = q.popleft()
                comp_px += int(cell_counts[cy, cx])
                if cy < min_y:
                    min_y = cy
                if cy > max_y:
                    max_y = cy
                if cx < min_x:
                    min_x = cx
                if cx > max_x:
                    max_x = cx
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < gh and 0 <= nx < gw and solid_cells[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))

            x0, y0 = min_x * cell, min_y * cell
            x1, y1 = min(w, (max_x + 1) * cell), min(h, (max_y + 1) * cell)
            # Tighten to exact pixel bounds inside the component box
            sub = new_black[y0:y1, x0:x1]
            ys, xs = np.where(sub)
            if ys.size == 0:
                continue
            tx0, ty0 = int(x0 + xs.min()), int(y0 + ys.min())
            tx1, ty1 = int(x0 + xs.max()) + 1, int(y0 + ys.max()) + 1
            exact_area = int(new_black[ty0:ty1, tx0:tx1].sum())
            box_area = max(1, (tx1 - tx0) * (ty1 - ty0))
            fill = float(exact_area) / float(box_area)
            if exact_area > best_area:
                best_area = exact_area
                best_bbox = [tx0, ty0, tx1, ty1]
                best_fill = fill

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

        # Draw bounding-box overlays onto Vita-mode panel before thumbnail resize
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


_SHOT_FRAME_RE = re.compile(r"shot-(\d+)", re.IGNORECASE)


def discover_visual_pairs(ref_dir: Path, vita_dir: Path) -> list[tuple[Path, Path, str]]:
    """Pair reference and Vita-mode PNGs by exact relative name, basename, or shot-<frame> number."""
    if not ref_dir.is_dir():
        raise ValueError(f"--ref-dir is not a directory: {ref_dir}")
    if not vita_dir.is_dir():
        raise ValueError(f"--vita-dir is not a directory: {vita_dir}")

    ref_pngs = sorted(ref_dir.rglob("*.png"))
    vita_pngs = sorted(vita_dir.rglob("*.png"))
    if not ref_pngs:
        raise ValueError(f"no .png files found under --ref-dir: {ref_dir}")
    if not vita_pngs:
        raise ValueError(f"no .png files found under --vita-dir: {vita_dir}")

    ref_by_rel = {p.relative_to(ref_dir).as_posix(): p for p in ref_pngs}
    ref_by_name = {p.name: p for p in ref_pngs}
    ref_by_shot: dict[str, Path] = {}
    for p in ref_pngs:
        m = _SHOT_FRAME_RE.search(p.name)
        if m and "rt-" not in p.name.lower():
            ref_by_shot.setdefault(m.group(1), p)

    pairs: list[tuple[Path, Path, str]] = []
    for vp in vita_pngs:
        if "rt-" in vp.name.lower():
            continue
        rel = vp.relative_to(vita_dir).as_posix()
        rp = ref_by_rel.get(rel) or ref_by_name.get(vp.name)
        if rp is None:
            m = _SHOT_FRAME_RE.search(vp.name)
            if m:
                rp = ref_by_shot.get(m.group(1))
        if rp is not None:
            pairs.append((rp, vp, Path(rel).with_suffix("").as_posix()))

    if not pairs:
        raise ValueError(
            f"0 matched PNG pairs between --ref-dir ({ref_dir}) and --vita-dir ({vita_dir})"
        )
    return pairs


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
    """Run all 4 visual diff detectors and emit a compact contact sheet for flagged frames."""
    t0 = time.perf_counter()
    pairs: list[tuple[Path, Path, str]] = []

    if explicit_pairs:
        pairs.extend(explicit_pairs)
    elif ref_dir is not None or vita_dir is not None:
        if ref_dir is None or vita_dir is None:
            raise ValueError("--ref-dir and --vita-dir must be provided together")
        pairs.extend(discover_visual_pairs(ref_dir, vita_dir))
    else:
        # Live dual-capture mode: run each selected route in PC-default and Vita-emulated modes.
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
            for rp, vp, lbl in discover_visual_pairs(ref_shots, vita_shots):
                pairs.append((rp, vp, f"{rname}/{lbl}"))

    if not pairs:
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
    return {
        "suite": "visual",
        "status": "FAIL" if flagged else "PASS",
        "elapsed_seconds": round(time.perf_counter() - t0, 3),
        "errors": errors,
        "warnings": [],
        "summary": {
            "pairs_compared": len(results),
            "flagged_count": len(flagged),
            "passed_count": len(results) - len(flagged),
            "contact_sheet": str(sheet_path) if sheet_path else None,
        },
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
        if sm["radical_935_sentinels_referenced"]:
            lines.append(
                f"- `radical#935` P0/P1 sentinels implemented: "
                f"**{sm['radical_935_sentinels_implemented']}/{sm['radical_935_sentinels_referenced']}**"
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
            lines.append(f"- Allowlisted icalls now implemented ({len(ic['stale_allowlist'])}): " +
                         ", ".join(f"`{x}`" for x in ic["stale_allowlist"][:8]))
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
            "Worst 1s `work_ms` p90 | FMOD steals/revives/drops | `au_out_gaps` | Red-flag windows |"
        )
        lines.append("|---|---|---|---:|---:|---:|---|---:|---:|")
        for r in pf["runs"]:
            ww = r["worst_window"]
            wr = r["whole_run"]
            lines.append(
                f"| `{r['label']}` | {r['mode']} | **{r['status']}** | "
                f"{ww['device_draws_p90']:.0f} / {ww['device_draws_max']:.0f} | "
                f"{ww['gpu_est_ms_p90']:.1f} / {ww['gpu_est_ms_max']:.1f} | "
                f"{ww['work_ms_p90']:.2f} | "
                f"{ww['fmod_steals_per_sec']:.1f}/s / {ww['fmod_revives_per_sec']:.1f}/s / {wr['total_fmod_drops']} | "
                f"{wr['total_au_out_gaps']} | {r['red_flag_window_count']} |"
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
            f"Flagged: **{sm['flagged_count']}** | Passed: **{sm['passed_count']}**"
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
        lines.append("")

    return "\n".join(lines)


def _parse_suites_arg(raw: str) -> list[str]:
    tokens = [s.strip().lower() for s in raw.split(",") if s.strip()]
    if not tokens:
        raise ValueError(f"--suite must name at least one suite (valid: {', '.join(VALID_SUITES)}, all)")
    if "all" in tokens:
        return list(VALID_SUITES)
    unknown = sorted(set(tokens) - set(VALID_SUITES))
    if unknown:
        raise ValueError(
            f"unknown --suite value(s): {', '.join(unknown)} (valid: {', '.join(VALID_SUITES)}, all)"
        )
    # Preserve canonical order while deduplicating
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
        # Careful with Windows drive letters like C:\... on the right side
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
        choices=("auto", "cpp", "python", "builtin"),
        default="auto",
        help="Preprocessor backend for Radical runtime/ icalls (default: auto)",
    )

    # Perf suite options
    ap.add_argument("--routes", type=str, default=None, help="Comma-separated route names or presets (quick, bosses, full)")
    ap.add_argument("--vita-log", type=Path, action="append", default=None, help="Real Vita --screen off run folder to score")
    ap.add_argument("--shader-cache", type=Path, default=None, help="Path to Vita shader-cache.bin for RADICAL_GPU_COST=1")
    ap.add_argument("--window-frames", type=int, default=50, help="Rolling window size in frames (default: 50 = 1s)")
    ap.add_argument("--window-step", type=int, default=10, help="Rolling window slide step in frames (default: 10)")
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

        # Determine what auto-discovery is actually needed (defer scripts/locate.py until needed!)
        need_live_pc_perf = ("perf" in suites) and not args.vita_log
        need_live_pc_visual = (
            ("visual" in suites) and not explicit_pairs and args.ref_dir is None and args.vita_dir is None
        )
        need_game = ("static" in suites) or need_live_pc_perf or need_live_pc_visual
        need_radical = ("static" in suites) or ("icalls" in suites) or need_live_pc_perf or need_live_pc_visual

        loc = None
        game_dir = args.game.resolve() if args.game is not None else None
        radical_root = args.radical.resolve() if args.radical is not None else None

        if (need_game and game_dir is None) or (need_radical and radical_root is None):
            loc = _import_locate()
            if need_game and game_dir is None:
                game_dir = Path(loc.default_game()).resolve()
            if need_radical and radical_root is None:
                radical_root = Path(loc.LOCATOR.radical_root()).resolve()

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
