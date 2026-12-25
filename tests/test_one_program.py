# SPDX-License-Identifier: GPL-3.0-or-later
"""t300 (the author's notes), the real file in the simulated camera, set to NTSC and to PAL: each change of rate, of dial and of system that its owner can
make, with the recording button before time, the cable, the power switch and copies that fail.

    .venv/Scripts/python.exe -X utf8 tests/test_one_program.py [01/3]"""
import gc
import os
import random
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor

import emu as E
import host as H
from test_camera import EVENTS, KEY_REC, KEY_TOUCH, Whole, only_the_raw_buffer, strip

S24, S60, WAIT, REC, HD24, HD60, HD120, SQ240 = 0x8C0, 0x820, 0x7E2, 0x7E0, 0xBC0, 0xB20, 0xAE0, 0xAA0
STAB = 0x2000
OG, OG2560, ASIDE = "open gate", "open gate 2560", "aside"
TWICE = [1, 0, 1, 0]


class Camera(Whole):
    """What the picture and the clocks have to be is looked at on every write and at every recording."""

    def __init__(self, pal=False, **more):
        super().__init__("t300", pal=pal, **more)
        self.late, self.bad, self.on_copy = {a for a in self.fast_places(pal)}, [], None
        self.on_dma = self.watch

    @staticmethod
    def fast_places(pal):
        _, fast, ntsc, _, _ = H.all_groups()
        return {a for d, a in (*fast, *(() if pal else ntsc)) if d == H.CP} | {0x25D9FA4 + 0x170 * i + 0x2C for i in (14, 15)}

    def watch(self, n, way, a):
        """The fast set never changes but in photo mode, and with the clocks at another number than the one it changes."""
        moment = self.now - self.mode_at < 10000                # what was under way when the dial left photo mode: the next one is not made
        if way and self.dma_by != "og_temp" and self.sysmode != E.PHOTO and not moment and any(a <= x < a + 64 for x in self.late):
            self.bad.append(("the fast set was written to out of photo mode", hex(a), self.sysmode, self.now))
        if way and not self.pal and self.clock() == 4 and any(a <= x < a + 64 for x in self.late):
            self.bad.append(("the clocks of 120 were changed while in use", hex(a), self.now))
        return self.on_copy(n, way, a) if self.on_copy else None

    def mode(self, v):
        if v != getattr(self, "sysmode", None):
            self.mode_at = self.now
        if self.dial_due and v in (E.PHOTO, E.MOVIE) and v != self.hand:      # a message of the program's is still in the application's queue: the owner's hand comes after it
            self.hand = v
            self.dial_entry(1 if v == E.PHOTO else 3 if self.sq else 2)
            self.dial_due.append((self.dial_due[-1][0] + self.dial_us[1 if v == E.PHOTO else 2], v))
            return
        super().mode(v)

    def sensor(self, mode, clock=None):
        if self.sysmode == E.PHOTO and mode & ~STAB in (S24, S60, WAIT, REC, HD24, HD60, HD120, SQ240):
            return                                              # on its way by photo mode: a rate of movie mode waits until it is back
        super().sensor(mode, clock)

    def clock(self):
        return int.from_bytes(self.mem[H.CP][E.CLOCK:E.CLOCK + 4], "little")

    def sens(self):
        return self.mem[H.CP][E.SENSOR] << 8 | self.mem[H.CP][E.SENSOR + 1]

    def fits(self):
        """Would a recording come out, with the sensor as it is and the picture as the program has it?"""
        s = self.sets()
        if s in ("factory", "mixed"):
            return s == "factory"
        m = self.sens() & ~STAB
        return s[1] == (1 if m in (S24, S60) else 2 if m in (WAIT, REC) and s[0] else 0)

    def clean(self):
        assert not self.bad, self.bad[:3]
        super().clean()

    def tail(self, n=900):
        return self.text(EVENTS)[-n:]


