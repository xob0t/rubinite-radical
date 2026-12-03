"""Where this repo's tools find Radical and the optional Rubinite Vita port, and whether Radical matches our API.

Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) scripts/locate.py.

- Radical (xob0t/radical, the engine): RADICAL_ROOT, or else a checkout named `radical` next to this repo. RADICAL is
  a deprecated alias of RADICAL_ROOT, taken with a warning when RADICAL_ROOT isn't set; both set to different
  checkouts is an error. In a worktree under <home>/.t3/worktrees/rubinite-radical/<name>, or under
  <projects>/rubinite-radical/.claude/worktrees/<name>, the search walks up parent directories and also tries
  <parent>/projects/radical, so it finds <home>/.t3/projects/radical.
- The Rubinite Vita port (rubinite-vita, MIT; read-only, OPTIONAL): RUBINITE_PORT, or else a checkout named
  `rubinite-vita` found the same way. It is optional so standalone checkouts and CI work without it; when present,
  tools can look up reference tooling such as Mono.Cecil.dll there.

A checkout counts only if it holds the file that marks it (Radical's tools/recovered/build.py, or rubinite-vita's
port.toml), so a worktree folder of the same name isn't taken for it.

Before a tool uses Radical it checks Radical's tools/api.json against API below.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"
DEFAULT_STEAM_INSTALL = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Rubinite")

# The Radical API versions this repo is written for (Radical's tools/api.json; docs/game-pack.md, "Versions").
API = {"pipeline": 4, "run_harness": 2, "vita_target": 7, "texture_pack": 8, "web_builder": 2}
_reported = set()


def radical_env():
    """(value, variable) for the Radical checkout the environment names, or (None, None). RADICAL_ROOT is the
    variable; RADICAL is a deprecated alias taken with a warning when RADICAL_ROOT isn't set."""
    root, old = os.environ.get("RADICAL_ROOT"), os.environ.get("RADICAL")
    if old:
        if root and Path(root).resolve() != Path(old).resolve():
            sys.exit(
                f"RADICAL_ROOT={root} and RADICAL={old} name two Radical checkouts. RADICAL is a deprecated alias of "
                "RADICAL_ROOT: unset it"
            )
        if not root:
            if "RADICAL" not in _reported:
                _reported.add("RADICAL")
                print("RADICAL is deprecated: set RADICAL_ROOT to the Radical checkout instead",
                      file=sys.stderr, flush=True)
            return old, "RADICAL"
    return (root, "RADICAL_ROOT") if root else (None, None)


def port_env():
    """(value, variable) for the optional Rubinite Vita port checkout the environment names, or (None, None)."""
    root, old = os.environ.get("RUBINITE_PORT"), os.environ.get("RUBINITE_VITA_PORT")
    if old:
        if root and Path(root).resolve() != Path(old).resolve():
            sys.exit(
                f"RUBINITE_PORT={root} and RUBINITE_VITA_PORT={old} name two Rubinite Vita port checkouts. "
                "RUBINITE_VITA_PORT is a deprecated alias of RUBINITE_PORT: unset it"
            )
        if not root:
            if "RUBINITE_VITA_PORT" not in _reported:
                _reported.add("RUBINITE_VITA_PORT")
                print("RUBINITE_VITA_PORT is deprecated: set RUBINITE_PORT to the Rubinite Vita port checkout instead",
                      file=sys.stderr, flush=True)
            return old, "RUBINITE_VITA_PORT"
    return (root, "RUBINITE_PORT") if root else (None, None)


def _find(env, name, marker, required=True):
    given = os.environ.get(env)
    if env == "RADICAL_ROOT":
        given, env = radical_env()
        given, env = given or None, env or "RADICAL_ROOT"
    elif env == "RUBINITE_PORT":
        given, env = port_env()
        given, env = given or None, env or "RUBINITE_PORT"
    if given:
        p = Path(given).resolve()
        if not (p / marker).is_file():
            sys.exit(f"{env}={given}: no {marker} there")
        return p
    for parent in REPO.parents:
        for cand in (parent / name, parent / "projects" / name):
            if (cand / marker).is_file():
                return cand.resolve()
    if not required:
        return None
    sys.exit(f"can't find {name}: set {env} to its checkout (looked next to {REPO} and in each parent's projects/)")


def git_revision(path):
    """The checkout's HEAD, with '+changes' if tracked files differ from it; None if git can't say."""
    if path is None:
        return None
    try:
        rev = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (rev + ("+changes" if dirty else "")) if rev else None


