"""Builds Rubinite's managed assemblies with Radical's Mono-mode pipeline and this repo's game pack.

Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) recovered/build.py.

    python -I recovered/build.py --check-pins [--game <install>]
    python -I recovered/build.py --export-livearea
    python -I recovered/build.py --export-trophies
    python -I recovered/build.py [--no-livearea] [--no-trophies] [--no-shaders] [options or stages forwarded to Radical's tools/recovered/build.py]

--pack and --work are owned by this wrapper (recovered/, work/) and refused if passed directly.
Windows x64 defaults to dn2cpp. Cecil comes from --cecil, MONO_CECIL, or the pack's rubinite-vita path.
For PS Vita builds (--arch armv7):
- When the `package` stage runs (including default all-stage builds), this wrapper defaults to
  `--precompile-shaders` (app0:shader-cache.bin) for fast local development unless `--first-launch-shaders`,
  `--vita-shader-cache`, or `--no-shaders` is passed. Regular-user browser VPKs ship `app0:cg-jobs.bin`
  for first-launch compilation on the Vita.
- When the `vpk` stage runs, this wrapper automatically generates verified LiveArea artwork in
  work/livearea/ from recovered/livearea.json (tools/rubinite_livearea.py) and passes --vita-livearea
  unless --no-livearea or an explicit --vita-livearea is given, and generates work/trophies/TROPHY.TRP
  from trophies.lock (tools/rubinite_trophies.py) and passes --vita-trophy RUBI00001_00=<trp> unless
  --no-trophies or an explicit --vita-trophy is given.
Before invoking Radical's pipeline, this wrapper verifies Radical's API via scripts/locate.py and records
work/recovered/sources.json.
"""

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
LIVEAREA_DIR = locate.WORK / "livearea"
TROPHIES_DIR = locate.WORK / "trophies"
TROPHIES_COMM_ID = "RUBI00001_00"
KNOWN_STAGES = ("tools", "recover", "repair", "link", "il2cpp", "package", "vpk")
_VALUE_OPTS = frozenset({
    "--arch", "--config", "--backend", "--game", "--dn2cpp", "--dotnet", "--preserve-list",
    "--rewind", "--signatures", "--engine", "--cecil", "--unity", "--rewind-output",
    "--recovered", "--vita-host", "--vita-jobs", "--vita-heap-mb", "--vita-opt",
    "--vita-gc-time-slice-ms", "--vita-livearea", "--vita-trophy", "--vita-shader-cache",
    "--vita-data-stage-sha256", "--vita-texture-subst-sha256", "--vita-texture-pack-sha256",
    "--dn2cpp-float-semantics", "--dn2cpp-opt",
    "--precompile-backend", "--psp2cgc", "--precompile-jobs",
    "--schemas", "--radical-exe",
})


def _head(args):
    return args[:args.index("--")] if "--" in args else args


def _arch(args):
    head = _head(args)
    arch = "x64"
    for i, arg in enumerate(head):
        if arg == "--arch" and i + 1 < len(head):
            arch = head[i + 1]
        elif arg.startswith("--arch="):
            arch = arg.split("=", 1)[1]
    return arch


def _is_armv7(args):
    return _arch(args) == "armv7"


def _has_opt(args, name):
    flag = f"--{name}"
    prefix = f"--{name}="
    return any(a == flag or a.startswith(prefix) for a in _head(args))


def _strip_flag(args, name):
    flag = f"--{name}"
    out = []
    for i, a in enumerate(args):
        if a == "--":
            out.extend(args[i:])
            break
        if a == flag:
            continue
        out.append(a)
    return out


def _stages_in(args):
    head = _head(args)
    return [
        a for i, a in enumerate(head)
        if a in KNOWN_STAGES and (i == 0 or head[i - 1] not in _VALUE_OPTS)
    ]


def _is_info_only(args):
    head = _head(args)
    return any(a in ("-h", "--help", "--api-version") for a in head)


def _should_run_post_exports(args):
    """Run FMOD/SpriteSkin/video/scene-cut exports only after a full build or package/vpk stage."""
    if _is_info_only(args):
        return False
    stages = _stages_in(args)
    return (not stages) or ("package" in stages) or ("vpk" in stages)


def want_livearea(args):
    """Whether this invocation should auto-generate and inject PS Vita LiveArea art."""
    if not _is_armv7(args) or _is_info_only(args):
        return False
    if _has_opt(args, "no-livearea") or _has_opt(args, "vita-livearea"):
        return False
    stages = _stages_in(args)
    return (not stages) or ("vpk" in stages)


def want_trophies(args):
    """Whether this invocation should auto-generate and inject PS Vita TROPHY.TRP."""
    if not _is_armv7(args) or _is_info_only(args):
        return False
    if _has_opt(args, "no-trophies") or _has_opt(args, "vita-trophy"):
        return False
    stages = _stages_in(args)
    return (not stages) or ("vpk" in stages)


