"""Copies the user's own Rubinite data and the type-tree schema it needs to the Vita host's emulated ux0, for Rubinite's Vita
build (RUBI00001, Radical's tools/recovered/vita_emu.sh).

Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) scripts/vita/stage_data.py: the same build identity check, the
same versioned publish and the same verification on the Vita host, and the same staging to a PS Vita console (--console),
without T2D's texture pack format.

    python -I scripts/vita/stage_data.py [--game "<Rubinite folder>"] [--schemas <radical>/work/typetrees]
                                         [--fmod-events <events.json>] [--texture-pack <dir> | --full]
                                         [--scene-cuts <dir> | --no-scene-cuts]
                                         [--console <host> [--probe]] [--dry-run] [--force] [--keep N]

First the build identity check (recovered/build.py verify_build_pins, this repo's game pack): every file the pack pins
must match a build it lists, by SHA-256. If it fails, nothing is read or sent. Then:
- Rubinite_Data without Managed and Plugins (the Vita build runs the dn2cpp code in its eboot and FMOD through the
  port's managed shim) goes where the game pack's vita.data says, ux0:radical-data/rubinite/Data
  (<root>/data/Vita3K/ux0/radical-data/rubinite/Data on the Vita host). The port's FMOD events table goes with it as
  StreamingAssets/FmodData/events.json, where the shim looks on the Vita. This tool makes it from the verified install's
  banks (recovered/build.py's export_fmod_events, into work/fmod/events.json), independently of the scene export.
  --fmod-events sends a given table instead. Without banks or the given file it stops: the shim would have no events.
- The 6000.3.23f1 schema (the game's; its built-in resources' 6000.3.19f1 has none and the engine uses 6000.3.23f1)
  goes to ux0:radical-data/rubinite/typetrees, beside the data: Radical's Vita host takes a typetrees folder beside
  the data folder over the shared ux0:radical-data/typetrees, which T2D's stager publishes with its own schemas only.

The data is slim by default: the texture substitution pack tools/textures/build_pack.py made (--texture-pack, default
work/textures/pack; Radical's docs/texture-subst.md) goes in as Data/radical-textures/, where Radical's Vita host
opens it, and the game's bytes it stands in for stay out:
- the stream files only listed textures read, which Radical never opens (staging.json "streams"), and those only
  VideoClips read ("video": Radical plays no video; this port's VideoPlayer shows stills);
- the inline image data of listed textures (the readable ones tools/textures/readable_allowlist.json approves): the
  serialized files that hold any go as the builder's copies with it cut out ("stripped",
  tools/textures/strip_inline.py), each checked against the SHA-256 the builder recorded for it;
- the video at the end of a stream file something else reads too: resources.resource goes as the builder's copy cut
  after its last AudioClip ("trimmed"), checked the same way.
Data/radical-textures.required names the pack's manifest, so Radical runs that data only with that very pack (and
only then takes an inline texture of 0 bytes as the one the pack was made from).
Slim data also leaves out the FMOD banks no clip of the events table it sends plays from (a clip's bankFile, else its
bank and ".bank", as FmodRuntime opens it: Queen&King.bank and Master.strings.bank): the port's FMOD shim opens a
bank file only to read a clip's subsound from it (Radical.Audio.CreateFsb5Clip), and answers loadBankFile by name from
the table.
Checked first: the pack (every stored range's SHA-256, the manifest's against staging.json, the build the identity
check found), and every file right in Rubinite_Data against the size and SHA-256 the pack's builder recorded
("files"): the lists of what to leave out hold only for those files, so another file, a missing one or a changed one
stops the copy. Names compare without letter case, as Radical opens them. --full omits the texture pack.
Both modes require the verified scene cuts from recovered/build.py unless --no-scene-cuts is explicit.
--local <folder> writes the same files into <folder>/Rubinite_Data instead of sending them (a new folder under this
repo's work/), for a PC run of exactly what the Vita gets.

Every file is resolved and must be a regular file inside the data folder: a link or junction out of it stops the copy.
--dry-run checks and lists, and sends nothing.

How it publishes, as Radical's tools/texture-pack/stage.sh does for the probes' pack: each folder is a version folder,
<dest>.v-<digest>, never changed once there. A new version is unpacked (tar, gzip -1 in transit: the .resS files are
mostly zeros) into a temporary folder of its own and checked file by file against the manifest sent with it (every
name, size and SHA-256, and no other file). Then one command on the Vita host, run under `flock` on the port's staging lock
(<root>/radical/locks/stage-rubinite.lock), so the lock lives exactly as long as the publish:
- puts each verified folder in place under its version name. A version folder of that digest already there is checked
  against its manifest first (on --force; otherwise its record is trusted) and kept if it passes. One that fails is
  never moved away: the fresh copy goes in under a new name (<dest>.v-<digest>.r<random>), and the bad one is removed
  after the switch, when no run holds it;
- writes the stage request, ux0:radical-data/rubinite/stage.request, in one rename: `data <Data version folder>` and
  `schemas <typetrees version folder>`. It is the single commit point of both: a reader resolves it once;
- points the Data and typetrees links at the same folders (a convenience for tools that read through them);
- removes old versions but the newest --keep of each (2: the one requested and the one before it), and never one a
  run holds (a shared flock on <version>.hold; a removal needs an exclusive, non-blocking one).
A destination whose verified version is already on the Vita host is not sent again; --force sends it anyway. The publish
step runs every time, so the request always names both.

Versions a run uses: a run reads one version from start to end. scripts/vita/run.py gives Radical's vita_emu.sh the
request and the lock (--stage-request, --stage-lock). vita_emu.sh reads the request once under the lock, holds each
folder it names for the run (in its remote session and inside the emulator's container), and names them to the game
in RADICAL_DATA and RADICAL_SCHEMAS. A publish while it runs neither changes its data nor deletes it, and the holds
can't drop while the emulator runs.

On a PS Vita console (--console HOST, the console's address, with no default): the same two destinations, as console
paths (ux0:radical-data/rubinite/Data and .../typetrees), sent over vitacompanion's FTP with Radical's console tools
(tools/vita-console: device.py and its console agent), as t2d-radical's stager does:
- The host and its lock: Radical's device.py drives only the consoles it lists, each bound to its own lock file. Each
  destination is staged by this script again inside that console's lock (Radical's `lock.py run vita-device`, started
  with device.wrapper_env(host)), so the lock is held one destination at a time. Inside, device.py checks the lock
  receipt before every connection.
- Free space: before anything is sent, the console agent says how much of ux0: is free; the upload, a cluster per
  file and 256 MiB spare must fit, or nothing is sent.
- Verified on the console: the copy goes into <dest>.v-<digest>.tmp-console (the stager's marker first), then the
  agent hashes every file there, and the hashes must match the manifest sent with it. Files that differ are sent once
  more; a second failure removes the copy.
- Published by renaming, since a console has no links (Radical's device.publish): no app may run, the intent is
  journalled on the console, the folder in place goes aside as <dest>.v-<its digest> and the new one takes its name.
  Then all but the newest --keep versions this stager wrote go. A run reads Data and typetrees by those names (the
  VPK's radical-game.txt and the typetrees folder beside the data), so a console has no stage request.
- An interrupted upload resumes: the .tmp-console folder stays, and files already there at the right size aren't sent
  again (every file is hashed on the console anyway).
- Staging again: a destination whose record already names this version is checked before it counts as staged: every
  file's size from the FTP listing, and the agent's hashes of radical-textures/ (the pack's manifest and textures.bin)
  plus the radical-textures.required marker read over FTP (for the schemas, every file). One that doesn't check out is
  staged again.
- The console's paths come from the game pack's vita.data alone: console staging needs no Vita host in the local
  config.
--console --dry-run checks and lists locally; with --probe it also reads, inside the console's lock and over FTP
only, what is staged (each file's size) and lists it. It writes nothing on the console: it doesn't ask the console
agent (whose request is a file it writes) for the free space or the hashes, nor install it.

Where it writes: only inside radical-data/rubinite/ on the Vita host or on the console. Nothing goes into a repository; the
game folder is only read.
"""

