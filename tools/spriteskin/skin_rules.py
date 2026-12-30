"""The skins of Rubinite's bone-skinned sprites, extracted at port build time (recovered/compat/spriteskin plays them).

Unity.2D.Animation.Runtime is dropped (Burst, Collections and Mathematics with it) and replaced by a managed
SpriteSkin (recovered/compat/spriteskin/SpriteSkin.cs) that deforms the sprite's mesh from its bones on the CPU. A
skinned sprite's mesh, bind poses and bone weights are in the Sprite asset (m_RD's vertex data and m_Bindpose), which
Radical's managed API doesn't expose, so this tool writes them out:

  <out>/skins.tsv   one line per skinned sprite, tab-separated:
                    sprite <name> <vertex count> <bone count> <positions x,y,z,...> <uvs u,v,...> <triangle indices>
                    <bind poses, 16 floats a bone, row by row> <bone weights, 4 a vertex> <bone indices, 4 a vertex>

Rubinite has one: QueenLevel's WhiteLine (Layer1: 202 vertices, 89 bones), used by 12 SpriteSkins. The output goes
under work/ and is staged with the game data (stage_data.py); nothing here is committed.

    python -I tools/spriteskin/skin_rules.py [--game <install>] [--out work/spriteskin]
"""

import argparse
import gc
import json
import os
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "scripts"))

# UnityEngine.Rendering.VertexAttributeFormat: bytes per component.
FORMAT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}
# VertexAttribute channel indices.
POSITION, TEXCOORD0, BLEND_WEIGHT, BLEND_INDICES = 0, 4, 12, 13


def asset_files(data_dir):
    return sorted(n for n in os.listdir(data_dir)
                  if re.fullmatch(r"sharedassets\d+\.assets", n) or n == "resources.assets")


def streams(vertex_data):
    """Per stream: (byte offset in the data, stride); streams follow each other, each starting 16-byte aligned."""
    count = vertex_data["m_VertexCount"]
    sizes = {}
    for ch in vertex_data["m_Channels"]:
        if ch["dimension"] == 0:
            continue
        end = ch["offset"] + FORMAT_SIZE[ch["format"]] * (ch["dimension"] & 0xF)
        sizes[ch["stream"]] = max(sizes.get(ch["stream"], 0), end)
    out, offset = {}, 0
    for s in sorted(sizes):
        out[s] = (offset, sizes[s])
        offset += sizes[s] * count
        offset = (offset + 15) & ~15
    return out


def channel(vertex_data, data, index, stream_info):
    ch = vertex_data["m_Channels"][index]
    if ch["dimension"] == 0:
        return None
    base, stride = stream_info[ch["stream"]]
    dim = ch["dimension"] & 0xF
    code = {0: "f", 10: "I", 11: "i", 1: "e"}.get(ch["format"])
    if code is None:
        raise ValueError(f"vertex format {ch['format']} on channel {index}")
    size = FORMAT_SIZE[ch["format"]]
    values = []
    for v in range(vertex_data["m_VertexCount"]):
        at = base + v * stride + ch["offset"]
        values.extend(struct.unpack_from("<" + code * dim, data, at))
        _ = size
    return values, dim


