"""Runs one Radical route twice with the same inputs and says whether the runs are identical, frame for frame.

    python -I tools/determinism.py --radical <radical.exe> --schemas <typetrees> --route <input script> \
        --calls <RADICAL_TEST_CALLS file> --frames <n> [--runs 2] [--game <install>] [--work <dir>] \
        [--system-language English | --no-system-language]

Each run is hidden and silent at RADICAL_FIXED_DT=50 with RADICAL_SYSTEM_LANGUAGE=English (by default;
override with --system-language or disable with --no-system-language) and RUBINITE_TRACE_EXACT=1, so RubTrace
(installed by the calls
file) logs a RUB_DET line every FixedUpdate and frame: full-precision times, the player's and level boss's positions
and velocities, and a probe of UnityEngine.Random's state. The script compares those lines and prints the first one
that differs, with the lines before it. Exit 0 when every run matches the first, 1 otherwise.

Each run gets an emptied folder, --work's run<i> (Radical saves into <folder>/sandbox, and a run that finds an earlier
run's saves plays differently). The test-call allowlist is taken from the calls file's RADICAL_TEST_CALLS_ALLOW
comment. The game assembly is this repo's work/recovered-build/x64-dn2cpp/GameAssembly.dll unless --game-assembly says
otherwise.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def game_install(arg):
    if arg:
        return Path(arg)
    if os.environ.get("RUBINITE_GAME"):
        return Path(os.environ["RUBINITE_GAME"])
    pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
    return Path(pack["game"]["install"])


def allowlist(calls):
    m = re.search(r'RADICAL_TEST_CALLS_ALLOW="([^"]+)"', Path(calls).read_text(encoding="utf-8"))
    if not m:
        sys.exit(f"{calls}: no RADICAL_TEST_CALLS_ALLOW comment")
    return m.group(1)


def build_env(route, calls, system_language="English", no_system_language=False, base_env=None):
    env = dict(os.environ if base_env is None else base_env)
    env.update(
        RADICAL_WINDOW="hidden",
        RADICAL_AUDIO="null",
        RADICAL_FIXED_DT="50",
        RUBINITE_TRACE_EXACT="1",
        RADICAL_INPUT_SCRIPT=str(Path(route).resolve()),
        RADICAL_TEST_CALLS=str(Path(calls).resolve()),
        RADICAL_TEST_CALLS_ALLOW=allowlist(calls),
    )
    lang = (system_language or "").strip()
    if no_system_language or lang.lower() in ("", "none", "system", "off"):
        env.pop("RADICAL_SYSTEM_LANGUAGE", None)
    else:
        env["RADICAL_SYSTEM_LANGUAGE"] = lang
    return env


def run(a, i):
    work = (a.work / f"run{i}").resolve()
    # Radical saves into <work>/sandbox: a run in a folder an earlier run used starts from that run's saves and settings.
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    env = build_env(a.route, a.calls, a.system_language, a.no_system_language)
    cmd = [str(a.radical), "--game", str(game_install(a.game)), "--game-assembly", str(a.game_assembly),
           "--schemas", str(a.schemas), "--work", str(work), "--frames", str(a.frames)]
    with open(work / "stdout.txt", "w", encoding="utf-8") as out:
        subprocess.run(cmd, cwd=work, env=env, stdout=out, stderr=subprocess.STDOUT, check=False)
    lines = []
    with open(work / "run" / "radical.log", encoding="utf-8", errors="replace") as f:
        for line in f:
            k = line.find("RUB_DET ")
            if k >= 0:
                lines.append(line[k:].rstrip("\n"))
    print(f"run {i}: {len(lines)} RUB_DET lines")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--radical", type=Path, required=True)
    ap.add_argument("--schemas", type=Path, required=True)
    ap.add_argument("--route", required=True)
    ap.add_argument("--calls", required=True)
    ap.add_argument("--frames", type=int, required=True)
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--game")
    ap.add_argument("--game-assembly", type=Path,
                    default=REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll")
    ap.add_argument("--work", type=Path, default=REPO / "work" / "determinism")
    ap.add_argument("--system-language", default="English",
                    help="pin Application.systemLanguage via RADICAL_SYSTEM_LANGUAGE (default: English; "
                         "pass 'none' or 'system' to leave unset)")
    ap.add_argument("--no-system-language", action="store_true",
                    help="do not set RADICAL_SYSTEM_LANGUAGE; use the host's own language")
    a = ap.parse_args()
    # Radical runs in its run folder, so relative paths are taken against the directory the script started in.
    a.radical, a.schemas, a.game_assembly = a.radical.resolve(), a.schemas.resolve(), a.game_assembly.resolve()
    first = run(a, 1)
    if not first:
        sys.exit("no RUB_DET lines: does the calls file install RubTrace?")
    ok = True
    for i in range(2, a.runs + 1):
        other = run(a, i)
        for n, (x, y) in enumerate(zip(first, other)):
            if x != y:
                ok = False
                print(f"run {i} parts from run 1 at RUB_DET line {n}:")
                for p in first[max(0, n - 3):n]:
                    print("   ", p)
                print("  1:", x)
                print(f"  {i}:", y)
                break
        else:
            if len(first) != len(other):
                ok = False
                print(f"run {i}: {len(other)} lines against {len(first)}")
            else:
                print(f"run {i}: identical to run 1")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