import argparse
import ftplib
import functools
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import importlib.util  # noqa: E402
import locate  # noqa: E402

RADICAL = locate.radical_tools("recovered", "texture-subst", exe=False, needs=("pipeline", "vita_target", "texture_subst"))
import pack as packs  # noqa: E402  (Radical's tools/recovered/pack.py)
import subst  # noqa: E402  (Radical's tools/texture-subst/subst.py)
import vita  # noqa: E402  (Radical's tools/recovered/vita.py: remote_base, the Vita host's builds and locks)

# This repo's recovered/build.py (the build identity check), under a name of its own: Radical's build.py is "build".
_spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
port_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(port_build)

TEXTURE_PACK = REPO / "work" / "textures" / "pack"
SCENE_CUTS = REPO / "work" / "scene-cuts"
TEXTURES_DIR = subst.DEFAULT_FOLDER  # Data/radical-textures/manifest.bin: the folder Radical's host opens by default
# The Vita host (an ssh destination) and its emulated ux0: (<root>/data/Vita3K/ux0) come from Radical's local config
# (its tools/local_config.py and docs/local-config.md), read when first needed, so --help and --local need neither.
# HOST, UX0, DEST, PORT_DEST and REQUEST stay readable as module attributes (__getattr__).
_local_config = None


def local_config():
    """Radical's tools/local_config.py."""
    global _local_config
    if _local_config is None:
        spec = importlib.util.spec_from_file_location("radical_local_config", RADICAL / "tools" / "local_config.py")
        _local_config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_local_config)
    return _local_config


def vita_host():
    """The Vita host's ssh destination (RADICAL_VITA_HOST, else the local config's vita_host.ssh); exits when unset."""
    lc = local_config()
    try:
        return lc.vita_ssh()
    except lc.Missing as e:
        sys.exit(f"stage_data.py: {e}")


def ux0():
    """The emulated ux0: on the Vita host: <root>/data/Vita3K/ux0 (RADICAL_VITA_ROOT, else vita_host.root)."""
    lc = local_config()
    try:
        return f"{lc.vita_root()}/data/Vita3K/ux0"
    except lc.Missing as e:
        sys.exit(f"stage_data.py: {e}")


def dest():
    return f"{ux0()}/radical-data"


def port_dest():
    return f"{dest()}/rubinite"  # this port's staging subtree


def request():
    return f"{port_dest()}/stage.request"  # the single commit point of the Data and typetrees versions


def __getattr__(name):
    lazy = {"HOST": vita_host, "UX0": ux0, "DEST": dest, "PORT_DEST": port_dest, "REQUEST": request}
    if name in lazy:
        return lazy[name]()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


RECORD = ".radical-stage"
MANIFEST = ".radical-stage.json"
SCHEMAS = ("6000.3.23f1",)
LEFT_OUT = ("Managed", "Plugins")
FMOD_EVENTS_NAME = "StreamingAssets/FmodData/events.json"
SPRITE_SKINS_NAME = "StreamingAssets/RubSpriteSkin/skins.tsv"  # the SpriteSkin stand-in's skins (compat/spriteskin)
FIRST_USE_NAME = "radical-first-use.txt"  # Radical's first-use list (its docs/first-use.md; tools/first_use_list.py)
VIDEO_STILLS_NAME = "StreamingAssets/RubVideo"  # the VideoPlayer stand-in's table and stills (compat/RubVideo.cs)
KEEP = 2
LOCK_NAME = "stage-rubinite"  # the port's staging lock, <root>/radical/locks/<LOCK_NAME>.lock (vita_emu.sh --stage-lock)

# Run on the Vita host: python3 -c VERIFY <folder>. The folder must hold exactly the files its manifest lists, each with the
# listed size and SHA-256; then the version record is written. Exit 0 or 1.
VERIFY_FN = r"""
import hashlib, json, os, sys
def verify(d):
    try:
        m = json.load(open(os.path.join(d, ".radical-stage.json")))
    except (OSError, ValueError):
        return "no readable manifest"
    # A manifest of any other shape ({} or a file entry without its fields) is damage too, never an error that stops
    # the publish: the version fails its check and is replaced.
    files = m.get("files") if isinstance(m, dict) else None
    if (not isinstance(files, list) or not isinstance(m.get("digest"), str) or not m["digest"] or
            not all(isinstance(f, dict) and isinstance(f.get("name"), str) and type(f.get("size")) is int and
                    isinstance(f.get("sha256"), str) for f in files)):
        return "a malformed manifest"
    want = {f["name"]: f for f in files}
    have = set()
    for root, dirs, files in os.walk(d):
        for n in files:
            rel = os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/")
            if rel not in (".radical-stage.json", ".radical-stage"):  # the manifest and a previous check's record
                have.add(rel)
    bad = sorted(have ^ set(want))
    for name, f in want.items():
        p = os.path.join(d, name)
        if name in have and (os.path.islink(p) or os.path.getsize(p) != f["size"]):
            bad.append(name)
        elif name in have:
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != f["sha256"]:
                bad.append(name)
    if bad:
        return "staged copy differs from its manifest: " + ", ".join(bad[:10])
    with open(os.path.join(d, ".radical-stage"), "w") as fh:
        fh.write(m["digest"] + "\n")
    return None
"""
# Run on the Vita host: python3 -c VERIFY <folder>. The folder must hold exactly the files its manifest lists, each with the
# listed size and SHA-256; then the version record is written. Exit 0 or 1.
VERIFY = VERIFY_FN + r"""
why = verify(sys.argv[1])
if why:
    print(why)
    sys.exit(1)
"""

