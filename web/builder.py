# Layout after xob0t/t2d-radical's web/builder.py (MIT, (c) 2026 xob0t).
"""Builds Rubinite's PS Vita data in the browser, from the player's own install (docs/web-builder.md).

web/worker.js runs this under Pyodide with the port's own build code beside it: tools/textures/{texture_build,
rules, strip_inline, texture_codecs}.py, tools/fmod/{fmod_bank,fmod_rules}.py, tools/spriteskin/skin_rules.py,
tools/video/video_rules.py, tools/rubinite_livearea.py, tools/rubinite_trophies.py, and Radical's
tools/texture-subst/subst.py and tools/web-builder/{livearea,trp}.py, with UnityPy's pure-Python reader. tools/textures/texture_codecs.py stands in for
etcpak and texture2ddecoder, which have no Pyodide build; tests and scripts/vita/web_headless.py run it the same way
on a desktop Python.

What it makes is what scripts/vita/stage_data.py stages, for the self-contained VPK's app0:/data: the base's
plan.json (scripts/vita/stage_web.py) lists every file of that folder, with its size and SHA-256 from the
command-line build of the same Steam build, and how each one is made:
- "game": the install's own file, copied as it is;
- "pack": the texture substitution pack (radical-textures/), built here by the very code tools/textures/build_pack.py
  runs, each texture checked against the command-line pack's record (format, size, mips, the SHA-256 of its texels);
- "required": radical-textures.required, the manifest's SHA-256;
- "stripped", "trimmed": the cut copies of game files (tools/textures/strip_inline.py; a stream file's video tail);
- "events", "skins", "videos": the FMOD events table, the SpriteSkin stand-in's skins and the VideoPlayer
  stand-in's table, made from the install as recovered/build.py makes them;
- "first-use": Radical's first-use list (recovered/first-use.txt, in the base);
- "still": the VideoPlayer stand-in's stills, which need a video decoder (ffmpeg on the command line): not made here
  yet (docs/web-builder.md, "Not yet").
Every file it makes, and every game file it copies, must match plan.json, or the build stops.
"""

import collections
import hashlib
import json
import os
import sys
import time
from pathlib import Path

DATA_DIR = "Rubinite_Data"
PLAN_FORMAT = 1
STORE_DIR = "store"  # the site's copies of Steam's store images (base/store/<source name>), staged by stage_web.py
OPTIONAL_HOWS = frozenset({"still"})  # what this builder can't make yet; the VPK goes without it


class Refused(Exception):
    pass


def setup(stand_ins=None):
    """Makes the build's imports work: tools/textures/texture_codecs.py stands in for etcpak and texture2ddecoder (and an
    empty astc_encoder), always in Pyodide and when `stand_ins` is True on a desktop Python (a test of the browser's
    path). Returns the module names it stood in for."""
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


def load_plan(base_dir):
    plan = json.loads((Path(base_dir) / "plan.json").read_text(encoding="utf-8"))
    if plan.get("format") != PLAN_FORMAT:
        raise Refused(f"plan.json format {plan.get('format')!r}, this builder reads {PLAN_FORMAT}")
    return plan


def inspect(game_dir, game_pack_path, site):
    """Checks the install against the one Steam build this site supports, `site` (base-manifest.json's build, the same
    as plan.json's, which is encrypted until this check passes): the newest the game pack pins
    (scripts/vita/stage_web.py). Its pinned files (Rubinite.exe, UnityPlayer.dll, globalgamemanagers and every managed
    DLL) by SHA-256, as recovered/build.py's verify_build_pins does. {"ok": True, "build": name} or
    {"ok": False, "error": why}: the player sees `error`."""
    game = Path(game_dir)
    gp = json.loads(Path(game_pack_path).read_text(encoding="utf-8"))
    build = next((b for b in gp["game"]["builds"] if b["name"] == site), None)
    if build is None:
        return {"ok": False, "error": f"This site's files don't agree ({site} isn't in its game pack). Reload the page."}
    expected = dict(build.get("files") or {})
    expected[gp["game"]["binary"]] = build["binary"]
    # The small, telling files first: a Steam update changes Assembly-CSharp.dll and globalgamemanagers.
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
    return {"ok": True, "build": site}


