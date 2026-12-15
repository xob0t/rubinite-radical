"""Builds Rubinite's texture substitution pack for the PS Vita (Radical's docs/texture-subst.md; this repo's
docs/vita.md, "Textures"): every Texture2D in the user's Rubinite_Data, optionally tightly repacked first with
Radical's tools/atlas-compact/atlas_compact.py (on by default when Radical provides it; pass --no-atlas-compact for
an uncompacted pack such as the browser builder's), decoded, sized and compressed by tools/textures/rules.py
(rubinite-vita's measured rules), written with Radical's tools/texture-subst/subst.py.

    RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py [--game "<Rubinite folder>"] [--out work/textures/pack]
                                                                 [--schemas <radical>/work/typetrees]
                                                                 [--atlas-compact | --no-atlas-compact]
                                                                 [--jobs N] [--only REGEX] [--no-lz4]

First the build identity check (recovered/build.py verify_build_pins): the pack is keyed by (build, asset file, path
ID), so it is made only from a build the game pack lists, and named after it. Then, per serialized file in parallel:
each Texture2D is read and decoded (tools/textures/texture_build.py, shared with the browser builder: UnityPy's
decoders, Pillow's BCn and texture2ddecoder's crunch, on the texel bytes read where they lie), its rows put bottom
first as Unity keeps them, sized and encoded by the rules, with a full mip chain when the asset has
mips. Each record keeps what the asset says (name, size, format, mip count, its stream or inline range) and the
SHA-256 of its own texel bytes, so the engine reads the pack only for the very asset it was made from.

Readable textures go in only when tools/textures/readable_allowlist.json approves them (by file, path ID and name):
the port's word, from its audit of the game's code (docs/vita.md, "Readable textures"), that nothing reads their
pixels on the CPU. They go in marked approved readable (Radical's texture_subst API 2), and Radical creates them not
readable. Every other readable texture is left out: its pixels are the game's to read (ShapeTextureFollowSprite and
Combustion_Debuff hand a sprite's texture to a particle system's shape when it is readable), and Radical never
substitutes one.

Writes <out>/manifest.bin and <out>/textures.bin (the pack; scripts/vita/stage_data.py puts it in the staged data
as radical-textures/), <out>/radical-textures.required (the manifest's SHA-256, which the stager puts in the data so
Radical runs it only with this pack), <out>/report.json (every texture's decision and sizes), <out>/stripped/ (the
serialized files holding listed textures' inline image data, with that data cut out: tools/textures/strip_inline.py,
each copy read back and checked against the game's file) and <out>/staging.json, what the stager leaves out,
replaces and must find:
- "streams": the stream files no object but a listed texture reads (subst.skippable_streams; names in lower case, as
  Radical opens them without case): Radical never opens them;
- "video": the stream files only VideoClips read: Radical plays no video, and this port's VideoPlayer shows stills;
- "stripped": each cut file's name, the game file's size and SHA-256, and the copy's;
- "trimmed": the stream files the stager keeps whose tail only VideoClips read (resources.resource: two AudioClips
  first, then 59 MiB of video), cut after the last range anything else reads (<out>/trimmed/): each one's name, the
  game file's size and SHA-256, and the copy's. Radical reads a stream range only when something loads it, and plays
  no video;
- "files": every file right in Rubinite_Data, by lower-case name, with its size and SHA-256. Those lists hold for
  exactly these files: the stager stages only an install whose files are these.
Reads only the game folder.
"""

import argparse
import gc
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(HERE))
import locate  # noqa: E402

RADICAL = locate.radical_tools("texture-subst", exe=False, needs=("texture_subst",))
import subst  # noqa: E402  (Radical's tools/texture-subst/subst.py)

import strip_inline  # noqa: E402
import texture_build  # noqa: E402  (the per-texture half, shared with the browser builder, web/builder.py)
from texture_build import ALLOWLIST, FORMATS, build_file, load_allowlist, read_stream, substitutable  # noqa: E402,F401

# Rubinite shaders proven UV-invariant (sample _MainTex strictly at vertex UVs, no UV scroll/warp/neighbor offset),
# passed to Radical's generic tools/atlas-compact/atlas_compact.py.
ATLAS_COMPACT_SAFE_SHADERS = (
    "2DxFX_Extra_Shaders/Brightness",
    "2DxFX_Extra_Shaders/ColorOnly",
    "Sprites/SpriteHDR",
)
ATLAS_COMPACT_SCHEMA = "6000.3.23f1"


