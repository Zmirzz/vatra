"""Lets the user's screen reader read words aloud and on a braille display.

The bar and its card are painted, so a screen reader finds nothing in them. The bar therefore holds one tiny real text of Windows,
marked as a live region: a screen reader reads it out whenever it changes, without the keyboard having to be on it.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w

import comtypes
import comtypes.client
from comtypes import COMMETHOD, GUID, HRESULT
from comtypes.automation import VARIANT

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.SetWindowTextW.argtypes = [w.HWND, w.LPCWSTR]
user32.NotifyWinEvent.argtypes = [w.DWORD, w.HWND, w.LONG, w.LONG]
user32.NotifyWinEvent.restype = None
CHANGED, CLIENT, ASSERTIVE = 0x8019, -4, 2         # EVENT_OBJECT_LIVEREGIONCHANGED, OBJID_CLIENT, read it at once
LIVE = GUID("{c12bcd8e-2a8e-4950-8ae7-3625111d58eb}")


class _Props(comtypes.IUnknown):
    """IAccPropServices, up to the one method that is needed."""
    _iid_ = GUID("{6e26e776-04f0-495d-80e4-3330352e3169}")
    _methods_ = [
        COMMETHOD([], HRESULT, "SetPropValue"),
        COMMETHOD([], HRESULT, "SetPropServer"),
        COMMETHOD([], HRESULT, "ClearProps"),
        COMMETHOD([], HRESULT, "SetHwndProp", (["in"], w.HWND, "hwnd"), (["in"], w.DWORD, "object"), (["in"], w.DWORD, "child"),
                  (["in"], GUID, "which"), (["in"], VARIANT, "value")),
    ]


_texts: dict[int, tuple] = {}


def announce(hwnd: int, text: str) -> None:
    """Call it on the window's own thread. Newer words replace those that are still being read."""
    if hwnd not in _texts:
        comtypes.CoInitialize()          # comtypes may have been imported on another thread first
        label = user32.CreateWindowExW(0, "STATIC", "", 0x40000000 | 0x10000000 | 0x80, 0, 0, 1, 1, hwnd, None, None, None)    # child, visible, "&" is a letter
        if not label:
            raise ctypes.WinError(ctypes.get_last_error())
        props = comtypes.client.CreateObject(GUID("{b5f8350b-0548-48b1-a6ee-88bd00b4a5e7}"), interface=_Props)
        props.SetHwndProp(label, CLIENT & 0xFFFFFFFF, 0, LIVE, VARIANT(ASSERTIVE))
        _texts[hwnd] = label, props      # the mark is gone when the service is
    label = _texts[hwnd][0]
    user32.SetWindowTextW(label, text)
    user32.NotifyWinEvent(CHANGED, label, CLIENT, 0)
