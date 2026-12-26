"""Thin Win32 layer. Every coordinate in ZeroDive is a physical pixel on the virtual desktop."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import json
import os
import re
import subprocess
import time

from .window import Rect, Window

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

# Must run before any window or capture call, or Windows hands us scaled coordinates.
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2

for _name, _args, _res in [
    ("GetForegroundWindow", [], w.HWND),
    ("SetForegroundWindow", [w.HWND], w.BOOL),
    ("BringWindowToTop", [w.HWND], w.BOOL),
    ("IsWindow", [w.HWND], w.BOOL),
    ("IsWindowVisible", [w.HWND], w.BOOL),
    ("IsIconic", [w.HWND], w.BOOL),
    ("ShowWindow", [w.HWND, ctypes.c_int], w.BOOL),
    ("GetWindowRect", [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
    ("GetWindowTextW", [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
    ("GetClassNameW", [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
    ("GetWindowThreadProcessId", [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
    ("GetAncestor", [w.HWND, w.UINT], w.HWND),
    ("WindowFromPoint", [w.POINT], w.HWND),
    ("PostMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
    ("AttachThreadInput", [w.DWORD, w.DWORD, w.BOOL], w.BOOL),
    ("GetAsyncKeyState", [ctypes.c_int], ctypes.c_short),
    ("MessageBoxW", [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT], ctypes.c_int),
    ("IsHungAppWindow", [w.HWND], w.BOOL),
]:
    _f = getattr(user32, _name)
    _f.argtypes, _f.restype = _args, _res
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
kernel32.GetCurrentProcess.restype = w.HANDLE
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
advapi32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]

_ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [_ENUM, w.LPARAM]

def title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid_of(hwnd: int) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def exe_of(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return os.path.basename(buf.value) if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def frame_rect(hwnd: int) -> Rect:
    """The visible frame. GetWindowRect includes invisible borders, which breaks maximized windows."""
    r = w.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _cloaked(hwnd: int) -> bool:
    v = w.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), 4)
    return bool(v.value)


def describe(hwnd: int) -> Window:
    pid = pid_of(hwnd)
    return Window(hwnd, title(hwnd), class_name(hwnd), pid, exe_of(pid), frame_rect(hwnd))


OWN_PIDS: set[int] = {os.getpid()}  # ZeroDive's own windows are never something to work on


def windows(titled_only: bool = True, minimized: bool = False) -> list[Window]:
    """Visible top-level windows, front to back. With minimized=True, also the ones on the taskbar only."""
    found: list[int] = []

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and (minimized or not user32.IsIconic(hwnd)) and not _cloaked(hwnd) \
                and pid_of(hwnd) not in OWN_PIDS:
            found.append(hwnd)
        return True

    user32.EnumWindows(_ENUM(visit), 0)
    out = []
    for hwnd in found:
        l, t, r, b = frame_rect(hwnd)
        if r - l < 2 or b - t < 2 or (titled_only and not title(hwnd)):
            continue
        out.append(describe(hwnd))
    return out


def above(hwnd: int) -> list[int]:
    """Visible windows in front of this one, front to back."""
    found: list[int] = []

    def visit(other, _):
        if other == hwnd:
            return False  # stop: everything after this is behind
        if user32.IsWindowVisible(other) and not user32.IsIconic(other) and not _cloaked(other) and pid_of(other) not in OWN_PIDS:
            l, t, r, b = frame_rect(other)
            if r - l > 2 and b - t > 2:
                found.append(other)
        return True

    user32.EnumWindows(_ENUM(visit), 0)
    return found


def foreground() -> int:
    return user32.GetForegroundWindow() or 0


class _GUIINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("active", w.HWND), ("focus", w.HWND), ("capture", w.HWND),
                ("menu", w.HWND), ("move", w.HWND), ("caret", w.HWND), ("rect", w.RECT)]


def focused_box() -> int:
    """The child window that receives keystrokes in the window in front."""
    info = _GUIINFO(cbSize=ctypes.sizeof(_GUIINFO))
    return (info.focus or 0) if user32.GetGUIThreadInfo(0, ctypes.byref(info)) else 0


def browser() -> str:
    """The program that opens web links. Skips a default browser that has been uninstalled."""
    import winreg
    shlwapi = ctypes.WinDLL("shlwapi")
    for kind in ("https", ".html"):
        size, path = w.DWORD(1024), ctypes.create_unicode_buffer(1024)
        if shlwapi.AssocQueryStringW(0, 2, kind, None, path, ctypes.byref(size)) == 0:
            if os.path.exists(path.value) and os.path.basename(path.value).lower() != "openwith.exe":
                return path.value
    for name in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"):
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = winreg.QueryValue(hive, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + name).strip('"')
            except OSError:
                continue
            if os.path.exists(path):
                return path
    return ""


class _LASTINPUT(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("time", w.DWORD)]


def last_input() -> int:
    """When the mouse or keyboard was last used, by anyone, in Windows' own milliseconds."""
    info = _LASTINPUT(cbSize=ctypes.sizeof(_LASTINPUT))
    user32.GetLastInputInfo(ctypes.byref(info))
    return info.time


