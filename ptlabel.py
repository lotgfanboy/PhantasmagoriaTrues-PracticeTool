# -*- coding: utf-8 -*-
"""The "Practice tool" label that the hook draws between the gauges.

The picture is rendered at install time with Windows' own "Lucida Handwriting" (GDI through ctypes) and tinted with
the vertical gradient of the in-game score digits. When that is not possible (no Windows, font missing) the bundled
ptlabel_fallback.png is used instead. Python 3.4 / XP compatible, no third-party modules."""
import os
import struct
import sys
import zlib

W, H = 112, 16
TEXT = "Practice Tool"
FACE = "Lucida Handwriting"
HERE = os.path.dirname(os.path.abspath(__file__))
FALLBACK = os.path.join(HERE, "ptlabel_fallback.png")
# vertical gradient of the in-game numbers: pale yellow-white on top to yellow-green below (sampled from a video)
GRADIENT = [(0.0, (255, 255, 236)), (0.5, (236, 252, 160)), (1.0, (196, 228, 78))]
EDGE = (28, 52, 20)


def gradient_at(t):
    for (t0, c0), (t1, c1) in zip(GRADIENT, GRADIENT[1:]):
        if t <= t1:
            k = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return tuple(int(round(c0[i] + (c1[i] - c0[i]) * k)) for i in range(3))
    return GRADIENT[-1][1]


def render_gdi(text=TEXT, face=FACE, w=W, h=H):
    """Returns a w*h list of 0..255 coverage values drawn with the real font, or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        gdi = ctypes.windll.gdi32
        hdc = gdi.CreateCompatibleDC(0)

        class BIH(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]
        bih = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        gdi.CreateDIBSection.restype = wintypes.HANDLE
        bmp = gdi.CreateDIBSection(hdc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits.value:
            return None
        gdi.SelectObject(hdc, bmp)
        gdi.SetBkMode(hdc, 1)
        gdi.SetTextColor(hdc, 0xFFFFFF)
        best = None
        for size in range(14, 5, -1):                      # biggest size whose text still fits
            font = gdi.CreateFontW(-size, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, face)
            old = gdi.SelectObject(hdc, font)
            buf = ctypes.create_unicode_buffer(64)
            gdi.GetTextFaceW(hdc, 64, buf)
            if buf.value.lower() != face.lower():
                gdi.SelectObject(hdc, old)
                gdi.DeleteObject(font)
                return None                                # the font is not installed: do not fake it
            sz = wintypes.SIZE()
            gdi.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(sz))
            if sz.cx <= w - 4 and sz.cy <= h + 3:
                ctypes.memset(bits, 0, w * h * 4)
                gdi.TextOutW(hdc, (w - sz.cx) // 2, (h - sz.cy) // 2, text, len(text))
                best = ctypes.string_at(bits.value, w * h * 4)
                gdi.SelectObject(hdc, old)
                gdi.DeleteObject(font)
                break
            gdi.SelectObject(hdc, old)
            gdi.DeleteObject(font)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(hdc)
        if best is None:
            return None
        cov = [max(best[i], best[i + 1], best[i + 2]) for i in range(0, w * h * 4, 4)]
        return cov if any(cov) else None
    except Exception:
        return None


def png_from_coverage(cov, w=W, h=H):
    """Gradient fill with a thin dark edge, as an RGBA PNG (bytes)."""
    rows = []
    for y in range(h):
        col = gradient_at(y / float(h - 1))
        row = bytearray([0])
        for x in range(w):
            a = cov[y * w + x]
            edge = 0
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                xx, yy = x + dx, y + dy
                if 0 <= xx < w and 0 <= yy < h:
                    edge = max(edge, cov[yy * w + xx])
            if a >= 255 or edge == 0:
                r, g, b = col
                out_a = a
            else:                                          # blend body over the dark edge
                t = a / 255.0
                r, g, b = [int(col[i] * t + EDGE[i] * (1 - t)) for i in range(3)]
                out_a = max(a, int(edge * 0.75))
            if a == 0 and edge:
                r, g, b = EDGE
                out_a = int(edge * 0.75)
            row += bytes((r, g, b, out_a))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def make_png():
    """(png bytes, 'Lucida Handwriting' | 'fallback')."""
    cov = render_gdi()
    if cov is not None:
        return png_from_coverage(cov), FACE
    with open(FALLBACK, "rb") as f:
        return f.read(), "fallback"
