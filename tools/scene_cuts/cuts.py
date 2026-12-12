"""Rubinite's level files without the inactive subtrees nothing can activate: Radical's scene cuts
(tools/scene-cuts/scene_cuts.py, Radical's docs/scene-cuts.md) with this port's rules (rules.json beside this file;
docs/vita.md, "Scene cuts").

    python -I tools/scene_cuts/cuts.py [--game <Rubinite folder>] [--force]

1. Radical's IL scan over the pack's built assemblies (work/recovered/il, so a build's repair stage must have run)
   lists every call that can reach an inactive object, change what an Animator plays, or number siblings;
   work/scene-cuts/walkers.tsv.
2. rules.json must cover every site: a game update that adds a walker stops here until it is reviewed.
3. The cut level files go to work/scene-cuts/files/, with work/scene-cuts/scene-cuts.json (each file's game size and
   SHA-256, the cut copy's, the objects before and after).

recovered/build.py runs this after a build. Its users:
- PC runs and the engine gate: RADICAL_DATA_OVERLAY=work/scene-cuts/files makes Radical open those files in place of
  the game's (Radical's tools/gate/games.json stages it).
- scripts/vita/stage_data.py stages them in place of the game's level files, checking each game file's SHA-256 first.

Nothing is cut for a scene the rules can't speak for: a failure removes work/scene-cuts, so every user falls back to
the game's own files. Skipped when nothing it reads changed (work/scene-cuts/key.json); --force runs it anyway.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

OUT = locate.WORK / "scene-cuts"
RULES = HERE / "rules.json"
DEFAULT_CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _assemblies():
    pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
    il = locate.WORK / "recovered" / "il"
    dlls = [il / f"{a['name']}.dll" for a in pack["assemblies"]]
    missing = [d.name for d in dlls if not d.is_file()]
    if missing:
        raise RuntimeError(f"no built assemblies {missing} in {il}: run recovered/build.py repair first")
    return dlls


def _key(tool_dir, data_dir, dlls):
    parts = {"rules": _sha(RULES)}
    for f in ("scene_cuts.py", "Walkers.cs"):
        parts[f] = _sha(tool_dir / f)
    for d in dlls:
        parts[d.name] = _sha(d)
    for p in sorted(data_dir.iterdir()):
        if p.is_file() and (p.name.startswith(("level", "sharedassets", "resources.assets", "globalgamemanagers"))):
            st = p.stat()
            parts[p.name] = f"{st.st_size}:{st.st_mtime_ns}"
    return parts


def export(game_dir, force=False):
    """Writes work/scene-cuts; returns its scene-cuts.json as a dict. Removes work/scene-cuts on any failure (a
    Radical without scene_cuts too), so no run or stager takes cuts an earlier build made."""
    try:
        return _export(game_dir, force)
    except BaseException:
        shutil.rmtree(OUT, ignore_errors=True)
        raise


def _export(game_dir, force):
    root = locate.radical(needs=("scene_cuts",), exe=False)
    tool_dir = Path(root) / "tools" / "scene-cuts"
    sys.path.insert(0, str(tool_dir))
    import scene_cuts  # noqa: E402

    data_dir = Path(game_dir) / "Rubinite_Data"
    dlls = _assemblies()
    key = _key(tool_dir, data_dir, dlls)
    key_file = OUT / "key.json"
    if not force and key_file.is_file() and (OUT / "scene-cuts.json").is_file():
        if json.loads(key_file.read_text(encoding="utf-8")) == key:
            return json.loads((OUT / "scene-cuts.json").read_text(encoding="utf-8"))
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    csc = Path(os.environ.get("RADICAL_CSC") or DEFAULT_CSC)
    cecil = locate.WORK / "recovered" / "bin" / "RecoveredRepairs" / "Mono.Cecil.dll"
    walkers = OUT / "walkers.tsv"
    scene_cuts.scan(csc, cecil, dlls, walkers, OUT / "scanner")
    rules = scene_cuts.load_rules(RULES)
    missing = scene_cuts.check(rules, walkers)
    if missing:
        raise RuntimeError("the IL scan found sites tools/scene_cuts/rules.json doesn't cover (review them):\n  "
                           + "\n  ".join(line for _, _, line in missing))
    summary = scene_cuts.analyse(data_dir, rules, write_to=OUT)
    doc = {"format": scene_cuts.FORMAT, "rules_sha256": key["rules"], "files": [e for e in summary if e["cut"]]}
    (OUT / "scene-cuts.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    key_file.write_text(json.dumps(key, indent=1) + "\n", encoding="utf-8")
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", type=Path, default=None, help="the Rubinite install (default: the pack's)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    game = a.game or locate.default_game()
    doc = export(game, a.force)
    total = sum(f["objects"] for f in doc["files"])
    cut = sum(f["cut"] for f in doc["files"])
    print(f"scene cuts: {cut} of {total} objects in {len(doc['files'])} level files -> {OUT / 'files'}")


if __name__ == "__main__":
    main()
