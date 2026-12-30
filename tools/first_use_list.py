"""Makes recovered/first-use.txt, the list of what Rubinite loads on first use after each scene is up (Radical's
docs/run-harness.md#first-use-lists), from traces of this port's deterministic routes. The stager ships it with the data as
Data/radical-first-use.txt; Radical's Vita host then loads (or reads ahead) each scene's list during that scene's own
load, instead of on a visible frame.

    RADICAL_ROOT=<radical> python -I tools/first_use_list.py --radical <radical.exe> --schemas <typetrees>
        [--game-assembly <GameAssembly.dll>] [--game <install>] [--work work/first-use] [--out recovered/first-use.txt]

The routes (tools/reference-capture/routes): the fourteen fights' win routes (docs/fights.md), story-tutorial
(TitleMenu, a new game, Intro, Prologue, TutorialLevel), and savemenu-open with the save the story route wrote (the SaveMenu's first open with a
saved game), then the fourteen fights as RubFightBench starts and plays them (docs/fights.md, "Bench"): the warp
straight into the fight that the console's scoreboard measures, with what its walk-ins and its fighting use (aiming,
for one) that a win route may not. Each runs hidden and silent at RADICAL_FIXED_DT=50 with
RADICAL_SYSTEM_LANGUAGE=English (as tools/determinism.py runs them) and RADICAL_FIRST_USE_TRACE; RUBINITE_FMOD_EVENTS
must be set (docs/vita.md). Radical's tools/first_use.py merges the traces. The same routes on the same data give the
same list: run this again when the routes, the game's data or what the port changes in it (passes, compat) change.
--reuse keeps the traces a run of this already wrote in --work.

--device-traces adds traces recorded on the PS Vita (tools/vita-console/run.py game with
RADICAL_FIRST_USE_TRACE=ux0:data/radical-game/RUBI00001/first-use-trace.tsv, the trace in each run's folder): what only
the Vita does. Its cuts (VitaLowCuts' material copies, the arena and boss script cuts) draw materials and shader
variants the PC never draws, and its scene prewarm, held to the fast-memory budget, leaves textures to their first
draw that the PC's load uploads. Run the fourteen fights' benches once each (docs/vita.md, "First-use list") and pass
their traces; the merge is a union, so traces made with an older list in effect are enough.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "scripts"))
import determinism  # noqa: E402
import locate  # noqa: E402

ROUTES = REPO / "tools" / "reference-capture" / "routes"
# (route, frames): past each boss's death and the exit, as the PC gates run them.
BOSSES = [("beast-win", 16100), ("guardian-win", 13100), ("ghost-win", 13100), ("eyes-tree-win", 5700),
          ("master-win", 8700), ("nestling-win", 9300), ("plague-root-win", 8100), ("queen-win", 10300),
          ("witch-win", 10000), ("plague-win", 7100), ("cult-win", 8100), ("guardian2-win", 8600),
          ("witch-first-run-win", 10400), ("dark-ruby-win", 7700)]
STORY = ("story-tutorial", 20200)
# RubFightBench's fights (docs/fights.md): the scene, warped to; its pad walk-in in routes/bench/ when it has one. The
# bench quits once its segment is measured, well within these frames.
BENCH = ["BeastLevel", "GuardianLevel", "GhostLevel", "EyesTreeLevel", "MasterLevel", "NestlingLevel",
         "PlagueRootLevel", "QueenLevel", "WitchLevel", "PlagueLevel", "CultLevel", "GuardianLevel2",
         "Witch_FirstRunLevel", "DarkRubyLevel"]
BENCH_FRAMES = 5000
SAVEMENU = ("savemenu-open", 1300)
SAVE_FOLDER = Path("Cup Dog Games") / "Rubinite"
DEFAULT_SCENE_CUTS = REPO / "work" / "scene-cuts" / "files"
# SceneTransition (level50) is an empty 0-GO holding scene used by LevelLoader.SwitchToOtherScene;
# textures recorded under it belong to DontDestroyOnLoad GamePlayCore/Ruby and would otherwise
# trigger ~628 ms of redundant read-ahead I/O on every scene transition.
EXCLUDED_SCENES = ("SceneTransition",)


def prune_scenes(path, drop_scenes=EXCLUDED_SCENES):
    """Deterministically removes all rows whose scene column matches `drop_scenes` (case-insensitive).
    Preserves original line endings, headers, ordering, and every other line byte-for-byte, and leaves
    the file untouched when zero rows match."""
    wanted = {s.lower() for s in drop_scenes}
    p = Path(path)
    text = p.read_bytes().decode("utf-8")
    kept = []
    removed = 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if not stripped.startswith("#") and stripped.strip():
            parts = stripped.split("\t")
            if parts and parts[0].lower() in wanted:
                removed += 1
                continue
        kept.append(line)
    if removed:
        p.write_bytes("".join(kept).encode("utf-8"))
    return removed


def prune_lp_textures(path, drop_keys):
    """Deterministically removes `tex` rows flagged `LP` whose (file.lower(), path_id) is in `drop_keys`.
    Preserves original line endings, headers, ordering, and every other line byte-for-byte, and leaves the
    file untouched when zero rows match."""
    wanted = {(f.lower(), int(pid)) for f, pid in drop_keys}
    p = Path(path)
    text = p.read_bytes().decode("utf-8")
    kept = []
    removed = 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if not stripped.startswith("#") and stripped.strip():
            parts = stripped.split("\t")
            if len(parts) >= 5 and parts[1] == "tex" and parts[4] == "LP":
                try:
                    key = (parts[2].lower(), int(parts[3]))
                except ValueError:
                    key = None
                if key in wanted:
                    removed += 1
                    continue
        kept.append(line)
    if removed:
        p.write_bytes("".join(kept).encode("utf-8"))
    return removed


def apply_trace_env(env, trace, scene_cuts=None, no_font_atlas_unload=False):
    """Applies trace, scene-cut overlay, and font-atlas-unload settings to a route's env dict."""
    env["RADICAL_FIRST_USE_TRACE"] = str(trace)
    # Trace what the game loads by itself: no list, not even one staged in the data folder.
    env["RADICAL_FIRST_USE"] = "none"
    if scene_cuts:
        env["RADICAL_DATA_OVERLAY"] = str(scene_cuts)
    else:
        env.pop("RADICAL_DATA_OVERLAY", None)
    if no_font_atlas_unload:
        # Override any inherited RUBINITE_FONT_ATLAS_UNLOAD or RADICAL_GAME_FONT_ATLAS_UNLOAD=1.
        env["RUBINITE_FONT_ATLAS_UNLOAD"] = "0"
        env.pop("RADICAL_GAME_FONT_ATLAS_UNLOAD", None)
    else:
        env["RUBINITE_FONT_ATLAS_UNLOAD"] = "1"
    return env