# Run on the Vita host under the port's staging lock (flock ... python3 -c PUBLISH <json>): puts the verified folders in place,
# writes the stage request in one rename, points the links, prunes. Its output is printed at the end, and a hang-up
# doesn't stop it, so a dropped ssh session can't leave a publish half done while the lock goes.
PUBLISH = VERIFY_FN + r"""
import fcntl, re, secrets, shutil, signal
signal.signal(signal.SIGHUP, signal.SIG_IGN)
signal.signal(signal.SIGPIPE, signal.SIG_IGN)
a = json.loads(sys.argv[1])
out = []

def say(line):
    out.append(line)

def record(d):
    try:
        return open(os.path.join(d, ".radical-stage")).read().strip()
    except OSError:
        return ""

def remove_free(path):
    # An exclusive, non-blocking flock on <path>.hold: a run holds the version while it has a shared one.
    fd = os.open(path + ".hold", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            say("kept " + os.path.basename(path) + ": a run holds it")
            return
        shutil.rmtree(path)
        os.unlink(path + ".hold")
        say("removed " + os.path.basename(path))
    finally:
        os.close(fd)

def requested():
    names = {}
    try:
        for line in open(a["request"]):
            k, _, v = line.strip().partition(" ")
            if k in ("data", "schemas") and v.startswith(a["ux0"] + "/"):
                names[k] = os.path.basename(v)
    except OSError:
        pass
    return names

def finish(code):
    try:
        print("\n".join(out), flush=True)
    except OSError:
        pass
    sys.exit(code)

current = requested()
chosen = {}
for e in a["entries"]:
    dest, digest, tmp, key = e["dest"], e["digest"], e["tmp"], e["key"]
    parent, base = os.path.dirname(dest), os.path.basename(dest)
    pat = re.compile(re.escape(base) + r"\.v-" + digest[:16] + r"(\.r[0-9a-f]{12})?$")
    cands = sorted(n for n in os.listdir(parent) if pat.match(n) and os.path.isdir(os.path.join(parent, n))
                   and not os.path.islink(os.path.join(parent, n)))
    if current.get(key) in cands:
        cands.remove(current[key])
        cands.insert(0, current[key])
    if tmp:
        for c in cands:
            why = verify(os.path.join(parent, c))
            if why is None:
                chosen[key] = c
                break
            say(c + " on the Vita host does not match its manifest (" + why + ")")
            # Never trusted again: no record, so no later publish names it, and pruning takes it first.
            try:
                os.unlink(os.path.join(parent, c, ".radical-stage"))
            except OSError:
                pass
        if key in chosen:
            shutil.rmtree(tmp)
            say("verified the existing " + chosen[key])
        else:
            name = base + ".v-" + digest[:16]
            if os.path.lexists(os.path.join(parent, name)):
                name += ".r" + secrets.token_hex(6)
            os.rename(tmp, os.path.join(parent, name))
            chosen[key] = name
            say("installed " + name)
    else:
        for c in cands:
            if record(os.path.join(parent, c)) == digest:
                chosen[key] = c
                break
        if key not in chosen:
            say("no verified " + base + ".v-" + digest[:16] + " on the Vita host; send it again (--force)")
            finish(3)

# The commit point: one rename of a request naming every version.
req = a["request"]
tmp_req = req + ".tmp-" + str(os.getpid())
with open(tmp_req, "w") as fh:
    fh.write("# scripts/vita/stage_data.py (rubinite-radical): the staged versions, read once by a run\n")
    for e in a["entries"]:
        fh.write(e["key"] + " " + a["ux0"] + "/" + os.path.relpath(os.path.join(os.path.dirname(e["dest"]),
                                                                             chosen[e["key"]]), a["root"]) + "\n")
    fh.flush()
    os.fsync(fh.fileno())
os.rename(tmp_req, req)
dfd = os.open(os.path.dirname(req), os.O_RDONLY)
os.fsync(dfd)
os.close(dfd)
say("requested " + ", ".join(e["key"] + " " + chosen[e["key"]] for e in a["entries"]))

# The links, a convenience: each names the requested folder.
for e in a["entries"]:
    dest = e["dest"]
    new = dest + ".link-new"
    if os.path.lexists(new):
        os.unlink(new)
    os.symlink(chosen[e["key"]], new)
    if os.path.isdir(dest) and not os.path.islink(dest):
        os.rename(dest, dest + ".v-old-" + str(os.getpid()))
    os.rename(new, dest)

# Old versions: the newest `keep` verified ones of each stay (the requested one among them); unverified ones (a failed
# check, a legacy folder) go first. None goes while a run holds it.
for e in a["entries"]:
    dest, key = e["dest"], e["key"]
    parent, base = os.path.dirname(dest), os.path.basename(dest)
    vers = [n for n in os.listdir(parent) if n.startswith(base + ".v-") and not n.endswith(".hold")
            and ".tmp-" not in n and os.path.isdir(os.path.join(parent, n)) and not os.path.islink(os.path.join(parent, n))]
    vers.sort(key=lambda n: os.path.getmtime(os.path.join(parent, n)), reverse=True)
    others = [n for n in vers if n != chosen[key]]
    unverified = [n for n in others if not record(os.path.join(parent, n))]
    verified = [n for n in others if n not in unverified]
    for n in unverified + verified[a["keep"] - 1:]:
        remove_free(os.path.join(parent, n))
finish(0)
"""


def is_under(p, root):
    try:
        Path(p).relative_to(root)
        return True
    except ValueError:
        return False


def data_files(root, data):
    """The data folder's files, but LEFT_OUT, each resolved inside it: [(resolved file, name in the archive)]."""
    data = data.resolve(strict=True)
    if not is_under(data, root):
        sys.exit(f"{data} is outside the install {root}")
    out = []
    for dirpath, dirnames, filenames in os.walk(data):
        d = Path(dirpath)
        if d == data:
            dirnames[:] = [n for n in dirnames if n not in LEFT_OUT]
        dirnames.sort()
        for n in dirnames:
            r = (d / n).resolve()
            if not is_under(r, data):
                sys.exit(f"{d / n} resolves to {r}, outside {data}")
        for n in sorted(filenames):
            f = d / n
            r = f.resolve(strict=True)
            if not is_under(r, data) or not stat.S_ISREG(os.stat(r).st_mode):
                sys.exit(f"{f} resolves to {r}: not a regular file inside {data}")
            out.append((r, (d / n).relative_to(data).as_posix()))
    return out


