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

FROM_RAM, IN_RAM = ("t300",), "/tmp_wbshd/opengated"           # the one whose installer does not carry the program, and where it takes it from

BATTERY = ("SACA LA BATERIA 10 S", "BATERIA OUT 10 S")


def so(rate, mode):
    return (H.ROOT / "dist" / rate / f"libJit_og4224_{mode}.so").read_bytes()


def ours(rate):
    return (H.ROOT / "build" / rate / "opengated_lean").read_bytes()


class Cam(E.World):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def installed(self):                                       # from RAM: tests/test_installer.py has the other
        r = self.usb(so(self.rate, "ramtest"))
        assert "OUTCOME: RAMTEST_LAUNCHED" in r and "!!" not in r, r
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
        assert w.shown() == "OPEN GATE 4224"
        w.key(0)
        w.wait(3)
        assert w.shown() == "", "the text goes away"
        assert [x[2] for x in w.leds].count(1) == 8
        w.mode(E.MOVIE)
        w.hold(3)
        w.wait(120)
        assert w.state() == "open gate" and w.movie_writes == 0
        assert [v for _, v, _ in w.presses] == [1, 0, 1, 0], "the half press, by itself"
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
        assert "OUTCOME: STATUS_CHECK_DONE" in s and ("start-up script: FACTORY" if E.OWN else "start-up script: NOT THE FACTORY ONE") in s and "OPEN GATE (button): rc=0" in s and w.flash_log == []
        assert "41=/dev/usb_function/ep1" in s and "scheduler 2, nice -5" in s, "the log says what was handed down"
        assert "klog" not in s and "open in the" not in s and "/proc/mounts" not in s, "no list of the camera's files, and no kernel log"
        w.battery_out()
        w.wait(5)
        assert w.state() == "factory" and not w.running()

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
        assert w.shown() == ("ERROR: 8" if rate in H.ASIDE else "NO SE PUDO: 8")
        w.key(0)
        w.wait(4)
        assert all(bytes(w.mem[d]) == b for d, b in snap.items())
        files = {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")}
        if rate in H.RAM_ONLY:
            return
        r = w.usb(so(rate, "install"))
        assert "ABORT: the self-check did not pass" in r and "OUTCOME" not in r
        assert {p: bytes(b) for p, b in w.files.items() if not p.startswith("/tmp_wbshd")} == files, "nothing stays"


def left(rate):
    """What a restart of the coprocessor leaves of open gate: the file's side, in the other two memories."""
    return "mixed"


def power_switch(rate):
    with Cam(rate) as w:
        w.installed()
        w.hold(2)
        w.wait(3)
        w.mode(E.MOVIE)
        w.wait(10)
        n = len(w.leds)
        w.power_switch(signal=True)
        assert w.state() == left(rate)
        w.wait(10)
        assert w.state() == left(rate) and w.movie_writes == 0 and len(w.leds) > n + 20, "in movie mode it only warns"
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
            assert w.state() == left(rate) and w.movie_writes == 0 and len(w.leds) > n + 12, f"it must warn: {w.state()}, {len(w.leds) - n}"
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
            assert w.state() == left(rate) and w.movie_writes == 0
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
        w.wait_for(lambda: w.shown() == BATTERY[rate in H.ASIDE], 30)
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
        # the status is written once the warning is over: with the most places to undo, p96's, up to half a second after this
        w.wait_for(lambda: what == "switch" or "rc=-15" in w.text(EVENTS) or f"failed={int(s == was)}" in w.text(STATUS), 2)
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
    the dial); and it writes down how it went. Never with open gate off, never from elsewhere than photo, not if a button moved first or if a finger is on the shutter or the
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
                assert said and (ms <= int(said[1]) < ms + 80 or rate in H.ASIDE and k == 1 and 100 <= int(said[1]) <= ms), (ms, w.text(EVENTS)[-600:])
            photo(w)
        for us in (1, 21000, 60000, 200000):                     # the application may take longer to have a press in its table
            w.press_us = us
            got = movie(w, 5)
            assert [v for _, v in got] == [1, 0, 1, 0], (us, got, w.text(EVENTS)[-600:])
            photo(w)
        w.press_us = 25000
        n = len(w.presses)
        for code in (0x1AB, 0x1F0, 0x1F1, 0x66, 0x6000001):      # the menu, recording, the owner's own half press, C1, the screen: the owner goes first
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
        for f in (ram_test, another_camera_is_refused, power_switch, switch_and_blind, crash_of_the_application, turned_while_it_clears, button_not_readable, planes_stay_in_use, a_press_is_one_press, ram_test_looks_only, half_press_within):
            jobs[ex.submit(call, f.__name__, "t300")] = f.__name__
        for at in range(5, 7000, 350):
            for on in (1, 0):
                for what in ("dma", "movie", "sq", "switch"):
                    jobs[ex.submit(call, "copy_failures", ("t300", at, on, what))] = "copy_failures " + what
        for job in SWITCHES:
            jobs[ex.submit(call, "switch_as_it_is", ("t300", *job))] = "switch_as_it_is"
        for seed in range(40):
            jobs[ex.submit(call, "random_use", ("t300", seed, seed % 4 > 1))] = "random_use" + (" with failed reads" if seed % 4 > 1 else "")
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