def _parse_key(spec):
    if ":" not in spec:
        raise argparse.ArgumentTypeError(f"expected <file>:<path_id>, got {spec!r}")
    fname, pid = spec.rsplit(":", 1)
    return fname.strip(), int(pid.strip())


def bench_env(scene):
    env = dict(os.environ)
    env.update(RADICAL_WINDOW="hidden", RADICAL_AUDIO="null", RADICAL_FIXED_DT="50", RADICAL_SYSTEM_LANGUAGE="English",
               RADICAL_GAME_BENCH_SCENE=scene, RADICAL_GAME_BENCH_AB="none:15:1", RADICAL_GAME_BENCH_WARMUP="3",
               RADICAL_GAME_BENCH_QUIT="1")
    pad = ROUTES / "bench" / f"{scene}.txt"
    if pad.is_file():
        env["RADICAL_INPUT_SCRIPT"] = str(pad.resolve())
    else:
        env.pop("RADICAL_INPUT_SCRIPT", None)
    for k in ("RADICAL_TEST_CALLS", "RADICAL_TEST_CALLS_ALLOW"):
        env.pop(k, None)
    return env


def run(a, route, frames, saves_from=None, bench=None):
    work = (a.work / route).resolve()
    trace = work / "first-use-trace.tsv"
    if a.reuse and trace.is_file() and trace.stat().st_size:
        print(f"{route}: reusing {trace}")
        return work, trace
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    if saves_from:
        shutil.copytree(saves_from / "sandbox" / SAVE_FOLDER, work / "sandbox" / SAVE_FOLDER)
    if bench:
        env = bench_env(bench)
    else:
        calls = ROUTES / f"{route}-calls.txt"
        env = determinism.build_env(ROUTES / f"{route}.txt", calls)
        env["RADICAL_TEST_CALLS_ALLOW"] = determinism.allowlist(calls)
    apply_trace_env(env, trace, scene_cuts=a.scene_cuts, no_font_atlas_unload=a.no_font_atlas_unload)
    cmd = [str(a.radical), "--game", str(a.game), "--game-assembly", str(a.game_assembly), "--schemas", str(a.schemas),
           "--work", str(work), "--frames", str(frames)]
    print(f"{route}: {frames} frames")
    with open(work / "stdout.txt", "w", encoding="utf-8") as out:
        subprocess.run(cmd, cwd=work, env=env, stdout=out, stderr=subprocess.STDOUT, check=False)
    if not trace.is_file() or trace.stat().st_size == 0:
        sys.exit(f"{route}: no trace ({work / 'run' / 'radical.log'})")
    return work, trace


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--radical", type=Path)
    ap.add_argument("--schemas", type=Path)
    ap.add_argument("--game")
    ap.add_argument("--game-assembly", type=Path,
                    default=REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll")
    ap.add_argument("--work", type=Path, default=REPO / "work" / "first-use")
    ap.add_argument("--out", type=Path, default=REPO / "recovered" / "first-use.txt")
    ap.add_argument("--reuse", action="store_true", help="keep traces already in --work")
    ap.add_argument("--scene-cuts", type=Path, default=None,
                    help="scene-cut level overlay dir (default: work/scene-cuts/files if present)")
    ap.add_argument("--no-scene-cuts", action="store_true", help="trace whole level files without scene cuts")
    ap.add_argument("--no-font-atlas-unload", action="store_true",
                    help="trace with VitaFontAtlases disabled (default: RUBINITE_FONT_ATLAS_UNLOAD=1)")
    ap.add_argument("--prune-lp", type=_parse_key, nargs="+", default=None,
                    help="deterministically prune matching <file>:<path_id> LP texture rows from --out and exit")
    ap.add_argument("--prune-scenes", nargs="+", default=None,
                    help="deterministically prune all rows for matching scene names from --out and exit")
    ap.add_argument("--device-traces", type=Path, nargs="*", default=[],
                    help="first-use traces recorded on the PS Vita, merged with the PC routes'")
    a = ap.parse_args()
    if a.prune_lp:
        removed = prune_lp_textures(a.out, a.prune_lp)
        print(f"{a.out}: pruned {removed} LP texture row(s)")
        return 0
    if a.prune_scenes:
        removed = prune_scenes(a.out, a.prune_scenes)
        print(f"{a.out}: pruned {removed} row(s) for scene(s) {', '.join(a.prune_scenes)}")
        return 0
    if not a.radical or not a.schemas:
        ap.error("--radical and --schemas are required unless --prune-lp or --prune-scenes is used")
    if not os.environ.get("RUBINITE_FMOD_EVENTS"):
        sys.exit("RUBINITE_FMOD_EVENTS isn't set (docs/vita.md): the routes play differently without the events")
    if a.no_scene_cuts:
        a.scene_cuts = None
    elif a.scene_cuts is not None:
        a.scene_cuts = a.scene_cuts.resolve()
        if not a.scene_cuts.is_dir():
            sys.exit(f"--scene-cuts not found: {a.scene_cuts}")
    elif DEFAULT_SCENE_CUTS.is_dir():
        a.scene_cuts = DEFAULT_SCENE_CUTS.resolve()
    a.radical, a.schemas, a.game_assembly = a.radical.resolve(), a.schemas.resolve(), a.game_assembly.resolve()
    a.game = determinism.game_install(a.game)
    a.work = a.work.resolve()
    traces = []
    for route, frames in BOSSES:
        traces.append(run(a, route, frames)[1])
    story_work, story_trace = run(a, *STORY)
    traces.append(story_trace)
    traces.append(run(a, *SAVEMENU, saves_from=story_work)[1])
    for scene in BENCH:
        traces.append(run(a, f"bench-{scene}", BENCH_FRAMES, bench=scene)[1])
    for t in a.device_traces:
        if not t.is_file():
            sys.exit(f"{t}: no such trace")
        traces.append(t.resolve())
    tool = locate.radical(exe=False) / "tools" / "first_use.py"
    subprocess.run([sys.executable, "-I", str(tool), "make", *map(str, traces), "-o", str(a.out.resolve())], check=True)
    removed = prune_scenes(a.out.resolve(), EXCLUDED_SCENES)
    if removed:
        print(f"{a.out}: pruned {removed} excluded scene row(s) ({', '.join(EXCLUDED_SCENES)})")


if __name__ == "__main__":
    sys.exit(main())
