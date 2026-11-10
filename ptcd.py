# -*- coding: utf-8 -*-
"""
ptcd - reader/writer for Danmakufu 0.12m "COMMON_DATA" files, plus a replay scanner.

Format (read from th_dnh.exe v0.12m: SaveCommonData handler 0x493930 -> writer 0x492fc0,
value serializer 0x486290):

    "COMMON_DATA\\0"                  12 bytes
    u32 entry_count
    entry_count x:
        u32 key_length, key bytes
        value
    value:
        u32 type
        0 real   : 8 bytes  (IEEE double)
        1 char   : 2 bytes  (UTF-16 code unit; a dnh string is an array of chars)
        2 bool   : 1 byte
        3 array  : u32 length, then <length> values (recursive)

Python 3.3+ compatible (also runs on Windows XP with Python 3.4).
"""
import struct
import zlib

MAGIC = b"COMMON_DATA\x00"

T_REAL, T_CHAR, T_BOOL, T_ARRAY = 0, 1, 2, 3


class Char(int):
    """One dnh char value (16-bit code unit)."""
    __slots__ = ()

    def __repr__(self):
        return "Char(%d)" % int(self)


class FormatError(ValueError):
    pass


class CommonData(object):
    """Ordered key -> value map plus any bytes found after the last entry."""

    def __init__(self, entries=None, trailer=b""):
        self.entries = list(entries) if entries else []   # list of [key, value]
        self.trailer = trailer

    # --- mapping helpers -------------------------------------------------
    def keys(self):
        return [k for k, _ in self.entries]

    def get(self, key, default=None):
        for k, v in self.entries:
            if k == key:
                return v
        return default

    def set(self, key, value):
        for e in self.entries:
            if e[0] == key:
                e[1] = value
                return
        self.entries.append([key, value])

    def has(self, key):
        return any(k == key for k, _ in self.entries)

    def __len__(self):
        return len(self.entries)


# ----------------------------------------------------------------------------------
# value encode / decode
# ----------------------------------------------------------------------------------
def _enc_value(v, out):
    if isinstance(v, bool):
        out.append(struct.pack("<IB", T_BOOL, 1 if v else 0))
    elif isinstance(v, Char):
        out.append(struct.pack("<IH", T_CHAR, int(v) & 0xFFFF))
    elif isinstance(v, (int, float)):
        out.append(struct.pack("<Id", T_REAL, float(v)))
    elif isinstance(v, str):
        units = _utf16_units(v)
        out.append(struct.pack("<II", T_ARRAY, len(units)))
        for u in units:
            out.append(struct.pack("<IH", T_CHAR, u))
    elif isinstance(v, (list, tuple)):
        out.append(struct.pack("<II", T_ARRAY, len(v)))
        for x in v:
            _enc_value(x, out)
    else:
        raise TypeError("cannot encode %r" % (v,))


def _utf16_units(s):
    raw = s.encode("utf-16-le")
    return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]


def _dec_value(buf, pos, depth=0):
    if depth > 16:
        raise FormatError("array nesting too deep")
    if pos + 4 > len(buf):
        raise FormatError("truncated value at %d" % pos)
    t = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    if t == T_REAL:
        if pos + 8 > len(buf):
            raise FormatError("truncated real")
        return struct.unpack_from("<d", buf, pos)[0], pos + 8
    if t == T_CHAR:
        if pos + 2 > len(buf):
            raise FormatError("truncated char")
        return Char(struct.unpack_from("<H", buf, pos)[0]), pos + 2
    if t == T_BOOL:
        if pos + 1 > len(buf):
            raise FormatError("truncated bool")
        return bool(buf[pos]), pos + 1
    if t == T_ARRAY:
        if pos + 4 > len(buf):
            raise FormatError("truncated array")
        n = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        if n > len(buf):          # each element needs >= 5 bytes; cheap sanity bound
            raise FormatError("absurd array length %d" % n)
        items = []
        for _ in range(n):
            v, pos = _dec_value(buf, pos, depth + 1)
            items.append(v)
        return items, pos
    raise FormatError("unknown value type %d at %d" % (t, pos - 4))