def file_sha256(f):
    h = hashlib.sha256()
    with open(f, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def slim(files, pack_dir, build_name):
    """`files` ([(file, name in the data)]) with the pack in and what it stands in for out (the docstring above):
    (files, {"before", "after", "left_out", "stripped", "pack", "textures"}). Stops if the pack isn't sound or isn't
    for this build, the data's files aren't the ones its builder recorded, or a cut copy isn't the one it wrote."""
    pack_dir = Path(pack_dir)
    try:
        staging = json.loads((pack_dir / "staging.json").read_text(encoding="utf-8"))
        m, digests = subst.verify_pack(pack_dir / "manifest.bin")
        required = (pack_dir / subst.REQUIRED_NAME).read_text(encoding="ascii").strip()
    except (OSError, ValueError, subst.SubstError) as e:
        sys.exit(f"the texture pack in {pack_dir} isn't usable ({e}): run tools/textures/build_pack.py, or stage --full")
    if m.build != build_name or staging.get("build") != build_name:
        sys.exit(f"the texture pack is for {m.build!r}, the install is {build_name!r}: build the pack again")
    if staging.get("manifest_sha256") != digests["manifest.bin"] or required != digests["manifest.bin"]:
        sys.exit("the texture pack's staging.json or required marker is from another pack: build the pack again")
    # Every file right in the data folder, as the builder recorded it: what to leave out was worked out from them.
    recorded = staging["files"]
    top = {name.lower(): f for f, name in files if "/" not in name}
    other = sorted(set(top) ^ set(recorded))
    if other:
        sys.exit(f"the data's files aren't the ones the texture pack was built from ({', '.join(other[:5])}): "
                 "build the pack again")
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:
        digests_now = dict(zip(top, pool.map(file_sha256, top.values())))
    changed = sorted(k for k, f in top.items()
                     if f.stat().st_size != recorded[k]["size"] or digests_now[k] != recorded[k]["sha256"])
    if changed:
        sys.exit(f"{', '.join(changed[:5])} changed since the texture pack was built: build the pack again")
    leave = {k.lower() for k in staging["streams"]} | {k.lower() for k in staging["video"]}
    replacements = {}
    for folder, entries, size_key, sha_key in (
        ("stripped", staging["stripped"], "stripped_size", "stripped_sha256"),
        ("trimmed", staging["trimmed"], "stripped_size", "stripped_sha256"),
        ("compacted", staging.get("compacted", ()), "compacted_size", "compacted_sha256"),
    ):
        for s in entries:
            name = s.get("name")
            if (not isinstance(name, str) or not name or name in (".", "..")
                    or "/" in name or "\\" in name or ":" in name):
                sys.exit(f"staging.json {folder} has an invalid file name: {name!r}")
            key = name.lower()
            if key in replacements:
                sys.exit(f"{name}: listed more than once in staging.json: build the pack again")
            if key in leave:
                sys.exit(f"{name}: listed in both {folder} and streams/video in staging.json: build the pack again")
            replacements[key] = (folder, s, size_key, sha_key)
    # Every file rewritten by atlas-compact (any file referenced by a `.compact.resS` texture in manifest.bin, and
    # every file recorded in staging.json["atlas_compact"]["written_serialized"], including sprite-only files) must
    # be replaced from `stripped` or `compacted`, never silently staged as the original uncompacted file.
    covered_compacted = {k for k, (folder, _, _, _) in replacements.items() if folder in ("stripped", "compacted")}
    manifest_compacted = {
        r.file.lower() for r in m.textures
        if r.asset.data_kind == subst.STREAM and (r.asset.stream_path or "").lower().endswith(".compact.ress")
    }
    compacted_entries = {k for k, (folder, _, _, _) in replacements.items() if folder == "compacted"}
    known_compacted = manifest_compacted | compacted_entries
    required_compacted = set(known_compacted)
    ac_meta = staging.get("atlas_compact")
    has_active_compaction = bool(known_compacted)
    if has_active_compaction and ac_meta is None:
        sys.exit("staging.json is missing atlas_compact metadata for a compacted pack: build the pack again")
    if ac_meta is not None:
        if not isinstance(ac_meta, dict):
            sys.exit("staging.json atlas_compact metadata is malformed: build the pack again")
        written_ser = ac_meta.get("written_serialized")
        need_nonempty = has_active_compaction or bool(ac_meta.get("textures_compacted"))
        if written_ser is None:
            if need_nonempty:
                sys.exit("staging.json atlas_compact is missing written_serialized: build the pack again")
            written_ser = []
        elif not isinstance(written_ser, list):
            sys.exit("staging.json atlas_compact.written_serialized is malformed: build the pack again")
        elif need_nonempty and not written_ser:
            sys.exit("staging.json atlas_compact.written_serialized is empty for a compacted pack: build the pack again")
        written_ser_set = set()
        for name in written_ser:
            if (not isinstance(name, str) or not name or name in (".", "..")
                    or "/" in name or "\\" in name or ":" in name):
                sys.exit(f"staging.json atlas_compact.written_serialized has an invalid file name: {name!r}")
            written_ser_set.add(name.lower())
        omitted_in_meta = sorted(known_compacted - written_ser_set)
        if omitted_in_meta:
            sys.exit(f"staging.json atlas_compact.written_serialized omits compacted file(s) "
                     f"({', '.join(omitted_in_meta[:5])}): build the pack again")
        required_compacted |= written_ser_set
    missing_compacted = sorted(required_compacted - covered_compacted)
    if missing_compacted:
        sys.exit(f"atlas-compacted file(s) missing from stripped/compacted replacements "
                 f"({', '.join(missing_compacted[:5])}): build the pack again")
    out, cut, compacted_count = [], 0, 0
    for f, name in files:
        key = name.lower()
        if "/" not in name and key in leave:
            continue
        folder, s, size_key, sha_key = replacements.pop(key, (None, None, None, None)) if "/" not in name else (None, None, None, None)
        if s is None:
            out.append((f, name))
            continue
        # The game's file was checked against "files" above; the replacement copy must be the builder's.
        if s["size"] != recorded[key]["size"] or s["sha256"] != recorded[key]["sha256"]:
            sys.exit(f"{name}: the builder cut another file than the one it recorded: build the pack again")
        folder_root = (pack_dir / folder).resolve()
        copy = pack_dir / folder / s["name"]
        try:
            copy_res = copy.resolve(strict=True)
        except OSError:
            copy_res = None
        if (copy_res is None or not is_under(copy_res, folder_root) or not copy_res.is_file()
                or copy_res.stat().st_size != s[size_key] or file_sha256(copy_res) != s[sha_key]):
            sys.exit(f"{copy} isn't the copy the texture pack's builder cut: build the pack again")
        if folder == "compacted":
            compacted_count += 1
        else:
            cut += s["size"] - s[size_key]
        out.append((copy_res, name))
    if replacements:
        sys.exit(f"the data has none of {sorted(replacements)[:3]}, which the texture pack's builder cut")
    missing_leave = sorted(k for k in leave if k not in top)
    if missing_leave:
        sys.exit(f"the data has none of {missing_leave[:3]}, which staging.json leaves out: build the pack again")
    left_out = sum(top[k].stat().st_size for k in leave)
    if any(n.lower().startswith(TEXTURES_DIR + "/") or n.lower() == subst.REQUIRED_NAME for _, n in files):
        sys.exit(f"the game's data already has a {TEXTURES_DIR} folder or {subst.REQUIRED_NAME}")
    pack = [((pack_dir / n).resolve(strict=True), f"{TEXTURES_DIR}/{n}") for n, _ in m.containers]
    pack.append(((pack_dir / "manifest.bin").resolve(strict=True), f"{TEXTURES_DIR}/manifest.bin"))
    pack.append(((pack_dir / subst.REQUIRED_NAME).resolve(strict=True), subst.REQUIRED_NAME))
    out += pack
    size = lambda lst: sum(f.stat().st_size for f, _ in lst)  # noqa: E731
    return out, {"before": size(files), "after": size(out), "left_out": left_out, "stripped": cut,
                 "compacted": compacted_count, "pack": size(pack), "textures": len(m.textures)}


def scene_cuts(files, cuts_dir, game):
    """`files` with each level file tools/scene_cuts/cuts.py cut replaced by its cut copy (Radical's
    docs/scene-cuts.md): (files, {"files", "objects", "cut", "saved"}). Every input of the proof (Radical's tool, the
    rules, the IL scan, the game's serialized files, the built assemblies) must be the one the manifest records, the
    game's file the one the cut was made from, and the copy the one it wrote; otherwise it stops. Only the files the
    manifest lists are used."""
    sys.path.insert(0, str(REPO / "tools" / "scene_cuts"))
    import cuts  # noqa: E402

    manifest = Path(cuts_dir) / "scene-cuts.json"
    if not manifest.is_file():
        sys.exit(f"missing {manifest}: run tools/scene_cuts/cuts.py after repair, or explicitly pass "
                 "--no-scene-cuts for uncut development data")
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    try:
        sc = cuts.tool()
        stale = sc.stale_inputs(doc, cuts.proof_inputs(game, sc, Path(cuts_dir) / "walkers.tsv"))
    except (cuts.Unavailable, RuntimeError, OSError) as e:
        sys.exit(f"can't check the scene cuts' proof inputs ({e}): run tools/scene_cuts/cuts.py again, or pass "
                 "--no-scene-cuts")
    if stale:
        sys.exit(f"the scene cuts were proven from other inputs than these ({', '.join(stale[:5])}"
                 f"{', ...' if len(stale) > 5 else ''}): run tools/scene_cuts/cuts.py again")
    cuts = {e["name"].lower(): e for e in doc["files"]}
    # A partial export can have identical proof inputs. The whole PlagueRootLevel can exhaust the Vita heap on retry.
    plague_root = cuts.get("level23")
    if not plague_root or plague_root["cut_size"] >= plague_root["size"]:
        sys.exit(f"{manifest} lacks the required level23 cut: run tools/scene_cuts/cuts.py --force")
    out, saved = [], 0
    for f, name in files:
        e = cuts.pop(name.lower(), None) if "/" not in name else None
        if e is None:
            out.append((f, name))
            continue
        if f.stat().st_size != e["size"] or file_sha256(f) != e["sha256"]:
            sys.exit(f"{name} isn't the file the scene cuts were made from: run tools/scene_cuts/cuts.py again")
        copy = Path(cuts_dir) / "files" / e["name"]
        if not copy.is_file() or copy.stat().st_size != e["cut_size"] or file_sha256(copy) != e["cut_sha256"]:
            sys.exit(f"{copy} isn't the copy tools/scene_cuts/cuts.py wrote: run it again")
        saved += e["size"] - e["cut_size"]
        out.append((copy.resolve(strict=True), name))
    if cuts:
        sys.exit(f"the data has none of {sorted(cuts)[:3]}, which the scene cuts name")
    return out, {"files": len(doc["files"]), "objects": sum(e["objects"] for e in doc["files"]),
                 "cut": sum(e["cut"] for e in doc["files"]), "saved": saved}


def write_local(files, folder):
    """Copies `files` into folder/Rubinite_Data: a new folder inside this repo's work/."""
    folder = Path(folder).resolve()
    if not is_under(folder, (REPO / "work").resolve()) or folder.exists():
        sys.exit(f"--local takes a new folder under {REPO / 'work'}: {folder}")
    import shutil

    for f, name in files:
        dst = folder / "Rubinite_Data" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dst)
    print(f"wrote {len(files)} files to {folder / 'Rubinite_Data'}")


def manifest(files):
    """{"digest", "files": [{"name", "size", "sha256"}]}: each file in order, and a digest of the whole list."""
    entries = [{"name": name, "size": f.stat().st_size, "sha256": file_sha256(f)} for f, name in files]
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['name']}\0{e['size']}\0{e['sha256']}\n".encode("utf-8"))
    return {"digest": h.hexdigest(), "files": entries}