def radical_api(root):
    """Radical's tools/api.json, or exits if missing or malformed."""
    f = Path(root) / "tools" / "api.json"
    if not f.is_file():
        sys.exit(
            f"{root} has no tools/api.json: it is older than the Radical this repo needs "
            f"(pipeline {API['pipeline']}, run harness {API['run_harness']}); update it"
        )
    try:
        api = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        sys.exit(f"{f}: {e}")
    return api


def check_api(root, needs):
    api = radical_api(root)
    for k in needs:
        if api.get(k) != API[k]:
            sys.exit(
                f"Radical at {root} has {k} API {api.get(k)}; this repo is written for {API[k]}. "
                "Use a Radical checkout of that version, or update this repo"
            )
    return api


def exe_status(root):
    """(up to date, why) for Radical's build/radical.exe against its checkout's sources."""
    root = Path(root)
    exe = root / "build" / "radical.exe"
    if not exe.is_file():
        return False, f"no {exe}: build Radical (cmake -G Ninja -B build && cmake --build build)"
    ninja = shutil.which("ninja")
    if ninja and (root / "build" / "build.ninja").is_file():
        try:
            r = subprocess.run([ninja, "-C", str(root / "build"), "-n"], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"ninja -n in {root / 'build'} failed ({e})"
        if r.returncode != 0:
            return False, f"ninja -n in {root / 'build'} failed: {(r.stdout + r.stderr).strip().splitlines()[-1:]}"
        if "no work to do" in r.stdout:
            return True, "up to date (ninja -n: no work to do)"
        steps = [line for line in r.stdout.splitlines() if line.startswith("[")]
        return False, f"{exe} is older than its sources: ninja -n in {root / 'build'} would run {len(steps)} steps"
    newest = max(
        (
            f.stat().st_mtime
            for d in ("runtime", "hosts")
            if (root / d).is_dir()
            for f in (root / d).rglob("*")
            if f.is_file() and f.suffix in (".cpp", ".h", ".c", ".cmake")
        ),
        default=0,
    )
    newest = max([newest] + [(root / f).stat().st_mtime for f in ("CMakeLists.txt",) if (root / f).is_file()])
    if exe.stat().st_mtime < newest:
        return False, f"{exe} is older than a source in runtime/ or hosts/ (no ninja to ask)"
    return True, "newer than every source in runtime/ or hosts/ (no ninja to ask)"


def radical(needs=("pipeline",), exe=True, root=None):
    """Radical's root, checked against tools/api.json and optionally build/radical.exe."""
    if root is not None:
        root = Path(root).resolve()
        if not (root / "tools" / "recovered" / "build.py").is_file():
            sys.exit(f"{root}: no tools/recovered/build.py there")
    else:
        root = _find("RADICAL_ROOT", "radical", "tools/recovered/build.py", required=True)
    api = check_api(root, needs)
    status = ""
    if exe:
        ok, why = exe_status(root)
        if not ok:
            sys.exit(f"Radical at {root}: {why}. Rebuild it: cmake --build {root / 'build'}")
        status = f"; build/radical.exe {why}"
    if root not in _reported:
        _reported.add(root)
        print(
            f"radical: {root} (git {git_revision(root) or 'unknown'}, pipeline API {api.get('pipeline')}, "
            f"run harness API {api.get('run_harness')}{status})",
            file=sys.stderr, flush=True,
        )
    return root


def port(required=False):
    """Optional read-only checkout of xob0t/rubinite-vita (MIT reference tooling), or None if absent."""
    return _find("RUBINITE_PORT", "rubinite-vita", "port.toml", required=required)


def default_game():
    """Default Rubinite install folder (RUBINITE_GAME env var or Steam default)."""
    env = os.environ.get("RUBINITE_GAME")
    if env:
        return Path(env).resolve()
    return DEFAULT_STEAM_INSTALL


def sources():
    """Git revisions and Radical API versions used by a build or run."""
    root = _find("RADICAL_ROOT", "radical", "tools/recovered/build.py", required=True)
    p = port(required=False)
    info = {
        "rubinite-radical": git_revision(REPO),
        "radical": {"path": str(root), "git": git_revision(root), "api": radical_api(root)},
    }
    if p is not None:
        info["rubinite-vita"] = {"path": str(p), "git": git_revision(p)}
    return info


def radical_tools(*subdirs, exe=True, needs=None):
    """Adds Radical's tools/<subdir> folders to sys.path and returns the checked Radical root."""
    want = {"coverage": "run_harness", "recovered": "pipeline"}
    merged = sorted({want.get(s, "pipeline") for s in subdirs} | set(needs or ()))
    root = radical(needs=tuple(merged), exe=exe)
    for s in subdirs:
        sys.path.insert(0, str(root / "tools" / s))
    return root
