"""Makes recovered/first-use.txt, the list of what Rubinite loads on first use after each scene is up (Radical's
docs/first-use.md), from traces of this port's deterministic routes. The stager ships it with the data as
Data/radical-first-use.txt; Radical's Vita host then loads (or reads ahead) each scene's list during that scene's own
load, instead of on a visible frame.

    RADICAL_ROOT=<radical> python -I tools/first_use_list.py --radical <radical.exe> --schemas <typetrees>
        [--game-assembly <GameAssembly.dll>] [--game <install>] [--work work/first-use] [--out recovered/first-use.txt]

The routes (tools/reference-capture/routes): the fourteen fights' win routes (docs/fights.md), story-tutorial
(TitleMenu, a new game, Intro, Prologue, TutorialLevel), and savemenu-open with the save the story route wrote (the SaveMenu's first open with a
saved game). Each runs hidden and silent at RADICAL_FIXED_DT=50 with RADICAL_SYSTEM_LANGUAGE=English (as
tools/determinism.py runs them) and RADICAL_FIRST_USE_TRACE; RUBINITE_FMOD_EVENTS must be set (docs/vita.md). Radical's
tools/first_use.py merges the traces. The same routes on the same data give the same list: run this again when the
routes, the game's data or what the port changes in it (passes, compat) change.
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
SAVEMENU = ("savemenu-open", 1300)
SAVE_FOLDER = Path("Cup Dog Games") / "Rubinite"


def run(a, route, frames, saves_from=None):
    work = (a.work / route).resolve()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    if saves_from:
        shutil.copytree(saves_from / "sandbox" / SAVE_FOLDER, work / "sandbox" / SAVE_FOLDER)
    trace = work / "first-use-trace.tsv"
    calls = ROUTES / f"{route}-calls.txt"
    env = determinism.build_env(ROUTES / f"{route}.txt", calls)
    env["RADICAL_TEST_CALLS_ALLOW"] = determinism.allowlist(calls)
    env["RADICAL_FIRST_USE_TRACE"] = str(trace)
    # Trace what the game loads by itself: no list, not even one staged in the data folder.
    env["RADICAL_FIRST_USE"] = "none"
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
    ap.add_argument("--radical", type=Path, required=True)
    ap.add_argument("--schemas", type=Path, required=True)
    ap.add_argument("--game")
    ap.add_argument("--game-assembly", type=Path,
                    default=REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll")
    ap.add_argument("--work", type=Path, default=REPO / "work" / "first-use")
    ap.add_argument("--out", type=Path, default=REPO / "recovered" / "first-use.txt")
    a = ap.parse_args()
    if not os.environ.get("RUBINITE_FMOD_EVENTS"):
        sys.exit("RUBINITE_FMOD_EVENTS isn't set (docs/vita.md): the routes play differently without the events")
    a.radical, a.schemas, a.game_assembly = a.radical.resolve(), a.schemas.resolve(), a.game_assembly.resolve()
    a.game = determinism.game_install(a.game)
    a.work = a.work.resolve()
    traces = []
    for route, frames in BOSSES:
        traces.append(run(a, route, frames)[1])
    story_work, story_trace = run(a, *STORY)
    traces.append(story_trace)
    traces.append(run(a, *SAVEMENU, saves_from=story_work)[1])
    tool = locate.radical(exe=False) / "tools" / "first_use.py"
    subprocess.run([sys.executable, "-I", str(tool), "make", *map(str, traces), "-o", str(a.out.resolve())], check=True)


if __name__ == "__main__":
    sys.exit(main())
