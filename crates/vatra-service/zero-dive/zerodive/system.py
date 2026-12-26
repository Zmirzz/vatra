"""Which computer this is. `desktop` knows its windows and screen, `keys` its mouse and keyboard.

win32.py and mac.py offer the same functions, and so do win_input.py and mac_input.py. Everything else in ZeroDive is shared.
"""
from __future__ import annotations

import sys

MAC = sys.platform == "darwin"
SYSTEM, PC = ("macOS", "Mac") if MAC else ("Windows", "PC")

if MAC:
    from . import mac as desktop
    from . import mac_input as keys
else:
    from . import win32 as desktop
    from . import win_input as keys

__all__ = ["MAC", "PC", "SYSTEM", "desktop", "keys"]
