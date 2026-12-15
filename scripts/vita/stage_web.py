# Layout after xob0t/t2d-radical's scripts/vita/stage_web.py (MIT, (c) 2026 xob0t).
"""Stages Rubinite's browser VPK builder (web/) with its verified Vita base into work/web-site/ (docs/web-builder.md).

    RADICAL_ROOT=<radical> python -I scripts/vita/stage_web.py --staged <folder holding Rubinite_Data>
        [--vpk work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk] [--texture-pack work/textures/pack]
        [--schemas <radical>/work/typetrees] [--game <Rubinite>] [--out work/web-site] [--allow-stale-radical]
        [--store-images <folder>]

The inputs are the command-line build's own outputs for one Steam build, made from this PC's install:
- the VPK of `recovered/build.py --arch armv7 ... vpk`: Radical's tools/web-builder/export_base.py checks its whole
  provenance chain and exports eboot.bin, param.sfo, cg/, shader-cache.bin, the 6000.3.23f1 schema and an app0:
  radical-game.txt (data app0:/data, schemas app0:/typetrees) into web/base/;
- the data folder `scripts/vita/stage_data.py --local <folder>` wrote (--staged): what the Vita gets. Every file of
  it goes into web/base/plan.json with its size, SHA-256 and how the browser makes it (web/builder.py), so the
  browser's data is checked file by file against this one;
- the texture pack tools/textures/build_pack.py made (--texture-pack): plan.json records each texture's format, size,
  mips and the SHA-256 of its texels, so the browser's pack is checked texture by texture.
Nothing the game ships goes into the site, and nothing made from it goes in readable: the base's game-derived files
(ENCRYPTED: the eboot, with the game's code compiled in; the shader cache, its variants chosen by the game's materials;
plan.json, the game's file and texture names and hashes; the first-use list, the game's asset names) are encrypted
with Radical's tools/web-builder/base_crypto.py, under a key derived from the install's own managed DLLs (the files
dn2cpp compiles into the eboot). The page derives the same key from the player's copy (docs/web-builder.md,
"Encrypted base"). The rest is ours: the schema, Radical's and the port's shader programs, param.sfo, radical-game.txt,
the game pack and LiveArea config (both in this repo) and the port's Python. The web page makes the data from the
player's own install.

The site supports one Steam build: the newest the game pack pins (the last entry of game.builds), and the install
must be that build. The LiveArea art's sources, Steam's store images (recovered/livearea.json), are downloaded here,
once per staging, checked against their SHA-256 pins and shipped in the site (web/base/store/); the page reads only
those copies. A store image that no longer matches its pin stops the staging before anything is written: the deploy
fails, never the player's build. --store-images <folder> takes them from a folder instead of Steam's CDN (each
file named by its source or its remote name), checked the same way.

--allow-stale-radical exports a VPK built from other Radical sources than the checkout's (a test of the site; a
published base must come from a VPK of the current sources). --serve PORT serves the site on 127.0.0.1 afterwards.
"""

import argparse
import functools
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import locate  # noqa: E402

sys.path.insert(0, str(REPO / "tools"))
import rubinite_livearea  # noqa: E402
import rubinite_trophies  # noqa: E402

DEFAULT_OUT = REPO / "work" / "web-site"
SCHEMAS = ("6000.3.23f1",)
PLAN_FORMAT = 1
TEXTURE_FIELDS = ["file", "path_id", "name", "format", "width", "height", "mips", "texels_sha256", "source_sha256",
                  "data_size", "inline"]