def _texture_records(plan):
    """{(file, path_id): record} from plan.json's texture pack records."""
    keys = plan["texture_pack"]["fields"]
    return {(r[0], r[1]): dict(zip(keys, r)) for r in plan["texture_pack"]["records"]}


def _check_texture(key, rec, fmt, w, h, mips, texels, info):
    got = {"format": fmt, "width": w, "height": h, "mips": mips,
           "texels_sha256": hashlib.sha256(texels).hexdigest(), "source_sha256": info["source_sha256"].hex()}
    diff = [f"{k} {got[k]} (want {rec[k]})" for k in got if got[k] != rec[k]]
    if diff:
        raise Refused(f"{key[0]} {key[1]} ({rec['name']}): " + ", ".join(diff))


def build_texture_pack(data_dir, plan, out_dir, log, progress, frac=(0.0, 1.0), only_files=None):
    """The texture substitution pack into out_dir (manifest.bin, textures.bin), every record checked against the
    command-line pack's. Returns the manifest's SHA-256 (hex) and the stats."""
    import subst
    import texture_build

    want = _texture_records(plan)
    approved = texture_build.load_allowlist()
    textures = [{"file": f, "path_id": pid, "info": {"data_size": r["data_size"]}}
                for (f, pid), r in sorted(want.items()) if only_files is None or f in only_files]
    jobs = texture_build.plan_jobs(textures, data_dir, None, approved)
    writer = subst.Writer(plan["build"], lz4=True)
    total = sum(t["info"]["data_size"] for t in textures) or 1
    done_bytes = 0
    t0 = time.time()
    seen = set()
    by_format = collections.Counter()
    for i, job in enumerate(jobs):
        for key, info, fmt, w, h, mips, texels, decision in texture_build.build_file(job):
            rec = want.get(key)
            if info is None:
                raise Refused(f"{key[0]} {key[1]} ({decision['name']}): not decoded: {decision['error']}")
            if rec is None:
                raise Refused(f"{key[0]} {key[1]} ({decision['name']}): not in the command-line pack")
            _check_texture(key, rec, fmt, w, h, mips, texels, info)
            asset = subst.AssetInfo(**info)
            writer.add(key[0], key[1], asset, texture_build.FORMATS[fmt], w, h, mips, texels,
                       approved_readable=asset.readable)
            seen.add(key)
            by_format[fmt] += len(texels)
            done_bytes += rec["data_size"]
        lo, hi = frac
        progress(lo + (hi - lo) * done_bytes / total, f"Textures: {len(seen)} of {len(textures)}")
        if i % 8 == 0 or i == len(jobs) - 1:
            log(f"  {i + 1}/{len(jobs)} jobs, {len(seen)} textures ({time.time() - t0:.0f} s)")
    missing = sorted(set((t["file"], t["path_id"]) for t in textures) - seen)
    if missing:
        raise Refused(f"{len(missing)} textures of the command-line pack weren't made, first {missing[0]}")
    # The command-line pack's order (its manifest names files in the order its builder added them, biggest job first,
    # weighed over every Texture2D): with it the manifest is the same bytes, not only the same textures.
    order = {(r[0], r[1]): i for i, r in enumerate(plan["texture_pack"]["records"])}
    writer.items.sort(key=lambda it: order[(it[0], it[1])])
    manifest = writer.write(out_dir)
    m, digests = subst.verify_pack(manifest)
    return digests[manifest.name], {"textures": len(m.textures), "seconds": round(time.time() - t0, 1),
                                    "texel_bytes": dict(by_format),
                                    "stored": sum(s for _, s in m.containers)}


