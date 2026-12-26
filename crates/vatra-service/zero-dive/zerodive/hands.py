"""Mouse and keyboard. Checks that input landed, waits while the user has the mouse, and stops at Esc."""
from __future__ import annotations

import contextlib
import threading
import time

from .system import desktop, keys


class Stopped(Exception):
    """The user asked to stop."""


class Interrupted(Exception):
    """The user took the mouse or keyboard in the middle of an action. It is theirs until they let go."""


class InputBlocked(Exception):
    """The system did not accept the input."""


def parse_combo(combo: str) -> list[int]:
    text = combo.strip().lower()
    parts = [p.strip() for p in text.split("+")] if text != "+" else ["plus"]
    if len(parts) > 1 and parts[-1] == "":  # "ctrl++"
        parts = [p for p in parts if p] + ["plus"]
    unknown = [p for p in parts if p not in keys.KEYS]
    if unknown or not parts:
        raise ValueError(f"unknown key {', '.join(unknown) or combo!r}")
    return [keys.KEYS[p] for p in parts]


class Hands:
    AFTER_MOVING = 2.0       # the user has let go of the mouse when it has been still for this long
    AFTER_USING = 4.0        # or this long after a click or a key: they may be reading what came up

    def __init__(self, watch_user: bool = True):
        self._stop = threading.Event()
        self._reason = ""
        self._own_esc = 0.0
        self._armed = False
        self._lock = threading.RLock()   # held while ZeroDive itself uses the mouse buttons
        self._front = 0                  # the window in front before the user clicked
        self._lost = 0                   # the window to bring back after that click
        self.meddled = False             # the user clicked or typed since ZeroDive last looked, so the screen may be another one
        self.sent = 0                    # clicks and keys sent so far; moving the mouse alone does not count
        self.waited = 0.0                # seconds spent waiting for the user to let go
        self.on_pause = lambda paused: None
        self.on_move = lambda x, y: None  # ZeroDive moved the pointer, not the user
        self._known = desktop.cursor()     # where the pointer is as far as ZeroDive knows; anywhere else, the user moved it
        self._drift, self._drift_at = 0, 0.0
        self._until = 0.0                # the mouse is the user's until then
        self._own_key, self._tick = 0.0, 0
        self._held, self._click_time = False, 0.0
        self.aside = lambda *points: contextlib.nullcontext()   # moves our own bar out of the way of a click
        self.on_bar = lambda x, y: False
        self.hold = lambda: False        # the settings are open, so the user needs the mouse and keyboard
        self._their_esc = False          # an Esc that was meant for the settings is still down
        self.on_type = lambda: None      # the runner looks whether another window took the keyboard
        self._resting: tuple[int, int] | None = None            # where the user's pointer was on our bar
        if watch_user:
            threading.Thread(target=self._watch, daemon=True).start()

    # --- stopping -------------------------------------------------------------------------
    def arm(self) -> None:
        self._stop.clear()
        self._reason = ""
        with self._lock:
            self._front, self._lost, self.meddled = desktop.foreground(), 0, False
            self._known, self._drift, self._until = desktop.cursor(), 0, 0.0
            self._own_key = time.perf_counter() + 0.2    # the Enter that sent the request may still be down
            self._forget_buttons()
        keys.esc_down()  # forget an Esc pressed before the task
        self._armed = True

    def disarm(self) -> None:
        self._armed = False

    def stop(self, reason: str) -> None:
        self._reason = reason
        self._stop.set()

    def ignore_esc(self) -> None:
        """This press of Esc was for the settings. It counts again once the key is up."""
        self._own_esc, self._their_esc = time.perf_counter(), True

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def check(self) -> None:
        if self._stop.is_set():
            raise Stopped(self._reason)

    def _watch(self) -> None:
        # Polling instead of a global hook: no lag on the user's mouse, nothing injected anywhere.
        while True:
            time.sleep(0.01)
            if not self._armed or self._stop.is_set():
                continue
            esc = keys.esc_down()
            if esc and self.hold() and desktop.pid_of(desktop.foreground()) in desktop.OWN_PIDS:
                self._their_esc = True           # it goes back or closes the settings, and does not stop the task
            elif not esc:
                self._their_esc = False
            if esc and not self._their_esc and time.perf_counter() - self._own_esc > 0.3:
                self.stop("you pressed Esc")
                continue
            if not self._lock.acquire(blocking=False):
                continue  # we are using the mouse right now
            try:
                self._notice()
                front, held = desktop.foreground(), self._forget_buttons()
                if held:
                    # The user may press our own buttons while we work.
                    if not self._held:
                        own = desktop.pid_of(desktop.root_at(*desktop.cursor())) in desktop.OWN_PIDS
                        if not own:
                            self.meddled, self._lost = True, self._lost or self._front
                    self._touch(self.AFTER_MOVING if own else self.AFTER_USING)
                    self._click_time = time.perf_counter()
                elif self._user_types():
                    own = bool(front) and desktop.pid_of(front) in desktop.OWN_PIDS      # a new request, in our own bar
                    self.meddled = self.meddled or not own
                    self._touch(self.AFTER_MOVING if own else self.AFTER_USING)
                elif not self._lost and desktop.pid_of(front) not in desktop.OWN_PIDS:
                    self._front = front
                self._held = held
            finally:
                self._lock.release()

    # --- the user comes first ---------------------------------------------------------------
    def _touch(self, seconds: float) -> None:
        self._until = max(self._until, time.perf_counter() + seconds)

    def _notice(self) -> None:
        """Call it with the lock held. The pointer is not where ZeroDive left it: the user is moving the mouse."""
        now, (x, y) = time.perf_counter(), desktop.cursor()
        far = max(abs(x - self._known[0]), abs(y - self._known[1]))
        if not far:
            return
        self._known = x, y
        self._drift = far + (self._drift if now - self._drift_at < 0.4 else 0)
        self._drift_at = now
        if self._drift > 12 or self.taken:      # less is a bump against the desk
            self._touch(self.AFTER_MOVING)

    def _user_types(self) -> bool:
        tick, before = desktop.last_input(), self._tick
        self._tick = tick
        if tick == before or time.perf_counter() - self._own_key < 0.25:
            return False
        return keys.typed_down()

    @property
    def taken(self) -> bool:
        """The user is using the mouse or keyboard."""
        return self.hold() or time.perf_counter() < self._until

    def give_way(self) -> None:
        """Wait until the user has let go of the mouse. "Stop", Esc and new words still get through."""
        if not self.taken:
            return
        start = time.perf_counter()
        self.on_pause(True)
        try:
            while self.taken:
                self.sleep(0.03)
        finally:
            self.waited += time.perf_counter() - start
            self.on_pause(False)

    def _yield(self) -> None:
        """Before every click, key and step of the pointer. What was planned may not be right any more after the wait."""
        self.check()
        if self.taken:
            self.give_way()
            raise Interrupted()

    @staticmethod
    def _forget_buttons() -> bool:
        """True if a mouse button is down, or was since the last look."""
        return keys.buttons_down()

    def regain(self) -> None:
        """If the user clicked into another program meanwhile, go back to the window ZeroDive was working in."""
        self._resting = None
        if not self._lost:
            return
        self.give_way()
        lost = self._lost
        end = time.perf_counter() + 3
        while (self._held or time.perf_counter() - self._click_time < 0.15) and time.perf_counter() < end:
            self.sleep(0.02)
        front = desktop.foreground()
        if front != lost and desktop.shown(lost) and not desktop.minimized(lost) \
                and (not front or desktop.pid_of(front) != desktop.pid_of(lost)):
            desktop.activate(lost)
        self._lost = 0

    def _still_typing(self) -> None:
        self.check()
        if not self.meddled:
            self.give_way()              # moving the mouse alone does no harm: go on where it stopped
        if self.meddled:                 # the cursor may be somewhere else now
            raise Interrupted()
        self.on_type()
        self._own_key = time.perf_counter()

    def sleep(self, seconds: float) -> None:
        if self._stop.wait(seconds):
            raise Stopped(self._reason)

    # --- raw input ------------------------------------------------------------------------
    def _send(self, *events) -> None:
        self.check()
        if not keys.post(*events):
            raise InputBlocked("the system refused the input")

    def _at(self, x: int, y: int):
        vx, vy, vw, vh = desktop.virtual_screen()
        if not (vx <= x < vx + vw and vy <= y < vy + vh):
            raise InputBlocked(f"{x},{y} is off the screen")
        return keys.move(x, y)

    def move(self, x: int, y: int) -> None:
        with self._lock:
            try:
                self._move(x, y)
            finally:
                self._known = desktop.cursor()

    def _step(self, x: int, y: int) -> None:
        """One step of a visible movement, unless the user has moved the mouse meanwhile."""
        with self._lock:
            self._notice()
            if not self.taken:
                was = desktop.cursor()
                self._send(self._at(x, y))
                end = time.perf_counter() + 0.03
                while True:
                    now = desktop.cursor()
                    near = abs(now[0] - x) <= 1 and abs(now[1] - y) <= 1
                    if near or time.perf_counter() > end:
                        break
                    time.sleep(0.001)
                self._known = now if near or now == was else (x, y)      # not moved at all: Windows refused it
                if near:
                    self.on_move(x, y)
        self._yield()

    def _move(self, x: int, y: int) -> None:
        there = self._at(x, y)
        far = lambda: max(abs(a - b) for a, b in zip(desktop.cursor(), (x, y)))
        for _ in range(5):               # the user may be moving the mouse at the same moment
            self._send(there)
            for _ in range(4):
                if far() <= 1:
                    return
                time.sleep(0.002)
        keys.warp(x, y)
        if far() > 60:
            raise InputBlocked("the pointer did not move (an administrator window may be in front)")

    def glide(self, x: int, y: int, seconds: float = 0.18) -> None:
        """Move there the way a hand does, so the user can follow the pointer."""
        self._at(x, y)
        self._yield()
        x0, y0 = desktop.cursor()
        start = time.perf_counter()
        if max(abs(x - x0), abs(y - y0)) > 40:
            while (part := (time.perf_counter() - start) / seconds) < 1:
                part = part * part * (3 - 2 * part)
                self._step(round(x0 + (x - x0) * part), round(y0 + (y - y0) * part))
                time.sleep(0.006)
            self._step(x, y)
        self.move(x, y)

    @contextlib.contextmanager
    def _working_at(self, *points):
        """Use the mouse there, then give the pointer back if the user was about to press a button on our bar."""
        self._yield()
        self.sent += 1
        with self.aside(*points), self._lock:
            now = desktop.cursor()         # before the pointer is held somewhere else
            self._resting = now if self.on_bar(*now) else None
            try:
                with keys.pinned(*points[0]):
                    yield
            finally:
                if self._resting:
                    time.sleep(0.05)     # the program must have received the click first
                    keys.warp(*self._resting)
                    self._resting = None
                self._known = desktop.cursor()

    # --- actions --------------------------------------------------------------------------
    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        """The pointer is held on the spot for these few milliseconds, so the user moving the mouse cannot spoil it."""
        with self._working_at((x, y)):
            self.move(x, y)
            self.sleep(0.012)
            there = self._at(x, y)
            for i in range(count):
                if i:
                    time.sleep(0.04)
                self._send(there, keys.button(button, True, x, y, i + 1))
                time.sleep(0.015)
                keys.post(there, keys.button(button, False, x, y, i + 1))      # also when the user stops us now
            self._forget_buttons()       # these presses were ours

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        with self._working_at((x1, y1), (x2, y2)):
            self.move(x1, y1)
            self.sleep(0.03)
            self._send(self._at(x1, y1), keys.button("left", True, x1, y1))
            end = x1, y1
            try:
                steps = max(8, int(max(abs(x2 - x1), abs(y2 - y1)) / 40))
                for i in range(1, steps + 1):
                    x, y = x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps
                    keys.pin(x, y)
                    self._send(self._at(x, y))
                    self.on_move(x, y)
                    self.sleep(0.01)
                self.sleep(0.04)
                end = x2, y2
            finally:
                keys.post(self._at(*end), keys.button("left", False, *end))
                self._forget_buttons()

    def scroll(self, x: int, y: int, dx: int = 0, dy: int = 0) -> None:
        with self._working_at((x, y)):
            self.move(x, y)
            there = self._at(x, y)
            for _ in range(abs(dy)):
                self._send(there, keys.wheel(0, 1 if dy > 0 else -1))
                self.sleep(0.01)
            for _ in range(abs(dx)):
                self._send(there, keys.wheel(1 if dx > 0 else -1, 0))
                self.sleep(0.01)

    def press(self, combo: str) -> None:
        vks = parse_combo(combo)
        if keys.ESC in vks:
            self._own_esc = time.perf_counter()
        self._yield()
        self.sent += 1
        self._own_key = time.perf_counter()
        try:
            for vk in vks:
                self._send(keys.key(vk))
        finally:
            keys.post(*[keys.key(vk, up=True) for vk in reversed(vks)])

    def insert(self, text: str) -> bool:
        """Hand the whole text to the text field in one step. False if that is not possible there."""
        self._yield()
        if not keys.insert(text):
            return False
        self.sent += 1
        return True

    def type_keys(self, text: str) -> None:
        """Press the real keys one by one, for games, typing tests and pages that watch the keyboard itself."""
        self._yield()
        self.sent += 1
        presses = keys.real_keys()
        for ch in text.replace("\r\n", "\n"):
            self._still_typing()
            events = presses(ch)
            if not events:
                self.type(ch, slow=True)  # not on this keyboard
                continue
            self._send(*events)
            self.sleep(0.016)

    def type(self, text: str, slow: bool = False) -> None:
        """Unicode input, so the result does not depend on the keyboard layout."""
        self._yield()
        self.sent += 1
        text = text.replace("\r\n", "\n")
        size, pause = (1, 0.018) if slow else keys.BURST
        for start in range(0, len(text), size):
            self._still_typing()
            self._send(*keys.text(text[start:start + size]))
            self.sleep(pause)
