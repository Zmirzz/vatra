"""Mouse and keyboard events on Windows. hands.py decides when they are sent."""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as w

from . import win32

ULONG_PTR = ctypes.c_size_t


class _MOUSE(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", ULONG_PTR)]


class _KEY(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ULONG_PTR)]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSE), ("ki", _KEY)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _UNION)]


win32.user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]

KEYS = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
    "menu": 0x5D, "capslock": 0x14, "printscreen": 0x2C,
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
    ";": 0xBA, "=": 0xBB, "plus": 0xBB, ",": 0xBC, "-": 0xBD, "minus": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}
ESC, ENTER, TAB, SHIFT = 0x1B, 0x0D, 0x09, 0x10
SELECT_ALL = "ctrl+a"
BURST = 16, 0.004                # characters sent at once, and the pause after them
_EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}

# Every key but the mouse buttons, Esc (it stops the task), Shift, Ctrl, Alt, Windows and the volume and media keys.
_TYPED = [k for k in range(0x08, 0xFF) if k not in (0x10, 0x11, 0x12, 0x14, 0x1B, 0x5B, 0x5C) and not 0xA0 <= k <= 0xB7]


# --- events -------------------------------------------------------------------------------
def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _INPUT:
    return _INPUT(0, _UNION(mi=_MOUSE(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def move(x: int, y: int) -> _INPUT:
    vx, vy, vw, vh = win32.virtual_screen()
    # Ceiling division: Windows floors when it maps 0..65535 back to pixels.
    return _mouse(0x0001 | 0x8000 | 0x4000, -(-(x - vx) * 65536 // vw), -(-(y - vy) * 65536 // vh))


def button(name: str, down: bool, x: int, y: int, count: int = 1) -> _INPUT:
    """Pressed or let go where the pointer is. Windows itself counts double clicks."""
    return _mouse(_BUTTONS[name][0 if down else 1])


def wheel(dx: int, dy: int) -> _INPUT:
    """One notch: right and up are positive."""
    return _mouse(0x0800, data=120 * dy) if dy else _mouse(0x1000, data=120 * dx)


def key(vk: int, up: bool = False) -> _INPUT:
    flags = (0x0002 if up else 0) | (0x0001 if vk in _EXTENDED else 0)
    return _INPUT(1, _UNION(ki=_KEY(vk, win32.user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))


def text(chars: str) -> list[_INPUT]:
    """Unicode input, so the result does not depend on the keyboard layout."""
    out: list[_INPUT] = []
    for ch in chars:
        if ch in "\n\t":
            vk = ENTER if ch == "\n" else TAB
            out += [key(vk), key(vk, up=True)]
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            out += [_INPUT(1, _UNION(ki=_KEY(0, code, 0x0004, 0, 0))), _INPUT(1, _UNION(ki=_KEY(0, code, 0x0004 | 0x0002, 0, 0)))]
    return out


def real_keys():
    """A function from a character to the key presses that write it on this keyboard, or None when it is not on it."""
    layout = win32.user32.GetKeyboardLayout(win32.user32.GetWindowThreadProcessId(win32.foreground(), None))
    caps = win32.user32.GetKeyState(0x14) & 1

    def presses(ch: str) -> list[_INPUT] | None:
        code = ENTER if ch == "\n" else TAB if ch == "\t" else \
            win32.user32.VkKeyScanExW(ctypes.c_wchar(ch), ctypes.c_void_p(layout)) if len(ch.encode("utf-16-le")) == 2 else -1
        vk, state = code & 0xFF, (code >> 8) & 0xFF
        if code < 0 or state & ~1:
            return None
        shift = bool(state & 1) != bool(caps and ch.isalpha())
        return ([key(SHIFT)] if shift else []) + [key(vk), key(vk, up=True)] + ([key(SHIFT, up=True)] if shift else [])
    return presses


def post(*events: _INPUT) -> bool:
    return win32.user32.SendInput(len(events), (_INPUT * len(events))(*events), ctypes.sizeof(_INPUT)) == len(events)


def warp(x: int, y: int) -> None:
    win32.user32.SetCursorPos(x, y)


def pin(x: int, y: int) -> None:
    """Keep the pointer on this spot, whatever the hand on the mouse does."""
    win32.user32.ClipCursor(ctypes.byref(w.RECT(x, y, x + 1, y + 1)))


@contextlib.contextmanager
def pinned(x: int, y: int):
    before = w.RECT()
    win32.user32.GetClipCursor(ctypes.byref(before))
    pin(x, y)
    try:
        yield
    finally:
        win32.user32.ClipCursor(ctypes.byref(before))


def insert(body: str) -> bool:
    """Hand the whole text to a native Windows text box in one step. False if the cursor is not in one.

    Notepad loses keystrokes that arrive faster than about 60 a second; this has no such limit.
    """
    box = win32.focused_box()
    if not box or not win32.class_name(box).lower().startswith(("edit", "richedit")):
        return False
    done = ctypes.c_size_t()
    buffer = ctypes.create_unicode_buffer(body.replace("\r\n", "\n").replace("\n", "\r\n"))
    return bool(win32.user32.SendMessageTimeoutW(w.HWND(box), 0x00C2, ctypes.c_size_t(1), buffer, 0x0002, 3000, ctypes.byref(done)))


# --- what the user does -------------------------------------------------------------------
# 0x8000: held now. 0x0001: tapped since the last look, however briefly.
def esc_down() -> bool:
    return bool(win32.user32.GetAsyncKeyState(0x1B) & 0x8001)


def left_down() -> bool:
    return bool(win32.user32.GetAsyncKeyState(0x01) & 0x8001)


def buttons_down() -> bool:
    return any([win32.user32.GetAsyncKeyState(b) & 0x8001 for b in (1, 2, 4)])


def typed_down() -> bool:
    return any(win32.user32.GetAsyncKeyState(k) & 0x8000 for k in _TYPED)
