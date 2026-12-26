"""Draws on top of the screen with a pen: circles, arrows, lines, sketches and words. Clicks go straight through it.

It runs in its own process, so drawing never delays a click. It is left out of screen captures, so
ZeroDive's own checks and screenshots do not see the drawings.
"""
from __future__ import annotations

import math
import multiprocessing as mp
import os
import time
from dataclasses import dataclass, field

from . import ink
from .system import desktop

Rect = desktop.Rect
SHAPES = ("circle", "box", "underline", "highlight", "cross", "tick", "arrow", "line", "path", "text")


@dataclass
class Drawing:
    """One thing drawn for the user, in screen pixels."""
    shape: str = "circle"
    rect: Rect | None = None                 # what it is drawn around, or the area it fills
    points: list = field(default_factory=list)
    text: str = ""
    colour: str = "orange"
    size: float = 1.0                        # 1 is normal, 1.7 is big or thick
    id: int = 0                              # a new id is drawn stroke by stroke; a known one just moves
    point: bool = True                       # an arrow from the words to the thing


def hide_from_capture(hwnd: int) -> None:
    if os.environ.get("ZERODIVE_SHOW_IN_CAPTURE") != "1":  # set only by the tests that photograph the marks
        desktop.hide_from_capture(hwnd)


def _overlap(a: Rect, b: Rect) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def place_label(box: Rect, size: tuple[int, int], screen: Rect, avoid: list[Rect], gap: int = 56) -> Rect:
    """Where the label goes: on screen, near the box, and not on top of any marked control or other label."""
    w, h = size
    l, t, r, b = box
    cx, cy = (l + r) // 2, (t + b) // 2
    best = None
    for far in (gap, gap * 2, gap * 4):
        spots = [(r + far, cy - h // 2), (l - far - w, cy - h // 2), (cx - w // 2, b + far), (cx - w // 2, t - far - h),
                 (r + far, b + far), (l - far - w, b + far), (r + far, t - far - h), (l - far - w, t - far - h)]
        for order, (x, y) in enumerate(spots):
            fx = min(max(x, screen[0] + 8), screen[2] - w - 8)
            fy = min(max(y, screen[1] + 8), screen[3] - h - 8)
            spot = (fx, fy, fx + w, fy + h)
            cost = (sum(_overlap(spot, a) for a in [box, *avoid]), abs(fx - x) + abs(fy - y) + far + order)
            if best is None or cost < best[0]:
                best = (cost, spot)
        if best[0][0] == 0:
            break
    return best[1]


def edge_point(box: Rect, toward: tuple[float, float]) -> tuple[float, float]:
    """The point on the edge of the box nearest to the straight line from its centre towards a point."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if not dx and not dy:
        return cx, cy
    scale = min((box[2] - box[0]) / 2 / abs(dx) if dx else math.inf, (box[3] - box[1]) / 2 / abs(dy) if dy else math.inf)
    return cx + dx * min(scale, 1), cy + dy * min(scale, 1)


class _Painter:
    PEN = 900                            # pen speed: milliseconds for 1000 pixels, within the limits below
    TRAIL, WISP = 0.16, 82               # the wisp behind the pointer: seconds until it is gone, and its length

    def __init__(self):
        self.canvas = ink.Canvas(*desktop.virtual_screen())
        self.unit = desktop.scale()
        self.items: list[Drawing] = []
        self.born: dict[int, float] = {}
        self.ripple: tuple | None = None
        self.trail: list[tuple] = []     # where ZeroDive moved the pointer: x, y, when
        self.shown = False
        self.moving = False              # an animation is going on

    def _plan(self, d: Drawing, taken: list[Rect], number: int):
        """Everything a drawing consists of: its strokes, its words and where they go."""
        u = self.unit
        lines = [] if d.shape in ("text", "highlight") else ink.strokes(d.shape, d.rect, d.points, u, d.id)
        words = (f"{number}. " if number else "") + d.text if d.text or number else ""
        size, plate = round(16 * u * (1 + (d.size - 1) * 0.5)), None
        if d.shape == "text":
            size, words = round(30 * u * d.size), d.text
            x, y = d.points[0]
            screen = desktop.monitor_rect(int(x), int(y))
            wide, high = self.canvas.measure(words, size, min(900 * u, screen[2] - screen[0] - 40))
            x, y = min(max(x - wide / 2, screen[0] + 8), screen[2] - wide - 8), min(max(y - high / 2, screen[1] + 8), screen[3] - high - 8)
            plate = (round(x), round(y), round(x + wide), round(y + high))
        elif words:
            m = round(9 * u)
            wide, high = self.canvas.measure(words, size, 300 * u)
            box = d.rect or _bounds(d.points[:1] if d.shape in ("arrow", "line") else d.points)
            if lines and d.rect:
                box = _bounds([q for stroke in lines for q in stroke])
            around = tuple(round(v) for v in box)
            screen = desktop.monitor_rect((around[0] + around[2]) // 2, (around[1] + around[3]) // 2)
            pointed = d.point and d.shape not in ("arrow", "line", "path")
            plate = place_label(around, (wide + 2 * m, high + round(1.2 * m)), screen, taken, round((46 if pointed else 12) * u))
            if pointed:
                centre = ((plate[0] + plate[2]) / 2, (plate[1] + plate[3]) / 2)
                tip = edge_point(around, centre)
                gone = math.dist(tip, centre) or 1
                tip = (tip[0] + (centre[0] - tip[0]) / gone * 5 * u, tip[1] + (centre[1] - tip[1]) / gone * 5 * u)
                lines = lines + ink.arrow(edge_point(plate, tip), tip, u, 0.2 if d.id % 2 else -0.2)
        return lines, words, size, plate

    def _venom(self, now: float) -> None:
        """A faint dark wisp right behind the pointer. It draws in as soon as the pointer rests."""
        self.trail = [p for p in self.trail if now - p[2] < self.TRAIL]
        if not self.trail:
            return
        u, (x, y, t) = self.unit, self.trail[-1]
        whole = left = self.WISP * u * (1 - (now - t) / self.TRAIL)
        wisp = [(x, y)]                          # from the pointer backwards
        for x0, y0, t0 in reversed(self.trail[:-1]):
            long = math.dist((x0, y0), (x, y))
            if t - t0 > 0.12 or left <= 0:       # it stood still in between, or this is long enough
                break
            steps = max(1, math.ceil(long / (5 * u)))
            for n in range(1, steps + 1):
                gone = whole - left + long * n / steps
                if not long or gone > whole:
                    break
                sway = math.sin(gone / (12 * u)) * 2.4 * u * gone / whole
                wisp.append((x + (x0 - x) * n / steps - (y0 - y) / long * sway, y + (y0 - y) * n / steps + (x0 - x) / long * sway))
            left -= long
            x, y, t = x0, y0, t0
        # Whole lines on top of each other, each shorter and wider: thin and faint at the end, without seams.
        for share, wide, colour, alpha in ((1, 4.8, 0x4F8A45, 26), (1, 1.8, 0x0B0D0C, 50), (0.75, 3, 0x0B0D0C, 45), (0.5, 4.2, 0x0B0D0C, 45), (0.28, 5.4, 0x0B0D0C, 45)):
            self.canvas.line(wisp[:max(2, round(len(wisp) * share))], colour, wide * u, alpha)

    def draw(self) -> None:
        c, u, now = self.canvas, self.unit, time.perf_counter()
        c.clear()
        self.moving = False
        taken = [tuple(d.rect) for d in self.items if d.rect]
        steps = [d.id for d in self.items if d.text and d.point and d.shape not in ("text", "arrow", "line", "path")]
        count = 0
        for d in self.items:
            labelled = len(steps) > 1 and d.id in steps
            count += labelled
            lines, words, size, plate = self._plan(d, taken, count if labelled else 0)
            if plate:
                taken.append(plate)
            colour = ink.COLOURS.get(d.colour, ink.COLOURS["orange"])
            spent = (now - self.born.setdefault(d.id, now)) * 1000
            if d.shape == "highlight":
                l, t, r, b = d.rect
                grown = min(1, spent / 260)
                c.fill((l - 3, t - 2, round(l + (r - l + 6) * grown), b + 2), colour if d.colour != "orange" else ink.COLOURS["yellow"], 95, 5 * u)
                spent -= 260
            for stroke in lines:
                long = sum(math.dist(a, b) for a, b in zip(stroke, stroke[1:]))
                needs = min(620, max(90, long * self.PEN / 1000 / u))
                if spent <= 0:
                    break
                k = min(1, spent / needs)
                c.ink(ink.part(stroke, 1 - (1 - k) ** 1.8), colour, 4 * u * d.size)     # quick at first, slower at the end
                spent -= needs
            if words and spent > 0:
                fade = min(1, spent / 160)
                if d.shape == "text":
                    c.outlined(words, plate[0], plate[1], size, plate[2] - plate[0] + 4, colour, fade)
                else:
                    m = round(9 * u)
                    c.fill(plate, 0x14161B, int(232 * fade), 9 * u)
                    c.words(words, plate[0] + m, plate[1] + round(0.6 * m), size, plate[2] - plate[0], 0xFFFFFF, fade)
            if spent < 170:
                self.moving = True
        if self.trail:
            self._venom(now)
            self.moving = True               # once more after the last of it, to wipe the screen
        if self.ripple:
            x, y, begun = self.ripple
            k = (now - begun) / 0.42
            if k >= 1:
                self.ripple = None
            else:
                r = (7 + 19 * k) * u
                ring = [(x + r * math.cos(i / 32 * math.tau), y + r * math.sin(i / 32 * math.tau)) for i in range(33)]
                c.ink(ring, ink.COLOURS["blue"], 3 * u, 1 - k)
                self.moving = True
        wanted = bool(self.items or self.ripple or self.trail)
        if wanted or self.shown:
            c.show()
        if wanted != self.shown:
            c.visible(wanted)
            self.shown = wanted

    def take(self, kind: str, value) -> None:
        if kind == "marks":
            if not self.shown and value:
                self.canvas.visible(True)        # on top of windows that came up since
                self.shown = True
            self.items = value
            self.born = {k: v for k, v in self.born.items() if any(d.id == k for d in value)}
        elif kind == "trail":
            self.trail.append((*value, time.perf_counter()))
        elif kind == "flash":
            self.ripple = ((value[0] + value[2]) / 2, (value[1] + value[3]) / 2, time.perf_counter())


def _bounds(points: list) -> Rect:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlay(conn) -> None:
    painter = _Painter()
    hide_from_capture(painter.canvas.hwnd)
    conn.send(painter.canvas.hwnd)
    while True:
        try:
            dirty = painter.moving
            if conn.poll(0.012 if painter.moving else 0.25):
                while conn.poll():
                    kind, value = conn.recv()
                    if kind == "quit":
                        return
                    painter.take(kind, value)
                    dirty = True
        except (EOFError, OSError):
            return
        painter.canvas.pump()
        if dirty:
            painter.draw()


class Overlay:
    def __init__(self):
        ctx = mp.get_context("spawn")
        self._conn, child = ctx.Pipe()
        self._proc = ctx.Process(target=_overlay, args=(child,), daemon=True)
        self._proc.start()
        child.close()
        desktop.OWN_PIDS.add(self._proc.pid)
        self.hwnd = 0
        self._last: list = []

    def ready(self, timeout: float = 30) -> bool:      # the first start on a slow computer takes more than 10
        if not self.hwnd and self._conn.poll(timeout):
            self.hwnd = self._conn.recv()
        return bool(self.hwnd)

    def _send(self, kind: str, value=None) -> None:
        try:
            self._conn.send((kind, value))
        except OSError:
            pass  # drawing is a courtesy; never let it break an action

    def marks(self, items: list[Drawing]) -> None:
        if items != self._last:
            self._last = items
            self._send("marks", items)

    def trail(self, x: int, y: int) -> None:
        """ZeroDive has just moved the pointer there."""
        self._send("trail", (x, y))

    def flash(self, rect: Rect) -> None:
        self._send("flash", rect)

    def close(self) -> None:
        self._send("quit")
        self._proc.join(1)
        if self._proc.is_alive():
            self._proc.terminate()
