"""Build a browser release on a trusted host with the local game and compiler."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def run(script, *args):
    subprocess.run([sys.executable, "-I", script, *args], cwd=REPO, check=True)


def main():
    if not os.environ.get("RADICAL_ROOT"):
        sys.exit("Set RADICAL_ROOT to the built Radical checkout")
    schemas = Path(os.environ["RADICAL_ROOT"]).resolve() / "work" / "typetrees"
    run("tools/textures/build_pack.py", "--no-atlas-compact")
    run("recovered/build.py", "--arch", "armv7", "--backend", "dn2cpp", "--dn2cpp-trim-reflection",
        "--precompile-shaders", "--precompile-backend", "psp2cgc", "--schemas", schemas)
    with tempfile.TemporaryDirectory(dir=REPO / "work", prefix="web-release-") as tmp:
        staged = Path(tmp) / "data"
        run("scripts/vita/stage_data.py", "--local", staged, "--no-scene-cuts", "--schemas", schemas)
        run("scripts/vita/stage_web.py", "--staged", staged, "--schemas", schemas, "--bundle")


if __name__ == "__main__":
    main()
