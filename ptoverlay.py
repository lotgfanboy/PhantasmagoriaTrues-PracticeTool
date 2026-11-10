# -*- coding: utf-8 -*-
"""
ptoverlay - score formatting, the live-values window layout, and finding the game window.

Score styles
  "jp"    Japanese numbering: a unit after every four digits, 点 (points) at the end
          京 = 10^16, 兆 = 10^12, 億 = 10^8, 万 = 10^4          12345678901234 -> 12兆3456億7890万1234点
  "comma" a comma after every three digits                       12345678901234 -> 12,345,678,901,234
Python 3.3+ compatible (the window functions need Windows; everything else is portable).
"""
import sys

JP_UNITS = [(10 ** 16, u"京"), (10 ** 12, u"兆"), (10 ** 8, u"億"), (10 ** 4, u"万")]
JP_POINTS = u"点"
STYLES = ("jp", "comma")


def fmt_score(value, style="comma"):
    """Format a score. value may be float/int/None."""
    if value is None:
        return u"-"
    n = int(value)
    neg = n < 0
    n = abs(n)
    if style == "jp":
        out = u""
        for size, unit in JP_UNITS:
            q, n = divmod(n, size)
            if q:
                out += u"%d%s" % (q, unit)
        if n or not out:
            out += u"%d" % n
        out += JP_POINTS
    else:
        out = u"{:,}".format(n)
    return (u"-" if neg else u"") + out


def fmt_int(value):
    return u"-" if value is None else u"{:,}".format(int(round(value)))


def overlay_rows(status, style="comma"):
    """[(label, text)] for the small live window. Rows without a value are left out."""
    if not status or not status.get("ok"):
        return []
    h, r = status.get("hud", {}), status.get("read", {})
    rows = []

    def add(label, text, value):
        if value is not None:
            rows.append((label, text))
    add(u"Score", fmt_score(h.get("Score"), style), h.get("Score"))
    add(u"Base", fmt_int(h.get("ItemPoint")), h.get("ItemPoint"))
    add(u"Rate", u"%s%%" % fmt_int(h.get("SubRate")), h.get("SubRate"))
    add(u"Multiply", fmt_int(h.get("Rate")), h.get("Rate"))
    if status.get("hook"):
        add(u"Point items", fmt_int(r.get("TR_R_PointCount")), r.get("TR_R_PointCount"))
        add(u"Rate items", fmt_int(r.get("TR_R_RateCount")), r.get("TR_R_RateCount"))
        add(u"Lives / Bombs", u"%s / %s" % (fmt_int(r.get("TR_R_Lives")), fmt_int(r.get("TR_R_Bombs"))),
            r.get("TR_R_Lives"))
        add(u"Graze", fmt_int(r.get("TR_R_Graze")), r.get("TR_R_Graze"))
        add(u"1UP gauge", u"%s%%  (cycle %s)" % (fmt_int(r.get("TR_R_UpGauge")), fmt_int(r.get("TR_R_Cycle"))),
            r.get("TR_R_UpGauge"))
        add(u"Bomb gauge", u"%s%%" % fmt_int(r.get("TR_R_BombGauge")), r.get("TR_R_BombGauge"))
    return rows


def place_beside(rect, w, h, screen_w, screen_h, gap=4):
    """Where to put a w x h window next to the game window rect=(l,t,r,b): right side if it fits,
    else left side, else inside the top-right corner. Always kept on screen."""
    l, t, r, b = rect
    if r + gap + w <= screen_w:
        x, y = r + gap, t
    elif l - gap - w >= 0:
        x, y = l - gap - w, t
    else:
        x, y = r - w - gap, t + gap
    y = max(0, min(y, screen_h - h))
    x = max(0, min(x, screen_w - w))
    return int(x), int(y)


# ---------------------------------------------------------------------------------- Windows only
def game_window_rect(pid):
    """(left, top, right, bottom) of the biggest visible, non-minimised top-level window of the process,
    or None. Needs Windows (ctypes + user32); returns None elsewhere."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    best = [None, 0]

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long)]
    proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lp):
        p = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value != pid or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return 1
        rc = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            area = (rc.right - rc.left) * (rc.bottom - rc.top)
            if area > best[1]:
                best[0], best[1] = (rc.left, rc.top, rc.right, rc.bottom), area
        return 1
    user32.EnumWindows(proto(cb), 0)
    return best[0]


def key_down(vk):
    if sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


HOTKEYS = dict(("F%d" % n, 0x6F + n) for n in range(1, 13))      # F1 = 0x70 ...


def foreground_pid():
    """Process id owning the foreground window, or 0."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    h = u.GetForegroundWindow()
    if not h:
        return 0
    p = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(h, ctypes.byref(p))
    return p.value


def is_foreground(hwnd):
    if sys.platform != "win32":
        return False
    import ctypes
    return ctypes.windll.user32.GetForegroundWindow() == hwnd


def toplevel_hwnd(tk_window):
    """The real top-level window handle of a Tk window."""
    import ctypes
    u = ctypes.windll.user32
    h = tk_window.winfo_id()
    parent = u.GetParent(h)
    return parent or h


def force_foreground(hwnd):
    """Bring a window of this process to the front and give it the keyboard focus even though another
    program (the game) is in the foreground. Returns True when it is foreground afterwards."""
    if sys.platform != "win32":
        return False
    import ctypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    SW_RESTORE = 9
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, SW_RESTORE)
    fg = u.GetForegroundWindow()
    cur = k.GetCurrentThreadId()
    fgt = u.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if fgt and fgt != cur:
        attached = bool(u.AttachThreadInput(cur, fgt, True))
    u.keybd_event(0x12, 0, 0, 0)            # a tap of Alt lifts the foreground lock
    u.keybd_event(0x12, 0, 2, 0)
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    u.SetFocus(hwnd)
    if attached:
        u.AttachThreadInput(cur, fgt, False)
    return u.GetForegroundWindow() == hwnd
