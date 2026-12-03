# -*- coding: utf-8 -*-
"""
ptqueue - the enemy queue of Danmakufu 0.12m (th_dnh.exe), read-only.

The enemy manager owns a slot array (256 pointers). CreateEnemyFromFile takes the lowest free slot and every
frame the engine runs the enemies' @MainLoop in slot order, before the shot manager moves the shots.

Addresses are for th_dnh.exe v0.12m (image base 0x400000, no ASLR), read from its disassembly:
    [0x565B60]           -> enemy manager
    manager + 0x50/0x54  slot vector begin / end (4-byte pointers, 0 = free slot)
    enemy + 0x14 id, +0x1B4 parent id, +0x110 vanish flag, +0x17C ended flag, +0x160 script path (std::string)

An enemy is "zero delay" when its script creates shots whose delay argument is 0 (SetEnemyShot01/02,
CreateShot01/02/12, CreateShotA): such shots are grazeable the frame they appear. The script file is read
from disk and analysed once per path (per difficulty thread when the script has one).
Python 3.4 compatible.
"""
import binascii
import os
import re
import struct

import ptpatch

ENEMY_MGR_PTR = 0x565B60
ENEMY_VPTR = 0x5297C8
MGR_NEXT_ID, MGR_SLOTS_BEGIN, MGR_SLOTS_END = 0x1C, 0x50, 0x54
MAX_SLOTS_SANE = 4096
E_VPTR, E_ID, E_VANISH, E_ENDED, E_ALTPATH, E_PATH, E_PARENT = 0x00, 0x14, 0x110, 0x17C, 0x144, 0x160, 0x1B4
ENEMY_READ_SIZE = 0x238

FINGERPRINTS = [
    (0x448230, bytes(bytearray.fromhex("56578bf133ff8b4e5085c974228b4654"))),
    (0x456760, bytes(bytearray.fromhex("568bf18b56505733c98da42400000000"))),
    (0x447FE0, bytes(bytearray.fromhex("53568b7150578b7c241033d28d642400"))),
    (0x4481F0, bytes(bytearray.fromhex("568b71505733d285f674308b41542bc6"))),
    (0x52F01C, b"v0.12m\x00"),
]

DEFAULT_CANCELLERS = ["SetExtendItem"]      # graze-break, bomb and 1UP circles of Phantasmagoria Trues

# slot colours: fill by kind, amber outline = runs after a canceller in the same frame
COLORS = {"empty": "#2c3442", "enemy": "#3d7bd9", "zero": "#e040fb", "canceller": "#e5484d",
          "gone": "#6b7280", "other": "#7c5cbf", "exposed": "#f5a524"}


class Enemy(object):
    def __init__(self, slot, ptr):
        self.slot, self.ptr = slot, ptr
        self.id = -1
        self.parent = -1
        self.vanish = 0
        self.ended = 0
        self.path = ""
        self.readable = True
        self.known = True
        self.canceller = False
        self.exposed = False        # runs after a canceller in the same frame
        self.zero = False           # its shots have no delay

    @property
    def active(self):
        return self.readable and not self.vanish and not self.ended

    @property
    def short(self):
        parts = [s for s in self.path.replace("/", "\\").split("\\") if s and s != "."]
        return "\\".join(parts[-2:]) if parts else "(unknown script)"


class Snapshot(object):
    def __init__(self):
        self.ok = False
        self.error = ""
        self.n_slots = 0
        self.enemies = []

    def by_slot(self):
        return dict((e.slot, e) for e in self.enemies)


def _ptr_ok(p):
    return 0x10000 <= p < 0x7FFF0000 and p % 4 == 0


def read_std_string(rd, addr):
    """MSVC 7.1 std::string: +4 inline buffer or heap pointer, +0x14 size, +0x18 capacity."""
    raw = rd(addr, 0x1C)
    if raw is None:
        return None
    size, res = struct.unpack_from("<II", raw, 0x14)
    if size > 2048 or res < size:
        return None
    if size == 0:
        return ""
    if res < 16:
        data = raw[4:4 + size]
    else:
        ptr = struct.unpack_from("<I", raw, 4)[0]
        if not _ptr_ok(ptr & ~3):
            return None
        data = rd(ptr, size)
        if data is None:
            return None
    return data.decode("cp932", "replace")


def check_version(rd):
    """None when the target looks like v0.12m, else the reason it does not."""
    for addr, want in FINGERPRINTS:
        got = rd(addr, len(want))
        if got is None:
            return "cannot read the game's code at 0x%X" % addr
        if got != want:
            return "bytes at 0x%X differ from v0.12m (found %s)" % (addr, binascii.hexlify(got).decode("ascii"))
    return None


