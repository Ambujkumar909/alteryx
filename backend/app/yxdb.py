"""Read Alteryx .yxdb files (Alteryx Database File) — no Alteryx install needed.

Layout: a 512-byte header (record count at byte 104, metadata length in UTF-16
chars at byte 80), the <RecordInfo> XML, then records in LZF-compressed blocks
(each block is an int32 length; the top bit marks an uncompressed block). A record
is the fixed-width part of every field, then — when any field is variable-length —
an int32 length and the variable data those fields point into.

Verified value-for-value against Alteryx's own reader (bin/PyYXDBReader.pyd) on
every .yxdb that ships with Designer: backend/tests/test_yxdb.py.
"""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from typing import Iterator

# fixed bytes per field type (value + 1 null-flag byte where Alteryx keeps one)
_FIXED = {"bool": 1, "byte": 2, "int16": 3, "int32": 5, "int64": 9, "float": 5, "double": 9,
          "date": 11, "time": 9, "datetime": 20, "v_string": 4, "v_wstring": 4, "blob": 4, "spatialobj": 4}
_VAR = {"v_string", "v_wstring", "blob", "spatialobj"}


def lzf_decompress(src: bytes) -> bytes:
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        ctrl = src[i]
        i += 1
        if ctrl < 32:  # literal run
            out += src[i:i + ctrl + 1]
            i += ctrl + 1
            continue
        ln = ctrl >> 5
        if ln == 7:
            ln += src[i]
            i += 1
        ref = len(out) - ((ctrl & 0x1F) << 8) - src[i] - 1
        i += 1
        ln += 2
        if ref + ln <= len(out):
            out += out[ref:ref + ln]
        else:  # overlapping back-reference (run-length style)
            for k in range(ln):
                out.append(out[ref + k])
    return bytes(out)


class _Stream:
    """The decompressed record bytes, pulled block by block."""

    def __init__(self, data: bytes, pos: int):
        self.data, self.pos = data, pos
        self.buf, self.off = b"", 0

    def _more(self) -> None:
        (hdr,) = struct.unpack_from("<I", self.data, self.pos)
        self.pos += 4
        ln = hdr & 0x7FFFFFFF
        raw = self.data[self.pos:self.pos + ln]
        self.pos += ln
        self.buf = self.buf[self.off:] + (raw if hdr & 0x80000000 else lzf_decompress(raw))
        self.off = 0

    def read(self, n: int) -> bytes:
        while len(self.buf) - self.off < n:
            self._more()
        b = self.buf[self.off:self.off + n]
        self.off += n
        return b


def _blob(rec: bytes, at: int) -> bytes | None:
    """A variable-length field: 0 = empty, 1 = null, a tiny value packed in the 4
    bytes themselves, or an offset (from this field) into the variable data."""
    fixed = struct.unpack_from("<I", rec, at)[0]
    if fixed == 0:
        return b""
    if fixed == 1:
        return None
    if not fixed & 0x80000000 and fixed & 0x30000000:
        # tiny: up to 3 bytes stored inline, length in bits 28-29 ("Eva" = 45 76 61 30)
        return rec[at:at + ((fixed >> 28) & 3)]
    start = at + (fixed & 0x7FFFFFFF)
    first = rec[start]
    if first & 1:  # small block: length in the first byte
        return rec[start + 1:start + 1 + (first >> 1)]
    ln = struct.unpack_from("<I", rec, start)[0] // 2
    return rec[start + 4:start + 4 + ln]


def _inside(pt: tuple, ring: list) -> bool:
    """Even-odd point-in-polygon."""
    x, y = pt
    hit = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            hit = not hit
    return hit