def checked_dest(remote):
    """A destination on the Vita host: normalized, made of plain names, and inside PORT_DEST."""
    norm = posixpath.normpath(remote)
    if norm != remote or not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote) or ".." in remote.split("/"):
        sys.exit(f"refusing to stage to {remote!r}: not a plain path")
    if not remote.startswith(port_dest() + "/"):
        sys.exit(f"refusing to stage to {remote}: only {port_dest()}/... is this tool's")
    return remote


def remote_dir(vita_path):
    """The folder on the Vita host for the pack's vita.data, inside this port's staging subtree."""
    if not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:"):
        sys.exit(f"the pack's vita.data {vita_path!r} is not a plain folder on ux0:")
    return checked_dest(f"{ux0()}/{vita_path[len('ux0:'):]}")


def ssh(command, stdin=None, check=True):
    r = subprocess.run(["ssh", vita_host(), command], input=stdin, capture_output=True)
    if check and r.returncode != 0:
        sys.exit(f"ssh {vita_host()}: exit {r.returncode}: {(r.stdout + r.stderr).decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8", "replace")


def vita_path(remote):
    """The Vita's path (ux0:...) of a file or folder on the Vita host under UX0."""
    return "ux0:" + remote[len(ux0()) + 1:]


def lock_path():
    return f"{vita.remote_base()}/locks/{LOCK_NAME}.lock"


def publish_command(entries, keep=KEEP):
    """The one command on the Vita host that publishes `entries` ([{"key", "dest", "digest", "tmp"}], tmp "" for a version
    already there): PUBLISH under flock on the port's staging lock, which it holds exactly as long as it runs."""
    for e in entries:
        checked_dest(e["dest"])
        if e["key"] not in ("data", "schemas") or not re.fullmatch(r"[0-9a-f]{64}", e["digest"]):
            sys.exit(f"bad publish entry {e}")
        if e["tmp"] and not e["tmp"].startswith(f"{e['dest']}.v-{e['digest'][:16]}.tmp-"):
            sys.exit(f"bad publish entry {e}")
    args = json.dumps({"entries": entries, "keep": keep, "request": request(), "ux0": "ux0:radical-data", "root": dest()})
    return (f"mkdir -p {shlex.quote(vita.remote_base())}/locks && exec flock -w 1800 {shlex.quote(lock_path())} "
            f"python3 -c {shlex.quote(PUBLISH)} {shlex.quote(args)}")


def cleanup_command(tmps):
    """Removes a failed publish's uploads (`tmps`, already quoted) under the port's staging lock."""
    return (f"mkdir -p {shlex.quote(vita.remote_base())}/locks && exec flock -w 1800 {shlex.quote(lock_path())} "
            f"rm -rf -- {tmps}")


def on_vita_host(remote, digest):
    """Whether a verified version folder of `digest` is on the Vita host for `remote` (its record names the digest)."""
    q = shlex.quote(f"{remote}.v-{digest[:16]}")
    out = ssh(f"for d in {q} {q}.r????????????; do [ -d \"$d\" ] && [ ! -L \"$d\" ] && "
              f"cat \"$d/{RECORD}\" 2>/dev/null; done; true")
    return digest in out.split()


def destinations(pack):
    """(data folder, schemas folder) on the Vita host for the game pack's vita.data."""
    data_remote = remote_dir(pack.vita.data)
    if not data_remote.endswith("/Data"):
        sys.exit(f"the pack's vita.data {pack.vita.data} doesn't end in /Data: the schemas go beside it")
    return data_remote, checked_dest(posixpath.dirname(data_remote) + "/typetrees")


def load_pack():
    try:
        pack = packs.load(REPO / "recovered", dict(os.environ, RUBINITE_PORT=str(REPO)))
    except packs.PackError as e:
        sys.exit(f"bad game pack: {e}")
    if not pack.vita:
        sys.exit("the game pack has no vita section")
    return pack


def fmod_events(given, game):
    """The FMOD events table to send: `given` (which must exist), else made now from the verified install's banks."""
    if given:
        events = Path(given)
        if not events.is_file():
            sys.exit(f"no FMOD events table at {events}; nothing was sent")
        return events
    events = port_build.export_fmod_events(game)
    if events is None or not Path(events).is_file():
        sys.exit(f"no FMOD banks (Rubinite_Data/StreamingAssets/Master.bank) in {game} to make the events table from: "
                 "the FMOD shim would have no events; nothing was sent")
    return Path(events)


def sprite_skins(given):
    """(file, name in the data) for the SpriteSkin stand-in's skins: `given`, else work/spriteskin/skins.tsv (made by
    recovered/build.py's package stage); empty, with a note, when there is none (skinned sprites then draw undeformed)."""
    table = Path(given) if given else port_build.locate.WORK / "spriteskin" / "skins.tsv"
    if not table.is_file():
        print(f"no sprite skins at {table} (recovered/build.py makes them): skinned sprites draw undeformed")
        return []
    return [(table.resolve(strict=True), SPRITE_SKINS_NAME)]


def first_use_list(given):
    """(file, name in the data) for Radical's first-use list: `given`, else recovered/first-use.txt (tools/first_use_list.py
    makes it from the routes); empty, with a note, when there is none (each scene's first uses then load when the game
    asks, on a visible frame)."""
    table = Path(given) if given else REPO / "recovered" / "first-use.txt"
    if not table.is_file():
        print(f"no first-use list at {table} (tools/first_use_list.py makes it): first uses load on visible frames")
        return []
    return [(table.resolve(strict=True), FIRST_USE_NAME)]


def port_files(a, events, game_files):
    """(file, name in the data) for what the port adds to the game's data: the FMOD events table, the SpriteSkin
    stand-in's skins, Radical's first-use list and the VideoPlayer stand-in's stills. Stops if the game's own data
    already has one of their names."""
    names = {n for _, n in game_files}
    extras = [(events.resolve(strict=True), FMOD_EVENTS_NAME)]
    print(f"FMOD events table: {events}")
    skins = sprite_skins(a.sprite_skins)
    extras.extend(skins)
    if skins:
        print(f"sprite skins: {skins[0][0]} ({skins[0][0].stat().st_size / 1024:.0f} KiB)")
    first_use = first_use_list(a.first_use)
    extras.extend(first_use)
    if first_use:
        print(f"first-use list: {first_use[0][0]} ({first_use[0][0].stat().st_size / 1024:.0f} KiB)")
    stills = video_stills(a.video_stills)
    extras.extend(stills)
    if stills:
        print(f"video stills: {len(stills) - 1} stills, {sum(f.stat().st_size for f, _ in stills) / 2**20:.1f} MiB")
    for name in (FMOD_EVENTS_NAME, SPRITE_SKINS_NAME, FIRST_USE_NAME):
        if name in names:
            sys.exit(f"the game's data already has {name}")
    if any(n.startswith(VIDEO_STILLS_NAME + "/") for n in names):
        sys.exit(f"the game's data already has {VIDEO_STILLS_NAME}")
    return extras


def video_stills(given):
    """(file, name in the data) for the VideoPlayer stand-in's table and stills: `given`, else work/video (made by
    recovered/build.py's package stage); empty, with a note, when there is no table (the players then have no clip
    lengths and draw nothing). Stages only videos.tsv and the still/archive paths its clip records reference so stale
    outputs from earlier or failed exports are never staged."""
    folder = Path(given) if given else port_build.locate.WORK / "video"
    tsv_path = folder / "videos.tsv"
    if not tsv_path.is_file():
        print(f"no videos.tsv in {folder} (recovered/build.py makes it): VideoPlayers have no clip lengths and draw "
              "nothing")
        return []
    root = folder.resolve(strict=True)
    referenced = set()
    for line in tsv_path.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) >= 4 and fields[0] == "clip" and fields[3]:
            for rel in fields[3].split(","):
                rel = rel.strip()
                if rel:
                    referenced.add(rel)
    out = [(tsv_path.resolve(strict=True), f"{VIDEO_STILLS_NAME}/videos.tsv")]
    for rel in sorted(referenced):
        target = (root / rel).resolve()
        try:
            rel_posix = target.relative_to(root).as_posix()
        except ValueError:
            sys.exit(f"videos.tsv references a path outside {folder}: {rel}")
        if not target.is_file():
            sys.exit(f"videos.tsv references missing still/archive: {target}")
        out.append((target, f"{VIDEO_STILLS_NAME}/{rel_posix}"))
    return out


