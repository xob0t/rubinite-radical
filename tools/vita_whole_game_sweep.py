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
`> 33 ms` spike, low-CDRAM / texture-spill spot, draw/buffer-write pressure, and runtime error.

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

# Matches radical/tools/vita-console/run.py:_validate_env_list exactly.
_VITA_ENV_RE = re.compile(r"RADICAL_[A-Z0-9_]+=[A-Za-z0-9_.,:/=+@-]*")
_VITA_FORBIDDEN_ENV_PREFIXES = (
    "RADICAL_RUN_ID=",
    "RADICAL_INPUT_SCRIPT=",
    "RADICAL_SAVE_ROOT=",
)
# Exact run.py verdict printed when Application.Quit(0) ends a bench before --frames.
_RUN_PY_FRAME_MISMATCH_RE = re.compile(
    r"^FAIL:\s+the icall report says (\d+) frames completed, not (\d+)\s*$",
    re.M,
)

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
    measure_window: tuple[int, int] | None = None
    pad_script: str | None = None
    extra_env: tuple[tuple[str, str], ...] = ()
    pc_frames: int | None = None
    pc_extra_env: tuple[tuple[str, str], ...] = ()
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
    # NamelessChurch uses Stopwatch wall-clock timing in RubFightBench:
    # - On real Vita (~60 FPS): 3s warmup + 15s segment = ~1,080 frames (+ ~250 load) < 3,000 frame cap.
    # - On unpaced PC (~400+ FPS): 1s warmup + 5s segment fits comfortably inside pc_frames=20,000.
    SceneSpec(
        scene="NamelessChurch",
        category="heavy_room",
        driver="bench_walk",
        tiers=("quick", "all"),
        frames=3000,
        vita_seconds=240,
        extra_env=(
            ("RADICAL_GAME_BENCH_AB", "none:15:1"),
            ("RADICAL_GAME_BENCH_WARMUP", "3"),
            ("RADICAL_GAME_BENCH_SLASH", "0.8"),
        ),
        pc_frames=20000,
        pc_extra_env=(
            ("RADICAL_GAME_BENCH_AB", "none:5:1"),
            ("RADICAL_GAME_BENCH_WARMUP", "1"),
            ("RADICAL_GAME_BENCH_SLASH", "0.8"),
        ),
        notes="Main hub (47.5k objects after cuts) with walking + slashing + room reverb audio",
    ),
    # Heavy rooms follow docs/vita.md bench #4-#6 traversal protocol:
    # RADICAL_GAME_QUALITY_BENCH=1 + RADICAL_GAME_WARP_SCENE=<scene> (no premature WARP_QUIT_AFTER),
    # 2,200 frames with bench/traversal.txt (Cross f1000-1485, movement/R1 f1560-2100), window f1600-2199.
    SceneSpec(
        scene="TutorialSpecialAttackLevel",
        category="heavy_room",
        driver="quality_warp",
        tiers=("quick", "all"),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Full-screen WaterShader + campfire Fire + ShadowBlurMaster + AllIn1 GPU stress room",
    ),
    SceneSpec(
        scene="WhiteRoom",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Heavy visual/story room (VitaQuality warp + traversal f1600-2199)",
    ),
    SceneSpec(
        scene="ChallengeArea",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Boss-rush hub with 13 challenge portals (traversal f1600-2199)",
    ),
    SceneSpec(
        scene="MirrorRoom",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/MirrorRoom.txt",
        notes="Mirror reflection room (33.3k objects after cuts, MirrorRoom.txt keeps Ruby clear of Corridor3 exit, f1600-2199)",
    ),
    SceneSpec(
        scene="Garden",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Dense foliage/GrassFX shader room (22.9k objects after cuts, traversal f1600-2199)",
    ),
    SceneSpec(
        scene="TutorialLevel",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="Tutorial arena with DimonCore dummy (scoreboard traversal f1600-2199)",
    ),
    SceneSpec(
        scene="Map",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=2200,
        vita_seconds=240,
        measure_window=(1600, 2199),
        pad_script="tools/reference-capture/routes/bench/traversal.txt",
        notes="World map traversal (f1600-2199)",
    ),
    SceneSpec(
        scene="TitleMenu",
        category="heavy_room",
        driver="quality_warp",
        tiers=("all",),
        frames=1200,
        vita_seconds=240,
        measure_window=(750, 1199),
        pad_script=None,
        notes="Startup + TitleMenu shader & load baseline (steady window f750-1199)",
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
_FATAL_LOG_LINE_RE = re.compile(r"^(?:F\s+\S+|\[F\])", re.M)
_BENCH_INIT_SCENE_RE = re.compile(r"RUB_BENCH_FIGHT\s+init\s+scene=(\S+)")
_BENCH_PHASES_DONE_RE = re.compile(r"RUB_PERF_PHASES\s+scene=(\S+)")
_BENCH_SUMMARY_RE = re.compile(r"RUB_PERF_SUMMARY\s+scene=(\S+)")
_QUAL_WARP_RE = re.compile(r"RUB_QUAL_WARP\s+loading\s+scene=(\S+)")
_ENGINE_LOAD_SCENE_RE = re.compile(
    r"\bLoadScene\(\d+\s+'([^']+)',\s*mode=(?:Single|Additive)\)\s*->\s*handle\s+\d+"
)
_MEM_SCENE_LOADED_RE = re.compile(r"\bscene\s+'([^']+)'\s+loaded:")
_RUB_RT_UI_SCENE_RE = re.compile(r"\bRUB_(?:RT|UI)\s+\[([^\]]+)\]")
_BENCH_SCENE_ARROW_RE = re.compile(r"\bRUB_BENCH_FIGHT\s+scene\s+\S*\s*->\s*(\S+)")
_SCOREBOARD_END_RE = re.compile(
    r"RUB_SCOREBOARD_END\s+scene=(\S+)\s+start_frame=(\d+)\s+end_frame=(\d+)\s+"
    r"frames=(\d+)\s+dt=([0-9.]+)s\s+avg_ms=([0-9.]+)\s+fps=([0-9.]+)"
)
_NONPHASE_SEG_RE = re.compile(r"RUB_PERF_SEG\s+(.*)")
_DECODE_PRESENT_RE = re.compile(r"decoded once:.*?\d+\s+let go|decode_cache[^\n]*?evict\w*[\s:=]+\d+", re.IGNORECASE)
_FMOD_EV_PRESENT_RE = re.compile(r"RUB_FMOD_EV\s+f=\d+\s+")
_ENGINE_LOAD_FRAME_RE = re.compile(
    r"\bLoadScene\(\d+\s+'([^']+)',\s*mode=(?:Single|Additive)\)\s*->\s*handle\s+\d+"
)
_BRACKET_FRAME_RE = re.compile(r"\[frame\s+(\d+)\]")
_BENCH_SCENE_ARROW_FRAME_RE = re.compile(
    r"\bRUB_BENCH_FIGHT\s+scene\s+\S*\s*->\s*(\S+)(?:\s+at\s+f=(\d+))?"
)
_RUB_PERF_PHASES_LINE_RE = re.compile(r"\bRUB_PERF_PHASES\s+([^\r\n]+)")
_RUB_PERF_SUMMARY_LINE_RE = re.compile(r"\bRUB_PERF_SUMMARY\s+([^\r\n]+)")
_SUMMARY_PHASE_ENTRY_RE = re.compile(
    r"^(p\d+)\(([^()\s]+)\)\s+fps=([0-9]+(?:\.[0-9]+)?)\s+p99=([0-9]+(?:\.[0-9]+)?)$"
)
_SUMMARY_STATE_BLOCK_RE = re.compile(r"\b(ON|OFF)\(([^)\r\n]*)\)")
_SUMMARY_STATE_OPEN_RE = re.compile(r"\b(?:ON|OFF)\(")
_LOG_LINE_PREFIX_RE = re.compile(r"^(?:[IWEF]\s+\S+|\[[IWEF]\]|RESULT\s+exit\b)")
# Narrowly-matched benign fresh-sandbox / test-harness error lines (never mask genuine runtime bugs):
# 1) Fresh empty sandbox save directory (--clear-saves): DataSaver primary read falls back cleanly when
#    save<N>/GameData.json does not exist yet (never matches save failures or .bak / other files).
_BENIGN_DATASAVER_MISSING_RE = re.compile(
    r"^E\s+Debug\s+\[DataSaver\]\s+讀取 GameData 主檔失敗，改讀備份："
    r"System\.IO\.(?:DirectoryNotFoundException|FileNotFoundException):\s*"
    r"(?:Could not find file|Could not find a part of the path)\s+"
    r"'[^'\r\n]*[/\\]save\d+[/\\]GameData\.json'\.?\s*$"
)
# 2) RubFightBench early GameStartup warp (f<=20, strictly before target scene load, preceded by
#    ActiveScene Name :GameStartup, with empty or ObjectPooler-only managed stack).
_BENIGN_BENCH_OBJECT_POOLER_RE = re.compile(
    r"^E\s+managed\s+exception in ObjectPooler\.Start \[frame (\d+) ObjectPooler\.Start\]:\s*"
    r"System\.NullReferenceException:\s*Object reference not set to an instance of an object\.\s*$"
)
_GAMESTARTUP_POOLER_CTX = "Try to load object pool by ActiveScene Name :GameStartup"
_MANAGED_STACK_HEADER_RE = re.compile(r"^E\s+managed\s+managed stack:\s*$")
_OBJECT_POOLER_STACK_FRAME_RE = re.compile(r"^(?:at\s+)?ObjectPooler\.")
_BENIGN_BENCH_POOLER_MAX_FRAME = 20
_STARTUP_TRANSITION_SCENES = frozenset({"GameStartup", "SceneTransition", "Startup", "TitleMenu"})
_RUN_ARTIFACT_NAMES = (
    "radical.log",
    "frames.tsv",
    "perf.txt",
    "stdout.txt",
    "icall-report.txt",
    "run.txt",
)
_REST_SCREEN_OFF_CODE = (
    "import importlib.util, sys\n"
    "spec = importlib.util.spec_from_file_location('device', sys.argv[1])\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
    "c = mod.Console(sys.argv[2], screen='off')\n"
    "try:\n"
    "    c.cmd('nosleep on; screen off', timeout=5)\n"
    "finally:\n"
    "    c.close()\n"
)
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
    target_mode: str = "vita",
    phase_seconds_override: float | None = None,
    transition_seconds: float | None = None,
    death_seconds_override: int | None = None,
) -> dict[str, str]:
    """Return the scene-specific RADICAL_GAME_* test-harness env vars for a SceneSpec."""
    trans_sec = DEFAULT_TRANSITION_SECONDS if transition_seconds is None else transition_seconds
    env: dict[str, str] = {}
    if spec.driver == "bench_phases":
        if phase_seconds_override is not None:
            phases_val = f"{phase_seconds_override:g}:{trans_sec:g}"
        else:
            phases_val = spec.bench_phases or f"{DEFAULT_PHASE_SECONDS:g}:{trans_sec:g}"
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
        # Do NOT set RADICAL_GAME_WARP_QUIT_AFTER: VitaAbHarness would quit ~600 frames after load
        # (around f1400), before traversal.txt movement at f1560-2100. Run cleanly to --frames.
    else:
        raise ValueError(f"unsupported driver {spec.driver!r} for scene {spec.scene}")

    extras = spec.pc_extra_env if (target_mode == "pc" and spec.pc_extra_env) else spec.extra_env
    for k, v in extras:
        env[k] = v
    return env


def _effective_scene_frames(spec: SceneSpec, *, mode: str, max_frames: int | None) -> int:
    base = spec.pc_frames if (mode == "pc" and spec.pc_frames is not None) else spec.frames
    frames = min(base, max_frames) if max_frames is not None else base
    if frames <= 0:
        raise ValueError(f"--frames must be positive, got {frames}")
    return frames