def change(w, do):
    """Does it and waits. The half presses, as (ms after, down or up), and the turns of the dial by message."""
    n, d, t = len(w.presses), len(w.dials), w.now
    do()
    return [((a - t) // 1000, v) for a, v, _ in w.presses[n:]], w.turns(d)


def start(w, sensor, sq=False, clock=None):
    """From photo mode, the dial to movie or S&Q, where the menu has that rate."""
    w.sq, w.movie_sensor = sq, sensor
    w.mode(E.MOVIE)
    if clock is not None:
        w.sensor(sensor, clock)


def ups(got):
    return [v for _, v in got]


def ntsc_every_rate(_):
    """In NTSC: from photo mode to every rate, in movie and S&Q, and what it ends as: the picture, the text, the half press, the way by photo mode."""
    with Camera() as w:
        w.begin()
        assert "the camera is set to NTSC" in w.text(EVENTS) and w.sets() == (0, 1)
        w.wait(4)
        for sq, sensor, want, text, way in ((False, S24, (0, 1), "", []), (False, S60, (0, 1), "", []), (False, WAIT, (0, 0), "NORMAL 16:9", []), (False, HD60, (0, 0), "NORMAL 16:9", []),
                                            (False, S24 | STAB, (0, 1), "", []), (True, S60, (1, 1), "", []), (True, WAIT, (1, 2), "OPEN GATE 2560 96", []), (True, SQ240, (1, 0), "NORMAL 16:9", []),
                                            (True, S24, (1, 1), "NO GRABES: PON SQ 60", []), (False, WAIT, (0, 0), "NORMAL 16:9", [1, 2]), (True, WAIT, (1, 2), "OPEN GATE 2560 96", [1, 3]), (True, WAIT | STAB, (1, 2), "OPEN GATE 2560 96", []),
                                            (False, S60, (1, 1), "", [])):
            seen = set()

            def go():
                start(w, sensor, sq)
                for _ in range(180):
                    w.wait(.05)
                    seen.add(w.shown())
            got, turns = change(w, go)
            at = (sq, hex(sensor), w.sets(), seen, got, turns, w.tail())
            assert w.fits() and w.sysmode == E.MOVIE and turns == way, at
            if is_fast(sensor):
                assert w.sets() == want, at
            else:
                assert w.sets()[1] == want[1], at
            assert (text in seen if text else not {x for x in seen if x not in ("", "OPEN GATE 4224")}), at
            assert ups(got) == (TWICE if want[1] else []), at
            w.mode(E.PHOTO)
            w.wait(5)
            assert w.state() == OG and w.sets() == (int(sq), 1), (at, w.sets())
        w.gate("factory")
        w.clean()


def is_fast(m):
    return m & ~0x2002 == 0x7E0


def ntsc_dial_only(_):
    """S&Q at 120 and movie at 120p are the same mode of the sensor: when the dial goes from one to the other nothing else changes. By way of photo mode
    the clocks and the picture follow it, both ways, as often as wanted. And after two ways that did not do, the screen asks for it."""
    with Camera() as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        w.lever(WAIT, 10)
        assert w.sets() == (1, 2) and w.turns() == [1, 3], (w.sets(), w.dials, w.tail())
        for k in range(3):
            got, turns = change(w, lambda: w.lever(WAIT, 10))
            assert w.sets() == (0, 0) and turns == [1, 2] and got == [] and w.fits(), (w.sets(), turns, got, w.tail())
            got, turns = change(w, lambda: w.lever(WAIT, 10))
            assert w.sets() == (1, 2) and turns == [1, 3] and ups(got) == TWICE and w.fits(), (w.sets(), turns, got, w.tail())
        w.tap(KEY_REC)                                          # recording at 95.9, and the dial goes to movie in the middle: nothing until it ends
        w.sensor(REC)
        w.wait(5)
        d, m, p = len(w.dials), w.movie_writes, len(w.presses)
        w.sq = False
        w.dial_entry(2)
        w.wait(15)
        assert w.turns(d) == [] and w.movie_writes == m and w.sets() == (1, 2) and len(w.presses) == p, (w.turns(d), w.sets(), w.presses[p:], w.tail())
        w.tap(KEY_REC)
        w.sensor(WAIT)
        w.wait(10)
        assert w.turns(d) == [1, 2] and w.sets() == (0, 0), (w.turns(d), w.sets(), w.tail())
        w.on_dial = lambda v: "deaf"                            # the application does not follow
        w.lever(WAIT)
        w.wait_for(lambda: w.shown() == "FOTO MODE", 25)
        w.wait(20)
        assert w.sets() == (0, 0) and w.fits() and w.turns(d)[2:] in ([1, 3], [1, 3, 1, 3]), (w.turns(d), w.sets(), w.tail())
        w.on_dial = None
        w.mode(E.PHOTO)
        w.wait(5)
        assert w.sets() == (1, 1)
        w.mode(E.MOVIE)
        w.wait(8)
        assert w.sets() == (1, 2) and w.fits()
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()


def every_pair(job):
    """From every rate to every other, with the finger or with the lever between movie and S&Q, and recording at the end of each one."""
    pal, lever, half = job
    slow, fast = ((S60, 6), (S60, 8)) if pal else ((S24, 3), (S60, 0), (S60, 2)), ((WAIT, None), (WAIT | STAB, None))
    rates = [*slow, *fast, (HD24, None), (HD120, None)]
    with Camera(pal) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        assert w.sets() == (int(pal), 1)
        n, before = 0, (S24 if not pal else S60, None, False)
        for a in rates[half::2]:
            for b in rates:
                for sensor, clock in (a, b):
                    d, sq = len(w.dials), w.sq
                    (w.lever if lever and n % 2 else w.menu)(sensor)
                    w.sensor(sensor, clock)
                    w.wait(9)
                    at = (n, hex(sensor), clock, before, w.sq, w.sets(), w.turns(d), w.tail(1500))
                    assert w.fits() and w.sysmode == E.MOVIE and len(w.turns(d)) <= 2, at
                    want = 1 if sensor & ~STAB in (S24, S60) else 2 if is_fast(sensor) and (pal or w.sq) else 0
                    assert w.sets()[1] == want and (not is_fast(sensor) or w.sets()[0] == int(pal or w.sq)), at
                    m, x = w.movie_writes, len(w.presses)
                    w.tap(KEY_REC)
                    if is_fast(sensor):
                        w.sensor(REC | sensor & STAB)
                    w.wait(3)
                    w.tap(KEY_REC)
                    w.sensor(sensor, clock)
                    w.wait(1)
                    assert w.movie_writes == m and len(w.presses) == x and w.fits(), ("nothing while it records", w.movie_writes - m, w.presses[x:], w.now, at, w.tail(400))
                    before = hex(sensor), clock, sq
                    n += 1
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()
        return None


def back_from_sq(pal):
    """The half press on the way back from S&Q to movie, whatever the two rates are. At the same mode of the sensor nothing but the dial changes: until now
    there was none. None towards S&Q unless the picture changes, none if a button was pressed, none if it goes back at once."""
    rates = ((S60, 6), (S60, 8)) if pal else ((S24, 3), (S60, 0), (S60, 2))
    with Camera(pal) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)

        def lever(sensor, clock, seconds=5.0):
            w.lever(sensor)
            w.sensor(sensor, clock)
            w.wait(seconds)
        w.sensor(*rates[0])
        for sq in rates:
            for movie in rates:
                was = w.sens()
                got, turns = change(w, lambda: lever(*sq))
                assert ups(got) == (TWICE if sq[0] == S24 != was else []) and turns == [], ("to S&Q", sq, got, turns, w.tail())      # to 23.98p always, as in c300
                got, turns = change(w, lambda: lever(*movie))
                assert ups(got) == TWICE and 250 <= got[0][0] <= 1100 and turns == [], ("back", sq, movie, got, turns, w.tail())
        w.wait(3)
        lever(*rates[1])
        got, _ = change(w, lambda: (lever(*rates[1], .3), w.tap(KEY_TOUCH), w.wait(5)))     # a finger is there first
        assert got == [] and "a button came first" in w.text(EVENTS), (got, w.tail())
        for pause in (.1, .3, .6):                              # there and back at once
            lever(*rates[1], 6)
            n = len(w.presses)
            lever(*rates[1], pause)
            t = w.now
            lever(*rates[1], 4)
            assert not [a for a, v, _ in w.presses[n:] if v and a > t + 450e3], (pause, w.presses[n:], w.tail())
            lever(*rates[1], 6)
        assert w.sq is False or lever(*rates[1], 6) is None
        w.lever(WAIT, 10)                                       # and by way of photo mode, from S&Q at 120 or 100
        assert w.sets() == (1, 2), (w.sq, w.sets(), w.tail())
        got, turns = change(w, lambda: lever(*rates[0], 10))
        assert ups(got) == TWICE and turns == [1, 2] and w.sets()[1] == 1, (got, turns, w.sets(), w.tail())
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()


def pal_every_rate(_):
    """In PAL: 100p and S&Q at 100 have open gate from the button on; between them and 50p or 25p it goes by way of photo mode, with nothing written there."""
    with Camera(True) as w:
        w.begin()
        assert "the camera is set to PAL" in w.text(EVENTS) and w.sets() == (1, 1)
        for sq in (False, True):
            for sensor, want, text in ((S60, 1, ""), (WAIT, 2, "OPEN GATE 2560 100"), (WAIT | STAB, 2, "OPEN GATE 2560 100"), (HD60, 0, "NORMAL 16:9")):
                seen = set()

                def go():
                    start(w, sensor, sq)
                    for _ in range(160):
                        w.wait(.05)
                        seen.add(w.shown())
                got, turns = change(w, go)
                assert w.sets() == (1, want) and turns == [] and ups(got) == (TWICE if want else []) and (not text or text in seen), (sq, hex(sensor), w.sets(), turns, got, seen, w.tail())
                w.mode(E.PHOTO)
                w.wait(5)
                assert w.sets() == (1, 1)
        w.sq = False
        w.movie_sensor = S60
        w.mode(E.MOVIE)
        w.wait(5)
        for k in range(3):
            for sensor, want in ((WAIT, 2), (S60, 1), (HD60, 0), (WAIT, 2), (HD120, 0), (S60, 1)):
                n = len(w.dials)
                w.menu(sensor, 9)
                assert w.sets() == (1, want) and w.turns(n) == [1, 2] and w.fits(), (hex(sensor), w.sets(), w.turns(n), w.tail())
        for sq in (True, False):                                # the same mode in movie and S&Q, and the same picture: nothing to do
            w.menu(WAIT, 9)
            n = len(w.dials)
            m = w.movie_writes
            got, _ = change(w, lambda: w.lever(WAIT, 6))
            assert w.turns(n) == [] and w.movie_writes == m and ups(got) == ([] if sq else TWICE), (sq, got, w.tail())
        w.lever(WAIT, 6)
        w.tap(KEY_REC)
        w.sensor(REC)
        w.wait(4)
        got, _ = change(w, lambda: (w.lever(REC, 12)))           # turned in the middle of a recording: when it is over
        assert got == [], (got, w.tail())
        w.tap(KEY_REC)
        w.movie_sensor = WAIT
        w.sensor(WAIT)
        got, _ = change(w, lambda: w.wait(9))
        assert ups(got) == TWICE, (got, w.tail())
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()


def record_first(pal):
    """The recording button right after a change of rate: before the encoder is opened the picture is what the sensor sends, or it was left as it was."""
    with Camera(pal) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        w.lever(S60, 5)                                         # S&Q, where NTSC has 95.904 too
        w.menu(WAIT, 10)
        assert w.sets() == (1, 2)
        for here, there in ((S60, WAIT), (WAIT, S60), (S60, HD60), (HD60, WAIT), (WAIT, HD60)):
            for late in (0, .1, .25, .45, .9):
                w.menu(here, 10)
                assert w.fits(), (hex(here), w.sets(), w.tail())
                d = len(w.dials)
                w.menu(there, late)
                t = w.now
                w.set(KEY_REC, 1)
                w.wait(.5)
                if w.sysmode == E.PHOTO:                        # it was already on its way by photo mode
                    w.set(KEY_REC, 0)
                    w.wait(9)
                    assert w.fits() and w.sysmode == E.MOVIE, (hex(here), hex(there), late, w.sets(), w.tail())
                    continue
                ok, back = w.fits(), "not touched, the recording button came first" in w.tail(700)
                assert ok or back and w.sets()[1] == 0, (hex(here), hex(there), late, w.sets(), (w.now - t) / 1e3, w.tail())
                w.set(KEY_REC, 0)
                if is_fast(there):
                    w.sensor(REC)
                m = w.movie_writes
                w.wait(6)
                assert w.movie_writes == m and w.turns(d) in ([], [1, 3]) and w.sysmode == E.MOVIE, (hex(here), hex(there), late, w.turns(d), w.tail())
                w.tap(KEY_REC)
                w.sensor(there)
                w.wait(9)
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()


def slow_rates(pal):
    """S&Q at 30 (25 in PAL), whose file comes out purple and short: said on the screen after 1.5 s, and again every 8. Not at 60 (50), nor in movie mode."""
    text, slow, good = ("NO GRABES: PON SQ 50", 8, 6) if pal else ("NO GRABES: PON SQ 60", 2, 0)

    def looks(seconds):
        got = set()
        for _ in range(round(seconds * 20)):
            w.wait(.05)
            got.add(w.shown())
        return got - {""}
    with Camera(pal) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.sensor(S60, slow)
        w.wait(3)
        assert text not in looks(12)
        w.lever(S60)
        w.sensor(S60, slow)
        t = w.now
        w.wait_for(lambda: w.shown() == text, 5)
        assert 1400 <= (w.now - t) / 1e3 <= 2600, (w.now - t) / 1e3
        w.wait_for(lambda: not w.shown(), 5)
        t = w.now
        w.wait_for(lambda: w.shown() == text, 10)
        assert 4000 <= (w.now - t) / 1e3 <= 9000
        w.menu(S60)
        w.sensor(S60, good)
        w.wait(3)
        assert looks(12) == set(), w.tail()
        w.menu(WAIT, 10)
        assert text not in looks(10)
        w.mode(E.PHOTO)
        w.wait(5)
        w.gate("factory")
        w.clean()


def fails_and_leaves(pal):
    """Copies that fail while the sets change, and the mode left in the middle: every time it is one of its states, or a mixture that the next change, photo
    mode or the button puts right; and a recording is never announced as good over a mixture."""
    with Camera(pal) as w:
        w.begin()
        w.mode(E.MOVIE)
        w.wait(5)
        w.lever(S60, 5)
        w.on_copy = lambda n, way, a: way == 0                   # nothing lands in the coprocessor
        w.menu(HD60 if pal else WAIT)                           # from 4224 to 2560 nothing of the coprocessor's changes in PAL
        w.wait_for(lambda: w.shown() in ("NO REC - FOTO MODE", "FOTO MODE"), 40)
        w.wait(3)
        w.on_copy = None
        w.mode(E.PHOTO)
        w.wait(6)
        assert w.sets() == (1, 1), (w.sets(), w.tail())
        w.movie_sensor = WAIT
        w.mode(E.MOVIE)
        w.wait(9)
        assert w.sets() == (1, 2) and w.fits(), (w.sets(), w.tail())
        for at in (1, 3, 40, 200, 460):
            for sensor in (S60, WAIT, HD60, WAIT):
                count, real = [0], w.note_write

                def note():
                    real()
                    count[0] += 1
                    if count[0] == at:
                        w.mode(E.PHOTO)
                w.note_write = note
                w.menu(sensor)
                w.wait(4)
                w.note_write = real
                if w.hand == E.PHOTO:
                    w.wait(6)
                    assert w.state() == OG and w.sysmode == E.PHOTO, (at, hex(sensor), w.sets(), w.tail())
                    w.mode(E.MOVIE)
                w.wait(10)
                assert w.fits() and w.sysmode == E.MOVIE, (at, hex(sensor), w.sets(), w.tail())
        w.menu(WAIT, 9)
        for after in (E.PHOTO, E.MOVIE):                         # the power switch at 120: the coprocessor starts at factory, and the rest goes too
            w.power_switch(after, 1, 5)
            w.wait(9)
            assert w.off_writes == 0
            if after == E.MOVIE:
                w.mode(E.PHOTO)
                w.wait(9)
            assert w.state() == "factory", (after, w.sets(), w.tail())
            w.gate(OG)
            w.mode(E.MOVIE)
            w.wait(9)
            assert w.sets() == (1, 2) and w.fits(), (w.sets(), w.tail())
        w.mode(E.USB)                                            # the cable
        w.wait(4)
        w.mode(E.MOVIE)
        w.wait(8)
        assert w.sets() == (1, 2)
        w.running()[0].pending = 15                              # told to stop: in photo mode it puts all of it back and goes
        w.wait(3)
        assert len(w.running()) == 1
        w.mode(E.PHOTO)
        w.wait(12)
        assert w.state() == "factory" and w.running() == [] and w.flash_log == [], (w.sets(), w.tail())
        w.clean()


def stuck_picture(_):
    """The button in photo mode while the picture of movie mode is still in use: until now the screen said FOTO MODE, where one already is."""
    with Camera() as w:
        w.begin(on=False)
        w.mode(E.MOVIE)
        w.wait(3)
        w.mode(E.PHOTO)
        for m in (w.mem, w.stock, w.new):
            m[H.CP][H.PARENT_FILM + 2] = 1
        w.wait(2)
        w.key(1)
        w.wait_for(lambda: w.shown() == "SAL DE FOTO + REGRESA", 8)
        w.key(0)
        assert w.state() == "factory"
        w.wait(4)
        w.mode(E.MOVIE)
        w.wait(2)
        w.mode(E.PHOTO)
        w.wait(3)
        w.gate(OG)
        w.gate("factory")
        for at in (E.CLOCK, E.CLOCK + 4):                        # and the clocks of 120 still in use, which is not to be seen in photo mode
            w.mem[H.CP][at:at + 4] = b"\4\0\0\0"
            w.key(1)
            w.wait_for(lambda: w.shown() == "SAL DE FOTO + REGRESA", 8)
            w.key(0)
            w.wait(4)
            assert w.state() == "factory" and "the clocks are still at rate number" in w.text(EVENTS)
            w.sensor(0x5020)
        w.gate(OG)
        w.gate("factory")
        w.clean()


def other_system(_):
    """Its memory set to PAL and to NTSC in turn, as after the menu, which starts the camera again: each time the button finds out which."""
    for first in (False, True):
        with Camera(first) as w:
            w.begin()
            assert w.sets() == (int(first), 1)
            w.gate("factory")
            w.clean()


def switched_on_in_movie(pal):
    """Switched off with open gate on, and on again with the dial in movie mode: the coprocessor is at factory and the application's memory is not. Nothing can
    be mended there, so the screen says not to record and where to go; in photo mode it is put back, and that is said as well."""
    for sensor in (S60, WAIT):
        with Camera(pal) as w:
            w.begin()
            w.mode(E.MOVIE)
            w.wait(6)
            w.mode(E.PHOTO)
            w.wait(4)
            w.movie_sensor = sensor
            w.power_switch(E.MOVIE, 1, 4)
            m = w.movie_writes
            w.wait_for(lambda: w.shown() == "NO REC - FOTO MODE", 8)
            w.wait_for(lambda: w.shown() == "", 5)
            w.wait_for(lambda: w.shown() == "NO REC - FOTO MODE", 25)        # and again
            assert w.movie_writes == m, "nothing is written there"
            w.mode(E.PHOTO)
            w.wait_for(lambda: w.shown() == "NORMAL 16:9", 20)
            w.gate("factory")
            w.wait(5)
            w.gate(OG)                                         # it presses the button if it has to
            w.clean()


def quick(pal):
    """How long open gate takes to go on and off, with copies as long as on the camera (this same count gives 10.5 s for c300, and it takes 10.2 to 11.3).
    If large copies are not taken, or one of them fails, it goes as before: slower, and as well."""
    for how in ("taken", "refused", "one fails"):
        with Camera(pal) as w:
            sizes = []

            def copy(_n, way, _a, how=how):
                w.sleep(w.copier, 1360 if w.dma_size == 64 else 2600)       # 4 KB took less than that, with the writing of the file (24-Dec-2026)
                if w.dma_by != "og_temp":
                    sizes.append(w.dma_size)
                assert not way or w.dma_size == 64, "it writes 64 bytes at a time, as always"
                return not (w.dma_size > 64 and (how == "refused" or how == "one fails" and sum(s > 64 for s in sizes) == 40))
            w.on_copy = copy
            w.begin(False)
            for want in ("OPEN GATE", "FACTORY"):
                sizes.clear()
                w.hold(2)
                w.wait(20)
                took = int(w.text(EVENTS).split(f"{want} (button): rc=0")[1].split(" in ")[1].split(" ms")[0])
                assert took < 3000 if how != "refused" else 4000 < took < 12000, (how, want, took, len(sizes))
                assert any(s > 64 for s in sizes), "the table of blocks is copied by pages"
            assert w.state() == "factory"
            w.hold(2)
            w.wait(20)
            assert w.state() == OG
            w.clean()


def random_life(job):
    """Any use of it, in either system, with copies that fail now and then. When it is quiet the picture is what the sensor sends; the fast set is never
    changed out of photo mode nor with its clocks in use; and in the end the button works."""
    pal, seed = job
    rnd = random.Random(seed)
    temps = seed % 4 == 1
    with Camera(pal) as w:
        if temps:
            w.temperatures()
        w.begin()
        story, on = [], {"faults": seed % 3 == 0}

        def dma(_n, way, _a):
            assert not (way and w.dma_by == "og_temp")
            w.sleep(w.copier, 1360)
            return not (on["faults"] and rnd.random() < 1 / 1500)
        w.on_copy = dma
        rates = ((S60, 6), (S60, 8), (S60 | STAB, 6), (WAIT, 9), (WAIT, 9), (WAIT | STAB, 9), (HD60, 6), (SQ240, 10)) if pal else (
            (S24, 3), (S60, 0), (S60, 2), (S24 | STAB, 3), (WAIT, 4), (WAIT, 4), (WAIT | STAB, 4), (HD24, 3), (HD120, 4), (SQ240, 5))
        recording = False

        def applied():                                         # and nothing took it away since: then the screen says so (switched_on_in_movie)
            e = w.text(EVENTS)
            return e.rfind("OPEN GATE (button): rc=0") > max(e.rfind(x) for x in ("FACTORY (button)", "FACTORY (cleanup)", "back from the power switch", "at factory again"))
        for _ in range(32):
            do = rnd.choices(("menu", "lever", "dial", "press", "rec", "cable", "switch"), (28, 28, 20, 6, 12, 3, 3))[0]
            sens, clock = rnd.choice(rates)
            movie = w.sysmode == E.MOVIE
            if recording and do in ("menu", "lever", "dial"):    # the camera does not take them while it records
                do = "rec"
            if do in ("menu", "lever") and movie:
                (w.menu if do == "menu" else w.lever)(sens)
                if w.sysmode == E.MOVIE:                         # not on its way by photo mode by now: there the camera takes no rate of movie mode
                    w.sensor(sens, clock)
            elif do in ("menu", "lever"):
                w.movie_sensor = sens
            elif do == "dial":
                if w.hand == E.PHOTO and rnd.random() < .5:
                    w.sq = not w.sq
                w.mode(E.PHOTO if w.hand == E.MOVIE else E.MOVIE)
            elif do == "press":
                w.hold(rnd.choice((.5, 1.3, 2, 3)))
            elif do == "rec":
                fit = w.fits()
                w.tap(KEY_REC, rnd.choice((.1, .3)))
                if movie and w.sysmode == E.MOVIE and is_fast(w.sens()):
                    recording = not recording
                    w.sensor(w.sens() & ~2 | (0 if recording else 2), w.clock())
                    if recording and pause >= 6 and not on["faults"] and applied():
                        assert fit, (w.sets(), hex(w.sens()), story, w.tail(1500))
            elif do == "cable":
                recording = False
                w.mode(E.USB)
                w.wait(rnd.uniform(.5, 4))
                w.mode(w.hand)
            else:
                recording = False
                w.power_switch(rnd.choice((E.PHOTO, E.MOVIE)), rnd.uniform(.4, 2.5), rnd.uniform(1.5, 5))
            pause = rnd.choice((.05, .1, .2, .4, .8, 1.5, 3, 6, 11))
            w.wait(pause)
            story.append((round(w.now / 1e6, 1), do, hex(sens), w.sq, w.sysmode, pause, w.sets()))
            assert pause < 11 or w.sysmode == w.hand, (w.sysmode, w.hand, story, w.tail(1500))
            e = w.text(EVENTS)
            if w.sysmode == E.MOVIE and pause >= 11 and not on["faults"] and not recording and "not touched, the recording button came first" not in e[-1500:] and applied():
                assert w.fits(), (w.sets(), hex(w.sens()), story, w.tail(1500))
        on["faults"] = False
        w.mode(E.PHOTO)
        w.wait(45)
        assert w.sysmode == E.PHOTO and (w.state() in ("factory", OG) or only_the_raw_buffer(w)), (w.state(), w.sets(), story, w.tail(1500))
        was = w.state()
        w.hold(2)
        w.wait(20)
        assert w.state() == (OG if was != OG else "factory") or only_the_raw_buffer(w), (was, w.state(), story, w.tail())
        assert len(w.running()) == 1 and w.off_writes <= 7 and w.flash_log == [], story
        if temps:
            assert len(w.temps()) == 1
        w.clean()


SCENES = [(f, a) for f, a in ((ntsc_every_rate, (0,)), (ntsc_dial_only, (0,)), (pal_every_rate, (0,)), (stuck_picture, (0,)), (other_system, (0,)),
                              (every_pair, [(pal, lever, half) for pal in (False, True) for lever in (False, True) for half in (0, 1)]),
                              *((f, (False, True)) for f in (back_from_sq, record_first, slow_rates, fails_and_leaves, switched_on_in_movie, quick)))]


def call(name, arg):
    try:
        return globals()[name](arg), None
    except BaseException:                                      # noqa: BLE001 - shown by main
        return None, traceback.format_exc()
    finally:
        gc.collect()


def main(part=None, *only):
    t0, bad = time.time(), 0
    mine, of = ({int(d) for d in part.split("/")[0]}, int(part.split("/")[1])) if part and "/" in part else ({0}, 1)
    names = [x for x in (part, *only) if x and "/" not in x]
    jobs = [(f.__name__, a) for f, args in SCENES for a in args] + [("random_life", (pal, s)) for s in range(100) for pal in (False, True)]
    jobs = [j for i, j in enumerate(jobs) if i % of in mine and (not names or j[0] in names)]
    tally = {}
    with ProcessPoolExecutor(max(1, int(os.environ.get("OG_TEST_WORKERS", "4")))) as ex:
        for (name, a), f in [(j, ex.submit(call, *j)) for j in jobs]:
            _, err = f.result()
            k = tally.setdefault(name, [0, 0])
            k[bool(err)] += 1
            if err:
                bad += 1
                if k[1] <= 2:
                    print(f"FAIL  {name} {a}\n{err[-3500:]}", flush=True)
    for name, (ok, no) in tally.items():
        print("FAIL " if no else "PASS ", name, ok, *(("failed", no) if no else ()))
    print(f"{len(jobs)} runs of t300 in the simulated camera, {bad} failed, {time.time() - t0:.0f} s")
    return bad


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
