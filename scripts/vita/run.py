"""Runs Rubinite's Vita build on Vita3K on green (Radical's tools/recovered/vita_emu.sh), holding the staged data it reads.

    python -I scripts/vita/run.py [--vpk <vpk>] [--out work/vita/emu] [vita_emu.sh options ...]

Before the run starts, the Data and typetrees versions the staged links name on green are held (stage_data.py
hold_published: under each destination's lock, a shared flock on <version>.hold by a process on green that lives as
long as this one), and the run is given those version folders, not the links: --env RADICAL_DATA=ux0:radical-data/
rubinite/Data.v-<digest> and RADICAL_SCHEMAS=ux0:radical-data/rubinite/typetrees.v-<digest> (Radical's Vita host takes
them over its radical-game.txt). Vita3K follows green's links on every open, so a run that read through the links
would see a publish made while it runs; held, a publish neither changes its data nor deletes it. This is T2D's rule
for its texture pack (t2d-radical scripts/vita/build.py --run).

Every other option goes to vita_emu.sh as it is (--frames, --seconds, --env, --instance, --clear-saves, ...). An --env
RADICAL_DATA or RADICAL_SCHEMAS of the caller's own takes no hold for that folder.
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


def command(radical, vpk, out, rest, data=None, schemas=None):
    cmd = ["bash", str(Path(radical) / "tools" / "recovered" / "vita_emu.sh"), "--vpk", str(vpk), "--out", str(out)]
    if data:
        cmd += ["--env", f"RADICAL_DATA={data}"]
    if schemas:
        cmd += ["--env", f"RADICAL_SCHEMAS={schemas}"]
    return cmd + list(rest)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vpk", default=str(DEFAULT_VPK))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    a, rest = ap.parse_known_args(argv)
    st = stage_data()
    data_remote, schemas_remote = st.destinations(st.load_pack())
    mine = own_envs(rest)
    with st.contextlib.ExitStack() as stack:
        data = None if "RADICAL_DATA" in mine else stack.enter_context(st.hold_published(data_remote))
        schemas = None if "RADICAL_SCHEMAS" in mine else stack.enter_context(st.hold_published(schemas_remote))
        if data:
            print(f"holding {data}")
        if schemas:
            print(f"holding {schemas}")
        cmd = command(st.RADICAL, Path(a.vpk).resolve(), Path(a.out).resolve(), rest, data, schemas)
        sys.stdout.flush()
        return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