def port_build_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _plain_name(name):
    return (isinstance(name, str) and bool(name) and name not in (".", "..")
            and "/" not in name and "\\" not in name and ":" not in name)


def _clear_dir(out):
    if out.exists():
        for old in out.iterdir():
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old)
            else:
                old.unlink()


def load_atlas_compact_tool(radical_root=RADICAL):
    """Loads Radical's generic tools/atlas-compact/atlas_compact.py module, or returns None if absent."""
    tool_dir = Path(radical_root) / "tools" / "atlas-compact"
    script = tool_dir / "atlas_compact.py"
    if not script.is_file():
        return None
    if str(tool_dir) not in sys.path:
        sys.path.insert(0, str(tool_dir))
    import atlas_compact  # noqa: E402
    return atlas_compact


def build_overlay_view(orig_data_dir, overlay_dir, view_dir):
    """Creates a lightweight view of `orig_data_dir`'s top-level files overlaid with `overlay_dir`'s rewritten files
    (hardlinking on the same volume, falling back to copy across volumes). Never writes to `orig_data_dir`."""
    orig_data_dir = Path(orig_data_dir)
    overlay_dir = Path(overlay_dir)
    view_dir = Path(view_dir)
    view_dir.mkdir(parents=True, exist_ok=True)
    overlaid = {}
    for p in sorted(overlay_dir.iterdir()):
        if p.is_file():
            overlaid[p.name.lower()] = p

    def _place(src, dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copyfile(src, dst)

    for p in sorted(orig_data_dir.iterdir()):
        if not p.is_file():
            continue
        low = p.name.lower()
        if low in overlaid:
            continue
        _place(p, view_dir / p.name)
    res_dir = orig_data_dir / "Resources"
    if res_dir.is_dir():
        dst_res = view_dir / "Resources"
        dst_res.mkdir(parents=True, exist_ok=True)
        for p in sorted(res_dir.iterdir()):
            if p.is_file():
                _place(p, dst_res / p.name)
    for src in overlaid.values():
        _place(src, view_dir / src.name)
    return view_dir


def run_atlas_compact(data_dir, compact_out, schemas_dir, allowlist_path=ALLOWLIST,
                      safe_shaders=ATLAS_COMPACT_SAFE_SHADERS, radical_root=RADICAL):
    """Runs Radical's generic atlas-compact tool with Rubinite's allowlist and UV-invariant shaders into `compact_out`.
    Returns (report_dict, serialized_names, stream_names) where every name is a plain top-level filename."""
    ac = load_atlas_compact_tool(radical_root)
    if ac is None:
        raise RuntimeError(f"Radical at {radical_root} has no tools/atlas-compact/atlas_compact.py")
    schemas_dir = Path(schemas_dir)
    schema_bin = schemas_dir / f"{ATLAS_COMPACT_SCHEMA}.bin"
    if not schema_bin.is_file():
        raise RuntimeError(
            f"no type-tree schema {schema_bin} for atlas-compact: generate it with "
            f"Radical's tools/typetrees/gen_schema.py {ATLAS_COMPACT_SCHEMA}, or pass --no-atlas-compact"
        )
    allowlist = ac.load_readable_allowlist(Path(allowlist_path))
    cfg = ac.CompactConfig(
        trim_fullrect=True,
        dedup=True,
        storage="stream",
        safe_shaders=set(safe_shaders),
        readable_allowlist=allowlist,
    )
    report = ac.compact_game_data(
        data_dir=Path(data_dir),
        out_dir=Path(compact_out),
        schemas_dir=schemas_dir,
        config=cfg,
        dry_run=False,
        verify=True,
    )
    serialized_names, stream_names = [], []
    for entry in report.get("written_files", ()):
        rel = entry["name"] if isinstance(entry, dict) else entry
        if not _plain_name(rel):
            raise RuntimeError(f"atlas-compact wrote non-top-level path {rel!r}, which texture-pack staging refuses")
        if rel.lower().endswith(".compact.ress"):
            stream_names.append(rel)
        else:
            serialized_names.append(rel)
    return report, sorted(serialized_names), sorted(stream_names)


_NON_SERIALIZED_SUFFIXES = frozenset({
    ".ress", ".resource", ".dll", ".json", ".txt", ".info", ".bank", ".mp4",
    ".bytes", ".config", ".xml", ".png", ".rvid", ".tsv", ".bin", ".required",
    ".manifest", ".dat", ".ini", ".cfg", ".log", ".pdb", ".so", ".dylib",
})


def _extra_serialized_files(work_data_dir, scanned_top_lower):
    """Files under `work_data_dir` (including `Resources/` and any other subdirs, excluding Managed/Plugins/StreamingAssets)
    that `subst.serialized_files(work_data_dir)` does not scan and that could still be Unity serialized files."""
    work_data_dir = Path(work_data_dir)
    out = []
    if not work_data_dir.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(work_data_dir):
        d = Path(dirpath)
        if d == work_data_dir:
            dirnames[:] = sorted(n for n in dirnames if n.lower() not in ("managed", "plugins", "streamingassets"))
        else:
            dirnames.sort()
        for n in sorted(filenames):
            p = d / n
            if d == work_data_dir and n.lower() in scanned_top_lower:
                continue
            if p.suffix.lower() in _NON_SERIALIZED_SUFFIXES:
                continue
            if p.is_file():
                out.append(p)
    return out


def _collect_streams_from_env(env, expected_file_name=None, require_serialized=False):
    """Returns (tex_streams, other_streams) from a loaded UnityPy environment. Raises on unreadable objects or,
    when `require_serialized=True`, when UnityPy fails to parse the file as a SerializedFile (e.g. falls back
    to a raw reader with zero objects)."""
    if require_serialized:
        files = getattr(env, "files", None)
        if not files or not any(hasattr(f, "objects") for f in files.values()):
            raise RuntimeError("UnityPy did not parse as a SerializedFile")
    tex_streams, other_streams = set(), set()
    for obj in env.objects:
        if expected_file_name is not None and obj.assets_file.name != expected_file_name:
            continue
        if obj.type.name not in subst.STREAMING_CLASSES:
            continue
        if obj.type.name == "Texture2D":
            info = subst.asset_info(obj.read())
            if info.data_kind == subst.STREAM and info.stream_path:
                tex_streams.add(subst.stream_key(info.stream_path))
        else:
            d = obj.parse_as_dict()
            for sd in subst._find_streams(d):
                p = sd.get("path") or sd.get("m_Source")
                sz = sd.get("size", sd.get("m_Size", 0))
                if p and sz:
                    other_streams.add(subst.stream_key(p))
    return tex_streams, other_streams


def reconcile_compact_streams(orig_data_dir, compacted_serialized, compact_streams, skippable, inv, orig_files,
                              work_data_dir=None):
    """Validates that every temporary `.compact.resS` stream is fully covered by the texture pack (fail-closed),
    removes `.compact.resS` from `skippable`, audits any extra serialized files in `orig_data_dir` (including nested
    subdirectories such as `Resources/`) that `subst.serialized_files()` skips (removing any stream they reference from
    `skip_set`), and adds any original `.resS` streams orphaned because all their referencing Texture2Ds in
    `compacted_serialized` moved to `.compact.resS`. If any extra file cannot be parsed as a SerializedFile, orphan
    pruning fails closed and retains all original streams."""
    skip_set = set(skippable)
    compact_keys = {s.lower() for s in compact_streams}
    uncovered = sorted(k for k in compact_keys if k not in skip_set)
    if uncovered:
        raise RuntimeError(
            f"atlas-compact emitted stream(s) not fully substituted by the texture pack: {', '.join(uncovered)}"
        )
    skip_set -= compact_keys

    if compacted_serialized:
        import UnityPy

        # Find streams referenced in extra serialized files across the original data tree (including nested
        # subdirectories such as `Resources/` that `build_overlay_view` and `subst.serialized_files` omit).
        still_used = {subst.stream_key(s["path"]) for s in inv["streams"]}
        orig_root = Path(orig_data_dir)
        scan_root = Path(work_data_dir) if work_data_dir is not None else orig_root
        scanned_top = {n.lower() for n in subst.serialized_files(scan_root)} if scan_root.is_dir() else set()
        scanned_top |= {n.lower() for n in compacted_serialized}
        orphan_audit_ok = True
        for extra_path in _extra_serialized_files(orig_root, scanned_top):
            try:
                env = UnityPy.load(str(extra_path))
                tx_s, oth_s = _collect_streams_from_env(env, require_serialized=True)
            except Exception as e:  # noqa: BLE001
                # Fail closed: if an unscanned file cannot be parsed as a SerializedFile, retain all candidate
                # orphaned streams (and keep auditing remaining extra files so any known readers still clear skip_set).
                print(f"atlas-compact orphan check: retaining original streams ({extra_path.name} unreadable: {e})",
                      file=sys.stderr)
                orphan_audit_ok = False
                continue
            extra_used = tx_s | oth_s
            still_used |= extra_used
            skip_set -= extra_used

        if not orphan_audit_ok:
            # An extra file under orig_data_dir could not be parsed as a SerializedFile and may reference any
            # original stream: fail closed by retaining every original stream instead of omitting any.
            return []

        orig_tex_streams = set()
        orig_other_streams = set()
        for name in compacted_serialized:
            env = UnityPy.load(str(orig_root / name))
            tx_s, oth_s = _collect_streams_from_env(env, expected_file_name=name)
            orig_tex_streams |= tx_s
            orig_other_streams |= oth_s
        for k in sorted(orig_tex_streams - orig_other_streams):
            if k not in still_used and k in orig_files:
                skip_set.add(k)

    return sorted(skip_set)


def write_compacted_files(compact_dir, orig_data_dir, serialized_names, stripped_names, out):
    """Copies atlas-compacted serialized files not already emitted in `stripped/` (which already holds the
    compacted+stripped copy) into `out/`, recording original game size/SHA-256 and compacted size/SHA-256."""
    stripped_low = {n.lower() for n in stripped_names}
    if not serialized_names:
        _clear_dir(out)
        return []
    out.mkdir(parents=True, exist_ok=True)
    _clear_dir(out)
    result = []
    compact_dir = Path(compact_dir)
    orig_data_dir = Path(orig_data_dir)
    for name in sorted(serialized_names):
        if name.lower() in stripped_low:
            continue
        src = compact_dir / name
        orig = orig_data_dir / name
        dst = out / name
        shutil.copyfile(src, dst)
        result.append({
            "name": name,
            "size": orig.stat().st_size,
            "sha256": file_sha256(orig),
            "compacted_size": dst.stat().st_size,
            "compacted_sha256": file_sha256(dst),
        })
    return result


def strip_files(data_dir, m, out, orig_data_dir=None):
    """Each serialized file holding listed textures' inline image data, written to out/ with that data cut out and
    checked against `data_dir`'s copy (strip_inline.verify): [{name, size, sha256, stripped_size, stripped_sha256}].
    When `orig_data_dir` is given (e.g. `data_dir` is an atlas-compacted overlay), `size` and `sha256` record the
    original game file so stage_data.py checks against the untouched install."""
    by = {}
    for r in m.textures:
        if r.asset.data_kind == subst.INLINE:
            by.setdefault(r.file, set()).add(r.path_id)
    out.mkdir(parents=True, exist_ok=True)
    _clear_dir(out)
    orig_root = Path(orig_data_dir) if orig_data_dir is not None else Path(data_dir)
    result = []
    for name, ids in sorted(by.items()):
        src = Path(data_dir) / name
        orig = orig_root / name
        data, _ = strip_inline.strip(src, ids)
        strip_inline.verify(src, data, ids)
        (out / name).write_bytes(data)
        result.append({"name": name, "size": orig.stat().st_size, "sha256": file_sha256(orig),
                       "stripped_size": len(data), "stripped_sha256": hashlib.sha256(data).hexdigest()})
    return result


def trim_streams(data_dir, inv, leave, out):
    """The stream files left in whose tail only VideoClips read, cut after the last range any other class reads, written
    to out/: [{name, size, sha256, stripped_size, stripped_sha256}] (the stripped copies' keys)."""
    ends, video, names = {}, {}, {}
    for s in inv["streams"]:
        key = subst.stream_key(s["path"])
        names[key] = s["path"].rpartition("/")[2]
        if s["class"] != "VideoClip":
            ends[key] = max(ends.get(key, 0), s["offset"] + s["size"])
        else:
            video[key] = max(video.get(key, 0), s["offset"] + s["size"])
    out.mkdir(parents=True, exist_ok=True)
    for old in out.iterdir():
        old.unlink()
    result = []
    for key in sorted(set(names) - set(leave)):
        src = Path(data_dir) / names[key]
        size = src.stat().st_size
        keep = ends.get(key, 0)
        if not keep or video.get(key, 0) <= keep:
            continue  # no video after the rest, or nothing but video in it (the stager leaves those out whole)
        with open(src, "rb") as f:
            data = f.read(keep)
        (out / names[key]).write_bytes(data)
        result.append({"name": names[key], "size": size, "sha256": file_sha256(src), "stripped_size": len(data),
                       "stripped_sha256": hashlib.sha256(data).hexdigest()})
    return result


def data_files(data_dir):
    """{lower-case name: {"name", "size", "sha256"}} of every file right in the data folder."""
    from concurrent.futures import ThreadPoolExecutor

    paths = sorted(p for p in Path(data_dir).iterdir() if p.is_file())
    with ThreadPoolExecutor(max_workers=8) as pool:
        digests = list(pool.map(file_sha256, paths))
    return {p.name.lower(): {"name": p.name, "size": p.stat().st_size, "sha256": d} for p, d in zip(paths, digests)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--game", type=Path, default=locate.default_game())
    ap.add_argument("--out", type=Path, default=locate.WORK / "textures" / "pack")
    ap.add_argument("--schemas", type=Path, default=RADICAL / "work" / "typetrees",
                    help="Radical type-tree schemas folder for atlas-compact (default: <Radical>/work/typetrees)")
    ap.add_argument("--atlas-compact", dest="atlas_compact", action="store_true", default=None,
                    help="tightly repack sparse Sprite atlases before building the pack (default: on for full builds "
                         "when Radical provides tools/atlas-compact)")
    ap.add_argument("--no-atlas-compact", dest="atlas_compact", action="store_false",
                    help="skip atlas compaction (e.g. for an uncompacted pack matching the browser builder)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--only", help="a regular expression: only textures whose name matches (for tests)")
    ap.add_argument("--no-lz4", action="store_true")
    a = ap.parse_args(argv)

    try:
        build_name, _ = port_build_module().verify_build_pins(a.game)
    except ValueError as e:
        sys.exit(f"build identity check failed, nothing read: {e}")
    data_dir = a.game / "Rubinite_Data"
    print(f"build: {build_name}; data {data_dir}", flush=True)
    approved = load_allowlist()

    if a.atlas_compact is None:
        do_compact = (not a.only) and (load_atlas_compact_tool() is not None)
    else:
        do_compact = a.atlas_compact
        if do_compact and a.only:
            sys.exit("--atlas-compact cannot be combined with --only (compacted streams require full substitution)")

    t0 = time.time()
    compact_report = None
    compacted_serialized, compact_streams = [], []
    with tempfile.TemporaryDirectory(prefix="rubinite-pack-compact-", ignore_cleanup_errors=True) as tmp_root:
        tmp_path = Path(tmp_root)
        compact_out = tmp_path / "compact"
        if do_compact:
            t_ac = time.time()
            try:
                compact_report, compacted_serialized, compact_streams = run_atlas_compact(
                    data_dir, compact_out, a.schemas
                )
            except Exception as e:
                sys.exit(f"atlas-compact failed: {e}")
            cs = compact_report["summary"]
            print(f"atlas-compact: {cs['textures_compacted']}/{cs['textures_total']} textures compacted, "
                  f"{cs['sprites_rewritten']} sprites ({cs['sprites_trimmed']} trimmed), "
                  f"{cs['orig_pixels'] / 1e6:.1f}M -> {cs['new_pixels'] / 1e6:.1f}M px "
                  f"(-{cs['pixel_savings_pct']:.1f}%), {len(compacted_serialized)} files "
                  f"({time.time() - t_ac:.0f} s)", flush=True)
            work_data = build_overlay_view(data_dir, compact_out, tmp_path / "view")
        else:
            work_data = data_dir

        inv = subst.inventory(work_data)
        print(f"inventory: {len(inv['textures'])} textures, {len(inv['streams'])} streamed ranges "
              f"({time.time() - t0:.0f} s)", flush=True)
        t_audit = time.time()
        sprite_audit = texture_build.audit_sprite_textures(work_data, jobs=a.jobs)
        mask_eligible = sum(len(v["mask_boxes"]) for v in sprite_audit.values())
        print(f"sprite audit: {mask_eligible} Sprite-exclusive Point textures eligible for dead-pixel masking "
              f"({time.time() - t_audit:.0f} s)", flush=True)
        jobs = texture_build.plan_jobs(inv["textures"], work_data, a.only, approved, sprite_audit=sprite_audit)

        writer = subst.Writer(build_name, lz4=not a.no_lz4)
        report, errors = [], []
        done = 0
        with ProcessPoolExecutor(max_workers=a.jobs) as pool:
            for results in pool.map(build_file, jobs):
                for key, info, fmt, w, h, mips, texels, decision in results:
                    decision.update({"file": key[0], "path_id": key[1]})
                    if info is None:
                        errors.append(decision)
                        continue
                    asset = subst.AssetInfo(**info)
                    writer.add(key[0], key[1], asset, FORMATS[fmt], w, h, mips, texels, approved_readable=asset.readable)
                    report.append(decision)
                done += 1
                print(f"  {done}/{len(jobs)} jobs, {len(report)} textures ({time.time() - t0:.0f} s)", flush=True)
        if errors:
            for e in errors:
                print(f"  not decoded: {e['file']} {e['path_id']} {e['name']}: {e['error']}", file=sys.stderr)
            if do_compact:
                sys.exit("atlas-compact pack cannot finish with undecoded textures")
        manifest = writer.write(a.out)
        m, digests = subst.verify_pack(manifest)
        raw_skippable = subst.skippable_streams(m, inv)
        files = data_files(data_dir)
        if do_compact:
            skippable = reconcile_compact_streams(
                data_dir, compacted_serialized, compact_streams, raw_skippable, inv, files,
                work_data_dir=work_data,
            )
        else:
            skippable = raw_skippable
        refs = {}
        for s in inv["streams"]:
            refs.setdefault(subst.stream_key(s["path"]), set()).add(s["class"])
        compact_stream_keys = {s.lower() for s in compact_streams}
        video = sorted(p for p, classes in refs.items() if classes == {"VideoClip"} and p not in compact_stream_keys)
        stripped = strip_files(work_data, m, a.out / "stripped", orig_data_dir=data_dir)
        compacted = write_compacted_files(
            compact_out, data_dir, compacted_serialized, [s["name"] for s in stripped], a.out / "compacted"
        )
        trimmed = trim_streams(work_data, inv, set(skippable) | set(video) | compact_stream_keys, a.out / "trimmed")
        (a.out / subst.REQUIRED_NAME).write_text(digests[manifest.name] + "\n", encoding="ascii", newline="\n")
        stored = sum(s for _, s in m.containers)
        report_doc = {"build": build_name, "textures": report, "errors": errors}
        staging_doc = {"build": build_name, "manifest_sha256": digests[manifest.name],
                       "streams": skippable, "video": video, "stripped": stripped,
                       "trimmed": trimmed, "compacted": compacted, "files": files}
        if compact_report is not None:
            compact_meta = dict(compact_report["summary"], written_serialized=compacted_serialized)
            report_doc["atlas_compact"] = compact_meta
            staging_doc["atlas_compact"] = compact_meta
        (a.out / "report.json").write_text(json.dumps(report_doc, indent=0))
        (a.out / "staging.json").write_text(json.dumps(staging_doc, indent=1))
        # Release any UnityPy file readers before TemporaryDirectory unlinks overlaid files on Windows.
        gc.collect()
    by = {}
    for r in report:
        by[r["format"]] = by.get(r["format"], 0) + r["texel_bytes"]
    print(f"pack: {len(m.textures)} textures ({sum(1 for r in m.textures if r.asset.readable)} approved readable), "
          f"{stored / 2**20:.1f} MiB stored, "
          f"{sum(r['texel_bytes'] for r in report) / 2**20:.1f} MiB of texels "
          f"({', '.join(f'{k} {v / 2**20:.1f}' for k, v in sorted(by.items()))}); {len(errors)} not decoded; "
          f"{len(skippable)} stream files the stager can leave out, {len(video)} of video; "
          f"{sum(s['size'] - s['stripped_size'] for s in stripped) / 2**20:.1f} MiB of inline image data cut from "
          f"{len(stripped)} files, {len(compacted)} atlas-compacted files, "
          f"{sum(s['size'] - s['stripped_size'] for s in trimmed) / 2**20:.1f} MiB of video "
          f"cut from the end of {len(trimmed)} stream files; {len(files)} data files recorded; {time.time() - t0:.0f} s")
    print(f"manifest SHA-256 {digests[manifest.name]}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
