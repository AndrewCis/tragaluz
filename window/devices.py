# SPDX-License-Identifier: GPL-3.0-or-later
"""What Windows says is plugged in. It asks Windows and not the camera: nothing goes over the cable."""
from __future__ import annotations

import ctypes
import os
import re
from ctypes import wintypes
from pathlib import Path

SONY = r"USB\VID_054C"
STORAGE, SERVICE = "0E72", "0336"                              # the camera in mass storage mode, and in service mode
PRESENT, BY_ENUMERATOR, SERVICE_NAME = 0x100, 0x1, 0x5


def sony() -> list[tuple[str, str]]:
    """(product, driver) of each Sony device that is plugged in now."""
    cm = ctypes.WinDLL("cfgmgr32")
    size = wintypes.ULONG()
    if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", PRESENT | BY_ENUMERATOR):
        return []
    text = ctypes.create_unicode_buffer(size.value + 1024)
    if cm.CM_Get_Device_ID_ListW("USB", text, len(text), PRESENT | BY_ENUMERATOR):
        return []
    out = []
    for name in ctypes.wstring_at(ctypes.addressof(text), len(text)).split("\0"):
        m = re.match(re.escape(SONY) + r"&PID_([0-9A-F]{4})\\", name.upper())
        if not m:
            continue
        node, driver, room = wintypes.DWORD(), ctypes.create_unicode_buffer(256), wintypes.ULONG(512)
        if cm.CM_Locate_DevNodeW(ctypes.byref(node), name, 0) or cm.CM_Get_DevNode_Registry_PropertyW(node, SERVICE_NAME, None, driver, ctypes.byref(room), 0):
            driver.value = ""
        out.append((m[1], driver.value.lower()))
    return out


def camera(found: list[tuple[str, str]]) -> str:
    """none, ready, driver (Windows has no libusb driver for it), after (a step has run in this connection) or other (a Sony device in another mode)."""
    for product, driver in found:
        if product in (STORAGE, SERVICE):
            return "ready" if driver and driver != "usbstor" else "driver"
    if any(product == "096F" for product, _ in found):
        return "after"
    return "other" if found else "none"


def cards() -> list[Path]:
    """The removable drives with a BODYDATA.DAT in their root."""
    k = ctypes.WinDLL("kernel32")
    k.SetErrorMode(1)                                          # an empty reader does not open a dialog
    drives = k.GetLogicalDrives()
    letters = [f"{chr(65 + n)}:\\" for n in range(26) if drives >> n & 1 and k.GetDriveTypeW(f"{chr(65 + n)}:\\") == 2]
    return [Path(d) for d in letters if os.path.isfile(d + "BODYDATA.DAT")]


def awake(on: bool) -> None:
    """The PC does not go to sleep in the middle of a step."""
    ctypes.WinDLL("kernel32").SetThreadExecutionState(0x80000001 if on else 0x80000000)