def _write_checked(path, data, entry):
    sha = hashlib.sha256(data).hexdigest()
    if len(data) != entry["size"] or sha != entry["sha256"]:
        raise Refused(f"{entry['path']}: made {len(data)} bytes, SHA-256 {sha[:12]}..., the command-line build has "
                      f"{entry['size']} bytes, {entry['sha256'][:12]}...")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_livearea(base_dir, out_dir, log=print):
    """The LiveArea art into out_dir/sce_sys/..., from Steam's store images as the site ships them
    (base_dir/store/<source name>: stage_web.py downloaded them and checked them against recovered/livearea.json's pins
    when it staged the site; checked against the pins again here). Returns its [vpk path, "out", path] entries."""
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
    """Packs `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` from the site's `base/trophies.json`, `base/trophy_icons.zip`,
    and `base/store/` (for ICON0.PNG). Returns its `[vpk path, "out", path]` entry."""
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


def build(game_dir, base_dir, out_dir, log=print, progress=lambda f, t: None, only_textures=None):
    """Makes everything the VPK needs that isn't the game's own file or the base's: out_dir/data/... (the files
    plan.json says are made) and out_dir/sce_sys/... (LiveArea art, from the site's copies of Steam's store images in
    base_dir/store/). Returns {"entries": [[vpk path, "game"|"out", path], ...], "summary": {...}}."""
    import strip_inline

    t_start = time.time()
    game = Path(game_dir)
    data_dir = game / DATA_DIR
    base = Path(base_dir)
    out = Path(out_dir)
    plan = load_plan(base)
    entries_by_how = collections.defaultdict(list)
    for e in plan["data"]:
        entries_by_how[e["how"]].append(e)
    unknown = set(entries_by_how) - {"game", "pack", "required", "stripped", "trimmed", "events", "skins", "videos",
                                     "first-use", "still"}
    if unknown:
        raise Refused(f"plan.json names files this builder can't make ({sorted(unknown)}); reload the page")
    vpk = []
    summary = {"build": plan["build"]}

    # 1. The game's files that go as they are, each checked (the lists of what to leave out hold only for them).
    progress(0.01, "Checking the game's files")
    copies = entries_by_how["game"]
    total = sum(e["size"] for e in copies) or 1
    done = 0
    t0 = time.time()
    for e in copies:
        src = data_dir / e["path"]
        if not src.is_file():
            raise Refused(f"{DATA_DIR}/{e['path']} is missing")
        if src.stat().st_size != e["size"] or sha256_file(src) != e["sha256"]:
            raise Refused(f"{DATA_DIR}/{e['path']} isn't the file of {plan['build']}: did Steam update the game "
                          "while this page was open?")
        done += e["size"]
        progress(0.01 + 0.07 * done / total, "Checking the game's files")
        vpk.append([f"data/{e['path']}", "game", f"{DATA_DIR}/{e['path']}"])
    log(f"{len(copies)} game files checked, {total / 2**20:.1f} MiB ({time.time() - t0:.0f} s)")

    # 2. The texture pack.
    pack_dir = out / "data" / "radical-textures"
    manifest_sha, stats = build_texture_pack(data_dir, plan, pack_dir, log, progress, (0.08, 0.85),
                                             only_files=only_textures)
    summary["texture_pack"] = stats | {"manifest_sha256": manifest_sha,
                                       "same_as_command_line": manifest_sha == plan["texture_pack"]["manifest_sha256"]}
    log(f"texture pack: {stats['textures']} textures, {stats['stored'] / 2**20:.1f} MiB stored, manifest "
        f"{manifest_sha[:12]}... ({'the same bytes as' if summary['texture_pack']['same_as_command_line'] else 'the same textures as, other LZ4 bytes than'}"
        f" the command-line pack; {stats['seconds']:.0f} s)")
    for e in entries_by_how["pack"]:
        p = out / "data" / e["path"]
        if not p.is_file():
            raise Refused(f"the texture pack has no {e['path']}")
        if summary["texture_pack"]["same_as_command_line"] and sha256_file(p) != e["sha256"]:
            raise Refused(f"{e['path']}: not the command-line pack's bytes")
        vpk.append([f"data/{e['path']}", "out", str(p)])
    for e in entries_by_how["required"]:
        p = out / "data" / e["path"]
        _write_checked(p, (manifest_sha + "\n").encode("ascii"), e)
        vpk.append([f"data/{e['path']}", "out", str(p)])

    # 3. The cut copies of game files.
    progress(0.86, "Cutting the textures' bytes out of the game's files")
    records = _texture_records(plan)
    inline = collections.defaultdict(set)
    for (f, pid), r in records.items():
        if r["inline"]:
            inline[f].add(pid)
    for e in entries_by_how["stripped"]:
        src = data_dir / e["path"]
        if src.stat().st_size != e["source_size"] or sha256_file(src) != e["source_sha256"]:
            raise Refused(f"{DATA_DIR}/{e['path']} isn't the file of {plan['build']}")
        data, _cut = strip_inline.strip(src, inline[e["path"]])
        dst = out / "data" / e["path"]
        _write_checked(dst, data, e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    for e in entries_by_how["trimmed"]:
        src = data_dir / e["path"]
        if src.stat().st_size != e["source_size"] or sha256_file(src) != e["source_sha256"]:
            raise Refused(f"{DATA_DIR}/{e['path']} isn't the file of {plan['build']}")
        with open(src, "rb") as f:
            data = f.read(e["size"])
        dst = out / "data" / e["path"]
        _write_checked(dst, data, e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    log(f"{len(entries_by_how['stripped'])} files cut, {len(entries_by_how['trimmed'])} trimmed")

    # 4. The port's tables, made from the install.
    progress(0.88, "FMOD events table")
    for e in entries_by_how["events"]:
        import fmod_rules

        tmp = out / "tmp" / "events.json"
        fmod_rules.write_events_json(data_dir / "StreamingAssets", tmp)
        dst = out / "data" / e["path"]
        _write_checked(dst, tmp.read_bytes(), e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    progress(0.91, "Sprite skins")
    for e in entries_by_how["skins"]:
        import skin_rules

        skin_rules.export(game, out / "tmp" / "spriteskin")
        dst = out / "data" / e["path"]
        _write_checked(dst, (out / "tmp" / "spriteskin" / "skins.tsv").read_bytes(), e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    progress(0.94, "Video table")
    for e in entries_by_how["videos"]:
        import video_rules

        video_rules.export(game, out / "tmp" / "video", ffmpeg=False)
        made = (out / "tmp" / "video" / "videos.tsv").read_bytes()
        if entries_by_how["still"]:
            # Without stills the table names none; the command line's names its .rvid archives.
            want = e.get("without_stills") or {}
            if hashlib.sha256(made).hexdigest() != want.get("sha256"):
                raise Refused("videos.tsv (without stills) isn't the command-line table's")
            dst = out / "data" / e["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(made)
        else:
            dst = out / "data" / e["path"]
            _write_checked(dst, made, e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    for e in entries_by_how["first-use"]:
        dst = out / "data" / e["path"]
        _write_checked(dst, (base / "first-use.txt").read_bytes(), e)
        vpk.append([f"data/{e['path']}", "out", str(dst)])
    skipped = entries_by_how["still"]
    summary["left_out"] = [e["path"] for e in skipped]
    if skipped:
        log(f"not made yet: {len(skipped)} video still archives ({sum(e['size'] for e in skipped) / 2**20:.1f} MiB); "
            "the tutorial windows keep their timing and show no picture")

    # 5. LiveArea art, as recovered/build.py makes it, from the site's copies of Steam's store images.
    progress(0.96, "LiveArea art")
    vpk += make_livearea(base, out, log)
    summary["livearea_sources"] = sorted(f"{STORE_DIR}/{name}" for name in json.loads(
        (base / "livearea.json").read_text(encoding="utf-8"))["sources"])

    # 6. Native PS Vita trophy pack (TROPHY.TRP) from staged metadata + same-origin icon archive + store art.
    progress(0.98, "PS Vita trophies")
    trophy_entries = make_trophies(base, out, log)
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
    progress(1.0, "Ready to save the VPK")
    return {"entries": vpk, "summary": summary}
