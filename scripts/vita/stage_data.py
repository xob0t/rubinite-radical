"""Copies the user's own Rubinite data and the type-tree schema it needs to green's emulated ux0, for Rubinite's Vita
build (RUBI00001, Radical's tools/recovered/vita_emu.sh).

Adapted from xob0t/t2d-radical (MIT, (c) 2026 xob0t) scripts/vita/stage_data.py: the same build identity check, the
same versioned publish and the same on-green verification, without T2D's texture pack and console parts.

    python -I scripts/vita/stage_data.py [--game "<Rubinite folder>"] [--schemas <radical>/work/typetrees]
                                         [--fmod-events <events.json>] [--dry-run] [--force] [--keep N]

First the build identity check (recovered/build.py verify_build_pins, this repo's game pack): every file the pack pins
must match a build it lists, by SHA-256. If it fails, nothing is read or sent. Then:
- Rubinite_Data without Managed and Plugins (the Vita build runs the dn2cpp code in its eboot and FMOD through the
  port's managed shim) goes where the game pack's vita.data says, ux0:radical-data/rubinite/Data
  (/opt/vita3k/data/Vita3K/ux0/radical-data/rubinite/Data on green). The port's FMOD events table goes with it as
  StreamingAssets/FmodData/events.json, where the shim looks on the Vita. This tool makes it from the verified install's
  banks (recovered/build.py's export_fmod_events, into work/fmod/events.json), so it needn't run after a build;
  --fmod-events sends a given table instead. Without banks or the given file it stops: the shim would have no events.
- The 6000.3.23f1 schema (the game's; its built-in resources' 6000.3.19f1 has none and the engine uses 6000.3.23f1)
  goes to ux0:radical-data/rubinite/typetrees, beside the data: Radical's Vita host takes a typetrees folder beside
  the data folder over the shared ux0:radical-data/typetrees, which T2D's stager publishes with its own schemas only.

Every file is resolved and must be a regular file inside the data folder: a link or junction out of it stops the copy.
--dry-run checks and lists, and sends nothing.

How it publishes: a staged folder is a link to a version folder, <dest>.v-<digest>, never changed once there. A new
version is unpacked (tar, gzip -1 in transit: the .resS files are mostly zeros) into a folder of its own, checked file
by file against the manifest sent with it (every name, size and SHA-256, and no other file), and only then put in
place by renaming a new link over the old one, under a lock on green per destination (Radical's vita.remote_lock), so
a run never sees half of it. The newest --keep versions stay (2: the one in place and the one before it); older ones
go unless a run holds one (a shared flock on <version>.hold). A destination whose version record (.radical-stage)
matches is not sent again; --force sends it anyway. When the version folder of that digest is already on green (a
--force, or a link put back), it is checked against its manifest under the lock before the link names it; one that
fails is replaced by the fresh verified copy, unless a run holds it (then nothing changes and this stops).

Versions a run uses: a run reads one version from start to end. scripts/vita/run.py holds the Data and typetrees
versions the links name (hold_published: under the destination's lock, a shared flock on <version>.hold by a process
on green that lives as long as the run), and names those version folders to the game in RADICAL_DATA and
RADICAL_SCHEMAS, so a publish while it runs neither changes its data nor deletes it. This is T2D's rule for its
texture pack (t2d-radical scripts/vita/stage_data.py hold_texture_pack) and Radical's for the probes' pack
(tools/texture-pack/stage.sh).

Where it writes: only inside radical-data/rubinite/ on green. Nothing goes into a repository; the game folder is only
read.
"""

import argparse
import contextlib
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import importlib.util  # noqa: E402
import locate  # noqa: E402

RADICAL = locate.radical_tools("recovered", exe=False, needs=("pipeline", "vita_target"))
import pack as packs  # noqa: E402  (Radical's tools/recovered/pack.py)
import vita  # noqa: E402  (Radical's tools/recovered/vita.py: remote_lock)

# This repo's recovered/build.py (the build identity check), under a name of its own: Radical's build.py is "build".
_spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
port_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(port_build)

HOST = "green"
UX0 = "/opt/vita3k/data/Vita3K/ux0"
DEST = f"{UX0}/radical-data"
PORT_DEST = f"{DEST}/rubinite"  # this port's staging subtree
RECORD = ".radical-stage"
MANIFEST = ".radical-stage.json"
SCHEMAS = ("6000.3.23f1",)
LEFT_OUT = ("Managed", "Plugins")
FMOD_EVENTS_NAME = "StreamingAssets/FmodData/events.json"
KEEP = 2

