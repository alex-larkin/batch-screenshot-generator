# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Windows-only window helpers (stdlib ctypes): work-area size, sending windows to back, and
the creation flag that keeps child console programs from opening console windows."""

import ctypes
import subprocess
from ctypes import wintypes

# Pass as `creationflags` to every subprocess the package starts. Under pythonw (the GUI and its
# worker) there is no console to inherit, so each console program (adb, aapt2, taskkill,
# emulator.exe) would otherwise open its own console window in front of everything. It hides
# only the console: a program's own GUI window (the emulator's qemu window) still appears.
NO_CONSOLE = subprocess.CREATE_NO_WINDOW

_SPI_GETWORKAREA = 0x0030
_HWND_BOTTOM = 1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
    ]


def work_area_height() -> int:
    """Height in pixels of the primary monitor's work area (screen minus taskbar)."""
    rect = wintypes.RECT()
    ok = ctypes.windll.user32.SystemParametersInfoW(
        _SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    if not ok:
        raise OSError("SystemParametersInfoW(SPI_GETWORKAREA) failed")
    return int(rect.bottom - rect.top)


def _process_tree(root_pid: int) -> set[int]:
    """root_pid plus all its descendants, from a Toolhelp process snapshot."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snap is None or snap == _INVALID_HANDLE:
        raise OSError("CreateToolhelp32Snapshot failed")
    children: dict[int, list[int]] = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        more = kernel32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(entry))
        while more:
            children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
            more = kernel32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    tree, todo = {root_pid}, [root_pid]
    while todo:
        for child in children.get(todo.pop(), []):
            if child not in tree:
                tree.add(child)
                todo.append(child)
    return tree


def send_process_windows_to_back(pid: int) -> int:
    """Put every visible top-level window of pid's process tree at the bottom of the z-order.

    Does not move, resize or activate them. Returns how many windows were moved; raises
    OSError if the window enumeration failed or a callback error occurred.
    """
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL

    pids = _process_tree(pid)
    moved = 0
    errors: list[BaseException] = []

    def callback(hwnd, _lparam):
        nonlocal moved
        try:
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value in pids and user32.IsWindowVisible(hwnd):
                if user32.SetWindowPos(hwnd, _HWND_BOTTOM, 0, 0, 0, 0,
                                       _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE):
                    moved += 1
        except Exception as e:  # never let an exception cross the ctypes boundary
            errors.append(e)
            return False
        return True

    ok = user32.EnumWindows(enum_proc(callback), 0)
    if errors:
        raise OSError(f"window enumeration failed: {errors[0]}") from errors[0]
    if not ok:
        raise OSError(f"EnumWindows failed (error {ctypes.get_last_error()})")
    return moved
