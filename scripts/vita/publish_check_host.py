# Runs on the Vita host (python3), with PUBLISH and VERIFY prepended by scripts/vita/publish_check.py: stage_data.py's publish
# program in a scratch folder under /tmp on the Vita host, removed at the end. Prints PASS/FAIL lines, and ALL PASSED or
# FAILED last; exits 1 on a failure.
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import tempfile
import time

S = tempfile.mkdtemp(prefix="rubinite-publish-test.", dir="/tmp")
R = os.path.join(S, "radical-data")
P = os.path.join(R, "rubinite")
os.makedirs(P)
LOCK = os.path.join(S, "stage.lock")
REQ = os.path.join(P, "stage.request")
PUB = os.path.join(S, "publish.py")
VER = os.path.join(S, "verify.py")
open(PUB, "w").write(PUBLISH)
open(VER, "w").write(VERIFY)
DATA, SCH = os.path.join(P, "Data"), os.path.join(P, "typetrees")
fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok:
        fails += 1


def manifest(files):
    entries = []
    for name, data in sorted(files.items()):
        entries.append({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['name']}\0{e['size']}\0{e['sha256']}\n".encode())
    return {"digest": h.hexdigest(), "files": entries}


def mk_tmp(dest, files, big=0):
    """A verified temporary copy beside dest, as Radical's Host.send leaves it. `big`: an extra file of that many zero
    bytes (written sparse), to make a check take time."""
    m = manifest(files)
    if big:
        h = hashlib.sha256()
        z = b"\0" * (1 << 20)
        for _ in range(big >> 20):
            h.update(z)
        m["files"].append({"name": "big.bin", "size": big, "sha256": h.hexdigest()})
        hh = hashlib.sha256()
        for e in m["files"]:
            hh.update(f"{e['name']}\0{e['size']}\0{e['sha256']}\n".encode())
        m["digest"] = hh.hexdigest()
    tmp = f"{dest}.v-{m['digest'][:16]}.tmp-{secrets.token_hex(6)}"
    os.makedirs(tmp)
    for name, data in files.items():
        open(os.path.join(tmp, name), "wb").write(data)
    if big:
        with open(os.path.join(tmp, "big.bin"), "wb") as fh:
            fh.truncate(big)
    open(os.path.join(tmp, ".radical-stage.json"), "w").write(json.dumps(m))
    rc = subprocess.run(["python3", VER, tmp]).returncode
    assert rc == 0, "tmp didn't verify"
    return tmp, m["digest"]


def args(entries, keep=2):
    return json.dumps({"entries": entries, "keep": keep, "request": REQ, "ux0": "ux0:radical-data", "root": R})


def publish(entries, keep=2):
    r = subprocess.run(["flock", "-w", "30", LOCK, "python3", PUB, args(entries, keep)], capture_output=True, text=True)
    print("   | " + (r.stdout + r.stderr).strip().replace("\n", "\n   | "), flush=True)
    return r.returncode


def request():
    try:
        return dict(l.strip().split(" ", 1) for l in open(REQ) if l.strip() and not l.startswith("#"))
    except OSError:
        return {}


def e(key, dest, digest, tmp=""):
    return {"key": key, "dest": dest, "digest": digest, "tmp": tmp}


def vers(base):
    return sorted(n for n in os.listdir(P) if n.startswith(base + ".v-") and not n.endswith(".hold"))


try:
    # A: first publish of both.
    td, d1 = mk_tmp(DATA, {"globalgamemanagers": b"one"})
    ts, s1 = mk_tmp(SCH, {"6000.3.23f1.bin": b"schema"})
    rc = publish([e("data", DATA, d1, td), e("schemas", SCH, s1, ts)])
    req = request()
    check(rc == 0 and req.get("data") == f"ux0:radical-data/rubinite/Data.v-{d1[:16]}"
          and req.get("schemas") == f"ux0:radical-data/rubinite/typetrees.v-{s1[:16]}",
          "first publish: one request names both version folders")
    check(os.readlink(DATA) == f"Data.v-{d1[:16]}" and os.readlink(SCH) == f"typetrees.v-{s1[:16]}",
          "first publish: the links name the same folders")

    # B: both already there: the request is written again, the same.
    rc = publish([e("data", DATA, d1), e("schemas", SCH, s1)])
    check(rc == 0 and request() == req, "republish of versions on the Vita host: the same request")

    # C, D: new data twice; the schemas stay; keep 2.
    td, d2 = mk_tmp(DATA, {"globalgamemanagers": b"two"})
    rc = publish([e("data", DATA, d2, td), e("schemas", SCH, s1)])
    check(rc == 0 and request()["data"].endswith(f"Data.v-{d2[:16]}") and request()["schemas"] == req["schemas"],
          "new data: the request names it and the same schemas")
    time.sleep(1.1)
    td, d3 = mk_tmp(DATA, {"globalgamemanagers": b"three"})
    rc = publish([e("data", DATA, d3, td), e("schemas", SCH, s1)])
    check(rc == 0 and vers("Data") == sorted([f"Data.v-{d2[:16]}", f"Data.v-{d3[:16]}"]),
          "keep 2: the oldest data version went")

    # E: the requested version is damaged and a run holds it; a forced republish installs the fresh copy under a new
    # name, switches the request, and leaves the held one where it is.
    v3 = os.path.join(P, f"Data.v-{d3[:16]}")
    open(os.path.join(v3, "globalgamemanagers"), "wb").write(b"DAMAGED")
    holder = subprocess.Popen(["flock", "-s", v3 + ".hold", "sleep", "120"], start_new_session=True)
    time.sleep(0.5)
    td, _ = mk_tmp(DATA, {"globalgamemanagers": b"three"})
    rc = publish([e("data", DATA, d3, td), e("schemas", SCH, s1)])
    new = request()["data"].rsplit("/", 1)[1]
    check(rc == 0 and new.startswith(f"Data.v-{d3[:16]}.r") and os.path.isdir(os.path.join(P, new)),
          "repair: the fresh copy is in place under a new name and requested")
    check(os.path.isdir(v3) and open(os.path.join(v3, "globalgamemanagers"), "rb").read() == b"DAMAGED",
          "repair: the held folder was never moved or removed")
    check(not os.path.exists(os.path.join(v3, ".radical-stage")), "repair: the damaged folder lost its record")
    check(os.readlink(DATA) == new, "repair: the link names the fresh copy")
    os.killpg(holder.pid, signal.SIGKILL)  # flock and its sleep, which has the lock's fd too
    holder.wait()

    # F: the hold gone, the next publish removes the damaged folder first.
    rc = publish([e("data", DATA, d3), e("schemas", SCH, s1)])
    check(rc == 0 and not os.path.exists(v3) and request()["data"].endswith(new),
          "after the hold: the damaged folder goes, the request stays on the fresh copy")

    # H: the requested version's manifest is {} (no files): a forced republish treats it as damaged and replaces it,
    # instead of stopping on the manifest.
    open(os.path.join(P, new, ".radical-stage.json"), "w").write("{}")
    td, _ = mk_tmp(DATA, {"globalgamemanagers": b"three"})
    rc = publish([e("data", DATA, d3, td), e("schemas", SCH, s1)])
    fresh = request()["data"].rsplit("/", 1)[1]
    check(rc == 0 and fresh != new and fresh.startswith(f"Data.v-{d3[:16]}") and os.path.isdir(os.path.join(P, fresh))
          and not os.path.exists(os.path.join(P, new, ".radical-stage")),
          "malformed manifest: the forced republish replaces it, and it loses its record")

    # G: a publish whose session drops (its output pipe closed, SIGHUP) while it checks a large version under the
    # lock: it finishes, and the lock goes when it ends, not before.
    td, d4 = mk_tmp(DATA, {"globalgamemanagers": b"four"}, big=3 << 30)
    rc = publish([e("data", DATA, d4, td), e("schemas", SCH, s1)])
    check(rc == 0, "a large version is published")
    td, _ = mk_tmp(DATA, {"globalgamemanagers": b"four"}, big=3 << 30)
    before = request()
    os.unlink(REQ)  # so finishing is visible: the request comes back only if the publish completes
    p = subprocess.Popen(["flock", "-w", "30", LOCK, "python3", PUB, args([e("data", DATA, d4, td), e("schemas", SCH, s1)])],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    time.sleep(1.0)
    p.stdout.close()
    p.stderr.close()
    os.killpg(p.pid, signal.SIGHUP)
    t = time.time()
    held_while_running = subprocess.run(["flock", "-n", LOCK, "true"]).returncode != 0
    p.wait(timeout=600)  # flock(1) itself may die of the hang-up; the publisher it started keeps the lock's fd
    subprocess.run(["flock", "-w", "600", LOCK, "true"])  # the lock goes when the publisher ends
    took = time.time() - t
    check(held_while_running, "dropped session: the lock was still held while the publish ran")
    check(request() == before and not os.path.exists(td),
          f"dropped session: the publish finished ({took:.1f} s after the hang-up): request back, fresh copy gone")
    check(subprocess.run(["flock", "-n", LOCK, "true"]).returncode == 0, "dropped session: the lock went with it")
finally:
    shutil.rmtree(S, ignore_errors=True)
    print("scratch removed: " + str(not os.path.exists(S)))
print("FAILED" if fails else "ALL PASSED")
raise SystemExit(1 if fails else 0)
