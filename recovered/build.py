"""Builds Rubinite's managed assemblies with Radical's Mono-mode pipeline and this repo's game pack.

Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) recovered/build.py.

    python -I recovered/build.py --check-pins [--game <install>]
    python -I recovered/build.py [options or stages forwarded to Radical's tools/recovered/build.py]

--pack and --work are owned by this wrapper (recovered/, work/) and refused if passed directly.
Before invoking Radical's pipeline, this wrapper verifies Radical's API via scripts/locate.py and records
work/recovered/sources.json.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST_PATH = HERE / "game-pack.json"
sys.path.insert(0, str(HERE.parent / "scripts"))
import locate  # noqa: E402

RESERVED = ("pack", "work")


def reserved(args):
    """Arguments that would set --pack or --work (the option, its = form, or any prefix from two letters on)."""
    out = []
    for a in args:
        if a == "--":
            break
        if not a.startswith("--") or len(a) < 3:
            continue
        name = a[2:].split("=", 1)[0]
        if any(r.startswith(name) for r in RESERVED):
            out.append(a)
    return out


def load_manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_build_pins(install_dir, manifest=None):
    """Verify every pinned file in game.builds against install_dir. Returns (build_name, hashes) or raises ValueError."""
    manifest = load_manifest() if manifest is None else manifest
    install = Path(install_dir).resolve()
    if not install.is_dir():
        raise ValueError(f"game install folder does not exist: {install}")
    builds = manifest["game"]["builds"]
    errors = []
    for build in builds:
        mismatches = []
        actual = {}
        for rel, spec in build["files"].items():
            target = (install / rel).resolve()
            try:
                target.relative_to(install)
            except ValueError:
                mismatches.append(f"{rel}: escapes install directory")
                continue
            if not target.is_file():
                mismatches.append(f"{rel}: missing")
                continue
            size = target.stat().st_size
            digest = sha256_file(target)
            actual[rel] = {"size": size, "sha256": digest}
            if size != spec["size"]:
                mismatches.append(f"{rel}: size {size} != expected {spec['size']}")
            elif digest != spec["sha256"]:
                mismatches.append(f"{rel}: sha256 {digest} != expected {spec['sha256']}")
        if not mismatches:
            return build["name"], actual
        errors.append(f"{build['name']}: " + "; ".join(mismatches))
    raise ValueError("build identity check failed:\n  " + "\n  ".join(errors))


def command(radical_root, args):
    return [
        sys.executable,
        "-I",
        str(radical_root / "tools" / "recovered" / "build.py"),
        "--pack",
        str(HERE),
        "--work",
        str(locate.WORK),
        *args,
    ]


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    bad = reserved(args)
    if bad:
        sys.exit(f"{', '.join(bad)}: --pack and --work are set by this wrapper (recovered/, work/)")

    if "--check-pins" in args:
        idx = args.index("--check-pins")
        rest = args[:idx] + args[idx + 1:]
        game_dir = None
        if "--game" in rest:
            gi = rest.index("--game")
            if gi + 1 >= len(rest):
                sys.exit("--game needs a path")
            game_dir = Path(rest[gi + 1])
        else:
            manifest = load_manifest()
            game_dir = Path(manifest["game"].get("install") or locate.default_game())
        try:
            name, hashes = verify_build_pins(game_dir)
        except ValueError as e:
            sys.exit(str(e))
        print(f"verified {name}: {len(hashes)} pinned files match in {game_dir}")
        return

    radical_root = locate.radical(needs=("pipeline",), exe=False)
    env = dict(os.environ)
    p = locate.port(required=False)
    if p is not None:
        env["RUBINITE_PORT"] = str(p)
    record = locate.WORK / "recovered" / "sources.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(locate.sources(), indent=2) + "\n", encoding="utf-8")
    sys.exit(subprocess.run(command(radical_root, args), env=env).returncode)


if __name__ == "__main__":
    main()
