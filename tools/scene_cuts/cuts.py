"""Rubinite's level files without the inactive subtrees nothing can activate: Radical's scene cuts
(tools/scene-cuts/scene_cuts.py, Radical's docs/scene-cuts.md) with this port's rules (rules.json beside this file;
docs/vita.md, "Scene cuts").

    python -I tools/scene_cuts/cuts.py [--game <Rubinite folder>] [--force]

1. Radical's IL scan over the pack's built assemblies (work/recovered/il, so a build's repair stage must have run)
   lists every call that can reach an inactive object, change what an Animator or a director plays, number siblings
   or run at load; work/scene-cuts/walkers.tsv.
2. rules.json must cover every site: a game update that adds one stops here until it is reviewed.
3. The cut level files go to work/scene-cuts/files/ (only those: the folder is made afresh), with
   work/scene-cuts/scene-cuts.json: each file's game size and SHA-256, the cut copy's, the objects before and after,
   and the SHA-256 of every input of the proof (Radical's tool, the rules, the scan, the game's serialized files, the
   assemblies).

recovered/build.py runs this after a build. Its users:
- PC runs and the engine gate: RADICAL_DATA_OVERLAY=work/scene-cuts/files makes Radical open those files in place of
  the game's. This port's gate.json lists the overlay as optional.
- scripts/vita/stage_data.py stages them in place of the game's level files after checking every proof input
  (proof_inputs) against the manifest.

On any failure work/scene-cuts is removed, so no run or stager takes cuts an earlier build made. Skipped when every
proof input is what the manifest records; --force runs it anyway.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

OUT = locate.WORK / "scene-cuts"
RULES = HERE / "rules.json"
DEFAULT_CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


class Unavailable(Exception):
    """This Radical has no scene cuts (no scene_cuts API): the build goes on with the game's whole level files."""


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tool():
    """Radical's scene_cuts module; Unavailable when this Radical has none."""
    root = locate.radical(needs=("pipeline",), exe=False)
    api = json.loads((Path(root) / "tools" / "api.json").read_text(encoding="utf-8"))
    if api.get("scene_cuts") != locate.API["scene_cuts"]:
        raise Unavailable(f"Radical at {root} has scene_cuts API {api.get('scene_cuts')}, this port needs "
                          f"{locate.API['scene_cuts']}")
    tool_dir = Path(root) / "tools" / "scene-cuts"
    if str(tool_dir) not in sys.path:
        sys.path.insert(0, str(tool_dir))
    import scene_cuts  # noqa: E402

    return scene_cuts


def assemblies():
    pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
    il = locate.WORK / "recovered" / "il"
    dlls = [il / f"{a['name']}.dll" for a in pack["assemblies"]]
    missing = [d.name for d in dlls if not d.is_file()]
    if missing:
        raise RuntimeError(f"no built assemblies {missing} in {il}: run recovered/build.py repair first")
    return dlls


def proof_inputs(game_dir, sc=None, walkers=None):
    """The SHA-256 of everything the cuts in work/scene-cuts are proven from, as they are now."""
    sc = sc or tool()
    extra = {f"il/{d.name}": _sha(d) for d in assemblies()}
    return sc.input_digests(Path(game_dir) / "Rubinite_Data", RULES, walkers or OUT / "walkers.tsv", extra)


def export(game_dir, force=False):
    """Writes work/scene-cuts; returns its scene-cuts.json as a dict. Removes work/scene-cuts on any failure,
    Unavailable included."""
    try:
        return _export(Path(game_dir), force)
    except BaseException:
        shutil.rmtree(OUT, ignore_errors=True)
        raise


def _export(game_dir, force):
    sc = tool()
    data_dir = game_dir / "Rubinite_Data"
    dlls = assemblies()
    manifest = OUT / "scene-cuts.json"
    if not force and manifest.is_file() and (OUT / "walkers.tsv").is_file():
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        if not sc.stale_inputs(doc, proof_inputs(game_dir, sc)):
            return doc
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    csc = Path(os.environ.get("RADICAL_CSC") or DEFAULT_CSC)
    cecil = locate.WORK / "recovered" / "bin" / "RecoveredRepairs" / "Mono.Cecil.dll"
    walkers = OUT / "walkers.tsv"
    sc.scan(csc, cecil, dlls, walkers, OUT / "scanner")
    extra = {f"il/{d.name}": _sha(d) for d in dlls}
    return sc.write(data_dir, RULES, walkers, OUT, extra_inputs=extra)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", type=Path, default=None, help="the Rubinite install (default: the pack's)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    game = a.game or locate.default_game()
    try:
        doc = export(game, a.force)
    except Unavailable as e:
        sys.exit(f"scene cuts: {e}")
    total = sum(f["objects"] for f in doc["files"])
    cut = sum(f["cut"] for f in doc["files"])
    print(f"scene cuts: {cut} of {total} objects in {len(doc['files'])} level files -> {OUT / 'files'}")


if __name__ == "__main__":
    main()
