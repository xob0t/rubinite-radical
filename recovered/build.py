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


def needs(args):
    """The Radical APIs a build with these arguments uses: pipeline; port_helpers, since the pack names no
    toolchain.engine and so gets Radical's built-in repair engine; vita_target for the PS Vita (--arch armv7)."""
    own = args[:args.index("--")] if "--" in args else args
    vita = "--arch=armv7" in own or any(a == "--arch" and b == "armv7" for a, b in zip(own, own[1:]))
    return ("pipeline", "port_helpers") + (("vita_target",) if vita else ())


def load_manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_build_pins(install_dir, manifest=None):
    """Verify every pinned file in game.builds against install_dir (Radical Mono game-pack format).
    Returns (build_name, hashes) or raises ValueError."""
    manifest = load_manifest() if manifest is None else manifest
    install = Path(install_dir).resolve()
    if not install.is_dir():
        raise ValueError(f"game install folder does not exist: {install}")
    game = manifest["game"]
    builds = game["builds"]
    errors = []
    for build in builds:
        expected = dict(build.get("files") or {})
        if "binary" in build and game.get("binary"):
            expected[game["binary"]] = build["binary"]
        mismatches = []
        actual = {}
        for rel, want_sha in expected.items():
            target = (install / rel).resolve()
            try:
                target.relative_to(install)
            except ValueError:
                mismatches.append(f"{rel}: escapes install directory")
                continue
            if not target.is_file():
                mismatches.append(f"{rel}: missing")
                continue
            digest = sha256_file(target)
            actual[rel] = digest
            if digest != want_sha:
                mismatches.append(f"{rel}: sha256 {digest} != expected {want_sha}")
        if not mismatches:
            return build["name"], actual
        errors.append(f"{build['name']}: " + "; ".join(mismatches))
    raise ValueError("build identity check failed:\n  " + "\n  ".join(errors))


def export_fmod_events(game_dir):
    """Exports Rubinite's FMOD banks into work/fmod/events.json (zero-transcode metadata table)."""
    banks_dir = Path(game_dir) / "Rubinite_Data" / "StreamingAssets"
    if not (banks_dir / "Master.bank").is_file():
        return None
    out_json = locate.WORK / "fmod" / "events.json"
    sys.path.insert(0, str(HERE.parent / "tools" / "fmod"))
    import fmod_rules  # noqa: E402
    fmod_rules.write_events_json(banks_dir, out_json)
    return out_json


def export_sprite_skins(game_dir):
    """The SpriteSkin stand-in's skins into work/spriteskin (tools/spriteskin/skin_rules.py)."""
    sys.path.insert(0, str(HERE.parent / "tools" / "spriteskin"))
    import skin_rules  # noqa: E402
    return skin_rules.export(Path(game_dir), locate.WORK / "spriteskin")


def export_video_stills(game_dir):
    """The VideoPlayer stand-in's table and stills into work/video (tools/video/video_rules.py). The table needs only
    UnityPy; without ffmpeg the clips just have no stills."""
    sys.path.insert(0, str(HERE.parent / "tools" / "video"))
    import video_rules  # noqa: E402
    return video_rules.export(Path(game_dir), locate.WORK / "video")["summary"]


# The Vita build's newlib heap (Radical's --vita-heap-mb; its default is 192). After Radical's Round 1 & Round 2
# memory cuts, keeping 256 MiB leaves ~187 MiB of C heap idle at TitleMenu while starving kernel user memory
# (51 MiB free at start on console -> 0 MiB free and GXM LPDDR 0x80024302 OOM once GC + LPDDR allocate).
# Measured across the four heaviest gameplay routes in Vita3K (3,500 frames each, 0 managed exceptions),
# PlagueRootLevel (227,683 live objects) peaks at 84.6 MiB used / 101.8 MiB taken. 128 MiB leaves 26.2 MiB of
# arena headroom (above ClipAudio's 16 MiB read-ahead reserve) and returns +128 MiB to kernel user memory
# (~131 MiB console free at TitleMenu, ~109 MiB in PlagueRootLevel). See docs/vita-memory-budget.md.
VITA_HEAP_MB = 128