def resolve_vita_shader_mode(args):
    """Validates Vita shader flags and returns whether to inject default `--precompile-shaders` for local dev."""
    has_precomp = _has_opt(args, "precompile-shaders")
    has_first = _has_opt(args, "first-launch-shaders")
    has_cache = _has_opt(args, "vita-shader-cache")
    has_none = _has_opt(args, "no-shaders")
    if sum(bool(x) for x in (has_precomp, has_first, has_cache, has_none)) > 1:
        raise ValueError(
            "Choose at most one of --precompile-shaders, --first-launch-shaders, "
            "--vita-shader-cache, or --no-shaders."
        )
    if not _is_armv7(args) or _is_info_only(args):
        return False
    if has_precomp or has_first or has_cache or has_none:
        return False
    stages = _stages_in(args)
    return (not stages) or ("package" in stages)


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
    toolchain.engine and so gets Radical's built-in repair engine; vita_target for the PS Vita (--arch armv7);
    web_builder when generating LiveArea art or trophies for a VPK."""
    apis = ["pipeline", "port_helpers"]
    if _is_armv7(args):
        apis.append("vita_target")
    if want_livearea(args) or want_trophies(args):
        apis.append("web_builder")
    return tuple(apis)


def load_manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


sha256_file = locate.sha256_file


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


def export_livearea(radical_root, out_dir=LIVEAREA_DIR, *, force=False):
    """Generates verified PS Vita LiveArea art in `out_dir` from recovered/livearea.json."""
    for p in (str(Path(radical_root) / "tools" / "web-builder"), str(HERE.parent / "tools")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import rubinite_livearea  # noqa: E402
    rubinite_livearea.build_livearea(out_dir=Path(out_dir), force=force)
    return Path(out_dir)


def export_trophies(radical_root, out_dir=TROPHIES_DIR, *, force=False, offline=False):
    """Generates verified PS Vita TROPHY.TRP in `out_dir` from trophies.lock (tools/rubinite_trophies.py)."""
    for p in (str(Path(radical_root) / "tools" / "web-builder"), str(HERE.parent / "tools")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import rubinite_trophies  # noqa: E402
    return rubinite_trophies.build_trophies(out_dir=Path(out_dir), force=force, offline=offline)


def command(radical_root, args):
    defaults = []
    if not _is_info_only(args):
        if _arch(args) == "x64" and not _has_opt(args, "backend"):
            defaults.extend(["--backend", "dn2cpp"])
        cecil = os.environ.get("MONO_CECIL")
        if cecil and not _has_opt(args, "cecil"):
            defaults.extend(["--cecil", cecil])
    return [
        sys.executable,
        "-I",
        str(radical_root / "tools" / "recovered" / "build.py"),
        "--pack",
        str(HERE),
        "--work",
        str(locate.WORK),
        *defaults,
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

    if "--export-livearea" in _head(args):
        args = _strip_flag(args, "export-livearea")
        radical_root = locate.radical(needs=("web_builder", "port_helpers"), exe=False)
        out_dir = export_livearea(radical_root)
        print(f"exported LiveArea art: {out_dir}")
        if not args:
            return

    if "--export-trophies" in _head(args):
        args = _strip_flag(args, "export-trophies")
        radical_root = locate.radical(needs=("web_builder", "port_helpers"), exe=False)
        trp_path = export_trophies(radical_root)
        print(f"exported PS Vita trophies: {trp_path}")
        if not args:
            return
        if _is_armv7(args) and not _has_opt(args, "no-trophies") and not _has_opt(args, "vita-trophy"):
            args = ["--vita-trophy", f"{TROPHIES_COMM_ID}={trp_path}"] + args

    try:
        auto_precompile = resolve_vita_shader_mode(args)
    except ValueError as e:
        sys.exit(str(e))
    do_livearea = want_livearea(args)
    do_trophies = want_trophies(args)
    api_needs = needs(args)
    args = _strip_flag(args, "no-livearea")
    args = _strip_flag(args, "no-trophies")
    args = _strip_flag(args, "no-shaders")
    radical_root = locate.radical(needs=api_needs, exe=False)
    if auto_precompile:
        args = ["--precompile-shaders"] + args
    if do_livearea:
        la_dir = export_livearea(radical_root)
        args = ["--vita-livearea", str(la_dir)] + args
    if do_trophies:
        trp_path = export_trophies(radical_root)
        args = ["--vita-trophy", f"{TROPHIES_COMM_ID}={trp_path}"] + args
    env = dict(os.environ)
    p = locate.port(required=False)
    if p is not None:
        env["RUBINITE_PORT"] = str(p)
    record = locate.WORK / "recovered" / "sources.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(locate.sources(), indent=2) + "\n", encoding="utf-8")
    rc = subprocess.run(command(radical_root, args), env=env).returncode
    if rc == 0 and _should_run_post_exports(args):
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
        # Scene cuts (tools/scene_cuts/cuts.py): an older Radical can still build code. Any proof failure
        # (a site of the IL scan the rules don't cover, a proof that doesn't read back) fails the build, with
        # work/scene-cuts removed so nothing runs stale cuts.
        sys.path.insert(0, str(HERE.parent / "tools" / "scene_cuts"))
        import cuts as scene_cuts  # noqa: E402
        try:
            done = scene_cuts.export(_game_dir_from_args(args))
            print(f"staged scene cuts: {locate.WORK / 'scene-cuts' / 'files'} ({sum(f['cut'] for f in done['files'])} "
                  f"objects cut in {len(done['files'])} level files; pass RADICAL_DATA_OVERLAY="
                  f"{locate.WORK / 'scene-cuts' / 'files'}; scripts/vita/stage_data.py stages them)")
        except scene_cuts.Unavailable as e:
            print(f"no scene cuts ({e}): PC runs use whole levels. Vita data staging requires scene cuts "
                  "unless explicitly given --no-scene-cuts for development.")
        except (Exception, SystemExit) as e:  # noqa: BLE001  (SystemExit: LocateError)
            print(f"SCENE CUTS FAILED ({type(e).__name__}: {e})")
            rc = rc or 1
    sys.exit(rc)


if __name__ == "__main__":
    main()