# Run on green: python3 -c VERIFY <folder>. The folder must hold exactly the files its manifest lists, each with the
# listed size and SHA-256; then the version record is written. Exit 0 or 1.
VERIFY = r"""
import hashlib, json, os, sys
d = sys.argv[1]
m = json.load(open(os.path.join(d, ".radical-stage.json")))
want = {f["name"]: f for f in m["files"]}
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
    print("staged copy differs from its manifest: " + ", ".join(bad[:10]))
    sys.exit(1)
open(os.path.join(d, ".radical-stage"), "w").write(m["digest"] + "\n")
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


def manifest(files):
    """{"digest", "files": [{"name", "size", "sha256"}]}: each file in order, and a digest of the whole list."""
    entries = [{"name": name, "size": f.stat().st_size, "sha256": file_sha256(f)} for f, name in files]
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['name']}\0{e['size']}\0{e['sha256']}\n".encode("utf-8"))
    return {"digest": h.hexdigest(), "files": entries}


def checked_dest(remote):
    """A destination on green: normalized, made of plain names, and inside PORT_DEST."""
    norm = posixpath.normpath(remote)
    if norm != remote or not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote) or ".." in remote.split("/"):
        sys.exit(f"refusing to stage to {remote!r}: not a plain path")
    if not remote.startswith(PORT_DEST + "/"):
        sys.exit(f"refusing to stage to {remote}: only {PORT_DEST}/... is this tool's")
    return remote


def remote_dir(vita_path):
    """The folder on green for the pack's vita.data, inside this port's staging subtree."""
    if not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:"):
        sys.exit(f"the pack's vita.data {vita_path!r} is not a plain folder on ux0:")
    return checked_dest(f"{UX0}/{vita_path[len('ux0:'):]}")


def ssh(command, stdin=None, check=True):
    r = subprocess.run(["ssh", HOST, command], input=stdin, capture_output=True)
    if check and r.returncode != 0:
        sys.exit(f"ssh {HOST}: exit {r.returncode}: {(r.stdout + r.stderr).decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8", "replace")


def publish_script(remote, version, tmp, keep=KEEP):
    """Run under the lock, after the fresh copy `tmp` is verified: the version folder is put in place, then the link
    goes over the destination in one rename. A version folder already there is verified against its own manifest
    first: kept if it passes (the fresh copy goes), else replaced by the fresh copy, unless a run holds it (exit 4,
    nothing changed). Then old versions go, but the newest `keep` and every one a run holds (a shared flock on
    <version>.hold)."""
    q, v, t = shlex.quote(remote), shlex.quote(version), shlex.quote(tmp)
    name = shlex.quote(posixpath.basename(version))
    base = shlex.quote(posixpath.basename(remote))
    return (f"set -e; if [ -e {v} ]; then "
            f"if python3 -c {shlex.quote(VERIFY)} {v}; then rm -rf {t}; echo verified the existing {name}; "
            f"else exec 7>>{v}.hold; if ! flock -n -x 7; then rm -rf {t}; "
            f"echo {name} on green does not match its manifest and a run holds it, nothing was replaced >&2; exit 4; fi; "
            f"mv -T {v} {v}.bad-$$; mv -T {t} {v}; rm -rf {v}.bad-$$; exec 7>&-; "
            f"echo replaced {name}, which did not match its manifest, with the fresh copy; fi; "
            f"else mv -T {t} {v}; fi; "
            f"ln -sfn {name} {q}.link-new && "
            f"if [ -d {q} ] && [ ! -L {q} ]; then mv -T {q} {q}.v-old-$$; fi; mv -T {q}.link-new {q}; "
            f"cd {shlex.quote(posixpath.dirname(remote))}; "
            f"for old in $(ls -1dt {base}.v-* 2>/dev/null | grep -v -e '[.]hold$' -e '[.]tmp-' | grep -vx {name} | "
            f"tail -n +{keep}); do "
            f"if ( flock -n -x 9 || exit 1; rm -rf \"$old\" \"$old.hold\" ) 9>>\"$old.hold\"; then "
            f"echo \"removed $old\"; else echo \"kept $old: a run holds it\"; fi; done; du -shL {q}")


def lock_name(remote):
    return "stage-" + remote[len(DEST) + 1:].replace("/", "-")


# Run on green with LOCK and DEST: under the destination's lock, the version the link names is checked (a verified
# version folder) and held with a shared flock on <version>.hold; the lock goes and the hold stays until stdin closes.
HOLD = r"""
set -e
exec 8>"$LOCK"; flock -w 1800 8
target=$(readlink "$DEST" || true)
case "$target" in
  *.v-*) ;;
  *) echo "NOVERSION ${target:-none}"; exit 3 ;;
esac
version="$(dirname "$DEST")/$target"
[ -f "$version/.radical-stage" ] || { echo "UNVERIFIED $target"; exit 3; }
exec 9>>"$version.hold"; flock -s 9
echo "HELD $target"
flock -u 8; exec 8>&-
exec cat >/dev/null
"""


def vita_path(remote):
    """The Vita's path (ux0:...) of a folder on green under UX0."""
    return "ux0:" + remote[len(UX0) + 1:]


