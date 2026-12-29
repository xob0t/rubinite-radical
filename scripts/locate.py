"""Where this repo's tools find Radical and the optional Rubinite Vita port, and whether Radical matches our API.

The work is Radical's tools/port_locate.py (Locator, Checkout; Radical's docs/game-pack.md, "Port helpers"). This file
finds Radical's checkout, loads that module from it by path and describes this repo:

- Radical (xob0t/radical, the engine): RADICAL_ROOT (RADICAL is a deprecated alias), or else a checkout named
  `radical` beside this repo or one of its parents, or in their projects/, so a worktree under
  <base>/worktrees/rubinite-radical/<name> finds <base>/projects/radical.
- The Rubinite Vita port (rubinite-vita, MIT; read-only, OPTIONAL): RUBINITE_PORT (RUBINITE_VITA_PORT is a deprecated
  alias), or else a checkout named `rubinite-vita` found the same way, marked by its port.toml. It is optional so
  standalone checkouts and CI work without it; when present, the pack's toolchain.cecil comes from it.

Before a tool uses Radical, Locator checks Radical's tools/api.json against API below.
"""

import hashlib
import importlib.util
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"
DEFAULT_STEAM_INSTALL = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Rubinite")

# The Radical API versions this repo is written for (Radical's tools/api.json; docs/game-pack.md, "Versions").
# port_helpers: this file loads tools/port_locate.py, and the pack takes Radical's repair engine (no toolchain.engine).
API = {"pipeline": 4, "vita_target": 10, "vita_staging": 1, "texture_pack": 8, "web_builder": 6, "web_site": 1, "port_helpers": 1, "texture_subst": 3,
       "scene_cuts": 1}


def _radical_root():
    given = os.environ.get("RADICAL_ROOT") or os.environ.get("RADICAL")
    if given:
        return Path(given).resolve()
    for parent in REPO.parents:
        for cand in (parent / "radical", parent / "projects" / "radical"):
            if (cand / "tools" / "recovered" / "build.py").is_file():
                return cand.resolve()
    sys.exit(f"can't find radical: set RADICAL_ROOT to its checkout (looked next to {REPO} and in each parent's "
             "projects/)")


_file = _radical_root() / "tools" / "port_locate.py"
if not _file.is_file():
    sys.exit(f"{_file.parents[1]} has no tools/port_locate.py: it is older than the Radical this repo needs "
             f"(port_helpers {API['port_helpers']}); update it")
_spec = importlib.util.spec_from_file_location("port_locate", _file)
port_locate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(port_locate)

PORT = port_locate.Checkout("rubinite-vita", env="RUBINITE_PORT", aliases=("RUBINITE_VITA_PORT",),
                            marker="port.toml", required=False)
LOCATOR = port_locate.Locator(REPO, API, checkouts=[PORT])
radical, radical_tools = LOCATOR.radical, LOCATOR.radical_tools
git_revision, exe_status = port_locate.git_revision, port_locate.exe_status


def port(required=False):
    """Optional read-only checkout of xob0t/rubinite-vita (MIT reference tooling), or None if absent."""
    return LOCATOR.checkout("rubinite-vita", required=required)


def default_game():
    """Rubinite's install folder: RUBINITE_GAME, else the Steam default."""
    return LOCATOR.game("RUBINITE_GAME", DEFAULT_STEAM_INSTALL)


def sources():
    """Git revisions and Radical API versions used by a build or run."""
    return LOCATOR.sources("rubinite-radical")


def sha256_file(path, chunk=1 << 20):
    """Streaming SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for data in iter(lambda: f.read(chunk), b""):
            h.update(data)
    return h.hexdigest()


_port_build = None


def load_port_build():
    """Load recovered/build.py under a unique module name (Radical's build.py is 'build')."""
    global _port_build
    if _port_build is None:
        spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _port_build = mod
    return _port_build