def _spatial_geojson(b: bytes | None) -> str | None:
    """Alteryx SpatialObj (ESRI-shape-style record) -> GeoJSON text, as Designer shows it."""
    if not b:
        return None if b is None else ""
    kind = struct.unpack_from("<i", b, 0)[0]
    fmt = lambda x: f"{x:.6f}"  # noqa: E731 - Designer prints 6 decimals
    if kind == 8 and len(b) == 20:  # single point
        x, y = struct.unpack_from("<dd", b, 4)
        return '{ "type": "Point", "coordinates": [ %s, %s ] }' % (fmt(x), fmt(y))
    if kind in (1, 8):
        x, y = struct.unpack_from("<dd", b, 4)
        return '{ "type": "Point", "coordinates": [ %s, %s ] }' % (fmt(x), fmt(y))
    nparts, npts = struct.unpack_from("<ii", b, 36)
    parts = list(struct.unpack_from(f"<{nparts}i", b, 44)) + [npts]
    pts = struct.unpack_from(f"<{2 * npts}d", b, 44 + 4 * nparts)
    rings = [[(pts[2 * k], pts[2 * k + 1]) for k in range(parts[p], parts[p + 1])] for p in range(nparts)]
    coords = lambda r: "[ " + ", ".join(f"[ {fmt(x)}, {fmt(y)} ]" for x, y in r) + " ]"  # noqa: E731
    if kind == 3:  # polyline
        if nparts == 1:
            return '{ "type": "LineString", "coordinates": %s }' % coords(rings[0])
        return '{ "type": "MultiLineString", "coordinates": [ %s ] }' % ", ".join(coords(r) for r in rings)
    # Designer's text form (matched on every sample): one outer ring plus holes is a
    # Polygon; more than one outer ring is a MultiPolygon holding a SINGLE ring
    # list with every ring in it — not one entry per outer ring.
    # zero-area (collapsed) rings are dropped, as Designer does
    rings = [r for r in rings if sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1]))] or rings
    body = "[ " + ", ".join(coords(r) for r in rings) + " ]"
    if all(_inside(r[0], rings[0]) for r in rings[1:]):
        return '{ "type": "Polygon", "coordinates": %s }' % body
    return '{ "type": "MultiPolygon", "coordinates": [ %s ] }' % body


def _field(f: dict, rec: bytes, at: int):
    t = f["type"]
    if t == "bool":
        v = rec[at]
        return None if v == 2 else bool(v)
    size = f["size"]
    if t in _VAR:
        b = _blob(rec, at)
        if b is None:
            return None
        if t == "v_string":
            return b.decode("latin-1")
        if t == "v_wstring":
            return b.decode("utf-16-le")
        if t == "spatialobj":
            return _spatial_geojson(b)
        return b
    width = f["width"]
    if rec[at + width - 1] == 1 and t not in ("string", "wstring"):
        return None
    if t == "byte":
        return rec[at]
    if t in ("int16", "int32", "int64", "float", "double"):
        return struct.unpack_from({"int16": "<h", "int32": "<i", "int64": "<q", "float": "<f", "double": "<d"}[t], rec, at)[0]
    if t == "string":
        if rec[at + size] == 1:
            return None
        raw = rec[at:at + size]
        return raw.split(b"\x00", 1)[0].decode("latin-1")
    if t == "wstring":
        if rec[at + size * 2] == 1:
            return None
        raw = rec[at:at + size * 2].decode("utf-16-le")
        return raw.split("\x00", 1)[0]
    raw = rec[at:at + width - 1].split(b"\x00", 1)[0].decode("ascii")
    if t == "fixeddecimal":
        return float(raw) if raw.strip() else None
    return raw  # date / datetime / time as Alteryx text


def _fields(meta_xml: str) -> list[dict]:
    root = ET.fromstring(meta_xml)
    info = root if root.tag == "RecordInfo" else root.find(".//RecordInfo")
    out = []
    for f in info.findall("Field"):
        t = f.get("type", "").lower()
        size = int(f.get("size") or 0)
        width = _FIXED.get(t) or {"string": size + 1, "wstring": size * 2 + 1, "fixeddecimal": size + 1}[t]
        out.append({"name": f.get("name", ""), "type": t, "size": size,
                    "scale": int(f.get("scale") or -1), "width": width})
    return out


_BLOCK = 0x40000  # records are cut into blocks of at most 256 KiB


