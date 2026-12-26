# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/permanent.py and what goes with it: the files with holes, the order of the steps, what it refuses and what it says when something goes wrong.

    .venv/Scripts/python.exe -X utf8 tests/test_permanent.py

With your own camera's start-up script in reports/installer/startBTCore.sh it also runs every step with the real helpers in the simulated camera, down to the
USB port. Without it, that part is skipped and it says so: the script is Sony's and is not in this repository."""
import builtins
import contextlib
import io
import itertools
import json
import random
import re
import shutil
import struct
import sys
import tempfile
import types
import zlib
from pathlib import Path

import emu as E
import host as H

sys.path[:0] = [str(H.ROOT / "tools"), str(H.ROOT / "rescue")]
import permanent as P  # noqa: E402
import start_script as S  # noqa: E402
from start_script import NotGood  # noqa: E402

DIST = H.ROOT / "dist/permanent"
MAN = json.loads((DIST / "manifest.json").read_text(encoding="utf8"))
BT, DAEMON = "/usr/bin/startBTCore.sh", "/setting/opengated"
lib = lambda n: (DIST / MAN["helpers"][n]["file"]).read_bytes()


def quiet(f, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        r = f(*a, **k)
    return r, out.getvalue()


def refused(f, *a, by=(NotGood, SystemExit)):
    try:
        quiet(f, *a)
    except by as e:
        return str(e)
    raise AssertionError("it was accepted")


def report(step, *lines):
    """A whole report of that step, with these lines."""
    head = P.first_lines(step) + "".join(x + "\n" for x in lines).encode() + f"OUTCOME: {P.STEPS[step][2]}\n".encode()
    return head + f"== done, bytes written before this line: {len(head)}\n".encode()


FACT, LINE, PROGRAM = MAN["factory_sha256"], MAN["line_sha256"], MAN["program_sha256"]
YES = "SCRIPT_VERIFIED=YES"
NOW = (f"startBTCore.sh now sha256={FACT}", "the script's blocks: 365239 365240", YES)
GOOD = {
    "look": ("read-only partition (0 = it can be written): 0", *NOW),
    "trial-1": ("taken away=1", *NOW),
    "trial-2": ("the same bytes written on the script's first block, and read back=1", *NOW),
    "trial-3": (f"startBTCore.sh installed sha256={LINE}", *NOW),
    "uninstall": (f"startBTCore.sh sha256={FACT}", "the program is not on /setting any more", YES),
    "install": (f"startBTCore.sh installed sha256={LINE}", f"program installed sha256={PROGRAM}", YES),
    "status": ("startBTCore.sh: WITH THE START LINE", f"  sha256={LINE}", "startBTCore.sh straight from the flash, bytes: 1475", "the same as the normal read: 1", "/dev/nflasha15 /usr ext2 ro,sync 0 0",
               "the one with the start line has run since then: 1", "the start line was written after the battery went in: 0", "the Bluetooth program is running: 1", "/setting/opengated: absent", YES),
    "belt-look": ("the belt can be used here",),
    "belt-place": ("the settings say where the card is: /nondev/rm2",),
    "belt-trial": ("belt on: 2 files", "belt off: 2 files", "the settings say where the card is: /nondev/rm2"),
    "belt-on": ("belt on: 2 files", "the settings say where the card is: /nondev/rm2"),
    "belt-off": ("belt off: 2 files",),
    "compare": ("the 16 pieces are as in the copy: 1",),
    "mend": ("the 16 pieces are as in the copy: 1",),
    "copy": ("",),
}
RAM = ("  sha256=" + PROGRAM, "running from /tmp_wbshd/og4224/opengated", "OPEN GATE (button): rc=0", "entered movie mode with open gate applied", "FACTORY (button): rc=0")


def the_files():
    holes = {n for n, h in MAN["helpers"].items() if h["holes"]}
    assert holes == set(MAN["installer"]) - {"status"} and {P.STEPS[s][0] for s in P.STEPS} == set(MAN["helpers"]) == set(MAN["installer"]) | set(MAN["rescue"])
    for n, h in MAN["helpers"].items():
        b = lib(n)
        assert len(b) == h["bytes"] and P.hashlib.sha256(b).hexdigest() == h["sha256"], n
        for at, what in h["holes"]:
            assert b[at:at + S.LENGTH] == bytes(S.LENGTH), (n, at, what)
    # sent to the camera with their holes empty, by mistake, they write nothing. This camera's script is a stand-in, or your own
    for n in sorted(holes - {"look"}):
        with contextlib.closing(E.World("t300")) as w:
            w.files["/tmp_wbshd/opengated"] = bytearray((H.ROOT / "build/t300/opengated_lean").read_bytes())
            before = bytes(w.files[BT])
            r = w.usb(lib(n))
            assert "OUTCOME" not in r and "!!" in r and bytes(w.files[BT]) == before and w.usr.log == [] and DAEMON not in w.files, (n, r[-500:])
            assert not [x for x in w.flash_log if "og_write_test" not in str(x)], (n, w.flash_log)
    with contextlib.closing(E.World("t300")) as w:
        assert (b"OUTCOME: LOOK_DONE" in w.usb(lib("look"), raw=True) or E.OWN is None) and w.usr.log == [] and w.flash_log == []
    print(f"PASS  {len(holes)} of {len(MAN['helpers'])} files with holes for the camera's own script; empty, they write nothing")


def the_script():
    """What is not the factory script makes no installer."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "out"
        assert refused(S.fill, DIST, MAN, b"#!/bin/sh\n" + bytes(S.LENGTH - 10), out)
        assert refused(S.with_line, b"x" * S.LENGTH, b"0" * 8) and refused(S.looked, b"") and refused(S.looked, report("look", *GOOD["look"])) and not out.exists()
        if E.OWN is None:
            return
        made = S.fill(DIST, MAN, E.OWN, out)
        for n in made:
            assert P.hashlib.sha256((out / MAN["helpers"][n]["file"]).read_bytes()).hexdigest() == MAN["helpers"][n]["filled_sha256"], n
        assert len(made) == 6 and "status" not in made
        for what in ("byte", "digits", "hole", "sum"):
            there, j = Path(d) / what, json.loads(json.dumps(MAN))
            shutil.copytree(DIST, there)
            h = j["helpers"]["uninstall"]
            if what == "byte":
                b = bytearray((there / h["file"]).read_bytes())
                b[-1] ^= 1
                (there / h["file"]).write_bytes(b)
            elif what == "digits":
                j["line_digits"] = "00000000"
            elif what == "hole":
                h["holes"][0][0] += 1
            else:
                h["sha256"] = "0" * 64
            assert refused(S.fill, there, j, E.OWN, Path(d) / "other"), what
        assert not (Path(d) / "other").exists()


def another_version_was_here():
    """The files filled in with an earlier version of this folder, or damaged. With your script saved beside them they are made again, without the camera: with
    a start line in place `look` could not bring it, and `uninstall` has to go. Without it, `look` goes with the empty one and the others ask for it."""
    real = P.YOURS, P.REPORTS
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as there:
        P.YOURS, P.REPORTS = Path(d), Path(there)
        try:
            for n in ("look", "install", "uninstall"):
                (P.YOURS / MAN["helpers"][n]["file"]).write_bytes(b"of another version")
            assert P.file_for("status")[0].parent == DIST, "that one needs no script, and can always go"
            h = MAN["helpers"]["look"]
            assert P.file_for("look") == (DIST / h["file"], h["sha256"])
            for s in ("install", "uninstall"):
                assert refused(P.file_for, s), s
            (P.YOURS / "startBTCore.sh").write_bytes(b"not the factory one")
            assert refused(P.file_for, "uninstall") and P.file_for("look")[1] == h["sha256"]
            if E.OWN is not None:
                (P.YOURS / "startBTCore.sh").write_bytes(E.OWN)
                for s, n in (("uninstall", "uninstall"), ("look", "look"), ("install", "install")):
                    assert P.file_for(s) == (P.YOURS / MAN["helpers"][n]["file"], MAN["helpers"][n]["filled_sha256"]), s
                with contextlib.closing(E.World("t300")) as w:    # and only with the report of an earlier `look`, or of a `copy`
                    for n, raw in (("look", w.usb(P.file_for("look")[0].read_bytes(), raw=True)), ("kit", None)):
                        P.YOURS = Path(there) / ("installer " + n)
                        saved = P.REPORTS / f"CT6_20261225T000000Z_og4224_{n}"
                        saved.mkdir()
                        (saved / "readcheck_result.txt").write_bytes(raw or b"a copy")
                        was, P.rescue_copy.opened = P.rescue_copy.opened, lambda raw: {"zone_clear": bytes(31 * 1024) + E.OWN + bytes(33 * 1024 - S.LENGTH)}
                        try:
                            assert P.file_for("uninstall")[0].parent == P.YOURS and (P.YOURS / "startBTCore.sh").read_bytes() == E.OWN, n
                        finally:
                            P.rescue_copy.opened = was
                        (saved / "readcheck_result.txt").unlink()
        finally:
            P.YOURS, P.REPORTS = real


def the_words():
    """Every report of every step: whole or not, good or not, and what the person is told."""
    for s in P.STEPS:
        r = report(s, *GOOD[s])
        assert P.whole(s, r) and P.went_well(s, r) and P.advice(s, r) == "", (s, P.advice(s, r))
        for bad in (r[:-1], r[1:], r[:len(r) // 2], b"", r + r, r.replace(b"euid 0", b"euid 1")):
            assert not P.whole(s, bad) and not P.went_well(s, bad), s
        for t in P.STEPS:
            assert s == t or not P.went_well(t, r), (s, t)
        for line in GOOD[s] if s not in ("copy", "compare") else ():
            less = report(s, *(x for x in GOOD[s] if x != line))
            assert not P.went_well(s, less) or line.startswith(("startBTCore.sh: WITH", "the one with", "the start line was", "the Bluetooth", "/setting/opengated")) and s == "status", (s, line)
        if s in P.WRITES:
            cut = P.advice(s, r[:-40])
            assert cut == (P.BELT_STAYS if s in P.BELTS else P.NO_PLACE if s == "belt-place" else P.NOT_MENDED if s == "mend" else P.UNKNOWN), (s, cut)
    rnd = random.Random(3)                                     # and with pieces of the memory in it, which may say anything
    for s in ("belt-trial", "look"):
        for inside in (rnd.randbytes(4096), b"!! \0\nOUTCOME: X\n== done, bytes\nreadcheck 1 level 1\nSCRIPT_VERIFIED=NO\n!! ABORT DANGER UNREADABLE\n"):
            head = P.first_lines(s) + b"piece one at 512\n== raw b1 %d\n" % len(inside) + inside + b"\n== end raw\n"
            r = report(s, *GOOD[s])
            r = head + r[len(P.first_lines(s)):r.rindex(b"== done")]
            r += f"== done, bytes written before this line: {len(r)}\n".encode()
            assert P.whole(s, r) and P.went_well(s, r) and P.advice(s, r) == "" and inside not in P.words(r), s
    said = lambda s, *l: P.advice(s, report(s, *l))
    assert said("install", "DANGER: what is beside the script changed") == said("trial-2", "DANGER: something else changed on /usr") == P.BESIDE
    assert said("install", "!! DANGER: the script is not whole. Do NOT switch the camera off") == P.DANGER
    assert said("trial-1", "SCRIPT_VERIFIED=NO") == said("status", "startBTCore.sh: UNREADABLE") == said("install") == P.UNCERTAIN
    assert said("uninstall", "!! /usr stayed writable") == P.OPEN_USR and said("install", "!! /setting became read-only") == P.LOCKED
    assert said("install", YES, "another version is installed, nothing written") == P.OTHER and said("install", YES, "the program is not in the camera's RAM") == P.NOT_LOADED
    assert said("belt-off", "WARNING: the belt is still on") == P.BELT_STAYS and said("belt-off", "the belt did not come off whole") == P.BELT_HALF
    assert said("mend", "!! something") == P.NOT_MENDED and said("mend", "nothing done") == ""
    for x in (P.DANGER, P.BESIDE, P.NOT_MENDED, P.UNKNOWN, P.EARLIER, P.UNCERTAIN, P.OPEN_USR):
        assert "NOT" in x and "switch" in x and "take the battery out for" not in x
    print("PASS  reports that are cut, mixed or bad are not taken as good, and each one says what to do")


def the_order():
    """The steps in their order, from the reports saved here."""
    n = itertools.count()
    real, P.rescue_copy.why_not = P.rescue_copy.why_not, lambda raw: None          # a copy that serves needs Sony's script: own() has it
    try:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def keep(step, *lines):
                d = root / f"CT6_20261225T{next(n):06d}Z_og4224_{P.STEPS[step][0]}"
                d.mkdir()
                (d / "readcheck_result.txt").write_bytes(report(step, *(lines or GOOD[step])))
            lacks = lambda s, **k: P.missing(s, root, **k)
            assert not P.ram_tested(root) and P.ladder(root) == [] and "RAM test" in P.next_step(root) and "RAM test" in lacks("trial-1")[0] and lacks("uninstall") == lacks("look") == lacks("copy") == []
            for less in RAM:                                       # each thing that the RAM test has to have seen
                keep("status", *(x for x in RAM if x != less))
                assert not P.ram_tested(root), less
            keep("status", *RAM)
            assert P.ram_tested(root) and P.ladder(root) == [] and P.next_step(root) == "look" and lacks("trial-1") == ["`look`", "`copy`"]
            keep("copy")
            assert P.ladder(root) == [], "out of its order it does not count"
            keep("look")
            keep("copy")
            assert P.ladder(root) == ["look", "copy"] and lacks("trial-1") == [] and "`trial-1`" in lacks("trial-2")[0]
            assert "belt-look" in lacks("belt-on")[0] and "belt-look" in P.next_step(root)
            keep("belt-look", "the belt can be used here, after the place of the card is written")
            assert "belt-place" in lacks("belt-on")[0]
            keep("belt-place")
            assert "card D:" in lacks("belt-on")[0]
            (root / "rescue_card.json").write_text(json.dumps({"when": "today", "where": "D:"}), encoding="utf8")
            assert lacks("belt-on") == lacks("belt-trial") == [] and not P.belt_is_on(root)
            keep("trial-1")
            assert "belt-on" in lacks("trial-2")[0] and lacks("trial-2", belt=False) == []
            keep("belt-on")
            assert P.belt_is_on(root) and lacks("trial-2") == [] and P.next_step(root) == "trial-2"
            keep("trial-2")
            keep("trial-2", *GOOD["trial-2"][1:])                  # and one that goes wrong takes it back
            assert P.ladder(root) == ["look", "copy", "trial-1"]
            keep("trial-2")
            keep("trial-3")
            assert "belt-off" in P.next_step(root) and lacks("install") and "battery" in lacks("install")[0]
            keep("belt-off")
            assert not P.belt_is_on(root) and P.next_step(root).startswith("unplug the cable, take the battery out")
            for less in GOOD["status"][5:9]:                       # after the battery: its script ran, Bluetooth works, and the program is not there
                keep("status", *(x for x in GOOD["status"] if x != less))
                assert P.ladder(root)[-1] == "trial-3", less
            keep("status")
            assert P.ladder(root)[-1] == "line"
            keep("uninstall")
            assert P.next_step(root).startswith("belt-on. Then `install`") and "belt-on" in lacks("install")[0]
            keep("belt-on")
            assert lacks("install") == [] and "2-load.cmd" in P.next_step(root)
            keep("install", YES)
            assert P.ladder(root) == list(P.LADDER[:-1])
            keep("install")
            assert P.ladder(root) == list(P.LADDER) and P.next_step(root).startswith("nothing: it is installed. If the belt is on")
            keep("belt-off", "WARNING: the belt is still on")
            assert P.belt_is_on(root), "in doubt, it is on"
            quiet(P.show, root)
        with tempfile.TemporaryDirectory() as folder:              # who already used the installer that wrote in the script's other block
            root = Path(folder)
            for s in ("look", "copy", "trial-1"):
                keep(s)
            keep("status", *RAM)
            other = "0" * 64
            old = report("trial-2").replace(b"first block", b"block")
            d = root / "CT6_20261225T900000Z_og4224_trialsame"
            d.mkdir()
            (d / "readcheck_result.txt").write_bytes(old)
            n = itertools.count(900001)
            assert P.ladder(root) == ["look", "copy", "trial-1"] and not P.other_line(root), "a trial of the other block does not count"
            for lines, step in (((f"startBTCore.sh installed sha256={other}", *NOW), "trial-3"),
                                ((f"startBTCore.sh installed sha256={other}", f"program installed sha256={PROGRAM}", YES), "install"),
                                (("startBTCore.sh: WITH THE START LINE OF ANOTHER VERSION", f"  sha256={other}", *GOOD["status"][2:]), "status")):
                keep(step, *lines)
                assert P.other_line(root) and "`uninstall`" in P.next_step(root) and all("`uninstall`" in lacks(s)[0] and len(lacks(s)) == 1 for s in ("trial-1", "trial-2", "trial-3", "install")), step
                assert lacks("uninstall") == [], "and that one can always go"
                keep("uninstall")
                assert not P.other_line(root) and P.next_step(root).endswith("Then `trial-2`") and "`uninstall`" not in " ".join(lacks("trial-2")), step
            keep("trial-3")
            assert not P.other_line(root)
    finally:
        P.rescue_copy.why_not = real
    print("PASS  the steps go in their order; one that goes wrong takes back the ones after it; and the writes on /usr ask for the belt")


@contextlib.contextmanager
def camera(world, answers, typed):
    """permanent.py down to the USB port. Only the device is the kit's simulated camera; the helper that arrives runs in `world`, or answers what is in `answers`."""
    import ct1_sim
    import ct1_stage2_service as service
    O, info, sent, n = P.O, b"stands in for the camera's DeviceInfo.xml", [], itertools.count()
    real = service.connect, P.REPORTS, P.YOURS, O.REPORTS, O.DEVICE_INFO_SHA, P.time, builtins.input, O.R.run_helper, O.set_up, O.R.make_sim
    names = {P.hashlib.sha256(b).hexdigest(): x for x in MAN["helpers"] for b in [lib(x)]} | {h["filled_sha256"]: x for x, h in MAN["helpers"].items() if h.get("filled_sha256")}
    left = {}

    def runs(data):
        name = names.get(P.hashlib.sha256(data).hexdigest(), "mendlook")
        sent.append(name)
        return (answers[name] if name in answers else world.usb(data, raw=True)), "canned"

    def connect(session):
        O.DEVICE_INFO_SHA, O.R.run_helper = O.hashlib.sha256(info).hexdigest(), runs
        msc = ct1_sim.SimDriver("msc")
        service.phase_a(session, msc)
        cam = O.make_sim(O.R.library(), {"/usr/share/pmbp/DeviceInfo.xml": info, **left}, None)
        cams.append(cam)
        return cam
    cams = []
    with tempfile.TemporaryDirectory() as folder:
        P.REPORTS = O.REPORTS = Path(folder)
        P.YOURS = P.REPORTS / "installer"
        P.time = types.SimpleNamespace(sleep=lambda _s: None)
        builtins.input = lambda *_: typed.pop(0) if typed else ""
        service.connect = connect

        def step(*argv, there=None, main=P.main):
            left.clear()
            left.update(there or {})
            before = len(sent)
            O.DEVICE_INFO_SHA = real[4]
            try:
                rc, out = quiet(main, list(argv))
            finally:
                O.DEVICE_INFO_SHA = real[4]
                O.R.make_sim = real[9]
            for d in P.REPORTS.glob("CT6_2*"):                 # two steps in the same second would ask for the same folder
                d.rename(P.REPORTS / f"CT6_1{next(n):05d}_og4224{d.name.split('_og4224')[1]}")
            assert re.search(r"--(?!rehearse|without-belt)[a-z]", out) is None, "it names an option that is not here"
            return rc, out, sent[before:]
        try:
            yield step
        finally:
            (service.connect, P.REPORTS, P.YOURS, O.REPORTS, O.DEVICE_INFO_SHA, P.time, builtins.input, O.R.run_helper, O.set_up, O.R.make_sim) = real


def the_refusals():
    typed = []
    with contextlib.closing(E.World("t300")) as w, camera(w, {"beltoff": report("belt-off", *GOOD["belt-off"])}, typed) as step:
        for s in ("trial-1", "trial-2", "trial-3", "install", "belt-on", "belt-trial", "compare", "mend"):
            rc, out, sent = step(s)
            assert rc == 2 and sent == [] and "this is missing" in out and "Nothing was sent" in out, (s, out)
        assert "Run `look` first" in refused(step, "uninstall") and "an earlier `look` or `copy`" in refused(step, "uninstall")
        rc, out, sent = step("belt-off")                       # the phrase was not typed
        assert rc == 2 and sent == [] and "Nothing was sent" in out
        typed.append("BELT OFF")
        rc, out, sent = step("belt-off")
        assert rc == 0 and sent == ["beltoff"] and "\nDONE. " in out, out[-900:]
        rc, out, sent = step("look", there={"/tmp_wbshd/readcheck_result.txt": b"another tool's"})
        assert rc == 1 and sent == [] and "NOT COMPLETED" in out, out[-900:]
        assert "still has a report from another tool" in out and "battery out for 10 seconds" in out
        rc, out, sent = step()                                 # without a step: what is done and what comes next
        assert rc == 0 and sent == [] and "INSTALLED ON ONE REAL CAMERA ONLY" in out and "Next:" in out
        rc, out, sent = step("card", str(DIST / "manifest.json"))
        assert rc == 1 and "IT DOES NOT SERVE" in out and P.card_checked() is None
        assert w.flash_log == [] and w.usr.log == []
        if E.OWN is None:                                      # a camera whose script is not the factory one of 2.02: nothing is made for it
            rc, out, sent = step("look")
            assert rc == 1 and sent == ["look"] and "NOT COMPLETED" in out and not P.YOURS.exists(), out[-900:]
        for s in P.STEPS:
            if s not in ("compare", "mend") and not MAN["helpers"][P.STEPS[s][0]]["holes"] or s == "look":
                rc, out, sent = step(s, "--rehearse")
                assert rc == 0 and sent == [] and "The USB port was not touched." in out, (s, out)
    print("PASS  nothing is sent without the steps before it, without its phrase, or to a camera that is not as expected")


def the_other_copy():
    """The camera still has the report of a step done from another folder. Only the ones that leave nothing halfway are saved and let the next try go on;
    and where a step that writes may have been cut, nothing here says to take the battery out."""
    O, there, typed = P.O, lambda raw: {"/tmp_wbshd/readcheck_result.txt": raw}, []
    for s, (*_, title) in P.STEPS.items():
        assert title.endswith("reads only") is (s not in P.WRITES), s
        assert O.OURS.match(P.first_lines(s))[1].decode() == title
    assert all(O.OURS.match(O.first_lines(m))[1].decode().endswith(("reads only", "nothing written to the flash")) for m in O.MODES)
    head = O.first_lines("check") + b"COMPAT=YES\nOUTCOME: COMPAT_DONE\n"
    check = head + f"== done, bytes written before this line: {len(head)}\n".encode()
    saved = lambda name: sorted(P.REPORTS.glob("*/" + name))
    with contextlib.closing(E.World("t300")) as w, camera(w, {"status": report("status", *GOOD["status"]), "beltoff": report("belt-off", *GOOD["belt-off"])}, typed) as step:
        for main, name in ((P.main, "status"), (O.main, "check")):
            for old in (check, report("look", *GOOD["look"]), report("belt-place", *GOOD["belt-place"])):
                n = len(saved(O.OTHER))
                rc, out, sent = step(name, there=there(old), main=main)
                assert rc == 1 and sent == [] and O.LEFT in out and "battery" not in out and [f.read_bytes() for f in saved(O.OTHER)].count(old) == 1 and len(saved(O.OTHER)) == n + 1, out[-900:]
                rc, out, sent = step(name, there=there(old), main=main)
                assert len(sent) == 1 and "the one already saved here" in out, out[-900:]
                for f in saved(O.OTHER):
                    f.unlink()
            for old in (check[:-1], b"another tool's", b""):
                rc, out, sent = step(name, there=there(old), main=main)
                assert rc == 1 and sent == [] and "still has a report from another tool" in out and not saved(O.OTHER), out[-900:]
            for s in ("trial-1", "trial-2", "trial-3", "uninstall", "install", "mend", "belt-on"):
                for old in (report(s, *GOOD[s])[:-1], P.first_lines(s)) + ((report(s, *GOOD[s]),) if main is O.main and s != "belt-on" else ()):
                    rc, out, sent = step(name, there=there(old), main=main)
                    assert rc == 1 and sent == [] and "Do NOT switch the camera off" in out and "out for 10" not in out and not saved(O.OTHER) and not saved(P.PREVIOUS), (s, out[-900:])
            rc, out, sent = step(name, there=there(report("belt-on", *GOOD["belt-on"])), main=main)
            assert rc == 1 and sent == [] and O.LEFT_BELT in out and "out for 10" not in out, out[-900:]
            typed.append("BELT OFF")
            rc, out, sent = step("belt-off", there=there(report("belt-on", *GOOD["belt-on"])))
            assert rc == 0 and sent == ["beltoff"], out[-900:]
            for f in saved(O.OTHER):
                f.unlink()
        rc, out, sent = step("look", there=there(report("install", *GOOD["install"])))
        assert rc == 1 and sent == [] and P.EARLIER in out and len(saved(P.PREVIOUS)) == 1, out[-900:]
        assert w.flash_log == [] and w.usr.log == []
    print("PASS  a report left by another copy: saved, and the next try goes on; if it may be of a write that was cut, the camera stays on")


def the_ram_test():
    """What 2-load and 3-status leave in reports/ is what `permanent.py` looks for before it lets anything be written."""
    ram = lambda n: (H.ROOT / f"dist/t300/libJit_og4224_{n}.so").read_bytes()
    with contextlib.closing(E.World("t300")) as w, tempfile.TemporaryDirectory() as folder:
        w.usb(ram("ramtest"))
        w.wait(12)
        for what in ("on", "movie", "photo", "off"):
            assert not P.ram_tested(Path(folder)), what
            if what in ("on", "off"):
                w.hold(2)
            else:
                w.mode(E.MOVIE if what == "movie" else E.PHOTO)
            w.wait(8)
            d = Path(folder) / f"CT6_{what}_og4224_status"
            d.mkdir()
            (d / "readcheck_result.txt").write_bytes(w.usb(ram("status"), raw=True))
        assert P.ram_tested(Path(folder))
    print("PASS  the RAM test counts once it has been switched on, used in movie mode and switched off")


def the_whole_way():
    """Your own camera's script, and every step as it would be done: the real helpers in the simulated camera, through permanent.py and the USB kit."""
    if E.OWN is None:
        print("SKIPPED  the whole way: it needs your own camera's start-up script (reports/installer/startBTCore.sh)")
        return
    real, P.rescue_copy.why_not = P.rescue_copy.why_not, lambda raw: None if raw.startswith(P.first_lines("copy")) else "no"
    real_report, P.rescue_copy.report = P.rescue_copy.report, lambda raw, folder: True
    typed, canned = [], {P.STEPS[s][0]: report(s, *GOOD[s]) for s in ("copy", "belt-look", "belt-trial", "belt-on", "belt-off")}
    try:
        with contextlib.closing(E.World("t300")) as w, camera(w, canned, typed) as step:
            def do(s, *more, says="\nDONE. ", rc=0):
                typed[:] = [P.PHRASES[s]] if s in P.PHRASES else []
                r, out, sent = step(s, *more)
                assert r == rc and says in out, (s, out[-1800:])
                assert sent == [P.STEPS[s][0]], (s, sent)
                return out
            w.special["/tmp_bt/startBTCore.sh.log"] = b"normal 1\n"          # a script ran when the battery went in: both leave this
            w.special["/proc/77/comm"] = b"bsa_server\n"
            assert "This is the first look" in do("look") and (P.YOURS / "startBTCore.sh").read_bytes() == E.OWN
            assert "The same, byte for byte" in do("look")
            do("copy")
            assert w.flash_log == [] and w.usr.log == []

            def ram_test():
                w.usb((H.ROOT / "dist/t300/libJit_og4224_ramtest.so").read_bytes())
                w.wait(12)
                w.hold(2)
                w.wait(6)
                w.mode(E.MOVIE)
                w.wait(6)
                w.mode(E.PHOTO)
                w.wait(8)
                w.hold(2)
                w.wait(6)
            ram_test()
            do("status")
            assert P.ram_tested(), "the RAM test as a person does it"
            do("trial-1")
            assert step("trial-2")[0] == 2
            do("belt-look")
            (P.REPORTS / "rescue_card.json").write_text(json.dumps({"when": "today", "where": "D:"}), encoding="utf8")
            do("belt-trial")
            assert "The belt is ON" in do("belt-on")
            do("trial-2")
            w.on_flash = lambda op, path, _: (op, path) != ("write", BT)           # a flash that takes nothing: it says so, and that step comes back
            do("trial-2", says="NOT COMPLETED", rc=1)
            w.on_flash = None
            assert P.ladder()[-1] == "trial-1"
            do("trial-2")
            do("trial-3")
            assert bytes(w.files[BT]) == S.with_line(E.OWN, MAN["line_digits"].encode())[0] and DAEMON not in w.files
            do("belt-off")
            w.battery_out()
            w.special["/tmp_bt/o"] = b""                       # and this time the one with the start line ran
            do("status")
            assert P.ladder()[-1] == "line"
            do("uninstall")
            assert bytes(w.files[BT]) == E.OWN and P.ladder() == list(P.LADDER[:-1])
            do("belt-on")
            do("install", says="run 2-load.cmd", rc=1)         # the battery was out: the program is not in RAM
            assert DAEMON not in w.files and bytes(w.files[BT]) == E.OWN
            ram_test()
            assert "Installed. Open gate still has to be switched on with C1" in do("install")
            assert P.ladder() == list(P.LADDER) and bytes(w.files[DAEMON]) == (H.ROOT / "build/t300/opengated_lean").read_bytes()
            do("belt-off")
            w.battery_out()
            w.wait(12)
            w.hold(2)
            w.wait(5)
            assert w.running() and w.state() == "open gate"
            earlier = w.usb((P.YOURS / MAN["helpers"]["trialfile"]["file"]).read_bytes(), raw=True)            # a report of a step that wrote, not saved here
            r, out, sent = step("status", there={"/tmp_wbshd/readcheck_result.txt": earlier})
            assert r == 1 and sent == [] and P.EARLIER in out and len(list(P.REPORTS.glob("*/" + P.PREVIOUS))) == 1, out[-900:]
            typed.append("")
            r, out, sent = step("uninstall", there={"/tmp_wbshd/readcheck_result.txt": earlier})
            assert r == 0 and sent == ["uninstall"] and DAEMON not in w.files and bytes(w.files[BT]) == E.OWN, out[-900:]
    finally:
        P.rescue_copy.why_not, P.rescue_copy.report = real, real_report
    print("PASS  the whole way, with the real helpers: look, copy, RAM test, trials, battery, uninstall, install, and out again")


def the_rescue():
    """The tapes and the light, on paper: a made-up camera. No Raspberry Pi and no camera here."""
    import light
    import tape
    import updater_mark
    import wire
    rnd = random.Random(7)
    some = rnd.randbytes
    r = {"zone": some(65536), "from": 8000, "table": some(512), "disk_sector": 100, "head": some(2048), "script": 8, "key": 0x12345678}
    s = [(9000 + k, some(512), some(512)) for k in range(3)]
    reads, writes = tape.program(False), tape.program(True)
    code = lambda p: [struct.unpack_from("<I", p, i)[0] for i in range(0, len(p) - 3, 4)]
    assert len(reads) < len(writes) and code(reads) != code(writes)
    with tempfile.TemporaryDirectory() as d:
        assert [p.name for p in tape.make(r, Path(d))] == ["0-question.tape", "1-look.tape"], "the ones that write have to be asked for"
        assert [p.name for p in updater_mark.make({"sectors": s}, r["key"], r["table"], Path(d))] == ["4-look-mark.tape"]
        every = tape.make(r, Path(d), True)[1:4] + updater_mark.make({"sectors": s}, r["key"], r["table"], Path(d), True)
        for p in every:
            label, data = wire.load(p)
            c, mem = wire.changes(wire.unpack(data) * 2), {}
            for key, first in ((r["key"], True), (r["key"], False)):
                mem.clear()
                at = wire.receive(c, c[-1][0], key, lambda a, b: mem.update({a + i: x for i, x in enumerate(b)}), key_first=first)
                got = bytes(mem[wire.LOAD + i] for i in range(len(mem)))
                length, crc = struct.unpack_from("<II", got, 16)
                assert at == wire.LOAD and got[8:16] == b"OGRESCAT" and len(got) == 24 + length and zlib.crc32(got[24:]) == crc, p.name
            try:
                wire.receive(c, c[-1][0], r["key"] ^ 1, lambda *_: None)
                raise AssertionError("another camera's key was taken")
            except wire.Wrong as e:
                assert e.light == (1, 2)
            assert ("WRITES" in label["what"].upper()) == (p.name[0] in "23567"), label

    def flashes(what, count, mode, mask, det):
        m = bytes([0xA0 | mode, what << 4 | min(count, 15), mask & 255, mask >> 8]) + struct.pack("<I", det)
        m += bytes([zlib.crc32(m) & 255])
        out, t = [], 0.0
        plan = [(0, 2.5), (1, 1.5), (0, 1.5)]
        for g in (what, min(9, count)):
            plan += [(1, .25), (0, .35)] * g + [(0, 1.2)]
        for b in [1] * 6 + [0] + [x >> j & 1 for x in m for j in range(7, -1, -1)]:
            plan += [(b, .07), (1 - b, .07)]
        for v, how in plan * 3:
            out.append((t, v))
            t += how
        return out, t
    for what in range(1, 9):
        for mode in light.MODE:
            count, mask, det = rnd.randint(1, 15), rnd.getrandbits(16), rnd.getrandbits(32)
            said = light.read(*flashes(what, count, mode, mask, det))
            assert said.startswith(f"{what} and {count}: ") and light.MODE[mode] in said, said
    print("PASS  the rescue tapes give back their program, another key is refused, the ones that only read are the default, and the light is understood")


if __name__ == "__main__":
    for f in (the_files, the_script, another_version_was_here, the_words, the_order, the_refusals, the_other_copy, the_ram_test, the_whole_way, the_rescue):
        f()