def clip_bank_file(clip):
    """The bank file a clip of the events table plays from, as FmodRuntime.Clip opens it: its bankFile, else its bank
    and ".bank"; None for a clip that names neither."""
    name = clip.get("bankFile") or (clip["bank"] + ".bank" if clip.get("bank") else None)
    return name.replace("\\", "/").lower() if name else None


def unplayed_banks(files, events):
    """`files` without the StreamingAssets/*.bank files no clip of the events table names (FmodRuntime opens a bank
    file only for a clip's subsound), and the bytes left out."""
    table = json.loads(Path(events).read_text(encoding="utf-8"))
    named = {b for b in (clip_bank_file(c) for c in table["clips"]) if b}
    if not named:
        sys.exit(f"{events} names no bank file: an events table this stager doesn't know")
    out, left_out = [], 0
    for f, name in files:
        folder, _, rest = name.partition("/")
        if folder.lower() == "streamingassets" and rest.lower().endswith(".bank") and rest.lower() not in named:
            left_out += f.stat().st_size
            continue
        out.append((f, name))
    missing = named - {n.partition("/")[2].lower() for _, n in files if n.lower().startswith("streamingassets/")}
    if missing:
        sys.exit(f"the events table names banks the data hasn't: {sorted(missing)[:3]}")
    return out, left_out


def send(files, remote, key, dry_run, force=False):
    """Sends `files` to a temporary folder beside `remote` on the Vita host and verifies it there, unless a verified version
    of them is there already (and not --force). Returns the publish entry for them (None on --dry-run)."""
    remote = checked_dest(remote)
    total = sum(f.stat().st_size for f, _ in files)
    print(f"hashing {len(files)} files, {total / 2**20:.1f} MiB ...", flush=True)
    m = manifest(files)
    want = m["digest"]
    entry = {"key": key, "dest": remote, "digest": want, "tmp": ""}
    if not force and on_vita_host(remote, want):
        print(f"{len(files)} files, {total / 2**20:.1f} MiB: already on {vita_host()}:{remote}.v-{want[:16]}")
        return None if dry_run else entry
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {vita_host()}:{remote} (sha256 {want[:16]})", flush=True)
    if dry_run:
        return None
    version = f"{remote}.v-{want[:16]}"
    tmp = f"{version}.tmp-{secrets.token_hex(6)}"
    proc = subprocess.Popen(["ssh", vita_host(), f"mkdir -p {shlex.quote(tmp)} && tar xzf - -C {shlex.quote(tmp)}"],
                            stdin=subprocess.PIPE)
    with tarfile.open(fileobj=proc.stdin, mode="w|gz", compresslevel=1) as tar:
        for f, name in files:
            tar.add(str(f), arcname=name, recursive=False)
        data = json.dumps(m).encode("utf-8")
        info = tarfile.TarInfo(MANIFEST)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    proc.stdin.close()
    if proc.wait() != 0:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(f"ssh {vita_host()}: the copy failed (exit {proc.returncode})")
    r = subprocess.run(["ssh", vita_host(), f"python3 -c {shlex.quote(VERIFY)} {shlex.quote(tmp)}"])
    if r.returncode != 0:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(f"the copy on {vita_host()} didn't verify; nothing was replaced")
    entry["tmp"] = tmp
    return entry


def publish(entries, keep=KEEP):
    """Puts every entry in place and writes the stage request naming them all, in one command under the lock."""
    r = subprocess.run(["ssh", vita_host(), publish_command(entries, keep)], capture_output=True)
    text = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    if text:
        print(text)
    if r.returncode != 0:
        # A dropped session doesn't stop the publish on the Vita host (it ignores the hang-up) and it may still need these
        # folders: they go only under the same staging lock, once no publish runs. By then a publish that went through
        # has moved them into place (nothing is left to remove), and one that stopped has left them unused.
        tmps = " ".join(shlex.quote(e["tmp"]) for e in entries if e["tmp"])
        if tmps:
            ssh(cleanup_command(tmps), check=False)
        sys.exit(f"ssh {vita_host()}: the publish failed (exit {r.returncode}); the stage request is as it was")


# ---- A PS Vita console (--console HOST) ----
# Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) scripts/vita/stage_data.py, its console part.
CONSOLE_MARGIN = 256 << 20  # free space left on ux0: after the upload, besides a cluster per file
CONSOLE_CLUSTER = 128 << 10
CONSOLE_PARTS = ("data", "schemas")
CONSOLE_OWNER = "rubinite-radical scripts/vita/stage_data.py"  # the stager marker's owner: --keep prunes only its own
LOCK_RECEIPTS = ("RADICAL_LOCKS", "RUB_LOCKS")  # the locks a process is inside: Radical's lock.py, a kit port's


CONSOLE_PORT_DEST = "ux0:radical-data/rubinite"  # this port's subtree on a console, as PORT_DEST on the Vita host


def console_destinations(pack):
    """(data folder, schemas folder) on a console for the game pack's vita.data (ux0:...), read from the pack alone:
    console staging needs no Vita host."""
    data = pack.vita.data or ""
    if not packs.VITA_DIR.fullmatch(data) or not data.startswith(CONSOLE_PORT_DEST + "/") or ".." in data.split("/"):
        sys.exit(f"the pack's vita.data {data!r} is not a plain folder in {CONSOLE_PORT_DEST}/")
    if not data.endswith("/Data"):
        sys.exit(f"the pack's vita.data {data} doesn't end in /Data: the schemas go beside it")
    return data, posixpath.dirname(data) + "/typetrees"


@functools.lru_cache(maxsize=None)
def console_device():
    """Radical's tools/vita-console/device.py."""
    f = RADICAL / "tools" / "vita-console" / "device.py"
    if not f.is_file():
        sys.exit(f"{RADICAL} has no tools/vita-console/device.py: staging to a console needs Radical's console tools")
    spec = importlib.util.spec_from_file_location("radical_vita_console_device", f)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "publish") or not hasattr(module, "wrapper_env"):
        sys.exit(f"{f} is from before the console's publish journal and host binding: update Radical")
    return module


def lock_command(holder, wait=3600):
    """Radical's `lock.py run vita-device <holder> --wait <wait> --`; the command to run inside the lock goes after it.
    Run it with console_lock_env(host), so it takes that host's own lock file."""
    f = RADICAL / "tools" / "vita-console" / "lock.py"
    if not f.is_file():
        sys.exit(f"{RADICAL} has no tools/vita-console/lock.py: the console's lock needs Radical's; update Radical")
    return [sys.executable, "-I", str(f), "run", "vita-device", holder, "--wait", str(wait), "--"]


def inside_lock():
    """Whether this process runs inside a console's lock (lock.py run vita-device)."""
    return any("vita-device" in (os.environ.get(v) or "").split(",") for v in LOCK_RECEIPTS)


def console_lock_env(host):
    """The environment for lock.py run vita-device on host: Radical's binding of the host to its own lock file.
    Exits for a host Radical's tools don't drive, before any lock is taken."""
    device = console_device()
    try:
        return device.wrapper_env(host)
    except device.Failed as e:
        sys.exit(str(e))


def console_tree(c, folder, rel=""):
    """{relative path: size} of the files under a console folder (FTP listings), or {} if there is none."""
    out = {}
    device = console_device()
    for name, is_dir, size in c.listing(f"{folder}/{rel}" if rel else folder) or []:
        if not device.plain_name(name):
            sys.exit(f"{folder}/{rel}: the console lists a name that isn't plain: {name!r}")
        sub = f"{rel}/{name}" if rel else name
        if is_dir:
            out.update(console_tree(c, folder, sub))
        else:
            out[sub] = size
    return out


