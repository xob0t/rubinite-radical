"""Which of Rubinite's readable Texture2Ds the game can read on the CPU, from its data: writes
tools/textures/readable_allowlist.json, whose "approved" list build_pack.py substitutes (docs/vita.md, "Readable
textures").

    RADICAL_ROOT=<radical> python -I tools/textures/readable_audit.py [--game "<Rubinite folder>"] [--jobs 2]
                                                                     [--out tools/textures/readable_allowlist.json]

The readers come from an audit of the game's IL (every assembly in Managed/ but Unity's own and the BCL, plus
UnityEngine.UI; docs/vita.md has the list). Only these can read a shipped texture's pixels:
- ShapeTextureFollowSprite.LateUpdate and Combustion_Debuff.LateUpdate hand a SpriteRenderer's sprite.texture to its
  ParticleSystem's shape (shape.texture) when the texture is readable. Unity's particle system samples a shape texture
  on the CPU at each emission. The renderer is ShapeTextureFollowSprite's particle system's shape.spriteRenderer, or
  Combustion_Debuff's userSR (its first serialized field).
- A ParticleSystem whose serialized shape module names a texture (m_Texture).
- TMP_FontAsset atlases: a dynamic font asset writes its atlas on the CPU (FontEngine.TryAddGlyphToTexture). Its
  population mode isn't parsed here, so every readable texture a font asset references counts as read.
Nothing else in that code reads an asset texture's pixels. The other pixel calls work on textures the code makes
(Mirror's ReadPixels, AmplifyColor's and XPostProcessing's LUTs and noise, the post-processing stack). Some are dead or
debug code: AllIn1Shader.CreateNormalMap has no caller, and the bug reporter and the MCP and Discord helpers aren't on
any game path. Image.IsRaycastLocationValid reads a sprite only when alphaHitTestMinimumThreshold is set, and nothing
sets it.

What a renderer can show is taken broadly. A reader marks every readable texture that anything under its renderer's
top-level GameObject can reference: sprites of SpriteRenderers, sprites the clips of its Animators (and their override
controllers) set, and textures or sprites named by its MonoBehaviours' fields (found as object references in their
raw bytes, so a script's sprite list counts too), following those MonoBehaviours' references to other MonoBehaviours
and ScriptableObjects, transitively. A boss's sheets are read when its Combustion_Debuff burns: they stay full.

What it can't see, and how it fails closed (each case is listed in the output's "unresolved"):
- A reader whose renderer the data doesn't name (a userSR or shape.spriteRenderer a script sets at run time): every
  readable texture under the reader's own top-level GameObject is kept. A reader on no GameObject approves nothing.
- Sprites a script hands a renderer at run time from somewhere else: a texture or sprite any MonoBehaviour or
  ScriptableObject field names, outside a reader's hierarchy, is kept (the audit can't tell where a script sends it),
  except uGUI's Image and RawImage, which only draw theirs.
- Sprites loaded by path: a texture or sprite in the Resources container (Resources.Load) is kept.
- Clips no Animator's controller plays (Timeline tracks, clips a script plays): their sprites' textures are kept.
- Calls the IL scan can't see, through UnityEvent persistent calls or reflection: a UnityEvent's object argument is a
  field reference of its MonoBehaviour, so the rules above keep it; a reflected call to a pixel reader is assumed not to
  exist (the scan found no reflection on Texture2D, Sprite or ParticleSystem members).
Every readable texture none of this reaches is approved.

Reads only the game folder. Takes about a minute with two processes.
"""

import argparse
import collections
import json
import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

READERS = ("ShapeTextureFollowSprite", "Combustion_Debuff")
FONT_ASSET = "TMP_FontAsset"
# Components that only draw the sprite they name (uGUI): their sprites are no script's to hand on.
DRAW_ONLY = ("Image", "RawImage")
SKIP = (".resS", ".resource", ".json", ".info", ".config")


def port_build_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("rubinite_port_build", REPO / "recovered" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def serialized_files(data_dir):
    return sorted(n for n in os.listdir(data_dir) if (Path(data_dir) / n).is_file() and not n.endswith(SKIP))


def _load(data_dir, name):
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / name))
    sf = [f for f in env.files.values() if hasattr(f, "objects")][0]
    return env, [os.path.basename(e.path).lower() for e in sf.externals]


