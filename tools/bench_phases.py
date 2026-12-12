"""The phase-complete fight bench's report and its effect coverage (docs/vita.md, "Phase-complete fight bench").

    python -I tools/bench_phases.py summary <run>... [--markdown] [--json FILE]
    python -I tools/bench_phases.py inventory <scene> [--game "<Rubinite folder>"]
    python -I tools/bench_phases.py coverage <run>... [--game "<Rubinite folder>"] [--all]
    RADICAL_ROOT=<radical> python -I tools/bench_phases.py pc [<scene>...] [--seconds 30] [--out work/bench-phases/pc]

A <run> is a folder holding a bench run's radical.log and frames.tsv (a console run's folder from Radical's
tools/vita-console/run.py, or a PC run's work/run), searched recursively, so a batch's parent folder works too.

summary: one row per phase segment of RubFightBench's phase mode (RADICAL_GAME_BENCH_PHASES; RUB_PERF_SEG lines with
`cut=phases`): the frame rate, the dropped frames a minute, the 1% low, the frame interval's p99 and the longest frame
(frame_ms / on screen), the main thread's wait for the display queue (gpu_wait_ms p50 / p90) and its own work
(work_ms - gpu_wait_ms, p50), all from frames.tsv through Radical's tools/frames.py. A fight's verdict is its worst
phase (most dropped frames a minute; then lowest fps); transitions are listed but don't make the verdict. A phase that
misses 60 fps (over 30 dropped frames a minute) and
whose late frames (over 1.25 vblanks) wait for the display queue longer than they work (median gpu_wait_ms against
median work_ms - gpu_wait_ms over those frames) is flagged GPU-bound: they are late because the GPU (or the display
behind it) is. The whole phase's gpu_wait doesn't say it: at 60 fps every frame waits out its slack.

inventory: what a scene can draw, from its data: every object the scene's file reaches through object references
(GameObjects, their components and children, the prefabs, ScriptableObjects and materials its MonoBehaviours name,
found as (file ID, path ID) pairs in their raw bytes, as tools/textures/readable_audit.py reads them; Animators' clips),
and of those the renderers (sprite, particle system, mesh, line, trail, tilemap, sprite shape renderers) with their
materials and shaders, the particle systems, and the materials only a script names (a material a script swaps in).
Cached under work/bench-phases/graph per serialized file (size and mtime).

coverage: what the scene can draw against what the run drew in its bench windows (the RUB_PERF_SEG frames), from the
run's draw-log.tsv (Radical's RADICAL_DRAW_LOG, render/draw_log.h). Prints the coverage holes: shaders, then materials,
then particle systems the scene can draw and the bench never drew. A material a renderer names counts as drawn when any
renderer drew it (a clone's " (Instance)" and " (Clone)" are left out of names). Screen-space canvases are drawn as one
row each, so a material only a UI Graphic names is listed under "script-only" and isn't a hole unless --all.

pc: runs the phase-complete bench on PC for each fight (default: the 14 of docs/fights.md) with the draw log, hidden
and silent at RADICAL_FIXED_DT=50 (as the console bench), one process at a time, then prints the summary and the
coverage holes. Needs a PC build (recovered/build.py --arch x64 --backend dn2cpp) and Radical's radical.exe.
"""

import argparse
import collections
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "scripts"))

FIGHTS = ["BeastLevel", "GuardianLevel", "PlagueLevel", "GhostLevel", "EyesTreeLevel", "MasterLevel", "NestlingLevel",
          "PlagueRootLevel", "CultLevel", "GuardianLevel2", "QueenLevel", "WitchLevel", "Witch_FirstRunLevel",
          "DarkRubyLevel"]
# The four arenas whose fight starts at a trigger the bench's pad script walks into (docs/fights.md).
PAD_SCRIPTS = {"GhostLevel", "MasterLevel", "PlagueRootLevel", "QueenLevel"}
RENDERERS = ("SpriteRenderer", "ParticleSystemRenderer", "MeshRenderer", "SkinnedMeshRenderer", "LineRenderer",
             "TrailRenderer", "TilemapRenderer", "SpriteShapeRenderer")
SKIP_FILES = (".resS", ".resource", ".json", ".info", ".config")
SEG_RE = re.compile(r"RUB_PERF_SEG (.*)")
VBLANK_MS = 1000.0 / 59.94