def _pack(f: dict, v, var: bytearray, field_at: int, var_at: int) -> bytes:
    """One field's fixed bytes; variable data is appended to `var`."""
    t, size = f["type"], f.get("size", 0)
    if t == "bool":
        return bytes([2 if v is None else 1 if v else 0])
    if t in _VAR:
        if v is None:
            return struct.pack("<I", 1)
        if t == "v_string":
            b = str(v).encode("latin-1", errors="replace")
        elif t == "v_wstring":
            b = str(v).encode("utf-16-le")
        else:
            b = v if isinstance(v, (bytes, bytearray)) else str(v).encode()
        if not b:
            return struct.pack("<I", 0)
        off = var_at + len(var) - field_at
        var += bytes([(len(b) << 1) | 1]) + b if len(b) < 128 else struct.pack("<I", len(b) * 2) + b
        return struct.pack("<I", off)
    width = f["width"]
    if v is None:
        return bytes(width - 1) + b"\x01"
    if t == "byte":
        return bytes([int(v) & 0xFF, 0])
    if t in ("int16", "int32", "int64", "float", "double"):
        return struct.pack({"int16": "<h", "int32": "<i", "int64": "<q", "float": "<f", "double": "<d"}[t],
                           float(v) if t in ("float", "double") else int(v)) + b"\x00"
    if t == "string":
        return str(v).encode("latin-1", errors="replace")[:size].ljust(size, b"\x00") + b"\x00"
    if t == "wstring":
        return str(v).encode("utf-16-le")[:size * 2].ljust(size * 2, b"\x00") + b"\x00"
    text = str(v)
    if t == "fixeddecimal":
        sc = f.get("scale", -1)
        text = f"{float(v):.{max(sc, 0)}f}" if sc is not None and sc >= 0 else str(v)
    return text.encode("ascii")[:width - 1].ljust(width - 1, b"\x00") + b"\x00"


