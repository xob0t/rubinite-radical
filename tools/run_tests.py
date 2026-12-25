"""Unified test runner for rubinite-radical.

Discovers and runs all Python unittest suites across the port's four test directories:
  - recovered/tests
  - tools/tests
  - tools/fmod/tests
  - tools/reference-capture/tests

Usage:
    python -I tools/run_tests.py               # run all 4 test directories
    python -I tools/run_tests.py --ci          # run pure-Python CI suites (skip Windows csc / Steam / psp2cgc tests)
    python -I tools/run_tests.py -k pattern    # filter by test filename substring
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

TEST_DIRS = (
    "recovered/tests",
    "tools/tests",
    "tools/fmod/tests",
    "tools/reference-capture/tests",
)

# Tests that require a local Steam install, Windows .NET csc.exe, psp2cgc.exe, or a built Radical binary.
# Everything else runs cleanly in Linux CI with only Python + requirements-dev.txt + xob0t/radical checked out.
LOCAL_ONLY_FILES = frozenset({
    "test_audio_levels.py",  # requires RADICAL_EXE + RUBINITE_GAME_ASSEMBLY + Steam install
})


def discover_test_files(selected_dirs, name_filter=None, ci_only=False):
    files = []
    for rel_dir in selected_dirs:
        d = REPO / rel_dir
        if not d.is_dir():
            continue
        for p in sorted(d.glob("test_*.py")):
            if ci_only and p.name in LOCAL_ONLY_FILES:
                continue
            if name_filter and name_filter.lower() not in p.name.lower():
                continue
            files.append(p)
    return files


def run_suite(files, verbose=False):
    passed = 0
    failed = []
    t0 = time.monotonic()
    for p in files:
        rel = p.relative_to(REPO).as_posix()
        cmd = [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", str(p.parent), "-p", p.name]
        if verbose:
            cmd.append("-v")
        step_t0 = time.monotonic()
        res = subprocess.run(cmd, cwd=str(REPO), capture_output=not verbose, text=True)
        dt = time.monotonic() - step_t0
        if res.returncode == 0:
            passed += 1
            if not verbose:
                last = (res.stderr or res.stdout or "").strip().splitlines()
                summary = last[-1] if last else "OK"
                print(f"PASS  {rel:56s} ({dt:5.1f}s)  {summary}", flush=True)
        else:
            failed.append((rel, res.returncode))
            print(f"FAIL  {rel:56s} ({dt:5.1f}s)  rc={res.returncode}", flush=True)
            if not verbose:
                if res.stdout:
                    print(res.stdout, flush=True)
                if res.stderr:
                    print(res.stderr, flush=True)
    total_dt = time.monotonic() - t0
    print(f"\nSummary: {passed}/{len(files)} test files passed in {total_dt:.1f}s", flush=True)
    if failed:
        print("Failed files:", ", ".join(r for r, _ in failed), flush=True)
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run rubinite-radical unit test suites.")
    ap.add_argument("--ci", action="store_true", help="Skip tests that require a local game install or radical.exe.")
    ap.add_argument("-k", "--filter", dest="name_filter", help="Run only test files whose name contains this substring.")
    ap.add_argument("-v", "--verbose", action="store_true", help="Stream full unittest -v output.")
    ap.add_argument("--dir", action="append", dest="dirs", help="Limit to specific test directory (repeatable).")
    a = ap.parse_args(argv)
    dirs = tuple(a.dirs) if a.dirs else TEST_DIRS
    files = discover_test_files(dirs, name_filter=a.name_filter, ci_only=a.ci)
    if not files:
        sys.exit("No matching test files found.")
    sys.exit(run_suite(files, verbose=a.verbose))


if __name__ == "__main__":
    main()
