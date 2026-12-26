"""Letters and signs of the bar: Windows has a font full of signs, a Mac draws its own."""
from __future__ import annotations

import tkinter as tk

from .system import MAC

FONT = ".AppleSystemUIFont" if MAC else "Segoe UI"
SIGNS = "Segoe Fluent Icons"
MIC, SOUND, SOUND_OFF, CLOSE, SHIELD = "\ue720", "\ue767", "\ue74f", "\ue8bb", "\uea18"
BACK, NEXT, TICK, KEY = "\ue76b", "\ue76c", "\ue73e", "\ue8d7"
_APPLE = {MIC: "mic", SOUND: "speaker.wave.2", SOUND_OFF: "speaker.slash", CLOSE: "xmark", SHIELD: "checkmark.shield",
          BACK: "chevron.left", NEXT: "chevron.right", TICK: "checkmark", KEY: "key"}
_drawn: dict = {}                    # Tk forgets a picture that nobody holds


def font(size: int, bold: bool = False) -> tuple:
    if MAC:
        return (FONT, -size, "bold") if bold else (FONT, -size)
    return "Segoe UI Semibold" if bold else FONT, -size


def _picture(widget, sign: str, size: int, colour: str):
    look = sign, size, colour
    if look not in _drawn:
        from PIL import ImageTk

        from .mac_ink import symbol
        _drawn[look] = ImageTk.PhotoImage(symbol(_APPLE[sign], size, colour), master=widget.winfo_toplevel())
    return _drawn[look]


def on_label(label: tk.Label, sign: str, size: int, colour: str) -> None:
    if MAC:
        label.configure(image=_picture(label, sign, size, colour))
    else:
        label.configure(text=sign, fg=colour, font=(SIGNS, -size))


def on_canvas(c: tk.Canvas, x: float, y: float, sign: str, size: int, colour: str, **where) -> int:
    if MAC:
        return c.create_image(x, y, image=_picture(c, sign, size, colour), **where)
    return c.create_text(x, y, text=sign, font=(SIGNS, -size), fill=colour, **where)
