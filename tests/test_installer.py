# SPDX-License-Identifier: GPL-3.0-or-later
"""The real files of the installer, as they would go to the camera, in the simulated camera of emu.py.

    .venv/Scripts/python.exe -X utf8 tests/test_installer.py

They need the camera's start-up script, which is Sony's and is not here: `permanent.py look` saves the one of your own camera in
reports/installer/startBTCore.sh. Without it this test only says so. tests/test_permanent.py runs without it."""
from __future__ import annotations

import gc
import os
import re
import struct
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch

import emu as E
import host as H
import test_camera as T

sys.path.insert(0, str(H.ROOT / "tools"))
import start_script  # noqa: E402
from test_camera import (BATTERY, BT, DAEMON, EVENTS, OFF_FILE, failing_once, jump_without_code, left, lit, locked_once_before_sony, marks, once, only_the_raw_buffer, ours, strip, with_buttons)  # noqa: E402

FROM_RAM, IN_RAM = ("t300",), "/tmp_wbshd/opengated"           # the installer does not carry the program: it takes it from there
HELPERS = {}


def so(rate, mode):
    """The helper of dist/permanent, filled in here with the script of this PC; the RAM test and the check, of dist/t300."""
    if mode in ("ramtest", "compat"):
        return T.so(rate, mode)
    if not HELPERS:
        import json
        d = H.ROOT / "dist/permanent"
        man = json.loads((d / "manifest.json").read_text(encoding="utf8"))
        for n, h in man["helpers"].items():
            HELPERS[n] = start_script.filled((d / h["file"]).read_bytes(), h["holes"], E.OWN, man["line_digits"].encode())
    return HELPERS[mode]


def hook(rate):
    return start_script.with_line(E.OWN, start_script.digits(ours(rate)))[0]


class Cam(T.Cam):
    program_in_ram = True

    def usb(self, helper, *a, **k):
        if self.program_in_ram and IN_RAM not in self.files and helper == so(self.rate, "install"):
            self.files[IN_RAM] = bytearray(ours(self.rate))    # where the RAM test leaves it. Most runs are not about that: program_from_ram is
        return super().usb(helper, *a, **k)

    def installed(self):
        r = self.usb(so(self.rate, "install"))
        assert "OUTCOME: PERMANENT_INSTALL_DONE" in r and "!!" not in r, r
        self.battery_out()
        self.wait(12)
        return self


class Whole(Cam, T.Whole):
    """The same, for a whole day of use."""


