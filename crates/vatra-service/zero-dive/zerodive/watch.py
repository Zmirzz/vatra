"""Notices what comes up by itself while a plan is running: an error, a question, another window.

The model writes several lines at once, from the screen it saw. Before each line, and about four times a second during a wait,
this PC compares the screen with what was there. Only when something unexpected is there, the rest of the plan is held back and
the model is asked again, with the new list of controls. Nothing is sent for the watching itself.
"""
from __future__ import annotations

import re
import time

from .eyes import ACTIONABLE, Scene, changed_fraction, hides
from .script import Action
from .system import desktop

ALERT = re.compile(r"\b(?:errors?|failed|failure|warning|could(?:n'?t| not)|can(?:'?t|not)|unable to|not responding|stopped working|invalid|incorrect|expired|denied|"
                   r"not found|no internet|offline|disconnected|are you sure|try again|went wrong|is required|not enough|already exists)\b", re.I)
FINE = re.compile(r"\b(?:no|0|zero|without(?: any)?)\s+(?:errors?|warnings?|failures?)\b|\b(?:errors?|warnings?|failures?|failed)\s*:?\s*0\b", re.I)
_ANSWERS = re.compile(r"^(?:ok|okay|yes|no|yes to all|no to all|retry|try again|abort|ignore|don.?t save|allow|deny|block|replace|got it|not now|no,? thanks|close the program|end now)$", re.I)
_FRAME = re.compile(r"^(?:minimi[sz]e|maximi[sz]e|restore|close|help|context help|system)$", re.I)
_FIELDS = ("edit", "document", "combobox", "spinner")
_CAUSES = {"open", "focus", "close", "click", "doubleclick", "rightclick", "press", "drag"}      # after these a new window may well be what was wanted
# The taskbar, the Start menu, notifications in the corner, tooltips: parts of Windows itself, not something that stops the work.
_SHELL = {"Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "tooltips_class32", "Progman", "WorkerW",
          "TopLevelWindowForOverflowXamlIsland", "ForegroundStaging", "MultitaskingViewFrame"}
_WORDS = ("text", "header", "group", "custom", "listitem", "link", "image", "button")
LATE = 6.0          # a window this many seconds after a click can still come from it


class Surprise(Exception):
    """Another window took the keyboard in the middle of typing."""


def asks(scene: Scene) -> bool:
    """A message or a question, rather than a window to work in: a few buttons to answer with, and nothing to fill in."""
    if any(c.role in _FIELDS for c in scene.controls):
        return False
    buttons = [c.name for c in scene.controls if c.role == "button" and c.name and not _FRAME.match(c.name)]
    said = " ".join([scene.window.title if scene.window else ""] + [c.name for c in scene.controls if c.role in ("text", "group", "custom")])
    return 0 < len(buttons) <= 5 and (any(_ANSWERS.match(b.replace("&", "").strip()) for b in buttons) or alarming(said))


def alarming(words: str) -> bool:
    return bool(ALERT.search(FINE.sub(" ", words.replace("\u2019", "'"))))


