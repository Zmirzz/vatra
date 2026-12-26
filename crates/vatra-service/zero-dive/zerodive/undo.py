"""Takes back what ZeroDive did for the last request, step by step, newest first.

Each step remembers how things were before it. It is taken back only when things are still as ZeroDive left them: the same window,
the same words in the field. What this PC cannot take back for certain, such as a click on some button, is left to the model,
which sees the screen and can use the program's own undo.
"""
from __future__ import annotations

import dataclasses
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from .eyes import Control, Scene
from .script import Action, Target
from .system import MAC, desktop

CHANGES = {"open", "focus", "close", "minimize", "maximize", "click", "doubleclick", "rightclick", "type", "press", "scroll", "drag", "turn"}
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "arc.exe",
            "google chrome", "safari", "brave browser", "firefox", "microsoft edge", "arc", "opera", "vivaldi"}
# These keys only move around, copy or show something.
_HARMLESS = re.compile(r"^(?:(?:(?:ctrl|cmd|shift|alt)\+)*(?:up|down|left|right|home|end|pageup|pagedown|pgup|pgdn|tab|esc|escape)|(?:ctrl|cmd)\+[acf])$", re.I)
_LINE = lambda s: s.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


class CannotUndo(Exception):
    pass


@dataclass
class Step:
    request: int
    words: str                                   # 'minimized "Notepad"'
    back: Callable[[], str | None] | None        # does it, and may return a remark; None: only the model can find out how
    raw: str = ""


@dataclass
class Field:
    """A text field, before and after something was typed into it."""
    window: desktop.Window
    control: Control
    before: str
    after: str | None = None