def idle_seconds() -> float:
    """How long since anyone touched the mouse or keyboard."""
    return ((kernel32.GetTickCount() - last_input()) & 0xFFFFFFFF) / 1000


def same_scale(hwnd: int) -> bool:
    """False for an old program that Windows enlarges: it answers in its own, smaller pixels."""
    return user32.GetDpiForWindow(w.HWND(hwnd)) == user32.GetDpiForWindow(w.HWND(user32.FindWindowW("Shell_TrayWnd", None)))


def hit_test(hwnd: int, x: int, y: int) -> int:
    """Which part of its frame the window says is there: 8 minimize, 9 maximize, 20 close."""
    out = ctypes.c_size_t()
    user32.SendMessageTimeoutW(w.HWND(hwnd), 0x0084, 0, w.LPARAM((y & 0xFFFF) << 16 | x & 0xFFFF), 2, 200, ctypes.byref(out))
    return out.value


def corner(hwnd: int, which: str) -> tuple[int, int] | None:
    """Where the window's own minimize, maximize or close button is, when it is not on the list of controls."""
    if not same_scale(hwnd):
        return None
    l, t, r, _ = frame_rect(hwnd)
    y, code = max(t, 0) + 14, {"minimize": 8, "maximize": 9, "close": 20}[which]
    hits = [x for x in range(r - 4, max(r - 260, l), -6) if hit_test(hwnd, x, y) == code]
    return ((hits[0] + hits[-1]) // 2, y) if hits else None


def exists(hwnd: int) -> bool:
    return bool(user32.IsWindow(hwnd))


def shown(hwnd: int) -> bool:
    """Still open and not hidden. A minimized window counts as shown."""
    return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd) and not _cloaked(hwnd))


def minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def maximized(hwnd: int) -> bool:
    return bool(user32.IsZoomed(hwnd))


def minimize(hwnd: int) -> None:
    user32.ShowWindowAsync(hwnd, 6)


def maximize(hwnd: int) -> None:
    user32.ShowWindowAsync(hwnd, 3)


def restore(hwnd: int, _rect: Rect) -> None:
    """From maximized back to the size it had, which Windows remembers."""
    user32.ShowWindowAsync(hwnd, 9)


def ask_close(hwnd: int) -> None:
    user32.PostMessageW(hwnd, 0x0010, 0, 0)


def popups(win: Window) -> list[int]:
    """Menus and dropdowns are separate windows that sit above their app."""
    return [h for h in above(win.hwnd) if pid_of(h) == win.pid or class_name(h) in ("#32768", "Xaml_WindowedPopupClass")][:3]


def taskbar() -> int:
    return user32.FindWindowW("Shell_TrayWnd", None) or 0


def root_at(x: int, y: int) -> int:
    hwnd = user32.WindowFromPoint(w.POINT(x, y))
    return (user32.GetAncestor(hwnd, 2) or hwnd) if hwnd else 0


