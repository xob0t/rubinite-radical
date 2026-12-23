"""Automated Whole-Game Boss & Heavy-Room PS Vita Stress Sweeper for Rubinite on Radical.

Runs ALL shipped Rubinite boss arenas (with Phase 1 + Phase 2+ phase-complete configs,
including extended GhostLevel Phase 1 `70:5` so Bow Puppet always fires) and key heavy
non-boss rooms/hubs either:
  - headlessly on PC in full Vita-emulated mode (`--mode pc`), OR
  - unattended on a real PS Vita (`--mode vita --host <explicit-host>`) with `--screen off`
    and `--deploy none` under Radical's per-console lock (`lock.py run vita-device` with
    `device.wrapper_env(host)`), NEVER touching real saves and ALWAYS resting the console
    display off on exit/error, OR
  - offline scoring of an existing sweep directory (`--mode score --out-dir <dir>`).

Produces ONE ranked Markdown + JSON bottleneck scoreboard (`whole_game_sweep.{md,json}`)
sorted worst-to-best across every `< 55 FPS` 1-second rolling window, audio gap/storm,
`> 33 ms` spike, low-CDRAM / texture-spill spot, draw/buffer-write peak, and runtime error.

Usage:
    python -I tools/vita_whole_game_sweep.py --mode pc --tier quick --out-dir work/whole-game-sweep/pc
    python -I tools/vita_whole_game_sweep.py --mode vita --host <console-host> --tier bosses --out-dir work/whole-game-sweep/vita
    python -I tools/vita_whole_game_sweep.py --mode vita --host <console-host> --resume work/whole-game-sweep/vita
    python -I tools/vita_whole_game_sweep.py --mode score --out-dir work/whole-game-sweep/vita
    python -I tools/vita_whole_game_sweep.py --validate-manifest
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import bench_phases as bp  # noqa: E402
import preflight_sweep as ps  # noqa: E402

VALID_MODES = ("pc", "vita", "score")
VALID_TIERS = ("quick", "bosses", "all")
VALID_DEPLOY_MODES = ("none", "auto", "full")

VBLANK_MS = 1000.0 / 59.94
SPIKE_33_MS = 33.0
SPIKE_50_MS = 50.0
SUB_FPS_THRESHOLD = 55.0
DEFAULT_LOW_CDRAM_MIB = 16.0
DEFAULT_PHASE_SECONDS = 30.0
DEFAULT_TRANSITION_SECONDS = 5.0
DEFAULT_DEATH_SECONDS = 30.0
GHOST_EXTENDED_P1_PHASES = "70:5"

# Non-playable or alias scene names documented against shipped BuildSettings (Steam build 27284952).
EXCLUDED_SCENES: dict[str, str] = {
    "Witch2Level": (
        "Unused/unloaded scene in shipped data: no LevelData or script loads it, and warping in "
        "throws NullReferenceException in LevelManager.Awake (docs/fights.md). Challenge Area's "
        "'Witch2' point loads WitchLevel."
    ),
    "DemoEnd": "Demo-only scene, excluded from full-game sweep.",
    "MartyrLevel": "Shipped as CultLevel (PriestCore + ApostleCore).",
    "PriestLevel": "Shipped as CultLevel (PriestCore + ApostleCore).",
    "KingLevel": "KingCore fights alongside QueenCore inside QueenLevel.",
}


@dataclasses.dataclass(frozen=True)
class SceneSpec:
    """One scene entry in the whole-game stress sweep manifest."""

    scene: str
    category: str  # "boss" | "heavy_room"
    driver: str  # "bench_phases" | "bench_walk" | "quality_warp"
    tiers: tuple[str, ...]
    frames: int
    vita_seconds: int
    bench_phases: str | None = None
    death_seconds: int = 30
    scoreboard_frames: int = 600
    pad_script: str | None = None
    extra_env: tuple[tuple[str, str], ...] = ()
    notes: str = ""


# Complete manifest of all 14 shipped boss arenas + 9 key heavy rooms/hubs (23 scenes total).
# Every scene name matches Rubinite's shipped globalgamemanagers BuildSettings verbatim.
SCENE_MANIFEST: tuple[SceneSpec, ...] = (
    # ---- All 14 shipped boss arenas (phase-complete RubFightBench) ----
    SceneSpec(
        scene="GhostLevel",
        category="boss",
        driver="bench_phases",
        tiers=("quick", "bosses", "all"),
        frames=26000,
        vita_seconds=660,
        bench_phases=GHOST_EXTENDED_P1_PHASES,
        death_seconds=30,
        pad_script="tools/reference-capture/routes/bench/GhostLevel.txt",
        notes="GhostCore + GhostPuppetCore; extended P1 (70:5) ensures Bow Puppet + firewalls always trigger before P2 Final",
    ),
    SceneSpec(
        scene="WitchLevel",
        category="boss",
        driver="bench_phases",
        tiers=("quick", "bosses", "all"),
        frames=28000,
        vita_seconds=720,
        bench_phases="30:5",
        death_seconds=30,
        notes="WitchCore 2nd run: 4 phases (First, Second/Fire, Final, Final<200)",
    ),
    SceneSpec(
        scene="PlagueRootLevel",
        category="boss",
        driver="bench_phases",
        tiers=("quick", "bosses", "all"),
        frames=24000,
        vita_seconds=600,
        bench_phases="30:5",
        death_seconds=30,
        pad_script="tools/reference-capture/routes/bench/PlagueRootLevel.txt",
        notes="PlagueRootCore: 5 worms across stages 3 -> 2 -> 1 (CPU/physics heavy)",
    ),
    SceneSpec(
        scene="EyesTreeLevel",
        category="boss",
        driver="bench_phases",
        tiers=("quick", "bosses", "all"),
        frames=22000,
        vita_seconds=540,
        bench_phases="30:5",
        death_seconds=30,
        notes="EyesTreeCore + EyesTreeKernalCore: 3 phases (First, LazerTime, Final)",
    ),
    SceneSpec(
        scene="GuardianLevel2",
        category="boss",
        driver="bench_phases",
        tiers=("quick", "bosses", "all"),
        frames=22000,
        vita_seconds=540,
        bench_phases="30:5",
        death_seconds=30,
        notes="GuardianCore 2nd encounter: 3 phases (StageOne, StageTwo, StageTwo<150)",
    ),
    SceneSpec(
        scene="BeastLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=18000,
        vita_seconds=420,
        bench_phases="30:5",
        death_seconds=30,
        notes="BeastCore: StageOne + StageTwo (angry)",
    ),
    SceneSpec(
        scene="GuardianLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=18000,
        vita_seconds=420,
        bench_phases="30:5",
        death_seconds=30,
        notes="GuardianCore 1st encounter: StageOne + StageTwo",
    ),
    SceneSpec(
        scene="PlagueLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=18000,
        vita_seconds=420,
        bench_phases="30:5",
        death_seconds=30,
        notes="PlagueBirdCore (Gravekeeper + shadows): single phase run 2x (60s)",
    ),
    SceneSpec(
        scene="MasterLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=20000,
        vita_seconds=480,
        bench_phases="30:5",
        death_seconds=30,
        pad_script="tools/reference-capture/routes/bench/MasterLevel.txt",
        notes="MasterCore: First + Final (mask out, historically tight CDRAM)",
    ),
    SceneSpec(
        scene="NestlingLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=18000,
        vita_seconds=420,
        bench_phases="30:5",
        death_seconds=30,
        notes="NestlingCore + 12 ShellCore + HDR candle flames: First + Final",
    ),
    SceneSpec(
        scene="CultLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=22000,
        vita_seconds=540,
        bench_phases="30:5",
        death_seconds=30,
        notes="PriestCore + ApostleCore (built-in RubFightBench walk-in + WindSwirls evasion)",
    ),
    SceneSpec(
        scene="QueenLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=20000,
        vita_seconds=480,
        bench_phases="30:5",
        death_seconds=30,
        pad_script="tools/reference-capture/routes/bench/QueenLevel.txt",
        notes="QueenCore + KingCore + 2 KingArmCore (shared HP bar)",
    ),
    SceneSpec(
        scene="Witch_FirstRunLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=18000,
        vita_seconds=420,
        bench_phases="30:5",
        death_seconds=30,
        notes="WitchCore 1st run: First + Second",
    ),
    SceneSpec(
        scene="DarkRubyLevel",
        category="boss",
        driver="bench_phases",
        tiers=("bosses", "all"),
        frames=20000,
        vita_seconds=480,
        bench_phases="30:5",
        death_seconds=30,
        notes="DarkRubyCore: 1-HP duel expanded to 300 bench HP (built-in walk-in, GPU heavy)",
    ),
    # ---- Key heavy non-boss rooms & hubs ----
    SceneSpec(
        scene="NamelessChurch",
        category="heavy_room",
        driver="bench_walk",
        tiers=("quick", "all"),
        frames=3000,
        vita_seconds=240,
        extra_env=(
            ("RADICAL_GAME_BENCH_AB", "none:20:1"),
            ("RADICAL_GAME_BENCH_WARMUP", "3"),
            ("RADICAL_GAME_BENCH_SLASH", "0.8"),
        ),
        notes="Main hub (47.5k objects after cuts) with walking + slashing + room reverb audio",
    ),
    SceneSpec(
        scene="TutorialSpecialAttackLevel",
        category="heavy_room",
        driver="quality_warp",
        tiers=("quick", "all"),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Full-screen WaterShader + campfire Fire + ShadowBlurMaster + AllIn1 GPU stress room",
    ),
    SceneSpec(
        scene="WhiteRoom",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Heavy visual/story room (VitaQuality warp + traversal)",
    ),
    SceneSpec(
        scene="ChallengeArea",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Boss-rush hub with 13 challenge portals",
    ),
    SceneSpec(
        scene="MirrorRoom",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Mirror reflection room (33.3k objects after cuts)",
    ),
    SceneSpec(
        scene="Garden",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Dense foliage/GrassFX shader room (22.9k objects after cuts)",
    ),
    SceneSpec(
        scene="TutorialLevel",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Tutorial arena with DimonCore dummy (scoreboard traversal)",
    ),
    SceneSpec(
        scene="Map",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2600,
        vita_seconds=240,
        scoreboard_frames=600,
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="World map traversal",
    ),
    SceneSpec(
        scene="TitleMenu",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=1600,
        vita_seconds=240,
        scoreboard_frames=450,
        pad_script=None,
        notes="Startup + TitleMenu shader & load baseline",
    ),
)

MANIFEST_BY_NAME: dict[str, SceneSpec] = {s.scene: s for s in SCENE_MANIFEST}

_BUFFER_WRITES_RE = re.compile(r"buffer writes\s+([0-9.]+)\s*\(")
_PEAK_GXM_RE = re.compile(
    r"peak CDRAM\s+([0-9.]+)\s+MiB,\s+peak LPDDR\s+([0-9.]+)\s+MiB"
    r"(?:\s*\(peak LPDDR tex spill\s+([0-9.]+)\s+MiB\))?"
)
_LPDDR_SPILL_LINE_RE = re.compile(r"\bLPDDR spill:", re.IGNORECASE)
_KERNEL_CDRAM_LOG_RE = re.compile(r"kernel free:\s+user\s+([0-9.]+)\s+MiB,\s+CDRAM\s+([0-9.]+)\s+MiB")
_RESULT_EXIT_RE = re.compile(r"RESULT\s+exit\s+(-?\d+)")
_SCOREBOARD_END_RE = re.compile(
    r"RUB_SCOREBOARD_END\s+scene=(\S+)\s+start_frame=(\d+)\s+end_frame=(\d+)\s+"
    r"frames=(\d+)\s+dt=([0-9.]+)s\s+avg_ms=([0-9.]+)\s+fps=([0-9.]+)"
)
_NONPHASE_SEG_RE = re.compile(r"RUB_PERF_SEG\s+(.*)")
_STALE_TELEMETRY_FILES = (
    "frames.tsv",
    "radical.log",
    "gpu-cost.tsv",
    "profile-window.tsv",
    "profile.tsv",
    "icall-report.txt",
)


def _load_module(name: str, path: Path):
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


def resolve_radical_root(explicit: Path | None = None) -> Path | None:
    """Resolve Radical checkout root from explicit arg, env, or scripts/locate.py."""
    if explicit is not None:
        return explicit.resolve()
    for env_key in ("RADICAL_ROOT", "RADICAL"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val).resolve()
            if p.is_dir():
                return p
    try:
        loc = _import_locate()
        p = Path(loc.radical(exe=False)).resolve()
        if p.is_dir():
            return p
    except Exception:
        pass
    for parent in REPO.parents:
        for cand in (parent / "radical", parent / "projects" / "radical"):
            if (cand / "tools" / "frames.py").is_file():
                return cand.resolve()
    return None


def _load_frames_module(radical_root: Path | None = None):
    """Load Radical's tools/frames.py if available, else return a compatible fallback."""
    root = resolve_radical_root(radical_root)
    if root is not None:
        fp = root / "tools" / "frames.py"
        if fp.is_file():
            return _load_module("radical_frames_sweep", fp)

    class _FallbackFrames:
        @staticmethod
        def stutter(sel):
            if not sel:
                return None
            col = "frame_ms" if "frame_ms" in sel[0] else "work_ms"
            intervals = [float(r[col]) for r in sel]
            slow = sorted(intervals, reverse=True)[: max(1, len(intervals) // 100)]
            seconds = sum(intervals) / 1000.0
            disp = "disp_missed" in sel[0]
            if disp:
                dropped = sum(float(r["disp_missed"]) for r in sel)
                vblanks = sum(float(r.get("disp_vblanks", 0.0)) for r in sel)
                if vblanks > 0:
                    seconds = vblanks * VBLANK_MS / 1000.0
                shown_max = max((float(r.get("disp_max_ms", 0.0)) for r in sel), default=0.0)
            else:
                dropped = sum(max(0, round(v / VBLANK_MS) - 1) for v in intervals)
                shown_max = None
            mean_slow = sum(slow) / len(slow)
            return {
                "interval_col": col,
                "frame_p50": ps.quantile(intervals, 0.5),
                "frame_p99": ps.quantile(intervals, 0.99),
                "frame_max": max(intervals),
                "low1_fps": 1000.0 / mean_slow if mean_slow > 0 else 0.0,
                "over_33": sum(1 for v in intervals if v > 2.0 * VBLANK_MS),
                "over_50": sum(1 for v in intervals if v > 50.0),
                "dropped_source": "display" if disp else "estimated",
                "dropped": dropped,
                "dropped_per_min": dropped / (seconds / 60.0) if seconds > 0 else 0.0,
                "shown_max_ms": shown_max,
                "seconds": seconds,
            }

    return _FallbackFrames()


# ====================================================================================================
# Manifest Selection & Validation
# ====================================================================================================


def select_scenes(
    tier: str = "all",
    scenes_csv: str | None = None,
    manifest: tuple[SceneSpec, ...] = SCENE_MANIFEST,
) -> list[SceneSpec]:
    """Select scenes by explicit --scenes CSV or --tier (fail-closed on unknown names/tiers)."""
    by_name = {s.scene: s for s in manifest}
    if scenes_csv is not None:
        raw_items = [x.strip() for x in scenes_csv.split(",") if x.strip()]
        if not raw_items:
            raise ValueError("--scenes must name at least one scene")
        unknown = [x for x in raw_items if x not in by_name]
        if unknown:
            hints = [
                f"{u} ({EXCLUDED_SCENES[u]})" if u in EXCLUDED_SCENES else u
                for u in unknown
            ]
            raise ValueError(
                f"unknown scene(s) in --scenes: {', '.join(hints)} "
                f"(valid manifest scenes: {', '.join(by_name.keys())})"
            )
        deduped: list[SceneSpec] = []
        seen: set[str] = set()
        for name in raw_items:
            if name not in seen:
                seen.add(name)
                deduped.append(by_name[name])
        return deduped

    if tier not in VALID_TIERS:
        raise ValueError(f"invalid --tier {tier!r} (valid: {', '.join(VALID_TIERS)})")
    return [s for s in manifest if tier in s.tiers]


def validate_manifest_against_game(
    game_dir: Path,
    manifest: tuple[SceneSpec, ...] = SCENE_MANIFEST,
    repo_root: Path = REPO,
) -> dict[str, Any]:
    """Verify every manifest scene exists in shipped globalgamemanagers and pad scripts exist."""
    data = bp.data_dir(str(game_dir))
    shipped = bp.scene_names(data)
    shipped_set = set(shipped)
    missing_scenes = [s.scene for s in manifest if s.scene not in shipped_set]
    missing_pads = [
        {"scene": s.scene, "pad_script": s.pad_script}
        for s in manifest
        if s.pad_script and not (repo_root / s.pad_script).is_file()
    ]
    return {
        "valid": not missing_scenes and not missing_pads,
        "manifest_count": len(manifest),
        "shipped_scene_count": len(shipped),
        "shipped_scenes": shipped,
        "missing_scenes": missing_scenes,
        "missing_pad_scripts": missing_pads,
    }


# ====================================================================================================
# Driver Environment & Command Construction (PC Vita-Emulated + Real PS Vita)
# ====================================================================================================


def scene_driver_env(
    spec: SceneSpec,
    *,
    phase_seconds_override: float | None = None,
    transition_seconds: float = DEFAULT_TRANSITION_SECONDS,
    death_seconds_override: int | None = None,
) -> dict[str, str]:
    """Return the scene-specific Radical/Rubinite test-harness env vars for a SceneSpec."""
    env: dict[str, str] = {}
    if spec.driver == "bench_phases":
        if phase_seconds_override is not None:
            phases_val = f"{phase_seconds_override:g}:{transition_seconds:g}"
        else:
            phases_val = spec.bench_phases or f"{DEFAULT_PHASE_SECONDS:g}:{transition_seconds:g}"
        death_val = spec.death_seconds if death_seconds_override is None else death_seconds_override
        env["RADICAL_GAME_BENCH_SCENE"] = spec.scene
        env["RADICAL_GAME_BENCH_PHASES"] = phases_val
        env["RADICAL_GAME_BENCH_DEATH"] = str(death_val)
        env["RADICAL_GAME_BENCH_KIT"] = "full"
        env["RADICAL_GAME_BENCH_ATTACKS"] = "cover"
        env["RADICAL_GAME_BENCH_QUIT"] = "1"
    elif spec.driver == "bench_walk":
        env["RADICAL_GAME_BENCH_SCENE"] = spec.scene
        env["RADICAL_GAME_BENCH_QUIT"] = "1"
    elif spec.driver == "quality_warp":
        env["RADICAL_GAME_QUALITY_BENCH"] = "1"
        env["RADICAL_GAME_WARP_SCENE"] = spec.scene
        env["RADICAL_GAME_WARP_QUIT_AFTER"] = str(spec.scoreboard_frames)
    else:
        raise ValueError(f"unsupported driver {spec.driver!r} for scene {spec.scene}")

    for k, v in spec.extra_env:
        env[k] = v
    return env


def build_pc_scene_env(
    spec: SceneSpec,
    repo_root: Path,
    work_dir: Path,
    *,
    shader_cache: Path | None = None,
    phase_seconds_override: float | None = None,
    transition_seconds: float = DEFAULT_TRANSITION_SECONDS,
    death_seconds_override: int | None = None,
) -> tuple[dict[str, str], bool]:
    """Build headless PC Vita-emulated environment reusing preflight_sweep.build_vita_emulated_env."""
    pad_path = (repo_root / spec.pad_script) if spec.pad_script else None
    if pad_path is not None and not pad_path.is_file():
        raise ValueError(f"missing pad script for {spec.scene}: {pad_path}")

    route_spec: dict[str, Any] = {
        "name": f"sweep:{spec.scene}",
        "kind": "bench" if spec.driver == "bench_phases" else "route",
        "scene": spec.scene,
        "pad_script": pad_path if spec.driver == "bench_phases" else None,
        "input_path": None,
        "calls_path": None,
        "frames": spec.frames,
    }
    driver_env = scene_driver_env(
        spec,
        phase_seconds_override=phase_seconds_override,
        transition_seconds=transition_seconds,
        death_seconds_override=death_seconds_override,
    )
    env, gpu_cost_on = ps.build_vita_emulated_env(
        repo_root,
        route_spec,
        shader_cache=shader_cache,
        vita_emulated=True,
        bench_phases=driver_env.get("RADICAL_GAME_BENCH_PHASES", "30:5"),
        work_dir=work_dir,
    )

    # Clear bench keys before layering non-phase driver env cleanly.
    for key in (
        "RADICAL_GAME_BENCH_SCENE",
        "RADICAL_GAME_BENCH_PHASES",
        "RADICAL_GAME_BENCH_DEATH",
        "RADICAL_GAME_BENCH_KIT",
        "RADICAL_GAME_BENCH_ATTACKS",
        "RADICAL_GAME_BENCH_QUIT",
        "RADICAL_GAME_BENCH_AB",
        "RADICAL_GAME_BENCH_WARMUP",
        "RADICAL_GAME_BENCH_SLASH",
        "RADICAL_GAME_QUALITY_BENCH",
        "RADICAL_GAME_WARP_SCENE",
        "RADICAL_GAME_WARP_QUIT_AFTER",
    ):
        env.pop(key, None)

    env.update(driver_env)
    # Always enforce headless silent PC rules (AGENTS.md).
    env["RADICAL_WINDOW"] = "hidden"
    env["RADICAL_AUDIO"] = "null"
    env["RADICAL_FIXED_DT"] = "50"

    if pad_path is not None and spec.driver != "bench_phases":
        script = work_dir / "bench-input.txt"
        work_dir.mkdir(parents=True, exist_ok=True)
        script.write_text(
            'frame -1 connect joystick1 "PS Vita"\n' + pad_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        env["RADICAL_INPUT_SCRIPT"] = str(script)

    return env, gpu_cost_on


def build_vita_lock_command(
    spec: SceneSpec,
    host: str,
    vpk: Path,
    scene_out: Path,
    radical_root: Path,
    repo_root: Path,
    *,
    deploy: str = "none",
    lock_wait: int = 1800,
    holder: str = "whole-game-sweep",
    phase_seconds_override: float | None = None,
    transition_seconds: float = DEFAULT_TRANSITION_SECONDS,
    death_seconds_override: int | None = None,
    max_frames: int | None = None,
    extra_env: list[str] | None = None,
) -> list[str]:
    """Build lock.py + run.py command for a single real PS Vita scene run (--screen off, sandboxed saves)."""
    clean_host = (host or "").strip()
    if not clean_host:
        raise ValueError("--host is required in --mode vita (no default host is permitted)")
    if deploy not in VALID_DEPLOY_MODES:
        raise ValueError(f"invalid --deploy {deploy!r} (valid: {', '.join(VALID_DEPLOY_MODES)})")

    lock_py = radical_root / "tools" / "vita-console" / "lock.py"
    run_py = radical_root / "tools" / "vita-console" / "run.py"
    frames = min(spec.frames, max_frames) if max_frames else spec.frames
    if frames <= 0:
        raise ValueError(f"--frames must be positive, got {frames}")

    driver_env = scene_driver_env(
        spec,
        phase_seconds_override=phase_seconds_override,
        transition_seconds=transition_seconds,
        death_seconds_override=death_seconds_override,
    )
    run_envs: list[str] = [
        "RADICAL_FIXED_DT=50",
        "RUBINITE_FMOD_TRACE=1",
    ]
    for k, v in driver_env.items():
        run_envs.append(f"{k}={v}")
    for item in extra_env or []:
        if "=" not in item:
            raise ValueError(f"invalid --env value {item!r}: expected NAME=VALUE")
        k, v = item.split("=", 1)
        if k.strip() == "RADICAL_VITA_SCREEN" and v.strip().lower() != "off":
            raise ValueError("refusing RADICAL_VITA_SCREEN override in --mode vita (sweep enforces --screen off)")
        run_envs.append(item)

    cmd: list[str] = [
        sys.executable,
        "-I",
        str(lock_py),
        "run",
        "vita-device",
        f"{holder}: {spec.scene}",
        "--wait",
        str(lock_wait),
        "--",
        sys.executable,
        "-I",
        str(run_py),
        "--host",
        clean_host,
        "game",
        "--vpk",
        str(vpk),
        "--out",
        str(scene_out),
        "--deploy",
        deploy,
        "--screen",
        "off",
        "--clear-saves",
        "--frames",
        str(frames),
        "--seconds",
        str(spec.vita_seconds),
    ]
    if spec.pad_script:
        pad_path = repo_root / spec.pad_script
        if not pad_path.is_file():
            raise ValueError(f"missing pad script for {spec.scene}: {pad_path}")
        cmd.extend(["--input", str(pad_path)])
    for kv in run_envs:
        cmd.extend(["--env", kv])
    return cmd


def _load_vita_device_module(radical_root: Path):
    device_py = radical_root / "tools" / "vita-console" / "device.py"
    if not device_py.is_file():
        raise ValueError(f"missing Radical console device helper: {device_py}")
    return _load_module("radical_vita_device", device_py)


def rest_vita_console(
    host: str,
    radical_root: Path,
    *,
    lock_wait: int = 120,
    holder: str = "whole-game-sweep",
    device_mod: Any = None,
) -> int:
    """Best-effort rest (`nosleep on; screen off`) under the host's own lock on exit/error."""
    clean_host = (host or "").strip()
    if not clean_host:
        return 2
    dev = device_mod if device_mod is not None else _load_vita_device_module(radical_root)
    lock_py = radical_root / "tools" / "vita-console" / "lock.py"
    device_py = radical_root / "tools" / "vita-console" / "device.py"
    rest_code = (
        "import importlib.util, sys; "
        "spec = importlib.util.spec_from_file_location('device', sys.argv[1]); "
        "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
        "c = mod.Console(sys.argv[2], screen='off'); c.rest(); c.close()"
    )
    cmd = [
        sys.executable,
        "-I",
        str(lock_py),
        "run",
        "vita-device",
        f"{holder}: rest screen off",
        "--wait",
        str(lock_wait),
        "--",
        sys.executable,
        "-I",
        "-c",
        rest_code,
        str(device_py),
        clean_host,
    ]
    env = dev.wrapper_env(clean_host)
    creationflags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    proc = subprocess.run(cmd, env=env, creationflags=creationflags, timeout=max(30, lock_wait + 30))
    return int(proc.returncode)


# ====================================================================================================
# Run Discovery & Resume Support
# ====================================================================================================


def locate_scene_run_dir(scene_dir: Path) -> Path | None:
    """Locate the telemetry directory containing frames.tsv and radical.log for a scene."""
    if not scene_dir.is_dir():
        return None
    for cand in (scene_dir, scene_dir / "run"):
        if (cand / "frames.tsv").is_file() and (cand / "radical.log").is_file():
            return cand
    # Vita run.py writes timestamped <YYYYMMDD-HHMMSS-console> subdirs; pick newest valid one.
    sub_cands: list[Path] = []
    for log_path in scene_dir.rglob("radical.log"):
        parent = log_path.parent
        if (parent / "frames.tsv").is_file():
            sub_cands.append(parent)
    if not sub_cands:
        return None
    sub_cands.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return sub_cands[0]


def is_scene_run_complete(scene_dir: Path) -> Path | None:
    """Return completed run directory if scene_dir already has a finished run for --resume, else None."""
    run_dir = locate_scene_run_dir(scene_dir)
    if run_dir is None:
        return None
    frames_path = run_dir / "frames.tsv"
    log_path = run_dir / "radical.log"
    if frames_path.stat().st_size == 0 or log_path.stat().st_size == 0:
        return None
    text = log_path.read_text(encoding="utf-8", errors="replace")
    m_res = _RESULT_EXIT_RE.findall(text)
    if m_res:
        if m_res[-1] != "0":
            return None
        return run_dir
    if any(tok in text for tok in ("RUB_PERF_PHASES", "RUB_PERF_SEG", "RUB_SCOREBOARD_END")):
        return run_dir
    return None


def _clean_stale_scene_files(scene_dir: Path) -> None:
    for base in (scene_dir, scene_dir / "run"):
        for fname in _STALE_TELEMETRY_FILES:
            fp = base / fname
            if fp.is_file():
                fp.unlink()


# ====================================================================================================
# Telemetry Extraction & Unified Bottleneck Scoring
# ====================================================================================================


def _merge_frame_episodes(
    windows: list[dict[str, Any]],
    *,
    min_key: str,
) -> list[dict[str, Any]]:
    """Merge overlapping stride-1 flagged windows into concise contiguous episodes."""
    if not windows:
        return []
    episodes: list[dict[str, Any]] = []
    cur = {
        "start_frame": windows[0]["start_frame"],
        "end_frame": windows[0]["end_frame"],
        "window_count": 1,
        "worst_fps": windows[0]["fps"],
        "duration_s": windows[0]["duration_s"],
        "worst_own_work_p90_ms": windows[0]["own_work_p90_ms"],
        "worst_gpu_wait_p90_ms": windows[0]["gpu_wait_p90_ms"],
    }
    for w in windows[1:]:
        if w["start_frame"] <= cur["end_frame"] + 1:
            cur["end_frame"] = max(cur["end_frame"], w["end_frame"])
            cur["window_count"] += 1
            cur["worst_fps"] = min(cur["worst_fps"], w[min_key])
            cur["duration_s"] = round(cur["duration_s"] + max(0.0, w["duration_s"] / max(1, w["frames"])), 3)
            cur["worst_own_work_p90_ms"] = max(cur["worst_own_work_p90_ms"], w["own_work_p90_ms"])
            if w["gpu_wait_p90_ms"] is not None:
                cur["worst_gpu_wait_p90_ms"] = (
                    w["gpu_wait_p90_ms"]
                    if cur["worst_gpu_wait_p90_ms"] is None
                    else max(cur["worst_gpu_wait_p90_ms"], w["gpu_wait_p90_ms"])
                )
        else:
            episodes.append(cur)
            cur = {
                "start_frame": w["start_frame"],
                "end_frame": w["end_frame"],
                "window_count": 1,
                "worst_fps": w[min_key],
                "duration_s": w["duration_s"],
                "worst_own_work_p90_ms": w["own_work_p90_ms"],
                "worst_gpu_wait_p90_ms": w["gpu_wait_p90_ms"],
            }
    episodes.append(cur)
    episodes.sort(key=lambda e: (e["worst_fps"], -e["window_count"], e["start_frame"]))
    return episodes


def _parse_extra_log_metrics(log_text: str) -> dict[str, Any]:
    """Parse buffer_writes, peak CDRAM/LPDDR/tex_spill, kernel CDRAM free, and scoreboard lines from radical.log."""
    buf_writes_vals = [float(m.group(1)) for m in _BUFFER_WRITES_RE.finditer(log_text)]
    peak_cdram_log: float | None = None
    peak_lpddr_log: float | None = None
    tex_spill_mib = 0.0
    for m in _PEAK_GXM_RE.finditer(log_text):
        c = float(m.group(1))
        lp = float(m.group(2))
        sp = float(m.group(3)) if m.group(3) is not None else 0.0
        peak_cdram_log = c if peak_cdram_log is None else max(peak_cdram_log, c)
        peak_lpddr_log = lp if peak_lpddr_log is None else max(peak_lpddr_log, lp)
        tex_spill_mib = max(tex_spill_mib, sp)

    spill_events = len(_LPDDR_SPILL_LINE_RE.findall(log_text))
    kernel_cdram_log_vals = [float(m.group(2)) for m in _KERNEL_CDRAM_LOG_RE.finditer(log_text)]
    kernel_user_log_vals = [float(m.group(1)) for m in _KERNEL_CDRAM_LOG_RE.finditer(log_text)]

    scoreboard_window: dict[str, Any] | None = None
    m_sb = _SCOREBOARD_END_RE.search(log_text)
    if m_sb:
        scoreboard_window = {
            "scene": m_sb.group(1),
            "lo": int(m_sb.group(2)),
            "hi": int(m_sb.group(3)),
            "frames": int(m_sb.group(4)),
            "dt_s": float(m_sb.group(5)),
            "avg_ms": float(m_sb.group(6)),
            "fps": float(m_sb.group(7)),
        }

    nonphase_segs: list[dict[str, Any]] = []
    for line in log_text.splitlines():
        m = _NONPHASE_SEG_RE.search(line)
        if not m or "cut=phases" in m.group(1):
            continue
        kv = dict(t.split("=", 1) for t in m.group(1).split() if "=" in t)
        if "frames" in kv and "-" in kv["frames"]:
            lo, hi = (int(x) for x in kv["frames"].split("-", 1))
            kv["lo"], kv["hi"] = lo, hi
            nonphase_segs.append(kv)

    return {
        "buffer_writes_log_max": max(buf_writes_vals) if buf_writes_vals else None,
        "peak_cdram_log_mib": peak_cdram_log,
        "peak_lpddr_log_mib": peak_lpddr_log,
        "tex_spill_mib": round(tex_spill_mib, 3),
        "tex_spill_events": spill_events,
        "min_kernel_cdram_log_mib": min(kernel_cdram_log_vals) if kernel_cdram_log_vals else None,
        "min_kernel_user_log_mib": min(kernel_user_log_vals) if kernel_user_log_vals else None,
        "scoreboard_window": scoreboard_window,
        "nonphase_segs": nonphase_segs,
    }


def _compute_severity_score(metrics: dict[str, Any]) -> tuple[float, str]:
    """Compute a transparent, deterministic worst-to-best bottleneck score (higher = worse)."""
    if metrics.get("execution_failed"):
        return 1000.0, "CRITICAL"

    score = 0.0
    worst_1s_fps = metrics.get("worst_1s_fps")
    if worst_1s_fps is not None:
        score += max(0.0, 60.0 - worst_1s_fps) * 3.0
        if worst_1s_fps < SUB_FPS_THRESHOLD:
            score += 30.0

    worst_phase_fps = metrics.get("worst_phase_fps")
    if worst_phase_fps is not None:
        score += max(0.0, 60.0 - worst_phase_fps) * 2.5

    own_work_p90 = metrics.get("own_work_p90_ms") or 0.0
    score += max(0.0, own_work_p90 - 14.0) * 2.0

    gpu_est_p90 = metrics.get("gpu_est_ms_p90")
    if gpu_est_p90 is not None:
        score += max(0.0, gpu_est_p90 - 14.0) * 1.5

    gpu_wait_p90 = metrics.get("gpu_wait_p90_ms")
    if gpu_wait_p90 is not None and worst_1s_fps is not None and worst_1s_fps < 58.0:
        score += max(0.0, gpu_wait_p90 - 8.0) * 1.5

    spikes_33 = int(metrics.get("spikes_over_33ms_count") or 0)
    score += min(40.0, spikes_33 * 1.0)

    au_gaps = int(metrics.get("au_out_gaps_total") or 0)
    au_delay = float(metrics.get("au_start_delay_ms_max") or 0.0)
    decode_evicts = int(metrics.get("decode_cache_evictions") or 0)
    fmod_steals = float(metrics.get("fmod_steals_per_sec") or 0.0)
    fmod_drops = int(metrics.get("fmod_drops_total") or 0)
    score += au_gaps * 25.0
    score += max(0.0, au_delay - 50.0) * 0.2
    score += decode_evicts * 15.0
    score += max(0.0, fmod_steals - 5.0) * 5.0
    score += fmod_drops * 20.0

    min_cdram = metrics.get("min_kernel_cdram_free_mib")
    low_cdram_limit = float(metrics.get("low_cdram_threshold_mib") or DEFAULT_LOW_CDRAM_MIB)
    if min_cdram is not None and min_cdram < low_cdram_limit:
        score += (low_cdram_limit - min_cdram) * 4.0

    tex_spill_mib = float(metrics.get("tex_spill_mib") or 0.0)
    tex_spill_events = int(metrics.get("tex_spill_events") or 0)
    score += tex_spill_mib * 20.0 + tex_spill_events * 5.0

    draws_p90 = float(metrics.get("device_draws_p90") or 0.0)
    buf_writes = float(metrics.get("buffer_writes_peak") or 0.0)
    score += max(0.0, draws_p90 - 300.0) * 0.05
    score += max(0.0, buf_writes - 300.0) * 0.03

    rt_errs = int(metrics.get("runtime_error_count") or 0)
    sh_misses = int(metrics.get("shader_compile_miss_count") or 0)
    score += rt_errs * 40.0 + sh_misses * 35.0

    score = round(score, 2)
    has_hard_flag = (
        rt_errs > 0
        or sh_misses > 0
        or au_gaps > 0
        or fmod_drops > 0
        or tex_spill_mib > 0.0
        or (min_cdram is not None and min_cdram < 10.0)
        or (worst_1s_fps is not None and worst_1s_fps < 45.0)
    )
    if has_hard_flag or score >= 60.0:
        sev = "CRITICAL"
    elif (
        score >= 25.0
        or (worst_1s_fps is not None and worst_1s_fps < SUB_FPS_THRESHOLD)
        or fmod_steals > 5.0
        or (min_cdram is not None and min_cdram < low_cdram_limit)
    ):
        sev = "HIGH"
    elif score >= 5.0 or spikes_33 > 0 or decode_evicts > 0:
        sev = "WARN"
    else:
        sev = "OK"
    return score, sev


def score_scene_run(
    spec: SceneSpec,
    run_dir: Path,
    *,
    is_vita_log: bool | None = None,
    expect_shader_cache: bool = False,
    radical_root: Path | None = None,
    window_frames: int = 50,
    warmup_frames: int = 10,
    low_cdram_mib: float = DEFAULT_LOW_CDRAM_MIB,
) -> dict[str, Any]:
    """Score one scene's run directory using preflight_sweep + bench_phases + whole-game telemetry."""
    resolved = locate_scene_run_dir(run_dir)
    if resolved is None:
        raise ValueError(f"no frames.tsv + radical.log found under {run_dir}")

    perf = ps.evaluate_perf_run(
        resolved,
        label=spec.scene,
        window_frames=window_frames,
        window_step=1,
        warmup_frames=warmup_frames,
        is_vita_log=is_vita_log,
        expect_shader_cache=expect_shader_cache,
    )
    rows = ps.parse_frames_tsv(resolved / "frames.tsv")
    log_text = (resolved / "radical.log").read_text(encoding="utf-8", errors="replace")
    extra_log = _parse_extra_log_metrics(log_text)
    gpu_cost = ps.parse_gpu_cost_tsv(resolved / "gpu-cost.tsv", required=False)

    detected_vita = perf["mode"] == "vita-console"
    first_keys = set(rows[0].keys())
    eval_rows = [r for r in rows if int(r["frame"]) >= warmup_frames]
    if not eval_rows:
        eval_rows = rows

    # Phase summaries via bench_phases.parse_segments + bench_phases.phase_metrics.
    fr_mod = _load_frames_module(radical_root)
    phase_segs = bp.parse_segments(log_text)
    phases_out: list[dict[str, Any]] = []
    for seg in phase_segs:
        pm = bp.phase_metrics(fr_mod, rows, seg["lo"], seg["hi"])
        if pm is None:
            continue
        pm.update(
            kind=seg.get("kind"),
            phase=seg.get("phase"),
            of=seg.get("of"),
            range=seg.get("range"),
            state=seg.get("state"),
            lo=seg["lo"],
            hi=seg["hi"],
            game_s=float(seg.get("game_s", 0.0)),
        )
        phases_out.append(pm)

    fight_phases = [p for p in phases_out if p.get("kind") == "phase"]
    p1_fps = next((round(p["fps"], 2) for p in fight_phases if p.get("phase") == "p1"), None)
    p2_fps = next((round(p["fps"], 2) for p in fight_phases if p.get("phase") == "p2"), None)
    worst_phase = (
        max(fight_phases, key=lambda p: (p["dropped_per_min"], -p["fps"]))
        if fight_phases
        else None
    )
    worst_phase_fps = round(worst_phase["fps"], 2) if worst_phase else None
    worst_phase_name = (
        f"{worst_phase['phase']}({worst_phase.get('state', '-')})" if worst_phase else None
    )
    gpu_bound_phases = [p["phase"] for p in fight_phases if p.get("gpu_bound")]

    # Per-frame own_work, gpu_wait, spikes > 33ms, rolling 1s FPS windows.
    has_frame_ms = "frame_ms" in first_keys
    has_gpu_wait = "gpu_wait_ms" in first_keys
    own_work_vals = [
        max(0.0, float(r["work_ms"]) - (float(r["gpu_wait_ms"]) if has_gpu_wait else 0.0))
        for r in eval_rows
    ]
    gpu_wait_vals = [float(r["gpu_wait_ms"]) for r in eval_rows] if has_gpu_wait else []

    interval_col = "frame_ms" if (detected_vita and has_frame_ms) else "work_ms"
    spikes_33: list[dict[str, Any]] = []
    spikes_50_count = 0
    for r, ow in zip(eval_rows, own_work_vals):
        ms_val = float(r[interval_col])
        if ms_val > SPIKE_33_MS:
            if ms_val > SPIKE_50_MS:
                spikes_50_count += 1
            spikes_33.append(
                {
                    "frame": int(r["frame"]),
                    "ms": round(ms_val, 2),
                    "col": interval_col,
                    "work_ms": round(float(r["work_ms"]), 2),
                    "own_work_ms": round(ow, 2),
                    "gpu_wait_ms": round(float(r["gpu_wait_ms"]), 2) if has_gpu_wait else None,
                }
            )
    spikes_33.sort(key=lambda x: (-x["ms"], x["frame"]))

    # Rolling 1-second FPS windows (wall-clock frame_ms on Vita; simulated budget FPS on PC).
    n = len(eval_rows)
    frame_ids = [int(r["frame"]) for r in eval_rows]
    sub_55_windows: list[dict[str, Any]] = []
    worst_1s_fps: float | None = None
    worst_1s_range: list[int] | None = None

    if detected_vita and has_frame_ms:
        cum_ms = [0.0] * (n + 1)
        for idx, r in enumerate(eval_rows):
            dt = float(r["frame_ms"])
            cum_ms[idx + 1] = cum_ms[idx] + (dt if dt > 0.0 else VBLANK_MS)
        j = 0
        for i in range(n):
            if j < i + 1:
                j = i + 1
            while j < n and (cum_ms[j] - cum_ms[i]) < 1000.0:
                j += 1
            dur_ms = cum_ms[j] - cum_ms[i]
            if dur_ms < 1000.0 and i > 0:
                break
            dur_s = max(dur_ms / 1000.0, 1e-6)
            w_fps = (j - i) / dur_s
            if worst_1s_fps is None or w_fps < worst_1s_fps:
                worst_1s_fps = w_fps
                worst_1s_range = [frame_ids[i], frame_ids[j - 1]]
            if w_fps < SUB_FPS_THRESHOLD:
                sub_55_windows.append(
                    {
                        "start_frame": frame_ids[i],
                        "end_frame": frame_ids[j - 1],
                        "frames": j - i,
                        "duration_s": round(dur_s, 3),
                        "fps": round(w_fps, 2),
                        "own_work_p90_ms": round(ps.quantile(own_work_vals[i:j], 0.90), 2),
                        "gpu_wait_p90_ms": (
                            round(ps.quantile(gpu_wait_vals[i:j], 0.90), 2) if has_gpu_wait else None
                        ),
                    }
                )
    else:
        win_len = min(window_frames, n)
        budget_ms = []
        for r in eval_rows:
            f_id = int(r["frame"])
            w_ms = float(r["work_ms"])
            est_ms = gpu_cost[f_id]["est_ms"] if (gpu_cost and f_id in gpu_cost) else 0.0
            budget_ms.append(max(VBLANK_MS, w_ms, est_ms))
        for i in range(0, max(1, n - win_len + 1)):
            j = min(n, i + win_len)
            dur_s = sum(budget_ms[i:j]) / 1000.0
            w_fps = (j - i) / max(dur_s, 1e-6)
            if worst_1s_fps is None or w_fps < worst_1s_fps:
                worst_1s_fps = w_fps
                worst_1s_range = [frame_ids[i], frame_ids[j - 1]]
            if w_fps < SUB_FPS_THRESHOLD:
                sub_55_windows.append(
                    {
                        "start_frame": frame_ids[i],
                        "end_frame": frame_ids[j - 1],
                        "frames": j - i,
                        "duration_s": round(dur_s, 3),
                        "fps": round(w_fps, 2),
                        "own_work_p90_ms": round(ps.quantile(own_work_vals[i:j], 0.90), 2),
                        "gpu_wait_p90_ms": None,
                    }
                )

    sub_55_episodes = _merge_frame_episodes(sub_55_windows, min_key="fps")

    # Audio metrics
    has_au_delay = "au_start_delay_ms" in first_keys
    has_au_gaps = "au_out_gaps" in first_keys
    au_delay_max = max((float(r["au_start_delay_ms"]) for r in eval_rows), default=0.0) if has_au_delay else None
    au_gap_frames = [
        {"frame": int(r["frame"]), "gaps": int(r["au_out_gaps"]), "gap_ms": round(float(r.get("au_out_gap_ms", 0.0)), 2)}
        for r in eval_rows
        if has_au_gaps and float(r["au_out_gaps"]) > 0.0
    ]

    # Memory / CDRAM metrics
    def _col_min(col: str, *, non_negative: bool = True) -> float | None:
        if col not in first_keys:
            return None
        vals = [float(r[col]) for r in rows if (not non_negative or float(r[col]) >= 0.0)]
        return round(min(vals), 2) if vals else None

    def _col_max(col: str) -> float | None:
        if col not in first_keys:
            return None
        vals = [float(r[col]) for r in rows]
        return round(max(vals), 2) if vals else None

    min_cdram_free = _col_min("kernel_cdram_free_mib")
    if min_cdram_free is None:
        min_cdram_free = extra_log["min_kernel_cdram_log_mib"]
    max_cdram_used = _col_max("cdram_used_mib")
    if max_cdram_used is None:
        max_cdram_used = extra_log["peak_cdram_log_mib"]
    max_lpddr_used = _col_max("lpddr_used_mib")
    if max_lpddr_used is None:
        max_lpddr_used = extra_log["peak_lpddr_log_mib"]
    min_user_free = _col_min("kernel_user_free_mib")
    if min_user_free is None:
        min_user_free = extra_log["min_kernel_user_log_mib"]
    max_c_heap = _col_max("c_heap_used_mib")

    # Buffer writes peak (frames.tsv column if present, or radical.log periodic stats summary)
    buf_writes_col_max = _col_max("buffer_writes")
    buf_writes_log_max = extra_log["buffer_writes_log_max"]
    buf_candidates = [v for v in (buf_writes_col_max, buf_writes_log_max) if v is not None]
    buffer_writes_peak = round(max(buf_candidates), 1) if buf_candidates else None

    low_cdram_spot = bool(
        (min_cdram_free is not None and min_cdram_free < low_cdram_mib)
        or extra_log["tex_spill_mib"] > 0.0
        or extra_log["tex_spill_events"] > 0
    )

    ww = perf["worst_window"]
    wr = perf["whole_run"]

    audio_storm = bool(
        (wr["total_au_out_gaps"] or 0) > 0
        or (ww["fmod_steals_per_sec"] or 0.0) > 5.0
        or (ww["fmod_revives_per_sec"] or 0.0) > 5.0
        or (wr["total_fmod_drops"] or 0) > 0
        or (wr["decode_cache_evictions"] or 0) > 0
        or (wr["fmod_playing_silently"] or 0) > 0
    )

    summary_metrics: dict[str, Any] = {
        "execution_failed": False,
        "worst_1s_fps": round(worst_1s_fps, 2) if worst_1s_fps is not None else None,
        "worst_1s_frames": worst_1s_range,
        "sub_55_fps_window_count": len(sub_55_windows),
        "sub_55_fps_episodes": sub_55_episodes[:20],
        "own_work_p50_ms": round(ps.quantile(own_work_vals, 0.50), 2),
        "own_work_p90_ms": round(ps.quantile(own_work_vals, 0.90), 2),
        "own_work_max_ms": round(max(own_work_vals), 2) if own_work_vals else 0.0,
        "gpu_wait_p50_ms": round(ps.quantile(gpu_wait_vals, 0.50), 2) if has_gpu_wait else None,
        "gpu_wait_p90_ms": round(ps.quantile(gpu_wait_vals, 0.90), 2) if has_gpu_wait else None,
        "gpu_wait_max_ms": round(max(gpu_wait_vals), 2) if has_gpu_wait else None,
        "gpu_est_ms_p90": ww.get("gpu_est_ms_p90"),
        "gpu_est_ms_max": ww.get("gpu_est_ms_max"),
        "work_ms_p90": ww.get("work_ms_p90"),
        "work_ms_max": ww.get("work_ms_max"),
        "phase1_fps": p1_fps,
        "phase2_fps": p2_fps,
        "worst_phase_name": worst_phase_name,
        "worst_phase_fps": worst_phase_fps,
        "worst_phase_dropped_per_min": round(worst_phase["dropped_per_min"], 1) if worst_phase else None,
        "gpu_bound_phases": gpu_bound_phases,
        "phases_complete": "RUB_PERF_PHASES" in log_text if spec.driver == "bench_phases" else None,
        "scoreboard_fps": (
            round(extra_log["scoreboard_window"]["fps"], 2)
            if extra_log["scoreboard_window"]
            else None
        ),
        "spikes_over_33ms_count": len(spikes_33),
        "spikes_over_50ms_count": spikes_50_count,
        "max_interval_ms": round(max(float(r[interval_col]) for r in eval_rows), 2),
        "top_spikes_over_33ms": spikes_33[:10],
        "device_draws_p90": ww.get("device_draws_p90"),
        "device_draws_max": ww.get("device_draws_max"),
        "buffer_writes_peak": buffer_writes_peak,
        "au_out_gaps_total": wr.get("total_au_out_gaps"),
        "au_out_gaps_window_max": ww.get("au_out_gaps_window_max"),
        "au_gap_frames": au_gap_frames[:20],
        "au_start_delay_ms_max": round(au_delay_max, 2) if au_delay_max is not None else None,
        "decode_cache_evictions": wr.get("decode_cache_evictions", 0),
        "fmod_steals_per_sec": ww.get("fmod_steals_per_sec", 0.0),
        "fmod_revives_per_sec": ww.get("fmod_revives_per_sec", 0.0),
        "fmod_drops_total": wr.get("total_fmod_drops", 0),
        "fmod_playing_silently": wr.get("fmod_playing_silently", 0),
        "audio_storm": audio_storm,
        "min_kernel_cdram_free_mib": min_cdram_free,
        "max_cdram_used_mib": max_cdram_used,
        "max_lpddr_used_mib": max_lpddr_used,
        "min_kernel_user_free_mib": min_user_free,
        "max_c_heap_used_mib": max_c_heap,
        "tex_spill_mib": extra_log["tex_spill_mib"],
        "tex_spill_events": extra_log["tex_spill_events"],
        "low_cdram_threshold_mib": low_cdram_mib,
        "low_cdram_spot": low_cdram_spot,
        "runtime_error_count": wr.get("runtime_error_count", 0),
        "shader_compile_miss_count": wr.get("shader_compile_miss_count", 0),
        "red_flag_window_count": perf["red_flag_window_count"],
        "frames_evaluated": wr["eval_frames"],
    }

    sev_score, severity = _compute_severity_score(summary_metrics)

    return {
        "scene": spec.scene,
        "category": spec.category,
        "driver": spec.driver,
        "notes": spec.notes,
        "run_dir": str(resolved),
        "mode": perf["mode"],
        "status": "FAIL" if (severity in ("CRITICAL", "HIGH") or perf["status"] == "FAIL") else "PASS",
        "severity": severity,
        "severity_score": sev_score,
        "metrics": summary_metrics,
        "phases": phases_out,
        "preflight_perf": perf,
        "errors": list(perf["errors"]),
    }


def make_failed_scene_result(spec: SceneSpec, reason: str, *, mode: str, run_dir: Path | None = None) -> dict[str, Any]:
    """Create a CRITICAL scoreboard entry when a scene crashes, times out, or produces unusable telemetry."""
    metrics = {
        "execution_failed": True,
        "worst_1s_fps": None,
        "worst_1s_frames": None,
        "sub_55_fps_window_count": 0,
        "sub_55_fps_episodes": [],
        "own_work_p50_ms": None,
        "own_work_p90_ms": None,
        "own_work_max_ms": None,
        "gpu_wait_p50_ms": None,
        "gpu_wait_p90_ms": None,
        "gpu_wait_max_ms": None,
        "gpu_est_ms_p90": None,
        "gpu_est_ms_max": None,
        "work_ms_p90": None,
        "work_ms_max": None,
        "phase1_fps": None,
        "phase2_fps": None,
        "worst_phase_name": None,
        "worst_phase_fps": None,
        "worst_phase_dropped_per_min": None,
        "gpu_bound_phases": [],
        "phases_complete": False if spec.driver == "bench_phases" else None,
        "scoreboard_fps": None,
        "spikes_over_33ms_count": 0,
        "spikes_over_50ms_count": 0,
        "max_interval_ms": None,
        "top_spikes_over_33ms": [],
        "device_draws_p90": None,
        "device_draws_max": None,
        "buffer_writes_peak": None,
        "au_out_gaps_total": None,
        "au_out_gaps_window_max": None,
        "au_gap_frames": [],
        "au_start_delay_ms_max": None,
        "decode_cache_evictions": 0,
        "fmod_steals_per_sec": 0.0,
        "fmod_revives_per_sec": 0.0,
        "fmod_drops_total": 0,
        "fmod_playing_silently": 0,
        "audio_storm": False,
        "min_kernel_cdram_free_mib": None,
        "max_cdram_used_mib": None,
        "max_lpddr_used_mib": None,
        "min_kernel_user_free_mib": None,
        "max_c_heap_used_mib": None,
        "tex_spill_mib": 0.0,
        "tex_spill_events": 0,
        "low_cdram_threshold_mib": DEFAULT_LOW_CDRAM_MIB,
        "low_cdram_spot": False,
        "runtime_error_count": 0,
        "shader_compile_miss_count": 0,
        "red_flag_window_count": 0,
        "frames_evaluated": 0,
    }
    sev_score, severity = _compute_severity_score(metrics)
    return {
        "scene": spec.scene,
        "category": spec.category,
        "driver": spec.driver,
        "notes": spec.notes,
        "run_dir": str(run_dir) if run_dir else None,
        "mode": mode,
        "status": "FAIL",
        "severity": severity,
        "severity_score": sev_score,
        "metrics": metrics,
        "phases": [],
        "preflight_perf": None,
        "errors": [reason],
    }


def bottleneck_sort_key(result: dict[str, Any]) -> tuple:
    """Deterministic worst-to-best sort key for ranked bottleneck scoreboard."""
    m = result["metrics"]
    worst_fps = m["worst_1s_fps"] if m["worst_1s_fps"] is not None else -1.0
    own_p90 = m["own_work_p90_ms"] if m["own_work_p90_ms"] is not None else -1.0
    return (
        -float(result["severity_score"]),
        float(worst_fps),
        -float(own_p90),
        result["scene"],
    )


def build_scoreboard(
    scene_results: list[dict[str, Any]],
    *,
    mode: str,
    tier: str,
    elapsed_seconds: float = 0.0,
    resumed_scenes: list[str] | None = None,
) -> dict[str, Any]:
    """Rank all evaluated scenes worst-to-best and aggregate global hotspot lists."""
    ranked = sorted(scene_results, key=bottleneck_sort_key)
    for idx, item in enumerate(ranked, 1):
        item["rank"] = idx

    sub_55_spots = [
        {
            "scene": r["scene"],
            "worst_1s_fps": r["metrics"]["worst_1s_fps"],
            "window_count": r["metrics"]["sub_55_fps_window_count"],
            "episodes": r["metrics"]["sub_55_fps_episodes"],
        }
        for r in ranked
        if r["metrics"]["sub_55_fps_window_count"] > 0
    ]
    audio_spots = [
        {
            "scene": r["scene"],
            "au_out_gaps_total": r["metrics"]["au_out_gaps_total"],
            "au_start_delay_ms_max": r["metrics"]["au_start_delay_ms_max"],
            "decode_cache_evictions": r["metrics"]["decode_cache_evictions"],
            "fmod_steals_per_sec": r["metrics"]["fmod_steals_per_sec"],
            "fmod_revives_per_sec": r["metrics"]["fmod_revives_per_sec"],
            "fmod_drops_total": r["metrics"]["fmod_drops_total"],
            "fmod_playing_silently": r["metrics"]["fmod_playing_silently"],
            "au_gap_frames": r["metrics"]["au_gap_frames"],
        }
        for r in ranked
        if r["metrics"]["audio_storm"]
    ]
    spike_spots = [
        {
            "scene": r["scene"],
            "spikes_over_33ms_count": r["metrics"]["spikes_over_33ms_count"],
            "spikes_over_50ms_count": r["metrics"]["spikes_over_50ms_count"],
            "max_interval_ms": r["metrics"]["max_interval_ms"],
            "top_spikes": r["metrics"]["top_spikes_over_33ms"],
        }
        for r in ranked
        if r["metrics"]["spikes_over_33ms_count"] > 0
    ]
    cdram_spots = [
        {
            "scene": r["scene"],
            "min_kernel_cdram_free_mib": r["metrics"]["min_kernel_cdram_free_mib"],
            "max_cdram_used_mib": r["metrics"]["max_cdram_used_mib"],
            "max_lpddr_used_mib": r["metrics"]["max_lpddr_used_mib"],
            "tex_spill_mib": r["metrics"]["tex_spill_mib"],
            "tex_spill_events": r["metrics"]["tex_spill_events"],
        }
        for r in ranked
        if r["metrics"]["low_cdram_spot"]
    ]
    error_spots = [
        {
            "scene": r["scene"],
            "execution_failed": r["metrics"]["execution_failed"],
            "runtime_error_count": r["metrics"]["runtime_error_count"],
            "shader_compile_miss_count": r["metrics"]["shader_compile_miss_count"],
            "errors": r["errors"],
        }
        for r in ranked
        if r["metrics"]["execution_failed"]
        or r["metrics"]["runtime_error_count"] > 0
        or r["metrics"]["shader_compile_miss_count"] > 0
    ]

    overall_fail = any(r["status"] == "FAIL" for r in ranked)
    return {
        "schema_version": 1,
        "mode": mode,
        "tier": tier,
        "status": "FAIL" if overall_fail else "PASS",
        "elapsed_seconds": round(elapsed_seconds, 3),
        "resumed_scenes": list(resumed_scenes or []),
        "summary": {
            "scenes_total": len(ranked),
            "scenes_passed": sum(1 for r in ranked if r["status"] == "PASS"),
            "scenes_failed": sum(1 for r in ranked if r["status"] == "FAIL"),
            "critical_count": sum(1 for r in ranked if r["severity"] == "CRITICAL"),
            "high_count": sum(1 for r in ranked if r["severity"] == "HIGH"),
            "warn_count": sum(1 for r in ranked if r["severity"] == "WARN"),
            "ok_count": sum(1 for r in ranked if r["severity"] == "OK"),
            "sub_55_fps_scenes": len(sub_55_spots),
            "audio_storm_scenes": len(audio_spots),
            "spike_33ms_scenes": len(spike_spots),
            "low_cdram_scenes": len(cdram_spots),
            "error_or_shader_miss_scenes": len(error_spots),
        },
        "scenes": ranked,
        "hotspots": {
            "sub_55_fps": sub_55_spots,
            "audio_storms": audio_spots,
            "spikes_over_33ms": spike_spots,
            "low_cdram": cdram_spots,
            "errors_and_shader_misses": error_spots,
        },
    }


def _fmt(val: Any, spec: str = "{:.1f}", default: str = "-") -> str:
    if val is None:
        return default
    return spec.format(val)


def format_scoreboard_markdown(scoreboard: dict[str, Any]) -> str:
    """Format the ranked whole-game stress scoreboard as concise, actionable Markdown."""
    sm = scoreboard["summary"]
    lines = [
        "# Rubinite Whole-Game PS Vita Stress Sweep Scoreboard",
        "",
        f"- **Status:** **{scoreboard['status']}** | **Mode:** `{scoreboard['mode']}` | **Tier:** `{scoreboard['tier']}` | **Elapsed:** {scoreboard['elapsed_seconds']:.1f}s",
        f"- **Scenes:** {sm['scenes_total']} total (CRITICAL={sm['critical_count']}, HIGH={sm['high_count']}, WARN={sm['warn_count']}, OK={sm['ok_count']})",
        f"- **Hotspots:** `< 55 FPS`={sm['sub_55_fps_scenes']} · audio gaps/storms={sm['audio_storm_scenes']} · `> 33 ms` spikes={sm['spike_33ms_scenes']} · low-CDRAM/spill={sm['low_cdram_scenes']} · errors/shader-misses={sm['error_or_shader_miss_scenes']}",
    ]
    if scoreboard.get("resumed_scenes"):
        lines.append(f"- **Resumed (skipped re-run):** {', '.join(scoreboard['resumed_scenes'])}")
    lines.extend([
        "",
        "## Ranked Bottleneck Scoreboard (Worst -> Best)",
        "",
        "| # | Scene | Sev | Score | Worst 1s FPS | P1 / P2 FPS | Own work p90 | GPU wait / est p90 | `>33ms` | Draws max / BufW | Audio (gaps / delay / evict / steals) | CDRAM free / used / spill | Err / ShMiss |",
        "|---:|---|---|---:|---:|---|---:|---|---:|---|---|---|---|",
    ])

    for r in scoreboard["scenes"]:
        m = r["metrics"]
        p12 = f"{_fmt(m['phase1_fps'])} / {_fmt(m['phase2_fps'])}"
        if m["phase1_fps"] is None and m["scoreboard_fps"] is not None:
            p12 = f"sb {_fmt(m['scoreboard_fps'])}"
        gpu_col = (
            f"{_fmt(m['gpu_wait_p90_ms'])} / {_fmt(m['gpu_est_ms_p90'])}"
            if (m["gpu_wait_p90_ms"] is not None or m["gpu_est_ms_p90"] is not None)
            else "-"
        )
        draws_buf = f"{_fmt(m['device_draws_max'], '{:.0f}')} / {_fmt(m['buffer_writes_peak'], '{:.0f}')}"
        audio_col = (
            f"{m['au_out_gaps_total'] if m['au_out_gaps_total'] is not None else '-'} / "
            f"{_fmt(m['au_start_delay_ms_max'], '{:.0f}ms')} / "
            f"{m['decode_cache_evictions']} / "
            f"{_fmt(m['fmod_steals_per_sec'], '{:.1f}/s')}"
        )
        cdram_col = (
            f"{_fmt(m['min_kernel_cdram_free_mib'])} / "
            f"{_fmt(m['max_cdram_used_mib'])} / "
            f"{_fmt(m['tex_spill_mib'])} MiB"
        )
        err_sh = f"{m['runtime_error_count']} / {m['shader_compile_miss_count']}"
        lines.append(
            f"| {r['rank']} | `{r['scene']}` | **{r['severity']}** | {r['severity_score']:.1f} | "
            f"{_fmt(m['worst_1s_fps'])} | {p12} | {_fmt(m['own_work_p90_ms'])} ms | {gpu_col} | "
            f"{m['spikes_over_33ms_count']} | {draws_buf} | {audio_col} | {cdram_col} | {err_sh} |"
        )

    hs = scoreboard["hotspots"]

    lines.extend(["", "## `< 55 FPS` Rolling 1-Second Windows", ""])
    if not hs["sub_55_fps"]:
        lines.append("- None.")
    else:
        for item in hs["sub_55_fps"]:
            eps = ", ".join(
                f"f{e['start_frame']}-{e['end_frame']} (min {e['worst_fps']:.1f} fps, own_p90={e['worst_own_work_p90_ms']:.1f}ms)"
                for e in item["episodes"][:5]
            )
            lines.append(
                f"- `{item['scene']}`: worst **{item['worst_1s_fps']:.1f} fps** "
                f"({item['window_count']} window(s)): {eps}"
            )

    lines.extend(["", "## Audio Gaps & FMOD Storms", ""])
    if not hs["audio_storms"]:
        lines.append("- None.")
    else:
        for item in hs["audio_storms"]:
            lines.append(
                f"- `{item['scene']}`: gaps={item['au_out_gaps_total']}, "
                f"max_start_delay={_fmt(item['au_start_delay_ms_max'], '{:.1f}ms')}, "
                f"decode_evictions={item['decode_cache_evictions']}, "
                f"steals={item['fmod_steals_per_sec']:.1f}/s, "
                f"revives={item['fmod_revives_per_sec']:.1f}/s, "
                f"drops={item['fmod_drops_total']}, silent={item['fmod_playing_silently']}"
            )

    lines.extend(["", "## `> 33 ms` Frame Spikes", ""])
    if not hs["spikes_over_33ms"]:
        lines.append("- None.")
    else:
        for item in hs["spikes_over_33ms"]:
            top = ", ".join(
                f"f{s['frame']}={s['ms']:.1f}ms (own={s['own_work_ms']:.1f}ms)"
                for s in item["top_spikes"][:4]
            )
            lines.append(
                f"- `{item['scene']}`: **{item['spikes_over_33ms_count']}** >33ms "
                f"({item['spikes_over_50ms_count']} >50ms, max {item['max_interval_ms']:.1f}ms) — {top}"
            )

    lines.extend(["", "## Low-CDRAM & Texture Spill Spots", ""])
    if not hs["low_cdram"]:
        lines.append("- None.")
    else:
        for item in hs["low_cdram"]:
            lines.append(
                f"- `{item['scene']}`: min kernel CDRAM free={_fmt(item['min_kernel_cdram_free_mib'])} MiB, "
                f"peak CDRAM used={_fmt(item['max_cdram_used_mib'])} MiB, "
                f"tex_spill={item['tex_spill_mib']:.2f} MiB ({item['tex_spill_events']} spill event(s))"
            )

    lines.extend(["", "## Runtime Errors & Shader Compile Misses", ""])
    if not hs["errors_and_shader_misses"]:
        lines.append("- None.")
    else:
        for item in hs["errors_and_shader_misses"]:
            first_err = item["errors"][0] if item["errors"] else "see run log"
            lines.append(
                f"- `{item['scene']}`: exec_failed={item['execution_failed']}, "
                f"runtime_errors={item['runtime_error_count']}, "
                f"shader_misses={item['shader_compile_miss_count']} — {first_err}"
            )

    boss_with_phases = [r for r in scoreboard["scenes"] if r["phases"]]
    if boss_with_phases:
        lines.extend([
            "",
            "## Per-Boss Phase Breakdown",
            "",
            "| Scene | Phase | Kind | State | Range | Wall FPS | Dropped/min | 1% low | p99 (ms) | Own p50 | GPU wait p50/p90 | Flag |",
            "|---|---|---|---|---|---:|---:|---:|---:|---:|---|---|",
        ])
        for r in boss_with_phases:
            for p in r["phases"]:
                flag = "GPU-bound" if p.get("gpu_bound") else ("misses 60" if p.get("misses") else "")
                gpu_s = f"{p['gpu_p50']:.1f} / {p['gpu_p90']:.1f}" if p.get("has_gpu") else "-"
                lines.append(
                    f"| `{r['scene']}` | {p['phase']} | {p['kind']} | {p['state']} | {p['range']} | "
                    f"{p['fps']:.2f} | {p['dropped_per_min']:.1f} | {p['low1']:.1f} | {p['p99']:.1f} | "
                    f"{p['cpu_p50']:.1f} | {gpu_s} | {flag} |"
                )

    return "\n".join(lines) + "\n"


def write_scoreboard_outputs(scoreboard: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    """Write whole_game_sweep.json and whole_game_sweep.md to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "whole_game_sweep.json"
    md_path = out_dir / "whole_game_sweep.md"
    json_path.write_text(json.dumps(scoreboard, indent=2, default=str) + "\n", encoding="utf-8")
    md_path.write_text(format_scoreboard_markdown(scoreboard), encoding="utf-8")
    return md_path, json_path


# ====================================================================================================
# Sweep Orchestrator (PC / Vita / Score-Only)
# ====================================================================================================


def run_sweep(
    *,
    mode: str,
    scenes: list[SceneSpec],
    out_dir: Path,
    tier: str = "all",
    resume: bool = False,
    repo_root: Path = REPO,
    radical_root: Path | None = None,
    # PC mode options
    radical_exe: Path | None = None,
    game_dir: Path | None = None,
    game_assembly: Path | None = None,
    schemas_dir: Path | None = None,
    shader_cache: Path | None = None,
    # Vita mode options
    host: str | None = None,
    vpk: Path | None = None,
    deploy: str = "none",
    lock_wait: int = 1800,
    holder: str = "whole-game-sweep",
    extra_env: list[str] | None = None,
    # Timing & scoring options
    phase_seconds: float | None = None,
    transition_seconds: float = DEFAULT_TRANSITION_SECONDS,
    death_seconds: int | None = None,
    max_frames: int | None = None,
    timeout: int = 1800,
    low_cdram_mib: float = DEFAULT_LOW_CDRAM_MIB,
    device_mod: Any = None,
) -> dict[str, Any]:
    """Execute or score a whole-game stress sweep and write whole_game_sweep.{md,json}."""
    if mode not in VALID_MODES:
        raise ValueError(f"invalid --mode {mode!r} (valid: {', '.join(VALID_MODES)})")
    if not scenes:
        raise ValueError("no scenes selected for sweep")
    if phase_seconds is not None and phase_seconds < 5.0:
        raise ValueError(f"--phase-seconds must be >= 5.0, got {phase_seconds}")
    if max_frames is not None and max_frames <= 0:
        raise ValueError(f"--frames must be positive, got {max_frames}")
    if timeout <= 0:
        raise ValueError(f"--timeout must be positive, got {timeout}")

    t0 = time.perf_counter()
    runs_root = out_dir / "runs"
    results: list[dict[str, Any]] = []
    resumed_scenes: list[str] = []

    if mode == "score":
        if not out_dir.is_dir():
            raise ValueError(f"--out-dir does not exist for --mode score: {out_dir}")
        for spec in scenes:
            sdir = runs_root / spec.scene
            if not sdir.is_dir() and (out_dir / spec.scene).is_dir():
                sdir = out_dir / spec.scene
            if not sdir.is_dir():
                results.append(make_failed_scene_result(spec, f"missing run directory: {sdir}", mode="score", run_dir=sdir))
                continue
            try:
                results.append(
                    score_scene_run(
                        spec,
                        sdir,
                        radical_root=radical_root,
                        low_cdram_mib=low_cdram_mib,
                    )
                )
            except Exception as exc:
                results.append(make_failed_scene_result(spec, str(exc), mode="score", run_dir=sdir))
    elif mode == "pc":
        if radical_exe is None or game_dir is None or game_assembly is None or schemas_dir is None:
            raise ValueError(
                "missing PC runner path(s): --radical-exe, --game, --game-assembly, and --schemas are required in --mode pc"
            )
        for p, lbl in ((radical_exe, "radical.exe"), (game_assembly, "GameAssembly.dll")):
            if not p.is_file():
                raise ValueError(f"{lbl} not found: {p}")
        for p, lbl in ((game_dir, "--game"), (schemas_dir, "--schemas")):
            if not p.is_dir():
                raise ValueError(f"{lbl} directory not found: {p}")
        if shader_cache is not None and not shader_cache.is_file():
            raise ValueError(f"--shader-cache file not found: {shader_cache}")

        runs_root.mkdir(parents=True, exist_ok=True)
        for spec in scenes:
            sdir = runs_root / spec.scene
            completed_dir = is_scene_run_complete(sdir) if resume else None
            gpu_cost_on = False
            if completed_dir is not None:
                resumed_scenes.append(spec.scene)
                gpu_cost_on = (completed_dir / "gpu-cost.tsv").is_file()
                print(f"[resume] skipping {spec.scene} ({completed_dir})", flush=True)
            else:
                _clean_stale_scene_files(sdir)
                env, gpu_cost_on = build_pc_scene_env(
                    spec,
                    repo_root,
                    sdir,
                    shader_cache=shader_cache,
                    phase_seconds_override=phase_seconds,
                    transition_seconds=transition_seconds,
                    death_seconds_override=death_seconds,
                )
                for item in extra_env or []:
                    if "=" not in item:
                        raise ValueError(f"invalid --env value {item!r}: expected NAME=VALUE")
                    k, v = item.split("=", 1)
                    env[k] = v
                # Always enforce headless silent PC rules even if extra_env tried to override.
                env["RADICAL_WINDOW"] = "hidden"
                env["RADICAL_AUDIO"] = "null"
                frames = min(spec.frames, max_frames) if max_frames else spec.frames
                print(f"[pc] running {spec.scene} ({spec.driver}, frames={frames})...", flush=True)
                try:
                    rc = ps._run_radical_headless(
                        radical_exe,
                        game_dir,
                        game_assembly,
                        schemas_dir,
                        sdir,
                        frames,
                        env,
                        timeout=timeout,
                    )
                except Exception as exc:
                    results.append(make_failed_scene_result(spec, f"PC run failed: {exc}", mode="pc-vita-emulated", run_dir=sdir))
                    continue
                if rc != 0:
                    try:
                        scored = score_scene_run(
                            spec,
                            sdir,
                            is_vita_log=False,
                            expect_shader_cache=gpu_cost_on,
                            radical_root=radical_root,
                            low_cdram_mib=low_cdram_mib,
                        )
                        scored["errors"].insert(0, f"radical.exe exited with code {rc}")
                        scored["status"] = "FAIL"
                        scored["severity"] = "CRITICAL"
                        scored["severity_score"] = max(scored["severity_score"], 100.0)
                        results.append(scored)
                    except Exception as exc:
                        results.append(
                            make_failed_scene_result(
                                spec,
                                f"radical.exe exited with code {rc} ({exc})",
                                mode="pc-vita-emulated",
                                run_dir=sdir,
                            )
                        )
                    continue
            try:
                results.append(
                    score_scene_run(
                        spec,
                        sdir,
                        is_vita_log=False,
                        expect_shader_cache=gpu_cost_on,
                        radical_root=radical_root,
                        low_cdram_mib=low_cdram_mib,
                    )
                )
            except Exception as exc:
                results.append(make_failed_scene_result(spec, f"scoring failed: {exc}", mode="pc-vita-emulated", run_dir=sdir))
    elif mode == "vita":
        clean_host = (host or "").strip()
        if not clean_host:
            raise ValueError("--host <explicit-host> is required in --mode vita (no default host is permitted)")
        if radical_root is None or not (radical_root / "tools" / "vita-console" / "run.py").is_file():
            raise ValueError(
                "Radical checkout with tools/vita-console/run.py is required in --mode vita (pass --radical)"
            )
        if vpk is None or not vpk.is_file():
            raise ValueError(f"--vpk file not found: {vpk}")
        if deploy not in VALID_DEPLOY_MODES:
            raise ValueError(f"invalid --deploy {deploy!r} (valid: {', '.join(VALID_DEPLOY_MODES)})")

        dev = device_mod if device_mod is not None else _load_vita_device_module(radical_root)
        runs_root.mkdir(parents=True, exist_ok=True)
        touched_console = False
        try:
            for spec in scenes:
                sdir = runs_root / spec.scene
                completed_dir = is_scene_run_complete(sdir) if resume else None
                if completed_dir is not None:
                    resumed_scenes.append(spec.scene)
                    print(f"[resume] skipping {spec.scene} ({completed_dir})", flush=True)
                else:
                    sdir.mkdir(parents=True, exist_ok=True)
                    cmd = build_vita_lock_command(
                        spec,
                        clean_host,
                        vpk,
                        sdir,
                        radical_root,
                        repo_root,
                        deploy=deploy,
                        lock_wait=lock_wait,
                        holder=holder,
                        phase_seconds_override=phase_seconds,
                        transition_seconds=transition_seconds,
                        death_seconds_override=death_seconds,
                        max_frames=max_frames,
                        extra_env=extra_env,
                    )
                    lock_env = dev.wrapper_env(clean_host)
                    creationflags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
                    print(f"[vita] running {spec.scene} on {clean_host} (--deploy {deploy} --screen off)...", flush=True)
                    touched_console = True
                    try:
                        proc = subprocess.run(
                            cmd,
                            env=lock_env,
                            creationflags=creationflags,
                            timeout=max(timeout, spec.vita_seconds + lock_wait + 120),
                        )
                        rc = int(proc.returncode)
                    except Exception as exc:
                        results.append(make_failed_scene_result(spec, f"Vita run failed: {exc}", mode="vita-console", run_dir=sdir))
                        continue
                    if rc != 0:
                        try:
                            scored = score_scene_run(
                                spec,
                                sdir,
                                is_vita_log=True,
                                radical_root=radical_root,
                                low_cdram_mib=low_cdram_mib,
                            )
                            scored["errors"].insert(0, f"run.py exited with code {rc}")
                            scored["status"] = "FAIL"
                            scored["severity"] = "CRITICAL"
                            scored["severity_score"] = max(scored["severity_score"], 100.0)
                            results.append(scored)
                        except Exception as exc:
                            results.append(
                                make_failed_scene_result(
                                    spec,
                                    f"run.py exited with code {rc} ({exc})",
                                    mode="vita-console",
                                    run_dir=sdir,
                                )
                            )
                        continue
                try:
                    results.append(
                        score_scene_run(
                            spec,
                            sdir,
                            is_vita_log=True,
                            radical_root=radical_root,
                            low_cdram_mib=low_cdram_mib,
                        )
                    )
                except Exception as exc:
                    results.append(make_failed_scene_result(spec, f"scoring failed: {exc}", mode="vita-console", run_dir=sdir))
        finally:
            if touched_console:
                try:
                    rest_vita_console(
                        clean_host,
                        radical_root,
                        lock_wait=min(120, lock_wait),
                        holder=holder,
                        device_mod=dev,
                    )
                except Exception as rest_exc:
                    print(f"[vita] warning: failed to rest console display off: {rest_exc}", file=sys.stderr, flush=True)

    scoreboard = build_scoreboard(
        results,
        mode=mode,
        tier=tier,
        elapsed_seconds=time.perf_counter() - t0,
        resumed_scenes=resumed_scenes,
    )
    write_scoreboard_outputs(scoreboard, out_dir)
    return scoreboard


# ====================================================================================================
# Fail-Closed CLI
# ====================================================================================================


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    ap.add_argument("--mode", choices=VALID_MODES, default="pc", help="pc (Vita-emulated headless), vita (real PS Vita), or score (offline)")
    ap.add_argument("--tier", choices=VALID_TIERS, default="all", help="scene subset: quick, bosses, or all (default: all)")
    ap.add_argument("--scenes", help="comma-separated explicit scene names (overrides --tier)")
    ap.add_argument("--out-dir", type=Path, help="output folder for runs and whole_game_sweep.{md,json}")
    ap.add_argument("--resume", type=Path, help="resume an existing sweep output folder, skipping completed scenes")
    ap.add_argument("--validate-manifest", action="store_true", help="verify every manifest scene against shipped globalgamemanagers and exit")
    ap.add_argument("--list-scenes", action="store_true", help="print manifest scenes for the chosen --tier/--scenes and exit")

    # Shared / PC paths
    ap.add_argument("--radical", type=Path, help="path to Radical checkout")
    ap.add_argument("--radical-exe", type=Path, help="path to radical.exe (--mode pc)")
    ap.add_argument("--game", type=Path, help="path to Rubinite game folder")
    ap.add_argument("--game-assembly", type=Path, help="path to PC dn2cpp GameAssembly.dll (--mode pc)")
    ap.add_argument("--schemas", type=Path, help="path to typetree schemas directory (--mode pc)")
    ap.add_argument("--shader-cache", type=Path, help="path to shader-cache.bin for RADICAL_GPU_COST=1 (--mode pc)")

    # Real PS Vita options (NEVER defaults any host!)
    ap.add_argument("--host", help="explicit PS Vita console host from local config (required in --mode vita; no default)")
    ap.add_argument("--vpk", type=Path, help="path to ARMv7 dn2cpp VPK (--mode vita)")
    ap.add_argument("--deploy", choices=VALID_DEPLOY_MODES, default="none", help="Vita deploy mode (default: none)")
    ap.add_argument("--lock-wait", type=int, default=1800, help="seconds to wait for vita-device lock (default: 1800)")
    ap.add_argument("--holder", default="whole-game-sweep", help="lock holder prefix for lock.py")

    # Timing & threshold overrides
    ap.add_argument("--phase-seconds", type=float, help="override phase duration (default: 70s for GhostLevel, 30s for other bosses)")
    ap.add_argument("--transition-seconds", type=float, default=DEFAULT_TRANSITION_SECONDS, help="minimum transition seconds (default: 5)")
    ap.add_argument("--death-seconds", type=int, help="override death/execution segment seconds (default: 30; 0 to disable)")
    ap.add_argument("--frames", type=int, help="optional upper bound on --frames per scene")
    ap.add_argument("--timeout", type=int, default=1800, help="per-scene subprocess timeout seconds (default: 1800)")
    ap.add_argument("--low-cdram-mib", type=float, default=DEFAULT_LOW_CDRAM_MIB, help="low kernel CDRAM free warning threshold in MiB (default: 16.0)")
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VALUE", help="extra env var passed to scene runs (repeatable)")
    return ap


def main(argv: list[str] | None = None) -> int:
    ps.configure_stdio()
    ap = build_arg_parser()
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        selected = select_scenes(tier=args.tier, scenes_csv=args.scenes)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.list_scenes:
        for s in selected:
            if s.driver == "bench_phases":
                cfg = f"phases={s.bench_phases}"
            elif s.driver == "bench_walk":
                cfg = dict(s.extra_env).get("RADICAL_GAME_BENCH_AB", "walk")
            else:
                cfg = f"scoreboard={s.scoreboard_frames}f"
            print(f"{s.scene}\t{s.category}\t{s.driver}\t{cfg}\t{s.notes}")
        return 0

    if args.validate_manifest:
        try:
            gdir = args.game or Path(bp.default_game())
            res = validate_manifest_against_game(gdir)
        except Exception as exc:
            print(f"error: manifest validation failed: {exc}", file=sys.stderr)
            return 2
        if not res["valid"]:
            print(
                f"error: manifest validation failed: missing_scenes={res['missing_scenes']} "
                f"missing_pad_scripts={res['missing_pad_scripts']}",
                file=sys.stderr,
            )
            return 2
        print(
            f"manifest valid: {res['manifest_count']}/{res['manifest_count']} scenes verified against "
            f"{res['shipped_scene_count']} shipped scenes in globalgamemanagers"
        )
        return 0

    if args.mode == "vita" and not (args.host or "").strip():
        print("error: --host <explicit-host> is required in --mode vita (no default host is permitted)", file=sys.stderr)
        return 2

    resume = args.resume is not None
    if resume and args.out_dir is not None and args.resume.resolve() != args.out_dir.resolve():
        print("error: --resume and --out-dir cannot point to different directories", file=sys.stderr)
        return 2
    out_dir = args.resume if resume else args.out_dir
    if out_dir is None:
        out_dir = REPO / "work" / "whole-game-sweep" / args.mode

    radical_root = resolve_radical_root(args.radical)
    radical_exe = args.radical_exe
    game_dir = args.game
    game_assembly = args.game_assembly
    schemas_dir = args.schemas
    shader_cache = args.shader_cache
    vpk = args.vpk

    if args.mode == "pc":
        if radical_exe is None and radical_root is not None:
            cand = radical_root / "build" / "radical.exe"
            if cand.is_file():
                radical_exe = cand
        if game_dir is None:
            try:
                game_dir = Path(bp.default_game())
            except Exception:
                game_dir = None
        if game_assembly is None:
            cand = REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll"
            if cand.is_file():
                game_assembly = cand
        if schemas_dir is None and radical_root is not None:
            cand = radical_root / "work" / "typetrees"
            if cand.is_dir():
                schemas_dir = cand
        if shader_cache is None:
            cand = REPO / "work" / "recovered-build" / "armv7-dn2cpp" / "shader-cache.bin"
            if cand.is_file():
                shader_cache = cand
    elif args.mode == "vita":
        if vpk is None:
            cand = REPO / "work" / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"
            if cand.is_file():
                vpk = cand

    try:
        scoreboard = run_sweep(
            mode=args.mode,
            scenes=selected,
            out_dir=out_dir,
            tier=args.tier,
            resume=resume,
            repo_root=REPO,
            radical_root=radical_root,
            radical_exe=radical_exe,
            game_dir=game_dir,
            game_assembly=game_assembly,
            schemas_dir=schemas_dir,
            shader_cache=shader_cache,
            host=args.host,
            vpk=vpk,
            deploy=args.deploy,
            lock_wait=args.lock_wait,
            holder=args.holder,
            extra_env=args.env,
            phase_seconds=args.phase_seconds,
            transition_seconds=args.transition_seconds,
            death_seconds=args.death_seconds,
            max_frames=args.frames,
            timeout=args.timeout,
            low_cdram_mib=args.low_cdram_mib,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(format_scoreboard_markdown(scoreboard))
    return 0 if scoreboard["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
