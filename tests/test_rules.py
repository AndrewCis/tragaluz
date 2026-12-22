# SPDX-License-Identifier: GPL-3.0-or-later
"""og_rules.c and og_safety.c, as they are on the camera: when the program may write, and when it removes itself.

    .venv/Scripts/python.exe -X utf8 tests/test_rules.py"""
import ctypes as C
import random
import shutil
import sys
import tempfile
from pathlib import Path

import host as H

NOTHING, APPLY, RESTORE, WARN, REMOVE, EXIT = range(6)
PROCEED, STOCK, GONE = range(3)
OFF, STARTING, PHOTO, MOVIE, USB, NEVER_SEEN = 0, 1, 2, 3, 4, 7


class Cfg(C.Structure):
    _fields_ = [("setting_dir", C.c_char_p), ("ram_dir", C.c_char_p), ("daemon_path", C.c_char_p)]


class Tick(C.Structure):
    _fields_ = [("mode", C.c_uint32)] + [(n, C.c_int) for n in ("key", "late", "woke", "gone", "blind", "card_off", "stop")]


class Rules(C.Structure):
    _fields_ = [("cfg", C.c_void_p)] + [(n, C.c_int) for n in ("inert", "on", "clean_pending", "raw_pending", "raw_tries", "raw_only", "stopping", "by_button",
                                                               "noted", "released", "fails", "told", "refused", "owed")] + [(n, C.c_uint32) for n in ("last_mode", "settle", "hold", "healthy", "wait")]


class Camera:
    """One camera: a settings folder that lasts, a RAM folder that a power-on empties, and the program's rules."""

    def __init__(self, lib, tmp: Path, ram_test=False):
        self.lib, self.set, self.ram = lib, tmp / "setting", tmp / "ram"
        for d in (self.set, self.ram):
            d.mkdir(parents=True)
        self.daemon = self.set / "opengated"
        self.daemon.write_bytes(b"x")
        self.cfg = Cfg(str(self.set).encode(), str(self.ram).encode(), str(self.daemon).encode())
        self.ram_test = ram_test
        self.mode, self.applied, self.left_over, self.rc = 2, False, False, H.OK

    def marks(self):
        return sorted(p.name for p in self.set.glob("og_*"))

    def power_on(self, card=1):
        """Battery in. Returns what the gate decided, or None if the program is no longer there."""
        shutil.rmtree(self.ram)
        self.ram.mkdir()
        self.applied = self.left_over = False
        self.mode = 2
        self.r = Rules()
        if not self.daemon.exists():
            return None
        act = PROCEED
        if not self.ram_test:
            assert self.lib.og_claim_boot(C.byref(self.cfg)) == 0
            assert self.lib.og_claim_boot(C.byref(self.cfg)) == 1, "only one program per power-on"
            act = self.lib.og_crash_gate(C.byref(self.cfg))            # before anything else, and then again with the card
            if act == PROCEED:
                act = self.lib.og_safety_gate(C.byref(self.cfg), card)
            if act == GONE:
                assert self.lib.og_remove_self(C.byref(self.cfg)) == 0
                return act
        self.lib.og_rules_init(C.byref(self.r), None if self.ram_test else C.byref(self.cfg), int(act == STOCK))
        return act

    def tick(self, key=0, late=0, woke=0, gone=0, blind=0, card_off=0, stop=0, rc=None, raw_pending=0, noted=0):
        t = Tick(self.mode, key if self.mode == PHOTO else 0, late, woke, gone, blind, card_off, stop)
        if (woke or gone) and self.applied:
            self.applied, self.left_over = False, True
        do = self.lib.og_rules_tick(C.byref(self.r), C.byref(t))
        if do in (APPLY, RESTORE):
            assert self.mode == PHOTO or self.mode == USB and do == RESTORE and stop, "it writes in photo mode, and over USB only to put back and stop"
            rc = H.OK if rc is None else rc
            if rc not in (H.IN_MOVIE, H.BUSY, H.FOREIGN) or noted:      # with these three the engine has written nothing, not even a note
                if self.lib.og_rules_begin(C.byref(self.r), int(do == APPLY)) != 0:
                    assert do == APPLY, "a put back goes ahead"
                    rc = H.NOTE
                elif not self.ram_test and do == APPLY:
                    assert any(n.startswith("og_attempt") for n in self.marks()), "a note is on the flash before an apply"
            if rc == H.OK:
                self.applied, self.left_over = do == APPLY, False
            elif rc in (H.LOST, H.HALF):
                self.applied, self.left_over = False, True
            self.lib.og_rules_result(C.byref(self.r), int(do == APPLY), rc, raw_pending)
        return do

    def go(self, seconds, **k):
        return [d for d in (self.tick(**k) for _ in range(round(seconds * 10))) if d != NOTHING]

    def press(self, seconds=2.0, **k):
        out = self.go(seconds, key=1, **k)
        return out + self.go(.5, **{x: v for x, v in k.items() if x != "rc"})