def activate(hwnd: int, timeout: float = 1.0) -> bool:
    """Bring a window to the front and confirm that Windows really did it."""
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    end = time.perf_counter() + timeout
    attempt = 0
    while time.perf_counter() < end:
        if foreground() == hwnd:
            return True
        # Windows lets the program behind the latest input change the front window. A zero-length mouse move counts.
        user32.mouse_event(0x0001, 0, 0, 0, 0)
        if attempt % 2 == 0:
            user32.SetForegroundWindow(hwnd)
        else:
            # Windows refuses background processes; borrow the front thread's input queue.
            me = kernel32.GetCurrentThreadId()
            other = user32.GetWindowThreadProcessId(foreground(), None)
            user32.AttachThreadInput(me, other, True)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.AttachThreadInput(me, other, False)
        attempt += 1
        time.sleep(0.05)
    return foreground() == hwnd


def _elevated(process) -> bool | None:
    token = w.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        return None
    try:
        value, size = w.DWORD(), w.DWORD()
        advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))
        return bool(value.value)
    finally:
        kernel32.CloseHandle(token)


def self_elevated() -> bool:
    return bool(_elevated(kernel32.GetCurrentProcess()))


def blocks_input(hwnd: int) -> bool:
    """True when the window runs as administrator and we don't: Windows silently drops our input."""
    if self_elevated():
        return False
    handle = kernel32.OpenProcess(0x1000, False, pid_of(hwnd))
    if not handle:
        return False
    try:
        # Being refused the token of a normal desktop app also means it is more privileged.
        return _elevated(handle) is not False
    finally:
        kernel32.CloseHandle(handle)


class _MONITOR(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("full", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


def monitor_rect(x: int, y: int) -> Rect:
    """The usable part (without the taskbar) of the display at this point."""
    user32.MonitorFromPoint.restype = ctypes.c_void_p
    info = _MONITOR(cbSize=ctypes.sizeof(_MONITOR))
    user32.GetMonitorInfoW(ctypes.c_void_p(user32.MonitorFromPoint(w.POINT(x, y), 2)), ctypes.byref(info))
    return info.work.left, info.work.top, info.work.right, info.work.bottom


def virtual_screen() -> Rect:
    g = user32.GetSystemMetrics
    return g(76), g(77), g(78), g(79)  # x, y, width, height


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def scale() -> float:
    """How much larger than normal things are drawn."""
    return user32.GetDpiForSystem() / 96


def cursor() -> tuple[int, int]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def ask_user(text: str, heading: str = "ZeroDive") -> bool:
    """Yes/No box above every window. ZeroDive sends no input while it is open."""
    return user32.MessageBoxW(None, text, heading, 0x4 | 0x30 | 0x40000 | 0x10000 | 0x100) == 6


# Kernel anti-cheats may treat input tools as cheats, so ZeroDive never runs beside these games.
ANTI_CHEAT = {
    "valorant.exe", "valorant-win64-shipping.exe", "leagueclient.exe", "league of legends.exe",
    "easyanticheat.exe", "easyanticheat_eos.exe", "beservice.exe", "beservice_x64.exe",
    "faceitclient.exe", "faceitservice.exe",
}


def running_games() -> list[str]:
    ids = (w.DWORD * 4096)()
    used = w.DWORD()
    kernel32.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(used))
    names = {exe_of(p).lower() for p in ids[: used.value // 4] if p}
    return sorted(names & ANTI_CHEAT)


def announce(hwnd: int, text: str) -> None:
    """Let the user's screen reader read this. On the window's own thread."""
    from .win_reader import announce as read
    read(hwnd, text)


# --- ZeroDive's own windows ---------------------------------------------------------------------
def hide_from_capture(hwnd: int) -> None:
    user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), 0x11)


def _style(hwnd: int, change) -> None:
    get, put = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
    get.argtypes, get.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_ssize_t
    put.argtypes, put.restype = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
    put(hwnd, -20, change(get(hwnd, -20)))


def click_through(hwnd: int, on: bool) -> None:
    """While on, the mouse and ZeroDive's own "what is under this point" both ignore the window."""
    _style(hwnd, lambda s: (s | 0x00080000 | 0x20) if on else (s | 0x00080000) & ~0x20)     # layered; transparent to the mouse
    user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0, 255, 2)  # a layered window shows nothing until this is set


