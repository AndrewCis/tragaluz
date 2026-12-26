# SPDX-License-Identifier: GPL-3.0-or-later
"""window/driver.py without a camera and without being administrator: what it would touch, what it would not, and when. On the real Windows it only reads."""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "window"))
import driver as D  # noqa: E402

CAMERA, SERVICE = r"USB\VID_054C&PID_0E72\D00000000001", r"USB\VID_054C&PID_0336\8&1&0&1"


def only_the_camera():
    for name in (CAMERA, SERVICE, CAMERA.lower()):
        assert D.CAMERA.fullmatch(name), name
    for name in (r"USB\VID_054C&PID_0E73\1", r"USB\VID_054C&PID_0E72&MI_00\1", r"USB\VID_054D&PID_0E72\1", r"HID\VID_054C&PID_0336\1", r"USBSTOR\VID_054C&PID_0E72\1", CAMERA + r"\2", r"USB\VID_046D&PID_C53F\1"):
        assert not D.CAMERA.fullmatch(name), name
    print("PASS  only the two USB devices of the camera, by their whole name")


class World:
    """What Windows would have, and for how many turns the window stays open."""

    def __init__(self, turns, busy=0, refuse=0):
        self.now, self.known, self.turns, self.wait, self.refuse, self.did = {}, {}, list(turns), busy, refuse, []

    def step(self, _process, _ms):
        if _ms == 0xffffffff:
            return 0
        if not self.turns:
            return 0
        if (change := self.turns.pop(0)) is not None:
            self.now = {n: self.known.get(n, d) for n, d in change.items()}
            self.known |= self.now
        return 258

    def on(self, name):
        self.did.append("on " + D.short(name)[-4:])
        if self.refuse:
            self.refuse -= 1
            raise OSError("something is using the card")
        self.now[name] = self.known[name] = "winusb"

    def busy(self):
        self.wait -= 1
        self.did.append("wait")
        return self.wait >= 0

    def run(self):
        keep = {n: getattr(D, n) for n in ("devices", "on", "busy", "all_off", "K32", "time")}
        world = self

        class K32:
            OpenProcess = CreateMutexW = staticmethod(lambda *_: 1)
            WaitForSingleObject = staticmethod(world.step)

        class Time:
            monotonic, sleep = staticmethod(lambda: 0.0), staticmethod(lambda _: None)
        D.devices, D.on, D.busy, D.K32, D.time = lambda present=True: list((self.now if present else self.known).items()), self.on, self.busy, K32, Time
        D.all_off = lambda say: self.did.append("off")
        said = []
        try:
            D.serve(1, lambda *w: said.append(" ".join(map(str, w))))
        finally:
            for n, v in keep.items():
                setattr(D, n, v)
        return self.did, said


def when():
    did, _ = World([{}, {CAMERA: "usbstor"}, None, {}, {SERVICE: ""}, None, {}, {CAMERA: "usbstor"}, None]).run()
    assert did == ["on 0E72", "on 0336", "wait", "off"], did
    did, _ = World([{CAMERA: "libusb0", SERVICE: "libusbk"}, None]).run()
    assert did == ["wait", "off"], did                         # the person's own driver stays
    did, said = World([{CAMERA: "usbstor"}, *[None] * 9], refuse=99).run()
    assert did.count("on 0E72") == 3 and sum(s.startswith("not") for s in said) == 3, did
    did, _ = World([{CAMERA: "usbstor"}, *[None] * 5, {}, {CAMERA: "usbstor"}, None], refuse=3).run()
    assert did.count("on 0E72") == 4, did                      # after the cable, it tries again
    did, _ = World([{CAMERA: "usbstor"}], busy=4).run()
    assert did == ["on 0E72", *["wait"] * 5, "off"], did        # a step that is running ends first
    print("PASS  only where Windows has a disk or nothing; three times at most in each connection; and nothing is taken off while a step runs")


def the_real_windows():
    """The list of drivers is made for any USB device of this PC, and nothing is installed."""
    import ctypes as C
    size, text = D.W.ULONG(), C.create_unicode_buffer(1 << 16)
    assert not D.CM.CM_Get_Device_ID_List_SizeW(C.byref(size), "USB", 0x101) and not D.CM.CM_Get_Device_ID_ListW("USB", text, len(text), 0x101)
    names = [n for n in C.wstring_at(C.addressof(text), len(text)).split("\0") if n]
    for n in names:
        with D.Set(n, D.WINUSB) as s:
            d = s.driver("WINUSB")
            assert d.provider == "Microsoft", n
        with D.Set(n) as s:
            assert s.marked() is bool(D.CAMERA.fullmatch(n) and D.service(n) == "winusb"), n
    if not C.windll.shell32.IsUserAnAdmin() and names:
        for f in (D.off, D.on):
            try:
                f(names[0])
            except OSError as e:
                assert "Windows says" in str(e)
            else:
                raise AssertionError("without permission it changed something")
    print(f"PASS  Windows' own WinUSB is found for the {len(names)} USB devices of this PC, and without permission nothing can be changed")


def the_step():
    """While a step holds the camera, the other one knows; and when it ends, however it ends, too."""
    assert not D.busy()
    first = ROOT / "transport/camera_tests/CT1_usb_first_contact"
    p = subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(first)!r}); import ct1_common; ct1_common.hold(); print('x', flush=True); sys.stdin.read()"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert p.stdout.read(1) == b"x" and D.busy()
    finally:
        p.kill()
        p.wait()
    end = time.monotonic() + 10                                # python.exe of a .venv is two processes, and the second one takes a moment to go
    while D.busy() and time.monotonic() < end:
        time.sleep(.05)
    assert not D.busy() and not D.alive(None)
    here = D.K32.OpenProcess(0x100000, False, os.getpid())
    assert D.alive(here)
    print("PASS  a step that runs is seen from outside, and also when it is cut")


if __name__ == "__main__":
    only_the_camera()
    when()
    the_real_windows()
    the_step()