def _ref(name, ext, fid, pid):
    """(lower-case file, path ID) of a PPtr, or None."""
    if not pid or fid < 0 or fid > len(ext):
        return None
    return (name.lower() if fid == 0 else ext[fid - 1], pid)


def _pptr(name, ext, p):
    return _ref(name, ext, p.get("m_FileID", 0), p.get("m_PathID", 0)) if isinstance(p, dict) else None


def _pptrs(v, out):
    if isinstance(v, dict):
        if set(v) == {"m_FileID", "m_PathID"}:
            out.append(v)
            return
        for x in v.values():
            _pptrs(x, out)
    elif isinstance(v, list):
        for x in v:
            _pptrs(x, out)


def scan_assets(job):
    """Pass 1 of one file: its readable textures, sprites (their textures), scripts (their class names), every
    MonoBehaviour's key, and the Resources container's objects (globalgamemanagers' ResourceManager)."""
    data_dir, name = job
    env, ext = _load(data_dir, name)
    readable, sprites, scripts, mb_keys, container = {}, {}, {}, set(), {}
    for o in env.objects:
        if o.assets_file.name != name:
            continue
        t, k = o.type.name, (name.lower(), o.path_id)
        if t == "Texture2D":
            tex = o.read()
            if tex.m_IsReadable:
                sd = tex.m_StreamData
                streamed = bool(sd and sd.size)
                readable[k] = {"file": name, "path_id": o.path_id, "name": tex.m_Name,
                               "size": sd.size if streamed else len(tex.image_data or b""), "inline": not streamed}
        elif t == "Sprite":
            d = o.read_typetree()
            sprites[k] = _pptr(name, ext, d["m_RD"]["texture"])
        elif t == "MonoScript":
            d = o.read_typetree()
            scripts[k] = d["m_ClassName"]
        elif t == "MonoBehaviour":
            mb_keys.add(k)
        elif t == "ResourceManager":
            for entry in o.read_typetree()["m_Container"]:
                path, ptr = (entry[0], entry[1]) if isinstance(entry, (list, tuple)) else (entry["first"], entry["second"])
                r = _pptr(name, ext, ptr)
                if r:
                    container[r] = path
    return readable, sprites, scripts, mb_keys, container