def never_active(hwnd: int, on: bool) -> None:
    """While on, the window can be clicked without taking the keyboard from the program in front."""
    _style(hwnd, lambda s: (s | 0x08000000) if on else (s & ~0x08000000))


def on_taskbar(hwnd: int) -> None:
    """A button on the taskbar, although the window has no title bar."""
    _style(hwnd, lambda s: s & ~0x80 | 0x40000)


def stack(hwnds: list[int]) -> None:
    """Above every other window, the last one on top."""
    for hwnd in hwnds:
        user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x13)


def handle(widget) -> int:
    """The window that a Tk widget lives in."""
    return user32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()


_only = None                     # held while ZeroDive is open


def already_open() -> bool:
    """Two bars would both listen and both act, so a second start only shows the first one."""
    global _only
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    _only = kernel.CreateMutexW(None, False, "ZeroDive is open")
    if ctypes.get_last_error() != 183:
        return False
    find = ctypes.WinDLL("user32").FindWindowW
    find.restype = ctypes.c_void_p
    window = find("TkTopLevel", "ZeroDive")
    if window:
        user32.SetForegroundWindow(ctypes.c_void_p(window))
    return True


def let_go() -> None:
    """ZeroDive may be opened again right away."""
    if _only:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_only))


def own_app() -> None:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ZeroDive")     # its own icon on the taskbar


def take_keyboard(hwnd: int) -> None:
    """The user wants to type into this window."""
    activate(hwnd)


def hotkey(pressed, shifted, taken) -> None:
    """Calls pressed() at every Ctrl+Alt+G and shifted() with Shift as well, and does not return.
    taken(True) or taken(False): another program has the one with Shift, or the one without."""
    mine = {1: pressed, 2: shifted}
    for number in (1, 2):
        if not user32.RegisterHotKey(None, number, 0x0001 | 0x0002 | 0x4000 | (0x0004 if number == 2 else 0), ord("G")):
            del mine[number]
            taken(number == 2)
    msg = w.MSG()
    while mine and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x0312 and msg.wParam in mine:
            mine[msg.wParam]()


def missing_permissions(ask: bool = False) -> list[str]:
    return []                    # Windows lets every program see the screen and use the mouse


# --- opening things -------------------------------------------------------------------------------
RUNNABLE = (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".scr", ".com", ".lnk", ".reg", ".hta", ".wsf")


def is_path(text: str) -> bool:
    return bool(re.match(r"^[a-z]:[\\/]|^\\\\", text, re.I))


def is_settings_page(text: str) -> bool:
    return bool(re.match(r"^ms-settings:\S*$", text, re.I))


def runs(path: str) -> bool:
    """Opening this starts a program."""
    return path.lower().endswith(RUNNABLE)


def open_path(path: str) -> None:
    os.startfile(path)


def open_app(app_id: str) -> None:
    if os.path.isabs(app_id):
        os.startfile(app_id)
    else:
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app_id])


def open_url(program: list[str], url: str) -> None:
    subprocess.Popen([*program, url])


def program_name(path: str) -> str:
    return os.path.basename(path).lower()


def installed_apps() -> dict[str, str]:
    """What the Start menu offers: {name: id}."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
        capture_output=True, timeout=30, creationflags=0x08000000).stdout
    data = json.loads(out.decode("utf-8", "replace"))
    return {a["Name"]: a["AppID"] for a in (data if isinstance(data, list) else [data])}


def desktop_shortcuts() -> dict[str, str]:
    found = {}
    for folder in (desktop_folder(), os.path.expandvars(r"%PUBLIC%\Desktop")):
        for name in sorted(os.listdir(folder)) if folder and os.path.isdir(folder) else []:
            title, kind = os.path.splitext(name)
            if kind.lower() in (".lnk", ".url"):
                found.setdefault(re.sub(r" - Shortcut$", "", title), os.path.join(folder, name))
    return found


def desktop_folder() -> str:
    """The user's desktop, also when OneDrive has moved it."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return os.path.expandvars(winreg.QueryValueEx(key, "Desktop")[0])
    except OSError:
        return os.path.expanduser(r"~\Desktop")