def write(path: str, fields: list[dict], rows) -> int:
    """Write an Alteryx .yxdb. fields: [{name, type, size?, scale?}] using the type
    names read() reports. Returns the record count."""
    for f in fields:
        t, size = f["type"], int(f.get("size") or 0)
        f["width"] = _FIXED.get(t) or {"string": size + 1, "wstring": size * 2 + 1, "fixeddecimal": size + 1}[t]
    alteryx_name = {"v_string": "V_String", "v_wstring": "V_WString", "spatialobj": "SpatialObj",
                    "fixeddecimal": "FixedDecimal", "datetime": "DateTime", "wstring": "WString"}
    from xml.sax.saxutils import quoteattr
    xml = "<RecordInfo>\n" + "".join(
        f'\t<Field name={quoteattr(f["name"])}'
        + (f' size="{f["size"]}"' if f["type"] in ("string", "wstring", "v_string", "v_wstring", "blob", "fixeddecimal") else "")
        + (f' scale="{f["scale"]}"' if f["type"] == "fixeddecimal" else "")
        + f' type="{alteryx_name.get(f["type"], f["type"].capitalize())}"/>\n'
        for f in fields) + "</RecordInfo>\n"
    meta = (xml + "\x00").encode("utf-16-le")
    fixed = sum(f["width"] for f in fields)
    has_var = any(f["type"] in _VAR for f in fields)

    # Blocks hold at most 256 KiB and records may run across them, but every
    # 65,536th record must START a block: the index at the end lists exactly those
    # blocks and Alteryx's reader seeks to them (matches Designer-written files).
    blocks: list[tuple[bytes, bool]] = []  # (bytes, starts a 65,536-record group)
    stream, n, group_start = bytearray(), 0, True

    def cut(final: bool = False) -> None:
        nonlocal stream, group_start
        while len(stream) >= _BLOCK or (final and stream):
            blocks.append((bytes(stream[:_BLOCK]), group_start))
            del stream[:_BLOCK]
            group_start = False

    for r in rows:
        if n and n % 0x10000 == 0:
            cut(final=True)
            group_start = True
        var = bytearray()
        rec = bytearray()
        for f, v in zip(fields, r):
            rec += _pack(f, v, var, len(rec), fixed + 4)
        stream += rec
        if has_var:
            stream += struct.pack("<I", len(var)) + var
        n += 1
        cut()
    cut(final=True)

    import time
    head = bytearray(512)
    head[0:41] = b"Alteryx Database File (C) 2015 Alteryx\r\n\x00\x00\x00"[:41]
    struct.pack_into("<i", head, 64, 0x00440204)
    struct.pack_into("<i", head, 68, int(time.time()))
    struct.pack_into("<i", head, 80, len(meta) // 2)
    struct.pack_into("<q", head, 104, n)
    struct.pack_into("<i", head, 112, 1)
    with open(path, "wb") as out:
        out.write(head)
        out.write(meta)
        positions = []
        for b, starts_group in blocks:  # stored uncompressed: the length's top bit says so
            if starts_group:
                positions.append(out.tell())
            out.write(struct.pack("<I", len(b) | 0x80000000))
            out.write(b)
        idx = out.tell()
        out.write(struct.pack("<i", len(positions)) + b"".join(struct.pack("<q", p) for p in positions))
        out.seek(96)
        out.write(struct.pack("<q", idx))
    return n


def write_arrow(path: str, table) -> int:
    """Write a pyarrow Table as .yxdb, choosing the Alteryx type Designer would."""
    import pyarrow as pa
    t = pa.types
    fields = []
    for f in table.schema:
        ty = f.type
        if t.is_boolean(ty):
            spec = {"type": "bool"}
        elif t.is_int8(ty) or t.is_uint8(ty):
            spec = {"type": "byte"}
        elif t.is_int16(ty):
            spec = {"type": "int16"}
        elif t.is_int32(ty) or t.is_uint16(ty):
            spec = {"type": "int32"}
        elif t.is_integer(ty):
            spec = {"type": "int64"}
        elif t.is_float32(ty):
            spec = {"type": "float"}
        elif t.is_floating(ty):
            spec = {"type": "double"}
        elif t.is_decimal(ty):
            spec = {"type": "fixeddecimal", "size": ty.precision + 2, "scale": ty.scale}
        elif t.is_date(ty):
            spec = {"type": "date"}
        elif t.is_timestamp(ty):
            spec = {"type": "datetime"}
        elif t.is_time(ty):
            spec = {"type": "time"}
        elif t.is_binary(ty) or t.is_large_binary(ty):
            spec = {"type": "blob", "size": 2147483647}
        else:
            spec = {"type": "v_wstring", "size": 1073741823}
        fields.append({"name": f.name, "size": 0, "scale": -1, **spec})

    def text(v, kind):
        if v is None:
            return None
        if kind == "date":
            return v.isoformat()
        if kind == "datetime":
            return v.strftime("%Y-%m-%d %H:%M:%S")
        if kind == "time":
            return v.strftime("%H:%M:%S")
        return v

    cols = [[text(v, fl["type"]) for v in c.to_pylist()] for c, fl in zip(table.columns, fields)]
    return write(path, fields, zip(*cols) if cols else iter(()))


def to_arrow(path: str):
    """The whole file as a pyarrow Table with Alteryx types mapped to native ones."""
    import pyarrow as pa
    from datetime import date, datetime, time
    fields, rows = read(path)
    cols: list[list] = [[] for _ in fields]
    for r in rows:
        for c, v in zip(cols, r):
            c.append(v)
    conv = {
        "date": lambda v: date.fromisoformat(v) if v else None,
        "datetime": lambda v: datetime.fromisoformat(v) if v else None,
        "time": lambda v: time.fromisoformat(v) if v else None,
    }
    arrow_t = {"bool": pa.bool_(), "byte": pa.uint8(), "int16": pa.int16(), "int32": pa.int32(),
               "int64": pa.int64(), "float": pa.float32(), "double": pa.float64(), "fixeddecimal": pa.float64(),
               "date": pa.date32(), "datetime": pa.timestamp("us"), "time": pa.time64("us"), "blob": pa.binary()}
    arrays = []
    for f, c in zip(fields, cols):
        fn = conv.get(f["type"])
        if fn:
            c = [fn(v) if isinstance(v, str) else v for v in c]
        arrays.append(pa.array(c, type=arrow_t.get(f["type"], pa.string())))
    return pa.table(arrays, names=[f["name"] for f in fields])


def read(path: str) -> tuple[list[dict], Iterator[list]]:
    """(fields, rows): fields are {name, type, size, scale}; rows yield Python values."""
    data = open(path, "rb").read()
    if not data.startswith(b"Alteryx Database File"):
        raise ValueError(f"{path} is not an Alteryx .yxdb file")
    nrec = struct.unpack_from("<q", data, 104)[0]
    nchars = struct.unpack_from("<i", data, 80)[0]
    meta = data[512:512 + nchars * 2].decode("utf-16-le").rstrip("\x00")
    fields = _fields(meta)
    fixed = sum(f["width"] for f in fields)
    has_var = any(f["type"] in _VAR for f in fields)

    def rows() -> Iterator[list]:
        s = _Stream(data, 512 + nchars * 2)
        for _ in range(nrec):
            rec = s.read(fixed)
            if has_var:
                vlen = s.read(4)
                rec += vlen + s.read(struct.unpack("<I", vlen)[0])
            at, row = 0, []
            for f in fields:
                row.append(_field(f, rec, at))
                at += f["width"]
            yield row
    return [{k: f[k] for k in ("name", "type", "size", "scale")} for f in fields], rows()
