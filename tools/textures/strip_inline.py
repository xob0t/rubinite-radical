"""Cuts the inline image data of textures the pack covers out of a serialized file, for the staged copy (Radical's
docs/texture-subst.md, "Staging without the game's bytes").

A Texture2D whose texels are inline ends with its image data (i32 length, the bytes, padding to 4) and an empty
m_StreamData (u64 offset 0, u32 size 0, an empty path: 16 zero bytes). The copy has a length of 0 there and no bytes;
Radical takes an inline asset with 0 bytes of image data as the one the pack was made from. Every other object's
bytes are as they were. Objects after a cut one move down, each start kept at the file's alignment, and the object
table's starts and sizes and the header's file size follow. Serialized file format 22 (Unity 2022 and on) only.

strip(path, path_ids) returns the new bytes and what it cut; verify() reads them back with UnityPy and checks every
object against the original. Reads only the game's file.
"""

import struct
from pathlib import Path

HEADER = 48  # format 22: the legacy 16 bytes, endianness and 3 reserved, u32 metadata size, u64 file size, offset, 0
STREAM_EMPTY = b"\0" * 16


class StripError(Exception):
    pass


def _objects(path, data=None):
    import UnityPy

    env = UnityPy.load(data if data is not None else str(path))
    files = list(env.files.values())
    if len(files) != 1 or not hasattr(files[0], "objects"):
        raise StripError(f"{path}: not one serialized file")
    sf = files[0]
    if sf.header.version != 22:
        raise StripError(f"{path}: serialized file format {sf.header.version}, not 22")
    return sf, list(sf.objects.values())


def _cut(raw, image):
    """raw with its trailing inline image data emptied, or None if it doesn't end as the layout above says."""
    n = len(image)
    pad = (-n) % 4
    end = len(raw) - len(STREAM_EMPTY)
    start = end - pad - n
    if n == 0 or start < 4 or raw[end:] != STREAM_EMPTY or raw[end - pad:end] != b"\0" * pad:
        return None
    if struct.unpack_from("<i", raw, start - 4)[0] != n or raw[start:start + n] != image:
        return None
    return raw[:start - 4] + b"\0\0\0\0" + raw[end:]


def strip(path, path_ids, data=None):
    """(new file bytes, [(path_id, name, bytes cut)]) with the inline image data of the Texture2Ds `path_ids` cut out."""
    path = Path(path)
    if data is None:
        data = path.read_bytes()
    sf, objs = _objects(path, data)
    meta_size, file_size, data_offset = struct.unpack_from(">IQQ", data, 20)
    if data[16] != 0 or file_size != len(data) or data_offset != sf.header.data_offset:
        raise StripError(f"{path}: a header this tool doesn't know")
    new_raw, cut = {}, []
    for o in objs:
        if o.path_id in path_ids and o.type.name == "Texture2D":
            tex = o.read()
            raw = bytes(o.get_raw_data())
            sd = tex.m_StreamData
            if sd is not None and sd.size:
                raise StripError(f"{path.name} {o.path_id}: streamed, nothing inline to cut")
            new = _cut(raw, bytes(tex.image_data))
            if new is None:
                raise StripError(f"{path.name} {o.path_id} ({tex.m_Name}): image data not where the layout puts it")
            new_raw[o.path_id] = new
            cut.append((o.path_id, tex.m_Name, len(raw) - len(new)))
    missing = set(path_ids) - set(new_raw)
    if missing:
        raise StripError(f"{path.name}: no Texture2D {sorted(missing)[:5]}")
    # Format 22 stores the object count followed by contiguous, 4-byte-aligned
    # 24-byte records in UnityPy iteration order. Locate the whole table once.
    # Searching the entire metadata twice per object was quadratic on large scenes.
    record = struct.Struct("<qQIi")
    table = bytearray(len(objs) * record.size)
    for i, o in enumerate(objs):
        record.pack_into(table, i * record.size, o.path_id, o.byte_start - data_offset,
                         o.byte_size, o.type_id)
    end = HEADER + meta_size
    start = data.find(table, HEADER, end)
    if start < 0 or data.find(table, start + 1, end) >= 0:
        raise StripError(f"{path.name}: expected a unique serialized object table")
    # The count precedes 0-3 alignment bytes before the first path ID.
    if not any(data[start - pad - 4:start - pad] == struct.pack("<i", len(objs)) for pad in range(4)):
        raise StripError(f"{path.name}: invalid serialized object count")
    rec = {o.path_id: start + i * record.size for i, o in enumerate(objs)}
    order = sorted(objs, key=lambda o: o.byte_start)
    starts = [o.byte_start - data_offset for o in order]
    align = 16
    while align > 1 and any(s % align for s in starts):
        align //= 2
    out = bytearray(data[:data_offset])
    for o in order:
        while (len(out) - data_offset) % align:
            out.append(0)
        body = new_raw.get(o.path_id, data[o.byte_start:o.byte_start + o.byte_size])
        struct.pack_into("<QI", out, rec[o.path_id] + 8, len(out) - data_offset, len(body))
        out += body
    last = order[-1]
    out += data[last.byte_start + last.byte_size:]  # what followed the last object
    struct.pack_into(">Q", out, 24, len(out))
    return bytes(out), cut


def verify(original, stripped_bytes, path_ids):
    """Reads the stripped copy back: the same objects in the same table, each one's bytes the original's but the cut
    textures', whose fields but the image data are the original's."""
    import UnityPy

    _, objs = _objects(original)
    env = UnityPy.load(stripped_bytes)
    new = {o.path_id: o for o in list(env.files.values())[0].objects.values()}
    if [o.path_id for o in objs] != list(new):
        raise StripError(f"{original}: the object table differs")
    for o in objs:
        n = new[o.path_id]
        if n.type_id != o.type_id:
            raise StripError(f"{original} {o.path_id}: its type differs")
        if o.path_id not in path_ids:
            if bytes(n.get_raw_data()) != bytes(o.get_raw_data()):
                raise StripError(f"{original} {o.path_id}: its bytes differ")
            continue
        a, b = o.read(), n.read()
        if len(b.image_data or b"") != 0:
            raise StripError(f"{original} {o.path_id}: image data still there")
        for f in ("m_Name", "m_Width", "m_Height", "m_TextureFormat", "m_MipCount", "m_CompleteImageSize",
                  "m_IsReadable"):
            if getattr(a, f) != getattr(b, f):
                raise StripError(f"{original} {o.path_id}: {f} differs")