def build_pc_scene_env(
    spec: SceneSpec,
    repo_root: Path,
    work_dir: Path,
    *,
    shader_cache: Path | None = None,
    phase_seconds_override: float | None = None,
    transition_seconds: float | None = None,
    death_seconds_override: int | None = None,
) -> tuple[dict[str, str], bool]:
    """Build headless PC Vita-emulated environment reusing preflight_sweep.build_vita_emulated_env.

    Resolves all paths to absolute paths so preflight_sweep's chdir(work_dir) never breaks relative paths.
    """
    repo_abs = repo_root.resolve()
    work_abs = work_dir.resolve()
    cache_abs = shader_cache.resolve() if shader_cache is not None else None
    pad_path = (repo_abs / spec.pad_script).resolve() if spec.pad_script else None
    if pad_path is not None and not pad_path.is_file():
        raise ValueError(f"missing pad script for {spec.scene}: {pad_path}")

    route_spec: dict[str, Any] = {
        "name": f"sweep:{spec.scene}",
        "kind": "bench" if spec.driver == "bench_phases" else "route",
        "scene": spec.scene,
        "pad_script": pad_path if spec.driver == "bench_phases" else None,
        "input_path": None,
        "calls_path": None,
        "frames": _effective_scene_frames(spec, mode="pc", max_frames=None),
    }
    driver_env = scene_driver_env(
        spec,
        target_mode="pc",
        phase_seconds_override=phase_seconds_override,
        transition_seconds=transition_seconds,
        death_seconds_override=death_seconds_override,
    )
    env, gpu_cost_on = ps.build_vita_emulated_env(
        repo_abs,
        route_spec,
        shader_cache=cache_abs,
        vita_emulated=True,
        bench_phases=driver_env.get("RADICAL_GAME_BENCH_PHASES", "30:5"),
        work_dir=work_abs,
    )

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
    # Enforce headless silent PC rules (AGENTS.md) and enable FMOD trace only on PC.
    env["RADICAL_WINDOW"] = "hidden"
    env["RADICAL_AUDIO"] = "null"
    env["RADICAL_FIXED_DT"] = "50"
    env["RUBINITE_FMOD_TRACE"] = "1"

    if pad_path is not None and spec.driver != "bench_phases":
        script = (work_abs / "bench-input.txt").resolve()
        work_abs.mkdir(parents=True, exist_ok=True)
        script.write_text(
            'frame -1 connect joystick1 "PS Vita"\n' + pad_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        env["RADICAL_INPUT_SCRIPT"] = str(script)

    return env, gpu_cost_on


def _validate_vita_env_item(item: str) -> None:
    if "=" not in item:
        raise ValueError(f"invalid --env value {item!r}: expected RADICAL_NAME=VALUE")
    k, v = item.split("=", 1)
    if k.strip() == "RADICAL_VITA_SCREEN" and v.strip().lower() != "off":
        raise ValueError("refusing RADICAL_VITA_SCREEN override in --mode vita (sweep enforces --screen off)")
    if not _VITA_ENV_RE.fullmatch(item) or item.startswith(_VITA_FORBIDDEN_ENV_PREFIXES):
        raise ValueError(
            f"invalid --env for PS Vita run.py (must match RADICAL_* and exclude "
            f"RADICAL_RUN_ID/RADICAL_INPUT_SCRIPT/RADICAL_SAVE_ROOT): {item!r}"
        )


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
    transition_seconds: float | None = None,
    death_seconds_override: int | None = None,
    max_frames: int | None = None,
    extra_env: list[str] | None = None,
) -> list[str]:
    """Build lock.py + run.py command for a single real PS Vita scene run (--screen off, sandboxed saves).

    Note: run.py only accepts RADICAL_* keys in --env; RUBINITE_* keys are never passed here.
    """
    clean_host = (host or "").strip()
    if not clean_host:
        raise ValueError("--host is required in --mode vita (no default host is permitted)")
    if deploy not in VALID_DEPLOY_MODES:
        raise ValueError(f"invalid --deploy {deploy!r} (valid: {', '.join(VALID_DEPLOY_MODES)})")

    rad_abs = radical_root.resolve()
    repo_abs = repo_root.resolve()
    vpk_abs = vpk.resolve()
    out_abs = scene_out.resolve()

    lock_py = rad_abs / "tools" / "vita-console" / "lock.py"
    run_py = rad_abs / "tools" / "vita-console" / "run.py"
    frames = _effective_scene_frames(spec, mode="vita", max_frames=max_frames)

    driver_env = scene_driver_env(
        spec,
        target_mode="vita",
        phase_seconds_override=phase_seconds_override,
        transition_seconds=transition_seconds,
        death_seconds_override=death_seconds_override,
    )
    run_envs: list[str] = ["RADICAL_FIXED_DT=50"]
    for k, v in driver_env.items():
        item = f"{k}={v}"
        _validate_vita_env_item(item)
        run_envs.append(item)
    for item in extra_env or []:
        _validate_vita_env_item(item)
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
        str(vpk_abs),
        "--out",
        str(out_abs),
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
        pad_path = (repo_abs / spec.pad_script).resolve()
        if not pad_path.is_file():
            raise ValueError(f"missing pad script for {spec.scene}: {pad_path}")
        cmd.extend(["--input", str(pad_path)])
    for kv in run_envs:
        cmd.extend(["--env", kv])
    return cmd


def _load_vita_device_module(radical_root: Path):
    device_py = radical_root.resolve() / "tools" / "vita-console" / "device.py"
    if not device_py.is_file():
        raise ValueError(f"missing Radical console device helper: {device_py}")
    return _load_module("radical_vita_device", device_py)


def _call_wrapper_env(dev: Any, host: str) -> dict[str, str]:
    """Invoke device.wrapper_env(host), converting device.Failed into fail-closed ValueError."""
    failed_cls = getattr(dev, "Failed", None)
    try:
        return dev.wrapper_env(host)
    except Exception as exc:
        if (failed_cls is not None and isinstance(exc, failed_cls)) or type(exc).__name__ == "Failed":
            raise ValueError(f"console host/lock validation failed for {host!r}: {exc}") from None
        raise


def rest_vita_console(
    host: str,
    radical_root: Path,
    *,
    lock_wait: int = 120,
    holder: str = "whole-game-sweep",
    device_mod: Any = None,
) -> int:
    """Rest the Vita console display off (`nosleep on; screen off`) under the host's own lock.

    Calls `Console.cmd('nosleep on; screen off')` directly (not best-effort `Console.rest()`, which
    swallows connection/command failures) so any failure exits non-zero and surfaces in sweep_errors.
    """
    clean_host = (host or "").strip()
    if not clean_host:
        return 2
    rad_abs = radical_root.resolve()
    dev = device_mod if device_mod is not None else _load_vita_device_module(rad_abs)
    lock_py = rad_abs / "tools" / "vita-console" / "lock.py"
    device_py = rad_abs / "tools" / "vita-console" / "device.py"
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
        _REST_SCREEN_OFF_CODE,
        str(device_py),
        clean_host,
    ]
    env = _call_wrapper_env(dev, clean_host)
    creationflags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    proc = subprocess.run(cmd, env=env, creationflags=creationflags, timeout=max(30, lock_wait + 30))
    return int(proc.returncode)


# ====================================================================================================
# Strict Run Discovery, Completion Validation, & Resume Support
# ====================================================================================================


def _has_any_run_artifact(d: Path) -> bool:
    return any((d / name).is_file() for name in _RUN_ARTIFACT_NAMES)


def _dir_latest_mtime(d: Path) -> float:
    art_mtimes = [(d / name).stat().st_mtime for name in _RUN_ARTIFACT_NAMES if (d / name).is_file()]
    if art_mtimes:
        return max(art_mtimes)
    return d.stat().st_mtime


def locate_scene_run_dir(
    scene_dir: Path,
    *,
    ignore_names: set[str] | None = None,
) -> Path | None:
    """Select the newest run attempt directory FIRST (including flat dir and crashed/partial subdirs).

    Compares the flat scene directory (if it directly holds run artifacts) alongside child run
    subdirectories by `(latest_artifact_mtime, name)` so a newer crashed subdir is NEVER shadowed
    by an older flat run or older passing subdir.
    """
    if not scene_dir.is_dir():
        return None

    cands: list[Path] = []
    seen: set[Path] = set()
    if not ignore_names and ((scene_dir / "radical.log").is_file() or (scene_dir / "frames.tsv").is_file()):
        seen.add(scene_dir)
        cands.append(scene_dir)

    for child in scene_dir.iterdir():
        if ignore_names and child.name in ignore_names:
            continue
        if not child.is_dir():
            continue
        if child.name == "run" or child.name.endswith("-console") or _has_any_run_artifact(child):
            if child not in seen:
                seen.add(child)
                cands.append(child)
        else:
            for art in ("radical.log", "frames.tsv"):
                for found in child.rglob(art):
                    parent = found.parent
                    if parent not in seen:
                        seen.add(parent)
                        cands.append(parent)
    if not cands:
        return None
    cands.sort(key=lambda p: (_dir_latest_mtime(p), p.name), reverse=True)
    return cands[0]


def _extract_logged_scenes(log_text: str) -> dict[str, set[str]]:
    """Extract scene requests vs actual scene load evidence from radical.log."""
    bench_init = set(_BENCH_INIT_SCENE_RE.findall(log_text))
    bench_phases = set(_BENCH_PHASES_DONE_RE.findall(log_text))
    bench_summary = set(_BENCH_SUMMARY_RE.findall(log_text))
    qual_warp = set(_QUAL_WARP_RE.findall(log_text))
    sb_end = {m.group(1) for m in _SCOREBOARD_END_RE.finditer(log_text)}
    seg_scenes: set[str] = set()
    for line in log_text.splitlines():
        m = _NONPHASE_SEG_RE.search(line)
        if not m:
            continue
        kv = dict(t.split("=", 1) for t in m.group(1).split() if "=" in t)
        if "scene" in kv:
            seg_scenes.add(kv["scene"])
    actual_loads: set[str] = set()
    actual_loads.update(_ENGINE_LOAD_SCENE_RE.findall(log_text))
    actual_loads.update(_MEM_SCENE_LOADED_RE.findall(log_text))
    actual_loads.update(_RUB_RT_UI_SCENE_RE.findall(log_text))
    actual_loads.update(_BENCH_SCENE_ARROW_RE.findall(log_text))
    actual_loads.update(sb_end)
    return {
        "bench_init": bench_init,
        "bench_phases": bench_phases,
        "bench_summary": bench_summary,
        "qual_warp": qual_warp,
        "scoreboard_end": sb_end,
        "seg_scenes": seg_scenes,
        "actual_loads": actual_loads,
    }


