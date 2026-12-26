"""Runs one action, then looks for proof that it worked. "I sent the click" is never reported as success."""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass

import numpy as np

from .allow import EVERY_TIME, Allowed, kinds
from .eyes import ACTIONABLE, Control, Eyes, Scene, changed_fraction, hides, labels, nearest_dot
from .hands import Hands, InputBlocked, Interrupted
from .overlay import Drawing, Overlay, edge_point
from .script import Action, Target
from .system import MAC, SYSTEM, desktop, keys
from .undo import Field, Steps
from .watch import Surprise, Watch


@dataclass
class Result:
    status: str   # ok: proven | weak: something moved, unproven | fail: did not work | denied: user said no
    note: str = ""
    ms: float = 0.0
    proves: bool = False    # the runner saw the outcome itself, so no second look is needed
    taken: bool = False     # not done or not finished, because the user took the mouse or keyboard
    look: bool = False      # the model should see a picture of what is there now

    @property
    def go_on(self) -> bool:
        return self.status in ("ok", "weak")


# A corner button, and what it may be called.
_CORNER = {"minimize": ("minimize", "minimise"), "maximize": ("maximize", "maximise", "restore"), "close": ("close",)}


class Miss(Exception):
    """The target could not be used."""


class Unseen(Miss):
    """A position on a screenshot, but none was taken. The next step brings one."""


@dataclass
class View:
    """How the image the model saw maps onto the screen."""
    rect: desktop.Rect
    size: tuple[int, int]
    scale: str = "1000"  # "1000": 0-1000 across the image | "px": image pixels | "1": 0-1
    swap: bool = False   # True when the model writes y first

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        if self.swap:
            x, y = y, x
        span = {"1000": (1000, 1000), "1": (1, 1), "px": self.size}[self.scale]
        l, t, r, b = self.rect
        sx, sy = l + x / span[0] * (r - l), t + y / span[1] * (b - t)
        return int(min(max(sx, l), r - 1)), int(min(max(sy, t), b - 1))


def norm(s: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3})", "", re.sub(r"\s+", " ", s.replace("&", "").replace("…", "").replace("...", "")).strip().casefold())  # 1,639 is 1639


def _timeless(s: str) -> str:
    """The name of a button that counts down, such as "Next round 15s", without the time."""
    return re.sub(r"\b\d+\s?(?:s|secs?|seconds?)\b|\b\d{1,2}:\d{2}\b", "<time>", norm(s))


# "Close it, don't save": an order for the button of that name. "Don't save it in that folder" is not.
_NOT_SAVED = re.compile(r"(?:\b(?:don'?t|do not|never|no need to)\s+save|\bwithout\s+saving)(?:\s+(?:it|this|that|them|anything|any|the|my|changes?|files?|work|project))*"
                        r"\s*(?:$|[.,;!?\n]|\b(?:and|just|but|then|please|when|before|button)\b)|\bdiscard\b", re.I)


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\r", "\n")).strip()


RISKY = re.compile(
    r"\b(send|delete|remove|erase|discard|don.?t save|pay|buy|purchase|checkout|place order|order now|submit|publish|post|add to (?:cart|bag|basket)|subscribe|"
    r"tweet|transfer|uninstall|format|reset|sign out|log ?out|shut ?down|restart|empty (?:recycle )?bin|empty trash|move to trash|unsubscribe|"
    r"deactivate|confirm|install|accept|agree|share)\b", re.I)
CONSOLES = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
            "terminal", "iterm", "iterm2", "warp", "ghostty", "kitty", "alacritty", "wezterm", "hyper"}


CHATS = re.compile(r"whatsapp|telegram|discord|slack|teams|signal|messenger|instagram|gmail|outlook|mail|messages|"
                   r"linkedin|\bx\b|twitter|reddit|snapchat", re.I)
REACTIVE = ("button", "link", "menuitem", "checkbox", "radio", "tab", "listitem", "treeitem", "combobox", "header")
TEXT_FIELDS = ("edit", "document", "combobox", "spinner")
NOT_TEXT = ("button", "link", "checkbox", "radio", "slider", "tab", "menuitem", "image", "header")


class Apps:
    """The installed apps, loaded in the background so the first "open" is instant."""

    def __init__(self):
        self._apps: dict[str, str] = {}
        self.shortcuts: list[str] = []   # on the desktop
        self._ready = threading.Event()
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            self._apps = desktop.installed_apps()
        except Exception:
            self._apps = {}
        try:
            for title, path in desktop.desktop_shortcuts().items():
                self.shortcuts.append(title)
                self._apps.setdefault(title, path)
        except OSError:
            pass
        finally:
            self._ready.set()

    def find(self, name: str, wait: float = 15) -> tuple[str, str] | None:
        self._ready.wait(wait)
        want = norm(name)
        if not want:
            return None
        ranked = []
        for title, app_id in self._apps.items():
            have = norm(title)
            if have == want:
                rank = 0
            elif have.startswith(want + " "):
                rank = 1
            elif re.search(rf"\b{re.escape(want)}\b", have):
                rank = 2
            else:
                continue
            ranked.append((rank, len(have), title, app_id))
        if not ranked:
            short = re.sub(r" (?:code|app|application|desktop|browser)$", "", want)      # "Claude Code" lives in the app called Claude
            exact = next(((t, i) for t, i in self._apps.items() if norm(t) == short), None) if short != want else None
            return exact
        best = min(ranked)
        return best[2], best[3]