def decode_snapshot(rd, path_cache=None):
    snap = Snapshot()
    cache = path_cache if path_cache is not None else {}
    raw = rd(ENEMY_MGR_PTR, 4)
    if raw is None:
        snap.error = "cannot read the game's memory"
        return snap
    mgr = struct.unpack("<I", raw)[0]
    if mgr == 0:
        snap.error = "no enemy manager yet (not in a stage)"
        return snap
    if not _ptr_ok(mgr):
        snap.error = "enemy manager pointer looks invalid"
        return snap
    head = rd(mgr, 0x60)
    if head is None:
        snap.error = "cannot read the enemy manager"
        return snap
    begin, end = struct.unpack_from("<II", head, MGR_SLOTS_BEGIN)
    n = (end - begin) // 4 if end >= begin else -1
    if not _ptr_ok(begin) or n < 1 or n > MAX_SLOTS_SANE:
        snap.error = "slot array looks invalid"
        return snap
    snap.n_slots = n
    slots = rd(begin, 4 * n)
    if slots is None:
        snap.error = "cannot read the slot array"
        return snap
    for i in range(n):
        p = struct.unpack_from("<I", slots, 4 * i)[0]
        if p == 0:
            continue
        e = Enemy(i, p)
        obj = rd(p, ENEMY_READ_SIZE) if _ptr_ok(p) else None
        if obj is None:
            e.readable = False
            snap.enemies.append(e)
            continue
        e.known = struct.unpack_from("<I", obj, E_VPTR)[0] == ENEMY_VPTR
        e.id, e.parent = struct.unpack_from("<i", obj, E_ID)[0], struct.unpack_from("<i", obj, E_PARENT)[0]
        e.vanish, e.ended = struct.unpack_from("<i", obj, E_VANISH)[0], struct.unpack_from("<i", obj, E_ENDED)[0]
        ck = (p, e.id)
        if ck not in cache:
            s = read_std_string(rd, p + E_PATH) or read_std_string(rd, p + E_ALTPATH)
            if s:
                if len(cache) > 4096:
                    cache.clear()
                cache[ck] = s
        e.path = cache.get(ck, "")
        snap.enemies.append(e)
    snap.ok = True
    return snap


def classify(snap, cancellers, zero_of):
    """Marks cancellers, the enemies that run after one, and the zero-delay enemies.
    zero_of(path) -> True/False."""
    pats = [p.strip().lower() for p in cancellers if p.strip()]
    first = None
    for e in snap.enemies:
        low = e.path.lower()
        e.canceller = bool(pats) and any(p in low for p in pats)
        e.exposed = False
        e.zero = bool(e.path) and not e.canceller and zero_of(e.path)
        if e.canceller and e.active and (first is None or e.slot < first):
            first = e.slot
    if first is not None:
        for e in snap.enemies:
            if not e.canceller and e.active and e.slot > first:
                e.exposed = True
    return first


def cell_style(e):
    """(fill, outline) of the square of one slot; e is None for a free slot."""
    if e is None:
        return COLORS["empty"], None
    if not e.readable or not e.known:
        fill = COLORS["other"]
    elif e.canceller:
        fill = COLORS["canceller"]
    elif not e.active:
        fill = COLORS["gone"]
    elif e.zero:
        fill = COLORS["zero"]
    else:
        fill = COLORS["enemy"]
    return fill, (COLORS["exposed"] if e.exposed else None)


# ----------------------------------------------------------------------------------
# zero-delay shot analysis of an enemy script
# ----------------------------------------------------------------------------------
_SHOT_FUNCS = ("SetEnemyShot01", "SetEnemyShot02", "CreateShot01", "CreateShot02", "CreateShot12", "CreateShotA")
_SHOT_RE = re.compile(r"\b(%s)\s*\(" % "|".join(_SHOT_FUNCS))
_THREAD_RE = re.compile(r"\btask\s+MainThread_(Standard|Advanced|Unlimited)\b[^{;]*\{")
_THREAD_MODE = {"Standard": 0, "Advanced": 1, "Unlimited": 2}
ALL = -1


def _split_args(s):
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _number(txt):
    try:
        return float(txt.strip())
    except ValueError:
        return None


def _delay_value(arg, masked, pos):
    arg = arg.strip()
    v = _number(arg)
    if v is not None:
        return v
    if re.match(r"^[A-Za-z_]\w*$", arg):
        last = None
        for m in re.finditer(r"\b%s\s*=(?!=)\s*([^;]+);" % re.escape(arg), masked[:pos]):
            last = m
        if last is not None:
            return _number(last.group(1))
    return None