def _parse_phase_segments_safe(log_text: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse RUB_PERF_SEG cut=phases lines safely without raising KeyError/ValueError on malformed lines."""
    segs: list[dict[str, Any]] = []
    for lineno, line in enumerate(log_text.splitlines(), 1):
        m = bp.SEG_RE.search(line)
        if not m or "cut=phases" not in m.group(1):
            continue
        kv: dict[str, Any] = dict(t.split("=", 1) for t in m.group(1).split() if "=" in t)
        raw_frames = kv.get("frames")
        if not isinstance(raw_frames, str) or "-" not in raw_frames:
            return [], f"malformed phase segment at line {lineno}: missing/invalid frames=LO-HI"
        parts = raw_frames.split("-")
        if len(parts) != 2:
            return [], f"malformed phase segment at line {lineno}: invalid frames={raw_frames!r}"
        try:
            lo, hi = int(parts[0]), int(parts[1])
        except ValueError:
            return [], f"malformed phase segment at line {lineno}: non-integer frames={raw_frames!r}"
        if lo < 0 or hi <= lo:
            return [], f"malformed phase segment at line {lineno}: invalid frame bounds {lo}-{hi}"
        raw_n = kv.get("n")
        if raw_n is not None:
            try:
                n_val = int(raw_n)
            except ValueError:
                return [], f"malformed phase segment at line {lineno}: non-integer n={raw_n!r}"
            if n_val <= 0:
                return [], f"malformed phase segment at line {lineno}: non-positive n={n_val}"
            kv["n_int"] = n_val
        else:
            kv["n_int"] = None
        kv["lo"], kv["hi"] = lo, hi
        kv["lineno"] = lineno
        segs.append(kv)
    return segs, None


def _parse_phases_summary_safe(log_text: str, scene: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse RUB_PERF_PHASES summary line for `scene` strictly, failing closed on truncation,
    malformed entries, or duplicate header/phase fields."""
    matches: list[dict[str, Any]] = []
    for lineno, line in enumerate(log_text.splitlines(), 1):
        m = _RUB_PERF_PHASES_LINE_RE.search(line)
        if not m:
            continue
        body = m.group(1)
        head, *rest = body.split("|")
        seen_keys: dict[str, list[str]] = {}
        for tok in head.split():
            if "=" not in tok:
                continue
            k, v = tok.split("=", 1)
            seen_keys.setdefault(k, []).append(v)
        scene_vals = seen_keys.get("scene", [])
        if scene not in scene_vals:
            continue
        dup_hkeys = [k for k, vals in seen_keys.items() if len(vals) > 1]
        if dup_hkeys:
            return None, f"duplicate header key(s) {', '.join(dup_hkeys)} in RUB_PERF_PHASES at line {lineno}"
        parsed: dict[str, Any] = {"lineno": lineno, "scene": scene, "has_phase_list": True}
        for key in ("phases", "segments", "n"):
            vals = seen_keys.get(key, [])
            if not vals:
                return None, f"incomplete RUB_PERF_PHASES at line {lineno}: missing {key}="
            raw = vals[0]
            try:
                val = int(raw)
            except ValueError:
                return None, f"malformed RUB_PERF_PHASES at line {lineno}: non-integer {key}={raw!r}"
            if val <= 0:
                return None, f"malformed RUB_PERF_PHASES at line {lineno}: non-positive {key}={val}"
            parsed[key] = val
        if not rest:
            return None, f"incomplete/truncated RUB_PERF_PHASES at line {lineno}: missing '| p1(...)' phase list"
        listed_phases: list[str] = []
        for part in rest:
            entry = part.strip()
            pm = _SUMMARY_PHASE_ENTRY_RE.fullmatch(entry)
            if not pm:
                return None, f"malformed/truncated RUB_PERF_PHASES phase entry at line {lineno}: {entry!r}"
            pname = pm.group(1)
            if pname in listed_phases:
                return None, f"duplicate phase {pname} in RUB_PERF_PHASES at line {lineno}"
            listed_phases.append(pname)
        parsed["listed_phases"] = listed_phases
        matches.append(parsed)
    if not matches:
        return None, None
    if len(matches) > 1:
        return None, f"duplicate RUB_PERF_PHASES summary lines for {scene} ({len(matches)} found)"
    return matches[0], None


def _parse_walk_segments_safe(log_text: str, scene: str) -> tuple[list[dict[str, Any]], str | None]:
    """Parse non-phase RUB_PERF_SEG lines for bench_walk scenes safely."""
    segs: list[dict[str, Any]] = []
    for lineno, line in enumerate(log_text.splitlines(), 1):
        m = _NONPHASE_SEG_RE.search(line)
        if not m or "cut=phases" in m.group(1):
            continue
        kv: dict[str, Any] = dict(t.split("=", 1) for t in m.group(1).split() if "=" in t)
        if kv.get("scene") != scene:
            continue
        raw_f = kv.get("frames", "")
        parts = raw_f.split("-")
        if len(parts) != 2:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: frames={raw_f!r}"
        try:
            lo, hi = int(parts[0]), int(parts[1])
        except ValueError:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: frames={raw_f!r}"
        if lo < 0 or hi <= lo:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: invalid bounds {lo}-{hi}"
        raw_n = kv.get("n")
        if raw_n is None:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: missing n="
        try:
            n_val = int(raw_n)
        except ValueError:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: non-integer n={raw_n!r}"
        if n_val <= 0:
            return [], f"malformed bench_walk RUB_PERF_SEG at line {lineno}: non-positive n={n_val}"
        kv["lo"], kv["hi"], kv["n_int"] = lo, hi, n_val
        kv["lineno"] = lineno
        segs.append(kv)
    return segs, None


def _parse_walk_summary_safe(log_text: str, scene: str) -> tuple[dict[str, int] | None, str | None]:
    """Parse RUB_PERF_SUMMARY ON(n=...) / OFF(n=...) totals for `scene` safely, failing closed on duplicates or malformed blocks."""
    found: list[dict[str, int]] = []
    for lineno, line in enumerate(log_text.splitlines(), 1):
        m = _RUB_PERF_SUMMARY_LINE_RE.search(line)
        if not m:
            continue
        body = m.group(1)
        head_only = _SUMMARY_STATE_BLOCK_RE.sub("", body)
        hkeys: dict[str, list[str]] = {}
        for tok in head_only.split():
            if "=" in tok and "(" not in tok:
                hk, hv = tok.split("=", 1)
                hkeys.setdefault(hk, []).append(hv)
        if scene not in hkeys.get("scene", []):
            continue
        dup_whkeys = [hk for hk, hvals in hkeys.items() if len(hvals) > 1]
        if dup_whkeys:
            return None, f"duplicate header key(s) {', '.join(dup_whkeys)} in RUB_PERF_SUMMARY at line {lineno} for {scene}"
        open_cnt = len(_SUMMARY_STATE_OPEN_RE.findall(body))
        blocks = list(_SUMMARY_STATE_BLOCK_RE.finditer(body))
        if len(blocks) != open_cnt or not blocks:
            return None, f"malformed/truncated RUB_PERF_SUMMARY state block at line {lineno} for {scene}"
        counts: dict[str, int] = {}
        for bm in blocks:
            st_key = bm.group(1)
            st_body = bm.group(2)
            if st_key in counts:
                return None, f"duplicate {st_key}(...) block in RUB_PERF_SUMMARY at line {lineno} for {scene}"
            block_keys: dict[str, list[str]] = {}
            for tok in st_body.split():
                if "=" not in tok:
                    return (
                        None,
                        f"malformed token {tok!r} in {st_key}(...) RUB_PERF_SUMMARY at line {lineno} for {scene}",
                    )
                bk, bv = tok.split("=", 1)
                block_keys.setdefault(bk, []).append(bv)
            dup_bkeys = [bk for bk, bvals in block_keys.items() if len(bvals) > 1]
            if dup_bkeys:
                return (
                    None,
                    f"duplicate key(s) {', '.join(dup_bkeys)} in {st_key}(...) RUB_PERF_SUMMARY "
                    f"at line {lineno} for {scene}",
                )
            n_vals = block_keys.get("n", [])
            if len(n_vals) != 1 or not re.fullmatch(r"\d+", n_vals[0]):
                return (
                    None,
                    f"malformed/missing n= in {st_key}(...) RUB_PERF_SUMMARY at line {lineno} for {scene}",
                )
            n_val = int(n_vals[0])
            if n_val <= 0:
                return None, f"non-positive {st_key}(n={n_val}) in RUB_PERF_SUMMARY at line {lineno} for {scene}"
            counts[st_key] = n_val
        found.append(counts)
    if not found:
        return None, None
    if len(found) > 1:
        return None, f"duplicate RUB_PERF_SUMMARY lines for {scene} ({len(found)} found)"
    return found[0], None


def _is_death_left_teardown_frame(seg: dict[str, Any], log_text: str) -> bool:
    """Return True iff `seg` is a `death` (`state=left`) segment whose final frame `hi-1` is an
    uncounted SceneTransition / Application.Quit(0) teardown frame (`hi - lo == n + 1` plus positive
    log evidence with exact numeric boundaries on that terminal frame). Never trims a real gameplay frame."""
    if seg.get("kind") != "death" or seg.get("state") != "left":
        return False
    lo, hi = seg["lo"], seg["hi"]
    n_val = seg.get("n_int")
    if n_val is None or hi - 1 <= lo or (hi - lo) != n_val + 1:
        return False
    term_f = hi - 1
    if (
        re.search(rf"Application\.Quit\(0\)\s+\[frame\s+(?<!\d){term_f}(?!\d)\b", log_text)
        or re.search(rf"stopping after frame\s+(?<!\d){term_f}(?!\d)\b", log_text)
        or re.search(rf"RUB_BENCH_PHASE\s+death:\s+the level left for\s+\S+\s+at\s+f=(?<!\d){hi}(?!\d)\b", log_text)
    ):
        return True
    return False


def _find_target_scene_first_load(
    log_lines: list[str],
    scene: str,
) -> tuple[int | None, int | None]:
    """Return (1-based lineno, optional 0-based load frame) of the first load/entry of `scene`."""
    first_line: int | None = None
    first_frame: int | None = None
    for idx, line in enumerate(log_lines, 1):
        m = _ENGINE_LOAD_FRAME_RE.search(line)
        if m and m.group(1) == scene:
            first_line = idx if first_line is None else min(first_line, idx)
            fm = _BRACKET_FRAME_RE.search(line[m.end():])
            if fm is not None:
                fr = int(fm.group(1))
                first_frame = fr if first_frame is None else min(first_frame, fr)
            continue
        m_arrow = _BENCH_SCENE_ARROW_FRAME_RE.search(line)
        if m_arrow and m_arrow.group(1) == scene:
            first_line = idx if first_line is None else min(first_line, idx)
            if m_arrow.group(2) is not None:
                # RUB_BENCH_FIGHT logs 1-based Time.frameCount; convert to 0-based engine frame.
                fr = max(0, int(m_arrow.group(2)) - 1)
                first_frame = fr if first_frame is None else min(first_frame, fr)
            continue
        m2 = _MEM_SCENE_LOADED_RE.search(line)
        if m2 and m2.group(1) == scene:
            first_line = idx if first_line is None else min(first_line, idx)
            continue
        m3 = _RUB_RT_UI_SCENE_RE.search(line)
        if m3 and m3.group(1) == scene:
            first_line = idx if first_line is None else min(first_line, idx)
    return first_line, first_frame


def _is_benign_object_pooler_startup_nre(
    lineno: int,
    err_frame: int,
    log_lines: list[str],
    target_load_line: int | None,
    target_load_frame: int | None,
) -> bool:
    """Strictly verify a frame<=20 ObjectPooler.Start NRE occurred during GameStartup pre-load
    (before target scene load, preceded by ActiveScene Name :GameStartup, with empty or
    ObjectPooler-only managed stack frames)."""
    if err_frame > _BENIGN_BENCH_POOLER_MAX_FRAME:
        return False
    if lineno < 1 or lineno > len(log_lines):
        return False
    if target_load_line is not None and lineno >= target_load_line:
        return False
    if target_load_frame is not None and err_frame >= target_load_frame:
        return False

    ctx_lo = max(0, lineno - 4)
    if not any(_GAMESTARTUP_POOLER_CTX in log_lines[i] for i in range(ctx_lo, lineno - 1)):
        return False

    # Inspect managed stack lines immediately following the exception line.
    idx = lineno  # 0-based index of the line immediately after `lineno`
    if idx < len(log_lines) and _MANAGED_STACK_HEADER_RE.match(log_lines[idx]):
        idx += 1
        saw_stack_line = False
        while idx < len(log_lines):
            nxt = log_lines[idx]
            if not nxt.strip() or _LOG_LINE_PREFIX_RE.match(nxt):
                break
            saw_stack_line = True
            s = nxt.strip()
            if s != "(empty)" and not _OBJECT_POOLER_STACK_FRAME_RE.match(s):
                return False
            idx += 1
        return saw_stack_line

    # If no `E managed    managed stack:` header follows, still reject if any non-ObjectPooler
    # indented stack line immediately follows.
    while idx < len(log_lines):
        nxt = log_lines[idx]
        if not nxt.strip() or _LOG_LINE_PREFIX_RE.match(nxt):
            break
        s = nxt.strip()
        if s != "(empty)" and not _OBJECT_POOLER_STACK_FRAME_RE.match(s):
            return False
        idx += 1
    return True


def classify_runtime_errors(
    runtime_errors: list[dict[str, Any]],
    *,
    driver: str,
    scene: str | None = None,
    log_lines: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split radical.log runtime_errors into (genuine_errors, ignored_benign_errors).

    Only narrowly-matched, documented fresh-sandbox / harness startup lines are ignored:
      1. [DataSaver] primary read fallback (`讀取 GameData 主檔失敗，改讀備份：`) for missing
         `save<N>/GameData.json` (DirectoryNotFoundException / FileNotFoundException) in a fresh
         `--clear-saves` sandbox. Never matches write/save failures or `.bak` / other files.
      2. RubFightBench early GameStartup warp `ObjectPooler.Start` NRE at `frame <= 20` strictly
         BEFORE the target scene loads, preceded by `Try to load object pool by ActiveScene Name :GameStartup`,
         and whose following managed stack is `(empty)` or strictly inside `ObjectPooler.*`
         (plus its paired `E managed    managed stack:` header line).
    Every other E/F line or exception remains a genuine runtime error.
    """
    genuine: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    allow_bench_pooler = driver in ("bench_phases", "bench_walk") and log_lines is not None
    target_load_line: int | None = None
    target_load_frame: int | None = None
    if allow_bench_pooler and scene and log_lines is not None:
        target_load_line, target_load_frame = _find_target_scene_first_load(log_lines, scene)
    prev_pooler_line: int | None = None

    for item in runtime_errors:
        lineno = int(item.get("line", -1))
        text = str(item.get("text", ""))
        full_text = (
            log_lines[lineno - 1]
            if (log_lines is not None and 1 <= lineno <= len(log_lines))
            else text
        )
        if _BENIGN_DATASAVER_MISSING_RE.match(full_text):
            ignored.append({"line": lineno, "text": text, "reason": "fresh_sandbox_missing_gamedata"})
            prev_pooler_line = None
            continue
        if allow_bench_pooler and log_lines is not None:
            m_pool = _BENIGN_BENCH_OBJECT_POOLER_RE.match(full_text)
            if m_pool and _is_benign_object_pooler_startup_nre(
                lineno,
                int(m_pool.group(1)),
                log_lines,
                target_load_line,
                target_load_frame,
            ):
                ignored.append({"line": lineno, "text": text, "reason": "bench_gamestartup_object_pooler"})
                prev_pooler_line = lineno
                continue
            if prev_pooler_line is not None and lineno == prev_pooler_line + 1 and _MANAGED_STACK_HEADER_RE.match(full_text):
                ignored.append({"line": lineno, "text": text, "reason": "bench_gamestartup_object_pooler_stack"})
                prev_pooler_line = None
                continue
        prev_pooler_line = None
        genuine.append(item)

    return genuine, ignored


def _detect_telemetry_is_vita(
    run_dir: Path,
    rows: list[dict[str, float]],
    log_text: str,
) -> bool:
    first_keys = set(rows[0].keys()) if rows else set()
    if {"disp_missed", "cdram_used_mib", "gpu_wait_ms", "kernel_cdram_free_mib"} & first_keys:
        return True
    if run_dir.name.endswith("-console"):
        return True
    return bool(_RESULT_EXIT_RE.search(log_text))


def _check_segment_frame_coverage(
    rows: list[dict[str, float]],
    lo: int,
    hi: int,
    label: str,
) -> str | None:
    """Verify frames.tsv completely and contiguously covers every integer frame in [lo, hi)."""
    expected = hi - lo
    sel = [int(r["frame"]) for r in rows if lo <= int(r["frame"]) < hi]
    if not sel:
        return f"frames.tsv has 0 rows covering {label} range {lo}-{hi}"
    if sel[0] != lo or sel[-1] != hi - 1:
        return (
            f"frames.tsv truncated for {label} range {lo}-{hi} "
            f"(covered {sel[0]}-{sel[-1]}, {len(sel)}/{expected} rows)"
        )
    if len(sel) != expected:
        return (
            f"frames.tsv sparse/incomplete for {label} range {lo}-{hi} "
            f"({len(sel)}/{expected} rows, need all {expected} contiguous frames)"
        )
    return None


def validate_completed_run(
    spec: SceneSpec,
    run_dir: Path,
    *,
    is_vita: bool | None = None,
    expected_min_frame: int | None = None,
    window_frames: int = 50,
    warmup_frames: int = 10,
) -> tuple[bool, str]:
    """Strictly verify a run directory is valid, complete, matches spec.scene, platform, and dense frame coverage.

    - Enforces platform match when is_vita is specified (PC rejects Vita telemetry; Vita requires RESULT exit 0).
    - Rejects ANY non-zero RESULT exit line anywhere in radical.log.
    - Desktop PC runs do NOT emit `RESULT exit 0`, so they are validated via clean frames.tsv,
      absence of `RESULT exit != 0` / fatal `F` lines, actual scene load, and dense driver completion markers.
    """
    frames_path = run_dir / "frames.tsv"
    log_path = run_dir / "radical.log"
    if not frames_path.is_file() or not log_path.is_file():
        return False, f"missing frames.tsv or radical.log in {run_dir}"

    try:
        rows = ps.parse_frames_tsv(frames_path)
    except ValueError as exc:
        return False, f"invalid frames.tsv: {exc}"

    try:
        ps.parse_radical_log_telemetry(log_path)
    except ValueError as exc:
        return False, f"invalid radical.log: {exc}"

    eval_rows = [r for r in rows if int(r["frame"]) >= warmup_frames]
    if len(eval_rows) < window_frames:
        return (
            False,
            f"insufficient frames ({len(eval_rows)} after warmup={warmup_frames}, need >= {window_frames})",
        )

    text = log_path.read_text(encoding="utf-8", errors="replace")
    detected_vita = _detect_telemetry_is_vita(run_dir, rows, text)
    if is_vita is False and detected_vita:
        return False, f"platform mismatch: expected PC telemetry for {spec.scene}, found Vita console telemetry"
    if is_vita is True and not detected_vita:
        return False, f"platform mismatch: expected Vita console telemetry for {spec.scene}, found PC telemetry"

    res_codes = _RESULT_EXIT_RE.findall(text)
    bad_codes = [c for c in res_codes if c != "0"]
    if bad_codes:
        return False, f"radical.log contains non-zero RESULT exit {bad_codes[0]} (expected only 0)"
    if (is_vita is True or detected_vita) and not res_codes:
        return False, "Vita radical.log missing terminal RESULT exit 0 line"
    if _FATAL_LOG_LINE_RE.search(text):
        return False, "radical.log contains fatal (F) error line"

    first_frame = int(rows[0]["frame"])
    last_frame = int(rows[-1]["frame"])
    if expected_min_frame is not None:
        min_needed_rows = max(window_frames, int(expected_min_frame * 0.8))
        if last_frame < expected_min_frame - 5 or len(rows) < min_needed_rows:
            return (
                False,
                f"frames.tsv does not cover claimed {expected_min_frame} frames "
                f"(last_frame={last_frame}, rows={len(rows)})",
            )

    scenes_seen = _extract_logged_scenes(text)
    explicit_targets = (
        scenes_seen["bench_init"]
        | scenes_seen["bench_phases"]
        | scenes_seen["bench_summary"]
        | scenes_seen["qual_warp"]
        | scenes_seen["scoreboard_end"]
        | scenes_seen["seg_scenes"]
    )
    wrong_targets = sorted(s for s in explicit_targets if s != spec.scene)
    if wrong_targets:
        return False, f"scene mismatch: expected {spec.scene}, log recorded {', '.join(wrong_targets)}"

    actual_loads = scenes_seen["actual_loads"]
    if spec.scene not in actual_loads:
        loaded_desc = ", ".join(sorted(actual_loads)) if actual_loads else "none"
        return False, f"missing actual scene load evidence for {spec.scene} (loaded: {loaded_desc})"

    unexpected_loads = sorted(
        s for s in actual_loads if s != spec.scene and s not in _STARTUP_TRANSITION_SCENES
    )
    if unexpected_loads:
        return False, f"unexpected scene(s) loaded during {spec.scene}: {', '.join(unexpected_loads)}"

    if spec.driver == "bench_phases":
        if spec.scene not in scenes_seen["bench_init"] and spec.scene not in scenes_seen["bench_phases"]:
            return False, f"missing RubFightBench scene identity for {spec.scene}"
        if spec.scene not in scenes_seen["bench_phases"]:
            return False, f"incomplete phase bench: missing RUB_PERF_PHASES scene={spec.scene}"
        segs, seg_err = _parse_phase_segments_safe(text)
        if seg_err is not None:
            return False, seg_err
        scene_segs = [s for s in segs if s.get("scene") == spec.scene]
        fight_segs = [s for s in scene_segs if s.get("kind") == "phase"]
        if not fight_segs:
            return False, f"incomplete phase bench: no completed fight phase segment (kind=phase) for {spec.scene}"
        # Verify dense frame coverage for EVERY claimed segment (phase, transition, AND death).
        for seg in scene_segs:
            seg_label = f"{seg.get('kind', 'seg')} {seg.get('phase', '?')}"
            cov_err = _check_segment_frame_coverage(rows, seg["lo"], seg["hi"], seg_label)
            if cov_err is not None:
                return False, cov_err

        summary, sum_err = _parse_phases_summary_safe(text, spec.scene)
        if sum_err is not None:
            return False, sum_err
        if summary is None:
            return False, f"incomplete phase bench: missing RUB_PERF_PHASES scene={spec.scene}"

        seen_identities: set[tuple[str, str]] = set()
        prev_hi: int | None = None
        prev_seg_idx = 0
        total_seg_n = 0
        for seg in scene_segs:
            kind = str(seg.get("kind", ""))
            phase = str(seg.get("phase", ""))
            if kind not in ("transition", "phase", "death") or not phase:
                return False, f"invalid phase segment identity kind={kind!r} phase={phase!r} for {spec.scene}"
            ident = (kind, phase)
            if ident in seen_identities:
                return False, f"duplicate phase segment {kind} {phase} for {spec.scene}"
            seen_identities.add(ident)
            if prev_hi is not None and seg["lo"] < prev_hi:
                return (
                    False,
                    f"misordered/overlapping phase segment {kind} {phase} ({seg['lo']}-{seg['hi']} < prev end {prev_hi})",
                )
            prev_hi = seg["hi"]
            raw_seg_idx = seg.get("seg")
            if raw_seg_idx is not None:
                try:
                    seg_idx = int(raw_seg_idx)
                except ValueError:
                    return False, f"malformed phase segment index seg={raw_seg_idx!r} for {spec.scene}"
                if seg_idx != prev_seg_idx + 1:
                    return (
                        False,
                        f"non-consecutive phase segment index seg={seg_idx} (expected {prev_seg_idx + 1}) for {spec.scene}",
                    )
                prev_seg_idx = seg_idx
            n_val = seg.get("n_int")
            if n_val is None:
                return False, f"phase segment {kind} {phase} missing n= count for {spec.scene}"
            span = seg["hi"] - seg["lo"]
            if span < n_val or span > n_val + 2:
                return (
                    False,
                    f"phase segment {kind} {phase} frame span {seg['lo']}-{seg['hi']} ({span}) "
                    f"inconsistent with n={n_val} for {spec.scene}",
                )
            total_seg_n += n_val
            if summary.get("phases") is not None and seg.get("of") is not None:
                try:
                    of_val = int(seg["of"])
                except ValueError:
                    return False, f"malformed phase segment of={seg.get('of')!r} for {spec.scene}"
                if of_val != summary["phases"]:
                    return (
                        False,
                        f"phase segment {kind} {phase} has of={of_val}, inconsistent with "
                        f"RUB_PERF_PHASES phases={summary['phases']} for {spec.scene}",
                    )

        expected_phases = summary["phases"]
        expected_names = {f"p{i}" for i in range(1, expected_phases + 1)}
        actual_names = {str(s.get("phase", "")) for s in fight_segs}
        if actual_names != expected_names:
            missing_p = sorted(expected_names - actual_names)
            extra_p = sorted(actual_names - expected_names)
            return (
                False,
                f"incomplete/inconsistent fight phases for {spec.scene}: "
                f"missing={missing_p}, extra={extra_p} (summary claims phases={expected_phases})",
            )
        if summary.get("has_phase_list"):
            listed_set = set(summary["listed_phases"])
            if listed_set != expected_names:
                missing_l = sorted(expected_names - listed_set)
                extra_l = sorted(listed_set - expected_names)
                return (
                    False,
                    f"incomplete/inconsistent RUB_PERF_PHASES phase list for {spec.scene}: "
                    f"missing={missing_l}, extra={extra_l} (expected {sorted(expected_names)})",
                )
        if len(scene_segs) != summary["segments"]:
            return (
                False,
                f"phase segment count mismatch for {spec.scene}: found {len(scene_segs)} RUB_PERF_SEG line(s), "
                f"RUB_PERF_PHASES claims segments={summary['segments']}",
            )
        if total_seg_n != summary["n"]:
            return (
                False,
                f"phase frame count mismatch for {spec.scene}: segment sum n={total_seg_n}, "
                f"RUB_PERF_PHASES claims n={summary['n']}",
            )
    elif spec.driver == "bench_walk":
        if spec.scene not in scenes_seen["bench_init"] and spec.scene not in scenes_seen["seg_scenes"]:
            return False, f"missing bench_walk scene identity for {spec.scene}"
        nonphase, walk_err = _parse_walk_segments_safe(text, spec.scene)
        if walk_err is not None:
            return False, walk_err
        if not nonphase:
            return False, f"incomplete bench_walk: missing RUB_PERF_SEG for {spec.scene}"
        if spec.scene not in scenes_seen["bench_summary"] and "RUB_BENCH_FIGHT done" not in text:
            return False, f"incomplete bench_walk: missing RUB_PERF_SUMMARY / done marker for {spec.scene}"
        prev_hi = None
        seen_seg_nums: list[int] = []
        expected_seg_total: int | None = None
        state_totals: dict[str, int] = {}
        for seg in nonphase:
            cov_err = _check_segment_frame_coverage(rows, seg["lo"], seg["hi"], "bench_walk segment")
            if cov_err is not None:
                return False, cov_err
            span = seg["hi"] - seg["lo"]
            n_val = seg["n_int"]
            if span < n_val or span > n_val + 2:
                return (
                    False,
                    f"bench_walk segment frame span {seg['lo']}-{seg['hi']} ({span}) "
                    f"inconsistent with n={n_val} for {spec.scene}",
                )
            if prev_hi is not None and seg["lo"] < prev_hi:
                return (
                    False,
                    f"misordered/overlapping bench_walk segment ({seg['lo']}-{seg['hi']} < prev end {prev_hi})",
                )
            prev_hi = seg["hi"]
            raw_seg = str(seg.get("seg", ""))
            if "/" in raw_seg:
                sparts = raw_seg.split("/")
                if len(sparts) != 2:
                    return False, f"malformed bench_walk seg={raw_seg!r} for {spec.scene}"
                try:
                    k_idx, k_tot = int(sparts[0]), int(sparts[1])
                except ValueError:
                    return False, f"malformed bench_walk seg={raw_seg!r} for {spec.scene}"
                if expected_seg_total is None:
                    expected_seg_total = k_tot
                elif expected_seg_total != k_tot:
                    return False, f"inconsistent bench_walk seg total ({k_tot} vs {expected_seg_total}) for {spec.scene}"
                seen_seg_nums.append(k_idx)
            st = str(seg.get("state", ""))
            if st in ("ON", "OFF"):
                state_totals[st] = state_totals.get(st, 0) + n_val

        if expected_seg_total is not None and seen_seg_nums != list(range(1, expected_seg_total + 1)):
            return (
                False,
                f"incomplete/misordered bench_walk segments for {spec.scene}: "
                f"found {seen_seg_nums}, expected 1..{expected_seg_total}",
            )
        walk_summary, walk_sum_err = _parse_walk_summary_safe(text, spec.scene)
        if walk_sum_err is not None:
            return False, walk_sum_err
        if walk_summary is not None:
            if set(walk_summary.keys()) != set(state_totals.keys()):
                return (
                    False,
                    f"bench_walk state mismatch for {spec.scene}: "
                    f"segments have {sorted(state_totals.keys())}, RUB_PERF_SUMMARY has {sorted(walk_summary.keys())}",
                )
            for st_key, sum_n in walk_summary.items():
                seg_n = state_totals.get(st_key, 0)
                if seg_n != sum_n:
                    return (
                        False,
                        f"bench_walk {st_key} frame count mismatch for {spec.scene}: "
                        f"segment sum n={seg_n}, RUB_PERF_SUMMARY claims n={sum_n}",
                    )
    elif spec.driver == "quality_warp":
        if spec.measure_window is not None:
            lo, hi = spec.measure_window
            if first_frame > lo or last_frame < hi:
                return (
                    False,
                    f"quality_warp frames.tsv ({first_frame}-{last_frame}) does not cover "
                    f"full measurement window f{lo}-{hi}",
                )
            expected_win = hi - lo + 1
            in_win = sum(1 for r in rows if lo <= int(r["frame"]) <= hi)
            if in_win != expected_win:
                return (
                    False,
                    f"quality_warp frames.tsv sparse/incomplete in measurement window f{lo}-{hi} "
                    f"({in_win}/{expected_win} rows, need all {expected_win} contiguous frames)",
                )

    return True, "ok"


def is_scene_run_complete(
    spec: SceneSpec,
    scene_dir: Path,
    *,
    is_vita: bool | None = None,
    window_frames: int = 50,
    warmup_frames: int = 10,
) -> Path | None:
    """Return newest run directory iff it is strictly validated as complete for --resume."""
    run_dir = locate_scene_run_dir(scene_dir)
    if run_dir is None:
        return None
    ok, _ = validate_completed_run(
        spec, run_dir, is_vita=is_vita, window_frames=window_frames, warmup_frames=warmup_frames
    )
    return run_dir if ok else None


def _is_clean_early_vita_quit(
    spec: SceneSpec,
    run_py_output: str,
    fresh_dir: Path | None,
    *,
    requested_frames: int,
) -> tuple[bool, str]:
    """Return (True, detail) iff a nonzero run.py exit was strictly a clean early bench quit before --frames."""
    if fresh_dir is None:
        return False, "run.py did not produce a fresh run directory"
    m = _RUN_PY_FRAME_MISMATCH_RE.search(run_py_output or "")
    if not m:
        return False, "run.py failure was not a clean frame-count mismatch"
    done_frames, want_frames = int(m.group(1)), int(m.group(2))
    if want_frames != requested_frames or done_frames >= want_frames or done_frames <= 0:
        return False, f"unexpected frame-count verdict ({done_frames} vs {want_frames}, requested {requested_frames})"
    ok, reason = validate_completed_run(
        spec,
        fresh_dir,
        is_vita=True,
        expected_min_frame=done_frames,
    )
    if not ok:
        return False, f"early quit failed completion validation: {reason}"
    return True, f"clean early bench quit at {done_frames}/{want_frames} frames"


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
    """Merge overlapping/adjacent stride-1 windows into contiguous episodes with exact merged span duration."""
    if not windows:
        return []
    episodes: list[dict[str, Any]] = []
    cur = {
        "start_frame": windows[0]["start_frame"],
        "end_frame": windows[0]["end_frame"],
        "min_start_ms": windows[0]["start_ms"],
        "max_end_ms": windows[0]["end_ms"],
        "window_count": 1,
        "worst_fps": windows[0][min_key],
        "worst_own_work_p90_ms": windows[0]["own_work_p90_ms"],
        "worst_gpu_wait_p90_ms": windows[0]["gpu_wait_p90_ms"],
    }
    for w in windows[1:]:
        if w["start_frame"] <= cur["end_frame"] + 1:
            cur["end_frame"] = max(cur["end_frame"], w["end_frame"])
            cur["min_start_ms"] = min(cur["min_start_ms"], w["start_ms"])
            cur["max_end_ms"] = max(cur["max_end_ms"], w["end_ms"])
            cur["window_count"] += 1
            cur["worst_fps"] = min(cur["worst_fps"], w[min_key])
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
                "min_start_ms": w["start_ms"],
                "max_end_ms": w["end_ms"],
                "window_count": 1,
                "worst_fps": w[min_key],
                "worst_own_work_p90_ms": w["own_work_p90_ms"],
                "worst_gpu_wait_p90_ms": w["gpu_wait_p90_ms"],
            }
    episodes.append(cur)

    cleaned: list[dict[str, Any]] = []
    for ep in episodes:
        span_s = round(max(0.0, (ep["max_end_ms"] - ep["min_start_ms"]) / 1000.0), 3)
        cleaned.append(
            {
                "start_frame": ep["start_frame"],
                "end_frame": ep["end_frame"],
                "window_count": ep["window_count"],
                "worst_fps": ep["worst_fps"],
                "duration_s": span_s,
                "worst_own_work_p90_ms": ep["worst_own_work_p90_ms"],
                "worst_gpu_wait_p90_ms": ep["worst_gpu_wait_p90_ms"],
            }
        )
    cleaned.sort(key=lambda e: (e["worst_fps"], -e["window_count"], e["start_frame"]))
    return cleaned


def _parse_extra_log_metrics(log_text: str) -> dict[str, Any]:
    """Parse buffer_writes mean, peak CDRAM/LPDDR/tex_spill, kernel CDRAM free, and presence flags from radical.log."""
    buf_writes_vals = [float(m.group(1)) for m in _BUFFER_WRITES_RE.finditer(log_text)]
    peak_cdram_log: float | None = None
    peak_lpddr_log: float | None = None
    tex_spill_mib: float | None = None
    has_gxm_summary = False
    for m in _PEAK_GXM_RE.finditer(log_text):
        has_gxm_summary = True
        c = float(m.group(1))
        lp = float(m.group(2))
        peak_cdram_log = c if peak_cdram_log is None else max(peak_cdram_log, c)
        peak_lpddr_log = lp if peak_lpddr_log is None else max(peak_lpddr_log, lp)
        if m.group(3) is not None:
            sp = float(m.group(3))
            tex_spill_mib = sp if tex_spill_mib is None else max(tex_spill_mib, sp)

    spill_events_raw = len(_LPDDR_SPILL_LINE_RE.findall(log_text))
    tex_spill_events: int | None = spill_events_raw if (has_gxm_summary or spill_events_raw > 0) else None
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

    return {
        "buf_writes_mean_max": round(max(buf_writes_vals), 1) if buf_writes_vals else None,
        "peak_cdram_log_mib": peak_cdram_log,
        "peak_lpddr_log_mib": peak_lpddr_log,
        "tex_spill_mib": round(tex_spill_mib, 3) if tex_spill_mib is not None else None,
        "tex_spill_events": tex_spill_events,
        "min_kernel_cdram_log_mib": min(kernel_cdram_log_vals) if kernel_cdram_log_vals else None,
        "min_kernel_user_log_mib": min(kernel_user_log_vals) if kernel_user_log_vals else None,
        "scoreboard_window": scoreboard_window,
        "has_decode_cache_line": bool(_DECODE_PRESENT_RE.search(log_text)),
        "has_fmod_trace_lines": bool(_FMOD_EV_PRESENT_RE.search(log_text)),
    }


def _compute_severity_score(
    metrics: dict[str, Any],
    *,
    preflight_failed: bool = False,
) -> tuple[float, str]:
    """Compute a transparent, deterministic worst-to-best bottleneck score (higher = worse).

    Failing/breaching scenes (preflight_failed=True or hard flags) are guaranteed to score >= 25.0
    and never receive severity 'OK'.
    """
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
        score += max(0.0, 60.0 - worst_phase_fps) * 4.0

    own_work_p90 = metrics.get("own_work_p90_ms") or 0.0
    score += max(0.0, own_work_p90 - 14.0) * 2.5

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
    score += min(40.0, max(0.0, au_delay - 50.0) * 0.05)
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
    draws_max = float(metrics.get("device_draws_max") or 0.0)
    buf_writes_mean = float(metrics.get("buf_writes_mean") or 0.0)
    score += max(0.0, draws_p90 - 300.0) * 0.05
    score += max(0.0, draws_max - 650.0) * 0.10
    score += max(0.0, buf_writes_mean - 300.0) * 0.03

    red_flags = int(metrics.get("red_flag_window_count") or 0)
    score += min(30.0, red_flags * 1.5)

    rt_errs = int(metrics.get("runtime_error_count") or 0)
    sh_misses = int(metrics.get("shader_compile_miss_count") or 0)
    score += rt_errs * 40.0 + sh_misses * 35.0

    if preflight_failed:
        score = max(score, 25.0)

    score = round(score, 2)
    has_hard_flag = (
        rt_errs > 0
        or sh_misses > 0
        or au_gaps > 0
        or fmod_drops > 0
        or tex_spill_mib > 0.0
        or tex_spill_events > 0
        or (min_cdram is not None and min_cdram < 10.0)
        or (worst_1s_fps is not None and worst_1s_fps < 45.0)
    )
    if has_hard_flag or score >= 60.0:
        sev = "CRITICAL"
    elif (
        preflight_failed
        or score >= 25.0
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


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sort and merge adjacent or overlapping half-open [lo, hi) frame ranges."""
    clean = sorted((lo, hi) for lo, hi in ranges if hi > lo)
    if not clean:
        return []
    merged: list[tuple[int, int]] = [clean[0]]
    for lo, hi in clean[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def _rows_for_ranges(
    rows: list[dict[str, float]],
    ranges: list[tuple[int, int]],
) -> list[list[dict[str, float]]]:
    """Slice rows into per-span contiguous lists matching half-open [lo, hi) ranges."""
    spans: list[list[dict[str, float]]] = []
    for lo, hi in ranges:
        part = [r for r in rows if lo <= int(r["frame"]) < hi]
        if part:
            spans.append(part)
    return spans


def _resolve_active_and_boot_ranges(
    spec: SceneSpec,
    rows: list[dict[str, float]],
    log_text: str,
    phase_segs: list[dict[str, Any]],
    *,
    warmup_frames: int,
    window_frames: int,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], int]:
    """Determine (active_ranges, transition_ranges, boot_end_frame) using half-open [lo, hi) intervals.

    Strictly separates initial boot/scene-load frames (and boss phase transitions) from active
    combat/traversal frames so scene-load stalls never poison gameplay FPS or spike metrics.
    """
    last_frame_excl = int(rows[-1]["frame"]) + 1
    fallback_active = [(warmup_frames, last_frame_excl)]

    if spec.driver == "bench_phases":
        scene_segs = [s for s in phase_segs if s.get("scene") == spec.scene]
        if scene_segs:
            boot_end = min(s["lo"] for s in scene_segs)
            trans_ranges = _merge_ranges(
                [(s["lo"], s["hi"]) for s in scene_segs if s.get("kind") == "transition"]
            )
            active_raw: list[tuple[int, int]] = []
            for s in scene_segs:
                kind = s.get("kind")
                if kind == "phase":
                    active_raw.append((s["lo"], s["hi"]))
                elif kind == "death":
                    # Only trim the terminal `hi-1` frame when positive evidence confirms it is an
                    # uncounted SceneTransition/Application.Quit(0) teardown frame (`hi - lo == n + 1`
                    # plus explicit teardown marker on that frame). Never drop a real gameplay frame.
                    hi = s["hi"] - 1 if _is_death_left_teardown_frame(s, log_text) else s["hi"]
                    active_raw.append((s["lo"], hi))
            active_ranges = _merge_ranges(active_raw)
            if active_ranges:
                return active_ranges, trans_ranges, boot_end
        return fallback_active, [], warmup_frames

    if spec.driver == "bench_walk":
        walk_segs, walk_err = _parse_walk_segments_safe(log_text, spec.scene)
        if walk_err is not None:
            raise ValueError(walk_err)
        if walk_segs:
            boot_end = min(s["lo"] for s in walk_segs)
            active_ranges = _merge_ranges([(s["lo"], s["hi"]) for s in walk_segs])
            if active_ranges:
                return active_ranges, [], boot_end
        return fallback_active, [], warmup_frames

    if spec.driver == "quality_warp" and spec.measure_window is not None:
        lo, hi = spec.measure_window
        in_win = [r for r in rows if lo <= int(r["frame"]) <= hi]
        if len(in_win) >= window_frames:
            return [(lo, hi + 1)], [], lo

    return fallback_active, [], warmup_frames


def _compute_rolling_1s_fps(
    span_rows_list: list[list[dict[str, float]]],
    *,
    detected_vita: bool,
    has_frame_ms: bool,
    has_gpu_wait: bool,
    gpu_cost: dict[int, dict[str, Any]] | None,
    window_frames: int,
) -> tuple[float | None, list[int] | None, list[dict[str, Any]]]:
    """Compute rolling 1-second FPS windows independently per contiguous span (never bridging gaps)."""
    worst_1s_fps: float | None = None
    worst_1s_range: list[int] | None = None
    sub_55_windows: list[dict[str, Any]] = []
    time_offset_ms = 0.0

    for span_rows in span_rows_list:
        n = len(span_rows)
        if n == 0:
            continue
        frame_ids = [int(r["frame"]) for r in span_rows]
        own_work_vals = [
            max(0.0, float(r["work_ms"]) - (float(r["gpu_wait_ms"]) if has_gpu_wait else 0.0))
            for r in span_rows
        ]
        gpu_wait_vals = [float(r["gpu_wait_ms"]) for r in span_rows] if has_gpu_wait else []

        if detected_vita and has_frame_ms:
            cum_ms = [0.0] * (n + 1)
            for idx, r in enumerate(span_rows):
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
                            "start_ms": time_offset_ms + cum_ms[i],
                            "end_ms": time_offset_ms + cum_ms[j],
                            "frames": j - i,
                            "fps": round(w_fps, 2),
                            "own_work_p90_ms": round(ps.quantile(own_work_vals[i:j], 0.90), 2),
                            "gpu_wait_p90_ms": (
                                round(ps.quantile(gpu_wait_vals[i:j], 0.90), 2) if has_gpu_wait else None
                            ),
                        }
                    )
            time_offset_ms += cum_ms[n] + 1000.0
        else:
            win_len = min(window_frames, n)
            cum_budget_ms = [0.0] * (n + 1)
            for idx, r in enumerate(span_rows):
                f_id = int(r["frame"])
                w_ms = float(r["work_ms"])
                est_ms = gpu_cost[f_id]["est_ms"] if (gpu_cost and f_id in gpu_cost) else 0.0
                cum_budget_ms[idx + 1] = cum_budget_ms[idx] + max(VBLANK_MS, w_ms, est_ms)
            for i in range(0, max(1, n - win_len + 1)):
                j = min(n, i + win_len)
                dur_s = (cum_budget_ms[j] - cum_budget_ms[i]) / 1000.0
                w_fps = (j - i) / max(dur_s, 1e-6)
                if worst_1s_fps is None or w_fps < worst_1s_fps:
                    worst_1s_fps = w_fps
                    worst_1s_range = [frame_ids[i], frame_ids[j - 1]]
                if w_fps < SUB_FPS_THRESHOLD:
                    sub_55_windows.append(
                        {
                            "start_frame": frame_ids[i],
                            "end_frame": frame_ids[j - 1],
                            "start_ms": time_offset_ms + cum_budget_ms[i],
                            "end_ms": time_offset_ms + cum_budget_ms[j],
                            "frames": j - i,
                            "fps": round(w_fps, 2),
                            "own_work_p90_ms": round(ps.quantile(own_work_vals[i:j], 0.90), 2),
                            "gpu_wait_p90_ms": None,
                        }
                    )
            time_offset_ms += cum_budget_ms[n] + 1000.0

    return worst_1s_fps, worst_1s_range, sub_55_windows