def cases(lib):
    def ready(**k):
        c = Camera(lib, Path(tempfile.mkdtemp(dir=H.OUT)), **k)
        assert c.power_on() == PROCEED
        return c

    def start_is_normal():
        c = ready()
        assert c.go(30) == [] and not c.applied and c.marks() == []

    def toggle():
        c = ready()
        c.go(5)
        assert c.go(1.4, key=1) == [] and c.go(.5) == [], "a short press does nothing"
        assert c.press() == [APPLY] and c.applied
        assert c.go(10, key=1) == [RESTORE], "one change per press, however long it is held"
        assert c.go(1) == [] and not c.applied

    def too_early():
        c = ready()
        assert c.go(2.5, key=1) == [] and c.go(.2) == [] and c.go(2, key=1) == [APPLY], "nothing in the first three seconds"
        c = ready()
        assert c.go(20, key=1) == [], "a button held since power-on does not count"

    def movie_mode():
        c = ready()
        c.go(5)
        c.mode = 3
        assert c.press(5) == []
        c.mode = 2
        c.go(5)
        assert c.press() == [APPLY]
        c.mode = 3
        assert c.go(600) == [] and c.applied, "open gate stays on while filming"
        c.mode = 2
        assert c.go(5) == [] and c.press() == [RESTORE]

    def leaving_movie_waits():
        c = ready()
        c.mode = 3
        c.go(5)
        c.mode = 2
        out = [c.tick(key=int(i > 2)) for i in range(60)]
        assert out.index(APPLY) >= 29, "three seconds in photo mode first"

    def power_switch():
        c = ready()
        c.go(5)
        c.press()
        c.go(70)
        c.mode = OFF
        assert c.go(4) == []
        c.mode = STARTING
        assert c.go(.2) == []
        c.mode = PHOTO
        assert c.tick(woke=1) == NOTHING and c.left_over
        assert c.go(5) == [RESTORE] and not c.left_over, "what is left is put back by itself"
        assert c.press() == [APPLY]

    def starting_again():
        c = ready()
        c.go(5)
        c.press()
        for m in (OFF, STARTING, NEVER_SEEN):
            c.mode = m
            assert c.go(60) == [] and c.go(5, key=1) == [], "nothing at all while the camera is closing or starting, or in a mode nobody has seen"
        c.mode = 2
        out = [c.tick(woke=int(i == 0)) for i in range(60)]
        assert out.index(RESTORE) >= 29 and not c.left_over, "three seconds of photo mode first"
        c = ready()
        c.go(5)
        c.press()
        c.mode = 0
        assert c.go(5, stop=1) == [] and c.applied, "asked to stop with open gate on: it waits for photo mode"
        c.mode = 2
        assert c.go(5, stop=1)[0] == RESTORE and not c.applied

    def power_switch_in_movie():
        c = ready()
        c.go(5)
        c.press()
        c.mode = 3
        c.tick()
        c.mode = OFF
        c.go(4)
        c.mode = STARTING
        c.go(.2)
        c.mode = 3
        out = [c.tick(woke=int(i == 0)) for i in range(300)]
        assert 5 <= out.index(WARN) <= 12, "it warns one second after the camera is up, not four"
        out = [d for d in out if d]
        assert set(out) == {WARN} and 8 <= len(out) <= 11, "warns, and does not write"
        c.mode = 2
        assert c.go(5) == [RESTORE] and not c.left_over
        c.mode = 3
        assert c.go(30) == [], "no more warnings"

    def failures():
        c = ready()
        c.go(5)
        assert c.press(rc=H.BUSY) == [APPLY] and not c.applied and c.go(30) == [], "a refused apply is not repeated by itself"
        out = c.go(2, key=1, rc=H.LOST)
        assert out[0] == APPLY and set(out[1:]) == {RESTORE} and c.left_over, "the put back is tried at once, by itself"
        n = c.go(30, rc=H.LOST)
        assert n[:4].count(WARN) == 1 and 6 <= n.count(RESTORE) <= 10 and 6 <= n.count(WARN) <= 10, "then it also tells the owner, and goes on trying"
        c.go(5)
        assert not c.left_over and c.go(30) == []

    def failed_put_back():
        c = ready()
        c.go(5)
        c.press()
        assert c.press(rc=H.IO) == [RESTORE] and c.applied and c.r.on == 1, "still on, as it says"
        assert c.press() == [RESTORE] and not c.applied

    def raw_buffer():
        c = ready()
        c.go(5)
        c.press()
        c.go(2, key=1, raw_pending=1)
        assert c.r.raw_pending == 1
        n = c.go(200, raw_pending=1)
        assert n == [RESTORE] * 5, "five more tries, then it is left larger: that harms nothing"
        assert c.marks() == [], "no note is kept for these tries"
        c.press()
        c.go(2, key=1, raw_pending=1)
        c.go(25, raw_pending=1)
        assert c.marks() == [], "and they do not keep the one of the put back for longer than its 20 seconds"
        c.press()
        assert c.applied and c.r.raw_pending == 0

    def card_file():
        c = ready()
        c.go(5)
        assert c.press(card_off=1) == [], "OPENGATE.OFF: the button does nothing"
        c.press()
        assert c.applied and c.go(3, card_off=1) == [RESTORE]

    def asked_to_stop():
        c = ready()
        assert c.tick(stop=1) == EXIT
        c = ready()
        c.go(5)
        c.press()
        c.mode = 3
        assert c.go(20, stop=1) == [], "not while filming"
        c.mode = 2
        out = [d for d in (c.tick(stop=1) for _ in range(40)) if d][:2]
        assert out == [RESTORE, EXIT] and not c.applied

    def over_usb():
        c = ready()
        c.go(5)
        c.press()
        c.mode = USB
        assert c.go(20, key=1) == [] and c.applied, "the cable alone changes nothing, and there is no button"
        out = [d for d in (c.tick(stop=1) for _ in range(40)) if d][:2]
        assert out == [RESTORE, EXIT] and not c.applied, "asked to stop, it puts back first"
        c = ready()
        c.mode = USB
        assert c.go(20, key=1) == []

    def coprocessor_gone_by_itself():
        c = ready()
        c.go(5)
        c.press()
        c.go(3)
        c.tick(gone=1)
        assert c.marks() == ["og_attempt.1"], "that may have been a crash: the note stays"
        assert c.go(5) == [RESTORE] and not c.left_over
        c.go(21)
        assert c.marks() == []

    def lost_sight_of_it():
        c = ready()
        c.go(5)
        c.press()
        c.go(18.9)
        assert c.marks() == ["og_attempt.1"]
        c.go(4, blind=1)                                       # the 20 s are over while it cannot see
        c.tick(gone=1)
        assert c.marks() == ["og_attempt.1"], "that is no good health"
        c.go(40)
        assert c.marks() == []

    def button_that_cannot_be_read():
        c = ready()
        c.go(5)
        assert c.go(2, key=1) == [APPLY] and c.go(.5, key=-1) == [] and c.go(5, key=1) == [], "not up, so still the same press"
        c.go(.5)
        assert c.go(1, key=1) == [] and c.go(5, key=-1) == [] and c.go(1, key=1) == [], "and not down either"
        assert c.go(1, key=1) == [RESTORE], "a whole press, all of it seen"

    def filmed_before_it_was_cleared():
        c = ready()
        c.go(5)
        c.press()
        c.tick(woke=1)
        assert c.go(4.5, rc=H.IN_MOVIE)[:2] == [RESTORE, WARN], "it tells at once, also in photo mode"
        assert c.r.fails == 1 and c.go(8) == [RESTORE] and not c.left_over
        c.press()
        c.tick(woke=1)
        out = c.go(60, rc=H.IN_MOVIE)
        assert c.r.fails == 3 and out.count(WARN) >= out.count(RESTORE) - 1 > 3, "once for each, and it counts as a put back that does not work"

    def note_goes_after_20_s():
        c = ready()
        c.go(5)
        c.press()
        assert c.marks() == ["og_attempt.1"]
        c.go(18)
        assert c.marks() == ["og_attempt.1"]
        c.go(3)
        assert c.marks() == []
        c.press()
        assert c.marks() == ["og_attempt.1"], "also before putting back"

    def cut_right_after_the_note():
        c = ready()
        c.go(5)
        assert c.press(rc=H.IN_MOVIE, noted=1) == [APPLY] and not c.applied and len(c.marks()) == 1, "the dial, while the note was being written"
        c.mode = 3
        assert c.go(25) == [] and c.marks() == [], "it goes like any other"

    def three_presses_cut_by_the_dial():
        c = ready()
        c.go(5)
        assert c.press() == [APPLY]
        for _ in range(4):
            c.go(5)
            assert c.press(rc=H.IN_MOVIE) == [RESTORE] and c.applied
        c.go(5)
        assert c.go(2, card_off=1) == [RESTORE] and not c.applied, "nothing is broken: no warning"

    def movie_right_after_a_warning():
        c = ready()
        c.go(5)
        c.press(rc=H.HALF)
        c.mode = 3
        while c.tick() != WARN:
            pass
        c.mode = 2
        c.go(.3)
        c.mode = 3
        assert c.tick() == WARN, "the one before does not count for this visit"

    def a_while_without_looking():
        c = ready()
        c.go(5)
        assert c.go(1.2, key=1) == [] and c.tick(key=1, late=1) == NOTHING and c.go(1.2, key=1) == [], "two short presses, and it did not see the pause"
        assert c.go(.2, key=1) == [APPLY], "and a whole one, all of it seen"

    def looking_leaves_no_note():
        c = ready()
        c.go(5)
        c.press(rc=H.IN_MOVIE)
        assert c.marks() == [], "nothing was written"
        c.press()
        c.go(25)
        out = c.go(65, card_off=1, rc=H.IN_MOVIE)
        assert out.count(RESTORE) > 10 and WARN in out and c.marks() == [], "it says that it cannot, and that is no crash"

    def no_note_before_stopping():
        c = ready()
        c.go(5)
        c.press()
        c.go(25)
        c.mode = USB
        out = [d for d in (c.tick(stop=1) for _ in range(40)) if d][:2]
        assert out == [RESTORE, EXIT] and c.marks() == [], "the uninstaller may have been here already"

    def failure_keeps_note():
        c = ready()
        c.go(5)
        c.press(rc=H.IO)
        assert c.marks() == ["og_attempt.1"] and c.go(15) == [] and c.marks() == ["og_attempt.1"]

    def two_crashes():
        c = ready()
        for left in (["og_attempt.1"], ["og_attempt.1", "og_attempt.2"]):
            c.go(5)
            assert c.press() == [APPLY] and c.marks() == left
            if len(left) == 1:
                assert c.power_on() == PROCEED
        assert c.power_on() == GONE and not c.daemon.exists() and c.marks() == []
        assert c.power_on() is None

    def a_crash_then_fine():
        c = ready()
        c.go(5)
        c.press()
        c.power_on()
        c.go(5)
        c.press()
        c.go(21)
        assert c.marks() == [], "twenty seconds of good work clear both notes"

    def many_presses_one_note():
        c = ready()
        c.go(5)
        for _ in range(8):
            c.press()
            c.go(1)
        assert c.marks() == ["og_attempt.1"], "pressing often is not a crash"

    def quick_takes():
        c = ready()
        for _ in range(6):                                     # on, ten seconds of filming, power switch off, on, again
            c.go(5)
            c.press()
            c.mode = 3
            c.go(10)
            c.tick(woke=1)
            assert c.marks() == [], "waking up from the power switch is not a crash"
            c.mode = 2
            c.go(5)

    def battery_out_after_turning_it_off():
        c = ready()
        for _ in range(6):                                     # filmed for a while, normal again, and the battery out 5 s later
            c.go(5)
            assert c.press() == [APPLY]
            c.go(25)
            assert c.press() == [RESTORE] and c.go(5) == [] and c.marks() == ["og_attempt.1"]
            assert c.power_on() == PROCEED, "that is not two crashes in a row"

    def app_restart():
        c = ready()
        c.go(5)
        c.press()
        c.applied, c.left_over = False, True
        lib.og_rules_app_restarted(C.byref(c.r))
        assert c.go(5) == [RESTORE] and "og_attempt.1" in c.marks()

    def dial_moved_in_the_middle():
        c = ready()
        c.go(5)
        assert c.go(1.6, key=1, rc=H.HALF) == [APPLY] and c.left_over
        c.mode = 3
        assert set(c.go(20)) == {WARN} and c.left_over, "while filming it only warns"
        c.mode = 2
        assert c.go(2.8) == [] and c.go(1) == [RESTORE] and not c.left_over and not c.applied

    def starts_that_die():
        c = ready()
        c.go(5)
        start = lambda: lib.og_note_start(C.byref(c.cfg))
        assert start() == 0 and start() == 0 and c.marks() == ["og_start.1", "og_start.2"]
        (c.set / "og_start.1").unlink()
        assert start() == 1, "the second note without the first is a doubt"
        (c.set / "og_start.1").write_bytes(b"")
        lib.og_clear_starts(C.byref(c.cfg))
        assert c.marks() == [], "one good start clears them"
        assert [start() for _ in range(3)] == [0, 0, 1], "the third one in a row does not go on"
        assert lib.og_remove_self(C.byref(c.cfg)) == 0 and c.marks() == [] and not c.daemon.exists()

    def a_note_out_of_order():
        c = ready()
        (c.set / "og_attempt.2").write_bytes(b"")
        assert c.power_on() == GONE and c.marks() == []

    def claim_cannot_be_made():
        c = ready()
        shutil.rmtree(c.ram)
        c.ram.write_bytes(b"")                                 # the RAM disk takes no files
        assert lib.og_claim_boot(C.byref(c.cfg)) == 2, "neither won nor lost"
        c.ram.unlink()
        c.ram.mkdir()

    def no_card():
        c = ready()
        assert c.power_on(card=0) == STOCK and c.marks() == ["og_nocard.1"]
        c.go(5)
        assert c.press() == [], "without a card nothing is applied"
        assert c.power_on(card=1) == PROCEED and c.marks() == []
        assert c.power_on(card=0) == STOCK and c.power_on(card=0) == GONE and not c.daemon.exists() and c.marks() == []

    def cannot_write_note():
        c = ready()
        c.go(5)
        shutil.rmtree(c.set)
        c.set.write_bytes(b"")                                 # the settings partition is gone
        assert c.go(1.6, key=1) == [APPLY, REMOVE] and not c.applied, "no note, no apply"

    def ram_test():
        c = ready(ram_test=True)
        c.go(5)
        c.press()
        assert c.applied and c.marks() == [] and sorted(p.name for p in c.set.iterdir()) == ["opengated"]
        c.go(5)
        assert c.press() == [RESTORE]

    def any_use():
        """Random use: whatever happens, it never writes in movie mode (checked in tick) and never loses track."""
        rnd = random.Random(7)
        for _ in range(60):
            c = ready()
            for _ in range(60):
                x = rnd.random()
                if x < .3:
                    c.mode = rnd.choice((0, 1, 2, 2, 2, 3, 4, 8))
                elif x < .6:
                    c.press(rnd.uniform(.5, 3), rc=rnd.choice((H.OK, H.OK, H.OK, H.IO, H.LOST, H.HALF, H.IN_MOVIE, H.BUSY)))
                elif x < .7:
                    c.tick(**{rnd.choice(("woke", "gone")): 1})
                else:
                    c.go(rnd.uniform(.1, 8))
                assert c.r.on == int(c.applied) and (c.r.clean_pending == 1) == c.left_over
            c.mode = 2
            c.go(10)
            c.go(10)
            assert not c.left_over and c.marks() in ([], ["og_attempt.1"])

    return [f for f in locals().values() if callable(f) and f is not ready]


def main():
    lib = C.CDLL(str(H.build_dll("rules", ["src/og_rules.c", "src/og_safety.c"], "c300", ["-include", str(H.ROOT / "tests/shim_posix.h")])))
    lib.og_rules_init.argtypes = [C.c_void_p, C.c_void_p, C.c_int]
    n = 0
    for f in cases(lib):
        f()
        n += 1
        print("PASS ", f.__name__)
    for p in H.OUT.glob("tmp*"):
        shutil.rmtree(p, ignore_errors=True)
    print(n, "rule tests")


if __name__ == "__main__":
    sys.exit(main())