# The port's Python the worker runs (web/worker.js puts each in /py): site name -> this repo's file.
PORT_PY = {
    "builder.py": "web/builder.py",
    "texture_build.py": "tools/textures/texture_build.py",
    "texture_codecs.py": "tools/textures/texture_codecs.py",
    "rules.py": "tools/textures/rules.py",
    "strip_inline.py": "tools/textures/strip_inline.py",
    "readable_allowlist.json": "tools/textures/readable_allowlist.json",
    "fmod_bank.py": "tools/fmod/fmod_bank.py",
    "fmod_rules.py": "tools/fmod/fmod_rules.py",
    "skin_rules.py": "tools/spriteskin/skin_rules.py",
    "video_rules.py": "tools/video/video_rules.py",
    "rubinite_livearea.py": "tools/rubinite_livearea.py",
    "rubinite_trophies.py": "tools/rubinite_trophies.py",
}
# Radical's (the checkout locate finds): site name -> Radical's file.
RADICAL_PY = {
    "subst.py": "tools/texture-subst/subst.py",
    "livearea.py": "tools/web-builder/livearea.py",
    "trp.py": "tools/web-builder/trp.py",
}
RADICAL_JS = ("zip_stream.js", "worker_helpers.js", "base_crypto.js")
STORE_DIR = "store"  # web/base/store/<source name>: Steam's store images, checked against recovered/livearea.json
# The base's files made from the game, served encrypted (docs/web-builder.md, "Encrypted base"). The shader cache is
# one file (shader-cache.bin) or a folder (shader-cache/...).
ENCRYPTED = ("eboot.bin", "shader-cache.bin", "plan.json", "first-use.txt")
ENCRYPTED_DIRS = ("shader-cache/",)
WEB_FILES = ("index.html", "app.js", "worker.js", "style.css", "pyrun.js", "vpk.js")
# UnityPy's reader, pure Python (no UnityPyBoost), and what it imports that Pyodide doesn't ship.
PY_PACKAGES = ("UnityPy", "tpk_ar")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_version():
    r = subprocess.run(["git", "-C", str(REPO), "describe", "--tags", "--always", "--dirty"], capture_output=True,
                       text=True, check=False)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "dev"


class StoreImagesChanged(SystemExit):
    pass


def store_images(livearea_json, from_dir=None, cache_dir=None, opener=None, log=print):
    """{source name: bytes} of the LiveArea art's sources (recovered/livearea.json), each checked against its pin.

    From Steam's CDN (a fresh download each time, into cache_dir) or, with from_dir, from a folder holding each image
    under its source or remote name. A missing image or one that doesn't match its pin raises StoreImagesChanged, a
    SystemExit whose message says what to do."""
    cfg = rubinite_livearea.load_config(livearea_json)
    fix = ("Nothing was staged or deployed; the site already online is unchanged. Look at the new image, update its "
           "SHA-256 in recovered/livearea.json (and its crop there, if the art moved), check the LiveArea art "
           "(tools/rubinite_livearea.py) and stage again.")
    out = {}
    if from_dir is not None:
        folder = Path(from_dir)
        for name, (remote, pinned) in cfg["sources"].items():
            path = next((folder / n for n in (name, remote) if (folder / n).is_file()), None)
            if path is None:
                raise StoreImagesChanged(f"STORE IMAGE MISSING: {folder} has no {name} (Steam's {remote}). {fix}")
            data = path.read_bytes()
            got = sha256_bytes(data)
            if got != pinned:
                raise StoreImagesChanged(f"STORE IMAGE CHANGED: {path} has SHA-256 {got}, recovered/livearea.json pins "
                                         f"{pinned} for Steam's {remote}. {fix}")
            out[name] = data
        return out
    if cache_dir is None:
        raise ValueError("store_images needs cache_dir to download into")
    try:
        paths = rubinite_livearea.fetch_sources(cfg, cache_dir, force=True, log=log, opener=opener)
    except rubinite_livearea.StoreImageError as e:
        if e.changed:
            url, got = e.changed[0]
            raise StoreImagesChanged(f"STORE IMAGE CHANGED: Steam's {e.remote_name} ({url}) has SHA-256 {got}, "
                                     f"recovered/livearea.json pins {e.pinned}. {fix}") from None
        raise StoreImagesChanged(f"STORE IMAGE MISSING: no Steam CDN served {e.remote_name} for app {e.app_id} ("
                                 + "; ".join(f"{url}: {err}" for url, err in e.failed)
                                 + "). Nothing was staged or deployed; the site already online is unchanged. Try "
                                 "again later, or check the store page if Steam renamed the image.") from None
    for name, path in paths.items():
        out[name] = Path(path).read_bytes()
        if sha256_bytes(out[name]) != cfg["sources"][name][1]:  # fetch_sources checked it; a guard for the deploy
            raise StoreImagesChanged(f"STORE IMAGE CHANGED: {path} isn't the pinned {name}. {fix}")
    return out


