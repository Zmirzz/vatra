"""Shapes that look drawn by hand, and a small wrapper around GDI+ (part of Windows) that paints them smoothly. For a Mac see mac_ink.py."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import math
import random
import sys
from ctypes import byref, c_float, c_int, c_uint, c_void_p

Point = tuple[float, float]
Rect = tuple[int, int, int, int]
COLOURS = {"orange": 0xFF6A00, "red": 0xFF3B30, "blue": 0x2F8CFF, "green": 0x2BC253, "yellow": 0xFFD21F, "pink": 0xFF4FA3,
           "purple": 0x9B5CFF, "white": 0xFFFFFF, "black": 0x101114, "cyan": 0x22D3EE}


# --- shapes: each is a list of strokes, and a stroke is a list of points in drawing order -------------------------
def loop(rect: Rect, pad: float, seed: int = 0) -> list[Point]:
    """A quick pen loop around something. The ends overlap a little, as they do on paper."""
    rnd = random.Random(seed)
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    a, b = (rect[2] - rect[0]) / 2, (rect[3] - rect[1]) / 2
    # Close to an ellipse for compact things; flatter sides for wide or tall ones, so the loop stays near them.
    power = min(5.0, 2.3 + 0.55 * (max(a, b) / max(1.0, min(a, b)) - 1))
    grow = 2 ** (1 / power)              # the corners of the thing stay inside the loop
    a, b = min(a * grow + pad, a + pad + 60), min(b * grow + pad, b + pad + 60)
    begin, sweep = math.radians(-118 + rnd.uniform(-10, 10)), math.tau * 1.08
    phase, points = rnd.uniform(0, math.tau), []
    size = min(a, b)
    for i in range(97):
        k = i / 96
        t = begin + sweep * k
        c, s = math.cos(t), math.sin(t)
        r = (abs(c) ** power + abs(s) ** power) ** (-1 / power)
        off = (0.025 * math.sin(2 * t + phase) + 0.015 * math.sin(3 * t + 2 * phase)) * size
        off += (k - 0.5) * min(0.16 * size, 9)       # spirals slightly outwards
        off = max(off, -0.35 * pad)
        points.append((cx + (a + off) * r * c, cy + (b + off) * r * s))
    return points


def smooth(points: list[Point], steps: int = 10) -> list[Point]:
    """A flowing line through the points (Catmull-Rom)."""
    if len(points) < 3:
        return points
    closed = math.dist(points[0], points[-1]) < 1
    p = [points[-2] if closed else points[0], *points, points[1] if closed else points[-1]]
    out = []
    for i in range(1, len(p) - 2):
        a, b, c, d = p[i - 1:i + 3]
        for k in range(steps):
            t = k / steps
            out.append(tuple(0.5 * (2 * b[n] + (c[n] - a[n]) * t + (2 * a[n] - 5 * b[n] + 4 * c[n] - d[n]) * t * t
                                    + (3 * b[n] - a[n] - 3 * c[n] + d[n]) * t ** 3) for n in (0, 1)))
    return out + [points[-1]]


def arrow(tail: Point, tip: Point, unit: float, bend: float = 0.16) -> list[list[Point]]:
    """A curved shaft and a head of two strokes."""
    length = math.dist(tail, tip) or 1
    nx, ny = -(tip[1] - tail[1]) / length, (tip[0] - tail[0]) / length
    mid = ((tail[0] + tip[0]) / 2 + nx * bend * length, (tail[1] + tip[1]) / 2 + ny * bend * length)
    shaft = [tuple((1 - t) ** 2 * tail[n] + 2 * t * (1 - t) * mid[n] + t * t * tip[n] for n in (0, 1)) for t in [i / 30 for i in range(31)]]
    angle = math.atan2(tip[1] - mid[1], tip[0] - mid[0])
    head = min(17 * unit, max(9 * unit, length * 0.3))
    wing = lambda turn, size: (tip[0] - size * math.cos(angle + turn), tip[1] - size * math.sin(angle + turn))
    return [shaft, [wing(0.52, head), tip, wing(-0.58, head * 0.94)]]


def strokes(shape: str, rect: Rect | None, points: list[Point], unit: float, seed: int = 0) -> list[list[Point]]:
    if shape == "path":
        return [smooth(points)]
    if shape == "line":
        return [points[:2]]
    if shape == "arrow":
        return arrow(points[0], points[1], unit)
    l, t, r, b = rect
    pad = 9 * unit
    if shape == "box":
        l, t, r, b = l - pad / 2, t - pad / 2, r + pad / 2, b + pad / 2
        over = 3 * unit
        return [[(l - over, t), (r + over, t + 1)], [(r, t - over), (r - 1, b + over)], [(r + over, b), (l - over, b - 1)], [(l, b + over), (l + 1, t - over)]]
    if shape == "underline":
        y, wave = b + 4 * unit, 1.6 * unit
        first = [(l + (r - l) * k / 24, y + wave * math.sin(k / 24 * math.pi * 1.5 + seed)) for k in range(25)]
        back = [(r - (r - l) * 0.62 * k / 16, y + 5 * unit + wave * math.sin(k / 5)) for k in range(17)]
        return [first + back]
    if shape == "cross":
        return [[(l, t), (r, b)], [(r, t), (l, b)]]
    if shape == "tick":
        return [[(l, t + (b - t) * 0.55), (l + (r - l) * 0.36, b), (r, t)]]
    return [loop(rect, pad, seed)]       # circle


def part(points: list[Point], share: float) -> list[Point]:
    """The first share of a stroke, by length."""
    if share >= 1:
        return points
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    left, out = sum(lengths) * share, [points[0]]
    for (a, b), n in zip(zip(points, points[1:]), lengths):
        if left <= n:
            k = left / n if n else 0
            return out + [(a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)]
        out.append(b)
        left -= n
    return out


# --- painting -----------------------------------------------------------------------------------------------------
class _F(ctypes.Structure):
    _fields_ = [("x", c_float), ("y", c_float), ("w", c_float), ("h", c_float)]


class _Start(ctypes.Structure):
    _fields_ = [("version", c_uint), ("callback", c_void_p), ("a", c_int), ("b", c_int)]


class _Header(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("w", w.LONG), ("h", w.LONG), ("planes", w.WORD), ("bits", w.WORD), ("compression", w.DWORD),
                ("image", w.DWORD), ("xp", w.LONG), ("yp", w.LONG), ("used", w.DWORD), ("important", w.DWORD)]


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class Shapes:
    """What both canvases can do with their own line()."""

    def ink(self, points: list[Point], colour: int, width: float, alpha: float = 1.0) -> None:
        """A pen line with a soft glow, and a thin dark edge so it shows on any background."""
        edge = 0xFFFFFF if colour == COLOURS["black"] else 0
        for extra, tone, strength in ((3.6, colour, 34), (2.3, colour, 60), (1.45, edge, 90)):
            self.line(points, tone, width * extra, int(strength * alpha))
        self.line(points, colour, width, int(255 * alpha))


class Canvas(Shapes):
    """A transparent picture the size of the screen, shown through a window that lets every click through."""

    def __init__(self, x: int, y: int, width: int, height: int):
        self.x, self.y, self.w, self.h = x, y, width, height
        self.g = ctypes.WinDLL("gdiplus")
        user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        self.user = user
        for f in (user.CreateWindowExW, user.GetDC, gdi.CreateCompatibleDC, gdi.CreateDIBSection, gdi.SelectObject):
            f.restype = c_void_p
        token = ctypes.c_size_t()
        self.g.GdiplusStartup(byref(token), byref(_Start(1, None, 0, 0)), None)
        # layered, click-through, no taskbar button, never takes the focus, on top
        self.hwnd = user.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x08000000 | 0x8, "Static", "ZeroDive ink", 0x80000000,
                                         x, y, width, height, None, None, None, None)
        gdi.CreateCompatibleDC.argtypes = [c_void_p]
        gdi.SelectObject.argtypes = [c_void_p, c_void_p]
        gdi.CreateDIBSection.argtypes = [c_void_p, c_void_p, c_uint, c_void_p, c_void_p, w.DWORD]
        self.dc = gdi.CreateCompatibleDC(None)
        self.bits = c_void_p()
        header = _Header(ctypes.sizeof(_Header), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        gdi.SelectObject(self.dc, gdi.CreateDIBSection(self.dc, byref(header), 0, byref(self.bits), None, 0))
        self.bitmap, self.on = c_void_p(), c_void_p()
        self.g.GdipCreateBitmapFromScan0(width, height, width * 4, 0xE200B, self.bits, byref(self.bitmap))
        self.g.GdipGetImageGraphicsContext(self.bitmap, byref(self.on))
        self.g.GdipSetSmoothingMode(self.on, 4)
        self.g.GdipSetTextRenderingHint(self.on, 4)
        self.fonts: dict = {}
        self.family = c_void_p()
        if self.g.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Segoe UI Semibold"), None, byref(self.family)):
            self.g.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Segoe UI"), None, byref(self.family))
        self.format = c_void_p()
        self.g.GdipCreateStringFormat(0, 0, byref(self.format))
        user.UpdateLayeredWindow.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p, c_void_p, c_void_p, w.DWORD, c_void_p, w.DWORD]
        user.ShowWindow.argtypes = [c_void_p, c_int]
        user.SetWindowPos.argtypes = [c_void_p, c_void_p, c_int, c_int, c_int, c_int, c_uint]

    def clear(self) -> None:
        ctypes.memset(self.bits, 0, self.w * self.h * 4)

    def show(self) -> None:
        self.g.GdipFlush(self.on, 1)
        self.user.UpdateLayeredWindow(self.hwnd, None, byref(w.POINT(self.x, self.y)), byref(w.SIZE(self.w, self.h)), self.dc,
                                      byref(w.POINT(0, 0)), 0, byref(_Blend(0, 0, 255, 1)), 2)

    def visible(self, yes: bool) -> None:
        self.user.ShowWindow(self.hwnd, 4 if yes else 0)     # 4: without taking the focus
        if yes:
            self.user.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x13)

    def pump(self) -> None:
        msg = w.MSG()
        while self.user.PeekMessageW(byref(msg), None, 0, 0, 1):
            self.user.DispatchMessageW(byref(msg))

    def line(self, points: list[Point], colour: int, width: float, alpha: int = 255) -> None:
        if len(points) < 2:
            return
        pen, flat = c_void_p(), (c_float * (2 * len(points)))()
        for i, (x, y) in enumerate(points):
            flat[2 * i], flat[2 * i + 1] = x - self.x, y - self.y
        self.g.GdipCreatePen1(alpha << 24 | colour, c_float(width), 2, byref(pen))
        self.g.GdipSetPenLineCap197819(pen, 2, 2, 2)         # round ends and corners
        self.g.GdipSetPenLineJoin(pen, 2)
        self.g.GdipDrawLines(self.on, pen, flat, len(points))
        self.g.GdipDeletePen(pen)

    def _font(self, size: int):
        if size not in self.fonts:
            self.fonts[size] = c_void_p()
            self.g.GdipCreateFont(self.family, c_float(size), 0, 2, byref(self.fonts[size]))
        return self.fonts[size]

    def measure(self, text: str, size: int, wide: float) -> tuple[int, int]:
        box, room = _F(), _F(0, 0, wide, 4000)
        self.g.GdipMeasureString(self.on, ctypes.c_wchar_p(text), -1, self._font(size), byref(room), self.format, byref(box), None, None)
        return math.ceil(box.w), math.ceil(box.h)

    def _round(self, rect: Rect, radius: float):
        path = c_void_p()
        self.g.GdipCreatePath(0, byref(path))
        l, t, r, b = (rect[0] - self.x, rect[1] - self.y, rect[2] - self.x, rect[3] - self.y)
        d = min(2 * radius, r - l, b - t)
        for x, y, begin in ((l, t, 180), (r - d, t, 270), (r - d, b - d, 0), (l, b - d, 90)):
            self.g.GdipAddPathArc(path, c_float(x), c_float(y), c_float(d), c_float(d), c_float(begin), c_float(90))
        self.g.GdipClosePathFigure(path)
        return path

    def fill(self, rect: Rect, colour: int, alpha: int, radius: float = 0) -> None:
        brush, path = c_void_p(), self._round(rect, max(radius, 0.5))
        self.g.GdipCreateSolidFill(alpha << 24 | colour, byref(brush))
        self.g.GdipFillPath(self.on, brush, path)
        self.g.GdipDeletePath(path)
        self.g.GdipDeleteBrush(brush)

    def words(self, text: str, x: float, y: float, size: int, wide: float, colour: int, alpha: float = 1.0) -> None:
        brush = c_void_p()
        self.g.GdipCreateSolidFill(int(255 * alpha) << 24 | colour, byref(brush))
        self.g.GdipDrawString(self.on, ctypes.c_wchar_p(text), -1, self._font(size), byref(_F(x - self.x, y - self.y, wide, 4000)), self.format, brush)
        self.g.GdipDeleteBrush(brush)

    def outlined(self, text: str, x: float, y: float, size: int, wide: float, colour: int, alpha: float = 1.0) -> None:
        """Words written straight on the screen, with a dark edge instead of a plate behind them."""
        path, pen, brush = c_void_p(), c_void_p(), c_void_p()
        self.g.GdipCreatePath(0, byref(path))
        self.g.GdipAddPathString(path, ctypes.c_wchar_p(text), -1, self.family, 0, c_float(size), byref(_F(x - self.x, y - self.y, wide, 4000)), self.format)
        edge = 0xFFFFFF if colour == COLOURS["black"] else 0x101114
        self.g.GdipCreatePen1(int(200 * alpha) << 24 | edge, c_float(size * 0.16), 2, byref(pen))
        self.g.GdipSetPenLineJoin(pen, 2)
        self.g.GdipCreateSolidFill(int(255 * alpha) << 24 | colour, byref(brush))
        self.g.GdipDrawPath(self.on, pen, path)
        self.g.GdipFillPath(self.on, brush, path)
        self.g.GdipDeletePath(path)
        self.g.GdipDeletePen(pen)
        self.g.GdipDeleteBrush(brush)


if sys.platform == "darwin":
    from .mac_ink import Canvas  # noqa: E402, F811 - the same, painted by the Mac