def _evaluate_active_perf(
    spec: SceneSpec,
    resolved: Path,
    rows: list[dict[str, float]],
    log_tel: dict[str, Any],
    gpu_cost: dict[int, dict[str, Any]] | None,
    span_rows_list: list[list[dict[str, float]]],
    *,
    log_lines: list[str] | None = None,
    is_vita_log: bool | None = None,
    expect_shader_cache: bool = False,
    window_frames: int = 50,
    window_seconds: float = 1.0,
    fps: float = 50.0,
) -> dict[str, Any]:
    """Evaluate rolling-window perf/audio/profile/error gates strictly over active gameplay spans.

    Applies preflight_sweep.DEFAULT_PERF_THRESHOLDS per contiguous active span (never bridging gaps
    across excluded transitions or counting boot/scene-load frames) and filters only narrowly-matched
    benign fresh-sandbox/harness startup error lines.
    """
    th = dict(ps.DEFAULT_PERF_THRESHOLDS)
    first_keys = set(rows[0].keys())
    if is_vita_log is None:
        is_vita_log = bool({"disp_missed", "cdram_used_mib", "gpu_wait_ms"} & first_keys)
    work_ms_p90_limit = float(th["work_ms_p90"] if is_vita_log else th["pc_work_ms_p90"])

    eval_rows = [r for span in span_rows_list for r in span]
    if len(eval_rows) < window_frames:
        raise ValueError(
            f"insufficient active frame coverage for {spec.scene}: "
            f"{len(eval_rows)} frame(s) in active spans (total={len(rows)}), need >= {window_frames}"
        )

    if expect_shader_cache and gpu_cost is not None:
        covered = sum(1 for r in eval_rows if int(r["frame"]) in gpu_cost)
        if covered < max(1, len(eval_rows) // 2):
            raise ValueError(
                f"incomplete gpu-cost.tsv coverage: {covered}/{len(eval_rows)} active frames present"
            )

    draw_col = "device_draws" if "device_draws" in first_keys else (
        "draw_mesh" if "draw_mesh" in first_keys else None
    )
    has_gpu_cost = gpu_cost is not None and bool(gpu_cost)
    has_disp = "disp_missed" in first_keys
    has_au_gaps = "au_out_gaps" in first_keys
    use_wall_frame_ms = bool(is_vita_log and ("frame_ms" in first_keys))
    default_dt = 1000.0 / max(fps, 1.0)

    # Convert 1-based Unity Time.frameCount (`RUB_FMOD_EV f=...`) to 0-based frames.tsv indices
    # (`tsv_frame = max(0, f - 1)`) so boundary events (e.g. f=130 -> TSV frame 129) align with [lo, 130).
    def _to_zero_based(by_frame: dict[int, int]) -> dict[int, int]:
        out: dict[int, int] = {}
        for raw_f, cnt in by_frame.items():
            tsv_f = max(0, int(raw_f) - 1)
            out[tsv_f] = out.get(tsv_f, 0) + int(cnt)
        return out

    fmod_steals = _to_zero_based(log_tel["fmod_steals_by_frame"])
    fmod_revives = _to_zero_based(log_tel["fmod_revives_by_frame"])
    fmod_drops = _to_zero_based(log_tel["fmod_drops_by_frame"])
    prof_by_frame = log_tel["profile_by_frame"]

    red_flag_windows: list[dict[str, Any]] = []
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

    total_windows = 0
    total_au_gaps = 0
    total_steals = 0
    total_revives = 0
    total_drops = 0

    for span_rows in span_rows_list:
        n = len(span_rows)
        if n == 0:
            continue
        frame_ids = [int(r["frame"]) for r in span_rows]
        cum_ms = [0.0] * (n + 1)
        for idx, r in enumerate(span_rows):
            if use_wall_frame_ms:
                dt = float(r["frame_ms"])
                if dt <= 0.0:
                    dt = default_dt
            else:
                delta_frames = (frame_ids[idx] - frame_ids[idx - 1]) if idx > 0 else 1
                dt = max(1, delta_frames) * default_dt
            cum_ms[idx + 1] = cum_ms[idx] + dt

        win_spans: list[tuple[int, int, float]] = []
        if use_wall_frame_ms:
            target_ms = window_seconds * 1000.0
            j = 0
            for i in range(n):
                if j < i + 1:
                    j = i + 1
                while j < n and (cum_ms[j] - cum_ms[i]) < target_ms:
                    j += 1
                dur_ms = cum_ms[j] - cum_ms[i]
                if dur_ms < target_ms and i > 0:
                    win_spans.append((i, j, max(dur_ms / 1000.0, 1e-6)))
                    break
                win_spans.append((i, j, max(dur_ms / 1000.0, 1e-6)))
            if not win_spans:
                win_spans.append((0, n, max((cum_ms[n] - cum_ms[0]) / 1000.0, 1e-6)))
        else:
            win_len = min(window_frames, n)
            for i in range(0, max(1, n - win_len + 1)):
                j = min(n, i + win_len)
                win_spans.append((i, j, max((cum_ms[j] - cum_ms[i]) / 1000.0, 1e-6)))

        p_steals = [0] * (n + 1)
        p_revives = [0] * (n + 1)
        p_drops = [0] * (n + 1)
        p_au_gaps = [0] * (n + 1)
        p_disp = [0] * (n + 1)
        draws_arr = [float(r[draw_col]) for r in span_rows] if draw_col else None
        work_arr = [float(r["work_ms"]) for r in span_rows]
        est_arr = [gpu_cost[f]["est_ms"] if (has_gpu_cost and f in gpu_cost) else None for f in frame_ids]

        for idx, f in enumerate(frame_ids):
            prev_f = frame_ids[idx - 1] + 1 if idx > 0 else f
            st_c = rev_c = drp_c = 0
            for ff in range(prev_f, f + 1):
                st_c += fmod_steals.get(ff, 0)
                rev_c += fmod_revives.get(ff, 0)
                drp_c += fmod_drops.get(ff, 0)
            p_steals[idx + 1] = p_steals[idx] + st_c
            p_revives[idx + 1] = p_revives[idx] + rev_c
            p_drops[idx + 1] = p_drops[idx] + drp_c
            p_au_gaps[idx + 1] = p_au_gaps[idx] + (int(span_rows[idx]["au_out_gaps"]) if has_au_gaps else 0)
            p_disp[idx + 1] = p_disp[idx] + (int(span_rows[idx]["disp_missed"]) if has_disp else 0)

        total_windows += len(win_spans)
        total_au_gaps += p_au_gaps[n]
        total_steals += p_steals[n]
        total_revives += p_revives[n]
        total_drops += p_drops[n]

        target_rate_sec = window_seconds if use_wall_frame_ms else (window_frames / max(fps, 1.0))
        for i, j, w_sec in win_spans:
            f_lo = frame_ids[i]
            f_hi = frame_ids[j - 1]
            draws_p90: float | None = None
            draws_max: float | None = None
            if draws_arr is not None:
                dv = draws_arr[i:j]
                draws_p90 = ps.quantile(dv, 0.90)
                draws_max = max(dv)
                worst_summary["device_draws_p90"] = max(float(worst_summary["device_draws_p90"]), draws_p90)
                worst_summary["device_draws_max"] = max(float(worst_summary["device_draws_max"]), draws_max)

            wv = work_arr[i:j]
            work_p90 = ps.quantile(wv, 0.90)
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
                    est_p90 = ps.quantile(ev, 0.90)
                    est_max = max(ev)
                    worst_summary["gpu_est_ms_p90"] = max(float(worst_summary["gpu_est_ms_p90"]), est_p90)
                    worst_summary["gpu_est_ms_max"] = max(float(worst_summary["gpu_est_ms_max"]), est_max)
                    worst_f = max((f for f in frame_ids[i:j] if f in gpu_cost), key=lambda f: gpu_cost[f]["est_ms"])
                    est_top = gpu_cost[worst_f].get("top", "")

            steals_cnt = p_steals[j] - p_steals[i]
            revives_cnt = p_revives[j] - p_revives[i]
            drops_cnt = p_drops[j] - p_drops[i]
            rate_denom = max(w_sec, target_rate_sec)
            steals_per_s = steals_cnt / rate_denom
            revives_per_s = revives_cnt / rate_denom
            worst_summary["fmod_steals_per_sec"] = max(float(worst_summary["fmod_steals_per_sec"]), steals_per_s)
            worst_summary["fmod_revives_per_sec"] = max(float(worst_summary["fmod_revives_per_sec"]), revives_per_s)
            worst_summary["fmod_drops_window_max"] = max(int(worst_summary["fmod_drops_window_max"]), drops_cnt)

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
                win_rec: dict[str, Any] = {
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

    prof_win_data = ps.parse_profile_tsv(resolved / "profile-window.tsv", require_window_header=True)
    prof_all_data = ps.parse_profile_tsv(resolved / "profile.tsv")
    prof_sources: list[tuple[dict[str, float | None], str, int | None]] = []
    if prof_win_data is not None:
        prof_sources.append(ps._compute_profile_rates(prof_win_data, len(eval_rows)))
    if prof_all_data is not None:
        prof_sources.append(ps._compute_profile_rates(prof_all_data, len(rows)))
    if not prof_sources:
        primary_rates, primary_src, primary_denom = ps._compute_profile_rates(None, len(rows))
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

    genuine_errors, ignored_benign_errors = classify_runtime_errors(
        log_tel["runtime_errors"],
        driver=spec.driver,
        scene=spec.scene,
        log_lines=log_lines,
    )
    err_count = len(genuine_errors)
    if err_count > th["runtime_errors"]:
        run_errors.append(
            f"{err_count} runtime E/F or exception line(s) (first: {genuine_errors[0]['text']})"
        )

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
            f"{len(red_flag_windows)}/{total_windows} rolling 1s window(s) exceeded thresholds "
            f"(first f{red_flag_windows[0]['frames'][0]}-{red_flag_windows[0]['frames'][1]}: "
            f"{', '.join(red_flag_windows[0]['reasons'][:3])})"
        )

    all_work_vals = [float(r["work_ms"]) for r in eval_rows]
    all_draw_vals = [float(r[draw_col]) for r in eval_rows] if draw_col else None
    whole_run = {
        "frames": len(rows),
        "eval_frames": len(eval_rows),
        "windows_evaluated": total_windows,
        "mean_work_ms": round(sum(all_work_vals) / len(all_work_vals), 2),
        "mean_device_draws": round(sum(all_draw_vals) / len(all_draw_vals), 1) if all_draw_vals is not None else None,
        "mean_gpu_est_ms": round(sum(v["est_ms"] for v in gpu_cost.values()) / len(gpu_cost), 2) if has_gpu_cost else None,
        "total_au_out_gaps": int(total_au_gaps) if has_au_gaps else None,
        "total_fmod_steals": int(total_steals),
        "total_fmod_revives": int(total_revives),
        "total_fmod_drops": int(total_drops),
        "fmod_playing_silently": len(log_tel["fmod_silent_lines"]),
        "decode_cache_evictions": decode_evictions,
        "runtime_error_count": err_count,
        "benign_error_count": len(ignored_benign_errors),
        "shader_compile_miss_count": shader_compile_misses,
        "shader_compile_miss_warnings": shader_warn_cnt,
        "shader_compile_miss_summary": shader_sum_cnt,
        "gpu_default_weight_frames": gpu_default_weight_frames,
    }

    return {
        "label": spec.scene,
        "dir": str(resolved),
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
        "runtime_errors": genuine_errors[:20],
        "benign_runtime_errors": ignored_benign_errors[:20],
        "shader_compile_misses": (
            log_tel["shader_compile_miss_warnings"][:20]
            or log_tel["shader_compile_miss_summary_lines"][:20]
        ),
    }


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
    strict_validation: bool = True,
) -> dict[str, Any]:
    """Score one scene's run directory using active gameplay windows + bench_phases + whole-game telemetry."""
    resolved = locate_scene_run_dir(run_dir)
    if resolved is None:
        raise ValueError(f"no run artifacts found under {run_dir}")

    if strict_validation:
        ok, reason = validate_completed_run(
            spec,
            resolved,
            is_vita=is_vita_log,
            window_frames=window_frames,
            warmup_frames=warmup_frames,
        )
        if not ok:
            raise ValueError(f"run validation failed for {spec.scene}: {reason}")

    rows = ps.parse_frames_tsv(resolved / "frames.tsv")
    log_path = resolved / "radical.log"
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    log_tel = ps.parse_radical_log_telemetry(log_path)
    extra_log = _parse_extra_log_metrics(log_text)
    gpu_cost = ps.parse_gpu_cost_tsv(resolved / "gpu-cost.tsv", required=expect_shader_cache)

    # Phase summaries via safe phase parser + bench_phases.phase_metrics.
    fr_mod = _load_frames_module(radical_root)
    phase_segs, seg_err = _parse_phase_segments_safe(log_text)
    if seg_err is not None:
        raise ValueError(seg_err)

    active_ranges, transition_ranges, boot_end_frame = _resolve_active_and_boot_ranges(
        spec,
        rows,
        log_text,
        phase_segs,
        warmup_frames=warmup_frames,
        window_frames=window_frames,
    )
    span_rows_list = _rows_for_ranges(rows, active_ranges)
    eval_rows = [r for span in span_rows_list for r in span]
    if not eval_rows:
        span_rows_list = [rows]
        eval_rows = rows

    perf = _evaluate_active_perf(
        spec,
        resolved,
        rows,
        log_tel,
        gpu_cost,
        span_rows_list,
        log_lines=log_text.splitlines(),
        is_vita_log=is_vita_log,
        expect_shader_cache=expect_shader_cache,
        window_frames=window_frames,
    )

    detected_vita = perf["mode"] == "vita-console"
    first_keys = set(rows[0].keys())
    has_frame_ms = "frame_ms" in first_keys
    has_gpu_wait = "gpu_wait_ms" in first_keys
    interval_col = "frame_ms" if (detected_vita and has_frame_ms) else "work_ms"

    # Boot / initial scene-load metrics (kept separate from active gameplay!).
    boot_rows = [r for r in rows if int(r["frame"]) < boot_end_frame]
    boot_load_s: float | None = None
    boot_total_s: float | None = None
    boot_max_frame_ms: float | None = None
    if boot_rows:
        boot_dts = [float(r[interval_col]) for r in boot_rows]
        boot_load_s = round(sum(dt for dt in boot_dts if dt > SPIKE_50_MS) / 1000.0, 2)
        boot_total_s = round(sum(boot_dts) / 1000.0, 2)
        boot_max_frame_ms = round(max(boot_dts), 2)

    # Boss transition metrics (kept separate from active combat phases).
    transition_worst_1s_fps: float | None = None
    transition_spikes_33: int | None = None
    transition_max_ms: float | None = None
    if transition_ranges:
        trans_spans = _rows_for_ranges(rows, transition_ranges)
        trans_rows = [r for span in trans_spans for r in span]
        if trans_rows:
            t_worst, _, _ = _compute_rolling_1s_fps(
                trans_spans,
                detected_vita=detected_vita,
                has_frame_ms=has_frame_ms,
                has_gpu_wait=has_gpu_wait,
                gpu_cost=gpu_cost,
                window_frames=window_frames,
            )
            t_dts = [float(r[interval_col]) for r in trans_rows]
            transition_worst_1s_fps = round(t_worst, 2) if t_worst is not None else None
            transition_spikes_33 = sum(1 for dt in t_dts if dt > SPIKE_33_MS)
            transition_max_ms = round(max(t_dts), 2)

    phases_out: list[dict[str, Any]] = []
    for seg in phase_segs:
        seg_hi = seg["hi"] - 1 if _is_death_left_teardown_frame(seg, log_text) else seg["hi"]
        pm = bp.phase_metrics(fr_mod, rows, seg["lo"], seg_hi)
        if pm is None:
            continue
        pm.update(
            kind=seg.get("kind"),
            phase=seg.get("phase"),
            of=seg.get("of"),
            range=seg.get("range"),
            state=seg.get("state"),
            lo=seg["lo"],
            hi=seg_hi,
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

    # Per-frame own_work, gpu_wait, spikes > 33ms, rolling 1s FPS windows (active gameplay only).
    own_work_vals = [
        max(0.0, float(r["work_ms"]) - (float(r["gpu_wait_ms"]) if has_gpu_wait else 0.0))
        for r in eval_rows
    ]
    gpu_wait_vals = [float(r["gpu_wait_ms"]) for r in eval_rows] if has_gpu_wait else []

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

    worst_1s_fps, worst_1s_range, sub_55_windows = _compute_rolling_1s_fps(
        span_rows_list,
        detected_vita=detected_vita,
        has_frame_ms=has_frame_ms,
        has_gpu_wait=has_gpu_wait,
        gpu_cost=gpu_cost,
        window_frames=window_frames,
    )
    sub_55_episodes = _merge_frame_episodes(sub_55_windows, min_key="fps")

    # Audio metrics (active gameplay frames; honest None/n/a when telemetry was not emitted!)
    has_au_delay = "au_start_delay_ms" in first_keys
    has_au_gaps = "au_out_gaps" in first_keys
    au_delay_max = max((float(r["au_start_delay_ms"]) for r in eval_rows), default=0.0) if has_au_delay else None
    au_gap_frames = [
        {"frame": int(r["frame"]), "gaps": int(r["au_out_gaps"]), "gap_ms": round(float(r.get("au_out_gap_ms", 0.0)), 2)}
        for r in eval_rows
        if has_au_gaps and float(r["au_out_gaps"]) > 0.0
    ]

    ww = perf["worst_window"]
    wr = perf["whole_run"]

    # Base FMOD trace presence strictly on actual RUB_FMOD_EV lines in radical.log.
    fmod_trace_present = bool(extra_log["has_fmod_trace_lines"])
    fmod_steals_per_sec = ww.get("fmod_steals_per_sec") if fmod_trace_present else None
    fmod_revives_per_sec = ww.get("fmod_revives_per_sec") if fmod_trace_present else None
    fmod_drops_total = wr.get("total_fmod_drops") if fmod_trace_present else None
    decode_cache_evictions = wr.get("decode_cache_evictions") if extra_log["has_decode_cache_line"] else None

    # Memory / CDRAM metrics (whole-run peaks/mins so memory pressure is never missed)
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

    # Buffer writes: distinguish window mean logged by Radical (`buf_writes_mean`) vs per-frame col (`buffer_writes_max`).
    buffer_writes_max = _col_max("buffer_writes")
    buf_writes_mean = extra_log["buf_writes_mean_max"]

    tex_spill_mib = extra_log["tex_spill_mib"]
    tex_spill_events = extra_log["tex_spill_events"]
    low_cdram_spot = bool(
        (min_cdram_free is not None and min_cdram_free < low_cdram_mib)
        or (tex_spill_mib is not None and tex_spill_mib > 0.0)
        or (tex_spill_events is not None and tex_spill_events > 0)
    )

    audio_storm = bool(
        (wr["total_au_out_gaps"] or 0) > 0
        or (fmod_steals_per_sec is not None and fmod_steals_per_sec > 5.0)
        or (fmod_revives_per_sec is not None and fmod_revives_per_sec > 5.0)
        or (fmod_drops_total is not None and fmod_drops_total > 0)
        or (decode_cache_evictions is not None and decode_cache_evictions > 0)
        or (wr["fmod_playing_silently"] or 0) > 0
    )

    inclusive_active_ranges = [[lo, hi - 1] for lo, hi in active_ranges if hi > lo]
    measure_window_out = (
        inclusive_active_ranges[0]
        if (len(inclusive_active_ranges) == 1 and spec.driver in ("quality_warp", "bench_walk"))
        else None
    )

    summary_metrics: dict[str, Any] = {
        "execution_failed": False,
        "worst_1s_fps": round(worst_1s_fps, 2) if worst_1s_fps is not None else None,
        "worst_1s_frames": worst_1s_range,
        "sub_55_fps_window_count": len(sub_55_windows),
        "sub_55_fps_episodes": sub_55_episodes[:20],
        "boot_end_frame": boot_end_frame,
        "boot_load_s": boot_load_s,
        "boot_total_s": boot_total_s,
        "boot_max_frame_ms": boot_max_frame_ms,
        "transition_worst_1s_fps": transition_worst_1s_fps,
        "transition_spikes_over_33ms_count": transition_spikes_33,
        "transition_max_interval_ms": transition_max_ms,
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
        "measure_window": measure_window_out,
        "active_frame_ranges": inclusive_active_ranges,
        "spikes_over_33ms_count": len(spikes_33),
        "spikes_over_50ms_count": spikes_50_count,
        "max_interval_ms": round(max(float(r[interval_col]) for r in eval_rows), 2),
        "top_spikes_over_33ms": spikes_33[:10],
        "device_draws_p90": ww.get("device_draws_p90"),
        "device_draws_max": ww.get("device_draws_max"),
        "buf_writes_mean": buf_writes_mean,
        "buffer_writes_max": buffer_writes_max,
        "au_out_gaps_total": wr.get("total_au_out_gaps"),
        "au_out_gaps_window_max": ww.get("au_out_gaps_window_max"),
        "au_gap_frames": au_gap_frames[:20],
        "au_start_delay_ms_max": round(au_delay_max, 2) if au_delay_max is not None else None,
        "decode_cache_evictions": decode_cache_evictions,
        "fmod_steals_per_sec": fmod_steals_per_sec,
        "fmod_revives_per_sec": fmod_revives_per_sec,
        "fmod_drops_total": fmod_drops_total,
        "fmod_playing_silently": wr.get("fmod_playing_silently", 0),
        "audio_storm": audio_storm,
        "min_kernel_cdram_free_mib": min_cdram_free,
        "max_cdram_used_mib": max_cdram_used,
        "max_lpddr_used_mib": max_lpddr_used,
        "min_kernel_user_free_mib": min_user_free,
        "max_c_heap_used_mib": max_c_heap,
        "tex_spill_mib": tex_spill_mib,
        "tex_spill_events": tex_spill_events,
        "low_cdram_threshold_mib": low_cdram_mib,
        "low_cdram_spot": low_cdram_spot,
        "runtime_error_count": wr.get("runtime_error_count", 0),
        "benign_error_count": wr.get("benign_error_count", 0),
        "ignored_benign_errors": perf.get("benign_runtime_errors", [])[:10],
        "shader_compile_miss_count": wr.get("shader_compile_miss_count", 0),
        "red_flag_window_count": perf["red_flag_window_count"],
        "frames_evaluated": len(eval_rows),
    }

    preflight_failed = perf["status"] == "FAIL"
    sev_score, severity = _compute_severity_score(summary_metrics, preflight_failed=preflight_failed)
    status = "FAIL" if (severity in ("CRITICAL", "HIGH") or preflight_failed) else "PASS"

    return {
        "scene": spec.scene,
        "category": spec.category,
        "driver": spec.driver,
        "notes": spec.notes,
        "run_dir": str(resolved),
        "mode": perf["mode"],
        "status": status,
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
        "boot_end_frame": None,
        "boot_load_s": None,
        "boot_total_s": None,
        "boot_max_frame_ms": None,
        "transition_worst_1s_fps": None,
        "transition_spikes_over_33ms_count": None,
        "transition_max_interval_ms": None,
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
        "measure_window": None,
        "active_frame_ranges": [],
        "spikes_over_33ms_count": 0,
        "spikes_over_50ms_count": 0,
        "max_interval_ms": None,
        "top_spikes_over_33ms": [],
        "device_draws_p90": None,
        "device_draws_max": None,
        "buf_writes_mean": None,
        "buffer_writes_max": None,
        "au_out_gaps_total": None,
        "au_out_gaps_window_max": None,
        "au_gap_frames": [],
        "au_start_delay_ms_max": None,
        "decode_cache_evictions": None,
        "fmod_steals_per_sec": None,
        "fmod_revives_per_sec": None,
        "fmod_drops_total": None,
        "fmod_playing_silently": 0,
        "audio_storm": False,
        "min_kernel_cdram_free_mib": None,
        "max_cdram_used_mib": None,
        "max_lpddr_used_mib": None,
        "min_kernel_user_free_mib": None,
        "max_c_heap_used_mib": None,
        "tex_spill_mib": None,
        "tex_spill_events": None,
        "low_cdram_threshold_mib": DEFAULT_LOW_CDRAM_MIB,
        "low_cdram_spot": False,
        "runtime_error_count": 0,
        "benign_error_count": 0,
        "ignored_benign_errors": [],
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
    """Deterministic worst-to-best sort key: FAIL scenes ALWAYS rank above PASS scenes."""
    m = result["metrics"]
    worst_fps = m["worst_1s_fps"] if m["worst_1s_fps"] is not None else -1.0
    own_p90 = m["own_work_p90_ms"] if m["own_work_p90_ms"] is not None else -1.0
    return (
        0 if result["status"] == "FAIL" else 1,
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
    sweep_errors: list[str] | None = None,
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

    benign_ignored_total = sum(int(r["metrics"].get("benign_error_count") or 0) for r in ranked)
    benign_ignored_scenes = sum(1 for r in ranked if int(r["metrics"].get("benign_error_count") or 0) > 0)

    extra_errors = list(sweep_errors or [])
    overall_fail = bool(extra_errors) or any(r["status"] == "FAIL" for r in ranked)
    return {
        "schema_version": 2,
        "mode": mode,
        "tier": tier,
        "status": "FAIL" if overall_fail else "PASS",
        "elapsed_seconds": round(elapsed_seconds, 3),
        "resumed_scenes": list(resumed_scenes or []),
        "sweep_errors": extra_errors,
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
            "benign_errors_ignored_total": benign_ignored_total,
            "benign_errors_ignored_scenes": benign_ignored_scenes,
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


def _fmt(val: Any, spec: str = "{:.1f}", default: str = "n/a") -> str:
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
    if sm.get("benign_errors_ignored_total", 0) > 0:
        lines.append(
            f"- **Ignored benign fresh-sandbox/harness errors:** {sm['benign_errors_ignored_total']} line(s) "
            f"across {sm.get('benign_errors_ignored_scenes', 0)} scene(s) (see JSON `ignored_benign_errors`)"
        )
    if scoreboard.get("resumed_scenes"):
        lines.append(f"- **Resumed (skipped re-run):** {', '.join(scoreboard['resumed_scenes'])}")
    for se in scoreboard.get("sweep_errors", []):
        lines.append(f"- **[SWEEP ERROR]** {se}")
    lines.extend([
        "",
        "## Ranked Bottleneck Scoreboard (Worst -> Best)",
        "",
        "| # | Scene | Sev | Score | Worst 1s FPS | P1 / P2 FPS | Boot load | Own work p90 | GPU wait / est p90 | `>33ms` | Draws max / BufW mean | Audio (gaps / delay / evict / steals) | CDRAM free / used / spill | Err / ShMiss |",
        "|---:|---|---|---:|---:|---|---:|---:|---|---:|---|---|---|---|",
    ])

    for r in scoreboard["scenes"]:
        m = r["metrics"]
        p12 = f"{_fmt(m['phase1_fps'], default='-')} / {_fmt(m['phase2_fps'], default='-')}"
        if m["phase1_fps"] is None and m["scoreboard_fps"] is not None:
            p12 = f"sb {_fmt(m['scoreboard_fps'])}"
        elif (
            m["worst_phase_fps"] is not None
            and m["phase1_fps"] is not None
            and m["phase2_fps"] is not None
            and m["worst_phase_fps"] < min(m["phase1_fps"], m["phase2_fps"]) - 0.05
        ):
            p12 = f"{p12} (min {m['worst_phase_fps']:.1f})"
        boot_col = _fmt(m.get("boot_load_s"), "{:.1f}s")
        gpu_col = (
            f"{_fmt(m['gpu_wait_p90_ms'], default='-')} / {_fmt(m['gpu_est_ms_p90'], default='-')}"
            if (m["gpu_wait_p90_ms"] is not None or m["gpu_est_ms_p90"] is not None)
            else "n/a"
        )
        draws_buf = f"{_fmt(m['device_draws_max'], '{:.0f}')} / {_fmt(m['buf_writes_mean'], '{:.0f}')}"
        audio_col = (
            f"{m['au_out_gaps_total'] if m['au_out_gaps_total'] is not None else 'n/a'} / "
            f"{_fmt(m['au_start_delay_ms_max'], '{:.0f}ms')} / "
            f"{m['decode_cache_evictions'] if m['decode_cache_evictions'] is not None else 'n/a'} / "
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
            f"{_fmt(m['worst_1s_fps'])} | {p12} | {boot_col} | {_fmt(m['own_work_p90_ms'])} ms | {gpu_col} | "
            f"{m['spikes_over_33ms_count']} | {draws_buf} | {audio_col} | {cdram_col} | {err_sh} |"
        )

    hs = scoreboard["hotspots"]

    lines.extend(["", "## `< 55 FPS` Rolling 1-Second Windows", ""])
    if not hs["sub_55_fps"]:
        lines.append("- None.")
    else:
        for item in hs["sub_55_fps"]:
            eps = ", ".join(
                f"f{e['start_frame']}-{e['end_frame']} ({e['duration_s']:.2f}s, min {e['worst_fps']:.1f} fps, own_p90={e['worst_own_work_p90_ms']:.1f}ms)"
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
                f"- `{item['scene']}`: gaps={item['au_out_gaps_total'] if item['au_out_gaps_total'] is not None else 'n/a'}, "
                f"max_start_delay={_fmt(item['au_start_delay_ms_max'], '{:.1f}ms')}, "
                f"decode_evictions={item['decode_cache_evictions'] if item['decode_cache_evictions'] is not None else 'n/a'}, "
                f"steals={_fmt(item['fmod_steals_per_sec'], '{:.1f}/s')}, "
                f"revives={_fmt(item['fmod_revives_per_sec'], '{:.1f}/s')}, "
                f"drops={item['fmod_drops_total'] if item['fmod_drops_total'] is not None else 'n/a'}, "
                f"silent={item['fmod_playing_silently']}"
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
                f"tex_spill={_fmt(item['tex_spill_mib'], '{:.2f}')} MiB "
                f"({item['tex_spill_events'] if item['tex_spill_events'] is not None else 'n/a'} spill event(s))"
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
    transition_seconds: float | None = None,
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
    if transition_seconds is not None and phase_seconds is None:
        raise ValueError("--transition-seconds requires --phase-seconds")
    if phase_seconds is not None and phase_seconds < 5.0:
        raise ValueError(f"--phase-seconds must be >= 5.0, got {phase_seconds}")
    if transition_seconds is not None and transition_seconds < 0.0:
        raise ValueError(f"--transition-seconds must be >= 0.0, got {transition_seconds}")
    if death_seconds is not None and death_seconds < 0:
        raise ValueError(f"--death-seconds must be >= 0, got {death_seconds}")
    if max_frames is not None and max_frames <= 0:
        raise ValueError(f"--frames must be positive, got {max_frames}")
    if timeout <= 0:
        raise ValueError(f"--timeout must be positive, got {timeout}")

    # Resolve all paths up front to absolute paths (preflight_sweep chdirs into work_dir).
    out_abs = out_dir.resolve()
    repo_abs = repo_root.resolve()
    rad_abs = radical_root.resolve() if radical_root is not None else None
    exe_abs = radical_exe.resolve() if radical_exe is not None else None
    game_abs = game_dir.resolve() if game_dir is not None else None
    ga_abs = game_assembly.resolve() if game_assembly is not None else None
    schemas_abs = schemas_dir.resolve() if schemas_dir is not None else None
    cache_abs = shader_cache.resolve() if shader_cache is not None else None
    vpk_abs = vpk.resolve() if vpk is not None else None

    t0 = time.perf_counter()
    runs_root = out_abs / "runs"
    results: list[dict[str, Any]] = []
    resumed_scenes: list[str] = []
    sweep_errors: list[str] = []

    if mode == "score":
        if not out_abs.is_dir():
            raise ValueError(f"--out-dir does not exist for --mode score: {out_abs}")
        # Fail closed (exit 2) if any requested scene is missing its run directory / telemetry files.
        scene_run_dirs: list[tuple[SceneSpec, Path]] = []
        missing_inputs: list[str] = []
        for spec in scenes:
            sdir = runs_root / spec.scene
            if not sdir.is_dir() and (out_abs / spec.scene).is_dir():
                sdir = out_abs / spec.scene
            located = locate_scene_run_dir(sdir) if sdir.is_dir() else None
            if located is None:
                missing_inputs.append(f"{spec.scene} ({sdir})")
            else:
                scene_run_dirs.append((spec, located))
        if missing_inputs:
            raise ValueError(
                f"missing scene telemetry inputs for --mode score: {', '.join(missing_inputs)}"
            )
        for spec, located in scene_run_dirs:
            try:
                results.append(
                    score_scene_run(
                        spec,
                        located,
                        radical_root=rad_abs,
                        low_cdram_mib=low_cdram_mib,
                        strict_validation=True,
                    )
                )
            except Exception as exc:
                results.append(make_failed_scene_result(spec, str(exc), mode="score", run_dir=located))
    elif mode == "pc":
        if exe_abs is None or game_abs is None or ga_abs is None or schemas_abs is None:
            raise ValueError(
                "missing PC runner path(s): --radical-exe, --game, --game-assembly, and --schemas are required in --mode pc"
            )
        for p, lbl in ((exe_abs, "radical.exe"), (ga_abs, "GameAssembly.dll")):
            if not p.is_file():
                raise ValueError(f"{lbl} not found: {p}")
        for p, lbl in ((game_abs, "--game"), (schemas_abs, "--schemas")):
            if not p.is_dir():
                raise ValueError(f"{lbl} directory not found: {p}")
        if cache_abs is not None and not cache_abs.is_file():
            raise ValueError(f"--shader-cache file not found: {cache_abs}")

        runs_root.mkdir(parents=True, exist_ok=True)
        for spec in scenes:
            sdir = (runs_root / spec.scene).resolve()
            completed_dir = is_scene_run_complete(spec, sdir, is_vita=False) if resume else None
            gpu_cost_on = False
            if completed_dir is not None:
                resumed_scenes.append(spec.scene)
                gpu_cost_on = (completed_dir / "gpu-cost.tsv").is_file()
                print(f"[resume] skipping {spec.scene} ({completed_dir})", flush=True)
                target_dir = completed_dir
            else:
                _clean_stale_scene_files(sdir)
                env, gpu_cost_on = build_pc_scene_env(
                    spec,
                    repo_abs,
                    sdir,
                    shader_cache=cache_abs,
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
                frames = _effective_scene_frames(spec, mode="pc", max_frames=max_frames)
                print(f"[pc] running {spec.scene} ({spec.driver}, frames={frames})...", flush=True)
                try:
                    rc = ps._run_radical_headless(
                        exe_abs,
                        game_abs,
                        ga_abs,
                        schemas_abs,
                        sdir,
                        frames,
                        env,
                        timeout=timeout,
                    )
                except Exception as exc:
                    results.append(make_failed_scene_result(spec, f"PC run failed: {exc}", mode="pc-vita-emulated", run_dir=sdir))
                    continue
                if rc != 0:
                    results.append(
                        make_failed_scene_result(
                            spec,
                            f"radical.exe exited with code {rc}",
                            mode="pc-vita-emulated",
                            run_dir=sdir,
                        )
                    )
                    continue
                target_dir = sdir
            try:
                results.append(
                    score_scene_run(
                        spec,
                        target_dir,
                        is_vita_log=False,
                        expect_shader_cache=gpu_cost_on,
                        radical_root=rad_abs,
                        low_cdram_mib=low_cdram_mib,
                        strict_validation=True,
                    )
                )
            except Exception as exc:
                results.append(make_failed_scene_result(spec, f"scoring failed: {exc}", mode="pc-vita-emulated", run_dir=target_dir))
    elif mode == "vita":
        clean_host = (host or "").strip()
        if not clean_host:
            raise ValueError("--host <explicit-host> is required in --mode vita (no default host is permitted)")
        if rad_abs is None or not (rad_abs / "tools" / "vita-console" / "run.py").is_file():
            raise ValueError(
                "Radical checkout with tools/vita-console/run.py is required in --mode vita (pass --radical)"
            )
        if vpk_abs is None or not vpk_abs.is_file():
            raise ValueError(f"--vpk file not found: {vpk_abs}")
        if deploy not in VALID_DEPLOY_MODES:
            raise ValueError(f"invalid --deploy {deploy!r} (valid: {', '.join(VALID_DEPLOY_MODES)})")

        dev = device_mod if device_mod is not None else _load_vita_device_module(rad_abs)
        # Validate host/local-config admission up front (fail-closed ValueError -> exit 2).
        _call_wrapper_env(dev, clean_host)

        runs_root.mkdir(parents=True, exist_ok=True)
        touched_console = False
        try:
            for spec in scenes:
                sdir = (runs_root / spec.scene).resolve()
                completed_dir = is_scene_run_complete(spec, sdir, is_vita=True) if resume else None
                if completed_dir is not None:
                    resumed_scenes.append(spec.scene)
                    print(f"[resume] skipping {spec.scene} ({completed_dir})", flush=True)
                    target_dir = completed_dir
                else:
                    sdir.mkdir(parents=True, exist_ok=True)
                    # Snapshot existing subdirs before launch so a failed launch can NEVER reuse stale telemetry.
                    pre_existing = {p.name for p in sdir.iterdir()}
                    frames = _effective_scene_frames(spec, mode="vita", max_frames=max_frames)
                    cmd = build_vita_lock_command(
                        spec,
                        clean_host,
                        vpk_abs,
                        sdir,
                        rad_abs,
                        repo_abs,
                        deploy=deploy,
                        lock_wait=lock_wait,
                        holder=holder,
                        phase_seconds_override=phase_seconds,
                        transition_seconds=transition_seconds,
                        death_seconds_override=death_seconds,
                        max_frames=max_frames,
                        extra_env=extra_env,
                    )
                    lock_env = _call_wrapper_env(dev, clean_host)
                    creationflags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
                    print(f"[vita] running {spec.scene} on {clean_host} (--deploy {deploy} --screen off)...", flush=True)
                    touched_console = True
                    try:
                        proc = subprocess.run(
                            cmd,
                            env=lock_env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            creationflags=creationflags,
                            timeout=max(timeout, spec.vita_seconds + lock_wait + 120),
                        )
                        rc = int(proc.returncode)
                        run_output = getattr(proc, "stdout", None) or ""
                        if run_output:
                            print(run_output, end="" if run_output.endswith("\n") else "\n", flush=True)
                    except Exception as exc:
                        results.append(make_failed_scene_result(spec, f"Vita run failed: {exc}", mode="vita-console", run_dir=sdir))
                        continue

                    fresh_dir = locate_scene_run_dir(sdir, ignore_names=pre_existing)
                    if rc != 0:
                        early_ok, early_detail = _is_clean_early_vita_quit(
                            spec,
                            run_output,
                            fresh_dir,
                            requested_frames=frames,
                        )
                        if not early_ok:
                            results.append(
                                make_failed_scene_result(
                                    spec,
                                    f"run.py exited with code {rc} ({early_detail})",
                                    mode="vita-console",
                                    run_dir=fresh_dir or sdir,
                                )
                            )
                            continue
                        print(f"[vita] {spec.scene}: accepted {early_detail}", flush=True)
                    elif fresh_dir is None:
                        results.append(
                            make_failed_scene_result(
                                spec,
                                "run.py exited 0 but produced no fresh run directory",
                                mode="vita-console",
                                run_dir=sdir,
                            )
                        )
                        continue
                    target_dir = fresh_dir
                try:
                    results.append(
                        score_scene_run(
                            spec,
                            target_dir,
                            is_vita_log=True,
                            radical_root=rad_abs,
                            low_cdram_mib=low_cdram_mib,
                            strict_validation=True,
                        )
                    )
                except Exception as exc:
                    results.append(make_failed_scene_result(spec, f"scoring failed: {exc}", mode="vita-console", run_dir=target_dir))
        finally:
            if touched_console:
                try:
                    rest_rc = rest_vita_console(
                        clean_host,
                        rad_abs,
                        lock_wait=min(120, lock_wait),
                        holder=holder,
                        device_mod=dev,
                    )
                    if rest_rc != 0:
                        msg = f"console screen-off rest failed with exit code {rest_rc}"
                        sweep_errors.append(msg)
                        print(f"[vita] ERROR: {msg}", file=sys.stderr, flush=True)
                except Exception as rest_exc:
                    msg = f"console screen-off rest raised error: {rest_exc}"
                    sweep_errors.append(msg)
                    print(f"[vita] ERROR: {msg}", file=sys.stderr, flush=True)

    scoreboard = build_scoreboard(
        results,
        mode=mode,
        tier=tier,
        elapsed_seconds=time.perf_counter() - t0,
        resumed_scenes=resumed_scenes,
        sweep_errors=sweep_errors,
    )
    write_scoreboard_outputs(scoreboard, out_abs)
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
    ap.add_argument("--transition-seconds", type=float, default=None, help="minimum transition seconds (requires --phase-seconds)")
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

    if args.transition_seconds is not None and args.phase_seconds is None:
        print("error: --transition-seconds requires --phase-seconds", file=sys.stderr)
        return 2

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
            elif s.measure_window is not None:
                cfg = f"window=f{s.measure_window[0]}-{s.measure_window[1]}"
            else:
                cfg = f"frames={s.frames}"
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
