# -*- coding: utf-8 -*-
"""Key bindings for PT Practice: one key, optionally with Ctrl / Shift / Alt.  Python 3.4 / XP compatible.

A binding is stored as text such as "F5", "Ctrl+F5", "Ctrl+Shift+A", "Num5", "Alt+Space".
Modifiers must match exactly: "F5" does not fire while Ctrl is held."""

MODS = [("Ctrl", 0x11), ("Shift", 0x10), ("Alt", 0x12)]
MODIFIER_VKS = set([0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C])

NAMES = {}
for _n in range(1, 25):
    NAMES["F%d" % _n] = 0x6F + _n if _n <= 12 else 0x7C + _n - 13
for _c in range(26):
    NAMES[chr(65 + _c)] = 0x41 + _c
for _d in range(10):
    NAMES[str(_d)] = 0x30 + _d
    NAMES["Num%d" % _d] = 0x60 + _d
NAMES.update({"Space": 0x20, "Enter": 0x0D, "Esc": 0x1B, "Tab": 0x09, "Backspace": 0x08, "Insert": 0x2D,
              "Delete": 0x2E, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Left": 0x25,
              "Up": 0x26, "Right": 0x27, "Down": 0x28, "Pause": 0x13, "ScrollLock": 0x91, "CapsLock": 0x14,
              "Num*": 0x6A, "Num+": 0x6B, "Num-": 0x6D, "Num.": 0x6E, "Num/": 0x6F,
              ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
              "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE})
VK_NAME = dict((v, k) for k, v in NAMES.items())


def parse(spec):
    """'Ctrl+Shift+F5' -> (frozenset of modifier vks, main vk), or None when it is not a valid binding."""
    if not spec:
        return None
    parts = [p.strip() for p in str(spec).split("+")]
    if len(parts) >= 2 and parts[-1] == "" :           # "Ctrl++" style: the key is '+'-less; not supported
        return None
    mods = set()
    key = parts[-1]
    for p in parts[:-1]:
        for name, vk in MODS:
            if p.lower() == name.lower():
                mods.add(vk)
                break
        else:
            return None
    if key.upper() in NAMES:
        vk = NAMES[key.upper()]
    else:
        found = [v for k, v in NAMES.items() if k.lower() == key.lower()]
        if not found:
            return None
        vk = found[0]
    return frozenset(mods), vk


def fmt(mods, vk):
    names = [n for n, v in MODS if v in mods]
    return "+".join(names + [VK_NAME.get(vk, "VK%02X" % vk)])


def normalize(spec):
    p = parse(spec)
    return fmt(*p) if p else None


def is_down(binding, getstate):
    """getstate(vk) -> raw GetAsyncKeyState value.  Returns (down, tapped)."""
    mods, vk = binding
    r = getstate(vk)
    down = bool(r & 0x8000)
    tapped = bool(r & 1)
    for _n, mv in MODS:
        held = bool(getstate(mv) & 0x8000)
        if held != (mv in mods):
            return False, False
    return down, tapped


def poll_capture(getstate):
    """Returns the binding text for the key combination currently held (a non-modifier key plus modifiers), or None."""
    for vk in sorted(VK_NAME):
        if vk in MODIFIER_VKS:
            continue
        if getstate(vk) & 0x8000:
            mods = frozenset(mv for _n, mv in MODS if getstate(mv) & 0x8000)
            return fmt(mods, vk)
    return None