def block_of(rate):
    """Which of the script's two blocks the start line changes, and so the only one that is written: 0 or 1."""
    a, b = E.stock_bt(rate), hook(rate)
    changed = {i // 1024 for i in range(len(a)) if a[i] != b[i]}
    assert len(changed) == 1 and len({i // 512 for i in range(len(a)) if a[i] != b[i]}) == 1, "one sector of one block"
    return changed.pop()


def checks_only_read(rate):
    with Cam(rate) as w:
        for mode, out in (("compat", "COMPAT=YES"), ("status", "OUTCOME: STATUS_CHECK_DONE")):
            r = w.usb(so(rate, mode))
            assert out in r and "!!" not in r, r
        assert w.state() == "factory" and w.flash_log == [] and not w.running()
        w.clean()


def unknown_start_script(rate):
    with Cam(rate) as w:
        w.files[BT][700] ^= 1
        r = w.usb(so(rate, "install"))
        assert "not a known version" in r and w.flash_log == []


def life(rate):
    with Cam(rate) as w:
        origin = {p: bytes(b) for p, b in w.files.items()}
        w.installed()
        assert not w.usr_rw and bytes(w.files[BT]) == hook(rate) and bytes(w.files[DAEMON]) == ours(rate) and w.state() == "factory"
        assert len(w.running()) == 1
        w.bluetooth()                                          # Bluetooth off and on again: no second copy
        w.wait(3)
        assert len(w.running()) == 1
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.mode(E.MOVIE)
        w.wait(300)
        assert w.state() == "open gate" and w.movie_writes == 0
        w.battery_out()                                        # the battery comes out while it is on
        w.wait(15)
        assert w.state() == "factory" and len(w.running()) == 1, "normal again, and still installed"
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.wait(25)
        assert not [p for p in w.files if "og_attempt" in p]
        s = w.usb(so(rate, "status"))
        assert "WITH THE START LINE" in s and "/setting/opengated: present" in s
        # an update over it, then off the camera
        r = w.usb(so(rate, "install"))
        assert "already there" in r and "PERMANENT_INSTALL_DONE" in r, r
        assert w.state() == "factory", "the running copy puts the picture back before it stops"
        w.battery_out()
        w.wait(15)
        r = w.usb(so(rate, "uninstall"))
        assert "OUTCOME: PERMANENT_UNINSTALL_DONE" in r and "!!" not in r, r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == origin and not w.usr_rw, "the flash is as it was"
        w.battery_out()
        w.wait(15)
        assert not w.running() and w.state() == "factory"


def uninstall_while_filming(rate):
    with Cam(rate) as w:
        origin = {p: bytes(b) for p, b in w.files.items()}
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(3)
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "still running" not in r and w.state() == "factory" and not w.running(), r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == origin and w.movie_writes == 0
    with Cam(rate) as w:                                       # and if the mode value did not change with the cable
        origin = {p: bytes(b) for p, b in w.files.items()}
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(3)
        r = w.usb(so(rate, "uninstall"), mode=E.MOVIE)
        assert "PERMANENT_UNINSTALL_DONE" in r and "still running in memory" in r and w.movie_writes == 0, r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == origin
        r = w.usb(so(rate, "install"), mode=E.MOVIE)
        assert "did not stop" in r and "OUTCOME" not in r


def two_crashes(rate):
    with Cam(rate) as w:
        w.installed()
        for _ in range(2):
            w.hold(2)
            w.wait(4)
            assert w.state() == "open gate"
            w.battery_out()
            w.wait(15)
        assert not w.running() and DAEMON not in w.files, "after two crashes it takes itself off"
        assert bytes(w.files[BT]) == hook(rate)
        w.battery_out()
        w.wait(15)
        assert not w.running() and w.state() == "factory", "the start line alone does nothing"
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and bytes(w.files[BT]) == E.stock_bt(rate)


def no_card(rate):
    with Cam(rate) as w:
        w.installed()
        w.card = False
        w.battery_out()
        w.wait(25)
        assert w.running()
        w.hold(2)
        w.wait(3)
        assert w.state() == "factory", "without a card it applies nothing"
        w.card = True
        w.battery_out()
        w.wait(15)
        w.card = False
        for _ in range(2):
            w.battery_out()
            w.wait(25)
        assert not w.running() and DAEMON not in w.files, "two power-ons in a row without a card take it off"


def dies_at_start(rate):
    """A start that takes the camera down before the program has done anything, at every power-on: at the third it goes."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        notes = lambda: sorted(p[9:] for p in w.files if "og_start" in p)
        assert notes() == [], "a good start leaves nothing"
        for k in (["og_start.1"], ["og_start.1", "og_start.2"]):
            w.battery_out()
            w.wait(1)
            assert notes() == k
        w.battery_out()
        w.wait(3)
        assert not w.running() and DAEMON not in w.files and notes() == []
        w.installed()
        w.battery_out()
        w.battery_out()
        w.wait(40)
        assert notes() == [] and w.running()


def dial_at_sq(rate):
    """S&Q is filming too. Its mode value is another one, so what tells is that the output planes are in use."""
    with Cam(rate) as w:
        w.usb(so(rate, "ramtest"))
        w.wait(5)
        w.mode(E.SQ)
        w.wait(6)
        w.key(1)
        w.wait(3)
        w.key(0)
        assert w.shown() == "", "in a mode nobody has seen it does nothing"
        w.wait(3)
        assert w.state() == "factory" and w.movie_writes == 0 and "mode 2 -> 7" in w.text(EVENTS)
        w.mode(E.PHOTO)
        w.wait(5)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.mode(E.SQ)
        w.wait(6)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate" and w.movie_writes == 0
        w.card = False
        w.wait(3)
        assert "card: 1" in w.text(EVENTS) and "card: 0" in w.text(EVENTS)
        w.clean()


def last_check_fails(rate):
    """The start line is in place, and only then the program turns out to be damaged: everything goes back."""
    with Cam(rate) as w:
        origin = {p: bytes(b) for p, b in w.files.items()}

        def spoil(op, path, data):
            if path == BT and op == "write":
                w.files[DAEMON][5000] ^= 1
            return True
        w.on_flash = spoil
        r = w.usb(so(rate, "install"))
        w.on_flash = None
        assert "the last check failed" in r and "factory script is back" in r and "not on /setting any more" in r and "OUTCOME" not in r and not w.usr_rw, r
        assert bytes(w.files[BT]) == origin[BT] and DAEMON not in w.files


def usr_already_writable(rate):
    """Something else left /usr writable. No step of ours opens it, and none writes the script while it is open: it says so."""
    with Cam(rate) as w:
        w.usr_rw = True
        before = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
        for step in ("look", "trialfile", "trialsame", "trialline", "install"):
            r = w.usb(so(rate, step))
            assert "/usr is not read-only" in r and "!! WARNING: /usr stayed writable" in r and "_DONE" not in r and "DANGER" not in r, (step, r)
            assert w.flash_log == [] and w.usr.log == [] and before == {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}, step
        w.usr_rw = False
        r = w.usb(so(rate, "install"))
        assert "PERMANENT_INSTALL_DONE" in r and "!!" not in r, r


def only_its_block(rate):
    """Of all of the flash of /usr, one block of the script is written: in t300 the first, which has nothing of im.elf in its 4 KB (nor in its 8),
    and in the versions before it the second. Not once is /usr made writable."""
    k = block_of(rate)
    assert k == (0 if rate in FROM_RAM else 1) and (E.UsrDisk.BLOCKS[k] // 8 == BESIDE // 8) == bool(k)
    with Cam(rate) as w:
        w.usr.tail[-500:] = bytes(range(250)) * 2              # whatever is after the end of the script stays
        tail = bytes(w.usr.tail)
        for step, n in (("install", 1), ("install", 1), ("uninstall", 2), ("uninstall", 2)):
            r = w.usb(so(rate, step))
            assert "_DONE" in r and "!!" not in r and ("the script's blocks: 365239 and 365240" in r or n == 2), r
            assert w.usr.log == [k] * n and bytes(w.usr.tail) == tail and not w.usr_rw and "usr rw" not in w.flash_log, (step, w.usr.log)
        w.files[BT][10] ^= 1                                   # damaged in the first block too: then both go back
        w.files[BT][1100] ^= 1
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and w.usr.log == [k, k, 1, 0] and bytes(w.files[BT]) == E.stock_bt(rate) and bytes(w.usr.tail) == tail, (r, w.usr.log)
    line, at = hook(rate), 100 if k else 1300                  # a script to install that would also change the other block: not one byte of it is written
    for step in ("trialline", "install"):
        lib = so(rate, step)
        assert lib.count(line) == 1
        with Cam(rate) as w:
            w.files[IN_RAM] = bytearray(ours(rate))
            r = w.usb(lib.replace(line, line[:at] + bytes([line[at] ^ 1]) + line[at + 1:]))
            assert "block too, nothing written" in r and "OUTCOME" not in r and w.usr.log == [] and bytes(w.files[BT]) == E.stock_bt(rate), r


def writes_that_count_short(rate):
    """The kernel takes fewer bytes than it was given, and says so: once, or every time. Never is that called done, never is the script left cut, and
    never are there more than four writes."""
    real, k = E.Process.sys_pwrite, block_of(rate)
    for step in ("trialsame", "trialline", "install"):
        for n in (0, 250, 512, 1000):
            for times in (1, 99):
                full = []

                def short(p, fd, buf, size, at):
                    full.append(len(full) >= times)
                    if full[-1]:
                        return real(p, fd, buf, size, at)
                    p.w.usr.write(at, p.rd(buf, n))
                    return n
                with Cam(rate) as w, patch.object(E.Process, "sys_pwrite", short):
                    r = w.usb(so(rate, step))
                    now, factory = bytes(w.files[BT]), E.stock_bt(rate)
                    assert full and len(full) <= 4 and now in (factory, hook(rate)), (step, n, times, full, r)
                    assert "OUTCOME" not in r or (full[-1] and now == (factory if step == "trialsame" else hook(rate))), (step, n, times, r)
                    assert "OUTCOME" in r or now == factory, (step, n, times, r)
                    if times == 99:
                        assert "OUTCOME" not in r and "!!" in r, (step, n, r)


def not_the_disk_expected(rate):
    """Anything of that partition that is not as in this camera: no step writes there, and the installer writes nothing at all."""
    le = lambda *v: struct.pack(f"<{len(v)}I", *v)
    D, ENTRY = E.UsrDisk, E.UsrDisk.ENTRY
    ways = {"no ext2": {1024 + 56: b"\0\0"}, "blocks of 4 KB": {1024 + 24: le(2)}, "entries of 128 bytes": {1024 + 88: b"\x80\0"}, "not closed clean": {1024 + 58: b"\0\0"},
            "with errors": {1024 + 58: b"\3\0"}, "no groups": {1024 + 40: le(0)}, "few entries": {1024: le(90121)}, "first block": {1024 + 20: le(0)}, "no table": {2048 + 44 * 32 + 8: le(0)},
            "a table outside": {2048 + 44 * 32 + 8: le(679436)}, "a folder": {ENTRY: b"\xed\x41"}, "another size": {ENTRY + 4: le(1476)}, "two names": {ENTRY + 26: b"\2\0"},
            "more room": {ENTRY + 28: le(6)}, "flags": {ENTRY + 32: le(0x10)}, "a third block": {ENTRY + 48: le(365241)}, "the same block twice": {ENTRY + 40: le(365240)},
            "blocks swapped": {ENTRY + 40: le(365240, 365239)}, "a block of the tables": {ENTRY + 40: le(360000)}, "a block outside": {ENTRY + 44: le(679436)},
            "another first block": {D.BLOCKS[0] * 1024 + 7: b"?"}, "another second block": {D.BLOCKS[1] * 1024 + 450: b"?"}}
    for steps, name in [(("install",), n) for n in ways] + [(("look", "trialfile", "trialsame", "trialline", "install"), n) for n in ("not closed clean", "another second block", "the kernel says another", "another disk")]:
        with Cam(rate) as w:
            w.usr.put = ways.get(name, {})
            if name == "the kernel says another":
                w.usr.fibmap = (365239, 365241)
            if name == "another disk":
                w.usr.device = 0xFC0F                          # the same partition before it is deciphered: pnflasha15
            before = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
            for step in steps:
                r = w.usb(so(rate, step))
                assert "the script was not found on the disk as expected" in r and "_DONE" not in r and "DANGER" not in r and "SCRIPT_VERIFIED=YES" in r, (name, step, r)
                assert w.flash_log == [] and w.usr.log == [] and before == {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}, (name, step)
    for name in ("not closed clean", "another disk"):          # installed, and then so: the program goes, and with it all that the start line does
        with Cam(rate) as w:
            w.installed()
            w.usr.put, w.usr.device = ways.get(name, {}), 0xFC0F if name == "another disk" else w.usr.device
            r = w.usb(so(rate, "uninstall"))
            assert "not on /setting any more" in r and "not found on the disk as expected" in r and "OUTCOME" not in r and "DANGER" not in r and bytes(w.files[BT]) == hook(rate), r
            w.usr.put, w.usr.device = {}, 0xFC8F
            assert "PERMANENT_UNINSTALL_DONE" in w.usb(so(rate, "uninstall")) and bytes(w.files[BT]) == E.stock_bt(rate)


def one_step_at_a_time(rate):
    """What goes before installing: look, a small file, the same bytes, the line alone, and back to the factory's."""
    with Cam(rate) as w:
        stock, n, k = E.stock_bt(rate), 0, block_of(rate)
        files = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
        now = lambda: {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
        r = w.usb(so(rate, "look"), raw=True)
        assert b"OUTCOME: LOOK_DONE" in r and b"!!" not in r.split(b"== raw")[0] and b"it can be written): 0\n" in r and w.flash_log == [] and w.usr.log == [] and now() == files
        got = {m[1].decode(): (int(m[2]), r[m.end():m.end() + int(m[3])]) for m in re.finditer(rb"piece (\w+) at (\d+)\n== raw \w+ (\d+)\n", r)}
        assert set(got) == {"script", "entry", "head"} and all(w.usr.read(at, len(b)) == b for at, b in got.values())
        at, b = got["script"]
        assert b[365239 * 1024 - at:][:1475] == stock
        r = w.usb(so(rate, "trialfile"))
        assert "OUTCOME: TRIAL_FILE_DONE" in r and "!!" not in r and now() == files and w.usr.log == [] and w.flash_log == ["create /setting/og_trial", "write /setting/og_trial", "unlink /setting/og_trial"], (r, w.flash_log)
        r = w.usb(so(rate, "trialsame"))
        assert "OUTCOME: TRIAL_SAME_DONE" in r and "!!" not in r and now() == files and w.usr.log == [k], (r, w.usr.log)
        r = w.usb(so(rate, "trialline"))
        assert "OUTCOME: TRIAL_LINE_DONE" in r and "!!" not in r and w.usr.log == [k, k] and bytes(w.files[BT]) == hook(rate) and DAEMON not in w.files, r
        w.battery_out()
        w.wait(12)
        assert not w.running() and "WITH THE START LINE\n" in w.usb(so(rate, "status"))
        for step in ("trialfile", "trialsame", "trialline"):
            n = len(w.flash_log)
            r = w.usb(so(rate, step))
            assert "is not the factory one, nothing written" in r and "_DONE" not in r and w.flash_log[n:] == [], r
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "!!" not in r and now() == files and w.usr.log == [k, k, k], r
        w.installed()
        r = w.usb(so(rate, "trialline"))
        assert "is not the factory one" in r and len(w.running()) == 1, r
        w.usb(so(rate, "uninstall"))
        w.files[DAEMON] = bytearray(b"x")
        r = w.usb(so(rate, "trialline"))
        assert "there is a program on /setting" in r and "_DONE" not in r and bytes(w.files[BT]) == stock, r


def trials_that_fail(rate):
    """The flash does not do as asked in one of those steps: it says so, and the factory script is there at the end."""
    for step, op, path, what in (("trialfile", "create", "/setting/og_trial", None), ("trialfile", "write", "/setting/og_trial", False), ("trialfile", "write", "/setting/og_trial", b""),
                                 ("trialfile", "unlink", "/setting/og_trial", False), ("trialsame", "write", BT, False), ("trialline", "write", BT, False)):
        with Cam(rate) as w:
            w.on_flash = lambda o, p, d: True if (o, p) != (op, path) else bytes([d[0] ^ 1]) + d[1:] if what == b"" else False
            r = w.usb(so(rate, step))
            assert "!! ABORT" in r and "_DONE" not in r and "DANGER" not in r and bytes(w.files[BT]) == E.stock_bt(rate), (step, op, r)
    for step in ("trialsame", "trialline", "install"):         # once what is written is not what is asked, and then it is: mended in the same step
        with Cam(rate) as w:
            hits = []
            w.on_flash = lambda o, p, d: True if (o, p) != ("write", BT) or hits.append(1) or len(hits) > 1 else d[:700] + bytes([d[700] ^ 1]) + d[701:]
            r = w.usb(so(rate, step))
            assert "did not read back as written" in r and "_DONE" in r and w.usr.log == [block_of(rate)] * 2, (step, r)
    for step in ("trialsame", "trialline", "install"):         # the write takes something beside it
        with Cam(rate) as w:
            def beside(o, p, d):
                if (o, p) == ("write", BT):
                    w.usr.put = {365250 * 1024: b"\xff" * 512}
                return True
            w.on_flash = beside
            r = w.usb(so(rate, step))
            assert "DANGER: something else changed on /usr" in r and "Do NOT switch the camera off" in r and "SCRIPT_VERIFIED=YES" not in r and "OUTCOME" not in r, (step, r)

BESIDE = 365242                                                 # the first block of im.elf, the camera's own main program: in the same 4 KB as the script's second block


def beside_cannot_be_read(rate):
    """After the write, what is beside the script gives an error instead of other bytes: that is no success either (found by Gemini Neon, 23-Dec)."""
    for step in ("trialsame", "trialline", "install", "uninstall"):
        for times in (None, 1):                                # for good, and just once: a moment's trouble is no alarm
            with Cam(rate) as w:
                if step == "uninstall":
                    w.installed()
                n = len(w.usr.log)
                w.on_flash = lambda o, p, d: w.usr.bad.update({BESIDE: times}) if (o, p) == ("write", BT) else True
                r = w.usb(so(rate, step))
                if times:
                    assert "OUTCOME" in r and "!!" not in r and len(w.usr.log) == n + 1, (step, r)
                    w.on_flash = None
                else:
                    assert "DANGER: what is beside the script cannot be read. Do NOT switch the camera off" in r, (step, r)
                    assert "SCRIPT_VERIFIED=YES" not in r and "OUTCOME" not in r and len(w.usr.log) == n + 1 and r.count("DANGER") == 1, (step, r, w.usr.log)
                    if step == "uninstall":                    # and once more, with nothing known of what is beside it: not written either
                        r = w.usb(so(rate, step))
                        assert "beside the script cannot be read. Do NOT" in r and "OUTCOME" not in r and len(w.usr.log) == n + 1, r


def few_writes(rate):
    """The block is beside the camera's main program: after a write that goes wrong it looks at that first, and there are never more than a few."""
    for step in ("trialsame", "trialline", "install", "uninstall"):
        for what, most in (("refused", 1), ("spoiled", 4), ("harm", 1), ("not confirmed", 2)):
            with Cam(rate) as w:
                if step == "uninstall":
                    w.installed()
                tries = []

                def flash(o, p, d):
                    if (o, p) != ("write", BT):
                        return True
                    tries.append(1)
                    if what == "harm":
                        w.usr.put = {BESIDE * 1024: b"\xff" * 512}
                    return False if what == "refused" else True if what == "not confirmed" else d[:100] + bytes([d[100] ^ 1]) + d[101:]
                w.on_flash = flash
                w.on_fsync = lambda p: not (what == "not confirmed" and p == E.UsrDisk.NAME)
                r = w.usb(so(rate, step))
                most = min(most, 2) if step == "uninstall" and what == "spoiled" else 1 if step in ("trialsame", "uninstall") and what == "not confirmed" else most
                assert len(tries) == most and "OUTCOME" not in r and "!!" in r and ("the flash refused the write" in r) == (what == "refused"), (step, what, len(tries), r)
                assert what != "harm" or "DANGER: something else changed on /usr" in r and "SCRIPT_VERIFIED=YES" not in r, (step, r)
                assert ("Do NOT switch the camera off" in r) == (what in ("spoiled", "harm") or what == "not confirmed" and step in ("trialline", "install")), (step, what, r)
                assert bytes(w.files[BT]) in (E.stock_bt(rate), hook(rate)) or what in ("spoiled", "harm"), (step, what)
                assert DAEMON not in w.files, (step, what)


def harm_is_not_forgotten(rate):
    """What a step did beside the script is told by every one after it until the battery goes out, and none of them writes there again
    (second review by Gemini Neon, 23-Dec: a second run took what was already harmed for how it had to be)."""
    D = E.UsrDisk
    changed = {b * 1024 + 9: b"\x5a" for b in (365236, 365238, 365241, 365242, 365243, 365263)} | {D.ENTRY + 700: b"\x5a", 1024 + 900: b"\x5a"}
    for step in ("trialsame", "trialline", "install", "uninstall"):
        for at, b in changed.items() if step == "trialsame" else ((BESIDE * 1024 + 9, b"\x5a"),):
            for how in ("changed", "unreadable"):
                with Cam(rate) as w:
                    if step == "uninstall":
                        w.installed()
                    n = len(w.usr.log)

                    def flash(o, p, d):
                        if (o, p) == ("write", BT):
                            w.usr.put, w.usr.bad = ({at: b}, {}) if how == "changed" else ({}, {at // 1024: None})
                        return True
                    w.on_flash = flash
                    r = w.usb(so(rate, step))
                    assert "!! DANGER" in r and "OUTCOME" not in r and len(w.usr.log) == n + 1, (step, at, how, r)
                    for again in ("uninstall", "look", "trialfile", "trialsame", "uninstall"):
                        r = w.usb(so(rate, again))
                        assert "OUTCOME" not in r and len(w.usr.log) == n + 1 and "!!" in r, (step, at, how, again, r)
                        assert again != "uninstall" or bytes(w.files[BT]) != E.stock_bt(rate) or "Do NOT switch the camera off" in r, (step, at, how, r)
    for left in (b"", b"x" * 95, b"x" * 97):                     # and if the note itself is not whole, nothing is written
        with Cam(rate) as w:
            w.files["/tmp_wbshd/og_beside"] = bytearray(left)
            r = w.usb(so(rate, "trialsame"))
            assert "!! ABORT" in r and "OUTCOME" not in r and "DANGER" not in r and w.usr.log == [], r
    for note in ("/tmp_wbshd/og_beside", "/tmp_wbshd/og_line_written"):
        for step in ("trialline", "install"):                  # the notes cannot be left: nothing is written on /usr
            with Cam(rate) as w:
                with Files(lambda k, p: (k, p) == ("open", note)):
                    r = w.usb(so(rate, step))
                assert "!! ABORT" in r and "OUTCOME" not in r and w.usr.log == [] and bytes(w.files[BT]) == E.stock_bt(rate) and DAEMON not in w.files, (note, step, r)
    for step in ("look", "trialfile", "trialsame", "trialline", "install"):          # nothing written yet and it cannot be read: no alarm, and nothing done
        with Cam(rate) as w:
            w.usr.bad = {BESIDE: None}
            r = w.usb(so(rate, step))
            assert "!! ABORT: what is beside the script cannot be read" in r and "DANGER" not in r and "OUTCOME" not in r and w.flash_log == [] and w.usr.log == [], (step, r)


def harm_at_the_second_write(rate):
    """The first write comes back spoiled and the second does harm: there is no third, and no other block is written either."""
    for step in ("trialsame", "trialline", "install", "uninstall"):
        with Cam(rate) as w:
            if step == "uninstall":
                w.installed()
            tries = []

            def flash(o, p, d):
                if (o, p) != ("write", BT):
                    return True
                tries.append(1)
                if len(tries) == 2:
                    w.usr.put = {BESIDE * 1024: b"\xff" * 512}
                return d[:100] + bytes([d[100] ^ 1]) + d[101:]
            w.on_flash = flash
            r = w.usb(so(rate, step))
            assert len(tries) == 2 and "DANGER: something else changed on /usr" in r and "OUTCOME" not in r, (step, len(tries), r)
    with Cam(rate) as w:                                       # both blocks to be mended, and the first write does harm
        w.files[BT][10] ^= 1
        w.files[BT][1100] ^= 1
        w.on_flash = lambda o, p, d: w.usr.put.update({BESIDE * 1024: b"\xff" * 512}) or True if (o, p) == ("write", BT) else True
        r = w.usb(so(rate, "uninstall"))
        assert w.usr.log == [1] and "DANGER: something else changed on /usr" in r and "OUTCOME" not in r, (w.usr.log, r)


def own_block_and_the_last_try(rate):
    """The script's block itself gives an error after a write, with all well beside it: it is written once more. And with three writes
    spoiled, the fourth still brings the factory script back."""
    for step in ("trialsame", "trialline", "install", "uninstall"):
        with Cam(rate) as w:
            if step == "uninstall":
                w.installed()
            tries = []

            def flash(o, p, d):
                if (o, p) == ("write", BT):
                    tries.append(1)
                    w.usr.bad = {E.UsrDisk.BLOCKS[block_of(rate)]: None} if len(tries) == 1 else {}
                return True
            w.on_flash = flash
            r = w.usb(so(rate, step))
            assert len(tries) == 2 and "OUTCOME" in r and "DANGER" not in r, (step, len(tries), r)
    for step in ("trialline", "install"):
        with Cam(rate) as w:
            tries = []
            w.on_flash = lambda o, p, d: True if (o, p) != ("write", BT) or tries.append(1) or len(tries) > 3 else d[:100] + bytes([d[100] ^ 1]) + d[101:]
            r = w.usb(so(rate, step))
            assert len(tries) == 4 and "the factory script is back and checked" in r and "OUTCOME" not in r and bytes(w.files[BT]) == E.stock_bt(rate), (step, len(tries), r)


def line_with_a_program_unseen(rate):
    """The step of the line alone: a program on /setting that cannot be opened is not one that is not there."""
    with Cam(rate) as w:
        w.files[DAEMON] = bytearray(b"x")
        with Files(lambda k, p: (k, p) == ("open", DAEMON)):
            r = w.usb(so(rate, "trialline"))
        assert "!! ABORT: there is a program on /setting" in r and "_DONE" not in r and w.usr.log == [] and bytes(w.files[BT]) == E.stock_bt(rate), r


def card_swap(rate):
    """Another card while open gate is on: the coprocessor starts again by itself, and the boot time does not say so."""
    with Cam(rate) as w:
        w.installed()
        for mode in (E.MOVIE, E.PHOTO):
            w.hold(2)
            w.wait(3)
            w.mode(mode)
            w.wait(10)
            w.card = False
            w.wait(3)
            w.card = True
            w.wait(5)
            assert w.state() == "open gate", "a card change alone takes nothing away"
            w.card = False
            w.wait(3)
            w.mem[H.CP][:] = w.stock[H.CP]
            w.card = True
            n = len(w.leds)
            w.wait(12)
            assert "the coprocessor is at factory again" in w.text(EVENTS) and w.movie_writes == 0
            if mode == E.MOVIE:
                assert w.state() == "mixed" and len(w.leds) > n + 12, "while filming it warns"
                w.mode(E.PHOTO)
                w.wait(6)
            assert w.state() == "factory", mode
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.clean()


def card_file(rate):
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        w.card_files.add("/image_msa/OPENGATE.OFF")
        w.wait(6)
        assert w.state() == "factory"
        w.hold(2)
        w.wait(3)
        assert w.state() == "factory"
        w.clean()


def ram_test_over_installed(rate):
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        r = w.usb(so(rate, "ramtest"))
        assert "RAMTEST_LAUNCHED" in r and w.state() == "factory", r
        w.wait(1)
        assert [p.name for p in w.running()] == ["/tmp_wbshd/og4224/opengated"]          # the RAM test's copy, started from /tmp_wbshd/opengated


def usb_mode(rate):
    """The cable in with open gate on: nothing happens, whatever the button does; asked to stop, it puts back first."""
    with Cam(rate) as w:
        w.installed()
        w.mode(E.USB)
        w.wait(5)
        w.hold(3)
        w.wait(12)
        assert w.state() == "factory" and w.usb_writes == 0, "the button does nothing there"
        w.mode(E.PHOTO)
        w.wait(5)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.mode(E.USB)
        w.wait(30)
        w.hold(3)
        w.wait(12)
        assert w.state() == "open gate" and w.usb_writes == 0
        s = w.usb(so(rate, "status"))
        assert "open_gate=1" in s and w.state() == "open gate"
        w.mode(E.PHOTO)
        w.wait(5)
        w.clean()


def modes_of_starting(rate):
    """Not one write to any memory, nor to the flash, in mode 0, 1 or one nobody has seen."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        for m in (E.OFF, E.STARTING, E.SQ):
            n = len(w.flash_modes)
            w.mode(m)
            w.hold(3)
            w.wait(40)
            assert w.off_writes == 0 and w.state() == "open gate" and len(w.flash_modes) == n, m
        w.battery_out()                                        # the start itself, with the camera slow to be up
        w.mode(E.OFF)
        w.wait(60)
        assert "og_start.1" in " ".join(w.files), "that start has not proved itself yet"
        w.mode(E.PHOTO)
        w.wait(22)
        assert "og_start.1" not in " ".join(w.files)


def switch_tells_at_once(rate):
    """Off and on with the dial in movie: the lamp blinks within two seconds, and also if it goes to movie just after."""
    with Cam(rate) as w:
        w.installed()
        for first in (None, .5, 2.0):
            w.hold(2)
            w.wait(3)
            assert w.state() == "open gate"
            w.mode(E.MOVIE)
            w.wait(8)
            w.power_switch(E.MOVIE if first is None else E.PHOTO, 2, 2)
            if first:
                w.wait(first)
                w.mode(E.MOVIE)
            n, t = len(w.leds), w.now
            w.wait_for(lambda: len(w.leds) > n, 2)
            assert w.movie_writes == 0 and w.off_writes == 0
            w.mode(E.PHOTO)
            w.wait(8)
            assert w.state() == "factory"
        w.clean()


def switch_while_it_tells(rate):
    """The switch goes off while the text is on the screen: the text goes, and the loss is noticed."""
    with Cam(rate) as w:
        w.installed()
        for quick in (False, True):
            w.key(1)
            w.wait_for(lambda: w.shown() == ("OPEN GATE 4224" if rate in H.ASIDE else "OPEN GATE 4224X2816"), 5)
            w.key(0)
            if quick:                                          # so quick that the mode value is never seen at 0
                w.mem[H.CP][:] = w.stock[H.CP]
                w.mode(E.PHOTO)
            else:
                w.mode(E.OFF)
                w.wait(.2)
                assert w.shown() == "", "nothing is drawn while the camera is closing"
                w.power_switch(E.PHOTO, 1, 2)
            w.wait(12)
            assert w.state() == "factory", quick
        w.clean()


def bluetooth_while_filming(rate):
    """Bluetooth starts again with the camera filming: the second copy goes without writing to the flash."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        trace = w.text("/setting/opengated_boot.txt")
        assert "armed" in trace
        w.mode(E.MOVIE)
        w.wait(5)
        n = len(w.flash_log)
        for _ in range(3):
            w.bluetooth()
            w.wait(40)
        assert len(w.running()) == 1 and w.flash_log[n:] == [] and w.text("/setting/opengated_boot.txt") == trace


def no_ram_disk(rate):
    """The RAM disk takes no files, so nobody can tell whether another copy runs: none goes on, and the third start in a row removes."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        w.ram_ok = False
        for left in (1, 2, 0):
            w.battery_out()
            w.wait(70)
            assert not w.running() and len([p for p in w.files if "og_start" in p]) == left, left
        assert DAEMON not in w.files


def brakes_come_first(rate):
    """Two crash notes: the program goes in the first second of the next start, without looking for the camera application first."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        for k in (1, 2):
            w.files[f"/setting/og_attempt.{k}"] = bytearray()
        w.battery_out()
        w.wait(1)
        assert DAEMON not in w.files and not w.running() and not [p for p in w.files if "og_" in p], list(w.files)


def application_never_comes(rate):
    """The camera application does not come up: that start does not count as a good one, and the third in a row removes."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        w.im_up = False
        for left in (1, 2, 0):
            w.battery_out()
            w.wait(200)
            assert not w.running() and len([p for p in w.files if "og_start" in p]) == left, left
        assert DAEMON not in w.files


def usb_right_after_power_on(rate):
    """A USB step in the first seconds stops the program: that is no failed start."""
    with Cam(rate) as w:
        w.installed()
        for _ in range(4):
            w.battery_out()
            w.wait(2)
            r = w.usb(so(rate, "ramtest"))
            assert "RAMTEST_LAUNCHED" in r and not [p for p in w.files if "og_start" in p], r
        assert DAEMON in w.files


def no_busybox(rate):
    """Without Sony's killall the program is still found by its own number, also by an update and by the uninstaller."""
    with Cam(rate) as w:
        w.busybox = False
        w.installed()
        w.hold(2)
        w.wait(3)
        r = w.usb(so(rate, "install"))
        assert "PERMANENT_INSTALL_DONE" in r and w.state() == "factory" and not w.running(), r
        for _ in range(2):
            r = w.usb(so(rate, "ramtest"))                     # twice in the same power-on: the second replaces the first
            assert "RAMTEST_LAUNCHED" in r and len(w.running()) == 1, r
            w.wait(5)
        assert "/bin/busybox: not there" in w.usb(so(rate, "status"))
        for mode, reading, writing, stat in ((0o200, -13, 0, 0), (0o644, 0, 0, 0), (None, -2, -2, -2)):
            w.drop_mode, n = mode, len(w.flash_log)
            s = w.usb(so(rate, "status"))
            assert f"drop_caches for reading: {reading}\ndrop_caches for writing: {writing}\ndrop_caches stat: {stat}\n" in s, s
            assert (f"permission bits: {mode}\n" in s) if mode else ("permission bits" not in s)
            assert "straight from the flash, bytes: 1475\nthe same as the normal read: 1\n" in s and len(w.flash_log) == n, s
        w.drop_mode = 0o200
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "still running" not in r and not w.running(), r


def failed_update_keeps_the_old(rate):
    """Installing again, and stopping before the new program takes its place, leaves the installed one as it was."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        for what in ("no write", "reads back wrong", "no rename"):
            def fault(op, path, data):
                if what == "no rename":
                    return op != "rename"
                if path == DAEMON + ".tmp" and op == "write":
                    return False if what == "no write" else bytes([data[0] ^ 1]) + data[1:]
                return True
            w.on_flash = fault
            r = w.usb(so(rate, "install"))
            w.on_flash = None
            assert "ABORT" in r and "as it was" in r and bytes(w.files[DAEMON]) == ours(rate) and bytes(w.files[BT]) == hook(rate), r
            assert DAEMON + ".tmp" not in w.files
        w.battery_out()
        w.wait(15)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"


def self_check_that_hangs(rate):
    """The new program never answers its self-check: the installer stops by itself within the time the PC waits for it."""
    with Cam(rate) as w:
        t, real = w.now, E.Process.c_system

        def hang(self, cmd):
            return 0 if "--self-check" in self.s(cmd) else real(self, cmd)
        E.Process.c_system = hang
        try:
            r = w.usb(so(rate, "install"))
        finally:
            E.Process.c_system = real
        assert "ABORT: the self-check did not pass" in r and "nothing stays" in r and DAEMON not in w.files and w.now - t < 50e6, r


def flash_does_not_confirm(rate):
    """The script is written but the flash does not confirm it: that is no success, and the factory script goes back."""
    with Cam(rate) as w:
        n = {"k": 0}

        def sync(path):
            n["k"] += path == E.UsrDisk.NAME
            return not (path == E.UsrDisk.NAME and n["k"] <= 3)
        w.on_fsync = sync
        r = w.usb(so(rate, "install"))
        assert "factory script is back" in r and "OUTCOME" not in r and bytes(w.files[BT]) == E.stock_bt(rate) and DAEMON not in w.files and not w.usr_rw, r


def program_cannot_be_removed(rate):
    """The uninstaller says so if the program stays, puts the factory script back all the same, and does not claim to be done."""
    with Cam(rate) as w:
        w.installed()
        w.on_flash = lambda op, path, data: not (op == "unlink" and path == DAEMON)
        r = w.usb(so(rate, "uninstall"))
        w.on_flash = None
        assert "!! the program could not be removed" in r and "OUTCOME" not in r and bytes(w.files[BT]) == E.stock_bt(rate), r
        assert "PERMANENT_UNINSTALL_DONE" in w.usb(so(rate, "uninstall")) and DAEMON not in w.files
        w.files[BT][700] ^= 1
        r = w.usb(so(rate, "uninstall"))
        assert "neither factory nor with the start line" in r and "OUTCOME" in r and bytes(w.files[BT]) == E.stock_bt(rate), r


def cannot_put_back(rate):
    """In photo mode, with something left that does not go: it tries by itself, and tells the owner what to do."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(4)
        w.power_switch(E.MOVIE, 2, 2)
        w.mem[H.CP][0x8C1BB8 - 64:0x8C1BB8 + 64] = bytes(128)  # something else now stands in one of the places
        w.mode(E.PHOTO)
        n = len(w.leds)
        w.wait_for(lambda: w.shown() == BATTERY[rate in H.ASIDE], 15)
        w.wait(20)
        assert len(w.leds) > n + 24
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "take the battery out" in r


class Files:
    """Opening or reading a file fails: how(what, path) is asked every time."""

    def __init__(self, how):
        self.how = how

    def __enter__(self):
        self.real = real_open, real_read, real_write = E.Process._open, E.Process.c_read, E.Process.c_write
        how = self.how

        def _open(p, path, flags):
            if how("open", path):
                raise E.Err(E.EIO)
            return real_open(p, path, flags)

        def c_read(p, fd, buf, n):
            if how("read", p.fds.get(fd, {}).get("path")):
                raise E.Err(E.EIO)
            return real_read(p, fd, buf, n)

        def c_write(p, fd, buf, n):
            if how("write", p.fds.get(fd, {}).get("path")):
                raise E.Err(E.EIO)
            return real_write(p, fd, buf, n)
        E.Process._open, E.Process.c_read, E.Process.c_write = _open, c_read, c_write

    def __exit__(self, *_):
        E.Process._open, E.Process.c_read, E.Process.c_write = self.real


def stop_and_blind(rate):
    """Uninstalled just after the power switch, and a read of the mode value fails as it is asked to stop: it clears first all the same."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(6)
        w.power_switch(E.PHOTO, 2, 2)
        w.wait(1)
        w.mode(E.USB)
        w.wait(5)
        assert w.state() == "mixed"
        failing_once(w, E.SYSMODE)
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "still running" not in r and not w.running() and w.state() == "factory", (w.state(), r)


def blind_during_the_switch(rate):
    """The mode value cannot be read while the switch goes off and on: it looks as soon as it can be read again."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(6)
        real = w.im_read

        def blind(a, n):
            if a == E.SYSMODE:
                raise E.Err(E.EIO)
            return real(a, n)
        w.im_read = blind
        w.power_switch(E.MOVIE, 2, 2)
        w.im_read = real
        n = len(w.leds)
        w.wait(12)
        assert w.state() == "mixed" and len(w.leds) > n + 12 and w.movie_writes == 0, len(w.leds) - n
        w.mode(E.PHOTO)
        w.wait(8)
        assert w.state() == "factory"


def out_of_sight(rate):
    """The coprocessor stops answering around the time the crash notes would go: they stay until it has been well again."""
    for before in (14.5, 14.9, 15.3, 16.5):
        with Cam(rate) as w:
            w.installed()
            w.files["/setting/og_attempt.1"] = bytearray()
            w.wait(1)
            w.key(1)
            w.wait_for(lambda: "OPEN GATE (button)" in w.text(EVENTS))
            w.key(0)
            w.wait(before)
            w.mode(E.MOVIE)
            w.on_dma = lambda *_: False
            w.wait_for(lambda: "cannot be read" in w.text(EVENTS), 20)
            assert {"/setting/og_attempt.1", "/setting/og_attempt.2"} <= set(w.files), before
            w.on_dma = None
            w.mode(E.PHOTO)
            w.wait(45)
            assert w.state() == "factory" and not [p for p in w.files if "og_attempt" in p], before


def card_just_in(rate):
    """A card with OPENGATE.OFF goes in right after the program looked for that file, and the button is pressed at once."""
    with Cam(rate) as w:
        w.installed()
        for k in range(8):                                     # wherever that falls in its two seconds
            w.card, w.card_files = False, set()
            w.wait(3 + k * .25)
            w.card, w.card_files = True, {"/image_msa/OPENGATE.OFF"}
            w.hold(2)
            w.wait(1)
            assert w.state() == "factory" and "OPEN GATE (button)" not in w.text(EVENTS), k


def cannot_remove_itself(rate):
    """The program decides to go and cannot: every later start tries again, with a card or without, and does nothing else."""
    for why in ("no card", "crashes"):
        with Cam(rate) as w:
            w.installed()
            w.wait(25)
            if why == "no card":
                w.card = False
                w.battery_out()
                w.wait(40)
            else:
                for k in (1, 2):
                    w.files[f"/setting/og_attempt.{k}"] = bytearray()
            w.on_flash = lambda op, path, _: not (op == "unlink" and path == DAEMON)
            for card in (w.card, True):
                w.card = card
                w.battery_out()
                w.wait(40)
                w.hold(2)
                w.wait(3)
                assert w.state() == "factory" and DAEMON in w.files and not w.running(), (why, card)
            w.on_flash = None
            w.battery_out()
            w.wait(3)
            assert DAEMON not in w.files and not [p for p in w.files if "og_" in p], (why, list(w.files))


def damage_and_no_battery(rate):
    """The start-up script stays damaged: no text may send the owner to take the battery out."""
    with Cam(rate) as w:
        def fault(op, path, data):
            return bytes([data[0] ^ 1]) + data[1:] if path == BT and op == "write" else True
        w.on_flash = fault
        for step in ("install", "install", "uninstall"):
            r = w.usb(so(rate, step))
            assert "DANGER" in r and "Do NOT switch" in r and "take the battery out" not in r and "OUTCOME" not in r, (step, r)
        w.on_flash = None
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and bytes(w.files[BT]) == E.stock_bt(rate) and not w.usr_rw, r


def one_bad_read(rate):
    """One read that fails is no reason to write the start-up script again, nor to take an installed program away."""
    with Cam(rate) as w:
        for what in ("open", "read"):
            n = len(w.flash_log)
            with Files(once(what, BT)):
                r = w.usb(so(rate, "uninstall"))
            assert "already factory" in r and "PERMANENT_UNINSTALL_DONE" in r and w.flash_log[n:] == [], (r, w.flash_log[n:])
        w.installed()
        for path in (DAEMON, DAEMON + ".tmp", BT):
            n = len(w.flash_log)
            with Files(once("read", path)):
                r = w.usb(so(rate, "install"))
            assert ("PERMANENT_INSTALL_DONE" in r or path == BT and "nothing written" in r) and bytes(w.files[DAEMON]) == ours(rate), r
            assert not [x for x in w.flash_log[n:] if "/usr" in x or "usr rw" in x], w.flash_log[n:]


def marks_that_stay(rate):
    """Marks of earlier starts that cannot be removed would make the new program remove itself: the installer does it, and says so."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        for name in ("og_attempt", "og_start"):
            for k in (1, 2):
                w.files[f"/setting/{name}.{k}"] = bytearray()
            w.on_flash = lambda op, path, _: not (op == "unlink" and path == f"/setting/{name}.2")
            r = w.usb(so(rate, "install"))
            assert "ABORT: the marks" in r and "OUTCOME" not in r and DAEMON not in w.files, r
            assert {f"/setting/{name}.{k}" for k in (1, 2)} <= set(w.files)
            w.on_flash = None
            assert "PERMANENT_INSTALL_DONE" in w.usb(so(rate, "install"))
        w.battery_out()
        w.wait(12)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"


def gone_or_not(rate):
    """The program can be neither removed nor opened: that is not the same as gone."""
    with Cam(rate) as w:
        w.installed()
        w.on_flash = lambda op, path, _: not (op == "unlink" and path == DAEMON)
        with Files(lambda what, path: path == DAEMON):
            r = w.usb(so(rate, "uninstall"))
        w.on_flash = None
        assert "!! the program could not be removed" in r and "OUTCOME" not in r and bytes(w.files[BT]) == E.stock_bt(rate), r


def two_names_on_one(rate):
    """Power was lost at the change of names and both stayed on the same contents: taking one away would empty the other. Both names go
    before any of their room does, and if the kernel then closes /setting it is said; the next run finds nothing in its way."""
    tmp = DAEMON + ".tmp"
    with Cam(rate) as w:
        w.installed()
        for closes in (True, False):
            for mode, after in (("install", "PERMANENT_INSTALL_DONE"), ("uninstall", "PERMANENT_UNINSTALL_DONE")):
                w.files[DAEMON], w.files[tmp] = bytearray(ours(rate)), bytearray(ours(rate))
                w.files[BT][:] = hook(rate)
                w.flash_log.clear()

                def kernel(op, path, _):
                    w.setting_ro = w.setting_ro or (closes and op == "unlink" and path == tmp)
                    return True
                w.on_flash = kernel
                r = w.usb(so(rate, mode))
                w.on_flash = None
                i = w.flash_log.index(f"unlink {DAEMON}")
                assert w.flash_log[i + 1] == f"unlink {tmp}" and "both are gone" in r and tmp not in w.files, r
                assert bytes(w.files[BT]) in (hook(rate), E.stock_bt(rate)) and not w.usr_rw, r
                if closes:
                    assert DAEMON not in w.files and "OUTCOME" not in r and "/setting became read-only: take the battery out" in r, r
                    w.setting_ro = False                        # the battery
                    r = w.usb(so(rate, mode))
                assert after in r and "read-only: take" not in r and (DAEMON in w.files) == (mode == "install"), r
        w.files[DAEMON], w.files[tmp] = bytearray(ours(rate)), bytearray(ours(rate)[:-1])      # two files of their own: as always
        w.files[BT][:] = hook(rate)
        r = w.usb(so(rate, "install"))
        assert "both are gone" not in r and "PERMANENT_INSTALL_DONE" in r and tmp not in w.files, r


def little_room(rate):
    """At 200 KB free the camera repairs /setting by itself, even in use: with less than 1 MB, or if it is not known, nothing is written and what runs goes on."""
    with Cam(rate) as w:
        for installed in (False, True):
            w.setting_free = 377
            if installed:
                w.installed()
            for free, ok in ((None, False), (0, False), (63, False), (64, True)):
                before = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
                w.flash_log.clear()
                w.setting_free = free
                r = w.usb(so(rate, "install"))
                assert ("PERMANENT_INSTALL_DONE" in r) == ok and ("less than 1 MB free on /setting, nothing written" in r) != ok, r
                if not ok:
                    assert w.flash_log == [] and before == {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}, w.flash_log
            w.setting_free = 0                                  # and there is always a way out
            assert "PERMANENT_UNINSTALL_DONE" in w.usb(so(rate, "uninstall"))


def no_report_no_work(rate):
    """The report cannot be written: nobody would know what happened, so nothing does."""
    with Cam(rate) as w:
        files = {p: bytes(b) for p, b in w.files.items()}
        with Files(lambda what, path: what == "write" and path == "/tmp_wbshd/readcheck_result.txt"):
            assert w.usb(so(rate, "install")) == ""
        assert w.flash_log == [] and {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == files

REPORT = "/tmp_wbshd/readcheck_result.txt"


def nth(op, path, numbers):
    """These openings (or reads, or writes) of this file fail, counted from 1."""
    hits = []

    def fault(k, p):
        if (k, p) == (op, path):
            hits.append(1)
            return len(hits) in numbers
        return False
    return Files(fault)


def short_script_write(rate):
    """Only the first bytes of the start-up script are written; every later write of it fails. The two scripts differ in one of the
    three sectors only, so a cut that leaves a bad script has to fall inside it."""
    real, calls = E.UsrDisk.write, []
    a, b, k = E.stock_bt(rate), hook(rate), block_of(rate)
    size = 1200 if k else 250
    assert not {a[:size] + b[size:], b[:size] + a[size:]} & {a, b}, "a cut here damages nothing"

    def short(d, at, data):
        calls.append(at)
        if len(calls) > 1:
            raise E.Err(E.EIO)
        return real(d, at, data[:size - 1024 * k])
    return patch.object(E.UsrDisk, "write", short)


def mode_unreadable(w, period=1):
    """The mode value cannot be read: never, or once in so many. Gives back the function to put in its place again."""
    real, hits = w.im_read, []

    def read(a, n):
        if a == E.SYSMODE:
            hits.append(1)
            if len(hits) % period == 0:
                raise E.Err(E.EIO)
        return real(a, n)
    w.im_read = read
    return real


def advice_with_a_bad_script(rate):
    """A copy that does not stop, and the script left damaged by the run before: no word about taking the battery out."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(30)
        real = mode_unreadable(w)
        w.wait(.7)
        with short_script_write(rate):
            r = w.usb(so(rate, "uninstall"))
        assert "DANGER" in r and "take the battery out" not in r and "OUTCOME" not in r, r
        w.on_flash = lambda op, path, _: (op, path) != ("write", BT)
        r = w.usb(so(rate, "uninstall"))
        assert "DANGER" in r and "Do NOT switch" in r and "take the battery out" not in r and "OUTCOME" not in r, r
        w.im_read, w.on_flash = real, None
        assert "PERMANENT_UNINSTALL_DONE" in w.usb(so(rate, "uninstall")) and bytes(w.files[BT]) == E.stock_bt(rate)


def report_lost(rate):
    """The report breaks off before anything permanent: then nothing permanent is done. One write of it that fails is repeated."""
    for k in (8, 9, 12, 20, 21, 22, 23):
        with Cam(rate) as w, nth("write", REPORT, range(k, 10 ** 6)), short_script_write(rate):
            r = w.usb(so(rate, "install"))
            assert "== done" not in r and bytes(w.files[BT]) == E.stock_bt(rate) and DAEMON not in w.files and not w.usr_rw, (k, r)
            assert k > 20 or BT + ".stock" not in {p.replace("/setting", "/usr/bin") for p in w.files}, "cut during the self-check"
    for k in (8, 9, 12, 20):
        with Cam(rate) as w:
            w.installed()
            w.wait(25)
            w.files[DAEMON][-1] ^= 1                           # another program
            before = bytes(w.files[DAEMON])
            w.files["/setting/og_attempt.1"] = bytearray()
            w.leds.clear()
            with nth("write", REPORT, range(k, 10 ** 6)):
                w.usb(so(rate, "install"))
            assert bytes(w.files[DAEMON]) == before and marks(w) == ["og_attempt.1"] and not lit(w), ("an update", k)
    with Cam(rate) as w, nth("write", REPORT, [8]):
        r = w.usb(so(rate, "install"))
        assert "PERMANENT_INSTALL_DONE" in r and "== done" in r, r
    with Cam(rate) as w:
        w.installed()
        with nth("write", REPORT, range(8, 10 ** 6)), short_script_write(rate):
            w.usb(so(rate, "uninstall"))
        assert bytes(w.files[BT]) == hook(rate) and DAEMON not in w.files, "the start line alone does nothing"
    for k in range(5, 17):
        with Cam(rate) as w:
            w.installed()
            with nth("write", REPORT, range(k, 10 ** 6)), short_script_write(rate):
                r = w.usb(so(rate, "uninstall"))
            assert "== done" not in r and (bytes(w.files[BT]) == hook(rate) or k > 13) and (DAEMON not in w.files or k < 8) and not w.usr_rw, (k, r)
    with Cam(rate) as w:
        w.installed()
        with nth("write", REPORT, range(8, 10 ** 6)):
            w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in w.usb(so(rate, "uninstall"))


def started_again_while_undoing(rate):
    """A put back fails, and the coprocessor starts again while it is undone: the hot pixel jump never stays without its code."""
    for later in (1, 2, 5, 40, 400, 1200):
        with Cam(rate) as w:
            w.installed()
            w.hold(2)
            w.wait(7)
            w.leds.clear()
            at = []

            def dma(i, way, a):
                if not at and way and a == 0x2580140:
                    at.append(i)
                if at and i == at[0] + 1 + later:
                    w.card = False
                    w.mem[H.CP][:] = w.stock[H.CP]
                return not (at and i == at[0] + 1)
            w.on_dma = dma
            w.card_files.add(OFF_FILE)
            w.wait_for(lambda: "FACTORY (automatic)" in w.text(EVENTS), 8)
            w.mode(E.MOVIE)
            assert not jump_without_code(w), later
            w.wait(1)
            w.card_files.clear()
            w.card = True
            w.wait(16)
            assert not jump_without_code(w) and (w.state() == "open gate" or w.leds), (later, w.state())
            w.mode(E.PHOTO)
            w.wait(12)
            assert w.state() in ("open gate", "factory"), (later, w.state())


def short_visit(rate):
    """Two seconds of movie mode, at any moment of the clearing after the power switch: if something was left then, it says so."""
    late, step = 0, .05 if rate in H.ALL else .25             # t300 reads by pages, so its clearing is over sooner: the twelve moments go closer together
    for k in range(12):
        with Cam(rate) as w:
            w.installed()
            w.hold(2)
            w.wait(7)
            w.power_switch(E.PHOTO, 2, 2)
            p, = w.running()
            w.on_dma = lambda *_: w.sleep(w.copier, 1360)
            w.wait(3 + k * step)
            n = len(w.leds)
            w.mode(E.MOVIE)
            w.wait(2)
            was = w.state()
            w.mode(E.PHOTO)
            w.wait(16)
            assert w.state() == "factory" and (was != "mixed" or len(w.leds) > n), (k, was)
            late += was == "mixed"
    assert late > 4, late


def mode_fails_now_and_then(rate):
    """One failed read of the mode value every couple of seconds does not put off the look at the coprocessor for ever."""
    for period in (24, 12):
        with Cam(rate) as w:
            w.installed()
            w.hold(2)
            w.wait(3)
            w.mode(E.MOVIE)
            w.wait(6)
            w.leds.clear()
            real = mode_unreadable(w)
            w.power_switch(E.MOVIE, 2, 2)
            w.im_read = real
            mode_unreadable(w, period)
            w.wait(20)
            assert w.state() == "mixed" and w.leds, period


def card_that_does_not_answer(rate):
    """OPENGATE.OFF was seen, and then the card gives an error when the button is pressed: it still counts. Without the file it does not."""
    with Cam(rate) as w:
        w.installed()
        w.card_files.add(OFF_FILE)
        w.wait(4)
        with Files(lambda op, path: op == "open" and path == OFF_FILE):
            w.hold(2)
            w.wait(5)
        assert w.state() == "factory" and "OPEN GATE (button)" not in w.text(EVENTS)
        w.card_files.clear()
        w.wait(3)
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"


def waiting_is_no_crash(rate):
    """OPENGATE.OFF while the planes for filming stay in use: it cannot write, it says so, and a battery change after that is no crash."""
    with Cam(rate) as w:
        w.installed()
        for _ in range(3):
            w.wait(25)
            w.hold(2)
            w.wait(30)
            assert marks(w) == []
            w.mem[H.CP][H.PARENT_FILM + 2] = 1
            w.card_files.add(OFF_FILE)
            w.wait_for(lambda: w.shown() == BATTERY[rate in H.ASIDE], 20)
            w.wait(60)
            assert w.state() == "open gate" and marks(w) == [], marks(w)
            w.card_files.clear()
            w.battery_out()
            w.wait(12)
            assert DAEMON in w.files and w.running()


def blind_until_it_sees(rate):
    """The coprocessor does not answer, and the card or the mode dial changes meanwhile: the crash notes stay until it has been seen well."""
    for what in ("card", "dial", "mode value"):
        with Cam(rate) as w:
            w.installed()
            w.files["/setting/og_attempt.1"] = bytearray()
            w.key(1)
            w.wait_for(lambda: "OPEN GATE (button)" in w.text(EVENTS))
            w.key(0)
            w.wait(16.5)
            w.mode(E.MOVIE)
            failed = []
            w.on_dma = lambda *_: failed.append(1) or False
            w.wait_for(lambda: len(failed) >= 25, 10)
            if what == "card":
                w.card = False
            elif what == "dial":
                w.mode(E.PHOTO)
            else:
                failing_once(w, E.SYSMODE)
            w.wait_for(lambda: "cannot be read" in w.text(EVENTS), 20)
            assert marks(w) == ["og_attempt.1", "og_attempt.2"], (what, marks(w))


def removes_itself_a_little_later(rate):
    """The program has to go, and the flash refuses for a moment: it tries again by itself, and not only at the next start."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        w.card = False
        w.battery_out()
        w.wait(40)
        w.on_flash = lambda op, path, _: (op, path) not in (("unlink", DAEMON), ("create", "/setting/og_attempt.3"))
        w.battery_out()
        w.wait(15)
        assert DAEMON in w.files
        w.on_flash = None
        w.wait(10)
        assert DAEMON not in w.files and not w.running() and marks(w) == []


def two_bad_reads(rate):
    """The script is written only if a reading of it was not the factory's: failed readings alone never lead to that."""
    for k in range(1, 5):
        with Cam(rate) as w, nth("open", BT, range(1, k + 1)):
            r = w.usb(so(rate, "uninstall"))
            assert w.flash_log == [] and bytes(w.files[BT]) == E.stock_bt(rate) and "DANGER" not in r, (k, r, w.flash_log)
            assert "PERMANENT_UNINSTALL_DONE" in r or "not touched" in r, (k, r)


def old_program_unreadable(rate):
    """An installed program that cannot be read at first is not taken away by an update that fails."""
    for k in range(1, 6):
        with Cam(rate) as w:
            w.installed()
            w.on_flash = lambda op, path, _: (op, path) != ("create", DAEMON + ".tmp")
            with nth("open", DAEMON, range(1, k + 1)):
                r = w.usb(so(rate, "install"))
            assert "ABORT" in r and bytes(w.files[DAEMON]) == ours(rate) and bytes(w.files[BT]) == hook(rate) and "nothing stays" not in r, (k, r)


def nothing_after_the_uninstaller(rate):
    """A copy that stops only after the uninstaller is done leaves no file behind."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(30)
        w.mode(E.USB)
        w.wait(5)
        real = mode_unreadable(w)
        r = w.usb(so(rate, "uninstall"))
        assert "still running" in r and "PERMANENT_UNINSTALL_DONE" in r and marks(w) == [], r
        w.im_read = real
        w.wait(12)
        assert not w.running() and w.state() == "factory" and marks(w) == [], marks(w)


def no_false_alarm(rate):
    """What cannot be read is not called damaged: no DANGER with a good script, and no advice to uninstall a good program."""
    for k in ([3, 4], [5, 6], [1, 2]):
        with Cam(rate) as w:
            w.installed()
            with nth("read", "/proc/mounts", range(1, 10 ** 6)), nth("open", BT, k):
                r = w.usb(so(rate, "install"))
            assert "DANGER" not in r and "stayed writable" not in r and not w.usr_rw, (k, r)
            assert ("PERMANENT_INSTALL_DONE" in r or "ABORT" in r) and bytes(w.files[BT]) == hook(rate), (k, r)


def marks_until_the_last_moment(rate):
    """The marks of a program that has to go are not taken away by an installation that fails before its own program is in place."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        for k in (1, 2, 3):
            w.files[f"/setting/og_attempt.{k}"] = bytearray()
        w.on_flash = lambda op, path, _: (op, path) != ("create", DAEMON + ".tmp")
        assert "ABORT" in w.usb(so(rate, "install")) and len(marks(w)) == 3, marks(w)
        w.on_flash = lambda op, path, _: op != "rename"
        assert "ABORT" in w.usb(so(rate, "install")) and len(marks(w)) == 3 and DAEMON in w.files, marks(w)
        w.on_flash = None
        w.battery_out()
        w.wait(5)
        assert DAEMON not in w.files and marks(w) == []
    for stays in ("og_attempt.1", "og_attempt.2", "og_start.1"):
        for program_too in (False, True):
            with Cam(rate) as w:
                w.installed()
                w.wait(25)
                for k in (1, 2, 3):
                    w.files[f"/setting/og_attempt.{k}"] = bytearray()
                for k in (1, 2):
                    w.files[f"/setting/og_start.{k}"] = bytearray()
                w.on_flash = lambda op, path, _: op != "unlink" or path != "/setting/" + stays and not (program_too and path == DAEMON)
                assert "ABORT" in w.usb(so(rate, "install")) and (DAEMON in w.files) == program_too
                w.on_flash = None
                w.battery_out()
                w.wait(40)
                w.hold(2)
                w.wait(13)
                assert w.state() == "factory" or program_too and stays.endswith(".1"), "that one alone is one crash or one bad start, and no more"
                w.clean()


def note_in_photo_only(rate):
    """The dial moves, or the power switch, right at the end of the looking: no crash note goes to the flash, and none if nothing is written."""
    first = struct.unpack_from("<I", H.image(rate)[0][H.CP], 0x019cf000 + 0x444)[0]
    last = (first + 0x580 * 0x50 - 1) & ~63
    first &= ~63

    def at_look(w, number, line, what):
        n = [0]

        def dma(_i, way, a):
            if not way and a <= line < a + w.dma_size:         # t300 reads up to a page at a time
                n[0] += 1
                if n[0] == number:
                    what()
        w.on_dma = dma
    for to in (E.MOVIE, E.OFF):
        for applied in (False, True):
            with Cam(rate) as w:
                w.installed()
                w.wait(25)
                if applied:
                    w.hold(2)
                    w.wait(30)
                w.flash_modes.clear()
                at_look(w, 1 if applied else 2, last, lambda: w.mode(to))      # an apply looks once before, for the log
                w.hold(2)
                w.wait(5)
                said = "rc=-2 cause=0 step=0" if rate in H.ALL else "rc=-2 cause=-2"      # t300 asks for the dial once more before its first step
                assert w.flash_modes == [] and marks(w) == [] and said in w.text(EVENTS), (to, applied, w.flash_modes)
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        w.hold(2)
        w.wait(31)
        at_look(w, 2, first, lambda: w.mode(E.MOVIE))
        w.hold(2)
        w.wait(5)
        assert only_the_raw_buffer(w) and w.state() == "mixed", w.state()
        w.on_dma = None
        w.wait(45 if rate in H.ALL else 25)                  # until the note of that first time goes
        w.flash_modes.clear()
        at_look(w, 2, first, lambda: w.mode(E.MOVIE))
        w.mode(E.PHOTO)
        w.wait(6)
        assert marks(w) == [] and not any(what == "create" for _, what, _ in w.flash_modes), "only the raw buffer was left, and it is in use"
        w.on_dma = None
        w.mode(E.PHOTO)
        w.wait(30)
        assert w.state() == "factory"


def usr_left_open(rate):
    """/usr was open already: the script is whole, but that is no success yet, nor does the lamp say it is."""
    for step in ("install", "uninstall"):
        with Cam(rate) as w:
            if step == "uninstall":
                w.installed()
            w.leds.clear()
            w.usr_rw, script = True, bytes(w.files[BT])
            r = w.usb(so(rate, step))
            assert "stayed writable" in r and "OUTCOME" not in r and "DANGER" not in r and not lit(w) and bytes(w.files[BT]) == script, r
            w.usr_rw = False
            r = w.usb(so(rate, step))
            assert "_DONE" in r and lit(w), r


def presses_cut_by_the_dial(rate):
    """The button to go back, three times, and the dial to movie mode each time: nothing is broken, and the next thing said is no alarm."""
    with Cam(rate) as w:
        w.installed()
        w.wait(25)
        w.hold(2)
        w.wait(8)
        for _ in range(3):
            n = [0]

            def dma(*_):
                n[0] += 1
                if n[0] == 5:
                    w.mode(E.MOVIE)
            w.on_dma = dma
            w.hold(2)
            w.wait(2)
            w.on_dma = None
            w.mode(E.PHOTO)
            w.wait(4)
        assert w.state() == "open gate"
        w.leds.clear()
        w.card_files.add(OFF_FILE)
        w.wait(12)
        assert w.state() == "factory" and not lit(w), "it goes back by itself, without a warning"


def press_out_of_sight(rate):
    """Two short presses around a moment in which nobody looks at the button, while it clears or looks for the mode value, are not a long one."""
    for k, what in enumerate(("clearing", "clearing", "mode value", "mode value")):
        with Cam(rate) as w:
            w.installed()
            if what == "clearing":
                w.hold(2)
                w.wait(7)
                w.power_switch(E.PHOTO, 2, 2)
                p, = w.running()
                w.on_dma = lambda *_: w.sleep(w.copier, 1360)
                w.wait(1.8)
                w.hold(1.3)
                w.wait((1.8, 2.1)[k] - .3)
            else:
                w.wait(4)
                w.key(1)
                w.wait(1.3)
                w.key(0)
                failing_once(w, E.SYSMODE)
                w.wait((.15, .45)[k - 2])
            n = w.text(EVENTS).count("OPEN GATE (button)")
            w.hold(1.3)
            w.wait(16)
            assert w.state() == "factory" and w.text(EVENTS).count("OPEN GATE (button)") == n, (what, k)
            w.hold(2)
            w.wait(13)
            assert w.state() == "open gate", "and a long one is"


def slow_card(rate):
    """The card takes its time to answer, every time: the button works all the same, and OPENGATE.OFF counts."""
    for slow in (.3, .6, 1.5):
        with Cam(rate) as w:
            w.installed()

            def waits(op, path):
                if op == "open" and path == OFF_FILE:
                    w.sleep(w.running()[0], slow * 1e6)
                return False
            with Files(waits):
                w.wait(5)
                w.hold(4)
                w.wait(6)
                assert w.state() == "open gate", slow
                w.hold(4)
                w.wait(6)
                assert w.state() == "factory", slow
                w.card_files.add(OFF_FILE)
                w.hold(4)
                w.wait(6)
                assert w.state() == "factory", slow


def done_is_the_last_word(rate):
    """The script cannot be read at some moment, the very last one included: success is announced only if nothing asks not to switch off."""
    for step in ("install", "uninstall"):
        done = 0
        for k in range(1, 24):
            with Cam(rate) as w:
                if step == "uninstall":
                    w.installed()
                with nth("open", BT, range(k, k + 8)):
                    r = w.usb(so(rate, step))
                assert not ("OUTCOME" in r and "Do NOT switch" in r), (step, k, r)
                assert bytes(w.files[BT]) in (E.stock_bt(rate), hook(rate)), (step, k)
                done += "OUTCOME" in r
        assert 1 <= done < 23, (step, done)


def flash_ops(rate):
    with Cam(rate) as w:
        w.usb(so(rate, "install"))
        return len(w.flash_log)


def install_failures(job):
    """Every single write to the flash failing, landing wrong, or cut short by the battery."""
    rate, k, what = job
    with Cam(rate) as w:
        origin = {p: bytes(b) for p, b in w.files.items()}
        seen = {"n": 0}

        def fault(op, path, data):
            seen["n"] += 1
            if seen["n"] == k or (what == "stuck" and seen["n"] > k and op == "write"):
                if what == "cut":
                    raise E.Stop
                if what in ("wrong", "stuck") and op == "write":
                    b = bytearray(data)
                    b[len(b) // 2] ^= 4
                    return bytes(b)
                if what == "fail":
                    return False
            return True
        w.on_flash = fault
        r = w.usb(so(rate, "install"))
        w.on_flash = None
        script = bytes(w.files[BT])
        danger = "!! DANGER" in r
        if not danger:
            assert script in (origin[BT], hook(rate)), (job, "the start-up script is neither factory nor ours")
        if what != "cut":
            assert not w.usr_rw or "read-only rc=-30" in r
            if "OUTCOME" in r:
                assert script == hook(rate) and bytes(w.files[DAEMON]) == ours(rate)
            elif not danger:
                assert DAEMON not in w.files, (job, r)
        # whatever happened, the next power-on is a factory camera, and uninstall cleans up
        w.battery_out()
        w.wait(15)
        assert w.state() == "factory"
        r2 = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r2, (job, r2)
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd") and p != "/setting/opengated.tmp"} == origin
        return "DANGER" if danger else "OUTCOME" if "OUTCOME" in r else "clean stop"

DTB = "/setting/cxd90057.dtb"


def setting_now(w):
    return {p: bytes(b) for p, b in w.files.items() if p.startswith("/setting/")}


def gone_while_asleep(rate):
    """The camera may wake from a memory image saved while the program ran, after it was uninstalled: its file goes while it runs, and
    nothing stops it. It sees that in the listing of /setting, puts the factory state back if it has to, and goes, writing nothing more
    to the flash. Also while it still waits for the camera application, where it would write a note on giving up."""
    for case in ("open gate", "factory", "waiting"):
        with Cam(rate) as w:
            w.installed()
            assert len(w.running()) == 1
            locked_once_before_sony(w)
            if case == "open gate":
                w.hold(2)
                w.wait_for(lambda: w.state() == "open gate", 4)
            if case == "waiting":
                w.im_up = False
                w.battery_out()
                w.wait(30)
            else:
                w.wait(30)                                     # the notes of the start and of the apply go first
                assert "this program in it" in w.text(EVENTS), w.text(EVENTS)
            before, n = setting_now(w), len(w.flash_log)
            del w.files[DAEMON]
            before.pop(DAEMON)
            w.files[BT] = bytearray(E.stock_bt(rate))
            w.wait_for(lambda: not w.running(), 15)
            e = w.text(EVENTS)
            assert w.flash_log[n:] == [] and setting_now(w) == before, (case, w.flash_log[n:], set(setting_now(w)) ^ set(before))
            assert w.state() == "factory" and "no longer in the listing of /setting" in e, (case, w.state(), e[-600:])
            w.wait(200)
            assert w.flash_log[n:] == [] and not w.running(), case


def listed_keeps_running(rate):
    """Installed and in the listing, it looks every two seconds and goes on. Without the camera's own file in the listing, or with a
    listing that cannot be read, it can never tell, and does not stop by this even if its file goes."""
    with Cam(rate) as w:
        w.installed()
        w.wait(300)
        e = w.text(EVENTS)
        assert len(w.running()) == 1 and w.listings >= 140 and e.count("listing of /setting") == 1 and "no longer" not in e, (w.listings, e[-400:])
    for unclear in ("no camera file", "listing fails"):
        with Cam(rate) as w:
            if unclear == "no camera file":
                del w.files[DTB]
            else:
                w.listing_fails = True
            w.installed()
            w.wait(25)
            del w.files[DAEMON]
            w.wait(60)
            assert len(w.running()) == 1 and "listing of /setting" not in w.text(EVENTS), unclear

RUN = "/tmp_wbshd/og4224/opengated"


def runs_from_ram(rate):
    """Started from startBTCore.sh, it copies itself to the RAM disk, reads the copy back and goes on from it, with the same pid: nothing
    of /setting stays open while it runs (review of 20-dic, H3). The tools still stop it by its name. If the copy cannot be made, or
    started, it runs from /setting, as it did before."""
    with Cam(rate) as w:
        w.installed()
        (p,) = w.running()
        assert p.name == RUN and w.execs == [(DAEMON, RUN, [RUN, "--from-fserr", "--from-ram"])], (p.name, w.execs)
        assert bytes(w.files[RUN]) == bytes(w.files[DAEMON]) and RUN + ".tmp" not in w.files and f"running from {RUN}" in w.text(EVENTS)
        assert not any(f["path"].startswith("/setting") for f in p.fds.values() if "path" in f), p.fds
        locked_once_before_sony(w)
        w.hold(2)
        w.wait_for(lambda: w.state() == "open gate", 4)
        w.bluetooth()                                          # Bluetooth again: that copy finds the claim and goes, copying nothing
        w.wait(5)
        assert w.running() == [p] and len(w.execs) == 1
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and w.state() == "factory" and not w.running(), r
    for fault in ("exec refused", "short copy"):
        with Cam(rate) as w:
            if fault == "exec refused":
                w.exec_fails = True
            else:
                w.ram_copy_short = 30000
            w.installed()
            (p,) = w.running()
            e = w.text(EVENTS)
            assert p.name == DAEMON and not w.execs and "it could not start from its copy" in e and f"running from {DAEMON}" in e, (fault, p.name, e[-500:])
            assert RUN + ".tmp" not in w.files, fault
            w.hold(2)
            w.wait_for(lambda: w.state() == "open gate", 4)
    with Cam(rate) as w:                                       # the RAM test goes the same way, from its file on the RAM disk, writing nothing to the flash
        r = w.usb(so(rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r, r
        (p,) = w.running()
        assert p.name == RUN and w.execs == [("/tmp_wbshd/opengated", RUN, [RUN, "--ram-test", "--from-ram"])] and not w.flash_log, (p.name, w.execs, w.flash_log)
        assert f"running from {RUN}" in w.text(EVENTS) and bytes(w.files[RUN]) == ours(rate)
        w.wait(5)
        w.hold(2)
        w.wait_for(lambda: w.state() == "open gate", 4)
        assert not w.flash_log


def nothing_written_once_gone(rate):
    """Whenever its file goes, it writes nothing more to /setting, wherever it is at that moment: it looks right before every write
    (review of 20-dic, H2). While it starts up, before it ever reached the main loop; and woken by the power switch with open gate on,
    the first seconds after waking, in every phase of its looks every 2 s. Woken up it puts the factory state back, with no note."""
    for at in (.5, 1, 1.5, 2, 3, 4, 6, 9, 12, 16, 22):
        with Cam(rate) as w:
            r = w.usb(so(rate, "install"))
            assert "OUTCOME: PERMANENT_INSTALL_DONE" in r, r
            w.battery_out()                                    # it ends with Bluetooth starting: the program starts now
            w.wait(at)
            before, n = setting_now(w), len(w.flash_log)
            del w.files[DAEMON]
            before.pop(DAEMON)
            w.files[BT] = bytearray(E.stock_bt(rate))
            w.wait(60)
            assert w.flash_log[n:] == [] and setting_now(w) == before, (at, w.flash_log[n:])
            assert not w.running() and w.state() == "factory", (at, w.text(EVENTS)[-500:])
    for phase in range(20):
        with Cam(rate) as w:
            w.installed()
            w.hold(2)
            w.wait_for(lambda: w.state() == "open gate", 4)
            w.wait(30 + phase / 10)
            before, n = setting_now(w), len(w.flash_log)
            del w.files[DAEMON]
            before.pop(DAEMON)
            w.files[BT] = bytearray(E.stock_bt(rate))
            w.power_switch(E.PHOTO, .2, .2)
            w.wait_for(lambda: not w.running(), 30)
            e = w.text(EVENTS)
            assert w.flash_log[n:] == [] and setting_now(w) == before, (phase, w.flash_log[n:], e[-600:])
            assert w.state() == "factory" and "no longer in the listing of /setting" in e, (phase, w.state(), e[-600:])


def program_from_ram(rate):
    """t300's installer does not carry the program: it takes the one the RAM test left. Without it, or with one that is not it, byte for byte, it writes
    nothing; and what it leaves on the flash is that very file."""
    good, other = ours(rate), T.so(rate, "compat")
    changed = bytearray(good)
    changed[len(good) // 2] ^= 1
    assert not_carried(rate)
    for what, there in (("absent", None), ("one byte", bytes(changed)), ("cut", good[:-1]), ("longer", good + b"\0"), ("empty", b""), ("another version", other)):
        with Cam(rate) as w:
            w.program_in_ram = False
            if there is not None:
                w.files[IN_RAM] = bytearray(there)
            before = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp")}
            r = w.usb(so(rate, "install"))
            assert "!! ABORT: the program is not in the camera's RAM, or it is not this version" in r and "OUTCOME" not in r and "Nothing written" in r, (what, r)
            assert w.flash_log == [] and w.usr.log == [] and {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp")} == before, what
            w.battery_out()
            w.wait(5)
            assert not w.running()
    with Cam(rate) as w:                                       # one it cannot read
        w.files[IN_RAM] = bytearray(good)
        with Files(lambda op, path: E.EIO if op == "read" and path == IN_RAM else None):
            r = w.usb(so(rate, "install"))
        assert "is not in the camera's RAM" in r and w.flash_log == [] and w.usr.log == [], r
    with Cam(rate) as w:                                       # and as it is done: the RAM test, used, and the installer beside it
        w.program_in_ram = False
        r = w.usb(so(rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r, r
        w.wait(12)
        w.hold(2)
        w.wait(6)
        r = w.usb(so(rate, "install"))
        assert "OUTCOME: PERMANENT_INSTALL_DONE" in r and "!!" not in r, r
        assert bytes(w.files[DAEMON]) == good and bytes(w.files[BT]) == hook(rate)
        w.battery_out()
        assert IN_RAM not in w.files, "the RAM goes with the battery"
        w.wait(12)
        w.hold(2)
        w.wait(5)
        assert w.running() and w.state() == "open gate"
        r = w.usb(so(rate, "uninstall"))
        assert "OUTCOME: PERMANENT_UNINSTALL_DONE" in r and bytes(w.files[BT]) == E.stock_bt(rate) and DAEMON not in w.files, r


def not_carried(rate):
    """No piece of the program is inside its installer."""
    helper, program = so(rate, "install"), ours(rate)
    program = program[:program.rindex(b"Linker: LLD") - 64]    # what the compiler signs with, and the names of the sections, are in both
    return not any(program[i:i + 64] in helper for i in range(0, len(program) - 64, 64) if len(set(program[i:i + 64])) > 12)


def aside_installed(rate):
    """The same from the flash, as it will be: through the installer, a cold start, a whole day of changes, and the uninstaller."""
    with Whole(rate) as w:
        w.temperatures()
        origin = {p: bytes(b) for p, b in w.files.items()}
        w.installed()
        w.set = with_buttons(w)
        w.wait(2)
        assert strip(w) and len(w.temps()) == 1, w.text(EVENTS)[-600:]
        n = len(w.flash_log)
        w.gate("open gate")
        w.wait(22)
        for _ in range(4):
            for sens in (0x7E2, 0xBC0, 0x820):
                w.movie_sensor = sens
                w.mode(E.MOVIE)
                w.wait(4)
                assert w.state() == ("open gate" if sens == 0x820 else "aside"), hex(sens)
                w.menu(0x8C0, 9)
                assert w.state() == "open gate", (hex(sens), w.text(EVENTS)[-900:])
                w.menu(sens, 9)
                w.mode(E.PHOTO)
                w.wait(5)
                assert w.state() == "open gate"
        assert all("og_attempt" in x or "sync" in x or "og_" in x for x in w.flash_log[n:]), w.flash_log[n:]
        assert not [x for x in w.flash_modes if x[0] == E.MOVIE], "not one write to the flash in movie mode"
        w.movie_sensor = 0x7E2
        w.mode(E.MOVIE)
        w.wait(4)
        w.battery_out()                                          # in the middle of it
        w.wait(32)
        assert w.state() == "factory" and len(w.running()) == 1 and marks(w) == [], (w.state(), marks(w))
        assert strip(w) and len(w.temps()) == 1, "and the temperatures too"
        r = w.usb(so(rate, "uninstall"))
        assert "PERMANENT_UNINSTALL_DONE" in r and "!!" not in r and not w.everyone(), r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == origin, "the flash is as it was"
        w.clean()


def call(name, arg):
    try:
        return globals()[name](arg), None
    except BaseException:                                      # noqa: BLE001 - shown by main
        return None, traceback.format_exc()
    finally:
        gc.collect()


def main():
    if E.OWN is None:
        print("SKIPPED  the installer's real files need your own camera's start-up script (reports/installer/startBTCore.sh): run `permanent.py look` first")
        return 0
    t0, bad, jobs = time.time(), 0, {}
    with ProcessPoolExecutor(max(1, int(os.environ.get("OG_TEST_WORKERS", "4")))) as ex:
        for f in (checks_only_read, unknown_start_script, life, uninstall_while_filming, two_crashes, no_card, dies_at_start, dial_at_sq, last_check_fails, usr_already_writable, only_its_block, writes_that_count_short, not_the_disk_expected, one_step_at_a_time, trials_that_fail, beside_cannot_be_read, few_writes, harm_is_not_forgotten, harm_at_the_second_write, own_block_and_the_last_try, line_with_a_program_unseen, card_swap, card_file, ram_test_over_installed, usb_mode, modes_of_starting, switch_tells_at_once, switch_while_it_tells, bluetooth_while_filming, no_ram_disk, brakes_come_first, application_never_comes, usb_right_after_power_on, no_busybox, failed_update_keeps_the_old, self_check_that_hangs, flash_does_not_confirm, program_cannot_be_removed, cannot_put_back, stop_and_blind, blind_during_the_switch, out_of_sight, card_just_in, cannot_remove_itself, damage_and_no_battery, one_bad_read, marks_that_stay, gone_or_not, no_report_no_work, advice_with_a_bad_script, report_lost, started_again_while_undoing, short_visit, mode_fails_now_and_then, card_that_does_not_answer, waiting_is_no_crash, blind_until_it_sees, removes_itself_a_little_later, two_bad_reads, old_program_unreadable, nothing_after_the_uninstaller, no_false_alarm, marks_until_the_last_moment, press_out_of_sight, slow_card, done_is_the_last_word, note_in_photo_only, usr_left_open, presses_cut_by_the_dial, two_names_on_one, little_room, gone_while_asleep, listed_keeps_running, runs_from_ram, nothing_written_once_gone, program_from_ram, aside_installed):
            jobs[ex.submit(call, f.__name__, "t300")] = f.__name__
        ops, _ = ex.submit(call, "flash_ops", "t300").result()
        for k in range(1, ops + 1):
            for what in ("fail", "wrong", "stuck", "cut"):
                jobs[ex.submit(call, "install_failures", ("t300", k, what))] = f"install_failures {what}"
        tally = {}
        for f, name in jobs.items():
            _, err = f.result()
            t = tally.setdefault(name, [0, 0])
            t[bool(err)] += 1
            if err:
                bad += 1
                if t[1] == 1:
                    print(f"FAIL  {name}\n{err}")
        for name, (good, wrong) in tally.items():
            print("FAIL " if wrong else "PASS ", name, good, *([f"and {wrong} bad"] if wrong else []))
    print(f"{len(jobs)} runs of the installer's real files, {bad} failed, {time.time() - t0:.0f} s")
    return bad


if __name__ == "__main__":
    sys.exit(main())