@contextlib.contextmanager
def hold_published(remote):
    """Holds the version a staged link names while the block runs, and yields its folder's Vita path
    (ux0:radical-data/rubinite/Data.v-<digest>). A publish then neither changes what the run reads nor deletes it.
    Exits if nothing verified is published there."""
    remote = checked_dest(remote)
    lock = f"{vita.REMOTE}/locks/{lock_name(remote)}.lock"
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in (("LOCK", lock), ("DEST", remote)))
    proc = subprocess.Popen(["ssh", HOST, f"mkdir -p {shlex.quote(vita.REMOTE)}/locks && {env} bash -c {shlex.quote(HOLD)}"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    line = proc.stdout.readline().decode("utf-8", "replace").split()
    if len(line) != 2 or line[0] != "HELD" or not re.fullmatch(r"[A-Za-z0-9_]+\.v-[0-9a-f]{16}", line[1]):
        proc.kill()
        proc.wait()
        sys.exit(f"nothing published to hold at {HOST}:{remote} ({' '.join(line) or 'no answer'}): stage it "
                 "(scripts/vita/stage_data.py)")
    try:
        yield vita_path(posixpath.join(posixpath.dirname(remote), line[1]))
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()


def destinations(pack):
    """(data folder, schemas folder) on green for the game pack's vita.data."""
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


def send(files, remote, dry_run, force=False, keep=KEEP):
    remote = checked_dest(remote)
    total = sum(f.stat().st_size for f, _ in files)
    print(f"hashing {len(files)} files, {total / 2**20:.1f} MiB ...", flush=True)
    m = manifest(files)
    want = m["digest"]
    have = ssh(f"cat {shlex.quote(remote)}/{RECORD} 2>/dev/null || true").strip()
    if have == want and not force:
        print(f"{len(files)} files, {total / 2**20:.1f} MiB: already on {HOST}:{remote} (sha256 {want[:16]})")
        return
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {HOST}:{remote} (sha256 {want[:16]})", flush=True)
    if dry_run:
        return
    version = f"{remote}.v-{want[:16]}"
    tmp = f"{version}.tmp-{secrets.token_hex(6)}"
    proc = subprocess.Popen(["ssh", HOST, f"mkdir -p {shlex.quote(tmp)} && tar xzf - -C {shlex.quote(tmp)}"],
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
        sys.exit(f"ssh {HOST}: the copy failed (exit {proc.returncode})")
    r = subprocess.run(["ssh", HOST, f"python3 -c {shlex.quote(VERIFY)} {shlex.quote(tmp)}"])
    if r.returncode != 0:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(f"the copy on {HOST} didn't verify; nothing was replaced")
    try:
        with vita.remote_lock(HOST, lock_name(remote)):
            print(ssh(publish_script(remote, version, tmp, keep)).strip())
    except vita.Failed as e:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(str(e))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="the Rubinite install (default: the pack's game.install)")
    ap.add_argument("--schemas", help="Radical's type-tree schemas folder (default: <Radical>/work/typetrees)")
    ap.add_argument("--fmod-events",
                    help="an FMOD events table to send (default: made now from the install's banks, into "
                         "work/fmod/events.json)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--keep", type=int, default=KEEP)
    a = ap.parse_args(argv)
    if a.keep < 1:
        sys.exit("--keep must be at least 1")

    pack = load_pack()
    data_remote, schemas_remote = destinations(pack)

    game = Path(a.game or port_build.load_manifest()["game"]["install"]).resolve(strict=True)
    try:
        build_name, _ = port_build.verify_build_pins(game)
    except ValueError as e:
        sys.exit(str(e))
    print(f"build identity: {build_name} ({game})")

    files = data_files(game, game / "Rubinite_Data")
    events = fmod_events(a.fmod_events, game)
    if any(n == FMOD_EVENTS_NAME for _, n in files):
        sys.exit(f"the game's data already has {FMOD_EVENTS_NAME}")
    files.append((events.resolve(strict=True), FMOD_EVENTS_NAME))
    print(f"FMOD events table: {events}")

    schemas = Path(a.schemas) if a.schemas else RADICAL / "work" / "typetrees"
    schema_files = []
    for ver in SCHEMAS:
        f = schemas / f"{ver}.bin"
        if not f.is_file():
            sys.exit(f"no schema {f}: generate it with Radical's tools/typetrees/gen_schema.py {ver}")
        schema_files.append((f.resolve(strict=True), f.name))

    send(schema_files, schemas_remote, a.dry_run, a.force, a.keep)
    send(files, data_remote, a.dry_run, a.force, a.keep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
