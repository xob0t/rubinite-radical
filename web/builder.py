# Layout after xob0t/t2d-radical's web/builder.py and xob0t/mrb-radical's web/builder.py (MIT, (c) 2026 xob0t).
"""Builds Rubinite's PS Vita data in the browser, from the player's own install (docs/web-builder.md).

Zero-encryption, zero-`plan.json` client-side data preparation:
- Scans `Rubinite_Data` directly (`subst.inventory`, `persistent_calls`, `engine_classes`).
- Builds the texture substitution pack (`radical-textures/{manifest.bin,textures.bin}` + `radical-textures.required`)
  using `tools/textures/texture_build.py` and `web/dxt.js` across parallel Pyodide workers (with automatic 1-worker
  fallback).
- Strips substituted inline texel ranges (`tools/textures/strip_inline.py`), trims VideoClip tails (`resources.resource`),
  omits fully substituted `.resS` / video-only `.resource` / unplayed FMOD `.bank` files.
- Generates `StreamingAssets/FmodData/events.json`, `StreamingAssets/RubSpriteSkin/skins.tsv`,
  `StreamingAssets/RubVideo/videos.tsv` and its indexed JPEG archives, `cg-jobs.bin`, LiveArea art, and `TROPHY.TRP`.
- Extracts `persistent-calls.tsv` and `engine-classes.txt` for the in-browser .NET 11 WASM AOT compiler.
"""

import collections
import gc
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

DATA_DIR = "Rubinite_Data"
STORE_DIR = "store"
LEFT_OUT_TOP = frozenset({"managed", "plugins"})
FMOD_EVENTS_REL = "StreamingAssets/FmodData/events.json"
SPRITE_SKINS_REL = "StreamingAssets/RubSpriteSkin/skins.tsv"
VIDEOS_REL = "StreamingAssets/RubVideo/videos.tsv"
FIRST_USE_REL = "radical-first-use.txt"
# Byte-equivalent scheduling hints for LPT worker partitioning (scheduling only; never affects outputs).
TABLE_WEIGHTS = {"cg_jobs": 90 << 20, "skins": 60 << 20, "events": 30 << 20}


class Refused(Exception):
    pass


def setup(stand_ins=None):
    """Makes the build's imports work: tools/textures/texture_codecs.py stands in for etcpak and texture2ddecoder
    (and empty astc_encoder/fmod_toolkit), always in Pyodide and when `stand_ins` is True on desktop Python."""
    import texture_codecs

    if stand_ins is None:
        stand_ins = sys.platform == "emscripten"
    if stand_ins:
        for name in ("etcpak", "texture2ddecoder", "astc_encoder", "fmod_toolkit"):
            mod = sys.modules.get(name)
            if mod is not None and not getattr(mod, "__doc__", "").startswith("tools/textures/texture_codecs.py"):
                del sys.modules[name]
        return texture_codecs.install()
    return []