def site_build(install, manifest=None):
    """The one Steam build the site supports: the newest the game pack pins (the last entry of game.builds). The
    install must be that build; returns its name."""
    mod = port_build()
    manifest = mod.load_manifest() if manifest is None else manifest
    newest = manifest["game"]["builds"][-1]
    only = dict(manifest, game=dict(manifest["game"], builds=[newest]))
    try:
        name, _ = mod.verify_build_pins(install, only)
    except ValueError as e:
        raise SystemExit(f"the site is staged from the newest build the game pack pins, {newest['name']}, and {install} "
                         f"isn't it (update Rubinite in Steam, or move the pack to the installed build first):\n{e}")
    return name


def port_build():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def texture_records(pack_dir, subst):
    """plan.json's texture records from the command-line pack: TEXTURE_FIELDS, one list per texture."""
    import lz4.block

    m = subst.read_manifest((pack_dir / "manifest.bin").read_bytes())
    containers = [(pack_dir / name).read_bytes() for name, _ in m.containers]
    out = []
    for r in m.textures:
        stored = containers[r.container][r.offset:r.offset + r.stored_size]
        texels = (lz4.block.decompress(stored, uncompressed_size=r.texel_bytes) if r.codec == subst.CODEC_LZ4
                  else stored)
        out.append([r.file, r.path_id, r.asset.name, subst.FORMAT_NAMES[r.fmt], r.width, r.height, r.mips,
                    sha256_bytes(texels), r.asset.source_sha256.hex(), r.asset.data_size,
                    r.asset.data_kind == subst.INLINE])
    return m, out


