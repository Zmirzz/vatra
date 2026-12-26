"""What a window is, on every system."""
from __future__ import annotations

from dataclasses import dataclass

Rect = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    cls: str
    pid: int
    exe: str
    rect: Rect