class Watch:
    MOST = 3         # messages inside a page that may hold back the plan, per request; a page full of them must not stop the work

    def __init__(self, eyes, sleep):
        self.eyes, self.sleep = eyes, sleep
        self.known: set[int] | None = None       # the windows that are no news; None: nothing to compare with yet
        self._forget()

    def start(self) -> None:
        """A new request."""
        self._forget()
        self.known = {x.hwnd for x in desktop.windows()}

    def _forget(self) -> None:
        self.base: tuple | None = None           # the window the model saw: handle, title
        self.names: set[str] = set()             # and what it said
        self.thumb = None                        # its picture, for an app that keeps its controls to itself
        self.rect = None
        self.acted = False
        self.pid = 0
        self.cause, self.raw, self.when = "", "", 0.0
        self.young: dict[int, float] = {}        # windows that are still being built
        self.told = 0
        self.typing_in, self._looked = 0, 0.0

    def begin(self, scene: Scene) -> str:
        """The model is about to be shown this. Returns what it would miss: a question behind the window in front."""
        if self.known is None:
            self.start()
        missed = "" if not self.pid else self._window(None, scene.window.hwnd if scene.window else 0)
        self.known |= {x.hwnd for x in desktop.windows()}
        self.young.clear()
        window = scene.window
        self.base = (window.hwnd, window.title) if window else None
        self.names = {c.name for c in scene.controls if c.name}
        self.rect, self.pid, self.acted = window.rect if window else None, window.pid if window else 0, False
        self.thumb = self.eyes.screen.thumb(window.rect) if window and hides(scene) else None
        return missed

    def acts(self, action: Action) -> None:
        """This is being done now, so it can be the reason for what comes up next."""
        self.cause, self.raw, self.when, self.acted = action.verb, action.raw, time.perf_counter(), True

    # --- is there something new? ----------------------------------------------------------
    def check(self, action: Action | None, inside: bool = True) -> str:
        """What came up that the next line does not expect, in words for the model. Empty when all is as it should be.
        Without `inside`, only new windows count: a game says "wrong" all the time."""
        if self.known is None:
            return ""
        found = self._window(action)
        if not found and action and action.verb == "done" and self.young:      # it is there but empty yet; a moment tells what it is
            self.sleep(0.4)
            found = self._window(action)
        return found or (self._inside(action) if inside and self.base else "")

    def _window(self, action: Action | None, shown: int = 0) -> str:
        front, now = desktop.foreground(), time.perf_counter()
        caused = self.cause in _CAUSES and now - self.when < LATE or self.cause == "type" and "\\n" in self.raw
        for x in desktop.windows():
            if x.hwnd in self.known:
                continue
            if x.cls in _SHELL or x.hwnd == shown or x.hwnd != front and x.pid != self.pid:
                self.known.add(x.hwnd)           # not in the way, or the model sees it anyway
                continue
            scene = self.eyes.scene(hwnd=x.hwnd)
            if caused and not any(c.role in ACTIONABLE and not _FRAME.match(c.name) for c in scene.controls) and now - self.young.setdefault(x.hwnd, now) < 1.5:
                continue
            self.young.pop(x.hwnd, None)
            self.known.add(x.hwnd)
            if caused and not asks(scene) or self._foreseen(action, scene):
                continue
            said = " ".join(dict.fromkeys(c.name for c in scene.controls if c.role in ("text", "group", "custom") and c.name))[:300]
            buttons = ", ".join(f'"{c.name[:30]}"' for c in scene.controls if c.role == "button" and c.name and not _FRAME.match(c.name))[:200]
            return (f'A window came up that your plan did not expect: "{x.title[:80]}" ({x.exe})' + (f', which says: "{said}"' if said else "")
                    + (f". Its buttons: {buttons}" if buttons else "") + ("" if x.hwnd == front else f'. It is not in front: focus "{x.title[:60]}" brings it up'))
        if front and desktop.pid_of(front) not in desktop.OWN_PIDS:
            self.pid = desktop.pid_of(front)
        return ""

    def _inside(self, action: Action | None) -> str:
        scene = self.eyes.scene()
        if not scene.window or not scene.readable:
            return ""
        base = (scene.window.hwnd, scene.window.title)
        if base != self.base:                    # another page or window: all of it is new, and that says nothing
            self.base, self.names, self.thumb = base, {c.name for c in scene.controls if c.name}, None
            return ""
        if hides(scene):
            return self._picture(scene)
        new = [c for c in scene.controls if c.name and c.name not in self.names]
        self.names |= {c.name for c in new}
        if not new or len(new) > 25 or self.told >= self.MOST:
            return ""
        hit = next((c.name for c in new if c.role in _WORDS and len(c.name) <= 300 and alarming(c.name) and c.name not in self.raw
                    and not self._foreseen(action, Scene(None, [c]))), "")
        if not hit:
            return ""
        self.told += 1
        return f'A message came up in the window: "{hit}"'

    def _picture(self, scene: Scene) -> str:
        """An app that tells nothing: did its picture change between the screenshot and the first line, and then stand still?"""
        thumb, self.thumb = self.thumb, None
        if thumb is None or self.acted or scene.window.rect != self.rect:
            return ""
        now = self.eyes.screen.thumb(self.rect)
        if changed_fraction(thumb, now) < 0.01:
            return ""
        self.sleep(0.12)
        if changed_fraction(now, self.eyes.screen.thumb(self.rect)) > 0.002:
            return ""                            # a film or an animation
        return "The picture of the window changed after you were shown it; something may have come up"

    @staticmethod
    def _foreseen(action: Action | None, scene: Scene) -> bool:
        """Does the next line speak of it? Then the plan knew that it would come."""
        if not action or action.verb not in ("click", "doubleclick", "type", "expect", "wait", "focus", "close") or "gone" in action.words:
            return False
        want = (action.target.name if action.target else action.text if action.verb != "type" else "") or ""
        want = " ".join(want.casefold().replace("\u2019", "'").split())
        title = scene.window.title if scene.window else ""
        return bool(want) and any(want in " ".join(x.casefold().replace("\u2019", "'").split()) for x in [title] + [c.name for c in scene.controls])

    # --- while typing ---------------------------------------------------------------------
    def typing(self) -> None:
        """Before each few letters: they must not go into a window that has just come up."""
        now = time.perf_counter()
        if not self.typing_in or now - self._looked < 0.1:
            return
        self._looked = now
        front = desktop.foreground()
        if front and front != self.typing_in and desktop.pid_of(front) not in desktop.OWN_PIDS \
                and desktop.class_name(front) not in _SHELL and desktop.class_name(self.typing_in) not in _SHELL:
            raise Surprise(f'"{desktop.title(front)[:80]}" came up while typing, so only the first part of the text was typed. Deal with that window, then read the field before you go on')
