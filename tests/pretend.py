# SPDX-License-Identifier: GPL-3.0-or-later
"""A camera that is not there, for the window: it keeps in mind what each step would have left in a real one, and answers with a report like the helper's.

    .venv/Scripts/python.exe -X utf8 tests/pretend.py [language]        the window itself, to try it without a camera

There, the keys do what the hands would: F2 the cable, F3 the battery, F4 the rescue card, F5 the next step goes wrong. It saves everything in a folder
of its own, that goes away when it is closed."""
import hashlib
import json
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import test_permanent as T

sys.path.insert(0, str(T.H.ROOT / "window"))
import flow as F  # noqa: E402

L, P, O = F.L, F.P, F.L.O


def closed(head: bytes) -> bytes:
    return head + f"== done, bytes written before this line: {len(head)}\n".encode()


def loader(mode, *lines):
    """A report of 1-check, 2-load or 3-status."""
    return closed(O.first_lines(mode) + "".join(x + "\n" for x in lines).encode() + O.MODES[mode][2].encode() + b"\n")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def stamp(self):
        return (datetime(3027, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=self.t)).strftime("%Y%m%dT%H%M%SZ")


class Pretend(F.Hands):
    def __init__(self, root: Path, clock=None, seconds=0.0):
        self.root, self.clock, self.seconds = root, clock, seconds
        self.on, self.says = True, True                        # whether the PC has the driver on, and what the person says when Windows asks
        self.cable, self.now, self.reader, self.components = False, "none", [], True
        self.line = self.program = self.ram = self.belt = self.ran = self.alive = self.old = False
        self.tested = set()
        self.did, self.opened = [], []
        self.wrong, self.at = None, {}                         # how the next step ends, or the nth time of one

    # ---------------------------------------------------- the person's hands
    def plug(self):
        self.cable, self.now = True, "ready" if self.on else "driver"

    def unplug(self):
        self.cable, self.now = False, "none"

    def battery(self):
        """Out, and in again."""
        assert not self.cable and not self.belt, "the battery came out with the cable in, or with the safety net on"
        self.ram, self.tested, self.ran, self.alive = False, set(), self.line, self.line and self.program

    def test(self, *what):
        """C1 on, movie, photo, C1 off."""
        assert not self.cable
        if self.ram or self.alive:                             # without the program, C1 does nothing
            self.tested |= set(what or ("on", "movie", "off"))

    # ---------------------------------------------------- what the window uses
    def device(self):
        return self.now

    def helping(self):
        return self.on

    def permit(self):
        self.on = self.on or self.says
        if self.on and self.now == "driver":
            self.now = "ready"

    def cards(self):
        return self.reader

    def ready(self):
        return self.components

    def rest(self):
        pass

    def open(self, what):
        self.opened.append(what)

    def report(self, step):
        """What that step does, and what it says. None: it gave no report."""
        G, m = T.GOOD, T.MAN
        yes, stock, ours = T.YES, T.FACT, T.LINE
        if step == "check":
            return loader("check", "COMPAT=YES")
        if step == "load":
            self.ram, self.tested = True, set()
            return loader("load", "start rc=0")
        if step == "used":
            seen = [x for k, x in (("on", "OPEN GATE (button): rc=0"), ("movie", "entered movie mode with open gate applied"), ("off", "FACTORY (button): rc=0")) if k in self.tested]
            return loader("status", "start-up script: FACTORY", "installed program: (not there)", *(("  sha256=" + T.PROGRAM, "running from /tmp_wbshd/og4224/opengated") if self.ram else ()), *seen)
        if step == "status":
            has = ("startBTCore.sh: WITH THE START LINE", f"  sha256={ours}") if self.line else ("startBTCore.sh: FACTORY", f"  sha256={stock}")
            return T.report("status", *has, "/setting/opengated: " + ("present, bytes=94688" if self.program else "absent"), "startBTCore.sh straight from the flash, bytes: 1475", "the same as the normal read: 1",
                            "/dev/nflasha15 /usr ext2 ro,sync 0 0", yes, f"the one with the start line has run since then: {int(self.ran)}",
                            f"the start line was written after the battery went in: {int(self.line and not self.ran)}", "the Bluetooth program is running: 1",
                            "open_gate=0 clean_pending=0 raw_pending=0 inert=0 last_rc=0 on=1 off=1 failed=0", "note=" + ("running" if self.alive else "(not there)"),
                            *(["running from /tmp_wbshd/og4224/opengated"] if self.ram or self.alive else []))
        if step == "install" and not self.ram:
            return T.report("install", yes, "!! the program is not in the camera's RAM")
        if step == "belt-place":
            self.old = False
        if step == "belt-look" and self.old:
            return T.report(step, "the belt can be used here, after the place of the card is written")
        self.belt = {"belt-on": True, "belt-off": False}.get(step, self.belt)
        self.line = {"trial-3": True, "install": True, "uninstall": False}.get(step, self.line)
        self.program = {"install": True, "uninstall": False}.get(step, self.program)
        if step in ("uninstall", "trial-3", "install"):
            self.ran = False
        return T.report(step, *G[step])

    def start(self, step, words="", where=""):
        """The same refusals as the real tools, a folder in reports/, and what it says in a file."""
        when = self.clock.stamp() if self.clock else L.now()
        if self.clock:
            self.clock.t += 2
        folder = self.root / "window"
        folder.mkdir(exist_ok=True)
        log = folder / f"{when}_{step}.txt"
        pretend, code, end = self, 0, time.monotonic() + self.seconds
        if step == "setup":
            self.components = True
            log.write_text("ready\n", encoding="utf8")
        elif step == "card":
            code = 0 if "good" in str(where) else 1
            log.write_text("IT SERVES.\n" if code == 0 else "IT DOES NOT SERVE\n", encoding="utf8")
            if code == 0:
                (self.root / "rescue_card.json").write_text(json.dumps({"when": "today", "where": str(where)}), encoding="utf8")
        else:
            assert self.cable and self.now == "ready", f"{step} without a camera"
            assert not (lack := P.missing(step) if step in P.STEPS and step != "used" else []), (step, lack)
            assert words == P.PHRASES.get(step, ""), step
            self.did.append(step)
            self.now = "after"
            wrong, self.wrong = self.at.pop((step, self.did.count(step)), None) or self.wrong, None
            raw, error, sent = (None, "", False) if wrong else (self.report(step), "", True)
            if callable(wrong):
                raw, error, sent = wrong(self, step)
            if wrong != "refused":
                d = self.root / f"CT6_{when}_og4224_{P.STEPS[step][0] if step in P.STEPS else O.MODES[L.TOOLS[step][1]][0]}"
                d.mkdir()
                if raw is not None:
                    (d / "readcheck_result.txt").write_bytes(raw)
                if error == "earlier":                         # the report of a step before, that nobody had read
                    (d / (P.PREVIOUS + ".sha256")).write_text("0" * 64, encoding="utf8")
                if error != "cut":
                    (d / "manifest.json").write_text(json.dumps({"error": error or None, "results": {"ct6": {"library_sent": sent}}}), encoding="utf8")
            code = 0 if raw is not None and not error else 1
            log.write_bytes(raw or (error or "Nothing was sent.").encode())

        class Run:
            def poll(self):
                return None if time.monotonic() < end else code
        assert pretend is self
        return Run(), log


