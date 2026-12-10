"""Lines up two RUB_DET traces (the real game's det.log from capture.py --exact, or a Radical radical.log with
RUBINITE_TRACE_EXACT=1) by a level's load and prints the first frame each field differs (docs/reference-capture.md,
"Exact traces"). Float fields compare as float32 (Mono prints 9 digits, .NET the shortest round trip), td/ftd (double
times) to 1e-12. A differing fixed-step count is reported too.

    python -I det_compare.py <A> <B> --level <scene> [--tol T] [--from F] [--fields a,b] [--show N]
"""
import argparse
import re

KV = re.compile(r"(\w+)=(\S+)")


def read(path, level):
    load = None
    frames = {}  # rel frame -> {"fixed": [dict], "late": dict}
    for line in open(path, encoding="utf-8", errors="replace"):
        k = line.find("RUB_DET ")
        if k < 0:
            continue
        rest = line[k + 8:].strip()
        phase, _, kvs = rest.partition(" ")
        d = dict(KV.findall(kvs))
        if phase == "load":
            if d.get("scene") == level and load is None:
                load = (int(d["f"]), float(d["t"]))
            continue
        if load is None or phase not in ("fixed", "late"):
            continue
        rel = int(d["f"]) - load[0]
        e = frames.setdefault(rel, {"fixed": [], "late": None})
        if phase == "fixed":
            e["fixed"].append(d)
        else:
            e["late"] = d
    return load, frames


def num(v):
    try:
        return [float(x) for x in v.split(",")]
    except ValueError:
        return None


DOUBLES = {"td", "ftd"}


def f32(x):
    import struct
    return struct.unpack("f", struct.pack("f", x))[0]


def differs(a, b, tol, key=""):
    if a == b:
        return False
    if a is None or b is None:
        return True
    na, nb = num(a), num(b)
    if na is None or nb is None or len(na) != len(nb):
        return True
    if key in DOUBLES:
        return any(abs(x - y) > max(tol, 1e-12) for x, y in zip(na, nb))
    # float32 fields: Mono prints 9 digits, .NET the shortest round trip; equal floats parse to the same float32.
    return any(abs(f32(x) - f32(y)) > tol for x, y in zip(na, nb))


SKIP = {"f", "t", "ut", "ft"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--level", required=True)
    ap.add_argument("--tol", type=float, default=0.0)
    ap.add_argument("--show", type=int, default=0, help="print N lines of both sides from the first difference")
    ap.add_argument("--from", dest="start", type=int, default=0)
    ap.add_argument("--fields", default="")
    a = ap.parse_args()
    la, A = read(a.a, a.level)
    lb, B = read(a.b, a.level)
    print("load A", la, "B", lb)
    only = set(a.fields.split(",")) if a.fields else None
    first = {}
    nfix = None
    for rel in sorted(set(A) & set(B)):
        if rel < a.start:
            continue
        ea, eb = A[rel], B[rel]
        if len(ea["fixed"]) != len(eb["fixed"]) and nfix is None:
            nfix = (rel, len(ea["fixed"]), len(eb["fixed"]))
        pairs = list(zip(ea["fixed"], eb["fixed"])) + [(ea["late"], eb["late"])]
        for i, (da, db) in enumerate(pairs):
            if da is None or db is None:
                continue
            for key in set(da) | set(db):
                if key in SKIP or (only and key not in only) or key in first:
                    continue
                if differs(da.get(key), db.get(key), a.tol, key):
                    ph = "late" if i == len(pairs) - 1 else "fixed%d" % i
                    first[key] = (rel, ph, da.get(key), db.get(key))
    if nfix:
        print("fixed-step count first differs at load+%d: %d vs %d" % nfix)
    for key, (rel, ph, va, vb) in sorted(first.items(), key=lambda kv: kv[1][0]):
        print("%-5s load+%-5d %-7s A=%s B=%s" % (key, rel, ph, va, vb))
    if a.show and first:
        rel0 = min(v[0] for v in first.values())
        for rel in range(rel0 - 2, rel0 + a.show):
            for tag, F in (("A", A), ("B", B)):
                e = F.get(rel)
                if not e:
                    continue
                for d in e["fixed"] + ([e["late"]] if e["late"] else []):
                    print(tag, rel, " ".join("%s=%s" % (k, v) for k, v in d.items() if k not in ("f", "ut")))


main()