def console_upload(c, files, folder, sizes):
    """Sends [(file, name)] into the console folder, making the folders on the way; prints progress."""
    made, sent, total, t0, shown = set(), 0, sum(sizes[n] for _, n in files), time.time(), 0
    for f, name in files:
        parent = posixpath.dirname(name)
        if parent not in made:
            c.mkdirs(f"{folder}/{parent}" if parent else folder)
            made.add(parent)
        for attempt in (1, 2):
            try:
                c.put(f, f"{folder}/{name}", blocksize=1 << 20)
                break
            except (OSError, EOFError, ftplib.Error) as e:
                if attempt == 2:
                    sys.exit(f"sending {name} to {c.host} failed twice: {e}")
                c.close()
        sent += sizes[name]
        if sent - shown >= 64 << 20 or sent == total:
            shown = sent
            dt = max(time.time() - t0, 0.001)
            print(f"  {sent / 2**20:.0f} of {total / 2**20:.0f} MiB ({sent / 2**20 / dt:.2f} MiB/s)", flush=True)


def console_check(m, tree_hashes, manifest_bytes):
    """The names that differ between the manifest and the agent's hashes of the folder. The stager's own files (the
    version record and the stager marker) don't count."""
    want = {e["name"]: e for e in m["files"]}
    have = dict(tree_hashes)
    meta = have.pop(MANIFEST, None)
    for own in (RECORD, console_device().OWNER_FILE):
        have.pop(own, None)
    bad = sorted(set(have) ^ set(want))
    for name, e in want.items():
        if name in have and have[name] != (e["size"], e["sha256"]):
            bad.append(name)
    if meta != (len(manifest_bytes), hashlib.sha256(manifest_bytes).hexdigest()):
        bad.append(MANIFEST)
    return bad


def console_staged(c, dest, m, dry_run):
    """Whether the version folder at dest on console c is the manifest m's: (True, "") or (False, why). Every file's
    size from the FTP listing; then, unless dry_run (the agent writes its request on the console), the agent's
    hashes of radical-textures/ and the marker read over FTP, or of every file when there is no pack."""
    want = {e["name"]: e for e in m["files"]}
    tree = console_tree(c, dest)
    for own in (RECORD, MANIFEST, console_device().OWNER_FILE):
        tree.pop(own, None)
    differ = sorted(n for n in set(tree) | set(want) if tree.get(n) != (want[n]["size"] if n in want else None))
    if differ:
        return False, f"{len(differ)} files missing, extra or of another size ({', '.join(differ[:5])})"
    if dry_run:
        return True, ""
    key = [n for n in want if n == subst.REQUIRED_NAME or n.startswith(TEXTURES_DIR + "/")]
    if key:
        hashes, _, _ = c.hash(f"{dest}/{TEXTURES_DIR}")
        have = {f"{TEXTURES_DIR}/{n}": v for n, v in hashes.items()}
        if subst.REQUIRED_NAME in want:
            marker = c.get_or_none(f"{dest}/{subst.REQUIRED_NAME}") or b""
            have[subst.REQUIRED_NAME] = (len(marker), hashlib.sha256(marker).hexdigest())
    else:
        have, _, _ = c.hash(dest)
        key = list(want)
    bad = sorted(n for n in key if have.get(n) != (want[n]["size"], want[n]["sha256"]))
    if bad:
        return False, f"{len(bad)} files' SHA-256 aren't the manifest's ({', '.join(bad[:5])})"
    return True, ""


def console_send(c, files, dest, dry_run, force=False, keep=KEEP):
    """Stages one destination (a console path, console_destinations') on the console c. With dry_run it only says
    what would go there: with no c (--dry-run without --probe) all locally; with c (--probe) it also reads what is
    staged over FTP. A dry run writes nothing on the console."""
    device = console_device()
    total = sum(f.stat().st_size for f, _ in files)
    print(f"hashing {len(files)} files, {total / 2**20:.1f} MiB ...", flush=True)
    m = manifest(files)
    want = m["digest"]
    if c is None:
        print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {dest} (version {want[:16]}); dry run, local: the "
              "console isn't asked what it has (--probe asks it)")
        return
    have = (c.get_or_none(f"{dest}/{RECORD}") or b"").decode("utf-8", "replace").strip()
    if have == want and not force:
        ok, why = console_staged(c, dest, m, dry_run)
        if ok:
            print(f"{len(files)} files, {total / 2**20:.1f} MiB: already on {c.host}:{dest} (sha256 {want[:16]}"
                  f"{'; sizes only, a dry run asks the agent for no hashes' if dry_run else ', checked'})")
            return
        print(f"{c.host}:{dest} names this version but doesn't check out: {why}; it is staged again")
    tmp = f"{dest}.v-{want[:16]}.tmp-console"
    sizes = {e["name"]: e["size"] for e in m["files"]}
    there = console_tree(c, tmp)
    todo = [(f, n) for f, n in files if there.get(n) != sizes[n]]
    need = sum(sizes[n] for _, n in todo) + CONSOLE_CLUSTER * len(todo) + CONSOLE_MARGIN
    if dry_run:
        # The free space comes from the console agent, whose request is a file written on the console: not asked.
        print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {c.host}:{dest} ({len(files) - len(todo)} already in "
              f"{tmp}); this needs {need / 2**20:.0f} MiB of ux0:. Dry run: the free space isn't asked (the console "
              "agent's request would be written on the console)")
        return
    mx, free, how = c.df("ux0:")
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {c.host}:{dest} ({len(files) - len(todo)} already in "
          f"{tmp}); ux0: has {free / 2**20:.0f} MiB free of {mx / 2**30:.1f} GiB ({how}), this needs {need / 2**20:.0f}")
    if free < need:
        sys.exit(f"not enough room on {c.host}'s ux0: {free / 2**20:.0f} MiB free, {need / 2**20:.0f} MiB needed "
                 f"(the upload, a {CONSOLE_CLUSTER >> 10} KiB cluster per file and {CONSOLE_MARGIN >> 20} MiB "
                 "spare); nothing was sent")
    c.mkdirs(tmp)
    # The stager's marker first: an upload cut off here is this stager's, which pruning may remove (device.prune).
    c.put_bytes(device.owner_marker(CONSOLE_OWNER, want), f"{tmp}/{device.OWNER_FILE}")
    console_upload(c, todo, tmp, sizes)
    meta = json.dumps(m).encode("utf-8")
    c.put_bytes(meta, f"{tmp}/{MANIFEST}")
    seconds = int(total / (2 << 20)) + 600
    for attempt in (1, 2):
        hashes, _, secs = c.hash(tmp, seconds=seconds)
        bad = console_check(m, hashes, meta)
        print(f"  hashed on the console: {len(hashes)} files, {sum(s for s, _ in hashes.values()) / 2**20:.1f} MiB in "
              f"{secs:.1f} s; {len(bad)} differ from the manifest")
        if not bad:
            break
        if attempt == 2:
            device.remove_tree(c, tmp)
            sys.exit(f"the copy on {c.host} didn't verify ({', '.join(bad[:10])}); it was removed, nothing replaced")
        by_name = {n: f for f, n in files}
        for name in bad:
            if name in by_name or name == MANIFEST:
                continue
            if not all(device.plain_name(p) for p in name.split("/")):
                sys.exit(f"{tmp}: the agent lists a name that isn't plain: {name!r}; nothing published")
            c.remove(f"{tmp}/{name}")  # a file the manifest doesn't list
        console_upload(c, [(by_name[n], n) for n in bad if n in by_name], tmp, sizes)
        if MANIFEST in bad:
            c.put_bytes(meta, f"{tmp}/{MANIFEST}")
    c.put_bytes((want + "\n").encode(), f"{tmp}/{RECORD}")
    try:
        device.publish(c, dest, tmp, want, RECORD, CONSOLE_OWNER, keep)
    except device.Failed as e:
        sys.exit(f"{c.host}: {e}; the verified copy stays in {tmp}, and the next staging publishes it")