class Steps:
    MOST = 200

    def __init__(self, runner):
        self.runner, self.list = runner, []
        self.request = 0
        self.undoing = False         # this request takes something back, so its own steps are not remembered
        self.field: Field | None = None
        self.clicked: tuple | None = None        # the window and control of the last click, as they were before it

    def next_request(self) -> None:
        self.request += 1
        self.undoing = False

    def clear(self) -> None:
        self.list.clear()

    # --- remembering ----------------------------------------------------------------------
    def before(self, a: Action) -> dict | None:
        if self.undoing or a.verb not in CHANGES or a.verb == "press" and _HARMLESS.match(a.text):
            return None
        self.field = self.clicked = None
        open_now = desktop.windows() if a.verb in ("open", "close", "minimize") else []
        win = self.runner.window(a.text) if a.verb in ("focus", "maximize", "close") and a.words != ("tab",) else None
        return {"front": desktop.foreground(), "open": open_now, "win": win, "small": bool(win) and desktop.minimized(win.hwnd),
                "big": bool(win) and desktop.maximized(win.hwnd)}

    def after(self, a: Action, was: dict, result, touched: bool) -> None:
        """`touched`: something was sent to the computer, so a line that failed may have done a part."""
        if not result.go_on and not (touched and a.verb in ("type", "drag")) or a.verb == "close" and not self.runner.closed[0] and a.words != ("tab",):
            return
        found = getattr(self, "_" + a.verb, self._unknown)(a, was) if result.go_on else self._unknown(a, was)
        if found:
            self.list.append(Step(self.request, *found, raw=a.raw))
            del self.list[:-self.MOST]

    def _unknown(self, a: Action, was: dict):
        return a.raw, None

    _press = _drag = _turn = _doubleclick = _rightclick = _unknown

    def _minimize(self, a, was):
        gone = [x for x in was["open"] if x.cls != "Progman" and desktop.minimized(x.hwnd)]
        if not gone:
            return None

        def back():
            for x in reversed(gone):             # the one that was in front comes last
                if self._same(x):
                    desktop.activate(x.hwnd)
            if not any(self._same(x) and not desktop.minimized(x.hwnd) for x in gone):
                raise CannotUndo("the window is not there any more")
        return "minimized " + (f'"{gone[0].title[:60]}"' if len(gone) == 1 else "all windows"), back

    def _maximize(self, a, was):
        win = was["win"]
        if not win or was["big"]:
            return None

        def back():
            self._there(win)
            desktop.restore(win.hwnd, win.rect)
            if not self.runner._settle(lambda: not desktop.maximized(win.hwnd), 1.5):
                raise CannotUndo("the window stayed as large as it is")
        return f'maximized "{win.title[:60]}"', back

    def _focus(self, a, was):
        win, front = was["win"], was["front"]
        if not win or win.hwnd == front:
            return None

        def back():
            self._there(win)
            if was["small"]:
                desktop.minimize(win.hwnd)
            elif front and desktop.shown(front):
                desktop.activate(front)
        return f'brought "{win.title[:60]}" to the front', back

    def _open(self, a, was):
        front = desktop.foreground()
        if not front or front == was["front"]:
            return self._unknown(a, was)
        win = desktop.describe(front)
        if any(x.hwnd == front for x in was["open"]):            # it was open already, or a browser has a new tab now
            if win.exe.lower() in BROWSERS:
                return self._unknown(a, was)

            def back():
                self._there(win)
                if was["front"] and desktop.shown(was["front"]):
                    desktop.activate(was["front"])
            return f'brought "{win.title[:60]}" to the front', back

        def back_new():
            self._there(win)
            result = self.runner._close(desktop.describe(win.hwnd))
            if result.status != "ok":
                raise CannotUndo(result.note)
        return f'opened "{win.title[:60]}"', back_new

    def _close(self, a, was):
        if a.words == ("tab",):
            front = desktop.describe(was["front"]) if was["front"] else None
            if not front or front.exe.lower() not in BROWSERS or not desktop.shown(front.hwnd):
                return "closed a tab", None

            def back():
                self._there(front)
                self._reopen_tab(front.hwnd)
            return "closed a tab", back
        win = was["win"]
        if not win:
            return None
        names = [win.title.rpartition(" - ")[2], win.exe.removesuffix(".exe"), win.exe.removesuffix(".EXE")]

        def back_again():
            if win.exe.lower() in BROWSERS:
                other = next((x for x in desktop.windows(minimized=True) if x.exe.lower() == win.exe.lower()), None)
                if other:                        # it still runs, so it knows what it closed
                    self._reopen_tab(other.hwnd)
                    return None
            app = next((x for x in (self.runner.apps.find(n) for n in names if n) if x), None)
            if not app:
                raise CannotUndo(f'I do not know how to open "{win.title[:60]}" again')
            result = self.runner.do_open(Action("open", text=app[0]))
            if not result.go_on:
                raise CannotUndo(result.note)
            return "It is open again, but what was not saved in it is gone"
        return f'closed "{win.title[:60]}"', back_again

    def _scroll(self, a, was):
        other = {"up": "down", "down": "up", "left": "right", "right": "left"}[a.text]
        front = desktop.describe(was["front"]) if was["front"] else None

        def back():
            if front:
                self._there(front)
            place = a.target and (a.target.id is None and a.target or None)      # a number belongs to a list that is gone
            self.runner.do_scroll(dataclasses.replace(a, text=other, target=place))
        return f"scrolled {a.text}", back

    def _click(self, a, was):
        if not self.clicked:
            return self._unknown(a, was)
        win, old = self.clicked
        if not old or not win:
            return self._unknown(a, was)
        if old.role in ("edit", "document"):
            return None                          # it only got the cursor
        if old.role not in ("checkbox", "button") or not re.match(r"on|off", old.state):
            return a.raw + (f' ({old.role} "{old.name[:40]}")' if old.name else ""), None
        now = self.runner._same_control(self.runner.eyes.scene(), old)
        if not now or now.state == old.state:
            return a.raw, None
        changed = now.state

        def back():
            self._there(win)
            scene = self.runner.eyes.scene()
            c = self.runner._same_control(scene, old)
            if not c or c.state != changed:
                raise CannotUndo(f'"{old.name[:40]}" is not as I left it')
            x, y = self.runner._clickable(c, scene)
            self.runner.hands.glide(x, y)
            self.runner.hands.click(x, y)

            def done():
                c = self.runner._same_control(self.runner.eyes.scene(), old)
                return bool(c) and c.state == old.state
            if not self.runner._settle(done, 1.5):
                raise CannotUndo(f'"{old.name[:40]}" did not go back')
        return f'switched "{old.name[:40]}" {changed}', back

    def _type(self, a, was):
        f = self.field
        if not f or f.after is None or a.text.endswith("\n") and f.control.role != "document" or "(password)" in (f.before, f.after):
            return "typed text" + (" and pressed Enter" if a.text.endswith("\n") else ""), None
        if _LINE(f.before) == _LINE(f.after):
            return None
        return "typed text" + (f' in "{f.control.name[:40]}"' if f.control.name else ""), lambda: self._restore(f)

    # --- taking back ----------------------------------------------------------------------
    @staticmethod
    def _same(win: desktop.Window) -> bool:
        return desktop.exists(win.hwnd) and desktop.pid_of(win.hwnd) == win.pid

    def _there(self, win: desktop.Window) -> None:
        if not self._same(win) or not desktop.shown(win.hwnd):
            raise CannotUndo(f'"{win.title[:60]}" is not open any more')
        if not desktop.activate(win.hwnd):
            raise CannotUndo(f'"{win.title[:60]}" did not come to the front')

    def _reopen_tab(self, hwnd: int) -> None:
        """A browser knows what it closed last."""
        desktop.activate(hwnd)
        before = {(x.hwnd, x.title) for x in desktop.windows()}
        self.runner.hands.press("cmd+shift+t" if MAC else "ctrl+shift+t")
        if not self.runner._settle(lambda: {(x.hwnd, x.title) for x in desktop.windows()} != before, 3):
            raise CannotUndo("the browser did not bring it back")

    def _value(self, f: Field) -> tuple[Scene, Control]:
        scene = self.runner.eyes.scene()
        c = self.runner._same_control(scene, f.control)
        if not c:
            raise CannotUndo("the text field is not there any more")
        return scene, c

    def _restore(self, f: Field) -> None:
        self._there(f.window)
        hands = self.runner.hands
        scene, c = self._value(f)
        if _LINE(c.value) != _LINE(f.after):
            raise CannotUndo("the text was changed since")
        if not c.focused:
            hands.click(*self.runner._clickable(c, scene))
            hands.sleep(0.05)
        is_back = lambda: _LINE(self._value(f)[1].value) == _LINE(f.before)
        if c.role != "document":
            hands.press("cmd+a" if MAC else "ctrl+a")
            if not f.before:
                hands.press("delete")
            elif not hands.insert(f.before):
                hands.type(f.before)
            if not self.runner._settle(is_back, 1):
                raise CannotUndo("the field did not take its old text back")
            return
        # A whole document: the program's own undo, until the text is what it was. When that is never reached, all of it is done again.
        undo, redo = ("cmd+z", "cmd+shift+z") if MAC else ("ctrl+z", "ctrl+y")
        pressed, last, end = 0, c.value, time.perf_counter() + 8
        while pressed < 60 and time.perf_counter() < end:
            hands.press(undo)
            pressed += 1
            self.runner._settle(lambda last=last: self._value(f)[1].value != last, 0.4)
            now = self._value(f)[1].value
            if _LINE(now) == _LINE(f.before):
                return
            if now == last:
                break
            last = now
        for _ in range(pressed):
            hands.press(redo)
            hands.sleep(0.03)
        raise CannotUndo("the program's own undo did not bring the old text back")

    def undo(self) -> tuple[bool, str]:
        """Take back the last request that changed something. (all of it?, what to tell)"""
        if not self.list:
            return False, ("I have changed nothing in this chat that I could take back. If the user means something they did themselves, press the undo key of the "
                           "program in front once; if not, say so")
        request = self.list[-1].request
        if request != self.request:
            self.undoing = True
        done, remarks = [], []
        while self.list and self.list[-1].request == request:
            step = self.list.pop()               # tried once; what is stuck is for the model
            why = "only the program itself can take that back"
            if step.back:
                try:
                    remark = step.back()
                    done.append(step.words)
                    if remark:
                        remarks.append(remark)
                    continue
                except CannotUndo as e:
                    why = str(e)
            left = sum(s.request == request for s in self.list)
            return False, (f"Taken back so far: {'; '.join(done) or 'nothing'}. Not this step: {step.raw} ({why}). Look at the screen and take back that one step yourself: "
                           "the program's Undo button or ctrl+z, the page before, or the opposite step. If it changed nothing, leave it. If it cannot be taken back, such as "
                           "something sent, paid or deleted for good, tell the user that honestly"
                           + (f". After that write undo again: {left} earlier step{'s' * (left > 1)} of the same request {'are' if left > 1 else 'is'} left" if left else ""))
        return True, "I took back what I did: " + ", ".join(done) + (". " + ". ".join(dict.fromkeys(remarks)) if remarks else "")