def frames_module():
    import locate

    import importlib.util
    p = locate.radical(exe=False) / "tools" / "frames.py"
    spec = importlib.util.spec_from_file_location("radical_frames", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- runs -----------------------------------------------------------------------------------------------------------

def find_runs(paths):
    """Folders under `paths` holding a radical.log with phase segments, and the frames.tsv beside it (or in the same
    run folder)."""
    runs = []
    for p in paths:
        p = Path(p)
        logs = [p] if p.is_file() else sorted(p.rglob("radical.log"))
        for log in logs:
            text = log.read_text(encoding="utf-8", errors="replace")
            if "cut=phases" not in text:
                continue
            d = log.parent
            tsv = next((c for c in (d / "frames.tsv", d.parent / "frames.tsv") if c.is_file()), None)
            if tsv is None:
                found = sorted(d.rglob("frames.tsv"))
                tsv = found[0] if found else None
            runs.append({"dir": d, "log": log, "tsv": tsv, "text": text})
    return runs


def parse_segments(text):
    segs = []
    for line in text.splitlines():
        m = SEG_RE.search(line)
        if not m or "cut=phases" not in m.group(1):
            continue
        kv = dict(t.split("=", 1) for t in m.group(1).split() if "=" in t)
        lo, hi = (int(x) for x in kv["frames"].split("-"))
        kv["lo"], kv["hi"] = lo, hi
        segs.append(kv)
    return segs


def run_scene(text):
    m = re.search(r"RUB_BENCH_FIGHT init scene=(\S+)", text)
    return m.group(1) if m else "?"


def quantile(v, q):
    if not v:
        return 0.0
    s = sorted(v)
    return s[int(q * (len(s) - 1) + 0.5)]


def phase_metrics(fr, rows, lo, hi):
    sel = [r for r in rows if lo <= int(r["frame"]) < hi]
    if not sel:
        return None
    st = fr.stutter(sel)
    col = st["interval_col"]
    secs = sum(r[col] for r in sel) / 1000.0
    gw = [r.get("gpu_wait_ms", 0.0) for r in sel]
    cpu = [max(0.0, r.get("work_ms", 0.0) - r.get("gpu_wait_ms", 0.0)) for r in sel]
    m = {
        "frames": len(sel), "seconds": secs, "fps": len(sel) / secs if secs > 0 else 0.0,
        "dropped_per_min": st["dropped_per_min"], "dropped_source": st["dropped_source"], "low1": st["low1_fps"],
        "p99": st["frame_p99"], "max": st["frame_max"], "shown_max": st["shown_max_ms"],
        "gpu_p50": quantile(gw, 0.5), "gpu_p90": quantile(gw, 0.9), "cpu_p50": quantile(cpu, 0.5),
        "has_gpu": "gpu_wait_ms" in sel[0],
    }
    m["misses"] = m["dropped_per_min"] > 30.0
    # GPU-bound: the frames that missed the vblank spent more of their time waiting for the display queue than working.
    # (At 60 fps every frame waits out its slack too, so the whole phase's gpu_wait says nothing.)
    slow = [r for r in sel if r[col] > 1.25 * VBLANK_MS]
    m["slow_gpu_p50"] = quantile([r.get("gpu_wait_ms", 0.0) for r in slow], 0.5)
    m["slow_cpu_p50"] = quantile([max(0.0, r.get("work_ms", 0.0) - r.get("gpu_wait_ms", 0.0)) for r in slow], 0.5)
    m["gpu_bound"] = bool(m["misses"] and m["has_gpu"] and slow and m["slow_gpu_p50"] >= m["slow_cpu_p50"])
    return m


def summarize(paths):
    fr = frames_module()
    out = []
    for run in find_runs(paths):
        if run["tsv"] is None:
            print(f"{run['dir']}: no frames.tsv", file=sys.stderr)
            continue
        rows = fr.read(str(run["tsv"]))
        segs = parse_segments(run["text"])
        fight = {"scene": run_scene(run["text"]), "dir": str(run["dir"]), "phases": [],
                 "complete": "RUB_PERF_PHASES" in run["text"]}
        for s in segs:
            m = phase_metrics(fr, rows, s["lo"], s["hi"])
            if m is None:
                continue
            m.update(kind=s.get("kind"), phase=s.get("phase"), of=s.get("of"), range=s.get("range"),
                     state=s.get("state"), lo=s["lo"], hi=s["hi"], game_s=float(s.get("game_s", 0)))
            fight["phases"].append(m)
        ph = [p for p in fight["phases"] if p["kind"] == "phase"]
        if ph:
            worst = max(ph, key=lambda p: (p["dropped_per_min"], -p["fps"]))
            fight["worst"] = worst["phase"]
            fight["verdict"] = "misses 60" if worst["misses"] else "60"
        out.append(fight)
    return out


def fmt_fight_table(fights):
    lines = ["| Fight | Phase | Boss state | HP range | Frames | Seconds | fps | Dropped / min | 1% low | `frame_ms` p99 | "
             "Longest (`frame_ms` / on screen) | `gpu_wait` p50 / p90 | Own work p50 | |",
             "|---|---|---|---|---|---:|---:|---:|---:|---:|---|---|---:|---|"]
    for f in fights:
        for p in f["phases"]:
            name = p["phase"] + (" (worst)" if p["phase"] == f.get("worst") else "")
            if p["kind"] != "phase":
                name = p["phase"] + f" ({p['kind']})"
            shown = f" / {p['shown_max']:.1f}" if p["shown_max"] is not None else ""
            flag = "GPU-bound" if p["gpu_bound"] else ("misses 60" if p["misses"] else "")
            gpu = f"{p['gpu_p50']:.2f} / {p['gpu_p90']:.2f}" if p["has_gpu"] else "-"
            lines.append(f"| `{f['scene']}` | {name} | {p['state']} | {p['range']} | {p['lo']}-{p['hi']} | "
                         f"{p['seconds']:.1f} | {p['fps']:.2f} | {p['dropped_per_min']:.1f} | {p['low1']:.1f} | "
                         f"{p['p99']:.1f} | {p['max']:.1f}{shown} | {gpu} | {p['cpu_p50']:.2f} | {flag} |")
    return "\n".join(lines)


def fmt_verdicts(fights):
    lines = ["| Fight | Phases | Worst phase | Its fps | Its dropped / min | Its p99 (ms) | Its longest (ms) | "
             "Its `gpu_wait` p50 / p90 | Verdict |", "|---|---:|---|---:|---:|---:|---:|---|---|"]
    def key(f):
        w = next((p for p in f["phases"] if p["phase"] == f.get("worst") and p["kind"] == "phase"), None)
        return -(w["dropped_per_min"] if w else 0)
    for f in sorted(fights, key=key):
        w = next((p for p in f["phases"] if p["phase"] == f.get("worst") and p["kind"] == "phase"), None)
        n = sum(1 for p in f["phases"] if p["kind"] == "phase")
        if not w:
            lines.append(f"| `{f['scene']}` | {n} | - | | | | | | no phase measured |")
            continue
        verdict = "GPU-bound" if w["gpu_bound"] else ("misses 60" if w["misses"] else "60")
        if not f["complete"]:
            verdict += " (run incomplete)"
        gpu = f"{w['gpu_p50']:.2f} / {w['gpu_p90']:.2f}" if w["has_gpu"] else "-"
        lines.append(f"| `{f['scene']}` | {n} | {w['phase']} {w['state']} {w['range']} | {w['fps']:.2f} | "
                     f"{w['dropped_per_min']:.1f} | {w['p99']:.1f} | {w['max']:.1f} | {gpu} | {verdict} |")
    return "\n".join(lines)


def cmd_summary(a):
    fights = summarize(a.runs)
    if a.json:
        Path(a.json).write_text(json.dumps(fights, indent=1, default=str) + "\n", encoding="utf-8")
    print(fmt_verdicts(fights))
    print()
    print(fmt_fight_table(fights))
    return 0


# ---- inventory: what a scene can draw ------------------------------------------------------------------------------

def data_dir(game):
    g = Path(game)
    if (g / "globalgamemanagers").is_file():
        return g
    cands = [c for c in g.glob("*_Data") if (c / "globalgamemanagers").is_file()]
    if not cands:
        sys.exit(f"{game}: no *_Data folder with globalgamemanagers")
    return cands[0]


def default_game():
    import locate
    return locate.default_game()


def _load(data, name):
    import UnityPy
    env = UnityPy.load(str(Path(data) / name))
    sf = [f for f in env.files.values() if hasattr(f, "objects")][0]
    return env, sf, [os.path.basename(e.path).lower() for e in sf.externals]


def scene_names(data):
    env, sf, _ = _load(data, "globalgamemanagers")
    for o in env.objects:
        if o.assets_file is sf and o.type.name == "BuildSettings":
            return [Path(s).stem for s in o.read_typetree()["scenes"]]
    sys.exit("no BuildSettings in globalgamemanagers")


def _pptrs(v, out):
    if isinstance(v, dict):
        if "m_FileID" in v and "m_PathID" in v and len(v) == 2:
            out.append((v["m_FileID"], v["m_PathID"]))
            return
        for x in v.values():
            _pptrs(x, out)
    elif isinstance(v, list):
        for x in v:
            _pptrs(x, out)


class Graph:
    """Per-file object scans, cached as JSON: each object's type, name and references."""

    def __init__(self, data, cache):
        self.data = Path(data)
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.files = {}
        self.pids = {}
        self.real = {n.lower(): n for n in os.listdir(self.data)
                     if (self.data / n).is_file() and not n.endswith(SKIP_FILES)}

    def pid_set(self, lname):
        if lname not in self.pids:
            name = self.real.get(lname)
            if name is None:
                self.pids[lname] = set()
            else:
                f = self.file(lname)
                self.pids[lname] = {int(k) for k in f["obj"]} if f else set()
        return self.pids[lname]

    def file(self, lname):
        if lname in self.files:
            return self.files[lname]
        name = self.real.get(lname)
        if name is None:
            self.files[lname] = None
            return None
        st = (self.data / name).stat()
        cp = self.cache / (name + ".json")
        if cp.is_file():
            try:
                d = json.loads(cp.read_text(encoding="utf-8"))
                if d.get("size") == st.st_size and d.get("mtime") == int(st.st_mtime):
                    self.files[lname] = d
                    return d
            except ValueError:
                pass
        d = self.scan(name)
        d["size"], d["mtime"] = st.st_size, int(st.st_mtime)
        cp.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
        self.files[lname] = d
        return d

    def scan(self, name):
        print(f"  scanning {name} ...", file=sys.stderr, flush=True)
        env, sf, ext = _load(self.data, name)
        lname = name.lower()

        def ref(fid, pid):
            if not pid or fid < 0 or fid > len(ext):
                return None
            return [lname if fid == 0 else ext[fid - 1], pid]

        objs = {}
        mbs = []
        for o in env.objects:
            if o.assets_file is not sf:
                continue
            t = o.type.name
            rec = {"t": t}
            edges = []
            try:
                if t == "GameObject":
                    d = o.read_typetree()
                    rec["n"] = d["m_Name"]
                    for c in d["m_Component"]:
                        p = c.get("component", c) if isinstance(c, dict) else c
                        edges.append(ref(p["m_FileID"], p["m_PathID"]))
                elif t in ("Transform", "RectTransform"):
                    d = o.read_typetree()
                    edges += [ref(c["m_FileID"], c["m_PathID"]) for c in d["m_Children"]]
                    edges.append(ref(d["m_GameObject"]["m_FileID"], d["m_GameObject"]["m_PathID"]))
                elif t in RENDERERS:
                    d = o.read_typetree()
                    rec["go"] = ref(d["m_GameObject"]["m_FileID"], d["m_GameObject"]["m_PathID"])
                    rec["mats"] = [ref(m["m_FileID"], m["m_PathID"]) for m in d.get("m_Materials", [])]
                    edges += rec["mats"]
                    edges.append(rec["go"])
                elif t == "Material":
                    d = o.read_typetree()
                    rec["n"] = d["m_Name"]
                    rec["sh"] = ref(d["m_Shader"]["m_FileID"], d["m_Shader"]["m_PathID"])
                    edges.append(rec["sh"])
                elif t == "Shader":
                    d = o.read_typetree()
                    rec["n"] = d["m_ParsedForm"]["m_Name"]
                elif t in ("ParticleSystem", "Animator", "AnimatorController", "AnimatorOverrideController",
                           "PlayableDirector", "Canvas", "SpriteMask"):
                    d = o.read_typetree()
                    refs = []
                    _pptrs(d, refs)
                    edges += [ref(f, p) for f, p in refs]
                    if "m_GameObject" in d:
                        rec["go"] = ref(d["m_GameObject"]["m_FileID"], d["m_GameObject"]["m_PathID"])
                    if t == "AnimatorController":
                        rec["n"] = d.get("m_Name", "")
                elif t == "AnimationClip":
                    d = o.read_typetree()
                    refs = []
                    _pptrs(d.get("m_ClipBindingConstant", {}).get("pptrCurveMapping", []), refs)
                    edges += [ref(f, p) for f, p in refs]
                elif t == "MonoBehaviour":
                    raw = bytes(o.get_raw_data())
                    rec["go"] = ref(*struct.unpack_from("<iq", raw, 0))
                    n = struct.unpack_from("<i", raw, 28)[0]
                    if 0 <= n < len(raw):
                        rec["n"] = raw[32:32 + n].decode("utf-8", "replace")
                        mbs.append((o.path_id, rec, raw, 32 + n + (-n) % 4))
                    edges.append(rec["go"])
                elif t in ("CanvasRenderer", "Rigidbody2D") or t.endswith("Collider2D"):
                    pass
                else:
                    pass
            except Exception as e:  # noqa: BLE001 - a type UnityPy can't read is left as a leaf
                rec["err"] = str(e)[:80]
            rec["e"] = [e for e in edges if e]
            objs[str(o.path_id)] = rec
        self.pids[lname] = {int(k) for k in objs}
        # MonoBehaviours' references: (i32 file ID, i64 path ID) at 4-byte alignment that name an object there.
        for pid, rec, raw, start in mbs:
            found = set()
            for i in range(start, len(raw) - 11, 4):
                fid, p = struct.unpack_from("<iq", raw, i)
                if p == 0 or fid < 0 or fid > len(ext):
                    continue
                f = lname if fid == 0 else ext[fid - 1]
                if p in (self.pids[lname] if fid == 0 else self.pid_set(f)):
                    found.add((f, p))
            rec["e"] += [list(x) for x in sorted(found)]
        return {"name": name, "ext": ext, "obj": objs}

    def get(self, key):
        f = self.file(key[0])
        return f["obj"].get(str(key[1])) if f else None


def inventory(scene, game=None):
    data = data_dir(game or default_game())
    names = scene_names(data)
    if scene not in names:
        sys.exit(f"{scene}: not in the build's scenes")
    level = f"level{names.index(scene)}"
    g = Graph(data, REPO / "work" / "bench-phases" / "graph")
    root = g.file(level)
    # Breadth first from the scene's own objects, so each object's parent is a shortest way to it (`--why`).
    parent = {(level, int(k)): None for k in root["obj"]}
    queue = collections.deque(parent)
    while queue:
        k = queue.popleft()
        rec = g.get(k)
        if not rec:
            continue
        for e in rec.get("e", []):
            t = (e[0], int(e[1]))
            if t not in parent:
                parent[t] = k
                queue.append(t)
    seen = set(parent)
    shaders, materials, particles = {}, {}, {}
    by_renderer = set()
    for k in seen:
        rec = g.get(k)
        if not rec:
            continue
        t = rec["t"]
        if t in RENDERERS:
            go = g.get(tuple(rec["go"])) if rec.get("go") else None
            go_name = go.get("n", "?") if go else "?"
            if t == "ParticleSystemRenderer":
                particles.setdefault(go_name, set()).add(k[0])
            for m in rec.get("mats", []):
                if m:
                    by_renderer.add((m[0], int(m[1])))
    for k in seen:
        rec = g.get(k)
        if not rec or rec["t"] != "Material":
            continue
        sh = g.get(tuple(rec["sh"])) if rec.get("sh") else None
        # A shader in Unity's built-in resources (no file in the data folder): Unity's own, not a game effect.
        sname = sh.get("n", "?") if sh else (f"(built-in {rec['sh'][1]})" if rec.get("sh") else "(none)")
        mname = rec.get("n", "?")
        entry = materials.setdefault(mname, {"shader": sname, "renderer": False, "files": set()})
        entry["renderer"] |= k in by_renderer
        entry["files"].add(k[0])
        s = shaders.setdefault(sname, {"materials": set(), "renderer": False})
        s["materials"].add(mname)
        s["renderer"] |= k in by_renderer
    return {"scene": scene, "level": level, "objects": len(seen), "shaders": shaders, "materials": materials,
            "particles": particles, "graph": g, "parent": parent}


def label(g, k):
    rec = g.get(k)
    if not rec:
        return f"{k[0]}:{k[1]}"
    n = rec.get("n")
    if not n and rec.get("go"):
        go = g.get(tuple(rec["go"]))
        n = go.get("n") if go else None
    return f"{rec['t']} {n or '?'} ({k[0]})"


def hierarchy_path(g, k):
    """A scene object's place in the scene's hierarchy: its GameObject's path from the root (Transforms' children)."""
    f = g.file(k[0])
    if not f:
        return None
    if "_up" not in f:
        up, tr_of = {}, {}
        for pid, rec in f["obj"].items():
            if rec["t"] in ("Transform", "RectTransform"):
                es = [tuple(e) for e in rec.get("e", [])]
                kids = [e for e in es if (g.get(e) or {}).get("t") in ("Transform", "RectTransform")]
                gos = [e for e in es if (g.get(e) or {}).get("t") == "GameObject"]
                for c in kids:
                    up[c] = (k[0], int(pid))
                if gos:
                    tr_of[gos[0]] = (k[0], int(pid))
        go_of = {v: kk for kk, v in tr_of.items()}
        f["_up"], f["_tr_of"], f["_go_of"] = up, tr_of, go_of
    rec = g.get(k)
    go = tuple(rec["go"]) if rec and rec.get("go") else (k if rec and rec["t"] == "GameObject" else None)
    if go is None:
        return None
    names = []
    t = f["_tr_of"].get(go)
    while t is not None and len(names) < 30:
        gk = f["_go_of"].get(t)
        names.append((g.get(gk) or {}).get("n", "?") if gk else "?")
        t = f["_up"].get(t)
    return "/".join(reversed(names))


def why(inv, name, fight_only=False):
    """The chains of references from the scene to the objects called `name` (a material, a shader, a GameObject or a
    script's object): which prefab or script brings it in. fight_only: the shortest chains that don't go through a
    scene object PATH_RULES set aside (an intro cutscene, a test object)."""
    g, parent = inv["graph"], inv["parent"]
    if fight_only:
        relevant_reach(inv)
        parent = inv["relevant_parent"]
    out = []
    for k in parent:
        rec = g.get(k)
        if not rec or rec.get("n") != name:
            continue
        chain = []
        c = k
        while c is not None and len(chain) < 40:
            chain.append(label(g, c))
            first = c
            c = parent[c]
        path = hierarchy_path(g, first)
        if path:
            chain.append(f"scene object {path}")
        out.append(list(reversed(chain)))
    return out


def cmd_inventory(a):
    inv = inventory(a.scene, a.game)
    if a.why:
        chains = why(inv, a.why, fight_only=not a.all_chains)
        if not chains:
            print(f"{a.scene}: nothing called {a.why!r} reached")
        for ch in chains[: a.max_chains]:
            print("\n  -> ".join(ch))
            print()
        return 0
    print(f"{inv['scene']} ({inv['level']}): {inv['objects']} objects reached; {len(inv['shaders'])} shaders, "
          f"{len(inv['materials'])} materials, {len(inv['particles'])} particle systems")
    for s, v in sorted(inv["shaders"].items()):
        print(f"  shader {s}: {len(v['materials'])} materials{'' if v['renderer'] else ' (script-only)'}")
    return 0


# ---- coverage --------------------------------------------------------------------------------------------------------

# Content the bench doesn't measure on purpose. A hole is known-ignorable when every chain of references from the scene
# to it (`inventory --why`) starts at a scene object whose hierarchy path matches one of PATH_RULES, or when its name
# matches a NAME_RULES entry for the scene. Anything else stays a hole.
PATH_RULES = [
    (r"(^\[Cutscene\]/[^/]*Appear|/[^/]*Appear[^/]*Cut[sS]cene(/|$))", "intro"),
    (r"/BossName(/|$)", "boss-name"),
    (r"^\[Cutscene\]/", "cutscene"),
    (r"SecondRun", "second-run"),
    (r"^(Test|OldThings)/", "test-objects"),
    (r"^\[LevelProcess\]/Execution/", "level-end"),
]
# (scene regex, kind: shader|material|particle, name regex, reason key)
NAME_RULES = [
    (r".", "material", r"^Fire(Screen)?_Normal$", "fire-default"),
    (r".", "material", r"^(SILVER|NotJamOldStyle11|fusion-pixel-12px-monospaced-ko) SDF Material$", "font-fallback"),
    (r".", "material", r"^(Cubic_11_1|Butler_Black SDF) Material$", "world-text"),
]
REASONS = {
    "intro": "only in the boss's intro cutscene ([Cutscene]/*Appear*, <boss>/*Appear*Cutscene), which the bench skips "
             "(it plays once, before the fight)",
    "boss-name": "the boss-name title of the intro, drawn before the first window",
    "cutscene": "only in the level's own cutscenes around the fight ([Cutscene]/: their dummy boss and player, the "
                "intro, the exit after the boss's death)",
    "second-run": "only in a second run (New Game+, *_SecondRun objects), which the bench doesn't play",
    "test-objects": "the scene's test and leftover objects (Test/, OldThings/), not part of the fight",
    "level-end": "the level's ending after the execution ([LevelProcess]/Execution/: the return point, the "
                 "challenge-win point), after the death segment",
    "fire-default": "the Combustion debuff's default material: the first fire that lands swaps in its fire type's "
                    "material (Combustion_Debuff.AddCombusion), the same Shader Graphs/Fire; the bench's fire (the "
                    "BloodFire talisman) draws Fire_Blood",
    "font-fallback": "a TextMeshPro fallback font of Cubic_11_1: it draws only glyphs the dialogue font lacks (other "
                     "languages); the bench runs in English",
    "world-text": "TextMeshPro world text around the fight: the dialogue boxes (Cubic_11_1) and the intro's boss-name "
                  "title (Butler_Black); a fight's own dialogue is in its windows when it has one",
    "outside": "reached only through scene objects the rules above set aside",
}


def fmt_reasons():
    return "Known, not holes:\n" + "\n".join(f"- {k}: {v}" for k, v in REASONS.items()) + "\n"


def relevant_reach(inv):
    """The objects the scene reaches without going through a scene object that PATH_RULES set aside (an intro
    cutscene, the boss-name title): what the fight itself can draw. Cached on the inventory."""
    if "relevant" in inv:
        return inv["relevant"]
    g, parent = inv["graph"], inv["parent"]
    level = inv["level"]
    ignored = {}

    def ignore(k):
        if k[0] != level:
            return None
        if k not in ignored:
            path = hierarchy_path(g, k)
            ignored[k] = next((r for rx, r in PATH_RULES if path and re.search(rx, path)), None)
        return ignored[k]

    rparent = {k: None for k in parent if k[0] == level and not ignore(k)}
    queue = collections.deque(rparent)
    while queue:
        k = queue.popleft()
        rec = g.get(k)
        if not rec:
            continue
        for e in rec.get("e", []):
            t = (e[0], int(e[1]))
            if t in rparent or ignore(t):
                continue
            rparent[t] = k
            queue.append(t)
    seen = set(rparent)
    inv["relevant"] = seen
    inv["relevant_parent"] = rparent
    inv["ignored_reason"] = ignored
    return seen


def known_reason(inv, scene, kind, name, names_for_shader=None):
    for sc, k, rx, reason in NAME_RULES:
        if k == kind and re.search(sc, scene) and re.search(rx, name):
            return reason
    if kind == "shader":
        reasons = [known_reason(inv, scene, "material", m) for m in names_for_shader or []]
        if reasons and all(reasons):
            return "+".join(sorted(set("+".join(reasons).split("+"))))
        return None
    g, parent = inv["graph"], inv["parent"]
    reach = relevant_reach(inv)
    keys = [k for k in parent if (g.get(k) or {}).get("n") == name]
    if not keys or any(k in reach for k in keys):
        return None
    # Set aside: name the rule on the shortest way to it.
    reasons = set()
    for k in keys:
        c = k
        while parent.get(c) is not None:
            c = parent[c]
        r = inv["ignored_reason"].get(c)
        if r is None:
            path = hierarchy_path(g, c)
            r = next((rr for rx, rr in PATH_RULES if path and re.search(rx, path)), None)
        reasons.add(r or "outside")
    return "+".join(sorted(reasons))


def clean_name(n):
    """A renderer's or material's name without the " (Instance)" / "(Clone)" suffixes Unity adds to copies."""
    n = n.strip()
    while True:
        for suffix in ("(Instance)", "(Clone)"):
            if n.endswith(suffix):
                n = n[: -len(suffix)].strip()
                break
        else:
            return n


def read_draw_log(path):
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            v = line.rstrip("\n").split("\t")
            if len(v) != len(header):
                continue
            r = dict(zip(header, v))
            r["ranges_l"] = []
            for part in r["ranges"].split(","):
                if not part:
                    continue
                a_, _, b_ = part.partition("-")
                r["ranges_l"].append((int(a_), int(b_ or a_)))
            rows.append(r)
    return rows


def drawn_in(rows, windows):
    def hit(r):
        return any(a <= hi and b >= lo for a, b in r["ranges_l"] for lo, hi in windows)
    return [r for r in rows if hit(r)]


def coverage(run, game=None, show_all=False):
    scene = run_scene(run["text"])
    dl = next((c for c in (run["dir"] / "draw-log.tsv", run["dir"].parent / "draw-log.tsv") if c.is_file()), None)
    if dl is None:
        found = sorted(run["dir"].rglob("draw-log.tsv"))
        dl = found[0] if found else None
    if dl is None:
        return {"scene": scene, "error": "no draw-log.tsv (run with RADICAL_DRAW_LOG=1)"}
    segs = parse_segments(run["text"])
    windows = [(s["lo"], s["hi"]) for s in segs]
    rows = read_draw_log(dl)
    drawn = drawn_in(rows, windows) if windows else []
    d_shaders = {r["shader"] for r in drawn}
    d_mats = {clean_name(r["material"]) for r in drawn}
    d_parts = {clean_name(r["object"]) for r in drawn if r["kind"] == "particles"}
    ever_shaders = {r["shader"] for r in rows}
    inv = inventory(scene, game)
    holes_sh = sorted(s for s, v in inv["shaders"].items()
                      if s not in d_shaders and not s.startswith("(") and (v["renderer"] or show_all))
    holes_mat = sorted(m for m, v in inv["materials"].items() if m not in d_mats and (v["renderer"] or show_all))
    holes_ps = sorted(p for p in inv["particles"] if clean_name(p) not in d_parts)
    known = {}
    for sname in holes_sh:
        r = known_reason(inv, scene, "shader", sname, sorted(inv["shaders"][sname]["materials"]))
        if r:
            known[("shader", sname)] = r
    for m in holes_mat:
        r = known_reason(inv, scene, "material", m)
        if r:
            known[("material", m)] = r
    for p in holes_ps:
        r = known_reason(inv, scene, "particle", p)
        if r:
            known[("particle", p)] = r
    holes_sh = [x for x in holes_sh if ("shader", x) not in known]
    holes_mat = [x for x in holes_mat if ("material", x) not in known]
    holes_ps = [x for x in holes_ps if ("particle", x) not in known]
    return {
        "known": known,
        "scene": scene, "windows": windows, "inv": inv, "drawn_rows": len(drawn), "holes_shaders": holes_sh,
        "holes_materials": holes_mat, "holes_particles": holes_ps,
        "shader_counts": (len(inv["shaders"]), len([s for s in inv["shaders"] if s in d_shaders])),
        "material_counts": (len(inv["materials"]), len([m for m in inv["materials"] if m in d_mats])),
        "particle_counts": (len(inv["particles"]), len([p for p in inv["particles"] if clean_name(p) in d_parts])),
        "outside_windows": sorted(s for s in ever_shaders - d_shaders if s in inv["shaders"]),
    }


def fmt_coverage(c):
    if "error" in c:
        return f"## {c['scene']}\n{c['error']}\n"
    inv = c["inv"]
    out = [f"## {c['scene']}",
           f"bench windows {len(c['windows'])} ({', '.join(f'{a}-{b}' for a, b in c['windows'])}); the scene reaches "
           f"{inv['objects']} objects. Drawn in the windows: shaders {c['shader_counts'][1]}/{c['shader_counts'][0]}, "
           f"materials {c['material_counts'][1]}/{c['material_counts'][0]}, particle systems "
           f"{c['particle_counts'][1]}/{c['particle_counts'][0]}."]
    for s in c["holes_shaders"]:
        mats = sorted(inv["shaders"][s]["materials"])
        late = " (drawn outside the windows)" if s in c["outside_windows"] else ""
        out.append(f"- shader `{s}`: never benched{late}; materials {', '.join(mats[:6])}{' ...' if len(mats) > 6 else ''}")
    if c["holes_materials"]:
        out.append(f"- materials never benched ({len(c['holes_materials'])}): " + ", ".join(c["holes_materials"]))
    if c["holes_particles"]:
        out.append(f"- particle systems never benched ({len(c['holes_particles'])}): " + ", ".join(c["holes_particles"]))
    if c.get("known"):
        by_reason = collections.defaultdict(list)
        for (kind, name), reason in sorted(c["known"].items()):
            by_reason[reason].append(f"{kind} {name}")
        out.append(f"- known, not holes ({len(c['known'])}; reasons below):")
        for reason, items in sorted(by_reason.items()):
            out.append(f"  - {reason}: " + ", ".join(items))
    return "\n".join(out) + "\n"


def cmd_coverage(a):
    runs = find_runs(a.runs)
    if not runs:
        print("no phase-bench runs found", file=sys.stderr)
        return 1
    results = [coverage(r, a.game, a.all) for r in runs]
    if a.json:
        dump = [dict(c, inv={k: v for k, v in c["inv"].items() if k not in ("graph", "parent", "relevant", "relevant_parent", "ignored_reason")},
                     known=[[k[0], k[1], r] for k, r in sorted(c["known"].items())]) if "inv" in c else c
                for c in results]
        Path(a.json).write_text(json.dumps(dump, indent=1, default=lambda o: sorted(o) if isinstance(o, set) else str(o)) + "\n",
                                encoding="utf-8")
    for c in results:
        print(fmt_coverage(c))
    print(fmt_reasons())
    return 0


# ---- pc ----------------------------------------------------------------------------------------------------------------

def cmd_pc(a):
    import locate
    radical = locate.radical(exe=False)
    exe = Path(a.radical_exe) if a.radical_exe else radical / "build" / "radical.exe"
    ga = Path(a.game_assembly) if a.game_assembly else REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll"
    schemas = Path(a.schemas) if a.schemas else None
    if schemas is None:
        for cand in (radical / "work" / "typetrees", Path(os.environ.get("USERPROFILE", "")) / ".t3" / "projects" / "radical" / "work" / "typetrees"):
            if (cand / "6000.3.23f1.bin").is_file():
                schemas = cand
                break
    for p, what in ((exe, "radical.exe"), (ga, "GameAssembly.dll")):
        if not p.is_file():
            sys.exit(f"{p}: no {what}")
    if schemas is None:
        sys.exit("no typetree schemas: pass --schemas")
    game = Path(a.game or default_game())
    out = Path(a.out).resolve()
    scenes = a.scenes or FIGHTS
    staged = {"RUBINITE_FMOD_EVENTS": REPO / "work" / "fmod" / "events.json",
              "RUBINITE_SPRITESKIN": REPO / "work" / "spriteskin", "RUBINITE_VIDEO": REPO / "work" / "video"}
    for scene in scenes:
        d = out / scene
        d.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("RADICAL_")}
        env.update(RADICAL_WINDOW="hidden", RADICAL_AUDIO="null", RADICAL_FIXED_DT="50",
                   RADICAL_SYSTEM_LANGUAGE="English", RADICAL_DRAW_LOG="1",
                   RADICAL_GAME_BENCH_SCENE=scene, RADICAL_GAME_BENCH_PHASES=f"{a.seconds:g}:{a.transition:g}")
        for k, v in staged.items():
            if v.exists():
                env[k] = str(v)
        for kv in a.env or []:
            k, _, v = kv.partition("=")
            env[k] = v
        if scene in PAD_SCRIPTS:
            src = REPO / "tools" / "reference-capture" / "routes" / "bench" / f"{scene}.txt"
            script = d / "input.txt"
            script.write_text('frame -1 connect joystick1 "PS Vita"\n' + src.read_text(encoding="utf-8"), encoding="utf-8")
            env["RADICAL_INPUT_SCRIPT"] = str(script)
        cmd = [str(exe), "--game", str(game), "--game-assembly", str(ga), "--work", str(d / "work"),
               "--schemas", str(schemas), "--frames", str(a.frames)]
        print(f"== {scene}", flush=True)
        with open(d / "stdout.txt", "wb") as so:
            rc = subprocess.run(cmd, cwd=d, env=env, stdout=so, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
                                timeout=a.timeout).returncode
        print(f"   exit {rc}", flush=True)
    fights = summarize([out])
    print(fmt_verdicts(fights))
    print()
    print(fmt_fight_table(fights))
    print()
    for r in find_runs([out]):
        print(fmt_coverage(coverage(r, str(game))))
    print(fmt_reasons())
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summary")
    s.add_argument("runs", nargs="+")
    s.add_argument("--json")
    s.set_defaults(fn=cmd_summary)
    s = sub.add_parser("inventory")
    s.add_argument("scene")
    s.add_argument("--game")
    s.add_argument("--why", help="print the chains of references from the scene to the objects of this name")
    s.add_argument("--max-chains", type=int, default=3)
    s.add_argument("--all-chains", action="store_true",
                   help="--why through every scene object, the ones the known rules set aside too")
    s.set_defaults(fn=cmd_inventory)
    s = sub.add_parser("coverage")
    s.add_argument("runs", nargs="+")
    s.add_argument("--game")
    s.add_argument("--all", action="store_true", help="also list materials and shaders only scripts name")
    s.add_argument("--json")
    s.set_defaults(fn=cmd_coverage)
    s = sub.add_parser("pc")
    s.add_argument("scenes", nargs="*")
    s.add_argument("--game")
    s.add_argument("--out", default=str(REPO / "work" / "bench-phases" / "pc"))
    s.add_argument("--seconds", type=float, default=30.0, help="game seconds a phase (default 30)")
    s.add_argument("--transition", type=float, default=5.0)
    s.add_argument("--frames", type=int, default=30000)
    s.add_argument("--timeout", type=int, default=3600)
    s.add_argument("--env", action="append", metavar="K=V", help="extra environment for the runs (repeatable)")
    s.add_argument("--radical-exe")
    s.add_argument("--game-assembly")
    s.add_argument("--schemas")
    s.set_defaults(fn=cmd_pc)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
