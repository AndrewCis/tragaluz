# SPDX-License-Identifier: GPL-3.0-or-later
"""The real files, as they go to the camera, in the simulated camera of emu.py: each scene is a person using it.

    .venv/Scripts/python.exe -X utf8 tests/test_camera.py"""
from __future__ import annotations

import array
import gc
import os
import random
import re
import struct
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch

import emu as E
import host as H

sys.path.insert(0, str(H.ROOT / "tools"))

BT, DAEMON = "/usr/bin/startBTCore.sh", "/setting/opengated"

STATUS, EVENTS = "/tmp_wbshd/opengated_status.txt", "/tmp_wbshd/opengated_events.txt"

BATTERY = ("SACA LA BATERIA 10 S", "BATERIA OUT 10 S")


def so(rate, mode):
    """The helper, as tools/camera.py picks it: the versions for RAM tests have only two of their own, and no installer."""
    if rate in H.BASE and not (H.ROOT / "dist" / rate / f"libJit_og4224_{mode}.so").exists():
        assert mode not in ("install", "uninstall"), "the versions for RAM tests are never installed"
        rate = H.BASE[rate]
    return (H.ROOT / "dist" / rate / f"libJit_og4224_{mode}.so").read_bytes()


class Cam(E.World):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def installed(self):
        if self.rate in H.RAM_ONLY:                            # never on the flash: it starts from the RAM disk
            r = self.usb(so(self.rate, "ramtest"))
            assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
            self.wait(12)
            return self
        r = self.usb(so(self.rate, "install"))
        assert "OUTCOME: PERMANENT_INSTALL_DONE" in r and "!!" not in r, r
        self.battery_out()
        self.wait(12)
        return self

    def clean(self):
        assert self.untouched_elsewhere(), "something else in memory changed"
        for _ in range(100 if self.temps() else 0):            # the temperatures are read once a second, in some milliseconds
            if any(self.leaks().values()):
                self.wait(.001)
        assert not any(self.leaks().values()), self.leaks()
        for p in self.everyone():
            assert p.parent or not p.maps, "mapped memory left behind"
            kept = [f["path"] for f in p.fds.values() if f.get("handed")]
            assert not kept and not p.sched and not p.nice, f"still holds what its parent handed down: {kept} {p.sched} {p.nice}"

    def shown(self):
        """The text on the rear screen now, read from the pixels."""
        rows = [struct.unpack("<640H", self.fb[0][(208 + 21 + 3 * y + 1) * 1280:(208 + 21 + 3 * y + 2) * 1280]) for y in range(7)]
        on = [[rows[y][x] == 0xFFFF for y in range(7)] for x in range(640)]
        first = next((x for x in range(63, 577) if any(on[x])), None)
        if first is None:
            return ""
        best = ""
        for shift in range(0, 15, 3):
            out, x = "", first - shift
            while x < 577:
                cell = tuple(sum(on[x + 3 * c + 1][y] << (4 - c) for c in range(5)) for y in range(7))
                out += FONT.get(cell, "?")
                x += 18
            out = out.rstrip()
            if "?" not in out and len(out) > len(best):
                best = out
        return best


def font():
    t = (H.ROOT / "src/opengated.c").read_text(encoding="utf8")
    g = {tuple(int(v, 16) for v in m.group(2).split(",")): m.group(1) for m in re.finditer(r"\{'(.)',\{([^}]*)\}\}", t)}
    g.setdefault((0,) * 7, " ")
    return g

FONT = font()