def zero_delay_modes(text):
    """The set of difficulties (0 Standard, 1 Advanced, 2 Unlimited; ALL = every one) in which the script
    creates shots with a delay of 0."""
    masked = ptpatch.mask_code(text)
    threads = []
    for tm in _THREAD_RE.finditer(masked):
        o = tm.end() - 1
        c = ptpatch.match_brace(masked, o)
        if c > 0:
            threads.append((_THREAD_MODE[tm.group(1)], o, c))
    found = set()
    for m in _SHOT_RE.finditer(masked):
        if re.search(r"(task|function)\s+$", masked[max(0, m.start() - 12):m.start()]):
            continue                    # the declaration of the shot task itself
        close = ptpatch._match_paren(masked, m.end() - 1)
        if close < 0:
            continue
        args = _split_args(masked[m.end():close])
        if _delay_value(args[-1], masked, m.start()) != 0:
            continue
        mode = ALL
        for md, o, c in threads:
            if o < m.start() < c:
                mode = md
        found.add(mode)
    return found


class DelayScan(object):
    """Caches zero_delay_modes() per script path; mode = the difficulty being played (None = unknown)."""

    def __init__(self, game_root=""):
        self.game_root = game_root
        self.cache = {}
        self.mode = None

    def _file(self, path):
        p = path.replace("\\", os.sep).replace("/", os.sep)
        if os.path.isfile(p):
            return p
        low = path.replace("/", "\\").lower()
        k = low.find("\\gamedata\\")
        if k >= 0 and self.game_root:
            q = os.path.join(self.game_root, *path.replace("/", "\\")[k + 1:].split("\\"))
            if os.path.isfile(q):
                return q
        return None

    def modes(self, path):
        if path not in self.cache:
            res = set()
            f = self._file(path)
            if f:
                try:
                    with open(f, "rb") as fh:
                        res = zero_delay_modes(fh.read().decode("latin-1"))
                except (IOError, OSError):
                    res = set()
            self.cache[path] = res
        return self.cache[path]

    def is_zero(self, path):
        m = self.modes(path)
        if not m:
            return False
        if ALL in m:
            return True
        if self.mode in (0, 1, 2):
            return self.mode in m
        return True                     # difficulty unknown (or Terminus): any difficulty counts


# ----------------------------------------------------------------------------------
# a synthetic process image for --demo and the self test
# ----------------------------------------------------------------------------------
class Image(object):
    def __init__(self):
        self.regions = []

    def region(self, start, size):
        buf = bytearray(size)
        self.regions.append((start, buf))
        return buf

    def write(self, addr, data):
        for start, buf in self.regions:
            if start <= addr and addr + len(data) <= start + len(buf):
                buf[addr - start:addr - start + len(data)] = data
                return
        raise ValueError("unmapped write 0x%X" % addr)

    def read(self, addr, n):
        for start, buf in self.regions:
            if start <= addr and addr + n <= start + len(buf):
                return bytes(buf[addr - start:addr - start + n])
        return None


def _put_string(img, base, text, heap_next):
    data = text.encode("cp932")
    img.write(base + 0x14, struct.pack("<I", len(data)))
    if len(data) < 16:
        img.write(base + 0x18, struct.pack("<I", 15))
        img.write(base + 4, data)
    else:
        res = (len(data) + 16) & ~15
        img.write(base + 0x18, struct.pack("<I", res - 1))
        ptr = heap_next[0]
        heap_next[0] += (len(data) + 32) & ~15
        img.write(ptr, data)
        img.write(base + 4, struct.pack("<I", ptr))


def build_image(slots, n_slots=256):
    """slots: slot -> dict(id, path[, vanish, ended]). A fake th_dnh.exe memory image."""
    img = Image()
    img.region(0x565000, 0x2000)
    for addr, data in FINGERPRINTS:
        img.region(addr, len(data))
        img.write(addr, data)
    img.write(ENEMY_MGR_PTR, struct.pack("<I", 0x10000000))
    mgr, arr = 0x10000000, 0x10001000
    img.region(mgr, 0x100)
    img.region(arr, 4 * n_slots)
    img.region(0x13000000, 0x40000)
    heap_next = [0x13000000]
    img.write(mgr + MGR_SLOTS_BEGIN, struct.pack("<II", arr, arr + 4 * n_slots))
    for slot, d in slots.items():
        p = 0x11000000 + slot * 0x400
        img.region(p, 0x400)
        img.write(arr + 4 * slot, struct.pack("<I", p))
        img.write(p + E_VPTR, struct.pack("<I", ENEMY_VPTR))
        img.write(p + E_ID, struct.pack("<i", d["id"]))
        img.write(p + E_PARENT, struct.pack("<i", d["id"]))
        img.write(p + E_VANISH, struct.pack("<i", d.get("vanish", 0)))
        img.write(p + E_ENDED, struct.pack("<i", d.get("ended", 0)))
        _put_string(img, p + E_PATH, d["path"], heap_next)
        _put_string(img, p + E_ALTPATH, d["path"], heap_next)
    return img