def skin_of(sprite, texture_size):
    """The sprite's skin; texture_size is its texture's (width, height), for the UVs."""
    rd = sprite["m_RD"]
    vd = rd["m_VertexData"]
    data = bytes(vd["m_DataSize"])
    info = streams(vd)
    pos, pdim = channel(vd, data, POSITION, info)
    uv, _ = channel(vd, data, TEXCOORD0, info)
    weights, _ = channel(vd, data, BLEND_WEIGHT, info)
    bones, _ = channel(vd, data, BLEND_INDICES, info)
    if weights is None or bones is None:
        return None
    count = vd["m_VertexCount"]
    if pdim == 2:  # keep x, y, z
        pos = [c for i in range(count) for c in (pos[2 * i], pos[2 * i + 1], 0.0)]
    if uv is None or not any(uv):
        # The UV channel is kept but left zero: Unity makes a sprite's UVs from its positions when it loads it,
        # uv = (position * uvTransform.xz + uvTransform.yw) / texture size (the texture rect in pixels).
        rotation = (rd["settingsRaw"] >> 2) & 0xF
        if rotation:
            raise ValueError(f"sprite {sprite['m_Name']}: packing rotation {rotation} isn't handled")
        t, (w, h) = rd["uvTransform"], texture_size
        uv = [c for i in range(count)
              for c in ((pos[3 * i] * t["x"] + t["y"]) / w, (pos[3 * i + 1] * t["z"] + t["w"]) / h)]
    index_bytes = bytes(rd["m_IndexBuffer"])
    tris = list(struct.unpack_from(f"<{len(index_bytes) // 2}H", index_bytes))
    poses = []
    for m in rd["m_Bindpose"]:
        poses.extend(m[f"e{r}{c}"] for r in range(4) for c in range(4))
    return {"name": sprite["m_Name"], "vertices": count, "bones": len(rd["m_Bindpose"]), "positions": pos, "uvs": uv,
            "triangles": tris, "bindposes": poses, "weights": weights, "boneIndices": bones}


def _close_unitypy_env(env):
    """Closes any underlying file readers held by a loaded UnityPy environment."""
    seen = set()
    stack = []
    for attr in ("files", "cabs"):
        mapping = getattr(env, attr, None)
        if isinstance(mapping, dict):
            stack.extend(mapping.values())
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        sub = getattr(item, "files", None)
        if isinstance(sub, dict):
            stack.extend(sub.values())
        reader = getattr(item, "reader", item)
        dispose = getattr(reader, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:  # noqa: BLE001
                pass
        else:
            stream = getattr(reader, "stream", None)
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass


def _collect_file(data_dir, name, skins):
    import UnityPy

    env = UnityPy.load(str(Path(data_dir) / name))
    try:
        f = next(iter(env.files.values()))
        for o in f.objects.values():
            if o.type.name != "Sprite":
                continue
            d = o.read_typetree()
            if not d.get("m_Bones"):
                continue
            tex = d["m_RD"]["texture"]
            if tex["m_FileID"] != 0 or tex["m_PathID"] not in f.objects:
                raise ValueError(f"{name}: sprite {d['m_Name']}'s texture is in another file")
            t = f.objects[tex["m_PathID"]].read_typetree()
            skin = skin_of(d, (t["m_Width"], t["m_Height"]))
            if skin is not None:
                skins[(skin["name"], skin["vertices"])] = skin
    finally:
        _close_unitypy_env(env)


def collect(data_dir):
    skins = {}
    for i, name in enumerate(asset_files(data_dir)):
        _collect_file(data_dir, name, skins)
        if (i + 1) % 8 == 0:
            gc.collect()
    gc.collect()
    return list(skins.values())


def fmt(values):
    return ",".join(repr(round(v, 6)) if isinstance(v, float) else str(v) for v in values)


def export(game, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    skins = collect(Path(game) / "Rubinite_Data")
    lines = []
    for s in skins:
        lines.append("\t".join(["sprite", s["name"], str(s["vertices"]), str(s["bones"]), fmt(s["positions"]),
                                fmt(s["uvs"]), fmt(s["triangles"]), fmt(s["bindposes"]), fmt(s["weights"]),
                                fmt(s["boneIndices"])]))
    # LF on every OS: the same bytes wherever it runs (web/builder.py checks them against the command line's).
    (out / "skins.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return {"sprites": len(skins), "bytes": (out / "skins.tsv").stat().st_size,
            "names": [f"{s['name']} ({s['vertices']} vertices, {s['bones']} bones)" for s in skins]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="the game install (default: the pack's game.install)")
    ap.add_argument("--out", type=Path, help="output folder (default: work/spriteskin)")
    a = ap.parse_args()
    import locate  # noqa: E402
    game = Path(a.game) if a.game else Path(json.loads((locate.REPO / "recovered" / "game-pack.json")
                                                      .read_text(encoding="utf-8"))["game"]["install"])
    print(json.dumps(export(game, a.out or (locate.WORK / "spriteskin"))))


if __name__ == "__main__":
    main()