def console_args(a, events):
    """The options for the run inside the lock, every path absolute."""
    out = ["--console", a.console, "--fmod-events", str(Path(events).resolve()), "--keep", str(a.keep)]
    if a.schemas:
        out += ["--schemas", str(Path(a.schemas).resolve())]
    if a.game:
        out += ["--game", str(Path(a.game).resolve())]
    out += ["--full"] if a.full else ["--texture-pack", str(Path(a.texture_pack).resolve())]
    for opt, val in (("--sprite-skins", a.sprite_skins), ("--first-use", a.first_use),
                     ("--video-stills", a.video_stills)):
        if val:
            out += [opt, str(Path(val).resolve())]
    out += ["--scene-cuts", str(Path(a.scene_cuts).resolve())]
    for flag, on in (("--dry-run", a.dry_run), ("--probe", a.probe), ("--force", a.force),
                     ("--no-scene-cuts", a.no_scene_cuts)):
        if on:
            out.append(flag)
    return out


def console_main(a, events):
    """--console outside the lock: each part is staged by this script again inside the console's own lock, one part at
    a time. Returns False when this process stages itself (inside the lock, or a local dry run)."""
    if inside_lock() or (a.dry_run and not a.probe):
        return False
    env = console_lock_env(a.console)
    for part in [a.only] if a.only else CONSOLE_PARTS:
        cmd = lock_command(f"rubinite-radical stage_data: {part} to {a.console}")
        cmd += [sys.executable, "-I", str(Path(__file__).resolve())] + console_args(a, events) + ["--only", part]
        rc = subprocess.run(cmd, env=env).returncode
        if rc != 0:
            sys.exit(f"staging {part} to {a.console} failed (exit {rc})")
    return True


def console_stage(a, parts):
    """Inside the lock (or a local dry run): stages each of parts ([(files, console destination)]) on the console."""
    device = console_device()
    c = None
    if not a.dry_run or a.probe:
        try:
            c = device.Console(a.console)
            if a.dry_run:
                left = [n for n, _, _ in c.listing(device.JOURNAL) or []] + \
                    [n for n, _, _ in c.listing(device.RUNS) or []]
                if left:
                    print(f"{a.console}: publish intents or run markers are left ({', '.join(left)}); a staging or a "
                          "run settles them first")
            else:
                device.reconcile(c)  # a publish an earlier staging didn't finish, before anything is sent
        except device.Failed as e:
            sys.exit(f"{a.console}: {e}")
    try:
        for files, remote in parts:
            console_send(c, files, remote, a.dry_run, a.force, a.keep)
    except device.Failed as e:
        sys.exit(f"{a.console}: {e}")
    finally:
        if c is not None:
            c.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--console", metavar="HOST",
                    help="stage to this PS Vita console (its address; no default) instead of the Vita host, each part inside "
                         "the console's lock")
    ap.add_argument("--only", choices=CONSOLE_PARTS, help=argparse.SUPPRESS)
    ap.add_argument("--probe", action="store_true",
                    help="with --console --dry-run: inside the console's lock, read what is staged over FTP; nothing is "
                         "written on the console (the free space and hashes, which the console agent gives, aren't asked)")
    ap.add_argument("--game", help="the Rubinite install (default: the pack's game.install)")
    ap.add_argument("--schemas", help="Radical's type-tree schemas folder (default: <Radical>/work/typetrees)")
    ap.add_argument("--fmod-events",
                    help="an FMOD events table to send (default: made now from the install's banks, into "
                         "work/fmod/events.json)")
    ap.add_argument("--sprite-skins", help="the SpriteSkin stand-in's skins.tsv (default: work/spriteskin, from the build)")
    ap.add_argument("--first-use", help="Radical's first-use list (default: recovered/first-use.txt, from "
                                        "tools/first_use_list.py)")
    ap.add_argument("--video-stills", help="the VideoPlayer stand-in's table and stills folder (default: work/video, from the "
                                           "build)")
    ap.add_argument("--texture-pack", type=Path, default=TEXTURE_PACK,
                    help="the texture substitution pack folder build_pack.py wrote (default work/textures/pack)")
    ap.add_argument("--full", action="store_true", help="omit the texture pack, still applying scene cuts by default")
    ap.add_argument("--scene-cuts", type=Path, default=SCENE_CUTS,
                    help="the level files without their dead subtrees, from tools/scene_cuts/cuts.py (default "
                         "work/scene-cuts; recovered/build.py makes it)")
    ap.add_argument("--no-scene-cuts", action="store_true", help="stage whole levels for development (risk of Vita OOM)")
    ap.add_argument("--local", type=Path, help="write the data into <folder>/Rubinite_Data (under work/), not to the Vita host")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--keep", type=int, default=KEEP)
    a = ap.parse_args(argv)
    if a.keep < 1:
        sys.exit("--keep must be at least 1")
    if a.only and not a.console:
        sys.exit("--only is for --console")
    if a.probe and not (a.console and a.dry_run):
        sys.exit("--probe is for --console --dry-run")
    if a.console and a.local:
        sys.exit("--local and --console don't go together")
    if a.console and not inside_lock():
        console_lock_env(a.console)  # a host Radical's tools don't drive stops here, before anything is read

    pack = load_pack()
    # The Vita host's destinations need its folder from the local config; a console's come from the pack alone.
    data_remote, schemas_remote = console_destinations(pack) if a.console else destinations(pack)

    game = Path(a.game or port_build.load_manifest()["game"]["install"]).resolve(strict=True)
    try:
        build_name, _ = port_build.verify_build_pins(game)
    except ValueError as e:
        sys.exit(str(e))
    print(f"build identity: {build_name} ({game})")

    events = fmod_events(a.fmod_events, game)
    # The data isn't read for the console's schemas part (the run inside the lock that stages only them).
    files = None if a.only == "schemas" else data_files(game, game / "Rubinite_Data")
    # The port's own files go in after the slimming: the texture pack recorded the game's files only, and checks the
    # data folder against that record.
    extras = [] if files is None else port_files(a, events, files)
    mib = lambda n: f"{n / 2**20:.1f} MiB"  # noqa: E731
    if files is None:
        pass
    elif a.full:
        files += extras
        print(f"full data, no texture pack: {mib(sum(f.stat().st_size for f, _ in files))}")
    else:
        files, sizes = slim(files, a.texture_pack, build_name)
        files += extras
        comp_note = f", {sizes['compacted']} atlas-compacted files" if sizes.get("compacted") else ""
        print(f"slim data: {mib(sizes['after'])}, from {mib(sizes['before'])}: {mib(sizes['left_out'])} of stream "
              f"files left out, {mib(sizes['stripped'])} cut (inline image data, video at a stream file's end)"
              f"{comp_note}, the texture pack's {mib(sizes['pack'])} ({sizes['textures']} textures) in")
        files, banks = unplayed_banks(files, events)
        print(f"{mib(banks)} of FMOD banks no clip plays left out: {mib(sum(f.stat().st_size for f, _ in files))}")

    if files is not None and not a.no_scene_cuts:
        files, cut = scene_cuts(files, a.scene_cuts, game)
        print(f"scene cuts: {cut['cut']} of {cut['objects']} objects out of {cut['files']} level files, "
              f"{mib(cut['saved'])} smaller: {mib(sum(f.stat().st_size for f, _ in files))}")

    if a.local:
        write_local(files, a.local)
        return 0

    schemas = Path(a.schemas) if a.schemas else RADICAL / "work" / "typetrees"
    schema_files = []
    for ver in SCHEMAS:
        f = schemas / f"{ver}.bin"
        if not f.is_file():
            sys.exit(f"no schema {f}: generate it with Radical's tools/typetrees/gen_schema.py {ver}")
        schema_files.append((f.resolve(strict=True), f.name))

    if a.console:
        if console_main(a, events):
            return 0
        parts = {"data": (files, data_remote), "schemas": (schema_files, schemas_remote)}
        console_stage(a, [parts[k] for k in CONSOLE_PARTS if k == a.only or not a.only])
        return 0

    entries = [send(schema_files, schemas_remote, "schemas", a.dry_run, a.force),
               send(files, data_remote, "data", a.dry_run, a.force)]
    if a.dry_run:
        return 0
    entries = [entries[1], entries[0]]  # data first in the request
    publish(entries, a.keep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
