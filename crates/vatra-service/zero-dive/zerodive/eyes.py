"""What is on screen: pixels, plus the real controls the system knows about.

Control reading runs in its own process. One frozen app can block such a call for seconds;
isolating it means ZeroDive can give up on time and restart the reader.
"""
from __future__ import annotations

import base64
import io
import multiprocessing as mp
import re
import time
from dataclasses import dataclass, field

import numpy as np

from .system import MAC, desktop

ROLES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50006: "image",
    50007: "listitem", 50008: "list", 50009: "menu", 50011: "menuitem", 50013: "radio", 50015: "slider",
    50016: "spinner", 50018: "tabs", 50019: "tab", 50020: "text", 50023: "tree", 50024: "treeitem",
    50025: "custom", 50026: "group", 50028: "grid", 50029: "cell", 50030: "document", 50031: "button",
    50035: "header", 50036: "table",
}
ACTIONABLE = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider",
              "spinner", "tab", "treeitem", "cell", "document", "header"}


@dataclass
class Control:
    id: int
    role: str
    name: str
    rect: desktop.Rect
    value: str = ""
    state: str = ""          # "on", "off", "selected", "expanded", ...
    enabled: bool = True
    focused: bool = False
    auto_id: str = ""
    key: tuple = ()          # UI Automation runtime id: stays the same while the control exists
    hwnd: int = 0

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    def signature(self) -> tuple:
        # Focus is left out on purpose: a dead button still takes focus when clicked.
        return self.role, self.name, self.value, self.state, self.enabled


@dataclass
class Scene:
    window: desktop.Window | None
    controls: list[Control] = field(default_factory=list)
    truncated: bool = False
    readable: bool = True    # False when the app did not answer in time
    taken: float = 0.0

    def by_id(self, cid: int) -> Control | None:
        return self.controls[cid - 1] if 0 < cid <= len(self.controls) else None

    @property
    def focused(self) -> Control | None:
        return next((c for c in self.controls if c.focused), None)

    def signature(self) -> tuple:
        win = (self.window.hwnd, self.window.title) if self.window else None
        return win, frozenset(c.signature() for c in self.controls)


# The buttons of the window itself. A Mac calls them "close button" and "full screen button".
_FRAME = re.compile(r"(?:(?:minimi[sz]e|maximi[sz]e|restore|close|zoom|(?:enter |exit )?full ?screen)(?: button)?|system|help|context help)", re.I)
_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*:/|about:)", re.I)


def tells_nothing(scene: Scene) -> bool:
    """The system reports nothing inside this window: no button, no field, no words. Only a screenshot shows what is in it.
    A small dialog with two buttons does tell enough. The window's own buttons and title and the menu bar of a Mac do not count."""
    if not scene.readable:
        return True
    title = scene.window.title.strip() if scene.window else ""
    for c in scene.controls:
        if c.hwnd < 0 or _FRAME.fullmatch(c.name.strip()) or c.role == "document" and _ADDRESS.match(c.value):
            continue                         # the last one is a web page: the page itself, not something on it
        if c.role in ("edit", "document") or c.name and (c.role in ACTIONABLE or c.role == "text" and c.name.strip() != title):
            return False
    return True


def hides(scene: Scene) -> bool:
    """Does the window keep most of its controls to itself, as Blender and games do? Then a name that is not on the list may still be in the picture."""
    return tells_nothing(scene) or sum(c.role in ACTIONABLE and bool(c.name) for c in scene.controls) < 8


