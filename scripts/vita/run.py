"""Runs Rubinite's Vita build on Vita3K on the Vita host (Radical's tools/recovered/vita_emu.sh), holding the staged data it reads.

    python -I scripts/vita/run.py [--vpk <vpk>] [--out work/vita/emu] [vita_emu.sh options ...]

The run reads the versions stage_data.py published, not the links: vita_emu.sh gets the stage request
(--stage-request ux0:radical-data/rubinite/stage.request, the single commit point naming the Data and typetrees
version folders) and the port's staging lock (--stage-lock stage-rubinite). On the Vita host it reads the request once under
that lock and holds both folders (a shared flock on <version>.hold) in its remote session and inside the emulator's
container, so the holds last as long as the emulator, however the session ends; the game gets the folders as
RADICAL_DATA and RADICAL_SCHEMAS. Vita3K follows the Vita host's links on every open, so a run that read through the links
would see a publish made while it runs; held, a publish neither changes its data nor deletes it.

Every other option goes to vita_emu.sh as it is (--frames, --seconds, --env, --instance, --clear-saves, ...). With an
--env RADICAL_DATA or RADICAL_SCHEMAS of the caller's own, the request isn't used and nothing is held.
"""

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_VPK = REPO / "work" / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"
DEFAULT_OUT = REPO / "work" / "vita" / "emu"


def stage_data():
    spec = importlib.util.spec_from_file_location("rubinite_stage_data", HERE / "stage_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def own_envs(rest):
    """The RADICAL_* names the caller passes with --env themselves."""
    names = set()
    for i, arg in enumerate(rest):
        if arg == "--env" and i + 1 < len(rest):
            names.add(rest[i + 1].split("=", 1)[0])
        elif arg.startswith("--env="):
            names.add(arg[len("--env="):].split("=", 1)[0])
    return names


def find_bash(radical=None):
    if radical is not None:
        helper = Path(radical) / "tools" / "find_bash.py"
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("radical_find_bash", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.find_bash() or "bash"
    return "bash"


def command(radical, vpk, out, rest, request=None, lock=None):
    cmd = [find_bash(radical), str(Path(radical) / "tools" / "recovered" / "vita_emu.sh"), "--vpk", str(vpk), "--out", str(out)]
    if request:
        cmd += ["--stage-request", request, "--stage-lock", lock]
    return cmd + list(rest)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vpk", default=str(DEFAULT_VPK))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    a, rest = ap.parse_known_args(argv)
    st = stage_data()
    st.destinations(st.load_pack())  # the pack's vita.data must be this port's staging subtree
    own = own_envs(rest) & {"RADICAL_DATA", "RADICAL_SCHEMAS"}
    request = None if own else st.vita_path(st.REQUEST)
    if request:
        print(f"holding what {request} names, for the run")
    cmd = command(st.RADICAL, Path(a.vpk).resolve(), Path(a.out).resolve(), rest, request, st.LOCK_NAME)
    sys.stdout.flush()
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
