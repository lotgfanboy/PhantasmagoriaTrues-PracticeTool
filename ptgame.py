# -*- coding: utf-8 -*-
"""
ptgame - attach to a running th_dnh.exe (v0.12m) and reach the engine's common data.

Layout (decoded from th_dnh.exe v0.12m, image base 0x400000, no ASLR):
    [0x565C28]               script/game manager
    manager + 0x634          head sentinel of the area list (MSVC7.1 std::list)
    list node                +0 next, +4 prev, +8 -> area object
    area object              +0 std::string name ("" = default area)
                             +0x20 head sentinel of its entry list, +0x24 entry count
    entry node               +0 next, +4 prev, +8 -> value rep, +0xC std::string key
    value rep                +0 refcount, +4 -> type object ([type] = 0 real,1 char,2 bool,3 array)
                             real payload: double at +0x18
    std::string (MSVC 7.1)   +4 inline buffer or heap pointer, +0x14 size, +0x18 capacity

Writing only ever targets the double inside a real value rep whose refcount is 1 and whose key
is on the allow list, and every write is read back.
"""
import struct
import sys
import time

MGR_PTR = 0x565C28
AREA_LIST_HEAD = 0x634
FINGERPRINTS = [
    (0x493930, bytes.fromhex("6aff686cef510064a100000000506489")),   # SaveCommonData handler
    (0x490770, bytes.fromhex("6aff68e0ec510064a100000000506489")),   # area lookup
    (0x41f3d0, bytes.fromhex("8b0185c0742f8b48048b0983f9037725")),   # value -> number
    (0x4963b0, bytes.fromhex("6aff68d1f1510064a100000000506489")),   # GetCommonDataEx handler
    (0x52F01C, b"v0.12m\x00"),
]
WRITABLE_EXACT = ("SubRate", "Score")
WRITABLE_PREFIX = "TR_"
MAX_NODES = 20000


def _ptr_ok(p):
    return 0x10000 <= p < 0x7FFF0000 and p % 4 == 0


def check_version(rd):
    for addr, want in FINGERPRINTS:
        got = rd(addr, len(want))
        if got is None:
            return "cannot read the game's code at 0x%X" % addr
        if got != want:
            return "bytes at 0x%X do not match v0.12m" % addr
    return None


def read_std_string(rd, addr, limit=512):
    raw = rd(addr, 0x1C)
    if raw is None:
        return None
    size, res = struct.unpack_from("<II", raw, 0x14)
    if size > limit or res < size:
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


class Entry(object):
    def __init__(self, key, node, rep, vtype, refcount, value):
        self.key, self.node, self.rep = key, node, rep
        self.vtype, self.refcount, self.value = vtype, refcount, value