def labels(controls: list[Control]) -> dict[int, str]:
    """What stands next to each of several buttons that look the same: {id: "Oat milk"} for one of nine "Add to cart"."""
    groups: dict[tuple, list[Control]] = {}
    for c in controls:
        if c.role in ACTIONABLE and c.name and c.role not in ("document", "cell"):
            groups.setdefault((c.role, c.name), []).append(c)
    texts = [c for c in controls if c.name and len(c.name) < 200 and c.role in ("text", "link", "header", "listitem", "cell", "image", "group")][:400]
    out: dict[int, str] = {}
    for (_, name), same in groups.items():
        if not 1 < len(same) <= 80:
            continue
        near: dict[int, list] = {}
        for order, t in enumerate(texts):
            if t.name == name or any(c.rect[0] >= t.rect[0] and c.rect[1] >= t.rect[1] and c.rect[2] <= t.rect[2] and c.rect[3] <= t.rect[3] for c in same):
                continue                     # its own caption, or something around it
            gap = lambda c: max(t.rect[0] - c.rect[2], c.rect[0] - t.rect[2], 0) ** 2 + max(t.rect[1] - c.rect[3], c.rect[1] - t.rect[3], 0) ** 2
            closest = min(same, key=gap)
            near.setdefault(closest.id, []).append((gap(closest), order, t.name))
        for id_, found in near.items():
            words = [w for _, w in sorted((order, w) for _, order, w in sorted(found)[:2])]
            out[id_] = " ".join(dict.fromkeys(" ".join(words).split("\n")))[:80]
    return out


# --- reader process ---------------------------------------------------------------------------
_PROPS = (30000, 30001, 30003, 30005, 30008, 30010, 30011, 30019, 30022, 30045, 30070, 30079, 30086)


def _reader(conn) -> None:
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U

    uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
    uia.ConnectionTimeout = uia.TransactionTimeout = 1500
    cache = uia.CreateCacheRequest()
    for prop in _PROPS:
        cache.AddProperty(prop)
    cache.TreeScope = 7
    cache.TreeFilter = uia.ControlViewCondition
    conn.send("ready")

    def get(el, prop, default=None):
        try:
            v = el.GetCachedPropertyValueEx(prop, True)
        except Exception:
            return default
        return default if v is None or not isinstance(v, (str, int, float, bool, tuple)) else v

    def walk(hwnd: int, limit: int, out: list) -> bool:
        root = uia.ElementFromHandleBuildCache(hwnd, cache)
        stack, seen = [root], 0
        while stack:
            el = stack.pop()
            seen += 1
            if seen > limit:
                return True
            kids = el.GetCachedChildren()
            if kids:
                stack.extend(kids.GetElement(i) for i in range(kids.Length - 1, -1, -1))
            r = el.CachedBoundingRectangle
            if r.right - r.left < 2 or r.bottom - r.top < 2 or el.CachedIsOffscreen:
                continue
            role = ROLES.get(el.CachedControlType, "")
            if not role:
                continue
            toggle, sel, exp = get(el, 30086), get(el, 30079), get(el, 30070)
            state = {0: "off", 1: "on", 2: "mixed"}.get(toggle, "") if toggle is not None else ""
            if sel is True:
                state = (state + " selected").strip()
            if exp in (0, 1) and role in ("combobox", "menuitem", "treeitem", "button"):
                state = (state + (" expanded" if exp else " collapsed")).strip()
            out.append(dict(role=role, name=(el.CachedName or "").strip(), rect=(r.left, r.top, r.right, r.bottom),
                            value="(password)" if get(el, 30019) else str(get(el, 30045, "") or ""), state=state, enabled=bool(el.CachedIsEnabled),
                            focused=bool(el.CachedHasKeyboardFocus), auto_id=el.CachedAutomationId or "",
                            key=tuple(get(el, 30000, ()) or ()), hwnd=hwnd))
        return False

    while True:
        try:
            token, hwnds, limit, _ = conn.recv()
        except (EOFError, OSError):
            return
        out: list = []
        truncated, ok = False, True
        for i, hwnd in enumerate(hwnds):
            try:
                truncated |= walk(hwnd, limit, out)
            except Exception:
                ok = ok and i > 0  # only the main window failing makes the scene unreadable
        conn.send((token, out, truncated, ok))