def as_text(v):
    """If v is a non-empty list of Char, return it as str; otherwise None."""
    if isinstance(v, list) and v and all(isinstance(c, Char) for c in v):
        raw = b"".join(struct.pack("<H", int(c)) for c in v)
        return raw.decode("utf-16-le", "replace")
    return None


# ----------------------------------------------------------------------------------
# file level
# ----------------------------------------------------------------------------------
def parse(data, strict=True):
    """Parse a COMMON_DATA file image. Raises FormatError when it does not fit."""
    if data[:len(MAGIC)] != MAGIC:
        raise FormatError("missing COMMON_DATA header")
    pos = len(MAGIC)
    if pos + 4 > len(data):
        raise FormatError("truncated header")
    count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    if count > 100000:
        raise FormatError("absurd entry count %d" % count)
    cd = CommonData()
    for _ in range(count):
        if pos + 4 > len(data):
            raise FormatError("truncated entry")
        klen = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if klen > 4096 or pos + klen > len(data):
            raise FormatError("bad key length %d" % klen)
        key = data[pos:pos + klen].decode("cp932", "replace")
        pos += klen
        val, pos = _dec_value(data, pos)
        cd.entries.append([key, val])
    cd.trailer = data[pos:]
    if strict and cd.trailer:
        raise FormatError("%d unexpected bytes after the last entry" % len(cd.trailer))
    return cd


def build(cd):
    out = [MAGIC, struct.pack("<I", len(cd.entries))]
    for key, val in cd.entries:
        kb = key.encode("cp932")
        out.append(struct.pack("<I", len(kb)))
        out.append(kb)
        _enc_value(val, out)
    out.append(cd.trailer)
    return b"".join(out)


def roundtrip_ok(data):
    """True when parse+build reproduces the file byte for byte (safe to edit)."""
    try:
        return build(parse(data, strict=False)) == data
    except (FormatError, struct.error, TypeError):
        return False


# ----------------------------------------------------------------------------------
# replay scanning
# ----------------------------------------------------------------------------------
WANTED_KEYS = ("Memory_Version", "Memory_Others", "Memory_ConfigData", "Memory_FlagData")


def _key_pattern(key):
    kb = key.encode("cp932")
    return struct.pack("<I", len(kb)) + kb


def _try_value_at(buf, pos):
    try:
        v, end = _dec_value(buf, pos)
        return v, end
    except (FormatError, struct.error):
        return None, pos


def _scan_buffer(buf, found):
    for key in WANTED_KEYS:
        if key in found:
            continue
        pat = _key_pattern(key)
        start = 0
        while True:
            i = buf.find(pat, start)
            if i < 0:
                break
            v, _ = _try_value_at(buf, i + len(pat))
            if v is not None and not isinstance(v, Char):
                found[key] = v
                break
            start = i + 1


def _zlib_candidates(data):
    """Yield decompressed blobs for zlib streams that start at plausible offsets."""
    for marker in (b"\x78\x9c", b"\x78\x01", b"\x78\xda", b"\x78\x5e"):
        start = 0
        while True:
            i = data.find(marker, start)
            if i < 0:
                break
            try:
                d = zlib.decompressobj()
                out = d.decompress(data[i:i + (1 << 24)])
                if len(out) > 16:
                    yield out
            except zlib.error:
                pass
            start = i + 1


def scan_replay(data):
    """
    Look for the common data that SaveCommonDataInReplayFile stored in a replay.
    Works without knowing the replay container: it searches for the well-known
    Memory_* keys in the raw bytes and in any zlib stream found inside the file.
    Returns (found_dict, how) where how is 'raw', 'zlib' or '' if nothing was found.
    """
    found = {}
    _scan_buffer(data, found)
    if "Memory_Others" in found:
        return found, "raw"
    for blob in _zlib_candidates(data):
        _scan_buffer(blob, found)
        if "Memory_Others" in found:
            return found, "zlib"
    return found, ""
