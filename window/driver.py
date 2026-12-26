# SPDX-License-Identifier: GPL-3.0-or-later
"""Puts Windows' own USB driver (WinUSB, which every Windows 11 has) on the camera, and takes it off again.

It runs as administrator, and it is the only part of this that does. It touches a device only if its USB ID is 054C 0E72 (the camera in mass storage mode) or
054C 0336 (in service mode), and only if Windows has no driver for it or has its own disk driver. It installs no file and no certificate. While it is on, the
camera is not a disk for this PC. When the window that opened it closes, Windows forgets the device, and the next time it is a disk again.

    driver.py here                 for the steps by hand: it asks Windows for permission, and lasts until Enter
    driver.py serve <process>      what then runs as administrator, until that process ends"""
from __future__ import annotations

import ctypes as C
import os
import re
import sys
import time
import uuid
from ctypes import wintypes as W
from pathlib import Path

OURS = "{6A1F0C52-3D0E-4B7B-9C55-7E2A41D9F0B3}"                # by it we know which devices were changed here
CAMERA = re.compile(r"USB\\VID_054C&PID_(0E72|0336)\\[^\\]+", re.I)
REPLACE = ("", "usbstor")                                      # any other driver was put by the person, and stays
WINUSB = "winusb.inf"
STEP, ONE = r"Local\Tragaluz step", r"Local\Tragaluz driver"     # a step holds the first while it runs (hold, in transport/): then nothing is taken off
CLASS_DRIVERS, SINGLE_INF, QUIET, HIDDEN_TOO, INHERIT = 1, 0x10000, 0x800000, 0x800, 2


class DEV(C.Structure):
    _fields_ = [("size", W.DWORD), ("cls", C.c_ubyte * 16), ("node", W.DWORD), ("x", C.c_void_p)]


class PARAMS(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), ("more", W.DWORD), ("hwnd", W.HWND), ("call", C.c_void_p), ("ctx", C.c_void_p), ("queue", C.c_void_p), ("x", C.c_void_p),
                ("y", W.DWORD), ("path", W.WCHAR * 260)]


class DRIVER(C.Structure):
    _fields_ = [("size", W.DWORD), ("type", W.DWORD), ("x", C.c_void_p), ("text", W.WCHAR * 256), ("maker", W.WCHAR * 256), ("provider", W.WCHAR * 256), ("date", W.FILETIME),
                ("version", C.c_ulonglong)]


class DETAIL(C.Structure):
    _fields_ = [("size", W.DWORD), ("date", W.FILETIME), ("at", W.DWORD), ("long", W.DWORD), ("x", C.c_void_p), ("section", W.WCHAR * 256), ("inf", W.WCHAR * 260), ("text", W.WCHAR * 256),
                ("id", W.WCHAR * 1)]


class RUN(C.Structure):
    _fields_ = [("size", W.DWORD), ("mask", W.DWORD), ("hwnd", W.HWND), ("verb", W.LPCWSTR), ("file", W.LPCWSTR), ("words", W.LPCWSTR), ("folder", W.LPCWSTR), ("show", C.c_int), ("inst", W.HINSTANCE),
                ("ids", C.c_void_p), ("cls", W.LPCWSTR), ("key", W.HKEY), ("hot", W.DWORD), ("icon", W.HANDLE), ("process", W.HANDLE)]


SETUP, NEW, CM = C.WinDLL("setupapi", use_last_error=True), C.WinDLL("newdev", use_last_error=True), C.WinDLL("cfgmgr32")
REG, K32 = C.WinDLL("advapi32"), C.WinDLL("kernel32", use_last_error=True)
P = C.c_void_p
for lib, name, back, *args in (
        (SETUP, "SetupDiCreateDeviceInfoList", P, P, W.HWND), (SETUP, "SetupDiDestroyDeviceInfoList", W.BOOL, P),
        (SETUP, "SetupDiGetDeviceInstallParamsW", W.BOOL, P, P, P), (SETUP, "SetupDiSetDeviceInstallParamsW", W.BOOL, P, P, P),
        (SETUP, "SetupDiBuildDriverInfoList", W.BOOL, P, P, W.DWORD), (SETUP, "SetupDiEnumDriverInfoW", W.BOOL, P, P, W.DWORD, W.DWORD, P),
        (SETUP, "SetupDiGetDriverInfoDetailW", W.BOOL, P, P, P, P, W.DWORD, P), (SETUP, "SetupDiOpenDeviceInfoW", W.BOOL, P, W.LPCWSTR, W.HWND, W.DWORD, P),
        (SETUP, "SetupDiCreateDevRegKeyW", P, P, P, W.DWORD, W.DWORD, W.DWORD, P, W.LPCWSTR), (SETUP, "SetupDiOpenDevRegKey", P, P, P, W.DWORD, W.DWORD, W.DWORD, W.DWORD),
        (NEW, "DiInstallDevice", W.BOOL, W.HWND, P, P, P, W.DWORD, P), (NEW, "DiUninstallDevice", W.BOOL, W.HWND, P, P, W.DWORD, P),
        (REG, "RegSetValueExW", W.LONG, P, W.LPCWSTR, W.DWORD, W.DWORD, P, W.DWORD), (REG, "RegQueryValueExW", W.LONG, P, W.LPCWSTR, P, P, P, P), (REG, "RegCloseKey", W.LONG, P),
        (K32, "OpenProcess", P, W.DWORD, W.BOOL, W.DWORD), (K32, "WaitForSingleObject", W.DWORD, P, W.DWORD), (K32, "CreateMutexW", P, P, W.BOOL, W.LPCWSTR),
        (K32, "OpenMutexW", P, W.DWORD, W.BOOL, W.LPCWSTR), (K32, "CloseHandle", W.BOOL, P)):
    f = getattr(lib, name)
    f.restype, f.argtypes = back, args