def with_vita_heap(args):
    """args with --vita-heap-mb VITA_HEAP_MB added for an armv7 build that doesn't give one."""
    head = args[:args.index("--")] if "--" in args else args
    armv7 = any(a == "--arch=armv7" for a in head) or any(
        a == "--arch" and i + 1 < len(head) and head[i + 1] == "armv7" for i, a in enumerate(head))
    if not armv7 or any(a == "--vita-heap-mb" or a.startswith("--vita-heap-mb=") for a in head):
        return args
    return ["--vita-heap-mb", str(VITA_HEAP_MB)] + args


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


def _game_dir_from_args(args):
    found = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a == "--game":
            if i + 1 >= len(args):
                raise ValueError("--game needs a path")
            found = Path(args[i + 1])
            i += 2
            continue
        if a.startswith("--game="):
            val = a[len("--game="):]
            if not val:
                raise ValueError("--game needs a path")
            found = Path(val)
        i += 1
    if found is not None:
        return found
    manifest = load_manifest()
    return Path(manifest["game"].get("install") or locate.default_game())


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    bad = reserved(args)
    if bad:
        sys.exit(f"{', '.join(bad)}: --pack and --work are set by this wrapper (recovered/, work/)")

    if "--check-pins" in args:
        idx = args.index("--check-pins")
        rest = args[:idx] + args[idx + 1:]
        try:
            game_dir = _game_dir_from_args(rest)
            name, hashes = verify_build_pins(game_dir)
        except ValueError as e:
            sys.exit(str(e))
        print(f"verified {name}: {len(hashes)} pinned files match in {game_dir}")
        return

    want_fmod = "--export-fmod" in args
    if want_fmod:
        args = [a for a in args if a != "--export-fmod"]
        try:
            game_dir = _game_dir_from_args(args)
        except ValueError as e:
            sys.exit(str(e))
        out_json = export_fmod_events(game_dir)
        if out_json is None:
            sys.exit("FMOD export failed: Master.bank not found under Rubinite_Data/StreamingAssets")
        print(f"exported FMOD events table: {out_json}")
        if not args:
            return

    args = with_vita_heap(args)
    radical_root = locate.radical(needs=needs(args), exe=False)
    env = dict(os.environ)
    p = locate.port(required=False)
    if p is not None:
        env["RUBINITE_PORT"] = str(p)
    record = locate.WORK / "recovered" / "sources.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(locate.sources(), indent=2) + "\n", encoding="utf-8")
    rc = subprocess.run(command(radical_root, args), env=env).returncode
    if rc == 0 and any(stage in args for stage in ("package", "vpk", "all")) or (rc == 0 and not any(a in args for a in ("tools", "recover", "repair", "link", "il2cpp", "package", "vpk"))):
        out_json = export_fmod_events(_game_dir_from_args(args))
        if out_json is not None:
            print(f"staged FMOD events table: {out_json} (pass RUBINITE_FMOD_EVENTS={out_json} or copy to StreamingAssets/FmodData/events.json)")
        # The build is done by now: a failure in these exports (no UnityPy, a sprite packing the skin tool doesn't
        # handle) only costs that table, never the build.
        try:
            skins = export_sprite_skins(_game_dir_from_args(args))
            print(f"staged sprite skins: {locate.WORK / 'spriteskin'} ({skins['sprites']} sprites, {skins['bytes'] // 1024} KiB; "
                  f"pass RUBINITE_SPRITESKIN={locate.WORK / 'spriteskin'} or copy to StreamingAssets/RubSpriteSkin)")
        except Exception as e:  # noqa: BLE001
            print(f"sprite skins not exported ({type(e).__name__}: {e}): skinned sprites will draw undeformed")
        try:
            video = export_video_stills(_game_dir_from_args(args))
            print(f"staged videos: {locate.WORK / 'video'} ({video['clips']} clips, {video['stills']} stills, "
                  f"{video['bytes'] // 1024} KiB; pass RUBINITE_VIDEO={locate.WORK / 'video'} or copy to StreamingAssets/RubVideo)")
            for problem in video["problems"]:
                print(f"  {problem}")
        except Exception as e:  # noqa: BLE001
            print(f"videos not exported ({type(e).__name__}: {e}): VideoPlayers will have no clip lengths and draw nothing")
    sys.exit(rc)


if __name__ == "__main__":
    main()