def ram_test(rate):
    with Cam(rate) as w:
        before = {p: bytes(b) for p, b in w.files.items()}
        r = w.usb(so(rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
        w.wait(5)
        assert w.state() == "factory"
        w.hold(1)
        assert w.state() == "factory", "a short press does nothing"
        w.key(1)
        w.wait_for(lambda: w.state() == "open gate", 4)
        w.wait_for(lambda: w.shown(), 3)
        assert w.shown() == {"p60normal": "OPEN GATE 2560 60P", "p60r300": "OPEN GATE 4224 60P", "u3r300": "OPEN GATE 24-30-60P", "s72r300": "OPEN GATE 72 SQ 60", "f3r300": "OPEN GATE FLUIDO", "c300": "OPEN GATE 4224"}.get(rate, "OPEN GATE 4224 30P" if rate in H.RAM_ONLY else "OPEN GATE 4224X2816"), w.shown()
        w.key(0)
        w.wait(3)
        assert w.shown() == "", "the text goes away"
        assert [x[2] for x in w.leds].count(1) == 8
        w.mode(E.MOVIE)
        w.hold(3)
        w.wait(120)
        assert w.state() == "open gate" and w.movie_writes == 0
        assert [v for _, v, _ in w.presses] == ([1, 0, 1, 0] if rate in H.WITH_HALF else []), "only these versions press by themselves"
        w.mode(E.PHOTO)
        w.wait(4)
        w.key(1)
        w.wait_for(lambda: w.state() == "factory", 4)
        w.wait_for(lambda: w.shown() == "NORMAL 16:9", 3)
        w.key(0)
        w.wait(3)
        w.clean()
        assert w.flash_log == [] and {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == before, "not one write to the flash"
        s = w.usb(so(rate, "status"))
        assert "OUTCOME: STATUS_CHECK_DONE" in s and "start-up script: NOT THE FACTORY ONE" in s and "OPEN GATE (button): rc=0" in s and w.flash_log == []
        assert "41=/dev/usb_function/ep1" in s and "scheduler 2, nice -5" in s, "the log says what was handed down"
        assert "klog" not in s and "open in the" not in s and "/proc/mounts" not in s, "no list of the camera's files, and no kernel log"
        w.battery_out()
        w.wait(5)
        assert w.state() == "factory" and not w.running()

THERMO = "/tmp_wbshd/og_temp"

AT = 56 * 640 + 448                                              # the corner of the letters, in points; two lines, 18 points apart


def letters(*lines):
    """Where every point of the thermometer goes, and its colour, drawn here and not by the program: {point: colour}."""
    font, ink = {c: rows for rows, c in FONT.items()} | {"*": (0x0C, 0x12, 0x12, 0x0C, 0, 0, 0)}, {}
    for n, text in enumerate(lines):
        t = None if "-" in text[2:] else int(text[2:-1])
        color = 0xCCCF if t is None else 0xF00F | (15 if t <= 52 else 7 if t >= 70 else 15 - (t - 52) * 8 // 18) << 8 | (15 if t <= 40 else 0 if t >= 52 else (52 - t) * 15 // 12) << 4
        for c, ch in enumerate(text):
            for y in range(14):
                for x in range(10):
                    if font[ch][y // 2] >> (4 - x // 2) & 1:
                        ink[AT + (18 * n + 2 + y) * 640 + 2 + 12 * c + x] = color
    edge = {k + d for k in ink for d in (-641, -640, -639, -1, 1, 639, 640, 641)} - set(ink)
    return ink | dict.fromkeys(edge, 0x000D)


def with_letters(picture, *lines):
    """The camera's picture with the letters on top: nothing else of it is any different."""
    out = array.array("H", picture)
    for k, v in letters(*lines).items():
        out[k] = v
    return out.tobytes()


def strip(w, i=0):
    """What the thermometer shows, read from the points of one of the two pictures; None if it is not there whole."""
    fb, font, out = array.array("H", bytes(w.fb[i][:])), FONT | {(0x0C, 0x12, 0x12, 0x0C, 0, 0, 0): "*"}, []
    for n in range(2):
        first = AT + (18 * n + 2) * 640 + 2
        color = fb[first + 2]                                   # both S and C have ink there
        out.append("".join(font.get(tuple(sum((fb[first + 12 * c + 1280 * y + 2 * x] == color) << (4 - x) for x in range(5)) for y in range(7)), "?")
                           for c in range(6)).rstrip(" ?"))
    if [x[:2] for x in out] != ["S ", "C "] or not all(re.fullmatch(r"-?\d+\*|--", x[2:]) for x in out):
        return None
    return " ".join(out) if all(fb[k] == v for k, v in letters(*out).items()) else None


def temps_inside(rate):
    """The temperatures inside the program: they come by themselves two seconds after it starts, beside open gate and its texts; held in movie
    mode, the button of open gate hides them and brings them back, and touches nothing else; they end with the program, however that ends,
    and leave the camera's picture; ended by themselves they are there again in a minute; they never write to the coprocessor."""
    LOG = THERMO + "_watch.txt"
    rnd = random.Random(3)

    def paint(w):
        for f in w.fb:
            f[:] = rnd.randbytes(0x96000)
        return [bytes(f[:]) for f in w.fb]

    now = lambda w: [bytes(f[:]) for f in w.fb]
    with Whole(rate) as w:
        w.temperatures()
        w.begin(on=False)
        me, (t,) = w.running(), w.temps()
        writes = set()
        w.on_dma = lambda n, way, a: writes.add(w.dma_by) if way else None
        assert len(me) == 1 and t.comm() == "og_temp" and "THERMO_START=YES" in w.text(LOG)
        w.mode(E.PHOTO)
        w.wait(3)
        assert strip(w, 0) == strip(w, 1) == "S 55* C 58*", w.text(LOG)[-600:]
        w.hold(2)
        w.wait_for(lambda: w.state() == "open gate", 4)
        w.wait_for(lambda: w.shown(), 3)
        assert w.shown() == "OPEN GATE 4224" and strip(w) == "S 55* C 58*", "both texts at once"
        w.mode(E.MOVIE)
        w.wait(8)
        had = paint(w)
        w.wait(.1)
        assert w.state() == "open gate" and strip(w) and now(w) == [with_letters(h, "S 55*", "C 58*") for h in had]
        n, d, m = len(w.presses), len(w.dials), w.movie_writes
        for short in (.3, 1.0):                                  # less than the time of open gate: nothing
            w.hold(short)
        w.wait(1)
        assert strip(w) and "temperatures: hidden" not in w.text(EVENTS)
        w.hold(2)
        assert now(w) == had and w.temps() == [t], "hidden: the camera's picture, whole"
        w.key(1)                                                 # held for ten seconds it is one press
        w.wait(10)
        w.key(0)
        w.wait(2)
        assert strip(w) == "S 55* C 58*" and w.said("temperatures: hidden") == w.said("temperatures: shown") == 1
        w.hold(2)
        w.temperatures(sensor=61.0, body=(63.4, 50.0, 66.2, 55.0))
        w.mode(E.PHOTO)                                          # hidden they stay, in photo mode too, where the button is open gate's
        w.wait(4)
        had = paint(w)
        w.wait(2)
        assert now(w) == had
        w.gate("factory")
        assert "temperatures: shown" in w.text(EVENTS) and w.said("temperatures: ") == 4 and strip(w) is None, w.text(EVENTS)[-900:]
        w.key(1)                                                 # begun in photo mode and held on in movie mode: it is for neither
        w.wait(.4)
        w.mode(E.MOVIE)
        w.wait(4)
        w.key(0)
        w.wait(1)
        assert w.said("temperatures: ") == 4 and strip(w) is None and w.state() == "factory"
        w.tap(KEY_REC)                                           # while it records too
        w.wait(2)
        w.hold(2)
        w.wait(2)
        assert strip(w) == "S 61* C 66*" and w.state() == "factory" and [p for p in w.running()] == me
        w.tap(KEY_REC)
        assert len(w.presses) == n and len(w.dials) >= d and w.movie_writes == m and THERMO not in w.files
        t.pending = 9                                            # it ends by itself: a minute later there is another, still hidden if it was
        w.hold(2)
        w.wait(4)
        assert w.temps() == [] and w.said("temperatures: ended") == 1
        had = paint(w)
        w.wait(62)
        t, = w.temps()
        assert t.alive and now(w) == had and strip(w) is None and t.argv[1:] == ["--thermo", "hidden"], t.argv
        w.hold(2)
        w.wait(2)
        assert strip(w) == "S 61* C 66*"
        w.mode(E.PHOTO)
        w.wait(4)
        w.gate("open gate")
        w.power_switch(E.PHOTO, 1, 5)                            # the switch: the same process goes on, and open gate is at factory
        w.wait(6)
        assert strip(w) and w.temps() == [t] and w.running() == me
        w.gate("open gate")
        assert writes and "og_temp" not in writes and w.flash_log == []
        w.gate("factory")
        w.clean()
    for how in (15, 9):                                          # the program is asked to stop, or is ended at once: nothing of this is left
        with Whole(rate) as w:
            w.temperatures()
            w.begin(on=False)
            w.mode(E.PHOTO)
            had = paint(w)
            w.wait(3)
            assert strip(w)
            w.running()[0].pending = how
            w.wait(1.5)
            assert not w.everyone() and now(w) == had and "THERMO_DONE stopped" in w.text(LOG), w.text(LOG)[-400:]
            assert w.leaks() == {"messages": 0, "ids": 0, "copy buffers": 0}, w.leaks()
    with Whole(rate) as w:                                       # another start of the program: the first takes its own with it, and there is one again
        w.temperatures()
        w.begin(on=False)
        a = w.everyone()
        r = w.usb(so(rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
        w.mode(E.PHOTO)
        w.wait(6)
        assert len(a) == len(w.everyone()) == 2 and not set(a) & set(w.everyone()) and strip(w)
    with Whole(rate) as w:                                       # this camera's table is somewhere else, or it does not start: open gate works the same
        w.begin()
        w.wait(400)
        assert w.said("temperatures: start") == w.said("temperatures: ended, 0x3e00") == 5 and w.temps() == []
        w.mode(E.MOVIE)
        w.wait(8)
        w.hold(2)
        assert w.state() == "open gate" and len(w.running()) == 1
        w.mode(E.PHOTO)
        w.wait(4)
        w.gate("factory")
        w.clean()
    with Whole(rate) as w:
        w.temperatures()
        real = E.Process.c_posix_spawn
        try:
            E.Process.c_posix_spawn = lambda self, a, b, c, d, e, f: 12
            w.begin()
            w.wait(330)
        finally:
            E.Process.c_posix_spawn = real
        assert w.said("temperatures: start") == w.said(", error 12,") == 5 and w.temps() == [] and w.state() == "open gate"
        w.gate("factory")
        w.clean()


def thermometer_turns(way):
    """The camera paints one of its two pictures while it shows the other, and then they change over: the letters have to be in the one that
    is shown. On the camera they blinked: every change-over was taken for new screens, and for 20 ms nothing was painted. 'way' is how
    the camera changes them over, which is not known: the two places of its table, or the address inside each."""
    rnd = random.Random(way)
    way, inside = way % 2, way > 1
    with Cam("c300" if inside else "r300") as w:                # the ones of the program, or the tool of its own
        w.temperatures()
        w.usb(so("c300", "ramtest") if inside else so("r300", "thermo"), raw=True)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(3)
        assert len(w.temps()) == inside
        assert strip(w, 0) == strip(w, 1) == "S 55* C 58*"
        want = letters("S 55*", "C 58*").items()                # point by point: a point of the camera's in the same colour beside them is no matter
        q = lambda a, v: w.im_put(a, struct.pack("<Q", v))
        shown, gone, looks, longest = 0, 0, 0, 0
        for n in range(150):
            back, run = 1 - shown, 0
            w.fb[back][:] = rnd.randbytes(0x96000)
            w.wait(rnd.uniform(0, .008))                        # it shows the new picture some milliseconds after painting it
            one, two = (SCREENS if way else PLACES)[shown], (SCREENS if way else PLACES)[back]
            q(E.SL0 + 0x18 if way else E.SCR + 0x68, two)
            if n % 3 == 0:                                      # read in between, both places say the same picture
                w.wait(.0005)
            q(E.SL1 + 0x18 if way else E.SCR + 0x70, one)
            shown = back
            for _ in range(rnd.choice((15, 33, 90))):
                looks += 1
                fb = array.array("H", bytes(w.fb[shown][:]))
                run = 0 if all(fb[k] == v for k, v in want) else run + 1
                gone += run > 0
                longest = max(longest, run)
                w.wait(.001)
        assert longest <= 2 and gone / looks < .02, f"without letters {gone} of {looks} ms, {longest} in a row"
        return gone / looks, longest

SCREENS, PLACES = (E.FB0, E.FB1), (E.SL0, E.SL1)


def another_camera_is_refused(rate):
    """One byte that is not as in firmware 2.02: the check says no, the button changes nothing, install stops."""
    with Cam(rate) as w:
        d, a = next((d, a + i) for d, a, o, n in H.reference(rate)[40:] for i in range(len(o)) if o[i] != n[i])
        w.mem[d][a] ^= 0xFF
        w.stock[d][a] ^= 0xFF
        assert "COMPAT=NO" in w.usb(so(rate, "compat"))
        w.usb(so(rate, "ramtest"))
        w.wait(5)
        snap = {d: bytes(m) for d, m in w.mem.items()}
        w.key(1)
        w.wait_for(lambda: w.shown(), 4)
        assert w.shown() == ("ERROR: 8" if rate == "c300" else "NO SE PUDO: 8")
        w.key(0)
        w.wait(4)
        assert all(bytes(w.mem[d]) == b for d, b in snap.items())
        files = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
        if rate in H.RAM_ONLY:
            return
        r = w.usb(so(rate, "install"))
        assert "ABORT: the self-check did not pass" in r and "OUTCOME" not in r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == files, "nothing stays"


def power_switch(rate):
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(10)
        n = len(w.leds)
        w.power_switch(signal=True)
        assert w.state() == "mixed"
        w.wait(10)
        assert w.state() == "mixed" and w.movie_writes == 0 and len(w.leds) > n + 20, "in movie mode it only warns"
        w.mode(E.PHOTO)
        w.wait(5)
        assert w.state() == "factory"
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.power_switch(signal=True)
        w.wait(7)
        assert w.state() == "factory"
        w.clean()


def switch_as_it_is(job):
    """The power switch as the log of 18-Dec-2026 shows it: mode 0 on the way, and no sign in the boot time."""
    rate, before, after, closing, starting = job
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.mode(before)
        w.wait(6)
        w.power_switch(after, closing, starting)
        n = len(w.leds)
        w.wait(12)
        assert not w.off_writes, f"{w.off_writes} writes while the camera was starting or closing"
        if after == E.MOVIE:
            assert w.state() == "mixed" and w.movie_writes == 0 and len(w.leds) > n + 12, f"it must warn: {w.state()}, {len(w.leds) - n}"
            w.mode(E.PHOTO)
            w.wait(8)
        assert w.state() == "factory", w.state()
        w.hold(2)
        w.wait(3)
        assert w.state() == "open gate"
        w.clean()


def switch_and_blind(rate):
    """After the switch the copy device does not answer: it looks again, and once it cannot look at all it takes nothing for granted."""
    with Cam(rate) as w:
        w.installed()
        for silent in (2, 60):
            w.hold(2)
            w.wait(3)
            assert w.state() == "open gate"
            w.mode(E.MOVIE)
            w.wait(6)
            n, until = len(w.leds), {}
            w.on_dma = lambda *a: w.now > until.get("t", 1 << 62)
            w.power_switch(E.MOVIE, 5, 5)
            until["t"] = w.now + int((3 + silent) * 1e6)
            w.wait(20)
            assert len(w.leds) > n + 12 and w.movie_writes == 0 and w.off_writes == 0, "it warns either way"
            w.on_dma = None
            w.mode(E.PHOTO)
            w.wait(10)
            assert w.state() == "factory", w.state()
        w.clean()


def crash_of_the_application(rate):
    """Sony's camera application starts again by itself: its memory is new, the rest keeps open gate."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        page = E.SYSMODE >> 12
        gone = w.im.pop(page)
        w.wait(1)
        w.im_pid = 1500
        w.mem[H.LM][:] = w.stock[H.LM]
        w.im[page] = gone
        assert w.state() == "mixed"
        w.wait(6)
        assert w.state() == "factory"
        w.clean()


def failing_once(w, address):
    """The next read of this place in the camera application's memory fails, and the ones after it do not."""
    real = w.im_read

    def once(a, n):
        if a == address:
            w.im_read = real
            raise E.Err(E.EIO)
        return real(a, n)
    w.im_read = once


def once(*which):
    left = [which]
    return lambda *now: bool(left and now == left[0] and left.pop())


def turned_while_it_clears(rate):
    """To movie and back while it reads before clearing: it could not warn in time, so it does afterwards."""
    with Cam(rate) as w:
        w.installed()
        for stay in (2, 6):
            w.hold(2)
            w.wait(6)
            assert w.state() == "open gate"
            w.power_switch(E.PHOTO, 2, 2)
            p, = w.running()
            w.on_dma = lambda *_: w.sleep(w.copier, 1360)             # a copy takes 1.4 ms on the camera
            w.wait(3.1)
            n = len(w.leds)
            w.mode(E.MOVIE)
            w.wait(stay)
            assert w.state() == "mixed" and w.movie_writes == 0
            w.mode(E.PHOTO)
            w.wait_for(lambda: len(w.leds) > n, 2)
            w.wait(13)
            w.on_dma = None
            assert w.state() == "factory"
        w.clean()


def button_not_readable(rate):
    """One failed read of the button while it is held is not a button let go: still one change per press."""
    with Cam(rate) as w:
        w.installed()
        for want in ("open gate", "factory"):
            w.key(1)
            w.wait_for(lambda: w.state() == want, 5)
            w.wait(3)
            failing_once(w, E.KEYS + 0x50 + 0x14)
            w.wait(7)
            assert w.state() == want
            w.key(0)
            w.wait(1)
        w.clean()


def planes_stay_in_use(rate):
    """Left-overs in photo mode, and the planes for filming stay in use: it does not write, and it says so."""
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(6)
        w.power_switch(E.PHOTO, 1, 3)
        w.mem[H.CP][H.PARENT_FILM + 2] = 1
        w.leds.clear()
        w.wait_for(lambda: w.shown() == BATTERY[rate == "c300"], 30)
        w.wait(2)
        assert w.state() == "mixed" and w.leds
        w.mem[H.CP][H.PARENT_FILM + 2] = 0
        w.wait(12)
        assert w.state() == "factory"

OFF_FILE = "/image_msa/OPENGATE.OFF"


def jump_without_code(w):
    return (any(w.mem[H.CP][j:j + 4] != w.stock[H.CP][j:j + 4] for j in H.JUMPS)
            and any(any(w.new[H.CP][k:k + n]) and not any(w.mem[H.CP][k:k + n]) for k, n in H.CAVES.items()))


def lit(w):
    """The lamp said something. The self-check lights one of its four parts, once."""
    return sum(on for _, _, on in w.leds) > 1


def marks(w):
    return sorted(p[9:] for p in w.files if p.startswith("/setting/og_"))


def a_press_is_one_press(rate):
    """Two short presses are not a long one, a table that cannot be read is no button let go, and a table that moves is found again."""
    with Cam(rate) as w:
        w.installed()
        w.key(1)
        w.wait(.8)
        w.key(0)
        real = w.im_read

        def gap(a, n):
            if a == E.KEYS + 0x50 + 0x14:
                raise E.Err(E.EIO)
            return real(a, n)
        w.im_read = gap
        w.wait(.1)
        w.im_read = real
        w.hold(.8)
        w.wait(6)
        assert w.state() == "factory", "two short ones"
        for want in ("open gate", "factory"):
            w.key(1)
            w.wait_for(lambda: w.state() == want, 5)
            w.wait(2)

            def no_table(a, n):
                if E.KEYS <= a < E.KEYS + 0x50 * 64 and n > 4:
                    raise E.Err(E.EIO)
                return real(a, n)
            w.im_read = no_table
            w.wait(5)
            w.im_read = real
            w.wait(6)
            assert w.state() == want, "held all the time"
            w.key(0)
            w.wait(1)
        w.key(1)
        w.wait(.5)
        new = E.KEYS + 0x8000                                  # the whole table moves, in the middle of a press
        for i in range(3):
            w.im_put(new + i * 0x50, real(E.KEYS + i * 0x50, 0x50))
            w.im_put(E.KEYS + i * 0x50, bytes(0x50))
        w.im_put(E.NODE + 0x48, struct.pack("<Q", new))
        with patch.object(E, "KEYS", new):
            w.key(0)
            w.wait(6)
            assert w.state() == "factory"
            w.hold(2)
            w.wait(6)
            assert w.state() == "open gate", "found where it is now"


def warnings(w):
    """Every blink of a warning: three in a row, or five for a change that failed. One or two is how it says that all is well."""
    on = sorted({t for t, led, lit in w.leds if lit and led == w.leds[0][1]})
    out, run = [], []
    for t in on + [1 << 62]:
        if run and t - run[-1] > 400e3:
            if len(run) >= 3:
                out += run
            run = []
        run.append(t)
    return out


def only_the_raw_buffer(w):
    """Nothing but the larger input buffer is left, which harms nothing."""
    a = 0x2580150
    now = bytes(w.mem[H.CP][a:a + 4])
    w.mem[H.CP][a:a + 4] = w.stock[H.CP][a:a + 4]
    s = w.state()
    w.mem[H.CP][a:a + 4] = now
    return s == "factory"


def random_use(job):
    """Any use: presses, the dial, the power switch, the card, the cable and the battery, at any moment, with the camera's own times.
    Whatever happens: a change only after a whole press; no write while filming beyond the one in hand; no clip with half a picture
    without the light; in the end either picture is whole, the program is there, it left no marks and the button works."""
    rate, seed, faulty = job
    rnd = random.Random(seed)
    with Cam(rate) as w:
        w.installed()
        in_ram = rate in H.RAM_ONLY                            # then taking the battery out ends it, and nothing of it is on the flash
        real = w.im_read
        on = {"faults": faulty}

        def dma(*_):
            w.sleep(w.copier, 1360)
            return not (on["faults"] and rnd.random() < 1 / 1500)

        def read(a, n):
            if on["faults"] and a in (E.SYSMODE, E.KEYS + 0x50 + 0x14) and rnd.random() < 1 / 60:
                raise E.Err(E.EIO)
            return real(a, n)
        w.on_dma, w.im_read = dma, read
        presses, blocked, filmed, story = [], [], [], []
        dial = E.PHOTO
        say = lambda *a: story.append((round(w.now / 1e6, 2), *a))

        def key(v):
            w.key(v)
            if v:
                if presses and presses[-1][1] > w.now - 110e3:  # it never came up, or for less than a turn of the loop
                    presses[-1][1] = 1 << 62
                else:
                    presses.append([w.now, 1 << 62])
            elif presses:
                presses[-1][1] = min(presses[-1][1], w.now)

        def off_file(v):
            (w.card_files.add if v else w.card_files.discard)(OFF_FILE)

        def watch_card():
            there = w.card and OFF_FILE in w.card_files
            if there and (not blocked or blocked[-1][1] < 1 << 62):
                blocked.append([w.now, 1 << 62])
            elif not there and blocked and blocked[-1][1] == 1 << 62:
                blocked[-1][1] = w.now

        def check():
            text = w.text(EVENTS)
            for m in re.finditer(r"\[(\d+) ms\] (OPEN GATE|FACTORY) \(button\): .* in (\d+) ms", text):
                at = (int(m[1]) - int(m[3])) * 1000
                assert any(a <= at - 1.35e6 and b >= at - .25e6 for a, b in presses), ("a change without a whole press", m[0], story)
                assert m[2] == "FACTORY" or not any(a <= at - 2.6e6 and b >= at for a, b in blocked), ("OPENGATE.OFF was on the card", m[0], story)
            cut = len(re.findall(r"rc=-15|cause=-2 ", text))
            assert w.movie_writes <= 7 * cut and w.off_writes <= 7 * cut, (w.movie_writes, w.off_writes, cut, story)
            for a, b in filmed:
                assert any(a <= t <= b + 15e6 for t in warnings(w)), ("half a picture while filming, and no light", a / 1e6, b / 1e6, story)
            assert not jump_without_code(w), story
            bad = [x for x in w.flash_modes if x[0] in (E.MOVIE, E.OFF) and x[1] == "create" and "og_attempt" in x[2]]
            assert not bad, ("a crash note while filming or going off", bad, story)

        def film(seconds):
            nonlocal dial
            dial = E.MOVIE
            if w.sysmode != E.MOVIE:                           # otherwise it has been filming, and telling, for longer
                film.since = w.now
            w.mode(dial)
            a = film.since
            w.wait(seconds / 2)
            half = w.state() == "mixed" and not only_the_raw_buffer(w)
            w.wait(seconds / 2)
            half = half and w.state() == "mixed" and not only_the_raw_buffer(w)
            if half and seconds >= 1.5:
                filmed.append((a, w.now))

        for _ in range(26):
            do = rnd.choices(("press", "dial", "film", "switch", "card", "file", "cable", "battery"), (30, 12, 16, 14, 6, 6, 5, 0 if faulty or in_ram else 4))[0]
            say(do)
            if do == "press":
                key(1)
                w.wait(rnd.choice((.2, .7, 1.0, 1.3, 1.7, 2.0, 3.0, 6.0)))
                if rnd.random() < .8:
                    key(0)
            elif do == "dial":
                dial = rnd.choice((E.PHOTO, E.PHOTO, E.MOVIE))
                if dial == E.MOVIE != w.sysmode:
                    film.since = w.now
                w.mode(dial)
            elif do == "film":
                film(rnd.choice((.6, 1.5, 2, 4, 9)))
                if rnd.random() < .8:
                    dial = E.PHOTO
                    w.mode(dial)
            elif do == "switch":
                dial = rnd.choice((E.PHOTO, E.PHOTO, E.MOVIE))
                w.power_switch(dial, rnd.uniform(.4, 2.5), rnd.uniform(1.5, 5))
                film.since = w.now
                if dial == E.MOVIE:
                    film(rnd.choice((2, 5)))
            elif do == "card":
                w.card = not w.card
            elif do == "file":
                off_file(OFF_FILE not in w.card_files)
            elif do == "cable":
                w.mode(E.USB)
                w.wait(rnd.uniform(.5, 6))
                w.mode(dial)
                film.since = w.now
            elif do == "battery":
                key(0)
                dial = E.PHOTO
                w.mode(dial)
                w.wait(48)                                     # the last change, a put back by itself after it, and its 20 s
                check()
                assert marks(w) == [], (marks(w), story)
                w.card = True
                w.battery_out()
                w.movie_writes = w.off_writes = 0
                filmed.clear()
                w.wait(rnd.uniform(3, 14))
            watch_card()
            w.wait(rnd.choice((.05, .2, .5, 1, 1, 2, 3, 3.2, 5, 11)))
            say("...", w.state())
        on["faults"] = False
        key(0)
        w.card = True
        off_file(False)
        watch_card()
        w.mode(E.PHOTO)
        w.wait(50)
        check()
        was = w.state()
        assert was in ("factory", "open gate") or only_the_raw_buffer(w), (was, story, w.text(EVENTS)[-900:])
        assert (DAEMON in w.files) != in_ram and len(w.running()) == 1 and marks(w) == [], (marks(w), story)
        assert not in_ram or w.flash_log == [], (w.flash_log, story)
        key(1)
        w.wait(2)
        key(0)
        w.wait(22)
        assert w.state() == ("open gate" if was != "open gate" else "factory") or only_the_raw_buffer(w), (was, w.state(), story, w.text(EVENTS)[-600:])
        check()
        w.clean()


def copy_failures(job):
    """The copy device fails, the mode dial moves, or the power switch goes off and on, in the middle of a change."""
    rate, at, on, what = job
    with Cam(rate) as w:
        w.usb(so(rate, "ramtest"))
        w.wait(5)
        if not on:
            w.hold(2)
            w.wait(6)                                            # past the look it takes three seconds after a change
        was = w.state()
        start = w.dma

        def fault(n, _way, _a):
            if n == start + at:
                if what in ("movie", "sq"):
                    w.mode(E.MOVIE if what == "movie" else E.SQ)
                if what == "switch":                             # switched off in the middle of a change
                    w.mode(E.OFF)
                return what != "dma"
            return True
        w.on_dma = fault
        w.key(1)
        w.wait(2)
        assert w.dma > start
        w.on_dma = None                                          # the change is over: what is read later is not under test here
        w.key(0)
        w.wait(3)
        if what == "switch":
            w.power_switch(E.PHOTO, 1, 5)
            w.wait(8)
            assert w.off_writes <= 7, (job, w.off_writes)
        s = w.state()
        if what in ("movie", "sq") and w.movie_writes is not None and "rc=-15" in w.text(EVENTS):
            # it stopped there. At most the one operation in hand was finished (the record is the longest: 368 bytes, on this camera 7 copies)
            assert w.movie_writes <= 7, (job, w.movie_writes)
            n, m = len(w.leds), w.movie_writes
            w.wait(8)
            assert w.movie_writes == m and w.state() == s and (what == "sq" or len(w.leds) > n + 12), "while filming it only warns"
            w.on_dma = None
            w.mode(E.PHOTO)
            w.wait(6)
            s = w.state()
            assert s == "factory", (job, s)
        if s == "mixed" and "raw_pending=1" in w.text(EVENTS):   # the last look at the raw buffer failed: it goes back ten seconds later
            w.wait(14)
            s = w.state()
        assert s != "mixed", (job, s)
        assert what == "switch" or "rc=-15" in w.text(EVENTS) or f"failed={int(s == was)}" in w.text(STATUS), (job, s, w.text(STATUS), w.text(EVENTS))
        w.on_dma = None
        w.mode(E.PHOTO)
        w.wait(5)
        w.hold(2)
        w.wait(3)
        assert w.state() != s and w.state() != "mixed", "and it works afterwards"
        w.clean()


def locked_once_before_sony(w):
    """Every copy that ran locked all of itself in memory, MCL_CURRENT, before it loaded any of Sony's libraries."""
    assert w.mlocks and all(m[1] == 1 and not m[2] for m in w.mlocks), w.mlocks


def ram_test_looks_only(rate):
    """In a RAM test the program is not installed: it lists /setting as the installed one does, says once what it saw, and goes on."""
    with Cam(rate) as w:
        r = w.usb(so(rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
        w.wait(60)
        e = w.text(EVENTS)
        assert len(w.running()) == 1 and e.count("listing of /setting") == 1 and "this program not in it" in e and w.listings >= 25, (w.listings, e[-400:])
        locked_once_before_sony(w)


def half_press_within(rate):
    """The version whose own program gives the half press on every way from photo to movie with open gate on, twice, down and up again: 0.6 s
    after the change the first time after going on, 0.5 s the others, and once more 1.2 s after it came up (in S&Q the first one only closes
    the dial); and it writes down how it went. Never with open gate off, never from elsewhere than photo, not if a button moved first or if he has the shutter or the
    recording button down. What went down always comes up, and the open gate goes on as always."""
    def button(w, code, seconds=.2, up=True):
        for v in (1, 0)[:1 + up]:
            for a in w.key_entries(code):
                w.im_put(a + 0x14, struct.pack("<I", v))
            w.wait(seconds if v else .1)

    def movie(w, seconds=4.0):                                  # photo to movie, and what was asked for: (ms after, down or up)
        n, t = len(w.presses), w.now
        w.mode(E.MOVIE)
        w.wait(seconds)
        return [((a - t) // 1000, v) for a, v, _ in w.presses[n:]]

    def photo(w):
        w.mode(E.PHOTO)
        w.wait(4)

    with Cam(rate) as w:
        node, at = E.NODE + 0x1000, E.KEYS + 0x4000              # the camera's own buttons, in a second list: three read 1 all the time
        for i, (k, s) in enumerate(((0x1, 1), (0x1AB, 0), (0x1F0, 0), (0x1F1, 0x7FFFFFFF), (0x1F1, 0x7FFFFFFF), (0x47, 1), (0x4C, 1), (0x6000001, 0x7FFFFFFF), (0x71C9, 1))):
            w.im_put(at + i * 0x50, struct.pack("<II", 0, k) + bytes(12) + struct.pack("<I", s) + bytes(0x38))
        w.im_put(node, struct.pack("<Q", 0) + bytes(0x38) + struct.pack("<IIQ", 9, 0, at))
        w.im_put(E.NODE, struct.pack("<Q", node))
        assert "OUTCOME: RAMTEST_LAUNCHED" in w.usb(so(rate, "ramtest"))
        w.wait(5)
        assert movie(w) == [], "open gate is off"
        photo(w)
        w.hold(2)
        w.wait_for(lambda: w.state() == "open gate", 4)
        w.wait(1)
        assert w.presses == [] and "half press" not in w.text(EVENTS)
        w.mode(E.MOVIE)                                          # the first one was cut short: the next one is still the first
        w.wait(.3)
        photo(w)
        button(w, 0x1AB, .1)
        assert w.presses == [] and re.search(r"half press 1.1: none, movie mode was left after \d+ ms", w.text(EVENTS)), w.text(EVENTS)[-600:]
        for i, after in enumerate((600, 500, 500, 600, 500), 1):
            if i == 4:                                           # off and on again: the first one again
                for state in ("factory", "open gate"):
                    w.hold(2)
                    w.wait_for(lambda: w.state() == state, 4)
                    w.wait(2)
            got = movie(w, 8)
            assert [v for _, v in got] == [1, 0, 1, 0] and after <= got[0][0] <= after + 300, got
            assert all(250 <= got[k + 1][0] - got[k][0] <= 500 for k in (0, 2)) and 1200 <= got[2][0] - got[1][0] <= 1500 and got[3][0] < 3000, got
            for k, ms in ((1, after), (2, 1200)):
                said = re.search(rf"half press {i + 1}\.{k}: rc=0, down after (\d+) ms, taken by the application after \d+, up after \d+", w.text(EVENTS))
                assert said and (ms <= int(said[1]) < ms + 80 or rate == "c300" and k == 1 and 100 <= int(said[1]) <= ms), (ms, w.text(EVENTS)[-600:])
            photo(w)
        for us in (1, 21000, 60000, 200000):                     # the application may take longer to have a press in its table
            w.press_us = us
            got = movie(w, 5)
            assert [v for _, v in got] == [1, 0, 1, 0], (us, got, w.text(EVENTS)[-600:])
            photo(w)
        w.press_us = 25000
        n = len(w.presses)
        for code in (0x1AB, 0x1F0, 0x1F1, 0x66, 0x6000001):      # the menu, recording, his own half press, C1, the screen: he goes first
            w.mode(E.MOVIE)
            w.wait(.25)
            button(w, code, .1)
            w.wait(3)
            photo(w)
        for code in (0x1F0, 0x1F1):                              # down since before the change
            button(w, code, .1, up=False)
            assert movie(w) == []
            for a in w.key_entries(code):
                w.im_put(a + 0x14, struct.pack("<I", 0))
            photo(w)
        assert len(w.presses) == n and len(re.findall(r"half press(?: \d+\.1)?: none, button 0x0*(1ab|1f0|1f1|66|6000001) came first", w.text(EVENTS))) == 7, w.text(EVENTS)[-900:]
        for code in (0x1AB, 0x1F0, 0x1F1, 0x66, 0x6000001):      # between the two: the second is not given
            n = len(w.presses)
            w.mode(E.MOVIE)
            w.wait_for(lambda: len(w.presses) == n + 2, 3)
            w.wait(.4)
            button(w, code, .1)
            w.wait(3)
            assert [v for _, v, _ in w.presses[n:]] == [1, 0], hex(code)
            photo(w)
        assert len(re.findall(r"half press \d+\.2: none, button 0x0*(1ab|1f0|1f1|66|6000001) came first", w.text(EVENTS))) == 5, w.text(EVENTS)[-900:]
        n = len(w.presses)
        w.mode(E.MOVIE)                                          # movie is left between the two: the second is not given either
        w.wait_for(lambda: len(w.presses) == n + 2, 3)
        w.wait(.4)
        photo(w)
        assert [v for _, v, _ in w.presses[n:]] == [1, 0] and re.search(r"half press \d+\.2: none, movie mode was left", w.text(EVENTS)), w.text(EVENTS)[-600:]
        n = len(w.presses)
        w.mode(E.MOVIE)                                          # what is not a button may move as it likes
        w.wait(.25)
        button(w, 0x71C9, .1)
        w.wait(3)
        assert [v for _, v, _ in w.presses[n:]] == [1, 0, 1, 0]
        w.mode(E.USB)                                            # the cable, and back to movie: not from photo
        w.wait(3)
        assert movie(w) == []
        photo(w)
        n = len(w.presses)
        w.mode(E.MOVIE)                                          # a look at movie and back
        w.wait(.3)
        photo(w)
        assert len(w.presses) == n
        w.mode(E.MOVIE)                                          # back to photo with it down: up at once
        w.wait_for(lambda: len(w.presses) == n + 1, 4)
        w.mode(E.PHOTO)
        w.wait(.2)
        assert [v for _, v, _ in w.presses[n:]] == [1, 0] and all(struct.unpack("<I", w.im_read(a + 0x14, 4))[0] == 0 for a in w.key_entries(0x1F1))
        w.wait(4)
        w.on_press = lambda: False                               # a message not taken: down, then nothing to bring up; up, again until it is
        assert movie(w) == [] and ": rc=-2, " in w.text(EVENTS)
        photo(w)
        tries = []

        def up_fails():
            tries.append(w.now)
            return False if len(tries) in (2, 3) else None
        w.on_press = up_fails
        assert [v for _, v in movie(w)] == [1, 0, 1, 0] and len(tries) == 6, tries
        w.on_press = None
        photo(w)
        n, was = len(w.presses), w.im_read(E.NODE + 0x40, 4)     # the table cannot be read, or is being made again: nothing
        w.im_put(E.NODE + 0x48, struct.pack("<Q", 0x7F0000000000))
        assert movie(w) == [] and "the buttons cannot be read" in w.text(EVENTS)
        w.im_put(E.NODE + 0x48, struct.pack("<Q", E.KEYS))
        photo(w)
        assert was == w.im_read(E.NODE + 0x40, 4) and w.state() == "open gate" and len(w.presses) == n
        w.hold(2)                                                # and the open gate is as in the other versions
        w.wait_for(lambda: w.state() == "factory", 4)
        w.wait(2)
        assert movie(w) == [], "off again"
        photo(w)
        w.hold(2)
        w.wait_for(lambda: w.state() == "open gate", 4)
        w.wait(1)
        w.mode(E.MOVIE)                                          # told to stop with it down: up first
        w.wait_for(lambda: len(w.presses) == n + 1, 4)
        w.running()[0].pending = 15
        w.wait(1)
        assert [v for _, v, _ in w.presses[n:]] == [1, 0]
        photo(w)
        w.wait(12)
        assert w.state() == "factory" and w.running() == [] and w.movie_writes == 0 and w.flash_log == [], w.text(EVENTS)[-600:]
        w.clean()

KEY_AB, KEY_REC, KEY_TOUCH, KEY_DIAL = 0x1AB, 0x1F0, 0x6000001, 0x71C9


def with_buttons(w):
    """The camera's own buttons, in a second list. Gives back what sets one of them, by its place."""
    node, at = E.NODE + 0x1000, E.KEYS + 0x4000
    table = [(0x1, 1), (KEY_AB, 0), (KEY_REC, 0), (0x1F1, 0x7FFFFFFF), (0x1F1, 0x7FFFFFFF), (0x47, 1), (KEY_TOUCH, 0x7FFFFFFF), (0x18000001, 5), (0x71BC, 0), (KEY_DIAL, 1)]
    for i, (k, s) in enumerate(table):
        w.im_put(at + i * 0x50, struct.pack("<II", 0, k) + bytes(12) + struct.pack("<I", s) + bytes(0x38))
    w.im_put(node, struct.pack("<Q", 0) + bytes(0x38) + struct.pack("<IIQ", len(table), 0, at))
    w.im_put(E.NODE, struct.pack("<Q", node))
    w.dial_entry(1)
    return lambda code, v: w.im_put(at + [k for k, _ in table].index(code) * 0x50 + 0x14, struct.pack("<I", v))


class Whole(Cam):
    """c300 from the RAM disk with open gate on, and the ways a rate changes on the camera."""

    hand = None                                                  # where the owner has the dial: photo mode, or movie mode, which is also that of S&Q
    sq = False

    def mode(self, v):
        if v in (E.PHOTO, E.MOVIE) and v != self.hand:
            self.hand = v
            self.dial_entry(1 if v == E.PHOTO else 3 if self.sq else 2)
        super().mode(v)

    def turns(self, since=0):
        return [v for _, v in self.dials[since:]]

    def begin(self, on=True):
        self.set = with_buttons(self)
        r = self.usb(so(self.rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
        self.wait(5)
        if on:
            self.gate("open gate")
        return self

    def gate(self, want):
        self.hold(2)
        self.wait_for(lambda: self.state() == want, 4)
        assert self.state() == want, (self.state(), self.text(EVENTS)[-600:])
        self.wait(4)

    def tap(self, code, seconds=.15):
        self.set(code, 1)
        self.wait(seconds)
        self.set(code, 0x7FFFFFFF if code == KEY_TOUCH else 0)

    def menu(self, sensor, seconds=0.0):
        """Another rate, chosen with the finger: the sensor follows."""
        self.tap(KEY_TOUCH)
        self.wait(.3)
        self.movie_sensor = sensor
        self.sensor(sensor)
        self.wait(seconds)

    def lever(self, sensor, seconds=0.0):
        """Between movie and S&Q: the mode of the application stays, and the dial goes from 2 to 3 or back (seen on the camera on 22-Dec)."""
        self.sq = not self.sq
        self.dial_entry(3 if self.sq else 2)
        self.wait(.1)
        self.movie_sensor = sensor
        self.sensor(sensor)
        self.wait(seconds)

    def said(self, text):
        return self.text(EVENTS).count(text)

OTHERS = (0x7E2, 0x7E0, 0xBC0, 0xB20, 0xAE0, 0xAA0, 0x27E2)     # 4K at 119.88p, waiting and recording; HD at 24, 60, 120; S&Q in HD at 240; with stabilisation


def aside_and_back(rate):
    """In movie mode with open gate on, the menu goes to 4K at 119.88p or to HD: what every rate shares goes back to factory at once, the
    screen and the lamp say so, and the rest stays. On the way back it is there again. The sensor's side is never touched."""
    with Whole(rate) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        assert w.state() == "open gate" and w.movie_writes == 0 and [v for _, v, _ in w.presses] == [1, 0, 1, 0]
        n = len(w.presses)
        writes = []
        for k, other in enumerate(OTHERS):
            w.leds.clear()
            w.menu(other)
            t = w.now
            w.wait_for(lambda: w.state() == "aside", 3)
            took = (w.now - t) / 1e3
            assert w.state() == "aside" and 350 < took < 1100, (hex(other), took, w.text(EVENTS)[-600:])       # from the menu it waits 0.6 s, no more
            w.wait_for(lambda: w.shown() == "NORMAL 16:9", 6)
            assert w.shown() == "NORMAL 16:9" and w.sysmode == E.MOVIE, w.text(EVENTS)[-500:]
            w.wait(4)
            assert w.turns() == [1, 2] * (2 * k + 1) and len(w.presses) == n + 4 * k, (w.dials, w.presses[n:])       # by way of photo mode, once
            assert w.shown() == "" and [x[2] for x in w.leds].count(1) == 4, (w.shown(), w.leds)       # one blink of the four lamps, and the text goes
            writes.append(w.movie_writes)
            w.tap(KEY_REC)                                      # it records there, as from the factory
            w.wait(20)
            w.tap(KEY_REC)
            w.wait(2)
            assert w.state() == "aside" and w.movie_writes == writes[-1], "nothing is written while it stays"
            back = (0x8C0, 0x820, 0x28C0, 0x2820)[k % 4]
            w.leds.clear()
            w.menu(back)
            t = w.now
            w.wait_for(lambda: w.state() == "open gate", 3)
            assert w.state() == "open gate" and (w.now - t) / 1e3 < 1500, (hex(back), w.text(EVENTS)[-600:])
            w.wait_for(lambda: w.shown() == "OPEN GATE 4224", 9)
            assert w.shown() == "OPEN GATE 4224" and w.sysmode == E.MOVIE
            w.wait(4)
            assert w.shown() == "" and [x[2] for x in w.leds].count(1) == 8
            assert w.turns() == [1, 2] * (2 * k + 2) and [v for _, v, _ in w.presses[n + 4 * k:]] == [1, 0, 1, 0], (w.dials, w.presses[n:])       # it comes from photo mode, so the half press too
        w.wait_for(lambda: "shared_parts=open gate" in w.text(STATUS), 8)       # written again every so many turns of the main loop, and it has been waiting
        w.menu(0xBC0, 8)
        d = len(w.dials)
        w.menu(0xB20, 8)                                         # from one of them to another: nothing to do, nothing said
        assert w.said("shared parts") == 2 * len(OTHERS) + 1 and len(w.dials) == d
        w.menu(0x820, 9)
        assert w.state() == "open gate"
        k, m = w.said("shared parts"), w.movie_writes            # with the menu open the sensor goes by 0x7e2 for a moment, as on 22-Dec: nothing is written
        for moment in (.05, .2, .35):
            w.menu(0x7E2, moment)
            w.movie_sensor = 0x820
            w.sensor(0x820)
            w.wait(9)
        assert w.said("shared parts") == k and w.movie_writes == m and w.state() == "open gate", w.text(EVENTS)[-900:]
        w.mode(E.PHOTO)
        w.wait(4)
        assert w.state() == "open gate" and w.running() and w.flash_log == []
        w.gate("factory")
        w.menu(0x7E2)                                            # off: it looks at nothing
        k, m = w.said("sensor 0x"), w.movie_writes
        w.mode(E.MOVIE)
        w.wait(6)
        assert w.said("sensor 0x") == k and w.movie_writes == m and w.state() == "factory"
        w.mode(E.PHOTO)
        w.wait(3)
        w.clean()


def aside_from_photo(rate):
    """Movie mode is entered at one of those rates: set aside before anybody can record, and put there again in photo mode, whose own ways
    out all work from there: the button, the program's stop, the cable, the power switch, the application starting again."""
    with Whole(rate) as w:
        w.begin()
        w.movie_sensor = 0x7E2
        for k in range(3):
            n = len(w.presses)
            w.mode(E.MOVIE)
            t = w.now
            w.wait_for(lambda: w.state() == "aside", 3)
            assert w.state() == "aside" and (w.now - t) / 1e3 < 450, ((w.now - t) / 1e3, w.text(EVENTS)[-600:])
            w.wait(5)
            assert len(w.presses) == n, "there is nothing purple to clear in 16:9"
            w.mode(E.PHOTO)
            w.wait_for(lambda: w.state() == "open gate", 4)
            assert w.state() == "open gate", w.text(EVENTS)[-600:]
            w.wait(3)
            assert w.shown() == ""
        w.mode(E.MOVIE)
        w.wait(4)
        w.mode(E.PHOTO)                                          # the button at once, before they are back
        w.wait(.1)
        w.key(1)
        w.wait_for(lambda: w.state() == "factory", 6)
        w.key(0)
        assert w.state() == "factory", w.text(EVENTS)[-600:]
        w.wait(4)
        w.gate("open gate")
        w.mode(E.MOVIE)
        w.wait(4)
        assert w.state() == "aside"
        w.mode(E.USB)                                            # the cable, and movie again
        w.wait(4)
        assert w.state() == "aside"
        w.mode(E.MOVIE)
        w.wait(4)
        assert w.state() == "aside"
        for after, factory in ((E.PHOTO, True), (E.MOVIE, False)):       # off and on: the coprocessor is at factory, and the rest goes too
            w.power_switch(after, 1, 5)
            w.wait(8)
            assert w.off_writes == 0
            if after == E.MOVIE:
                w.mode(E.PHOTO)
                w.wait(8)
            assert w.state() == "factory", (after, w.state(), w.text(EVENTS)[-900:])
            w.gate("open gate")
            w.mode(E.MOVIE)
            w.wait(4)
            assert w.state() == "aside"
        w.running()[0].pending = 15                              # told to stop there: it waits for photo mode, puts all of it back and goes
        w.wait(3)
        assert len(w.running()) == 1
        w.mode(E.PHOTO)
        w.wait(12)
        assert w.state() == "factory" and w.running() == [] and w.flash_log == [], (w.state(), w.text(EVENTS)[-900:])
        w.clean()


def aside_record_first(rate):
    """The recording button right after the new rate. Towards 16:9 the program does not wait: as it was, the camera would stop. Towards open
    gate it writes nothing, because the encoder is being opened with the factory's places. And if the change fails three times, it says so."""
    with Whole(rate) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        for k, late in enumerate((0, .1, .25, .45)):
            d = len(w.dials)
            w.menu(0x7E2, late)
            t = w.now
            w.set(KEY_REC, 1)
            w.wait_for(lambda: w.state() == "aside", 2)
            assert w.state() == "aside" and (w.now - t) / 1e3 < 320, (late, (w.now - t) / 1e3, w.text(EVENTS)[-600:])
            w.wait(.2)
            w.set(KEY_REC, 0)
            w.sensor(0x7E0)
            m = w.movie_writes
            w.wait(12)
            w.tap(KEY_REC)
            w.sensor(0x7E2)
            w.wait(3)
            assert w.state() == "aside" and w.movie_writes == m, "nothing during the recording"
            assert w.turns(d) == [] and w.said("by way of photo mode: no, the recording button came first") == k + 1, (w.dials, w.text(EVENTS)[-600:])       # nor photo mode: it would cut it
            w.menu(0x8C0, 9)
            assert w.state() == "open gate" and w.turns(d) == [1, 2]
        w.menu(0x7E2, 8)
        w.menu(0x8C0)                                            # and back: recording at once
        m = w.movie_writes
        w.set(KEY_REC, 1)
        w.wait(.3)
        w.set(KEY_REC, 0)
        w.wait(8)
        assert w.sysmode == E.MOVIE and w.movie_writes == m and w.state() == "aside" and w.said("not touched, the recording button came first") == 1, w.text(EVENTS)[-600:]
        w.mode(E.PHOTO)
        w.wait(5)
        assert w.state() == "open gate"
        w.mode(E.MOVIE)
        w.wait(5)
        w.tap(KEY_REC)                                          # a recording at 23.98p that ended, and then the menu: that button is of before
        w.wait(4)
        w.tap(KEY_REC)
        w.wait(.4)
        w.menu(0x7E2, 8)
        assert w.state() == "aside", w.text(EVENTS)[-600:]
        w.menu(0x8C0, 9)
        assert w.state() == "open gate"
        # it cannot be written: three times, and it says so
        w.on_dma = lambda n, way, a: way == 0                     # nothing lands in the coprocessor, everything can be read
        w.leds.clear()
        w.menu(0x7E2)
        w.wait_for(lambda: w.shown() == "NO REC - FOTO MODE", 8)
        assert w.shown() == "NO REC - FOTO MODE" and w.said("shared parts FACTORY: rc=-9") == 3, w.text(EVENTS)[-900:]
        w.wait(5)
        assert w.said("shared parts FACTORY: rc=-9") == 3 and [x[2] for x in w.leds].count(1) == 20 and w.state() == "open gate"
        w.on_dma = None
        w.mode(E.PHOTO)
        w.wait(4)
        assert w.state() == "open gate"
        w.mode(E.MOVIE)                                          # again from photo: it tries again
        w.wait(4)
        assert w.state() == "aside"
        w.on_dma = lambda n, way, a: way == 0                     # and the way back fails: the button's put back mends it
        w.mode(E.PHOTO)
        w.wait(6)
        assert w.state() == "aside" and w.said("shared parts OPEN GATE: rc=-9") == 3, w.text(EVENTS)[-900:]
        w.on_dma = None
        w.gate("factory")
        w.movie_sensor = 0x8C0
        w.gate("open gate")
        # the mode is left in the middle of a change, either way
        for at in (3, 40, 300, 620):
            for there in (True, False):
                w.movie_sensor = 0x8C0 if there else 0x7E2
                w.mode(E.MOVIE)
                w.wait(5)
                assert w.state() == ("open gate" if there else "aside")
                count = [0]
                real = w.note_write

                def note():
                    real()
                    count[0] += 1
                    if count[0] == at:
                        w.mode(E.PHOTO)
                w.note_write = note
                w.movie_sensor = 0x7E2 if there else 0x8C0
                w.sensor(w.movie_sensor)
                w.wait(5)
                w.note_write = real
                assert w.state() == "open gate" and w.sysmode == E.PHOTO, (at, there, count, w.state(), w.text(EVENTS)[-900:])
        w.gate("factory")
        w.clean()


def back_from_sq_whole(rate):
    """The half press of c300: sooner on the way back from S&Q to 23.98p, none on going there, none from the menu, and also on coming back
    from S&Q at 120, which is another mode of the sensor. The sensor of the camera follows the change of mode a moment later."""
    S24, S60, S120 = 0x8C0, 0x820, 0x7E2
    twice = [1, 0, 1, 0]
    with Whole(rate) as w:
        w.begin()

        def presses(do):
            n, t = len(w.presses), w.now
            do()
            return [((a - t) // 1000, v) for a, v, _ in w.presses[n:]]
        ups = lambda got: [v for _, v in got]
        for lag in (0, .15, .45, .8):                            # from photo: 0.6 s or 0.5 s after the change, or 0.1 s after the sensor's own
            def enter():
                w.mode(E.MOVIE)
                if lag:
                    w.sensor(0x5020)
                    w.wait(lag)
                    w.sensor(S24)
                w.wait(5)
            got = presses(enter)
            assert ups(got) == twice and max(500, lag * 1000) <= got[0][0] <= max(600, lag * 1000 + 100) + 350, (lag, got, w.text(EVENTS)[-500:])
            w.mode(E.PHOTO)
            w.wait(4)
        w.mode(E.MOVIE)
        w.wait(5)
        for _ in range(3):
            assert presses(lambda: w.lever(S60, 5)) == [], "to S&Q, none"
            got = presses(lambda: w.lever(S24, 5))
            assert ups(got) == twice and 350 <= got[0][0] <= 750 and 1200 <= got[2][0] - got[1][0] <= 1500, (got, w.text(EVENTS)[-500:])
            assert presses(lambda: w.lever(S120, 8)) == [] and w.state() == "aside"
            got = presses(lambda: w.lever(S24, 9))               # the shared places first, then photo mode and back, then the press, then the text
            assert ups(got) == twice and 2500 <= got[0][0] <= 5500 and w.state() == "open gate", (got, w.text(EVENTS)[-700:])
        assert presses(lambda: w.lever(S60, 4)) == [] and presses(lambda: w.menu(S24, 4)) == [], "chosen in the menu"
        w.lever(S60, 4)
        for pause in (.1, .3, .6, 1.4):                          # there and back again at once: no press reaches S&Q
            n = len(w.presses)
            w.lever(S24, pause)
            t = w.now
            w.lever(S60, 4)
            late = [a for a, v, _ in w.presses[n:] if v and a > t + 450e3]
            assert not late, (pause, late, w.text(EVENTS)[-500:])
        n = len(w.presses)                                       # the text of the change is cut short if the sensor goes on
        w.lever(S120)
        w.wait_for(lambda: w.shown() == "NORMAL 16:9", 7)
        w.lever(S24)
        t = w.now
        w.wait_for(lambda: w.state() == "open gate", 3)
        assert w.state() == "open gate" and (w.now - t) / 1e3 < 900, ((w.now - t) / 1e3, w.text(EVENTS)[-500:])
        w.wait(9)
        w.mode(E.PHOTO)
        w.wait(4)
        assert w.state() == "open gate"
        w.on_dma = lambda n, way, a: not H.CP and not (E.SENSOR & ~63) <= a <= E.SENSOR       # the sensor's mode cannot be read: the press goes as before
        got = presses(lambda: (w.mode(E.MOVIE), w.wait(6)))
        w.on_dma = None
        assert ups(got) == twice and 1500 <= got[0][0] <= 2100, (got, w.text(EVENTS)[-500:])
        w.mode(E.PHOTO)
        w.wait(3)
        w.gate("factory")
        w.clean()


def by_photo(rate):
    """The rate changes in movie mode between one of open gate's and one of the others: the program turns the dial to photo mode and back by
    message, once, when nobody is using the menu. It never leaves the camera in photo mode with the dial at movie, never cuts a recording,
    and leaves the dial to the owner's hand. If the application does not follow, the screen asks for it."""
    with Whole(rate) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        assert w.dials == []

        def change(sensor):
            w.menu(sensor)
            return len(w.dials), w.now
        for sensor in (0x7E2, 0x8C0, 0xBC0, 0x820):              # both ways: photo within 1.2 s, there for 1.5 s or more, and movie again
            n, t = change(sensor)
            w.wait(8)
            (a, up), (b, down) = w.dials[n:]
            assert (up, down) == (1, 2) and 600 <= (a - t) / 1e3 <= 1200 and 1500 <= (b - a) / 1e3 <= 2300 and w.sysmode == E.MOVIE, (w.dials[n:], t, w.text(EVENTS)[-600:])
        assert w.said("by way of photo mode") == 4 and w.state() == "open gate"
        n, t = change(0x7E2)                                     # the menu is still being used: it waits for the owner
        for _ in range(8):
            w.wait(.5)
            w.tap(KEY_TOUCH, .1)
        assert w.turns(n) == [], "not while somebody is at it"
        t = w.now
        w.wait(5)
        assert w.turns(n) == [1, 2] and 600 <= (w.dials[n][0] - t) / 1e3 <= 1100, (w.dials[n:], t)
        n, _ = change(0x8C0)                                     # and there again before it went: once, for the last one
        w.wait(.3)
        w.menu(0x7E2, .3)
        w.menu(0x8C0, 9)
        assert w.turns(n) == [1, 2] and w.state() == "open gate"
        # the owner's hand, while it is in photo mode
        for wait, back in ((.3, False), (1.2, False), (.3, True)):
            n, _ = change(0x7E2)
            w.wait_for(lambda: w.sysmode == E.PHOTO, 3)
            w.wait(wait)
            w.mode(E.PHOTO)
            if back:
                w.wait(.4)
                w.mode(E.MOVIE)
            w.wait(6)
            assert w.sysmode == w.hand and w.turns(n) == ([1, 2] if back else [1]), (wait, back, w.dials[n:], w.text(EVENTS)[-600:])
            if not back:
                assert w.state() == "open gate" and w.said("the dial was turned to photo mode") >= 1
                w.movie_sensor = 0x8C0
                w.mode(E.MOVIE)
                w.wait(5)
            else:
                w.menu(0x8C0, 9)
        # S&Q, which is the dial's 3. Turned there from movie mode at 119.88p, the camera does it all by itself (C6862): only the text
        w.menu(0x7E2, 9)
        for k in range(2):
            n, p = len(w.dials), len(w.presses)
            w.lever(0x820)
            w.wait_for(lambda: w.shown() != "", 4)
            assert w.shown() == "OPEN GATE 4224" and w.said("no need, the dial was turned to S&Q") == k + 1, (w.shown(), w.text(EVENTS)[-600:])
            w.wait(6)
            assert w.turns(n) == [] and len(w.presses) == p and w.state() == "open gate" and w.shown() == ""
            w.menu(0xAE0, 9)                                     # another rate chosen in S&Q's menu: photo mode, and S&Q again
            assert w.turns(n) == [1, 3] and w.sysmode == E.MOVIE and w.state() == "aside" and len(w.presses) == p, (w.dials[n:], w.text(EVENTS)[-600:])
            w.menu(0x820, 9)
            assert w.turns(n) == [1, 3] * 2 and w.state() == "open gate" and [v for _, v, _ in w.presses[p:]] == [1, 0, 1, 0], (w.dials[n:], w.presses[p:])
            w.lever(0x7E2, 9)                                    # back to movie mode, where the menu still has 119.88p
            assert w.turns(n) == [1, 3, 1, 3, 1, 2] and w.state() == "aside"
        n = len(w.dials)                                         # and turned to S&Q at 120
        w.menu(0x820, 9)
        w.lever(0xAE0, 9)
        assert w.turns(n) == [1, 2, 1, 3] and w.state() == "aside" and "S&Q again" in w.text(EVENTS)
        for sens in (0x820, 0x7E2):                              # the owner turns it between S&Q and movie mode while it is in photo mode
            n = len(w.dials)
            w.menu(sens)
            w.wait_for(lambda: w.sysmode == E.PHOTO, 3)
            w.wait(.3)
            w.sq = not w.sq
            w.dial_entry(3 if w.sq else 2)
            w.wait(8)
            assert w.turns(n) == [1, 3 if w.sq else 2] and w.sysmode == E.MOVIE, (w.dials[n:], w.text(EVENTS)[-600:])
        assert w.sq
        w.lever(0x8C0, 9)
        assert w.state() == "open gate" and not w.sq and w.shown() == ""
        # a message that is not taken: the first one, and nothing happens; the way back, again until it is
        w.on_dial = lambda v: False
        n, _ = change(0x7E2)
        w.wait(8)
        assert w.turns(n) == [] and w.sysmode == E.MOVIE and "rc=-2" in w.text(EVENTS)
        fails = []
        w.on_dial = lambda v: False if v == 2 and not fails.append(1) and len(fails) <= 5 else None
        n, _ = change(0x8C0)
        w.wait(9)
        assert w.turns(n) == [1, 2] and len(fails) == 6 and w.sysmode == E.MOVIE, (w.dials[n:], fails)
        w.on_dial = lambda v: "deaf" if v == 2 and w.turns().count(2) == two else None       # taken once and not followed: asked for again
        two, n = w.turns().count(2), len(w.dials)
        w.menu(0x7E2, 12)
        assert w.turns(n) == [1, 2, 2] and w.sysmode == E.MOVIE, (w.dials[n:], w.text(EVENTS)[-600:])
        w.on_dial = None
        # going off, and the cable, in the middle
        n, _ = change(0x8C0)
        w.wait_for(lambda: w.sysmode == E.PHOTO, 3)
        w.power_switch(E.MOVIE, 1, 5)
        w.wait(6)
        assert w.turns(n) == [1] and w.sysmode == E.MOVIE and w.off_writes == 0, (w.dials[n:], w.text(EVENTS)[-900:])
        w.mode(E.PHOTO)
        w.wait(8)
        w.gate("open gate")
        w.mode(E.MOVIE)
        w.wait(5)
        n, _ = change(0x7E2)
        w.wait_for(lambda: w.sysmode == E.PHOTO, 3)
        w.wait(.2)
        w.mode(E.USB)
        w.wait(3)
        assert w.turns(n)[:2] == [1, 2]
        w.mode(E.MOVIE)
        w.wait(8)
        assert w.sysmode == E.MOVIE and w.state() == "aside"
        w.mode(E.PHOTO)
        w.wait(6)
        w.movie_sensor = 0x8C0
        w.mode(E.MOVIE)
        w.wait(5)
        # told to stop in the middle: the dial is told where it is first
        n, _ = change(0x7E2)
        w.wait_for(lambda: w.sysmode == E.PHOTO, 3)
        w.running()[0].pending = 15
        w.wait(3)
        assert w.turns(n) == [1, 2] and w.sysmode == E.MOVIE
        w.mode(E.PHOTO)
        w.wait(12)
        assert w.state() == "factory" and w.running() == [] and w.flash_log == [], (w.state(), w.text(EVENTS)[-900:])
        w.clean()
    for blind in (False, True):                                  # the application does not follow; and its table without the dial
        with Whole(rate) as w:
            w.begin()
            w.mode(E.MOVIE)
            w.wait(5)
            w.on_dial = lambda v: "deaf"
            if blind:
                for a in list(w.key_entries(0x71C9)):
                    w.im_put(a + 4, struct.pack("<I", 0x71CA))
            for k, sensor in enumerate((0x7E2, 0x8C0, 0x7E2)):
                w.menu(sensor)
                w.wait_for(lambda: w.shown() == "FOTO MODE", 6)
                w.wait(6)
                assert w.shown() == "" and w.sysmode == E.MOVIE and w.turns() == ([] if blind else [1, 2]), (blind, k, w.dials, w.text(EVENTS)[-600:])
                assert w.state() == ("open gate" if sensor == 0x8C0 else "aside")
            w.mode(E.PHOTO)
            w.wait(5)
            w.gate("factory")
            n = len(w.dials)
            w.movie_sensor = 0x8C0
            w.mode(E.MOVIE)                                      # and never without open gate
            w.wait(4)
            w.menu(0x7E2, 6)
            assert len(w.dials) == n and w.shown() == ""
            w.mode(E.PHOTO)
            w.wait(4)
            w.clean()


def random_rates_with_temps(seed):
    """The same with the temperatures of the program on the screen all the while, hidden and shown again when the button is held in movie mode:
    neither gets in the other's way, and they never write to the coprocessor."""
    random_rates(seed, temps=True)


def random_rates(seed, temps=False):
    """Any use of the rates, the dial, the button, the recording button, the cable and the power switch, with copies that fail now and then. The
    encoder side is never written once the recording button was down in the new mode; in the end either picture is whole and the button works."""
    rnd = random.Random(seed)
    with Whole("c300") as w:
        if temps:
            w.temperatures()
        w.begin()
        story, on = [], {"faults": seed % 3 == 0}
        assert len(w.temps()) == temps

        def dma(_n, way, _a):
            assert not (way and w.dma_by == "og_temp")
            w.sleep(w.copier, 1360)
            return not (on["faults"] and rnd.random() < 1 / 1500)
        w.on_dma = dma
        for _ in range(30):
            do = rnd.choices(("menu", "lever", "dial", "press", "rec", "cable", "switch"), (30, 25, 20, 8, 10, 3, 4))[0]
            sens = rnd.choice((0x8C0, 0x8C0, 0x820, 0x820, 0x28C0, *OTHERS))
            movie = w.sysmode == E.MOVIE                         # not in the seconds in which the program goes by way of photo mode
            if do in ("menu", "lever") and movie:
                (w.menu if do == "menu" else w.lever)(sens)
            elif do in ("menu", "lever"):
                w.movie_sensor = sens
            elif do == "dial":
                w.mode(E.PHOTO if w.hand == E.MOVIE else E.MOVIE)
            elif do == "press":
                w.hold(rnd.choice((.5, 1.3, 2, 3)))
            elif do == "rec":
                w.tap(KEY_REC, rnd.choice((.1, .3)))
            elif do == "cable":
                w.mode(E.USB)
                w.wait(rnd.uniform(.5, 4))
                w.mode(w.hand)
            else:
                w.power_switch(rnd.choice((E.PHOTO, E.MOVIE)), rnd.uniform(.4, 2.5), rnd.uniform(1.5, 5))
            pause = rnd.choice((.05, .1, .2, .4, .8, 1.5, 3, 6, 9))
            w.wait(pause)
            story.append((round(w.now / 1e6, 1), do, hex(sens), w.sysmode, pause, w.state()))
            quiet = w.text(EVENTS)[-1500:]
            assert pause < 9 or w.sysmode == w.hand, (w.sysmode, w.hand, story, quiet)       # never left in photo mode with the dial at movie, nor the other way round
            if w.sysmode == E.MOVIE and pause >= 6 and not on["faults"] and "not touched, the recording button came first" not in quiet and w.text(EVENTS).rfind("OPEN GATE (button): rc=0") > max(
                    w.text(EVENTS).rfind(x) for x in ("FACTORY (button)", "FACTORY (cleanup)", "back from the power switch", "at factory again")):
                want = "open gate" if w.mem[H.CP][E.SENSOR] == 8 and w.mem[H.CP][E.SENSOR + 1] in (0x20, 0xC0) or w.mem[H.CP][E.SENSOR] == 0x28 else "aside"
                assert w.state() == want, (want, story, w.text(EVENTS)[-1500:])
        on["faults"] = False
        w.mode(E.PHOTO)
        w.wait(45)
        assert w.sysmode == E.PHOTO, story
        assert w.state() in ("factory", "open gate") or only_the_raw_buffer(w), (w.state(), story, w.text(EVENTS)[-1500:])
        was = w.state()
        w.hold(2)
        w.wait(20)
        assert w.state() == ("open gate" if was != "open gate" else "factory") or only_the_raw_buffer(w), (was, w.state(), story, w.text(EVENTS)[-900:])
        if temps:                                               # on the screen, unless the last long press in movie mode hid them
            hidden = w.said("temperatures: hidden") > w.said("temperatures: shown")
            for f in w.fb:                                      # the camera paints its picture anew at every change of mode; the simulated one does not
                f[:] = rnd.randbytes(0x96000)
            w.wait(1.2)
            assert len(w.temps()) == 1 and (strip(w) is None if hidden else (strip(w) or "").startswith("S 55*")), (hidden, story, w.text(EVENTS)[-900:], w.text(THERMO + "_watch.txt")[-900:])
        assert len(w.running()) == 1 and w.off_writes <= 7 and w.flash_log == [], story
        w.clean()

# dial before, dial after, seconds it takes to switch off, seconds it takes to come back
SWITCHES = [(b, a, c, s) for b in (E.PHOTO, E.MOVIE) for a in (E.PHOTO, E.MOVIE) for c in (.4, 2, 4, 8) for s in (.5, 2, 5, 9)]


def call(name, arg):
    try:
        return globals()[name](arg), None
    except BaseException:                                      # noqa: BLE001 - shown by main
        return None, traceback.format_exc()
    finally:
        # A World and its tasks reference each other. Collect the large virtual
        # memories between jobs even when running QEMU in parallel with this suite.
        gc.collect()


def main():
    t0, bad, jobs = time.time(), 0, {}
    with ProcessPoolExecutor(max(1, int(os.environ.get("OG_TEST_WORKERS", "4")))) as ex:
        for f in (ram_test, another_camera_is_refused, power_switch, switch_and_blind, crash_of_the_application, turned_while_it_clears, button_not_readable, planes_stay_in_use, a_press_is_one_press, ram_test_looks_only, half_press_within, aside_and_back, aside_from_photo, aside_record_first, back_from_sq_whole, by_photo, temps_inside):
            jobs[ex.submit(call, f.__name__, "c300")] = f.__name__
        for seed in range(60):
            jobs[ex.submit(call, "random_rates", seed)] = "random_rates"
        for seed in range(100, 140):
            jobs[ex.submit(call, "random_rates_with_temps", seed)] = "random_rates_with_temps"
        for way in (2, 3):
            jobs[ex.submit(call, "thermometer_turns", way)] = "thermometer_turns"
        for at in range(5, 7000, 350):
            for on in (1, 0):
                for what in ("dma", "movie", "sq", "switch"):
                    jobs[ex.submit(call, "copy_failures", ("c300", at, on, what))] = "copy_failures " + what
        for job in SWITCHES:
            jobs[ex.submit(call, "switch_as_it_is", ("c300", *job))] = "switch_as_it_is"
        for seed in range(40):
            jobs[ex.submit(call, "random_use", ("c300", seed, seed % 4 > 1))] = "random_use" + (" with failed reads" if seed % 4 > 1 else "")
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
    print(f"{len(jobs)} runs of the real files, {bad} failed, {time.time() - t0:.0f} s")
    return bad


if __name__ == "__main__":
    sys.exit(main())