def ok(value, what: str):
    if not value or value == P(-1).value:
        raise OSError(f"{what}: Windows says {C.get_last_error() & 0xffffffff:#x}")
    return value


# ------------------------------------------------------------ what there is
def devices(present: bool = True) -> list[tuple[str, str]]:
    """(name, driver) of the camera's two USB devices: the ones plugged in, or also the ones that Windows remembers."""
    size, flags = W.ULONG(), 1 | (0x100 if present else 0)
    if CM.CM_Get_Device_ID_List_SizeW(C.byref(size), "USB", flags):
        return []
    text = C.create_unicode_buffer(size.value + 1024)
    if CM.CM_Get_Device_ID_ListW("USB", text, len(text), flags):
        return []
    return [(n, service(n)) for n in C.wstring_at(C.addressof(text), len(text)).split("\0") if CAMERA.fullmatch(n)]


def service(name: str) -> str:
    node, out, room = W.DWORD(), C.create_unicode_buffer(256), W.ULONG(512)
    if CM.CM_Locate_DevNodeW(C.byref(node), name, 1) or CM.CM_Get_DevNode_Registry_PropertyW(node, 5, None, out, C.byref(room), 0):
        return ""
    return out.value.lower()


class Set:
    """One device, opened by its name."""

    def __init__(self, name: str, inf: str = ""):
        self.name, self.dev = name, DEV(C.sizeof(DEV))
        self.h = ok(SETUP.SetupDiCreateDeviceInfoList(None, None), "list")
        if inf:                                                # the drivers of that one file, whatever device they are for
            p = PARAMS(C.sizeof(PARAMS))
            ok(SETUP.SetupDiGetDeviceInstallParamsW(self.h, None, C.byref(p)), "settings")
            p.flags, p.more, p.path = p.flags | SINGLE_INF | QUIET, p.more | HIDDEN_TOO, os.path.join(os.environ["SYSTEMROOT"], "INF", inf)
            ok(SETUP.SetupDiSetDeviceInstallParamsW(self.h, None, C.byref(p)), "settings")
            ok(SETUP.SetupDiBuildDriverInfoList(self.h, None, CLASS_DRIVERS), inf)
        ok(SETUP.SetupDiOpenDeviceInfoW(self.h, name, None, INHERIT if inf else 0, C.byref(self.dev)), name)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        SETUP.SetupDiDestroyDeviceInfoList(self.h)

    def driver(self, section: str) -> DRIVER:
        d, i = DRIVER(C.sizeof(DRIVER)), 0
        while SETUP.SetupDiEnumDriverInfoW(self.h, C.byref(self.dev), CLASS_DRIVERS, i, C.byref(d)):
            raw = C.create_string_buffer(8192)
            t = DETAIL.from_buffer(raw)
            t.size = C.sizeof(DETAIL)
            if SETUP.SetupDiGetDriverInfoDetailW(self.h, C.byref(self.dev), C.byref(d), raw, len(raw), None) and t.section.upper() == section:
                return d
            i += 1
        raise OSError(f"this Windows has no {section} driver")

    def mark(self) -> None:
        """The name under which programs find the device."""
        key = ok(SETUP.SetupDiCreateDevRegKeyW(self.h, C.byref(self.dev), 1, 0, 1, None, None), "key")
        value = C.create_unicode_buffer(OURS + "\0")
        try:
            if e := REG.RegSetValueExW(key, "DeviceInterfaceGUIDs", 0, 7, value, C.sizeof(value)):
                raise OSError(f"mark: Windows says {e:#x}")
        finally:
            REG.RegCloseKey(key)

    def marked(self) -> bool:
        key = SETUP.SetupDiOpenDevRegKey(self.h, C.byref(self.dev), 1, 0, 1, 0x20019)
        if not key or key == P(-1).value:
            return False
        value, size = C.create_unicode_buffer(512), W.DWORD(1024)
        found = not REG.RegQueryValueExW(key, "DeviceInterfaceGUIDs", None, None, value, C.byref(size))
        REG.RegCloseKey(key)
        return found and OURS in C.wstring_at(value, size.value // 2).split("\0")


# ------------------------------------------------------------ what it does
def on(name: str) -> None:
    """Windows' own WinUSB on this device."""
    with Set(name, WINUSB) as s:
        drv = s.driver("WINUSB")
        s.mark()
        later = W.BOOL()                                       # without it, Windows would ask the person to restart the PC
        ok(NEW.DiInstallDevice(None, s.h, C.byref(s.dev), C.byref(drv), 0, C.byref(later)), "install")
        if later:
            raise OSError("something on this PC is using the card: it is ready when the cable goes out and in again")


def off(name: str) -> None:
    """Windows forgets this device, plugged in or not. When it sees it again it chooses a driver as if it were the first time."""
    with Set(name) as s:
        ok(NEW.DiUninstallDevice(None, s.h, C.byref(s.dev), 0, C.byref(W.BOOL())), "forget")


def again() -> None:
    node = W.DWORD()
    if not CM.CM_Locate_DevNodeW(C.byref(node), None, 0):
        CM.CM_Reenumerate_DevNode(node, 0)


def all_off(say=print) -> None:
    names = []
    for name, driver in devices(False):
        with Set(name) as s:
            if driver == "winusb" and s.marked():
                names.append(name)
    for name in names:
        off(name)
        say("off", short(name))
    if names:
        again()


def short(name: str) -> str:                                   # the rest of the name can be the camera's serial number
    return name.split("\\")[1].upper()


def busy() -> bool:
    """A step is running, from the window or by hand: it goes on even if the window is closed."""
    h = K32.OpenMutexW(0x100000, False, STEP)
    if h:
        K32.CloseHandle(h)
    return bool(h) or C.get_last_error() != 2                  # 2: there is none


def serve(window: int, say=print) -> None:
    parent = K32.OpenProcess(0x100000, False, window)          # to wait for it
    failed: dict[str, int] = {}
    K32.WaitForSingleObject(ok(K32.CreateMutexW(None, False, ONE), "turn"), 0xffffffff)            # the one of a window that was closed ends first
    say("ready")
    while parent and K32.WaitForSingleObject(parent, 250) == 258:
        there = devices()
        failed = {n: c for n, c in failed.items() if n in dict(there)}
        for name, driver in there:
            if driver not in REPLACE or failed.get(name, 0) >= 3:
                continue
            start = time.monotonic()
            try:
                on(name)
                say("on", short(name), f"{time.monotonic() - start:.1f} s")
            except OSError as e:
                failed[name] = failed.get(name, 0) + 1
                say("not", short(name), e)
    while busy():
        time.sleep(1)
    all_off(say)
    say("end")


# ------------------------------------------------------------ from the window, without being administrator
def permit():
    """Windows asks the person, and if they say yes, this same file goes on as administrator until this process ends. None if they say no."""
    r = RUN(C.sizeof(RUN), 0x40)                               # 0x40: to know whether it is still there
    r.hwnd, r.verb = C.WinDLL("user32").GetForegroundWindow(), "runas"
    r.file = str(Path(sys.base_prefix) / "pythonw.exe")        # the one of a .venv opens a console behind
    r.words = f'-I -B -X utf8 "{Path(__file__).resolve()}" serve {os.getpid()}'
    r.folder = os.path.join(os.environ["SYSTEMROOT"], "System32")
    return r.process if C.WinDLL("shell32").ShellExecuteExW(C.byref(r)) else None


def alive(process) -> bool:
    return bool(process) and K32.WaitForSingleObject(process, 0) == 258


def here() -> int:
    print("Windows will ask whether Python can make changes: it is to put its own USB driver on the camera, and on nothing else.")
    process = permit()
    if not process:
        print("Without that permission nothing was changed.")
        return 1
    input("Ready. Leave this open, plug the camera in, and do the steps in another window. When you finish, press Enter here: the camera is a disk again the next time you plug it in.\n")
    return 0


def main() -> None:
    if sys.argv[1:] == ["here"]:
        sys.exit(here())
    window = int(sys.argv[2]) if sys.argv[1:2] == ["serve"] else sys.exit(__doc__)
    folder = Path(__file__).resolve().parents[1] / "reports/window"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_driver.txt").open("w", encoding="utf8", buffering=1) as log:
        def say(*words) -> None:
            print(f"{time.time():.1f}", *words, file=log)
        try:
            serve(window, say)
        except Exception as e:                                 # there is no console: the file is the only place to say it
            say("stopped", type(e).__name__, e)
            raise


if __name__ == "__main__":
    main()