def make_plan(staged, game, pack_dir, build_name, subst, videos_without_stills):
    """plan.json: every file of the staged data folder, how the browser makes it, its size and SHA-256."""
    stage_data = _stage_data()
    staging = json.loads((pack_dir / "staging.json").read_text(encoding="utf-8"))
    if staging.get("build") != build_name:
        raise SystemExit(f"the texture pack is for {staging.get('build')!r}, the install is {build_name!r}")
    ac_meta = staging.get("atlas_compact")
    has_compact_meta = (
        bool(staging.get("compacted"))
        or (isinstance(ac_meta, dict) and (bool(ac_meta.get("textures_compacted")) or bool(ac_meta.get("written_serialized"))))
    )
    m, records = texture_records(pack_dir, subst)
    has_compact_stream = any(
        r.asset.data_kind == subst.STREAM and (r.asset.stream_path or "").lower().endswith(".compact.ress")
        for r in m.textures
    )
    if has_compact_meta or has_compact_stream:
        raise SystemExit(
            "the texture pack was built with atlas compaction, which the browser builder does not reproduce: "
            "rebuild the pack with tools/textures/build_pack.py --no-atlas-compact and re-stage --local"
        )
    cut = {s["name"].lower(): ("stripped", s) for s in staging["stripped"]}
    cut.update({s["name"].lower(): ("trimmed", s) for s in staging["trimmed"]})
    special = {stage_data.FMOD_EVENTS_NAME.lower(): "events", stage_data.SPRITE_SKINS_NAME.lower(): "skins",
               f"{stage_data.VIDEO_STILLS_NAME}/videos.tsv".lower(): "videos",
               stage_data.FIRST_USE_NAME.lower(): "first-use", subst.REQUIRED_NAME.lower(): "required"}
    data_dir = Path(game) / "Rubinite_Data"
    entries = []
    for p in sorted(Path(staged).rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(staged).as_posix()
        low = rel.lower()
        e = {"path": rel, "size": p.stat().st_size, "sha256": sha256_file(p)}
        if low in cut:
            how, s = cut[low]
            e.update(how=how, source_size=s["size"], source_sha256=s["sha256"])
            if (s["stripped_size"], s["stripped_sha256"]) != (e["size"], e["sha256"]):
                raise SystemExit(f"{rel}: the staged copy isn't the pack builder's cut copy")
        elif low.startswith(subst.DEFAULT_FOLDER + "/"):
            e["how"] = "pack"
        elif low in special:
            e["how"] = special[low]
            if e["how"] == "videos":
                e["without_stills"] = videos_without_stills
        elif low.startswith(stage_data.VIDEO_STILLS_NAME.lower() + "/") and low.endswith(".rvid"):
            e["how"] = "still"
        else:
            src = data_dir / rel
            if not src.is_file() or src.stat().st_size != e["size"] or sha256_file(src) != e["sha256"]:
                raise SystemExit(f"{rel}: staged, but neither the game's file nor one this site knows how to make")
            e["how"] = "game"
        entries.append(e)
    manifest_sha = sha256_file(pack_dir / "manifest.bin")
    if manifest_sha != staging["manifest_sha256"]:
        raise SystemExit("the texture pack's staging.json is from another pack")
    staged_manifest = next((e for e in entries if e["path"].lower() == f"{subst.DEFAULT_FOLDER}/manifest.bin"), None)
    if staged_manifest is None or staged_manifest["sha256"] != manifest_sha:
        raise SystemExit(f"{staged} doesn't hold the texture pack {pack_dir}")
    return {
        "format": PLAN_FORMAT,
        "build": build_name,
        "texture_pack": {"manifest_sha256": manifest_sha, "fields": TEXTURE_FIELDS, "records": records},
        "data": entries,
    }


def _stage_data():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_stage_data", REPO / "scripts" / "vita" / "stage_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def videos_table_without_stills(game, tmp):
    sys.path.insert(0, str(REPO / "tools" / "video"))
    import video_rules

    video_rules.export(Path(game), tmp, ffmpeg=False)
    data = (Path(tmp) / "videos.tsv").read_bytes()
    return {"size": len(data), "sha256": sha256_bytes(data)}


def python_bundle():
    """A zip of the pure-Python packages the worker needs and Pyodide doesn't ship (UnityPy without its native
    UnityPyBoost, tpk_ar), with their licences; and their versions."""
    import importlib
    import importlib.metadata as md

    buf = io.BytesIO()
    versions = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in PY_PACKAGES:
            mod = importlib.import_module(name)
            root = Path(mod.__file__).parent
            for f in sorted(root.rglob("*")):
                if f.is_dir() or "__pycache__" in f.parts or f.suffix in (".pyd", ".so", ".pyc", ".dll"):
                    continue
                info = zipfile.ZipInfo(f"{name}/{f.relative_to(root).as_posix()}", (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, f.read_bytes())
            dist = md.distribution(name)
            versions[name] = dist.version
            for lic in [p for p in (dist.files or []) if "LICENSE" in str(p).upper() or "COPYING" in str(p).upper()]:
                info = zipfile.ZipInfo(f"licenses/{name}/{Path(str(lic)).name}", (1980, 1, 1, 0, 0, 0))
                zf.writestr(info, Path(dist.locate_file(lic)).read_bytes())
    return buf.getvalue(), versions


def key_files(game_pack_path, build_name):
    """The base key's files: the pinned build's managed DLLs (game.managed_dir), the code dn2cpp compiles into the
    eboot, in sorted order."""
    gp = json.loads(Path(game_pack_path).read_text(encoding="utf-8"))
    build = next(b for b in gp["game"]["builds"] if b["name"] == build_name)
    managed = gp["game"]["managed_dir"].rstrip("/") + "/"
    files = sorted(rel for rel in build["files"] if rel.startswith(managed) and rel.lower().endswith(".dll"))
    if not any(rel.endswith("/Assembly-CSharp.dll") for rel in files):
        raise SystemExit(f"{game_pack_path}: build {build_name!r} pins no {managed}Assembly-CSharp.dll")
    return files


def encrypt_base(base, manifest, game, build_name, base_crypto):
    """Encrypts the base's ENCRYPTED files in place with the key `game`'s managed DLLs give (verified by
    verify_build_pins before), and checks the encrypted base decrypts to the same bytes."""
    files = key_files(REPO / "recovered" / "game-pack.json", build_name)
    master, check = base_crypto.derive_key_from_files(game, files)
    paths = [e["path"] for e in manifest["files"]
             if e["path"] in ENCRYPTED or e["path"].startswith(ENCRYPTED_DIRS)]
    for must in ("eboot.bin", "plan.json", "first-use.txt"):
        if must not in paths:
            raise SystemExit(f"the base has no {must} to encrypt")
    plain = {p: sha256_file(base / p) for p in paths}
    base_crypto.encrypt_base(base, manifest, paths, master, check, files)
    for p in paths:
        if (base / p).exists() or sha256_bytes(base_crypto.decrypt_base_file(base, manifest, p, master)) != plain[p]:
            raise SystemExit(f"base/{p}: the encrypted copy isn't right")
    return paths


def trophy_assets(out_dir, *, cache_dir=None, offline=False, log=print, opener=None):
    """Exports same-origin `trophies.json` and `trophy_icons.zip` for `web/base/`.

    Offline-tolerant: if Steam cannot be reached (or `offline=True`) and no cached Steam metadata exists,
    falls back cleanly to `trophies.lock` placeholder metadata and an empty `trophy_icons.zip`.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    meta_path = dst / "trophies.json"
    zip_path = dst / "trophy_icons.zip"
    cache = Path(cache_dir) if cache_dir is not None else rubinite_trophies.DEFAULT_CACHE_DIR
    rubinite_trophies.export_meta(
        meta_path,
        icons_zip_path=zip_path,
        cache_dir=cache,
        offline=offline,
        log=log,
        opener=opener,
    )
    return meta_path.read_bytes(), zip_path.read_bytes()


def stage_site(a):
    radical = locate.radical(needs=("pipeline", "vita_target", "texture_subst", "web_builder"), exe=False)
    sys.path.insert(0, str(radical / "tools" / "web-builder"))
    sys.path.insert(0, str(radical / "tools" / "texture-subst"))
    import base_crypto
    import export_base
    import subst

    game = Path(a.game) if a.game else locate.default_game()
    build_name = site_build(game)
    print(f"build identity: {build_name} ({game}), the newest the game pack pins", flush=True)
    vpk = Path(a.vpk)
    staged = Path(a.staged)
    if (staged / "Rubinite_Data").is_dir():
        staged = staged / "Rubinite_Data"
    pack_dir = Path(a.texture_pack)
    schemas = Path(a.schemas) if a.schemas else radical / "work" / "typetrees"
    out = export_base.strict_inside_work(a.out, REPO / "work", forbidden_roots=[vpk.parent, staged, pack_dir, schemas])
    version = git_version()
    env = dict(os.environ)
    p = locate.port(required=False)
    if p is not None:
        env["RUBINITE_PORT"] = str(p)

    stage_tmp = REPO / "work" / "web-stage-tmp"
    if stage_tmp.exists():
        shutil.rmtree(stage_tmp)
    # First, before the slow part and before anything is written to the site: a store image that changed stops here.
    art = store_images(REPO / "recovered" / "livearea.json", from_dir=a.store_images, cache_dir=stage_tmp / "store")
    print(f"store images: {len(art)} checked against recovered/livearea.json "
          f"({'from ' + str(a.store_images) if a.store_images else 'downloaded from Steam'})", flush=True)
    trophies_json, trophy_icons_zip = trophy_assets(
        stage_tmp / "trophies",
        cache_dir=a.trophies_cache,
        offline=a.offline_trophies,
    )
    tmp_videos = stage_tmp / "video"
    videos = videos_table_without_stills(game, tmp_videos)
    plan = make_plan(staged, game, pack_dir, build_name, subst, videos)
    bundle, versions = python_bundle()

    def populate(tmp):
        web = tmp / "web"
        web.mkdir(parents=True)
        for name in WEB_FILES:
            shutil.copy2(REPO / "web" / name, web / name)
        for name in RADICAL_JS:
            shutil.copy2(radical / "tools" / "web-builder" / name, web / name)
        py = web / "py"
        py.mkdir()
        listing = []
        for site, src in list(PORT_PY.items()) + [(k, None) for k in RADICAL_PY]:
            data = (REPO / src).read_bytes() if src else (radical / RADICAL_PY[site]).read_bytes()
            (py / site).write_bytes(data)
            listing.append({"path": site, "size": len(data), "sha256": sha256_bytes(data)})
        (py / "packages.zip").write_bytes(bundle)
        listing.append({"path": "packages.zip", "size": len(bundle), "sha256": sha256_bytes(bundle)})
        (py / "files.json").write_text(json.dumps({"files": listing, "packages": versions}, indent=1) + "\n",
                                       encoding="utf-8")

        base = web / "base"
        manifest = export_base.export_web_base(
            REPO / "recovered", vpk, build_name, schemas, SCHEMAS, base, radical_root=radical, version=version,
            require_current_radical=not a.allow_stale_radical, layout="app0", env=env)

        def record(rel, data):
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_bytes(data)
            manifest["files"].append({"path": rel, "size": len(data), "sha256": sha256_bytes(data)})

        record("plan.json", (json.dumps(plan, separators=(",", ":")) + "\n").encode("utf-8"))
        record("first-use.txt", (REPO / "recovered" / "first-use.txt").read_bytes())
        record("livearea.json", (REPO / "recovered" / "livearea.json").read_bytes())
        record("game-pack.json", (REPO / "recovered" / "game-pack.json").read_bytes())
        record("trophies.json", trophies_json)
        record("trophy_icons.zip", trophy_icons_zip)
        for name, data in sorted(art.items()):
            record(f"{STORE_DIR}/{name}", data)
        manifest["web"] = {"version": version, "python": versions, "stale_radical": bool(a.allow_stale_radical)}
        encrypted = encrypt_base(base, manifest, game, build_name, base_crypto)
        print(f"encrypted {len(encrypted)} base files ({', '.join(encrypted)}) with the key of "
              f"{len(manifest['encryption']['key_files'])} managed DLLs", flush=True)
        (base / "base-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        (tmp / "index.html").write_text('<!doctype html><meta http-equiv="refresh" content="0; url=web/">\n',
                                        encoding="utf-8")
        (tmp / ".nojekyll").write_text("", encoding="utf-8")
        return manifest

    manifest = export_base.stage_into_temp_and_swap(out, populate)
    shutil.rmtree(REPO / "work" / "web-stage-tmp", ignore_errors=True)
    files = [f for f in out.rglob("*") if f.is_file()]
    hows = {}
    for e in plan["data"]:
        hows.setdefault(e["how"], [0, 0])
        hows[e["how"]][0] += 1
        hows[e["how"]][1] += e["size"]
    print(f"plan: {len(plan['data'])} data files, {sum(e['size'] for e in plan['data']) / 2**20:.1f} MiB: "
          + ", ".join(f"{k} {n} ({b / 2**20:.1f} MiB)" for k, (n, b) in sorted(hows.items()))
          + f"; {len(plan['texture_pack']['records'])} textures", flush=True)
    print(f"staged {len(files)} files ({sum(f.stat().st_size for f in files) / 2**20:.1f} MiB) into {out} "
          f"(title {manifest['title_id']}, backend {manifest.get('aot_backend')}, version {version}"
          + (", STALE Radical sources: a test site" if a.allow_stale_radical else "") + ")", flush=True)
    return out


def serve(site, port_num):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port_num), functools.partial(Handler, directory=str(site)))
    print(f"serving {site} at http://127.0.0.1:{port_num}/web/ (Ctrl+C stops)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vpk", default=str(locate.WORK / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"))
    ap.add_argument("--staged", required=True, help="the folder stage_data.py --local wrote (holding Rubinite_Data)")
    ap.add_argument("--texture-pack", default=str(locate.WORK / "textures" / "pack"))
    ap.add_argument("--schemas", help="Radical's type-tree schemas (default <radical>/work/typetrees)")
    ap.add_argument("--game", help="the Rubinite install (default: the Steam one)")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--allow-stale-radical", action="store_true",
                    help="export a VPK built from other Radical sources (a test site only)")
    ap.add_argument("--store-images", metavar="FOLDER",
                    help="Steam's store images from this folder (by source or remote name) instead of Steam's CDN; "
                         "checked against recovered/livearea.json all the same")
    ap.add_argument("--trophies-cache", metavar="FOLDER",
                    help="Steam achievement cache directory for trophies.json / trophy_icons.zip (default work/trophies/cache)")
    ap.add_argument("--offline-trophies", action="store_true",
                    help="stage trophies without contacting Steam (reuses cache if present, else placeholders)")
    ap.add_argument("--serve", type=int, metavar="PORT")
    a = ap.parse_args(argv)
    site = stage_site(a)
    if a.serve:
        serve(site, a.serve)
    return 0


if __name__ == "__main__":
    sys.exit(main())