class Picture:
    """The window before an action: coarse all over, full detail around the spot being touched."""

    def __init__(self, screen, rect: desktop.Rect, spot: tuple[int, int] | None = None):
        self.screen, self.rect = screen, rect
        self.near = (spot[0] - 60, spot[1] - 40, spot[0] + 60, spot[1] + 40) if spot else None
        self.wide, self.close = self._take()
        self.full = screen.crop(rect)[0].copy()

    def detail(self, wait) -> tuple[int, int] | None:
        """Where something small changed for good, such as one word that is bold now. Not a blinking cursor, nor what moves by itself."""
        now = self.screen.crop(self.rect)[0].copy()
        wait(0.12)
        later = self.screen.crop(self.rect)[0]
        if not self.full.shape == now.shape == later.shape:
            return None
        ys, xs = np.nonzero(np.abs(self.full.astype("int16") - now).max(axis=2) > 24)
        if len(xs) and len(xs) < 200_000:
            my, mx = np.nonzero(np.abs(later.astype("int16") - now).max(axis=2) > 24)
            restless = set(zip((my // 24).tolist(), (mx // 24).tolist()))
            calm = np.array([k not in restless for k in zip((ys // 24).tolist(), (xs // 24).tolist())], bool)
            ys, xs = ys[calm], xs[calm]
        if len(xs) < 20 or xs.max() - xs.min() < 4:
            return None
        n = len(xs) // 2                     # a real spot in the middle of the change
        return int(xs[n]) + max(self.rect[0], 0), int(ys[n]) + max(self.rect[1], 0)

    def _take(self):
        wide = self.screen.thumb(self.rect)
        return wide, self.screen.crop(self.near)[0].astype("int16") if self.near else None

    def changed(self) -> bool:
        wide, close = self._take()
        if close is not None and changed_fraction(self.close, close) * close.shape[0] * close.shape[1] >= 12:
            return True
        return changed_fraction(self.wide, wide) > 0.0004


@dataclass
class Mark:
    """Something drawn for the user. It follows its control or window, and hides while that is out of sight."""
    text: str
    hwnd: int
    control: Control | None
    rect: desktop.Rect | None              # where it is now; None while it is hidden
    home: tuple[int, int]                # the corner of the window when it was drawn, for drawings that are not on a control
    shape: str = "circle"
    colour: str = "orange"
    size: float = 1.0
    points: tuple = ()
    first: desktop.Rect | None = None      # where it was drawn
    id: int = 0


class Runner:
    STILL = 2.5      # a screen without any movement for this long is not loading any more
    REACT = 0.7      # how long an app gets to show a reaction
    FIND = 4.0       # how long to wait for a control to appear

    MARK_SECONDS = 120

    def __init__(self, eyes: Eyes, hands: Hands, confirm=None, log=None, overlay: Overlay | None = None):
        self.overlay = overlay
        if overlay:
            hands.on_move = overlay.trail
        self.locate = None               # asks the model where something is in the picture of the window
        self.task = ""                   # what the user asked, to catch mix-ups
        self.hurry = False               # a clock is running in a game, so long waits lose it
        self.closed = (0, "")            # the window that was just closed: handle, title
        self.refused: set[str] = set()   # what the user said no to during this task
        self.allowed = Allowed()         # and what they said yes to for longer than once
        self.marks: list[Mark] = []
        self._marked_at = 0.0
        self._drawn = 0                  # how many drawings so far; each gets a number of its own
        self.eyes, self.hands = eyes, hands
        self.confirm = confirm or (lambda text: desktop.ask_user(text))
        self.log = log or (lambda *_: None)
        self.apps = Apps()
        self.seen: Scene | None = None   # what the model was shown when it wrote its lines
        self.view: View | None = None
        self._last_click: tuple | None = None
        self.slow_apps: set[str] = set()
        self._awake: set[int] = set()    # browser windows that already build their control tree
        self.browser: list[str] = []     # program and options that open a web link
        self._command_ok = False         # the user just approved the command that Enter would run
        self._front_pid = 0              # whose window was in front after the last action
        self.watch = Watch(eyes, hands.sleep)    # notices what comes up by itself
        hands.on_type = self.watch.typing
        self.steps = Steps(self)         # what was done, to take it back
        self.missed = ""                 # a question behind the window that the model is shown

    # --- entry ----------------------------------------------------------------------------
    def run(self, action: Action) -> Result:
        start, first = time.perf_counter(), self.hands.sent
        was = self.steps.before(action)
        if action.verb not in ("expect", "wait"):
            self.watch.acts(action)
        for again in (True, True, False):
            sent = self.hands.sent
            try:
                self.hands.check()
                if action.verb not in ("expect", "wait"):
                    self.hands.give_way()        # the user has the mouse now
                self.hands.regain()
                if action.verb not in ("expect", "wait", "close"):
                    self.closed = (0, "")
                if self.hands.meddled and action.verb not in ("expect", "wait"):
                    raise Interrupted()
                result = getattr(self, "do_" + action.verb)(action)
            except Interrupted:
                if again and not self.hands.meddled and self.hands.sent == sent:
                    continue                     # they only moved the mouse, and nothing had been done yet: start over
                result = Result("fail", "the user took the mouse or keyboard, so this was not done or not finished", taken=True)
            except Surprise as e:
                result = Result("fail", str(e), look=True)
            except (Miss, InputBlocked) as e:
                result = Result("fail", str(e), look=isinstance(e, Unseen))
            finally:
                self.watch.typing_in = 0
            break
        if was is not None:
            self.steps.after(action, was, result, self.hands.sent != first)
        if action.verb not in ("expect", "wait"):
            self.watch.when = time.perf_counter()
        result.proves = result.proves or result.status == "ok" and action.verb in ("open", "close", "focus", "minimize", "maximize", "hover")
        front = desktop.pid_of(desktop.foreground()) if desktop.foreground() else 0
        self._front_pid = 0 if front in desktop.OWN_PIDS else front        # the user may have opened our settings meanwhile
        result.ms = (time.perf_counter() - start) * 1000
        return result

    def look(self) -> Scene:
        """Fresh scene for the model. Chromium builds its control tree on first request, so give it a moment."""
        self.hands.give_way()
        self.hands.regain()
        self.hands.meddled = False
        scene = self.eyes.scene(1.0)
        end = time.perf_counter() + 1.2
        while (scene.window and scene.window.hwnd not in self._awake
               and scene.window.cls.startswith(("Chrome_WidgetWin", "Mozilla"))
               and sum(c.role in ACTIONABLE for c in scene.controls) < 12 and time.perf_counter() < end):
            self.hands.sleep(0.12)
            newer = self.eyes.scene(1.0)
            if len(newer.controls) == len(scene.controls) and len(newer.controls) > 25:
                break
            scene = newer
        if scene.window:
            self._awake.add(scene.window.hwnd)
        self.seen = scene
        self.missed = self.watch.begin(scene)
        self._front_pid = scene.window.pid if scene.window else 0
        return scene

    # --- finding things -------------------------------------------------------------------
    def _match_name(self, scene: Scene, target: Target) -> list[Control]:
        want = norm(target.name or "")
        if not want:
            return []
        pool = [c for c in scene.controls if not target.role or c.role == target.role
                or (target.role == "edit" and c.role in ("document", "combobox"))]
        tiers: list[list[Control]] = [[], [], [], []]
        for c in pool:
            have, act = norm(c.name), c.role in ACTIONABLE
            if have == want or (c.auto_id and c.auto_id.casefold() == want):
                tiers[0 if act else 1].append(c)
            elif have and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", have):
                tiers[2 if act else 3].append(c)
        for tier in tiers:
            if tier:
                found = self._collapse(tier)
                if target.near and len(found) > 1:
                    beside, words = labels(scene.controls), norm(target.near)
                    whole = re.compile(rf"(?<!\w){re.escape(words)}(?!\w)")
                    found = [c for c in found if norm(beside.get(c.id, "")) == words] or [c for c in found if whole.search(norm(beside.get(c.id, "")))]
                return found
        # "Next round 15s" says 14s by now. Only when there was, and is, just one such button.
        bare = _timeless(want)
        if bare != want and self.seen:
            alike = lambda controls: self._collapse([c for c in controls if c.role in ACTIONABLE and _timeless(c.name) == bare])
            now = alike(pool)
            if len(now) == 1 and len(alike(self.seen.controls)) == 1:
                return now
        return []

    @staticmethod
    def _collapse(found: list[Control]) -> list[Control]:
        """A button and the wrapper or label drawn on top of it are one thing: keep the innermost."""
        keep: list[Control] = []
        for c in sorted(found, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1])):
            if not any(k.rect[0] >= c.rect[0] - 2 and k.rect[1] >= c.rect[1] - 2 and
                       k.rect[2] <= c.rect[2] + 2 and k.rect[3] <= c.rect[3] + 2 for k in keep):
                keep.append(c)
        return keep

    def _relocate(self, scene: Scene, cid: int) -> Control | None:
        """Where is the control the model saw as #cid right now?"""
        old = self.seen.by_id(cid) if self.seen else None
        if old is None:
            raise Miss(f"there is no #{cid} on the list")
        return self._same_control(scene, old, labels(self.seen.controls).get(cid, ""))

    @staticmethod
    def _same_control(scene: Scene, old: Control, beside: str = "") -> Control | None:
        if old.key:
            for c in scene.controls:
                if c.key == old.key and c.role == old.role and (_timeless(c.name) == _timeless(old.name) or not old.name
                                                                or (c.auto_id and c.auto_id == old.auto_id)):
                    return c
        same = [c for c in scene.controls if (c.role, c.name, c.auto_id) == (old.role, old.name, old.auto_id)]
        if len(same) == 1 and (old.name or old.auto_id):
            return same[0]
        if len(same) > 1 and beside:         # one of many that look the same, on a page that was drawn again
            now = labels(scene.controls)
            same = [c for c in same if now.get(c.id) == beside]
            if len(same) == 1:
                return same[0]
        return None

    def find(self, target: Target, timeout: float | None = None) -> tuple[Control, Scene]:
        """Wait until the target exists, is enabled and has stopped moving."""
        end = time.perf_counter() + (self.FIND if timeout is None else timeout)
        previous, problem, first = None, "", True
        still_since, screen = time.perf_counter(), None
        while True:
            scene = self.eyes.scene()
            if scene.signature() != screen:
                still_since, screen = time.perf_counter(), scene.signature()
            control = None
            if target.id is not None:
                control = self._relocate(scene, target.id)
                problem = f"#{target.id} is no longer on screen"
                meant = self._mixed_up(scene, target.id, control) if control else None
                if meant:
                    raise Miss(f'#{target.id} on the list is {control.role} "{control.name[:40]}", but the task says {target.id}, '
                               f'which fits "{meant.name[:40]}". Use the name')
            else:
                found = self._match_name(scene, target)
                if len(found) == 1:
                    control = found[0]
                elif len(found) > 1:
                    beside = labels(scene.controls)
                    problem = f"{len(found)} controls match {target}: " + "; ".join(
                        f"{c.role} \"{c.name[:40]}\"" + (f' by "{beside[c.id]}"' if beside.get(c.id) else f" at {c.center[0]},{c.center[1]}") for c in found[:9]) + \
                        ". Say which one: " + (f'{found[0].role} "{found[0].name[:40]}"' if len({c.role for c in found}) == len(found)
                                                        else f'"{found[0].name[:40]}" by "the words next to it", or a #number from a fresh list')
                    if time.perf_counter() > end - self.FIND + 0.8:
                        raise Miss(problem)
                else:
                    problem = f"nothing named {target} on screen" + self._similar(scene, target)
            if control and not control.enabled:
                problem, control = f"{target} is greyed out", None
            if control:
                if first or (previous and previous.rect == control.rect):
                    return control, scene
                previous = control
            first = False
            # A screen that has not changed for 2 s is not going to grow the control; ask the model sooner.
            if time.perf_counter() > min(end, still_since + 2.0 if scene.readable else end):
                raise Miss(problem if scene.readable else "the app is not answering")
            self.hands.sleep(0.04)

    def _mixed_up(self, scene: Scene, number: int, control: Control) -> Control | None:
        """The model wrote #17 for the task's "item 17", but place 17 on the list is something else."""
        def has(text: str) -> bool:
            return number in [int(x) for x in re.findall(r"\d{1,6}", text or "")]
        if not has(self.task) or has(control.name):
            return None
        meant = [c for c in scene.controls if c.role in ACTIONABLE and has(c.name)]
        return meant[0] if len(meant) == 1 else None

    @staticmethod
    def _similar(scene: Scene, target: Target) -> str:
        words = set(re.findall(r"\w{3,}", norm(target.name or "")))
        close = [c.name[:40] for c in scene.controls
                 if c.role in ACTIONABLE and words & set(re.findall(r"\w{3,}", norm(c.name)))]
        return f' (similar: {", ".join(repr(x) for x in dict.fromkeys(close[:5]))})' if close else ""

    def _place(self, target: Target) -> tuple[int, int, Control | None, Scene]:
        """Exact screen point for a target."""
        if target.role == "seen":
            l, t, r, b = self._seen(target.name)
            return (l + r) // 2, (t + b) // 2, None, self.eyes.scene()
        if target.role == "place":
            return *self._screen_place(target.name), None, self.eyes.scene()
        if target.name and self.locate and target.role not in ("taskbar", "dot", *_CORNER):
            scene = self.eyes.scene()
            if hides(scene) and not self._match_name(scene, target):       # a button that the app only paints, such as "Don't Save" in Blender
                self.settle(0.8)
                l, t, r, b = self._seen(target.name)
                return (l + r) // 2, (t + b) // 2, None, self.eyes.scene()
        if target.role == "taskbar":
            bar = self._taskbar()
            scene = self.eyes.scene(1.0, hwnd=bar)
            found = self._match_name(scene, Target(name=target.name))
            if len(found) != 1:
                names = [c.name.split("\n")[0][:30] for c in scene.controls if c.role == "button"]
                raise Miss(f'{len(found) or "no"} buttons on the taskbar match "{target.name}". It has: ' + ", ".join(names[:20]))
            return *self._clickable(found[0], scene), found[0], self.eyes.scene()
        if target.role in _CORNER:
            win = self.window(target.name)
            spot = win and desktop.activate(win.hwnd) and self._corner(win.hwnd, target.role)
            if not spot:
                raise Miss(f'no {target.role} button found for "{target.name}"')
            return *spot, None, self.eyes.scene()
        if target.role == "dot":
            x, y = self._dot(target)
            return x, y, None, self.eyes.scene()
        if target.point:
            if not self.view:
                raise Unseen("no screenshot was shown, so x,y means nothing. Here is one")
            x, y = self.view.to_screen(*target.point)
            scene = self.eyes.scene()
            under = [c for c in scene.controls if c.role in ACTIONABLE and c.role != "document"
                     and c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
            small = min(under, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)
            if small and small.rect[2] - small.rect[0] < 400 and small.rect[3] - small.rect[1] < 120:
                x, y = small.center  # snap to the real control
                return x, y, small, scene
            return x, y, None, scene
        control, scene = self.find(target)
        x, y = self._clickable(control, scene)
        return x, y, control, scene

    def _taskbar(self) -> int:
        """The taskbar, brought up first when it hides itself: that takes the pointer at the edge of the screen."""
        bar = desktop.taskbar()
        if not bar:
            raise Miss("there is no taskbar")
        wide, high = desktop.screen_size()

        def up() -> bool:
            l, t, r, b = desktop.frame_rect(bar)
            return l >= -1 and t >= -1 and r <= wide + 1 and b <= high + 1

        if not up():
            l, t, r, b = desktop.frame_rect(bar)
            edge = min(max((l + r) // 2, 0), wide - 1), min(max((t + b) // 2, 0), high - 1)
            for _ in range(4):
                self.hands.glide(*edge)
                if self._settle(up, 0.4):
                    break
                self.hands.move(edge[0] - 3, edge[1])      # it wants to see the pointer move there
            else:
                raise Miss("the taskbar is hidden and did not come up; a full-screen program may be keeping it away")
        return bar

    def _screen_place(self, name: str) -> tuple[int, int]:
        """The taskbar, or an edge, a corner or the middle of the screen."""
        if name == "taskbar":
            bar = self._taskbar()
            l, t, r, b = desktop.frame_rect(bar)
            x, y = (l + r) // 2, (t + b) // 2
            taken = [c.rect for c in self.eyes.scene(1.0, hwnd=bar).controls if c.role == "button"]
            free = [n for n in range(l + 20, r - 20, 10) if not any(c[0] - 8 <= n <= c[2] + 8 for c in taken)]
            return min(free, key=lambda n: abs(n - x), default=x), y      # not on a button, which would open its preview
        wide, high = desktop.screen_size()
        return (0 if "left" in name else wide - 1 if "right" in name else wide // 2,
                0 if "top" in name else high - 1 if "bottom" in name else high // 2)

    def _corner(self, hwnd: int, which: str) -> tuple[int, int] | None:
        """The middle of a window's own minimize, maximize or close button, if nothing covers it."""
        l, t, r, b = desktop.frame_rect(hwnd)
        names = _CORNER[which]
        spots = [] if MAC else [c.center for c in self.eyes.scene(hwnd=hwnd).controls
                 if c.role == "button" and c.enabled and norm(c.name).split(" ")[0] in names
                 and c.rect[1] < t + 45 and c.rect[0] > r - (90 if which == "close" else 260)]
        spots = sorted(spots, reverse=True)[:1]
        if not spots:                    # not on the list, so ask the window itself where they are
            spots = [spot for spot in [desktop.corner(hwnd, which)] if spot]
        for x, y in spots:
            root = desktop.root_at(x, y)
            if root == hwnd or desktop.pid_of(root) in desktop.OWN_PIDS:      # our own bar steps aside for the click
                return x, y
        return None

    def _press_corner(self, hwnd: int, which: str) -> bool:
        """Click it with the mouse, like a person."""
        if desktop.blocks_input(hwnd) or not desktop.activate(hwnd):
            return False
        spot = self._corner(hwnd, which)
        if not spot:
            return False
        self.hands.glide(*spot)
        if desktop.foreground() != hwnd or self._corner_moved(hwnd, spot):
            return False
        self.hands.click(*spot)
        return True

    @staticmethod
    def _corner_moved(hwnd: int, spot: tuple[int, int]) -> bool:
        root = desktop.root_at(*spot)
        return root != hwnd and desktop.pid_of(root) not in desktop.OWN_PIDS

    def _dot(self, target: Target) -> tuple[int, int]:
        x, y = self._spot(target.point)
        scene = self.eyes.scene()
        img, (l, t, r, b) = self.eyes.screen.crop(scene.window.rect if scene.window else self.view.rect)
        size = (r - l) * (b - t)
        skip = [(c.rect[0] - l, c.rect[1] - t, c.rect[2] - l, c.rect[3] - t) for c in scene.controls
                if (c.role in ACTIONABLE or c.role in ("text", "image")) and c.role != "document"
                and 24 ** 2 < (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]) < 0.2 * size]
        found = nearest_dot(img, target.name, (x - l, y - t), skip)
        if not found:
            raise Miss(f"there is no {target.name} dot near {target.point[0]:g},{target.point[1]:g}. Turn or zoom until you see one")
        return found[0] + l, found[1] + t

    def settle(self, seconds: float = 1.5) -> None:
        """Wait until the picture stands still, such as a map that is flying to a place. Video never does, so not for long."""
        window = desktop.foreground()
        if not window:
            return
        rect, end = desktop.frame_rect(window), time.perf_counter() + seconds
        last, calm = self.eyes.screen.thumb(rect), 0
        while time.perf_counter() < end and calm < 2:
            self.hands.sleep(0.12)
            now = self.eyes.screen.thumb(rect)
            calm = calm + 1 if changed_fraction(last, now) < 0.01 else 0
            last = now

    def _clickable(self, c: Control, scene: Scene) -> tuple[int, int]:
        """A point on the control that no other window covers."""
        ours = {scene.window.hwnd, c.hwnd} if scene.window else {c.hwnd}
        l, t, r, b = c.rect
        cx, cy = c.center
        for x, y in ((cx, cy), (l + (r - l) // 4, cy), (r - (r - l) // 4, cy), (cx, t + (b - t) // 4), (cx, b - (b - t) // 4)):
            root = desktop.root_at(x, y)
            if root in ours or (root and desktop.pid_of(root) == desktop.pid_of(c.hwnd)):
                return x, y
        if desktop.pid_of(desktop.root_at(cx, cy)) in desktop.OWN_PIDS:
            return cx, cy                # only our own bar, and that steps aside for the click
        raise Miss(f'"{c.name}" is covered by the window "{desktop.title(desktop.root_at(cx, cy))}"')

    def _ready(self) -> None:
        """The window we work in must be in front and able to receive input."""
        front = desktop.foreground()
        if self._front_pid and front and desktop.pid_of(front) != self._front_pid:
            raise Miss(f'another window came to the front: "{desktop.title(front)[:60]}"')
        if front and desktop.blocks_input(front):
            raise Miss(f'"{desktop.title(front)}" runs as administrator, so {SYSTEM} blocks our input. '
                       "The user has to handle it")

    # --- proof ----------------------------------------------------------------------------
    def _react(self, before: Scene, picture: Picture, act, timeout: float | None = None) -> Result:
        act()
        start = time.perf_counter()
        old, still = before.signature(), self._still(before)
        while True:
            self.hands.sleep(0.015)
            self.hands.regain()          # a click by the user must not pass for our own success
            scene = self.eyes.scene()
            if before.window and not desktop.shown(before.window.hwnd):
                self.closed = (before.window.hwnd, before.window.title)
                return Result("ok", f'that closed "{before.window.title[:60]}"; now in front: "{desktop.title(desktop.foreground())[:60]}"', proves=True)
            if scene.readable and scene.signature() != old and self._still(scene) != still:
                return Result("ok", self._difference(before, scene))
            waited = time.perf_counter() - start
            # The controls normally change within 0.3 s. Past that, a changed picture is all we will get.
            if waited > (timeout or self.REACT) or (waited > 0.3 and picture.changed()):
                break
        if desktop.foreground() != (before.window.hwnd if before.window else 0):
            return Result("ok", f'now in front: "{desktop.title(desktop.foreground())}"')
        f, was = scene.focused, before.focused
        if f and (not was or f.key != was.key):
            if f.role in TEXT_FIELDS:
                return Result("ok", f'the cursor is in {f.role} "{f.name[:50]}"')
            return Result("weak", f'{f.role} "{f.name[:50]}" took focus, but nothing else changed')
        if picture.changed():
            return Result("weak", "the picture changed, but no control reported a change")
        return self._detail(scene, picture) or Result("fail", "nothing on screen changed. If it was already on or chosen, it is as it should be")

    def _detail(self, scene: Scene, picture: Picture) -> Result | None:
        spot = picture.detail(self.hands.sleep)
        if not spot:
            return None
        under = [c for c in scene.controls if c.name and c.role != "document" and c.rect[0] <= spot[0] < c.rect[2] and c.rect[1] <= spot[1] < c.rect[3]]
        small = min(under, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)
        return Result("weak", "it did something: " + (f'{small.role} "{small.name[:40]}" looks different now' if small else "a small part of the picture looks different now"))

    @staticmethod
    def _difference(a: Scene, b: Scene) -> str:
        if a.window and b.window and a.window.hwnd != b.window.hwnd:
            return f'now in front: "{b.window.title}"'
        if a.window and b.window and a.window.title != b.window.title:
            return f'window title is now "{b.window.title[:80]}"'
        old = {(c.role, c.name, c.value, c.state) for c in a.controls}
        new = [c for c in b.controls if _timeless(c.name) != "<time>" and (c.role, c.name, c.value, c.state) not in old and (c.name or c.value)]
        if new:
            return "now shows " + ", ".join(
                f'{c.role} "{(c.name or c.value)[:50]}"' + (f" ({c.state})" if c.state else "") for c in new[:3])
        return "the controls changed"

    @staticmethod
    def _still(scene: Scene) -> tuple:
        """The scene without its clocks: a second that passes is not something a click did."""
        window = (scene.window.hwnd, _timeless(scene.window.title)) if scene.window else None
        return window, frozenset((c.role, _timeless(c.name), _timeless(c.value), c.state, c.enabled) for c in scene.controls if _timeless(c.name) != "<time>")

    def _picture(self, scene: Scene, spot: tuple[int, int] | None = None) -> Picture:
        return Picture(self.eyes.screen, scene.window.rect if scene.window else (0, 0, 10 ** 5, 10 ** 5), spot)

    # --- safety ---------------------------------------------------------------------------
    def _ask(self, question: str, refused: str, kinds: set[str] = frozenset()) -> None:
        """May I? Not again if the user has allowed this kind of thing, in this program, for the whole task."""
        front = desktop.foreground()
        place = desktop.exe_of(desktop.pid_of(front)).lower() if front else ""
        if kinds & {"confirm", "accept"}:                # such a button can be about anything, so it is only for this window
            place += "|" + desktop.title(front)
        if self.allowed.covers(kinds, place):
            return
        if refused in self.refused:
            raise Miss("the user has already said no to this. Do what they said instead, without it")
        self.hands.disarm()  # the user clicks to answer
        allowed = self.confirm(question + ("\n\nAllow it, or for this task?" if kinds and not kinds & EVERY_TIME else "\n\nAllow it?"))
        if isinstance(allowed, str):
            allowed = self.allowed.answer(allowed, kinds, place) or allowed      # "yes, and don't ask again"
        elif allowed is True and self.allowed.lasting:
            self.allowed.keep(kinds, place)
        elif not allowed:
            self.allowed.refuse(kinds)
        if allowed is not True:          # other words are never a yes
            words = allowed if isinstance(allowed, str) else ""
            if words:
                self.refused.add(refused)
                if front:
                    desktop.activate(front)
            raise Denied(refused, words)
        if front:
            desktop.activate(front)
        self.hands.arm()

    def _guard(self, what: str, label: str) -> None:
        if RISKY.search(label):
            if re.search(r"don.?t save|discard", label, re.I) and _NOT_SAVED.search(self.task.replace("\u2019", "'")):
                return                       # the user has just said so
            front = desktop.foreground()
            self._ask(f'ZeroDive wants to {what} "{label[:80]}"\nin "{desktop.title(front)[:80]}"',
                      f'the user refused: {what} "{label[:60]}"', kinds(label, desktop.exe_of(desktop.pid_of(front)) if front else ""))

    def _guard_enter(self, scene: Scene) -> None:
        """Enter can press a button, run a command or send a message, so it gets the same care as a click."""
        f, win = scene.focused, scene.window
        approved, self._command_ok = self._command_ok, False
        if not win:
            return
        if f and f.role in ("button", "link", "menuitem"):
            self._guard("press", f.name)
        elif self._is_command_line(scene):
            if not approved:
                self._ask(f'ZeroDive wants to press Enter\nin "{win.title[:80]}"\nThis can run a command.', "the user refused Enter", {"run commands"})
        elif CHATS.search(win.title + " " + win.exe) and (not f or f.role in TEXT_FIELDS) and not (
                f and re.search(r"search|find|address|url", f.name, re.I)):
            self._ask(f'ZeroDive wants to press Enter\nin "{win.title[:80]}"\nThis may send:\n{(f.value if f else "")[:300]}',
                      "the user refused to send this", {"send"})

    @staticmethod
    def _is_command_line(scene: Scene) -> bool:
        f, win = scene.focused, scene.window
        exe = win.exe.lower() if win else ""
        return exe in CONSOLES or (exe == "explorer.exe" and bool(f) and f.role in ("edit", "combobox")
                                   and (win.cls == "#32770" or "address" in f.name.lower()))

    # --- actions --------------------------------------------------------------------------
    def _click(self, action: Action, button: str = "left", count: int = 1) -> Result:
        self._ready()
        x, y, control, scene = self._place(action.target)
        label = control.name if control else ""
        want = action.target.name or ""
        if control and control.role == "text" and action.target.id is None and not action.target.point and len(norm(label)) > 3 * len(norm(want)) + 8:
            raise Miss(f'"{want}" is not a button here, only a word in the text "{label[:80]}". Do what that text says')
        if button == "left":
            self._guard("click", label or want)
        self.steps.clicked = (scene.window, control)
        spot = (x, y, button, scene.signature())
        if spot == self._last_click:
            return Result("fail", "already clicked this and nothing changed since. Either it is already as it should be, or it takes something else")
        self._flash(control, x, y)
        (self.hands.move if self.hurry else self.hands.glide)(x, y)
        self.hands.sleep(0.03)  # let the hover highlight settle so it does not count as proof
        picture = self._picture(scene, (x, y))
        result = self._react(scene, picture, lambda: self.hands.click(x, y, button, count))
        if result.status == "fail" and control and control.role in TEXT_FIELDS and control.focused:
            result = Result("ok", "it already had focus")
        self._last_click = spot if result.status == "fail" else None
        if action.target.point and action.target.role != "dot" and not control and result.status != "ok":
            result.note += ". If you meant a small dot or pin there, write its colour: click orange dot x,y"
        self.marks = [m for m in self.marks if not (m.control and m.rect and m.rect[0] - 8 <= x < m.rect[2] + 8 and m.rect[1] - 8 <= y < m.rect[3] + 8)]
        if result.status == "fail" and control and control.role not in REACTIVE:
            # Clicking a game board or a typing area often only gives it the cursor.
            return Result("weak", "clicked; nothing visible changed, but it may have the cursor now")
        return result

    # --- showing the user -----------------------------------------------------------------
    def do_mark(self, a: Action) -> Result:
        """Point at something without touching it."""
        return self.do_draw(a)

    def do_draw(self, a: Action) -> Result:
        """Draw on top of the screen. Nothing underneath is touched."""
        if not self.overlay:
            return Result("fail", "drawing on the screen is turned off")
        control, rect, points = None, None, ()
        if a.shape == "path":
            points, scene = tuple(self._spot(p) for p in a.points), self.eyes.scene()
        elif a.shape in ("arrow", "line"):
            one, two = self._area(a.target), self._area(a.target2)
            scene = one[2] or two[2] or self.eyes.scene()
            middle = lambda r: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
            points = (edge_point(one[1], middle(two[1])), edge_point(two[1], middle(one[1])))
        elif a.shape == "text":
            if a.target:
                control, rect, scene = self._area(a.target)
                points, control = (((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2),), None
            else:
                scene = self.eyes.scene()
                l, t, r, b = desktop.monitor_rect(*(scene.window.rect[:2] if scene.window else desktop.cursor()))
                points = (((l + r) / 2, t + (b - t) * 0.4),)
            scene, rect = scene or self.eyes.scene(), None
        elif a.target2:                  # an area, from one corner to the other
            one, two = self._area(a.target)[1], self._area(a.target2)[1]
            rect, scene = (min(one[0], two[0]), min(one[1], two[1]), max(one[2], two[2]), max(one[3], two[3])), self.eyes.scene()
        elif a.target.point and a.shape == "circle":
            x, y, control, scene = self._place(a.target)
            rect = control.rect if control else (x - 26, y - 26, x + 26, y + 26)
        else:
            control, rect, scene = self._area(a.target)
            scene = scene or self.eyes.scene()
            if not control and rect[2] - rect[0] < 4:
                rect = (rect[0] - 26, rect[1] - 26, rect[2] + 26, rect[3] + 26)
        window = scene.window
        if points and a.shape != "text":
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            rect = (round(min(xs)), round(min(ys)), round(max(xs)) + 1, round(max(ys)) + 1)
        elif a.shape == "text":
            rect = (round(points[0][0]), round(points[0][1]), round(points[0][0]) + 1, round(points[0][1]) + 1)
        self._drawn += 1
        self.marks.append(Mark(a.text, window.hwnd if window else 0, control, rect, desktop.frame_rect(window.hwnd)[:2] if window else (0, 0),
                               a.shape or "circle", a.colour or "orange", a.size, points, rect, self._drawn))
        self._marked_at = time.perf_counter()
        keys.left_down(), keys.esc_down()        # forget clicks and Esc from before the mark
        self._draw_marks()
        if a.verb == "mark":
            return Result("ok", f'marked {control.role} "{control.name[:50]}"' if control else f"marked the spot {rect[0] + 26},{rect[1] + 26}")
        return Result("ok", f"drew {a.shape}" + (f' on {control.role} "{control.name[:50]}"' if control else ""))

    def do_erase(self, a: Action) -> Result:
        self.clear_marks()
        return Result("ok", "took the drawings off the screen")

    def _seen(self, name: str) -> desktop.Rect:
        """Something that is only visible in a picture. A separate, short question gives a far better position."""
        found = self.locate(name) if self.locate else None
        if not found:
            raise Miss(f'"{name}" cannot be seen in this window')
        return found

    def _spot(self, point: tuple[float, float]) -> tuple[int, int]:
        if not self.view:
            raise Unseen("no screenshot was shown, so x,y means nothing. Here is one")
        return self.view.to_screen(*point)

    def _area(self, target: Target) -> tuple[Control | None, desktop.Rect, Scene | None]:
        """What a target covers. A position is just that position, without snapping to a control."""
        if target.role == "seen":
            return None, self._seen(target.name), None
        if target.name and target.role != "dot" and self.locate and not self._match_name(self.eyes.scene(), target):
            return None, self._seen(target.name), None       # not a control, but it may be part of a picture
        if target.role == "dot":
            x, y = self._dot(target)
            return None, (x - 8, y - 8, x + 8, y + 8), None
        if target.point:
            x, y = self._spot(target.point)
            return None, (x, y, x, y), None
        control, scene = self.find(target)
        self._clickable(control, scene)  # do not draw on something that another window covers
        return control, control.rect, scene

    def drawings(self) -> str:
        """What the user sees drawn right now, for the model."""
        return "; ".join(f"{m.colour} {m.shape}" + (f' on "{m.control.name[:40]}"' if m.control else "") + (f' with the words "{m.text[:60]}"' if m.text else "")
                         for m in self.marks)

    def _draw_marks(self) -> None:
        if self.overlay:
            self.overlay.marks([self._drawing(m) for m in self.marks if m.rect])

    @staticmethod
    def _drawing(m: Mark) -> Drawing:
        dx, dy = (m.rect[0] - m.first[0], m.rect[1] - m.first[1])
        return Drawing(m.shape, None if m.points else tuple(m.rect), [(x + dx, y + dy) for x, y in m.points], m.text, m.colour, m.size, m.id)

    def clear_marks(self) -> None:
        self.marks.clear()
        self._draw_marks()

    def follow_marks(self) -> bool:
        """Call a few times a second while marks are up. Reads the marked window on this PC only.

        False once there is nothing left to show: the user clicked it, its window closed, or time ran out.
        """
        if not self.marks:
            return False
        clicked = keys.left_down()
        x, y = desktop.cursor()
        if time.perf_counter() - self._marked_at > self.MARK_SECONDS or keys.esc_down():
            self.marks.clear()
        for m in list(self.marks):
            if clicked and m.control and m.rect and m.rect[0] - 8 <= x < m.rect[2] + 8 and m.rect[1] - 8 <= y < m.rect[3] + 8:
                self.marks.remove(m)
            elif m.hwnd and not desktop.exists(m.hwnd):
                self.marks.remove(m)
        scenes: dict[int, Scene] = {}
        front = desktop.foreground()
        front_pid = desktop.pid_of(front) if front else 0
        for m in self.marks:
            if front_pid not in desktop.OWN_PIDS and front_pid != desktop.pid_of(m.hwnd) or desktop.minimized(m.hwnd):
                m.rect = None  # another app is in front: do not draw over it
                continue
            if m.control is None:
                l, t = desktop.frame_rect(m.hwnd)[:2]
                dx, dy = l - m.home[0], t - m.home[1]
                m.rect = (m.first[0] + dx, m.first[1] + dy, m.first[2] + dx, m.first[3] + dy)
                continue
            scene = scenes.get(m.hwnd) or scenes.setdefault(m.hwnd, self.eyes.scene(hwnd=m.hwnd))
            if scene.readable:
                now = self._same_control(scene, m.control)
                m.rect = now.rect if now else None
        self._draw_marks()
        return bool(self.marks)

    def _flash(self, control: Control | None, x: int, y: int) -> None:
        """A small blue ripple where ZeroDive is about to click, so the user can follow along."""
        if self.overlay:
            self.overlay.flash(control.rect if control else (x - 18, y - 18, x + 18, y + 18))

    def do_click(self, a: Action) -> Result:
        if a.more:
            return self._click_each(a)
        return self._click(a)

    def _click_each(self, a: Action) -> Result:
        """Several clicks in a row. Every place is taken down before the first click, because a game may hide the rest after it."""
        self._ready()
        self._last_click = None
        found = [self.find(t) for t in (a.target, *a.more)]
        things, scene = [c for c, _ in found], found[-1][1]
        for c in things:
            self._guard("click", c.name)
        spots = [self._clickable(c, scene) for c in things]
        home = scene.window.rect if scene.window else None
        reacted, result = 0, Result("fail")
        for n, (c, (x, y)) in enumerate(zip(things, spots)):
            near = (x - 24, y - 24, x + 24, y + 24)
            while True:                          # the user may only be moving the mouse: wait, then click this same one
                sent = self.hands.sent
                try:
                    self._ready()
                    if scene.window and desktop.frame_rect(scene.window.hwnd) != home:
                        raise Miss(f"the window moved after {n} of {len(things)} clicks")
                    self._flash(c, x, y)
                    self.hands.glide(x, y, 0.08)
                    self.hands.sleep(0.02)
                    if n == len(things) - 1:
                        now = self.eyes.scene()
                        result = self._react(now, self._picture(now, (x, y)), lambda: self.hands.click(x, y))
                        break
                    was = self.eyes.screen.crop(near)[0].astype("int16")
                    self.hands.click(x, y)
                    end, changed = time.perf_counter() + 0.4, False
                    while not changed and time.perf_counter() < end:
                        self.hands.sleep(0.01)
                        changed = changed_fraction(was, self.eyes.screen.crop(near)[0].astype("int16")) > 0.02
                    if changed:
                        reacted += 1
                    elif reacted == n and n > 1:
                        return Result("fail", f'"{c.name}" did not react, though the {n} before it did. Look at the screen before you go on')
                    break
                except Interrupted:
                    if self.hands.meddled or self.hands.sent != sent:
                        raise
        what = f"clicked {len(things)} one after the other"
        return Result("weak" if result.status == "fail" and reacted else result.status, f"{what}; {result.note}")

    def do_hover(self, a: Action) -> Result:
        """Only move the mouse there."""
        if a.target.role == "by":
            x, y = desktop.cursor()
            dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[a.target.name]
            l, t, wide, high = desktop.virtual_screen()
            x, y = min(max(x + dx * a.amount, l), l + wide - 1), min(max(y + dy * a.amount, t), t + high - 1)
            self.hands.glide(x, y)
            return Result("ok", f"the mouse is at {x},{y} on the screen")
        x, y, control, _ = self._place(a.target)
        self.hands.glide(x, y, 2.5 if a.amount else 0.25)
        if a.target.role == "place":
            return Result("ok", f"the mouse is {'on the taskbar' if a.target.name == 'taskbar' else 'at the ' + a.target.name + ' of the screen'}")
        if a.target.role in _CORNER:
            return Result("ok", f'the mouse is on the {a.target.role} button of "{a.target.name}"')
        return Result("ok", f'the mouse is on {control.role} "{control.name[:50]}"' if control else "the mouse is there")

    def do_doubleclick(self, a: Action) -> Result:
        return self._click(a, count=2)

    def do_rightclick(self, a: Action) -> Result:
        return self._click(a, button="right")

    def do_type(self, a: Action) -> Result:
        self._ready()
        self._last_click = None
        if a.target:
            x, y, control, scene = self._place(a.target)
            self._flash(control, x, y)
            if not (control and control.focused):
                self.hands.click(x, y)
                self.hands.sleep(0.05)
            if control and control.role in ("edit", "combobox", "spinner"):
                now = self.eyes.scene()
                field = next((c for c in now.controls if c.key == control.key and c.key), None)
                if field and field.value:
                    if not field.focused:
                        return Result("fail", f'could not put the cursor in "{control.name}"')
                    self.hands.press(keys.SELECT_ALL)  # a one-line field gets replaced, like retyping it by hand
        before = self.eyes.scene()
        if not a.target and re.fullmatch(r"https?://\S+\n", a.text) and not (before.focused and before.focused.role in TEXT_FIELDS and before.focused.role != "document"):
            return self._open_url(a.text.strip())    # no address bar has the cursor, so the page would get the keys
        if before.focused and before.focused.role in NOT_TEXT:
            # Typing now could press that button (a space is a click).
            return Result("fail", f'nothing typed: the cursor is on {before.focused.role} "{before.focused.name[:40]}", not in a text field')
        if self._is_command_line(before):
            self._ask(f'ZeroDive wants to type a command\nin "{before.window.title[:80] if before.window else "?"}"\nIt may run this:\n{a.text[:600]}',
                      "the user refused typing a command", {"run commands"})
            self._command_ok = True
        picture = self._picture(before)
        self.watch.typing_in = desktop.foreground()
        app = before.window.exe.lower() if before.window else ""
        body = a.text.rstrip("\n")
        want, got, f = _flat(body), "", None
        # A web page says its own address where a text field says its text.
        page = lambda c: c.role == "document" and bool(re.match(r"[a-z][a-z-]*:", c.value or "", re.I))
        unseen = not (before.focused and before.focused.role in TEXT_FIELDS and not page(before.focused))
        if not unseen and before.window:
            self.steps.field = Field(before.window, before.focused, before.focused.value)
        for attempt in range(2):
            if not body:
                break
            if self.hands.insert(body):
                pass
            elif not unseen:
                self.hands.type(body, slow=app in self.slow_apps)
            else:
                self.hands.type_keys(body)  # not a text field that we can see
            end = time.perf_counter() + (0.3 if unseen else 1.0)
            while time.perf_counter() < end:
                self.hands.sleep(0.03)
                after = self.eyes.scene()
                f = after.focused
                # TextEdit may report the updated document before it reports
                # focus again. Verify only the original field in the same window.
                if (MAC and f is None and not unseen and before.focused.key and before.window
                        and after.window and after.window.hwnd == before.window.hwnd):
                    f = next((c for c in after.controls if c.key == before.focused.key and c.role == before.focused.role
                              and want and want in _flat(c.value)), None)
                got = f.value if f and not page(f) else ""
                if self.steps.field and f and f.key == before.focused.key:
                    self.steps.field.after = f.value
                if want and want in _flat(got):
                    break
            if not got or want in _flat(got) or app in self.slow_apps or self._part(_flat(got), want):
                break
            self.slow_apps.add(app)  # this app loses fast keystrokes
            if f.role != "edit":
                break                # a whole document: do not wipe it to try again
            self.hands.press(keys.SELECT_ALL)
        if body and got and want not in _flat(got) and self._part(_flat(got), want):
            return Result("weak", f'typed; the field shows only the last part of it now: "{_flat(got)[-60:]}". Do not type it again')
        if body and got and want not in _flat(got):
            return Result("fail", f'typed, but the field reads "{_flat(got)[-80:]}"')
        if body != a.text:           # the text is proven, now the Enter at the end
            before = self.eyes.scene()
            self._guard_enter(before)
            picture = self._picture(before)
            return self._react(before, picture, lambda: self.hands.type(a.text[len(body):]), 1.5)
        if got:
            return Result("ok", f'{f.role} "{f.name[:40]}" contains the text')
        if picture.changed():
            return Result("weak", "typed, but this app does not let me read the field back")
        if done := self._detail(self.eyes.scene(), picture):
            return done
        if unseen and not any(c.role in TEXT_FIELDS for c in before.controls):
            return Result("weak", "keys sent, but this window shows no text field and nothing visible changed; check before typing again")
        return Result("fail", "typed, but nothing appeared; no text field has the cursor")

    @staticmethod
    def _part(got: str, want: str) -> bool:
        """The field shows a later piece of the text: it empties itself after each word, or tells only its last line. Nothing was lost."""
        return bool(got) and got in want and not want.startswith(got)

    def do_press(self, a: Action) -> Result:
        way = {"pageup": "up", "pgup": "up", "ctrl+home": "up", "cmd+up": "up",
               "pagedown": "down", "pgdn": "down", "ctrl+end": "down", "cmd+down": "down"}.get(re.sub(r"[\s_]", "", a.text.lower()), "")
        if no := self._no_scroll(way):
            return no
        self._ready()
        self._last_click = None
        before = self.eyes.scene()
        combo = a.text.lower()
        f = before.focused
        if combo.split("+")[-1] in ("enter", "return"):
            self._guard_enter(before)
        elif combo == "space" and f and f.role in ("button", "link", "menuitem"):
            self._guard("press", f.name)
        if self._ends_something(combo, f, before.window):
            self._ask(f'ZeroDive wants to press {a.text}\nin "{before.window.title[:80] if before.window else "?"}"',
                      f"the user refused {a.text}", {"delete"} if re.search("delete|backspace", combo) else set())
        picture = self._picture(before)

        def go():
            for _ in range(a.amount):
                self.hands.press(a.text)
                self.hands.sleep(0.01)
        result = self._react(before, picture, go)
        if result.status == "fail":  # Escape, Ctrl+C or End often change nothing; "done" still needs proof
            return Result("weak", "key sent, nothing visible changed")
        return result

    @staticmethod
    def _ends_something(combo: str, f: Control | None, win) -> bool:
        """Keys that close a program, lock the computer or delete a file."""
        if MAC:
            parts = {{"command": "cmd", "win": "cmd", "meta": "cmd", "del": "delete", "backspace": "delete"}.get(p.strip(), p.strip()) for p in combo.split("+")}
            return parts in ({"cmd", "q"}, {"ctrl", "cmd", "q"}, {"cmd", "shift", "q"}) or {"cmd", "delete"} <= parts and bool(win) and win.exe == "Finder"
        return combo in ("alt+f4", "win+l") or combo in ("delete", "shift+delete") and bool(f) and f.role in ("listitem", "treeitem", "cell")

    def _no_scroll(self, way: str) -> Result | None:
        if way in self.allowed.barred:
            return Result("fail", f"not done: the user told you not to scroll {way}. Do the task from what is on the screen, or tell them why it needs that")
        return None

    def do_scroll(self, a: Action) -> Result:
        if no := self._no_scroll(a.text):
            return no
        self._ready()
        self._last_click = None
        if a.target:
            x, y, _, scene = self._place(a.target)
        else:
            scene = self.eyes.scene()
            l, t, r, b = scene.window.rect if scene.window else (0, 0, 800, 600)
            x, y = (l + r) // 2, (t + b) // 2
        self.hands.move(x, y)
        self.hands.sleep(0.03)
        picture = self._picture(scene)
        n = a.amount
        dx, dy = {"up": (0, n), "down": (0, -n), "left": (-n, 0), "right": (n, 0)}[a.text]
        result = self._react(scene, picture, lambda: self.hands.scroll(x, y, dx, dy))
        if result.status == "weak":
            return Result("ok", "scrolled")
        if result.status == "fail":
            return Result("fail", f"nothing moved; probably at the end, or not scrollable {a.text}")
        return result

    def do_drag(self, a: Action) -> Result:
        self._ready()
        self._last_click = None
        x1, y1, _, scene = self._place(a.target)
        x2, y2, _, _ = self._place(a.target2)
        picture = self._picture(scene)
        return self._react(scene, picture, lambda: self.hands.drag(x1, y1, x2, y2))

    def do_turn(self, a: Action) -> Result:
        """Turn a globe or move a map, by dragging it through its middle. The model only says which way."""
        self._ready()
        self._last_click = None
        scene = self.eyes.scene()
        if not scene.window:
            return Result("fail", "no window is in front")
        area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
        pages = [c.rect for c in scene.controls if c.role == "document" and area(c.rect) > 0.4 * area(scene.window.rect)]
        l, t, r, b = max(pages, key=area, default=scene.window.rect)
        x, y, step = (l + r) // 2, (t + b) // 2, min(r - l, b - t) // 9
        dx, dy = {"east": (-step, 0), "west": (step, 0), "north": (0, step), "south": (0, -step)}[a.text]
        picture = self._picture(scene)

        def go():
            for _ in range(a.amount):
                self.hands.drag(x - dx, y - dy, x + dx, y + dy)
                self.hands.sleep(0.05)
        result = self._react(scene, picture, go)
        return Result("fail", "nothing moved; there is no map in the middle of this window") if result.status == "fail" else Result("ok", f"turned {a.text}")

    def do_wait(self, a: Action) -> Result:
        if not a.text:
            self.hands.sleep(a.amount / 1000)
            return Result("ok", f"waited {a.amount} ms")
        longest = min(a.amount or 8, 2 if self.hurry else 120)
        # On a screen that stands still, a word that is not there will hardly come. Better to look than to wait.
        old = {c.name for c in self.eyes.scene().controls}
        return self._until(lambda s: self._has_text(s, a.text) or self._says_so(s, a.text, old), longest, f'"{a.text}" appeared', f'"{a.text}" did not appear', self.STILL if longest < 60 else 0, a)

    @staticmethod
    def _says_so(scene: Scene, text: str, old: set[str]) -> bool:
        """The user's words are rarely those of the program: "the upload is finished" has come when a new "Upload finished" is there."""
        words = [w for w in re.findall(r"\w+", norm(text)) if len(w) > 3]
        return len(words) > 1 and any(c.name not in old and len(c.name) < 200 and not re.search(r"\b(?:not|never|until|when|before)\b|n['\u2019]t\b", c.name, re.I)
                                      and set(words) <= set(re.findall(r"\w+", norm(c.name))) for c in scene.controls)

    @staticmethod
    def _has_text(scene: Scene, text: str) -> bool:
        want = norm(text)
        return any(want in norm(c.name) or want in norm(c.value) for c in scene.controls) or \
            bool(scene.window and want in norm(scene.window.title))

    def _until(self, test, timeout: float, good: str, bad: str, still: float = 0, watched: Action | None = None) -> Result:
        """`still`: give up early when nothing on the screen has moved for so many seconds. `watched`: also when something unexpected came up."""
        looked = time.perf_counter()
        end = time.perf_counter() + timeout
        window = desktop.foreground() if still else 0
        rect = desktop.frame_rect(window) if window else None
        last, moved = self.eyes.screen.thumb(rect) if rect else None, time.perf_counter()
        while True:
            if rect:
                now = self.eyes.screen.thumb(rect)
                if desktop.foreground() != window or changed_fraction(last, now) > 0:
                    last, moved, window = now, time.perf_counter(), desktop.foreground()
                elif time.perf_counter() - moved > still:
                    return Result("fail", bad + f", and nothing has moved for {still:g} seconds")
            scene = self.eyes.scene()
            if scene.readable and test(scene):
                return Result("ok", good)
            if watched and time.perf_counter() - looked > 0.25:
                up = self.watch.check(watched, not self.hurry)
                if up:
                    return Result("fail", f"{bad}. {up}", look=True)
                looked = time.perf_counter()
            if time.perf_counter() > end:
                return Result("fail", bad)
            self.hands.sleep(0.05)

    def holds(self, a: Action, scene: Scene) -> bool:
        """Is this expectation true of the given scene?"""
        kind = a.words[0]
        if kind == "window":
            return bool(scene.window and norm(a.text) in norm(scene.window.title))
        if kind == "gone" and self._was_closed(a.text):
            return True
        if kind == "gone":
            return not self._has_text(scene, a.text)
        if kind == "value":
            if a.target.id is not None:
                try:
                    c = self._relocate(scene, a.target.id)
                except Miss:
                    c = None
                found = [c] if c else []
            else:
                found = self._match_name(scene, a.target)
            return any(norm(a.text) in norm(c.value) or norm(a.text) in norm(c.name) or
                       norm(a.text) in c.state.split() for c in found)
        if kind == "beside":
            return self._beside(scene, a.text, a.target.name)
        return self._has_text(scene, a.text)

    @staticmethod
    def _beside(scene: Scene, text: str, label: str) -> bool:
        """Does the text stand in the row, in the column or inside of the thing with that label?"""
        a, b = norm(text), norm(label)
        whole = re.compile(rf"(?<!\w){re.escape(b)}(?!\w)")
        mine = [c for c in scene.controls if c.role != "document" and (a in norm(c.name) or a in norm(c.value))]
        # The words themselves, not a big area that is named after them or has them somewhere in it.
        its = [c for c in scene.controls if norm(c.name) == b] or [c for c in scene.controls if c.role != "document" and whole.search(norm(c.name))]
        for t in mine:
            if whole.search(norm(t.name)) and a != b:
                return True                      # "Review, Thursday 14:00"
            x, y = t.center
            for c in its:
                l, top, r, bottom = c.rect
                if c is not t and (l <= x <= r and top <= y or top <= y <= bottom and x >= l):
                    return True
        return False

    def is_news(self, a: Action) -> bool:
        """Was this not yet so on the screen the model was shown? Only then does it prove that the actions since did something."""
        if a.words[0] == "gone" and self._was_closed(a.text):
            return True
        if not self.seen or not self.holds(a, self.seen):
            return True
        if a.words[0] != "text":
            return False
        # The word was there before, but perhaps not in this text: "2 guesses left" after "3 guesses left".
        want = norm(a.text)
        found = lambda scene: {_timeless(x) for c in scene.controls for x in (c.name, c.value) if want in norm(x)}
        return bool(found(self.eyes.scene()) - found(self.seen))

    def _was_closed(self, name: str) -> bool:
        """Right after closing Calculator, gone "Calculator" means its window, not that word in the window behind it."""
        hwnd, title = self.closed
        same = bool(norm(name)) and norm(name) in (norm(title), norm(title).rpartition("- ")[2], norm(title) + " window")
        return same and not desktop.shown(hwnd)

    def _in_picture(self, a: Action) -> Result | None:
        """An expectation about words in a window that keeps its controls to itself: the list knows nothing, so the picture has to tell."""
        kind = a.words[0]
        if kind not in ("text", "gone") or kind == "gone" and self._was_closed(a.text) or not hides(self.eyes.scene()):
            return None
        self.settle()
        scene = self.eyes.scene()
        if not hides(scene) or self._has_text(scene, a.text):
            return None
        if not self.locate:
            return Result("weak", "this app does not tell what it shows, so this proves nothing") if kind == "gone" else None
        if bool(self.locate(a.text)) == (kind == "text"):
            return Result("ok", "confirmed in the picture", proves=True)
        return Result("fail", f"not true: {a.raw}. " + ("It is still there in the picture" if kind == "gone" else "It is not in the picture"), look=True)

    def do_expect(self, a: Action) -> Result:
        told = self._in_picture(a)
        if told:
            return told
        # On macOS a single accessibility read can exceed the 1.2 s stillness
        # threshold even when the text is already visible. Allow another read.
        still = 0 if MAC and a.words[0] == "text" else 1.2
        return self._until(lambda s: self.holds(a, s), 3, "confirmed", f"not true: {a.raw}" + (
            ". Both are looked for: the first must stand in the row or the column of the second" if a.words[0] == "beside" else ""), still, a)

    @staticmethod
    def window(name: str) -> desktop.Window | None:
        """An open window by title, part of its title, or program name. Includes minimized ones."""
        want = norm(name)
        found = [x for x in desktop.windows(minimized=True) if x.cls != "Progman"]
        if not want:
            front = desktop.foreground()
            if front and desktop.pid_of(front) in desktop.OWN_PIDS:          # our own bar has the keyboard: the one behind it is meant
                return next((x for x in found if not desktop.minimized(x.hwnd)), None)
            # Never another one instead: "close" would then close something that nobody spoke of.
            return next((x for x in found if x.hwnd == front), None) or (desktop.describe(front) if front and desktop.shown(front) else None)
        whole = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
        for match in (lambda x: norm(x.title) == want, lambda x: norm(x.title).endswith("- " + want),
                      lambda x: x.exe.lower().removesuffix(".exe").replace(" ", "") == want.replace(" ", ""), lambda x: whole.search(norm(x.title)),
                      lambda x: MAC and whole.search(norm(x.exe))):
            for win in found:
                if match(win):
                    return win
        return None

    @staticmethod
    def _no_window() -> Result:
        names = [f'"{x.title[:40]}"' for x in desktop.windows(minimized=True) if x.cls != "Progman"]
        return Result("fail", "no such window. Open windows: " + ", ".join(names[:10]))

    def do_focus(self, a: Action) -> Result:
        win = self.window(a.text)
        if not win:
            return self._no_window()
        if desktop.activate(win.hwnd):
            return Result("ok", f'"{win.title[:60]}" is in front')
        return Result("fail", f'{SYSTEM} would not bring "{win.title[:60]}" to the front')

    def _settle(self, done, seconds: float) -> bool:
        end = time.perf_counter() + seconds
        while not done():
            if time.perf_counter() > end:
                return False
            self.hands.sleep(0.03)
        return True

    def do_minimize(self, a: Action) -> Result:
        if re.match(r"(all|every)", a.text.strip(), re.I):
            targets = [x for x in desktop.windows() if x.cls != "Progman"]
        else:
            win = self.window(a.text)
            if not win:
                return self._no_window()
            targets = [win]
        small = lambda x: desktop.minimized(x.hwnd)
        for x in targets:
            if not small(x) and not (self._press_corner(x.hwnd, "minimize") and self._settle(lambda: small(x), 1)):
                desktop.minimize(x.hwnd)          # it has no such button, or it did not listen
        if not self._settle(lambda: all(small(x) for x in targets), 1.5):
            left = [x.title[:40] for x in targets if not small(x)]
            return Result("fail", f"would not minimize: {', '.join(left)}")
        return Result("ok", "minimized " + ("all windows" if len(targets) != 1 else f'"{targets[0].title[:60]}"'))

    def do_maximize(self, a: Action) -> Result:
        win = self.window(a.text)
        if not win:
            return self._no_window()
        big = lambda: desktop.maximized(win.hwnd)
        # The green button of a Mac hides everything else, which nobody means by "maximize".
        if not desktop.activate(win.hwnd) or not big() and (MAC or not (self._press_corner(win.hwnd, "maximize") and self._settle(big, 1))):
            desktop.maximize(win.hwnd)
        if not self._settle(big, 1.5):
            return Result("fail", f'"{win.title[:60]}" would not maximize')
        desktop.activate(win.hwnd)
        return Result("ok", f'maximized "{win.title[:60]}"')

    def do_close(self, a: Action) -> Result:
        """Clicks the X in the corner, so an app with unsaved work still asks first."""
        if a.words == ("tab",):
            return self._close_tab(a.text)
        win = self.window(a.text)
        if not win:
            none = self._no_window()
            return Result("weak", f'nothing to close: no window called "{a.text}" is open. ' + none.note.removeprefix("no such window. "), proves=True)
        return self._close(win)

    def _close(self, win: desktop.Window) -> Result:
        desktop.activate(win.hwnd)
        before, mine = self.eyes.screen.thumb(desktop.frame_rect(win.hwnd)), self._windows_of(win.pid)
        if not self._press_corner(win.hwnd, "close"):
            desktop.ask_close(win.hwnd)    # it has no X that can be clicked
        gone = lambda: not desktop.shown(win.hwnd)
        if self._settle(lambda: gone() or self._asks(win, before, mine), 3) and gone():
            self.closed = (win.hwnd, win.title)
            return Result("ok", f'closed "{win.title[:60]}"')
        if not self._windows_of(win.pid) - mine:
            desktop.activate(win.hwnd)
        return Result("fail", f'"{win.title[:60]}" is not closed yet. It probably asks something first, such as whether to save. Read the question on the new screen: '
                              "if the user has said what they want, click that button by its words; if not, ask the user", look=True)

    def do_undo(self, _a: Action) -> Result:
        self._last_click = None
        self._front_pid = 0                  # it may go through several windows
        good, words = self.steps.undo()
        return Result("ok", words, proves=True) if good else Result("fail", words, look=True)

    @staticmethod
    def _windows_of(pid: int) -> set[int]:
        return {x.hwnd for x in desktop.windows() if x.pid == pid}

    def _asks(self, win: desktop.Window, before: np.ndarray, mine: set[int]) -> bool:
        """After a click on X: has a question come up, as a window of its own or painted inside of this one? It stands still, a closing window does not."""
        if self._windows_of(win.pid) - mine:
            self.hands.sleep(0.25)           # it may still be growing
            return True
        now = self.eyes.screen.thumb(desktop.frame_rect(win.hwnd))
        if changed_fraction(before, now) < 0.008:
            return False
        for _ in range(5):
            self.hands.sleep(0.1)
            if not desktop.shown(win.hwnd) or changed_fraction(now, self.eyes.screen.thumb(desktop.frame_rect(win.hwnd))) > 0.002:
                return False
        return True

    def _close_tab(self, name: str) -> Result:
        """Click the X on a tab of the window in front."""
        self._ready()
        scene = self.eyes.scene(1.0)
        if not scene.window:
            return self._no_window()
        top = scene.window.rect[1]
        tabs = [c for c in scene.controls if c.role == "tab" and c.rect[1] < top + 90]
        if MAC and not tabs:
            # Safari can show its start page before it exposes the tab strip.
            self.hands.sleep(0.15)
            fresh = self.eyes.scene(2.0)
            if not fresh.window or fresh.window.hwnd != scene.window.hwnd or desktop.foreground() != scene.window.hwnd:
                return Result("fail", "the window changed while waiting for its tabs")
            scene = fresh
            top = scene.window.rect[1]
            tabs = [c for c in scene.controls if c.role == "tab" and c.rect[1] < top + 90]
        if name:
            found = [c for c in self._match_name(scene, Target(name=name, role="tab")) if c in tabs]
        else:
            title = norm(scene.window.title)         # not every browser says which tab is chosen, but the window is called like it
            found = ([c for c in tabs if "selected" in c.state] or (tabs if len(tabs) == 1 else [])
                     or [c for c in tabs if c.name and (title + " - ").startswith(norm(c.name) + " - ")])
        if len(found) != 1:
            return Result("fail", f'{len(found) or "no"} tabs match. Tabs here: ' + ", ".join(f'"{c.name[:40]}"' for c in tabs[:15]))
        tab = found[0]
        x, y = self._clickable(tab, scene)
        self.hands.glide(x, y)
        self.hands.sleep(0.12)           # a narrow tab shows its X only under the pointer
        l, t, r, b = tab.rect
        cross = [c for c in self.eyes.scene().controls if c.role == "button" and norm(c.name).startswith("close")
                 and l <= c.center[0] <= r and t <= c.center[1] <= b]
        if cross:
            x, y = cross[0].center
            self.hands.glide(x, y, 0.1)
            self.hands.click(x, y)
        else:
            self.hands.click(x, y, "middle")

        def gone() -> bool:
            if desktop.foreground() != scene.window.hwnd:
                return not desktop.shown(scene.window.hwnd)
            now = self.eyes.scene()
            return now.readable and sum(c.role == "tab" and c.rect[1] < top + 90 for c in now.controls) < len(tabs)

        if self._settle(gone, 2.5):
            return Result("ok", f'closed the tab "{tab.name[:60]}"', proves=True)
        return Result("fail", f'the tab "{tab.name[:60]}" is still there; it may be asking something')

    def _open_url(self, url: str) -> Result:
        self.browser = self.browser or [desktop.browser()]
        if not self.browser[0]:
            return Result("fail", "no web browser is installed")
        exe = desktop.program_name(self.browser[0])
        titles = {x.hwnd: x.title for x in desktop.windows()}
        desktop.open_url(self.browser, url)
        end = time.perf_counter() + 12
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            for x in desktop.windows():
                if x.exe.lower() == exe and titles.get(x.hwnd) != x.title:
                    if not desktop.activate(x.hwnd, 1.5):
                        return Result("fail", f"the page opened, but {SYSTEM} kept the browser in the background")
                    # The title settles on the page's own name once the page has loaded.
                    title, still = "", time.perf_counter()
                    while time.perf_counter() < min(end, still + 0.4):
                        self.hands.sleep(0.05)
                        now = desktop.title(x.hwnd)
                        if now != title:
                            title, still = now, time.perf_counter()
                    return Result("ok", f'browser in front: "{title[:80]}"')
        return Result("fail", "the browser did not show the page")

    def do_open(self, a: Action) -> Result:
        what = a.text.strip()
        before = {x.hwnd for x in desktop.windows()}
        front = desktop.foreground()
        path = os.path.expandvars(os.path.expanduser(what))
        wanted = ""
        if re.match(r"^https?://\S+$", what, re.I) or re.match(
                r"^[\w-]+(\.[\w-]+)*\.(com|org|net|io|dev|ai|in|co|gov|edu|app|uk|me|tv)(/\S*)?$", what, re.I):
            return self._open_url(what if "://" in what else "https://" + what)
        if desktop.is_settings_page(what):
            desktop.open_path(what)
        elif desktop.is_path(path):
            if not os.path.exists(path):
                return Result("fail", f"{path} does not exist")
            if desktop.runs(path):
                self._ask(f"ZeroDive wants to run a program\n{path}", f"the user refused to run {path}")
            desktop.open_path(path)
        else:
            found = self.apps.find(what)
            if not found:
                return Result("fail", f'no installed app is called "{what}"')
            wanted = norm(found[0])
            desktop.open_app(found[1])

        end = time.perf_counter() + 10
        while time.perf_counter() < end:
            self.hands.sleep(0.05)
            now = desktop.windows()
            fresh = [x for x in now if x.hwnd not in before]
            named = [x for x in now if wanted and (wanted in norm(x.title) or MAC and norm(x.exe) == wanted)]
            pick = next(iter(fresh or named), None)
            other = desktop.foreground()
            if MAC and not pick and other < 0 and other != front and (not wanted or norm(desktop.exe_of(-other)) == wanted):
                # The app comes to the front first and its window a moment later. A few have none.
                if time.perf_counter() > end - 4:
                    pick = desktop.describe(other)
            elif not pick and other != front and desktop.title(other):
                # An app that was already open may come forward under another name. Say so, instead of taking it for the right one.
                if wanted and time.perf_counter() > end - 7:
                    return Result("weak", f'started "{found[0]}", but the window in front now is "{desktop.title(other)[:60]}". Check whether that is it')
                pick = None if wanted else desktop.describe(other)
            if pick:
                if not desktop.activate(pick.hwnd, 1.5):
                    return Result("fail", f'"{pick.title[:60]}" opened, but {SYSTEM} kept it in the background')
                self._until(lambda s: bool(s.controls), 3, "", "")
                return Result("ok", f'"{desktop.title(pick.hwnd)[:60]}" is in front')
        return Result("fail", f'started "{what}", but no window appeared')


class Denied(Exception):
    """The user said no. The task ends here rather than looking for a way around it, unless they said what to do instead."""

    def __init__(self, refused: str, words: str = ""):
        super().__init__(refused)
        self.words = words