def sha256_file(path, chunk=4 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _read_build_settings_scene_count(ggm_path: Path) -> int:
    """Reads Unity BuildSettings (ClassID 141) scene count from globalgamemanagers."""
    import UnityPy

    env = UnityPy.load(ggm_path.read_bytes())
    for obj in env.objects:
        if obj.type.name == "BuildSettings" or obj.class_id == 141:
            d = obj.read_typetree()
            scenes = d.get("scenes")
            if isinstance(scenes, list) and len(scenes) > 0:
                return len(scenes)
    raise Refused(f"{ggm_path.name}: missing or empty BuildSettings scene list")


def _read_serialized_externals(path: Path) -> list[str]:
    """Reads external serialized-file dependencies from a Unity serialized file header/metadata only."""
    import struct
    from UnityPy.files import SerializedFile
    from UnityPy.streams import EndianBinaryReader

    with open(path, "rb") as fh:
        hdr = fh.read(48)
        if len(hdr) < 20:
            raise ValueError("truncated serialized file")
        meta_size, file_size, version, data_offset = struct.unpack(">IIII", hdr[:16])
        if version >= 22:
            if len(hdr) < 48:
                raise ValueError("truncated v22 serialized header")
            meta_size, file_size, data_offset = struct.unpack(">IQQ", hdr[20:40])
            read_len = max(48 + meta_size, min(file_size, data_offset))
        else:
            read_len = max(20 + meta_size, min(file_size, data_offset))
        fh.seek(0)
        buf = fh.read(min(read_len, 64 << 20))
    sf = SerializedFile(EndianBinaryReader(buf))
    exts = [getattr(ext, "path", "") or "" for ext in getattr(sf, "externals", ())]
    del sf, buf
    return exts


def _validate_install_data_inventory(game: Path) -> str | None:
    """Checks required Rubinite_Data files, all BuildSettings scenes (level0..level{N-1}),
    and their transitive serialized external dependencies (e.g. sharedassets*.assets)."""
    data_dir = game / DATA_DIR
    for rel in (
        "globalgamemanagers",
        "globalgamemanagers.assets",
        "resources.assets",
        "Resources/unity_builtin_extra",
        "Resources/unity default resources",
        "StreamingAssets/Master.bank",
    ):
        if not (data_dir / rel).is_file():
            return f"{DATA_DIR}/{rel} is missing"
    try:
        scene_count = _read_build_settings_scene_count(data_dir / "globalgamemanagers")
    except Exception as exc:  # noqa: BLE001
        return f"{DATA_DIR}/globalgamemanagers could not be parsed ({exc})"

    queue = [
        "globalgamemanagers",
        "globalgamemanagers.assets",
        "resources.assets",
        *(f"level{idx}" for idx in range(scene_count)),
    ]
    seen: set[str] = set()
    parsed = 0
    while queue:
        sub = queue.pop()
        low = sub.lower()
        if low in seen:
            continue
        seen.add(low)
        target = data_dir / sub
        if not target.is_file():
            return f"{DATA_DIR}/{sub} is missing"
        try:
            exts = _read_serialized_externals(target)
        except Exception as exc:  # noqa: BLE001
            return f"{DATA_DIR}/{sub} could not be parsed ({exc})"
        parsed += 1
        if parsed % 16 == 0:
            gc.collect()
        for ep in exts:
            ep = ep.replace("\\", "/")
            if not ep or ep.lower().startswith("library/"):
                continue
            if ep.lower().startswith("resources/"):
                dep = "Resources/" + ep.split("/", 1)[1]
                if dep.lower() not in seen:
                    queue.append(dep)
            elif "/" not in ep:
                if ep.lower() not in seen:
                    queue.append(ep)
    gc.collect()
    return None


def inspect(game_dir, game_pack_path, site):
    """Checks the install against the pinned Steam build `site` in `game-pack.json` (Rubinite.exe, UnityPlayer.dll,
    globalgamemanagers, every pinned managed DLL by SHA-256, and required Rubinite_Data scenes/assets).
    Returns {"ok": True, "build": name} or {"ok": False, "error": why}."""
    game = Path(game_dir)
    gp = json.loads(Path(game_pack_path).read_text(encoding="utf-8"))
    build = next((b for b in gp["game"]["builds"] if b["name"] == site), None)
    if build is None:
        return {"ok": False, "error": f"This site's files don't agree ({site} isn't in its game pack). Reload the page."}
    expected = dict(build.get("files") or {})
    expected[gp["game"]["binary"]] = build["binary"]
    order = sorted(expected, key=lambda rel: (not rel.endswith(("Assembly-CSharp.dll", "globalgamemanagers")), rel))
    for rel in order:
        target = game / rel
        if not target.is_file():
            why = f"{rel} is missing"
        elif sha256_file(target) != expected[rel]:
            why = f"{rel} differs"
        else:
            continue
        return {"ok": False, "error": (
            f"This builder supports one Steam build of Rubinite, the newest it knows: {site}. Your copy isn't it "
            f"({why}). If Steam has an update for Rubinite, install it (Steam, Library, Rubinite) and select the "
            "folder again. If your copy is already up to date, Steam has shipped a newer build than this site; "
            "wait for the site to catch up.")}
    missing_why = _validate_install_data_inventory(game)
    if missing_why is not None:
        return {"ok": False, "error": (
            f"Your Rubinite installation is incomplete ({missing_why}). Verify the game files in Steam "
            "(Library, Rubinite, Properties, Installed Files) and select the folder again.")}
    return {"ok": True, "build": site}


def _inventory_work_plan(data_dir, build_name):
    """Scans `data_dir` once and computes the deterministic client-side work plan (no plan.json needed)."""
    import subst
    import texture_build

    inv = subst.inventory(data_dir)
    approved = texture_build.load_allowlist()
    textures = []
    inline_by_file = collections.defaultdict(list)
    for entry in inv["textures"]:
        if not texture_build.substitutable_inventory_entry(entry, approved):
            continue
        info = entry["info"]
        rec = {
            "file": entry["file"],
            "path_id": int(entry["path_id"]),
            "width": int(info["width"]),
            "height": int(info["height"]),
            "data_size": int(info["data_size"]),
            "inline": info["data_kind"] == subst.INLINE,
        }
        textures.append(rec)
        if rec["inline"]:
            inline_by_file[entry["file"]].append(int(entry["path_id"]))

    # Video-only stream files and trimmable stream files (exact tools/textures/build_pack.py logic).
    refs = collections.defaultdict(set)
    ends = {}
    video_ends = {}
    stream_names = {}
    for s in inv["streams"]:
        key = subst.stream_key(s["path"])
        refs[key].add(s["class"])
        stream_names[key] = s["path"].rpartition("/")[2]
        end_pos = int(s["offset"]) + int(s["size"])
        if s["class"] != "VideoClip":
            ends[key] = max(ends.get(key, 0), end_pos)
        else:
            video_ends[key] = max(video_ends.get(key, 0), end_pos)
    video_streams = sorted(p for p, classes in refs.items() if classes == {"VideoClip"})
    trim_candidates = {}
    for key, name in sorted(stream_names.items()):
        keep = ends.get(key, 0)
        if keep and video_ends.get(key, 0) > keep:
            trim_candidates[key] = {"name": name, "keep": keep}

    stripped_files = {}
    for fname, pids in sorted(inline_by_file.items()):
        p = Path(data_dir) / fname
        stripped_files[fname] = {"path_ids": sorted(pids), "source_size": p.stat().st_size if p.is_file() else 0}

    return {
        "build": build_name,
        "textures": textures,
        "stripped_files": stripped_files,
        "video_streams": video_streams,
        "trim_candidates": trim_candidates,
        "streams": inv["streams"],
    }


def _finish_pack(writer, out_dir, by_format, t0):
    import subst

    # Deterministic canonical order matching subst.merge_packs.
    writer.items.sort(key=lambda it: (it[0].lower(), it[0], it[1]))
    manifest_path = writer.write(out_dir)
    m, digests = subst.verify_pack(manifest_path)
    return m, digests[manifest_path.name], {
        "textures": len(m.textures),
        "containers": [cname for cname, _ in m.containers],
        "seconds": round(time.time() - t0, 1),
        "texel_bytes": dict(by_format),
        "stored": sum(s for _, s in m.containers),
    }


def build_texture_pack(data_dir, work_plan, out_dir, log, progress, frac=(0.0, 1.0), only_files=None, sprite_audit=None):
    """Builds the texture substitution pack into `out_dir` (manifest.bin, textures.bin) directly from the
    player's install. Returns `(Manifest, manifest_sha256, stats)`."""
    import subst
    import texture_build

    approved = texture_build.load_allowlist()
    selected = [
        t for t in work_plan["textures"]
        if only_files is None or t["file"] in only_files
    ]
    inv_textures = [
        {"file": t["file"], "path_id": t["path_id"], "info": {"data_size": t["data_size"]}}
        for t in selected
    ]
    size_by_key = {(t["file"], t["path_id"]): t["data_size"] for t in selected}
    lo, hi = frac
    if sprite_audit is None:
        progress(lo, "Auditing sprite textures")
    jobs = texture_build.plan_jobs(inv_textures, data_dir, None, approved, chunk_bytes=1 << 32, sprite_audit=sprite_audit)
    writer = subst.Writer(work_plan["build"], lz4=True)
    total = sum(t["data_size"] for t in selected) or 1
    done_bytes = 0
    t0 = time.time()
    seen = set()
    by_format = collections.Counter()
    for i, job in enumerate(jobs):
        for key, info, fmt, w, h, mips, texels, decision in texture_build.iter_file(job):
            if info is None:
                raise Refused(f"{key[0]} {key[1]} ({decision['name']}): not decoded: {decision['error']}")
            asset = subst.AssetInfo(**info)
            writer.add(key[0], key[1], asset, texture_build.FORMATS[fmt], w, h, mips, texels,
                       approved_readable=asset.readable)
            seen.add(key)
            by_format[fmt] += len(texels)
            done_bytes += size_by_key.get(key, 0)
            if len(seen) % 8 == 0:
                progress(lo + (hi - lo) * done_bytes / total, f"Textures: {len(seen)} of {len(selected)}")
        gc.collect()
        progress(lo + (hi - lo) * done_bytes / total, f"Textures: {len(seen)} of {len(selected)}")
        if i % 8 == 0 or i == len(jobs) - 1:
            log(f"  {i + 1}/{len(jobs)} files, {len(seen)} textures ({time.time() - t0:.0f} s)")
    missing = sorted(set(size_by_key) - seen)
    if missing:
        raise Refused(f"{len(missing)} expected textures were not built, first {missing[0]}")
    return _finish_pack(writer, out_dir, by_format, t0)


def plan_audit_shards(game_dir, count):
    """Partitions serialized files by file size (largest-first LPT) for sharded sprite auditing."""
    import subst

    count = max(1, int(count))
    data_dir = Path(game_dir) / DATA_DIR
    files = subst.serialized_files(data_dir)
    weights = {f: (data_dir / f).stat().st_size for f in files}
    groups = [[] for _ in range(count)]
    loads = [0] * count
    for name in sorted(files, key=lambda f: (-weights[f], f)):
        i = min(range(count), key=loads.__getitem__)
        groups[i].append(name)
        loads[i] += weights[name]
    return {"all_files": files, "shards": groups}


def audit_pass1_part(game_dir, files):
    """Worker Pass 1 of sharded sprite audit. Returns Python-JSON string (preserving 64-bit path IDs)."""
    import texture_build

    return texture_build.audit_pass1_shard(Path(game_dir) / DATA_DIR, list(files))


def audit_merge_pass1(all_files, shard_jsons):
    """Coordinator merge of Pass 1 shard JSONs. Returns an opaque `(state, pass2_query_json)` pair."""
    import texture_build

    return texture_build.audit_merge_pass1_shards(list(all_files), list(shard_jsons))


def audit_pass2_query(merged):
    """Returns the Pass 2 query JSON string (or None when no Pass 2 scan is needed) from `audit_merge_pass1`."""
    return merged[1]


def audit_pass2_part(game_dir, files, query_json):
    """Worker Pass 2 raw-byte scan of sharded sprite audit. Returns JSON list of tainted keys."""
    import texture_build

    return texture_build.audit_pass2_shard(Path(game_dir) / DATA_DIR, list(files), query_json)


def audit_finalize_parts(merged, hit_jsons, work_plan_json, count):
    """Coordinator finalization of sharded sprite audit. Returns a list of `count` JSON subsets, one per worker."""
    import texture_build

    sprite_audit = texture_build.audit_finalize_shards(merged[0], list(hit_jsons))
    work_plan = json.loads(work_plan_json)
    groups = split_work(work_plan, count)
    return [texture_build.dump_sprite_audit_subset(sprite_audit, g["files"]) for g in groups]


def split_work(work_plan, count):
    """Keep each serialized file with its textures and strip_inline cut; spread port tables across workers (LPT)."""
    count = max(1, int(count))
    weights = collections.defaultdict(int)
    for rec in work_plan["textures"]:
        weights[rec["file"]] += rec.get("width", 0) * rec.get("height", 0) * 4 + rec.get("data_size", 0)
    for fname, meta in work_plan["stripped_files"].items():
        weights[fname] += meta.get("source_size", 0) // 4
    items = [(w, "file", name) for name, w in weights.items()]
    for how, w in TABLE_WEIGHTS.items():
        items.append((w, "table", how))
    groups = [{"files": [], "tables": []} for _ in range(count)]
    loads = [0] * count
    for w, kind, name in sorted(items, key=lambda it: (-it[0], it[1], it[2])):
        i = min(range(count), key=loads.__getitem__)
        groups[i]["files" if kind == "file" else "tables"].append(name)
        loads[i] += w
    return groups


def _strip_one(data_dir, out_data, fname, inline_ids):
    import strip_inline

    src = Path(data_dir) / fname
    if not src.is_file():
        raise Refused(f"{DATA_DIR}/{fname} is missing")
    raw = src.read_bytes()
    data, _cut = strip_inline.strip(src, set(inline_ids), data=raw)
    del raw
    dst = Path(out_data) / fname
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return dst


def _build_table(how, game, data_dir, base, out):
    tmp_root = out / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    if how == "events":
        import fmod_rules

        dst = out / "data" / FMOD_EVENTS_REL
        dst.parent.mkdir(parents=True, exist_ok=True)
        fmod_rules.write_events_json(data_dir / "StreamingAssets", dst)
        return dst
    if how == "skins":
        import skin_rules

        tmp_dir = tmp_root / "spriteskin"
        skin_rules.export(game, tmp_dir)
        made = (tmp_dir / "skins.tsv").read_bytes()
        shutil.rmtree(tmp_dir, ignore_errors=True)
        dst = out / "data" / SPRITE_SKINS_REL
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(made)
        return dst
    if how == "cg_jobs":
        import cg_jobs

        jobs = cg_jobs.generate_cg_jobs_from_data_dir(
            data_dir,
            cg_manifest=base / "cg" / "cg-programs.txt",
            builtin_cg=base / "builtin-cg.json",
        )
        blob = cg_jobs.encode_cg_jobs(jobs)
        dst = out / "cg-jobs.bin"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(blob)
        return dst
    raise Refused(f"unknown table kind {how!r}")


def prepare_videos(inputs, out_dir):
    """Plan the coordinator's video work before the original streams are dropped from the VPK."""
    import video_rules

    folder = Path(out_dir) / "data" / Path(VIDEOS_REL).parent
    jobs = []
    video_rules.export(inputs["game"], folder, frame_jobs=jobs)
    if not jobs or len({job["archive"].lower() for job in jobs}) != len(jobs):
        raise Refused("missing or duplicate tutorial video clips")
    inputs["videos"] = [job["archive"] for job in jobs]
    for job in jobs:
        job["path"] = str(inputs["data_dir"] / job["source"])
        job["dst"] = str(folder / job["archive"])
    gc.collect()
    return jobs


def video_entries(inputs, out):
    folder = out / "data" / Path(VIDEOS_REL).parent
    entries = []
    for name in ["videos.tsv", *inputs["videos"]]:
        path = folder / name
        if not path.is_file() or not path.stat().st_size:
            raise Refused(f"missing tutorial video output: {name}")
        entries.append([path.relative_to(out).as_posix(), "out", str(path)])
    return entries


def prepare_shader_jobs(game_dir, base_dir, out_dir, log):
    """The coordinator can build shader jobs independently of either sprite audit."""
    start = time.time()
    game = Path(game_dir)
    _build_table("cg_jobs", game, game / DATA_DIR, Path(base_dir), Path(out_dir))
    gc.collect()
    log(f"Shader jobs ready ({time.time() - start:.1f} s)")


def prepare_part(game_dir, base_dir, out_dir, index, count, work_plan_json, audit_json, log, progress,
                 coordinator_shaders=False):
    """Packs textures, strips inline texels, and builds assigned port tables for one disjoint worker slice."""
    import texture_build

    work_plan = json.loads(work_plan_json)
    group = split_work(work_plan, count)[index]
    names = set(group["files"])
    tables = [t for t in group["tables"] if not (coordinator_shaders and t == "cg_jobs")]
    if not names and not tables:
        progress(1.0, "Batch complete")
        return []

    game = Path(game_dir)
    data_dir = game / DATA_DIR
    base = Path(base_dir)
    out = Path(out_dir)
    out_data = out / "data"

    has_tex = any(t["file"] in names for t in work_plan["textures"])
    stripped = [
        (fname, meta["path_ids"])
        for fname, meta in sorted(work_plan["stripped_files"].items())
        if fname in names
    ]
    has_extra = bool(stripped or tables)
    tex_end = 0.80 if has_extra else 1.0

    paths = []
    if has_tex:
        sprite_audit = texture_build.load_sprite_audit_subset(audit_json)
        pack = out / f"part-{index}"
        _, _, stats = build_texture_pack(
            data_dir, work_plan, pack, log, progress, (0.0, tex_end), only_files=names, sprite_audit=sprite_audit,
        )
        paths.extend(str(pack / name) for name in ["manifest.bin", *stats["containers"]])
        del sprite_audit
        gc.collect()

    if stripped:
        for i, (fname, pids) in enumerate(stripped):
            progress(tex_end + 0.08 * i / len(stripped), f"Cutting {fname}")
            dst = _strip_one(data_dir, out_data, fname, pids)
            paths.append(str(dst))
            gc.collect()

    if tables:
        table_base = tex_end + (0.08 if stripped else 0.0)
        table_span = 1.0 - table_base
        labels = {
            "events": "FMOD events table",
            "skins": "Sprite skins",
            "cg_jobs": "Shader compile jobs",
        }
        for i, how in enumerate(tables):
            progress(table_base + table_span * i / len(tables), labels.get(how, how))
            dst = _build_table(how, game, data_dir, base, out)
            paths.append(str(dst))
            gc.collect()

    progress(1.0, "Batch complete")
    return paths


def merge_parts(work_plan, out, count, progress):
    """Consume temporary worker packs in release order without recompressing their LZ4 blocks."""
    import subst

    start = time.time()
    writer = subst.Writer(work_plan["build"])
    expected = {(t["file"], t["path_id"]) for t in work_plan["textures"]}
    by_format = collections.Counter()
    try:
        for i in range(count):
            folder = out / f"part-{i}"
            if not folder.exists():
                continue
            manifest = subst.read_manifest((folder / "manifest.bin").read_bytes())
            if manifest.build != writer.build or [name for name, _ in manifest.containers] != [subst.CONTAINER]:
                raise Refused(f"unexpected texture pack from worker {i + 1}")
            with (folder / subst.CONTAINER).open("rb") as f:
                for r in manifest.textures:
                    key = (r.file, r.path_id)
                    if key not in expected:
                        raise Refused(f"unexpected or duplicate texture {r.file} {r.path_id}")
                    expected.remove(key)
                    f.seek(r.offset)
                    block = f.read(r.stored_size)
                    if len(block) != r.stored_size or hashlib.sha256(block).digest() != r.sha256:
                        raise Refused(f"damaged texture {r.file} {r.path_id} from worker {i + 1}")
                    writer.items.append((
                        r.file, r.path_id, r.asset, r.fmt, r.codec, r.mips, r.width, r.height, block, r.texel_bytes,
                    ))
                    by_format[subst.FORMAT_NAMES[r.fmt]] += r.texel_bytes
            (folder / subst.CONTAINER).unlink()
            (folder / "manifest.bin").unlink()
            folder.rmdir()
            progress(0.05 + 0.35 * (i + 1) / count, "Joining texture packs")
        if expected:
            raise Refused(f"{len(expected)} missing textures from workers")
    finally:
        for i in range(count):
            folder = out / f"part-{i}"
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
    progress(0.45, "Verifying texture pack")
    return _finish_pack(writer, out / "data" / "radical-textures", by_format, start)


def _clip_bank_file(clip):
    name = clip.get("bankFile") or (clip["bank"] + ".bank" if clip.get("bank") else None)
    return name.replace("\\", "/").lower() if name else None


def _used_fmod_banks(events_path):
    table = json.loads(Path(events_path).read_text(encoding="utf-8"))
    named = {b for b in (_clip_bank_file(c) for c in table.get("clips", ())) if b}
    if not named:
        raise Refused("FMOD events.json names no bank files")
    return named


def _collect_game_entries(data_dir, *, skip_top_lower, used_banks):
    """Walks `data_dir` (excluding Managed/Plugins, replaced/omitted top-level files, and unplayed FMOD banks)."""
    data_dir = Path(data_dir)
    entries = []
    for dirpath, dirnames, filenames in os.walk(data_dir):
        d = Path(dirpath)
        if d == data_dir:
            dirnames[:] = sorted(n for n in dirnames if n.lower() not in LEFT_OUT_TOP)
        else:
            dirnames.sort()
        for n in sorted(filenames):
            rel = (d / n).relative_to(data_dir).as_posix()
            low = rel.lower()
            if "/" not in rel and low in skip_top_lower:
                continue
            folder, _, rest = low.partition("/")
            if folder == "streamingassets" and rest.endswith(".bank") and rest not in used_banks:
                continue
            entries.append([f"data/{rel}", "game", f"{DATA_DIR}/{rel}"])
    return entries


def make_livearea(base_dir, out_dir, log=print):
    """Generates LiveArea art into out_dir/sce_sys/... from base/store/ images pinned in base/livearea.json."""
    import livearea
    import rubinite_livearea

    base = Path(base_dir)
    cfg = rubinite_livearea.load_config(base / "livearea.json")
    sources = {}
    for name, (_remote, sha) in cfg["sources"].items():
        p = base / STORE_DIR / name
        if not p.is_file():
            raise Refused(f"the site has no {STORE_DIR}/{name}; reload the page")
        blob = p.read_bytes()
        if hashlib.sha256(blob).hexdigest() != sha:
            raise Refused(f"the site's {STORE_DIR}/{name} isn't the pinned image; reload the page")
        sources[name] = blob
    entries = []
    for name, data in rubinite_livearea.make_livearea_files(sources, cfg, log=log).items():
        vpk_name = livearea.FLAT_LIVEAREA_MAP[name]
        dst = Path(out_dir) / vpk_name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        entries.append([vpk_name, "out", str(dst)])
    return entries


def make_trophies(base_dir, out_dir, log=print):
    """Packs `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` from staged metadata + same-origin icon archive + store art."""
    import rubinite_trophies

    base = Path(base_dir)
    if not (base / "trophies.json").is_file():
        raise Refused("the site has no trophies.json; reload the page")
    trp_bytes = rubinite_trophies.build_trp_from_web_base(base, log=log)
    vpk_name = f"sce_sys/trophy/{rubinite_trophies.NP_COMM_ID}/TROPHY.TRP"
    dst = Path(out_dir) / vpk_name
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(trp_bytes)
    return [[vpk_name, "out", str(dst)]]


def scan_metadata(game_dir, log, progress):
    """Resolve AOT roots before packing, so the compiler can run alongside the data workers."""
    import engine_classes
    import persistent_calls

    data_dir = Path(game_dir) / DATA_DIR
    progress(0.06, "Scanning UnityEvent targets and engine classes for AOT")
    t_meta = time.time()
    pc_targets, _pc_unresolved = persistent_calls.scan(data_dir)
    ec_classes = engine_classes.scan(data_dir)
    if isinstance(ec_classes, tuple):
        ec_classes = ec_classes[0]
    log(f"AOT metadata: {len(pc_targets)} persistent-call targets, {len(ec_classes)} engine classes "
        f"({time.time() - t_meta:.1f} s)")
    gc.collect()

    return pc_targets, ec_classes


def write_metadata(metadata, out_dir):
    import engine_classes
    import persistent_calls

    aot_dir = Path(out_dir) / "_aot"
    aot_dir.mkdir(parents=True, exist_ok=True)
    pc_path = aot_dir / "persistent-calls.tsv"
    ec_path = aot_dir / "engine-classes.txt"
    persistent_calls.write_tsv(metadata[0], pc_path)
    engine_classes.write_list(metadata[1], ec_path)
    return {"persistent_calls": str(pc_path), "engine_classes": str(ec_path)}


def check_inputs(game_dir, base_dir, build_name, log, progress, metadata=None):
    """Scans the verified game install once to build the client-side work plan and AOT metadata."""
    t_start = time.time()
    game = Path(game_dir)
    data_dir = game / DATA_DIR
    base = Path(base_dir)
    if not (data_dir / "globalgamemanagers").is_file():
        raise Refused(f"{DATA_DIR}/globalgamemanagers is missing")

    progress(0.02, "Scanning game assets and texture inventory")
    work_plan = _inventory_work_plan(data_dir, build_name)
    top_sizes = {p.name.lower(): p.stat().st_size for p in data_dir.iterdir() if p.is_file()}
    import subst
    missing_streams = set()
    max_stream_end: dict[str, int] = {}
    for s in work_plan["streams"]:
        key = subst.stream_key(s["path"])
        if key not in top_sizes:
            missing_streams.add(key)
            continue
        off = int(s["offset"])
        sz = int(s["size"])
        if off < 0 or sz < 0:
            raise Refused(f"Corrupt stream reference for {key} (offset={off}, size={sz})")
        end_pos = off + sz
        if end_pos > max_stream_end.get(key, 0):
            max_stream_end[key] = end_pos
    if missing_streams:
        missing_list = sorted(missing_streams)
        raise Refused(
            f"Incomplete Rubinite install: missing referenced stream file(s): {', '.join(missing_list[:5])}"
        )
    truncated_streams = [
        f"{key} ({top_sizes[key]} < {req_end} bytes)"
        for key, req_end in sorted(max_stream_end.items())
        if top_sizes[key] < req_end
    ]
    if truncated_streams:
        raise Refused(
            f"Incomplete Rubinite install: truncated stream file(s): {', '.join(truncated_streams[:5])}"
        )
    log(f"Inventory: {len(work_plan['textures'])} textures, {len(work_plan['stripped_files'])} inline-strip files, "
        f"{len(work_plan['video_streams'])} video-only streams ({time.time() - t_start:.1f} s)")

    if metadata is None:
        metadata = scan_metadata(game_dir, log, progress)

    # Compact JSON for helper workers (excludes large raw streams list they don't need).
    worker_plan_json = json.dumps({
        "build": work_plan["build"],
        "textures": work_plan["textures"],
        "stripped_files": work_plan["stripped_files"],
    }, separators=(",", ":"))
    gc.collect()
    return {
        "t_start": t_start,
        "game": game,
        "data_dir": data_dir,
        "base": base,
        "work_plan": work_plan,
        "worker_plan_json": worker_plan_json,
        "pc_targets": metadata[0],
        "ec_classes": metadata[1],
    }


def worker_plan_json(inputs):
    return inputs["worker_plan_json"]


def prepare_art(inputs, out_dir, log):
    """Use the coordinator while helpers pack textures. Preserve archive order in finish_build."""
    base = inputs["base"]
    out = Path(out_dir)
    inputs["art"] = make_livearea(base, out, log), make_trophies(base, out, log)
    gc.collect()


def finish_build(inputs, out_dir, log, progress, parts=0, only_textures=None):
    """Finalizes data preparation using worker outputs when `parts > 0`, or serial execution otherwise."""
    import subst

    t_start = inputs["t_start"]
    game = inputs["game"]
    data_dir = inputs["data_dir"]
    base = inputs["base"]
    work_plan = inputs["work_plan"]
    out = Path(out_dir)
    out_data = out / "data"
    vpk = []
    summary = {"build": work_plan["build"]}

    # 1. Texture substitution pack.
    pack_dir = out_data / "radical-textures"
    if parts:
        manifest, manifest_sha, stats = merge_parts(work_plan, out, parts, progress)
    else:
        import texture_build

        manifest, manifest_sha, stats = build_texture_pack(
            data_dir, work_plan, pack_dir, log, progress, (0.08, 0.72), only_files=only_textures,
        )
        texture_build.clear_caches()
    gc.collect()
    summary["texture_pack"] = stats | {"manifest_sha256": manifest_sha}
    log(f"Texture pack: {stats['textures']} textures, {stats['stored'] / 2**20:.1f} MiB stored, "
        f"manifest {manifest_sha[:12]}... ({stats['seconds']:.0f} s)")
    for name in [*stats["containers"], "manifest.bin"]:
        p = pack_dir / name
        vpk.append([f"data/radical-textures/{name}", "out", str(p)])
    req_path = out_data / subst.REQUIRED_NAME
    req_path.parent.mkdir(parents=True, exist_ok=True)
    req_path.write_bytes((manifest_sha + "\n").encode("ascii"))
    vpk.append([f"data/{subst.REQUIRED_NAME}", "out", str(req_path)])

    # 2. Compute skippable streams from the built manifest + inventory.
    skippable = set(subst.skippable_streams(manifest, {"streams": work_plan["streams"]}))
    video_streams = set(work_plan["video_streams"])

    # 3. Inline-stripped serialized files.
    progress(0.55 if parts else 0.74, "Cutting substituted inline texels")
    only_set = set(only_textures) if only_textures is not None else None
    replaced_top = set()
    stripped_count = 0
    for fname, meta in sorted(work_plan["stripped_files"].items()):
        if only_set is not None and fname not in only_set:
            continue
        dst = out_data / fname
        if not parts:
            dst = _strip_one(data_dir, out_data, fname, meta["path_ids"])
        elif not dst.is_file():
            raise Refused(f"missing worker output: {fname}")
        replaced_top.add(fname.lower())
        vpk.append([f"data/{fname}", "out", str(dst)])
        stripped_count += 1

    # 4. Trimmed stream files (cut VideoClip tails from kept stream files like resources.resource).
    trimmed_count = 0
    for key, spec in sorted(work_plan["trim_candidates"].items()):
        if key in skippable or key in video_streams:
            continue
        src = data_dir / spec["name"]
        if not src.is_file():
            raise Refused(f"{DATA_DIR}/{spec['name']} is missing")
        with open(src, "rb") as f:
            trimmed_bytes = f.read(spec["keep"])
        if len(trimmed_bytes) != spec["keep"]:
            raise Refused(
                f"{DATA_DIR}/{spec['name']} is truncated ({len(trimmed_bytes)} < {spec['keep']} bytes)"
            )
        dst = out_data / spec["name"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(trimmed_bytes)
        replaced_top.add(spec["name"].lower())
        vpk.append([f"data/{spec['name']}", "out", str(dst)])
        trimmed_count += 1
    log(f"{stripped_count} files stripped, {trimmed_count} stream files trimmed, "
        f"{len(skippable)} .resS + {len(video_streams)} video streams omitted")

    # 5. Port tables & client-side shader compile jobs.
    table_specs = (
        ("events", f"data/{FMOD_EVENTS_REL}", out_data / FMOD_EVENTS_REL, 0.78, "FMOD events table"),
        ("skins", f"data/{SPRITE_SKINS_REL}", out_data / SPRITE_SKINS_REL, 0.82, "Sprite skins"),
        ("cg_jobs", "cg-jobs.bin", out / "cg-jobs.bin", 0.90, "Shader compile jobs"),
    )
    for how, vpk_name, expected_path, frac, label in table_specs:
        if parts:
            if not expected_path.is_file():
                raise Refused(f"missing worker output: {vpk_name}")
            dst = expected_path
        else:
            progress(frac, label)
            dst = _build_table(how, game, data_dir, base, out)
        vpk.append([vpk_name, "out", str(dst)])
    if "videos" not in inputs:
        # Direct desktop Python builds use the native exporter. A partial texture benchmark writes no VPK.
        import video_rules

        table = video_rules.export(game, (out_data / VIDEOS_REL).parent, ffmpeg=False if only_textures else None)
        if not only_textures and (table["summary"]["problems"] or not table["clips"]
                                  or any(not c["stills"] for c in table["clips"].values())):
            raise Refused("tutorial video extraction failed: " + ", ".join(table["summary"]["problems"]))
        inputs["videos"] = [name for c in table["clips"].values() for name in c["stills"]]
    vpk.extend(video_entries(inputs, out))
    summary["cg_jobs_bytes"] = (out / "cg-jobs.bin").stat().st_size

    # 6. First-use preload list (staged from open-source recovered/first-use.txt).
    fu_src = base / "first-use.txt"
    if not fu_src.is_file():
        raise Refused("the site has no base/first-use.txt; reload the page")
    fu_dst = out_data / FIRST_USE_REL
    fu_dst.parent.mkdir(parents=True, exist_ok=True)
    fu_dst.write_bytes(fu_src.read_bytes())
    vpk.append([f"data/{FIRST_USE_REL}", "out", str(fu_dst)])

    # 7. Remaining verbatim game data files (pruning unplayed FMOD banks).
    used_banks = _used_fmod_banks(out_data / FMOD_EVENTS_REL)
    skip_top_lower = skippable | video_streams | replaced_top
    game_entries = _collect_game_entries(data_dir, skip_top_lower=skip_top_lower, used_banks=used_banks)
    vpk.extend(game_entries)
    log(f"{len(game_entries)} game data files selected ({len(used_banks)} played FMOD banks kept)")

    # 8. LiveArea art and native PS Vita trophies.
    progress(0.92, "LiveArea art")
    # Serial fallback clears the output tree, including any speculative art.
    if not parts or "art" not in inputs:
        prepare_art(inputs, out, log)
    livearea_entries, trophy_entries = inputs["art"]
    vpk += livearea_entries
    summary["livearea_sources"] = sorted(
        f"{STORE_DIR}/{name}"
        for name in json.loads((base / "livearea.json").read_text(encoding="utf-8"))["sources"]
    )
    progress(0.96, "PS Vita trophies")
    vpk += trophy_entries
    summary["trophies"] = {
        "path": trophy_entries[0][0],
        "bytes": os.path.getsize(trophy_entries[0][2]),
    }

    names = [v[0] for v in vpk]
    dup = [n for n, c in collections.Counter(n.lower() for n in names).items() if c > 1]
    if dup:
        raise Refused(f"two files named {dup[0]}")
    summary["seconds"] = round(time.time() - t_start, 1)
    summary["data_bytes"] = sum(os.path.getsize(v[2]) if v[1] == "out" else 0 for v in vpk)
    progress(1.0, "Data ready")
    return {
        "entries": vpk,
        "summary": summary,
        "aot_metadata": write_metadata((inputs["pc_targets"], inputs["ec_classes"]), out),
    }


def build(game_dir, base_dir, out_dir, build_name, log=print, progress=lambda f, t: None, only_textures=None):
    """Serial end-to-end data preparation entrypoint."""
    inputs = check_inputs(game_dir, base_dir, build_name, log, progress)
    return finish_build(inputs, out_dir, log, progress, only_textures=only_textures)