def scan_refs(job):
    """Pass 2 of one file: the hierarchy, renderers, particle systems, animators and the MonoBehaviours that matter."""
    data_dir, name, scripts, interesting, mb_keys = job
    env, ext = _load(data_dir, name)
    index = {e: i + 1 for i, e in enumerate(ext)}
    patterns = {}
    for keys, kind in ((mb_keys, "mb"), (interesting, "hit")):
        for f, pid in keys:
            fid = 0 if f == name.lower() else index.get(f)
            if fid is not None:
                patterns[struct.pack("<iq", fid, pid)] = (kind, (f, pid))
    out = {k: {} for k in ("name", "parent", "sr", "ps", "anim", "ctrl", "ovr", "clip")}
    out["mb"] = []
    for o in env.objects:
        if o.assets_file.name != name:
            continue
        t, k = o.type.name, (name.lower(), o.path_id)
        if t == "GameObject":
            out["name"][k] = o.read_typetree()["m_Name"]
        elif t in ("Transform", "RectTransform"):
            d = o.read_typetree()
            out["parent"][k] = (_pptr(name, ext, d["m_GameObject"]), _pptr(name, ext, d["m_Father"]))
        elif t == "SpriteRenderer":
            d = o.read_typetree()
            out["sr"][k] = (_pptr(name, ext, d["m_GameObject"]), _pptr(name, ext, d["m_Sprite"]))
        elif t == "ParticleSystem":
            d = o.read_typetree()
            s = d["ShapeModule"]
            out["ps"][k] = (_pptr(name, ext, d["m_GameObject"]), _pptr(name, ext, s.get("m_SpriteRenderer")),
                            _pptr(name, ext, s.get("m_Texture")))
        elif t == "Animator":
            d = o.read_typetree()
            out["anim"][k] = (_pptr(name, ext, d["m_GameObject"]), _pptr(name, ext, d["m_Controller"]))
        elif t == "AnimatorController":
            out["ctrl"][k] = [_pptr(name, ext, c) for c in o.read_typetree()["m_AnimationClips"]]
        elif t == "AnimatorOverrideController":
            d = o.read_typetree()
            out["ovr"][k] = (_pptr(name, ext, d["m_Controller"]),
                             [_pptr(name, ext, c["m_OverrideClip"]) for c in d["m_Clips"]])
        elif t == "AnimationClip":
            refs = []
            _pptrs(o.read_typetree().get("m_ClipBindingConstant", {}).get("pptrCurveMapping", []), refs)
            out["clip"][k] = [r for r in (_pptr(name, ext, p) for p in refs) if r in interesting]
        elif t == "MonoBehaviour":
            # The game's data has no type trees: the header is read by hand (m_GameObject, m_Enabled and its
            # alignment, m_Script, m_Name), and references in the fields as (i32 file ID, i64 path ID) at 4-byte
            # alignment, which may find more than there is, never less.
            raw = bytes(o.get_raw_data())
            go = _ref(name, ext, *struct.unpack_from("<iq", raw, 0))
            cls = scripts.get(_ref(name, ext, *struct.unpack_from("<iq", raw, 16)), "?")
            n = struct.unpack_from("<i", raw, 28)[0]
            fields = 32 + n + (-n) % 4
            found = [patterns[raw[i:i + 12]] for i in range(fields, len(raw) - 11, 4) if raw[i:i + 12] in patterns]
            hits = sorted({r for kind, r in found if kind == "hit"})
            mrefs = sorted({r for kind, r in found if kind == "mb" and r != k})
            rec = {"k": k, "cls": cls, "go": go, "hits": hits, "mrefs": mrefs}
            if cls == "Combustion_Debuff":
                rec["sr"] = _ref(name, ext, *struct.unpack_from("<iq", raw, fields))  # userSR
            if hits or mrefs or cls in READERS:
                out["mb"].append(rec)
    return out


def audit(data_dir, jobs=2, include_shape_readers=False):
    names = serialized_files(data_dir)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        first = list(pool.map(scan_assets, [(str(data_dir), n) for n in names]))
    readable, sprites, scripts, mb_keys, container = {}, {}, {}, set(), {}
    for r, s, c, m, res in first:
        readable.update(r)
        sprites.update(s)
        scripts.update(c)
        mb_keys |= m
        container.update(res)
    interesting = set(readable) | {k for k, tex in sprites.items() if tex in readable}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        second = list(pool.map(scan_refs, [(str(data_dir), n, scripts, interesting, mb_keys) for n in names]))
    g = {k: {} for k in ("name", "parent", "sr", "ps", "anim", "ctrl", "ovr", "clip")}
    mbs = []
    for s in second:
        for k in g:
            g[k].update(s[k])
        mbs += s["mb"]
    return resolve(readable, sprites, g, mbs, container, include_shape_readers=include_shape_readers)


