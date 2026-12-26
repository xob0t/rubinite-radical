"""Prepare Rubinite's static dn2cpp sources or stage a locally built Switch NRO with the original PC assets."""

import argparse
import os
import struct
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import locate  # noqa: E402

UNITY = "6000.3.23f1"
PACK = locate.REPO / "recovered"
ARCH = "switch-arm64"


def prepare(game, work, args):
    radical = locate.radical(needs=("pipeline", "port_helpers"), exe=False)
    cmd = [sys.executable, "-I", str(radical / "tools/recovered/build.py"),
           "--pack", str(PACK), "--work", str(work), "--arch", ARCH, "--backend", "dn2cpp", "--game", str(game)]
    for key in ("cecil", "dn2cpp", "dotnet"):
        path = getattr(args, key)
        if path:
            cmd.extend(["--" + key, str(path.resolve())])
    env = os.environ.copy()
    if not args.cecil:
        port = locate.port()
        if not port:
            raise ValueError("provide --cecil <Mono.Cecil.dll> or set MONO_CECIL or RUBINITE_PORT")
        env["RUBINITE_PORT"] = str(port)
    subprocess.run([*cmd, "recover", "repair", "link", "il2cpp", "package"], env=env, check=True)
    package = work / "recovered-build" / f"{ARCH}-dn2cpp"
    if not (package / "cpp/generated.cpp").is_file():
        raise ValueError(f"missing generated.cpp under {package / 'cpp'}")
    print(f"Configure Radical with -DRADICAL_SWITCH_GAME={package} -DRADICAL_SWITCH_ID=rubinite")


def data_names():
    # Only the original files in the pinned install. Keep local additions and
    # desktop binaries out of the package and reject incomplete installs.
    yield from (
        "app.info", "boot.config", "RuntimeInitializeOnLoads.json", "ScriptingAssemblies.json",
        "globalgamemanagers", "globalgamemanagers.assets", "globalgamemanagers.assets.resS",
        "resources.assets", "resources.assets.resS", "resources.resource",
        "Resources/unity default resources", "Resources/unity_builtin_extra",
        "StreamingAssets/UnityServicesProjectConfiguration.json",
    )
    for i in range(51):
        yield f"level{i}"
        yield f"sharedassets{i}.assets"
        if i not in (12, 13, 15, 17, 32, 45, 50):
            yield f"sharedassets{i}.assets.resS"
        if i in (8, 13, 20):
            yield f"sharedassets{i}.resource"
    for bank in (
        "Beast", "Campfire", "Dimon", "EyesTree", "Ghost", "Guardian", "Master", "Master.strings",
        "MasterMT", "Memory", "Nestling", "PlagueBird", "PlagueRoot", "PlagueSource", "PriestCore",
        "Queen&King", "WitchCore",
    ):
        yield f"StreamingAssets/{bank}.bank"
    for license_name in (
        "Butler (CC BY-SA 4.0)", "Cubic-11 (SIL OFL 1.1)", "Fusion Pixel Font (SIL OFL 1.1)", "Silver (CC BY 4.0)",
    ):
        yield f"StreamingAssets/Licenses/{license_name}.txt"


def copy_assets(game, data):
    source = game / "Rubinite_Data"
    if not source.is_dir() or not source.resolve().is_relative_to(game):
        raise ValueError(f"expected an asset directory inside the install: {source}")
    files = list(data_names())
    for name in files:
        path = source / name
        if not path.resolve().is_relative_to(source) or not path.is_file():
            raise ValueError(f"missing or invalid game asset: {path}")
    for name in files:
        dest = data / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)


def export_replacements(game, data):
    """Read Unity assets from the install. UnityPy may keep input files open across the final rename on Windows."""
    for folder in ("fmod", "spriteskin", "video"):
        sys.path.insert(0, str(locate.REPO / "tools" / folder))
    import fmod_rules
    import skin_rules
    import video_rules

    streaming = data / "StreamingAssets"
    fmod_rules.write_events_json(streaming, streaming / "FmodData/events.json")
    skins = skin_rules.export(game, streaming / "RubSpriteSkin")
    video = streaming / "RubVideo"
    summary = video_rules.export(game, video)["summary"]
    (video / "videos.json").unlink()  # diagnostic dump, the stand-in reads videos.tsv and the archives
    print(f"Exported FMOD events, {skins['sprites']} sprite skins and {summary['stills']} video stills")
    for problem in summary["problems"]:
        print(f"Video warning: {problem}", file=sys.stderr)


def stage(game, work, args):
    dest = work / "sdmc/switch/rubinite"
    if not dest.resolve().is_relative_to(work) or dest.resolve().is_relative_to(game):
        raise ValueError("staging must stay inside the work directory and outside the game install")
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"{dest} already exists; choose a fresh --work directory")
    with args.nro.open("rb") as f:
        f.seek(16)
        if f.read(4) != b"NRO0":
            raise ValueError(f"missing NRO0 header in {args.nro}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "rubinite"
        schemas = root / "schemas"
        schemas.mkdir(parents=True)
        if args.schemas:
            name = f"{UNITY}.bin"
            schema = args.schemas / name
            header = struct.pack("<4sII", b"RTTS", 1, len(UNITY)) + UNITY.encode("ascii")
            with schema.open("rb") as f:
                if f.read(len(header)) != header:
                    raise ValueError(f"expected a {UNITY} type-tree schema at {schema}")
            shutil.copyfile(schema, schemas / name)
        else:
            generator = locate.radical(needs=("port_helpers",), exe=False) / "tools/typetrees/gen_schema.py"
            subprocess.run([sys.executable, "-I", str(generator), UNITY, "--out", str(schemas)], check=True)
        shutil.copyfile(args.nro, root / "radical.nro")
        data = root / "Data"
        copy_assets(game, data)
        export_replacements(game, data)
        shutil.copyfile(PACK / "first-use.txt", data / "radical-first-use.txt")
        root.rename(dest)
    print(f"Staged {dest}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    prep = sub.add_parser("prepare", help="generate C++ for the separate libnx build")
    prep.set_defaults(run=prepare)
    prep.add_argument("--cecil", type=Path, default=os.environ.get("MONO_CECIL") or None, help="path to Mono.Cecil.dll")
    prep.add_argument("--dn2cpp", type=Path, help="patched dn2cpp checkout")
    prep.add_argument("--dotnet", type=Path, help="dotnet executable")
    sd = sub.add_parser("stage", help="assemble sdmc/switch/rubinite under a local work directory")
    sd.set_defaults(run=stage)
    sd.add_argument("--nro", type=Path, required=True, help="Rubinite NRO from the Radical cross-build")
    sd.add_argument("--schemas", type=Path, help=f"directory containing {UNITY}.bin (default: generate it)")
    for command in (prep, sd):
        command.add_argument("--game", type=Path, help="PC install (default: RUBINITE_GAME or the Steam install)")
        command.add_argument("--work", type=Path, default=locate.WORK / "switch", help="default: work/switch")
    args = parser.parse_args(argv)
    game = (args.game or locate.default_game()).resolve()
    work = args.work.resolve()
    try:
        if work.is_relative_to(game):
            raise ValueError("choose a work directory outside the read-only game install")
        if work.is_relative_to(locate.REPO) and not work.is_relative_to(locate.WORK):
            raise ValueError("choose a directory under work/ or outside the checkout")
        build, _ = locate.load_port_build().verify_build_pins(game)
        print(f"Verified {build}", flush=True)
        args.run(game, work, args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)


if __name__ == "__main__":
    main()