class ControlReader:
    def __init__(self):
        self._token = 0
        self._start()

    def _start(self) -> None:
        if MAC:
            from .mac_reader import reader
        else:
            reader = _reader
        ctx = mp.get_context("spawn")
        self._conn, child = ctx.Pipe()
        self._proc = ctx.Process(target=reader, args=(child,), daemon=True)
        self._proc.start()
        child.close()
        self._ready = False
        self._busy_since = 0.0

    def close(self) -> None:
        self._proc.terminate()

    def _wait_ready(self) -> None:
        if not self._ready:
            if not self._conn.poll(20):
                raise RuntimeError("the control reader did not start")
            self._conn.recv()
            self._ready = True

    def read(self, hwnds: list[int], timeout: float = 0.6, limit: int = 1500):
        self._wait_ready()
        if MAC:
            timeout = max(timeout, 1.5)      # a Mac tells about its controls more slowly
        if self._busy_since:
            if time.perf_counter() - self._busy_since > 3:
                self._proc.terminate()
                self._start()
                self._wait_ready()
            else:
                while self._conn.poll(0):  # drain answers that arrived too late
                    if self._conn.recv()[0] == self._token:
                        self._busy_since = 0.0
                if self._busy_since:
                    return None
        self._token += 1
        self._conn.send((self._token, hwnds, limit, timeout))
        end = time.perf_counter() + timeout
        while (left := end - time.perf_counter()) > 0:
            if self._conn.poll(left):
                token, controls, truncated, ok = self._conn.recv()
                if token == self._token:
                    return controls, truncated, ok
        self._busy_since = time.perf_counter()
        return None


# --- pixels -----------------------------------------------------------------------------------
class Screen:
    """Keeps the newest frame. On a still screen a grab costs well under a millisecond."""

    def __init__(self):
        self._cam = None
        self._last: np.ndarray | None = None
        self._origin = (0, 0)
        import mss
        self._mss = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        if not MAC and len(self._mss.monitors) == 2:  # one real monitor: the fast path covers everything
            try:
                import dxcam
                self._cam = dxcam.create(output_color="RGB")
            except Exception:
                self._cam = None

    def frame(self) -> np.ndarray:
        if self._cam is not None:
            try:
                new = self._cam.grab()
                if new is not None:
                    self._last = new
                if self._last is not None:
                    return self._last
            except Exception:
                self._cam = None  # display mode changed or the desktop was locked
        area = self._mss.monitors[0]
        self._origin = (area["left"], area["top"])
        shot = self._mss.grab(area)
        self._last = np.asarray(shot)[:, :, 2::-1].copy()
        return self._last

    def crop(self, rect: desktop.Rect) -> tuple[np.ndarray, desktop.Rect]:
        if MAC:
            return self._part(rect)
        img = self.frame()
        ox, oy = self._origin
        h, wd = img.shape[:2]
        l, t = max(rect[0] - ox, 0), max(rect[1] - oy, 0)
        r, b = min(rect[2] - ox, wd), min(rect[3] - oy, h)
        if r - l < 2 or b - t < 2:
            l, t, r, b = 0, 0, wd, h
        return img[t:b, l:r], (l + ox, t + oy, r + ox, b + oy)

    def _part(self, rect: desktop.Rect) -> tuple[np.ndarray, desktop.Rect]:
        """A Mac copies the whole screen slowly, so only this part of it is asked for."""
        x, y, wd, h = desktop.virtual_screen()
        l, t, r, b = max(rect[0], x), max(rect[1], y), min(rect[2], x + wd), min(rect[3], y + h)
        if r - l < 2 or b - t < 2:
            l, t, r, b = x, y, x + wd, y + h
        shot = self._mss.grab({"left": l, "top": t, "width": r - l, "height": b - t})
        return np.asarray(shot)[:, :, 2::-1].copy(), (l, t, r, b)

    def thumb(self, rect: desktop.Rect) -> np.ndarray:
        return self.crop(rect)[0][::3, ::3].astype(np.int16)

    def jpeg(self, rect: desktop.Rect, max_edge: int = 1280, quality: int = 80) -> tuple[str, tuple[int, int], desktop.Rect]:
        from PIL import Image
        img, actual = self.crop(rect)
        im = Image.fromarray(img)
        if max(im.size) > max_edge:
            im.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality)
        return base64.b64encode(buf.getvalue()).decode(), im.size, actual


_HUES = {"red": ((0, 14), (345, 360)), "orange": ((14, 50),), "yellow": ((44, 70),), "green": ((75, 165),), "cyan": ((165, 200),),
         "blue": ((200, 260),), "purple": ((260, 300),), "pink": ((300, 345),)}