class Remembered:
    """The reports are read again at every moment, tens of thousands of times in a test. Here, from memory: once written, the file of a session does not change."""

    def __init__(self):
        self.what, self.real = {}, (Path.read_bytes, Path.read_text, Path.write_bytes)

    def __enter__(self):
        what, (read, text, write) = self.what, self.real

        def read_bytes(p):
            if not p.parent.name.startswith("CT6_"):
                return read(p)
            if p not in what:
                what[p] = read(p)
            return what[p]

        def write_bytes(p, b):
            what.pop(p, None)
            return write(p, b)
        Path.read_bytes, Path.write_bytes = read_bytes, write_bytes
        Path.read_text = lambda p, encoding=None, errors=None: read_bytes(p).decode(encoding or "utf8", errors or "strict") if p.parent.name.startswith("CT6_") else text(p, encoding, errors)

    def __exit__(self, *_):
        Path.read_bytes, Path.read_text, Path.write_bytes = self.real


class Here:
    """reports/ in a folder of its own, a rescue copy that is taken as good, and a clock that can be moved."""

    def __init__(self, folder: Path, clock=None):
        self.real = P.REPORTS, P.YOURS, P.rescue_copy.why_not, L.now, P.start_script.looked, P.start_script.changed
        P.REPORTS, P.YOURS = folder, folder / "installer"
        P.rescue_copy.why_not = lambda raw: None
        P.start_script.looked, P.start_script.changed = lambda raw: (b"", ""), lambda a, b: "zone" if (b"CHANGED" in a) != (b"CHANGED" in b) else None
        if clock:
            L.now = clock.stamp

    def __enter__(self):
        return self

    def __exit__(self, *_):
        P.REPORTS, P.YOURS, P.rescue_copy.why_not, L.now, P.start_script.looked, P.start_script.changed = self.real


def main():
    import tkinter as tk

    import tragaluz as W
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, Here(Path(d)):
        W.ctypes.windll.shcore.SetProcessDpiAwareness(1)
        hands = Pretend(Path(d), seconds=4)
        hands.on = False                                       # as in a new PC: Windows has it as a disk
        flow = F.Flow(hands)
        root = tk.Tk()
        w = W.Window(root, flow, sys.argv[1] if len(sys.argv) > 1 else None)
        root.title("Tragaluz, without a camera: F2 cable, F3 battery, F4 rescue card, F5 the next step fails")
        L.WAIT = 20

        def cable(_):
            if hands.cable:
                hands.unplug()
                if hands.ram:
                    hands.test()
            else:
                hands.plug()

        def battery(_):
            if not hands.cable and not hands.belt:
                hands.battery()
        root.bind("<F2>", cable)
        root.bind("<F3>", battery)
        root.bind("<F4>", lambda _: setattr(hands, "reader", [] if hands.reader else [Path("good")]))
        root.bind("<F5>", lambda _: setattr(hands, "wrong", lambda h, s: (None, "the write got no answer; the result is not read", True)))
        w.loop()
        root.mainloop()


if __name__ == "__main__":
    main()