def resolve(readable, sprites, g, mbs, container, include_shape_readers=True):
    """The audit's verdict from what the passes found: {"approved", "kept", "readers", "unresolved"}. `readable`:
    {key: entry}; `sprites`: {sprite key: texture key}; `g`: {"name", "parent", "sr", "ps", "anim", "ctrl", "ovr",
    "clip"} by object key; `mbs`: MonoBehaviour records ({"k", "cls", "go", "hits", "mrefs"}, "sr" for a
    Combustion_Debuff); `container`: {key: Resources path}. Keys are (lower-case file name, path ID).

    With `include_shape_readers=False`, ParticleSystem shape-texture readers (Combustion_Debuff,
    ShapeTextureFollowSprite, and serialized ShapeModule.m_Texture) do not keep textures readable: both scripts
    guard `shape.texture` with `texture.isReadable` (passing null when non-readable, matching rubinite-vita's
    RUB_SHAPE_TEXTURES=off) and Radical's ParticleSystem does not sample shape textures on the CPU. Only
    TMP_FontAsset atlases remain kept."""
    go_of_tr = {t: go for t, (go, _) in g["parent"].items()}
    parent = {go: go_of_tr.get(father) for go, father in g["parent"].values() if father}
    children = collections.defaultdict(list)
    for c, p in parent.items():
        if p:
            children[p].append(c)

    def top(x):
        for _ in range(100000):
            if not parent.get(x):
                return x
            x = parent[x]
        return x

    def under(x):
        out, stack = [], [x]
        while stack:
            y = stack.pop()
            out.append(y)
            stack += children.get(y, [])
        return out

    def texture(r):
        r = tuple(r)
        return r if r in readable else sprites.get(r) if sprites.get(r) in readable else None

    def clips(c, depth=0):
        if c in g["ctrl"]:
            return list(g["ctrl"][c])
        if c in g["ovr"] and depth < 8:
            base, over = g["ovr"][c]
            return clips(base, depth + 1) + list(over)
        return []

    by_key = {tuple(m["k"]): m for m in mbs}
    on_go = collections.defaultdict(list)
    for m in mbs:
        if m["go"]:
            on_go[tuple(m["go"])].append(m)

    def script_hits(start):
        """The texture references of the MonoBehaviours `start`, and of every MonoBehaviour or ScriptableObject they
        reference, transitively."""
        hits, seen, stack = set(), set(), list(start)
        while stack:
            m = stack.pop()
            if tuple(m["k"]) in seen:
                continue
            seen.add(tuple(m["k"]))
            hits |= {tuple(h) for h in m["hits"]}
            stack += [by_key[tuple(r)] for r in m.get("mrefs", ()) if tuple(r) in by_key]
        return hits

    refs = collections.defaultdict(set)
    for go, spr in g["sr"].values():
        if spr:
            refs[go].add(tuple(spr))
    played = set()
    for go, c in g["anim"].values():
        for cl in clips(c):
            played.add(cl)
            refs[go] |= {tuple(r) for r in g["clip"].get(cl, ())}

    kept, readers, unresolved = collections.defaultdict(set), [], []
    reached_scripts = set()

    def keep_root(root, why):
        gos = under(root)
        for x in gos:
            for r in refs.get(x, ()):
                t = texture(r)
                if t:
                    kept[t].add(why)
        start = [m for x in gos for m in on_go.get(x, ())]
        reached_scripts.update(tuple(m["k"]) for m in start)
        for r in script_hits(start):
            t = texture(r)
            if t:
                kept[t].add(why)

    by_go_ps = {ps_go: sr for ps_go, sr, _ in g["ps"].values()}
    fail_closed = None
    if include_shape_readers:
        for m in mbs:
            if m["cls"] not in READERS:
                continue
            sr = m.get("sr") if m["cls"] == "Combustion_Debuff" else by_go_ps.get(m["go"])
            renderer = g["sr"].get(tuple(sr) if sr else None, (None,))[0]
            where = f"{m['cls']} on '{g['name'].get(m['go'], '?')}' ({m['k'][0]} {m['k'][1]})"
            if renderer is None:
                if not m["go"]:
                    fail_closed = f"{where}: on no GameObject, so nothing it can read is known"
                    unresolved.append(fail_closed)
                    continue
                root = top(tuple(m["go"]))
                unresolved.append(f"{where}: its renderer isn't in the data (set at run time); everything under "
                                  f"'{g['name'].get(root, '?')}' is kept")
                readers.append({"reader": where, "renderer": None, "root": g["name"].get(root, "?")})
                keep_root(root, f"{where} (renderer unknown), under '{g['name'].get(root, '?')}'")
                continue
            root = top(renderer)
            readers.append({"reader": where, "renderer": g["name"].get(renderer, "?"), "root": g["name"].get(root, "?")})
            keep_root(root, f"{where}, under '{g['name'].get(root, '?')}'")
        for k, (go, _, tex) in g["ps"].items():
            t = texture(tex) if tex else None
            if t:
                kept[t].add(f"the particle system shape texture of '{g['name'].get(go, '?')}' ({k[0]})")
    for m in mbs:
        if m["cls"] == FONT_ASSET:
            for h in m["hits"]:
                t = texture(h)
                if t:
                    kept[t].add(f"an atlas of a TMP_FontAsset ({m['k'][0]} {m['k'][1]})")
    if include_shape_readers:
        # Fail closed on what the audit can't follow into a dynamic sprite-shape reader.
        untraced = collections.defaultdict(set)
        for m in mbs:
            if m["cls"] in DRAW_ONLY or m["cls"] == FONT_ASSET or tuple(m["k"]) in reached_scripts:
                continue
            for h in m["hits"]:
                t = texture(h)
                if t:
                    untraced[t].add(m["cls"])
                    kept[t].add(f"a {m['cls']} names it ({m['k'][0]} {m['k'][1]}); where a script sends it isn't traced")
        for r, path in container.items():
            t = texture(r)
            if t:
                kept[t].add(f"loadable by path from Resources ('{path}')")
        for cl, hits in g["clip"].items():
            if cl in played:
                continue
            for h in hits:
                t = texture(h)
                if t:
                    kept[t].add(f"a clip no Animator's controller plays ({cl[0]} {cl[1]}): Timeline or a script")
        if untraced:
            unresolved.append(f"{len(untraced)} readable textures named by script fields outside every reader's "
                              f"hierarchy ({', '.join(sorted({c for cs in untraced.values() for c in cs})[:12])}): kept")

    entry = lambda k: {key: readable[k][key] for key in ("file", "path_id", "name", "size", "inline")}  # noqa: E731
    approved = [] if fail_closed else sorted(set(readable) - set(kept))
    return {
        "approved": [entry(k) for k in approved],
        "kept": [dict(entry(k), why=sorted(kept[k])[:4]) for k in sorted(kept)]
                + ([] if not fail_closed else [dict(entry(k), why=[fail_closed]) for k in sorted(set(readable) - set(kept))]),
        "readers": readers,
        "unresolved": unresolved,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--game", type=Path, default=locate.default_game())
    ap.add_argument("--out", type=Path, default=HERE / "readable_allowlist.json")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--keep-shape-textures", action="store_true",
                    help="keep readable sprite sheets referenced by Combustion_Debuff / ShapeTextureFollowSprite / "
                         "ParticleSystem.shape.texture out of the texture substitution pack")
    a = ap.parse_args(argv)
    try:
        build_name, _ = port_build_module().verify_build_pins(a.game)
    except ValueError as e:
        sys.exit(f"build identity check failed, nothing read: {e}")
    result = audit(a.game / "Rubinite_Data", a.jobs, include_shape_readers=a.keep_shape_textures)
    mib = lambda lst: sum(e["size"] for e in lst) / 2**20  # noqa: E731
    doc = {
        "comment": "Readable Texture2Ds of Rubinite the port approves for texture substitution: nothing in the game "
                   "reads their pixels on the CPU except TMP_FontAsset atlases (kept)"
                   + (" and ParticleSystem shape-texture readers (Combustion_Debuff / ShapeTextureFollowSprite; kept "
                      "with --keep-shape-textures)" if a.keep_shape_textures else
                      ". ParticleSystem shape-texture readers (Combustion_Debuff / ShapeTextureFollowSprite) guard "
                      "shape.texture with isReadable, matching rubinite-vita's RUB_SHAPE_TEXTURES=off, and Radical "
                      "does not sample shape textures on the CPU, so their sheets are approved")
                   + ". tools/textures/readable_audit.py wrote this (docs/vita.md, \"Readable textures\"). "
                   "build_pack.py reads \"approved\" (file, path_id, name); \"kept\", \"readers\" and \"unresolved\" "
                   "(what it couldn't follow, kept) are the audit's record.",
        "build": build_name,
        **result,
    }
    a.out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(result['approved'])} approved ({mib(result['approved']):.1f} MiB), {len(result['kept'])} kept "
          f"({mib(result['kept']):.1f} MiB), {len(result['readers'])} readers, {len(result['unresolved'])} unresolved: "
          f"{a.out}")
    for u in result["unresolved"]:
        print(f"  unresolved: {u}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