class LiveCommonData(object):
    """Walks the default common-data area of a live game through rd(addr, size) -> bytes|None."""

    def __init__(self, rd, wr=None):
        self.rd, self.wr = rd, wr

    def _u32(self, addr):
        raw = self.rd(addr, 4)
        return None if raw is None else struct.unpack("<I", raw)[0]

    def find_default_area(self):
        mgr = self._u32(MGR_PTR)
        if not mgr:
            return None, "no game manager yet"
        if not _ptr_ok(mgr):
            return None, "manager pointer looks invalid"
        head = self._u32(mgr + AREA_LIST_HEAD)
        if head is None or not _ptr_ok(head):
            return None, "area list looks invalid"
        node = self._u32(head)
        n = 0
        while node is not None and node != head and n < 64:
            if not _ptr_ok(node):
                return None, "area node looks invalid"
            area = self._u32(node + 8)
            if area is not None and _ptr_ok(area) and read_std_string(self.rd, area) == "":
                return area, ""
            node = self._u32(node)
            n += 1
        return None, "default common-data area not found"

    def entries(self):
        """Returns (list of Entry, error string)."""
        area, err = self.find_default_area()
        if area is None:
            return [], err
        head = self._u32(area + 0x20)
        count = self._u32(area + 0x24)
        if head is None or not _ptr_ok(head) or count is None or count > MAX_NODES:
            return [], "entry list looks invalid"
        out = []
        node = self._u32(head)
        n = 0
        while node is not None and node != head and n <= count + 1 and n < MAX_NODES:
            if not _ptr_ok(node):
                return out, "entry node looks invalid"
            key = read_std_string(self.rd, node + 0xC)
            rep = self._u32(node + 8)
            if key is not None and rep and _ptr_ok(rep):
                hdr = self.rd(rep, 0x20)
                if hdr is not None:
                    refc, tptr = struct.unpack_from("<II", hdr, 0)
                    tid = self._u32(tptr) if _ptr_ok(tptr) else None
                    val = struct.unpack_from("<d", hdr, 0x18)[0] if tid == 0 else None
                    out.append(Entry(key, node, rep, tid, refc, val))
            node = self._u32(node)
            n += 1
        return out, ""

    def find(self, key):
        ents, err = self.entries()
        for e in ents:
            if e.key == key:
                return e, ""
        return None, err or "key %r not present" % key

    def reals(self, keys):
        ents, err = self.entries()
        d = dict((e.key, e.value) for e in ents if e.vtype == 0)
        return dict((k, d.get(k)) for k in keys), err

    def write_real(self, key, value, tries=40):
        """Write a double into an existing real entry. Returns '' on success, else the reason."""
        if self.wr is None:
            return "read-only attach"
        if not (key in WRITABLE_EXACT or key.startswith(WRITABLE_PREFIX)):
            return "key %r is not on the write allow list" % key
        last = "key not present"
        for _ in range(tries):
            e, err = self.find(key)
            if e is None:
                return err
            if e.vtype != 0:
                return "key %r is not a real value" % key
            if e.refcount != 1:
                last = "value of %r is shared (refcount %d)" % (key, e.refcount)
                time.sleep(0.002)
                continue
            if not self.wr(e.rep + 0x18, struct.pack("<d", float(value))):
                return "WriteProcessMemory failed"
            back = self.rd(e.rep + 0x18, 8)
            if back is not None and struct.unpack("<d", back)[0] == float(value):
                return ""
            last = "read-back mismatch"
        return last


# ----------------------------------------------------------------------------------
# Windows plumbing (ctypes only; kernel32 calls that exist on Windows XP)
# ----------------------------------------------------------------------------------
class WinProcess(object):
    PROCESS_VM_READ = 0x0010
    PROCESS_VM_WRITE = 0x0020
    PROCESS_VM_OPERATION = 0x0008
    PROCESS_QUERY_INFORMATION = 0x0400
    STILL_ACTIVE = 259

    def __init__(self, pid, writable=False):
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k.ReadProcessMemory.restype = wt.BOOL
        k.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k.WriteProcessMemory.restype = wt.BOOL
        k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k.GetExitCodeProcess.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        self.k, self.pid, self.writable = k, pid, writable
        access = self.PROCESS_VM_READ | self.PROCESS_QUERY_INFORMATION
        if writable:
            access |= self.PROCESS_VM_WRITE | self.PROCESS_VM_OPERATION
        h = k.OpenProcess(access, False, pid)
        if not h:
            err = ctypes.get_last_error()
            hint = " (access denied: run this tool as Administrator if the game does)" if err == 5 else ""
            raise OSError("OpenProcess(%d) failed, error %d%s" % (pid, err, hint))
        self.h = h

    def read(self, addr, size):
        ct = self.ct
        buf = ct.create_string_buffer(size)
        got = ct.c_size_t(0)
        if not self.k.ReadProcessMemory(self.h, addr, buf, size, ct.byref(got)) or got.value != size:
            return None
        return buf.raw

    def write(self, addr, data):
        ct = self.ct
        got = ct.c_size_t(0)
        buf = ct.create_string_buffer(data, len(data))
        return bool(self.k.WriteProcessMemory(self.h, addr, buf, len(data), ct.byref(got))) \
            and got.value == len(data)

    def alive(self):
        code = self.wt.DWORD(0)
        return bool(self.k.GetExitCodeProcess(self.h, self.ct.byref(code))) \
            and code.value == self.STILL_ACTIVE

    def close(self):
        if self.h:
            self.k.CloseHandle(self.h)
            self.h = None