def nearest_dot(img: np.ndarray, colour: str, at: tuple[int, int], skip: list = (), reach: int = 300) -> tuple[int, int] | None:
    """The middle of the nearest small spot of a strong colour, in pixels of the picture. A model points tens of pixels beside it."""
    x0, y0 = max(at[0] - reach, 0), max(at[1] - reach, 0)
    part = img[y0:at[1] + reach, x0:at[0] + reach].astype(np.float32)
    if not part.size:
        return None
    high, low = part.max(axis=2), part.min(axis=2)
    spread = np.maximum(high - low, 1e-3)
    r, g, b = part[..., 0], part[..., 1], part[..., 2]
    if colour == "white":
        mask = low > 235
    elif colour == "black":
        mask = high < 40
    else:
        hue = np.where(high == r, (g - b) / spread % 6, np.where(high == g, (b - r) / spread + 2, (r - g) / spread + 4)) * 60
        mask = np.any([(hue >= a) & (hue <= z) for a, z in _HUES[colour]], axis=0) & (high > 140) & (spread > 0.6 * high)
    for l, t, r_, b_ in skip:                # buttons and small pictures may have the same colour
        mask[max(t - y0, 0):max(b_ - y0, 0), max(l - x0, 0):max(r_ - x0, 0)] = False
    ys, xs = np.nonzero(mask)
    order = np.argsort((xs + x0 - at[0]) ** 2 + (ys + y0 - at[1]) ** 2)
    done = np.zeros_like(mask)
    tries = 0
    for i in order:
        x, y = int(xs[i]), int(ys[i])
        if done[y, x]:
            continue
        tries += 1
        if tries > 60:
            break
        spot, todo = [], [(x, y)]
        done[y, x] = True
        while todo and len(spot) < 4000:
            cx, cy = todo.pop()
            spot.append((cx, cy))
            for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not done[ny, nx]:
                    done[ny, nx] = True
                    todo.append((nx, ny))
        if len(spot) < 12:
            continue                         # a speck, or the edge of a letter
        wide, tall = (max(p[k] for p in spot) - min(p[k] for p in spot) + 1 for k in (0, 1))
        if max(wide, tall) <= 45:
            x, y = round(sum(p[0] for p in spot) / len(spot)), round(sum(p[1] for p in spot) / len(spot))
        elif len(spot) >= 4000 or len(spot) > 0.9 * wide * tall:
            continue                         # a plain area, not dots that touch
        return x + x0, y + y0
    return None


def shrink(jpeg: str, max_edge: int = 768) -> tuple[str, np.ndarray]:
    """A smaller copy of a screenshot to remember, and a tiny one to tell whether the next is any different."""
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(jpeg)))
    tiny = np.asarray(im.convert("RGB").resize((160, 90))).astype(np.int16)
    im.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=75)
    return base64.b64encode(buf.getvalue()).decode(), tiny


def changed_fraction(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 1.0
    return float((np.abs(a - b).max(axis=2) > 24).mean())


class Eyes:
    def __init__(self):
        self.screen = Screen()
        self.reader = ControlReader()

    def close(self) -> None:
        self.reader.close()

    def scene(self, timeout: float = 0.6, hwnd: int = 0) -> Scene:
        """The window in front, or the given one."""
        hwnd = hwnd or desktop.foreground()
        if hwnd and desktop.pid_of(hwnd) in desktop.OWN_PIDS:  # ZeroDive's chat window: look at what is behind it
            hwnd = next((x.hwnd for x in desktop.windows()), 0)
        if not hwnd:
            return Scene(None, readable=False, taken=time.perf_counter())
        win = desktop.describe(hwnd)
        hwnds = [hwnd] + desktop.popups(win)
        got = self.reader.read(hwnds, timeout)
        now = time.perf_counter()
        if got is None:
            return Scene(win, readable=False, taken=now)
        raw, truncated, ok = got
        l, t, r, b = win.rect
        controls: list[Control] = []
        for c in raw:
            cl, ct, cr, cb = c["rect"]
            if c["hwnd"] == hwnd:  # clip to the window; drop what is scrolled out of sight
                cl, ct, cr, cb = max(cl, l), max(ct, t), min(cr, r), min(cb, b)
                if cr - cl < 3 or cb - ct < 3:
                    continue
                c["rect"] = (cl, ct, cr, cb)
            controls.append(Control(id=len(controls) + 1, **c))
        return Scene(win, controls, truncated, ok, now)