def find_processes(name="th_dnh.exe"):
    """[(pid, exe_path)] of running processes with that exe name (Toolhelp; works on XP)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes as wt

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                    ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                    ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                    ("szExeFile", wt.WCHAR * 260)]

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("th32ModuleID", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("GlblcntUsage", wt.DWORD), ("ProccntUsage", wt.DWORD),
                    ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wt.DWORD),
                    ("hModule", wt.HANDLE), ("szModule", wt.WCHAR * 256),
                    ("szExePath", wt.WCHAR * 260)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k.Module32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    invalid = wt.HANDLE(-1).value
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if snap in (None, invalid):
        return []
    res = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = k.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            if pe.szExeFile.lower() == name.lower():
                path = ""
                ms = k.CreateToolhelp32Snapshot(0x8, pe.th32ProcessID)   # TH32CS_SNAPMODULE
                if ms not in (None, invalid):
                    me = MODULEENTRY32W()
                    me.dwSize = ctypes.sizeof(me)
                    if k.Module32FirstW(ms, ctypes.byref(me)):
                        path = me.szExePath
                    k.CloseHandle(ms)
                res.append((pe.th32ProcessID, path))
            ok = k.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k.CloseHandle(snap)
    return res


# ----------------------------------------------------------------------------------
# synthetic process image for tests / --demo (same layout as above)
# ----------------------------------------------------------------------------------
class Image(object):
    def __init__(self):
        self.regions = []
        self.heap_next = 0x20000000
        self.heap = self.region(self.heap_next, 0x100000)

    def region(self, start, size):
        buf = bytearray(size)
        self.regions.append((start, buf))
        return buf

    def alloc(self, size):
        p = self.heap_next
        self.heap_next += (size + 15) & ~15
        return p

    def write(self, addr, data):
        for start, buf in self.regions:
            if start <= addr and addr + len(data) <= start + len(buf):
                buf[addr - start:addr - start + len(data)] = data
                return True
        return False

    def read(self, addr, n):
        for start, buf in self.regions:
            if start <= addr and addr + n <= start + len(buf):
                return bytes(buf[addr - start:addr - start + n])
        return None

    def u32(self, addr, v):
        self.write(addr, struct.pack("<I", v))

    def string(self, addr, text):
        data = text.encode("cp932")
        self.u32(addr + 0x14, len(data))
        if len(data) < 16:
            self.u32(addr + 0x18, 15)
            self.write(addr + 4, data)
        else:
            self.u32(addr + 0x18, len(data) + 16)
            p = self.alloc(len(data) + 16)
            self.write(p, data)
            self.u32(addr + 4, p)


def build_image(values, shared=(), with_code=True, extra_area=True):
    """values: ordered list of (key, float). keys in `shared` get refcount 2."""
    img = Image()
    img.region(0x565000, 0x2000)
    if with_code:
        for addr, data in FINGERPRINTS:
            img.region(addr, len(data))
            img.write(addr, data)
    img.region(0x41F000, 0x100)
    type_real = img.alloc(16)
    img.u32(type_real, 0)
    mgr = img.alloc(0x700)
    img.u32(MGR_PTR, mgr)
    ahead = img.alloc(16)
    img.u32(mgr + AREA_LIST_HEAD, ahead)
    nodes = []
    if extra_area:
        nodes.append(("snapshot", []))
    nodes.append(("", values))
    prev = ahead
    first = None
    for name, vals in nodes:
        node = img.alloc(16)
        area = img.alloc(0x40)
        img.string(area, name)
        img.u32(node + 8, area)
        ehead = img.alloc(16)
        img.u32(area + 0x20, ehead)
        img.u32(area + 0x24, len(vals))
        eprev, efirst = ehead, None
        for key, v in vals:
            en = img.alloc(0x30)
            rep = img.alloc(0x20)
            img.u32(rep, 2 if key in shared else 1)
            img.u32(rep + 4, type_real)
            img.write(rep + 0x18, struct.pack("<d", v))
            img.u32(en + 8, rep)
            img.string(en + 0xC, key)
            if efirst is None:
                efirst = en
            if eprev != ehead:
                img.u32(eprev, en)
            eprev = en
        img.u32(ehead, efirst if efirst else ehead)
        if eprev != ehead:
            img.u32(eprev, ehead)
        if first is None:
            first = node
        if prev != ahead:
            img.u32(prev, node)
        prev = node
    img.u32(ahead, first)
    img.u32(prev, ahead)
    return img


class ImageProc(object):
    """Read/write adapter over an Image (for tests)."""

    def __init__(self, img):
        self.img = img

    def read(self, a, n):
        return self.img.read(a, n)

    def write(self, a, d):
        return self.img.write(a, d)
