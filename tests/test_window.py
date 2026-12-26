# SPDX-License-Identifier: GPL-3.0-or-later
"""The window: what it asks for next, what it says when something goes wrong, that nothing is written without holding the button, and that every
language is whole and fits on the screen.

    .venv/Scripts/python.exe -X utf8 tests/test_window.py

With your own camera's start-up script in reports/installer/ it also goes the whole way with the real helpers, in the simulated camera."""
import contextlib
import os
import pickle
import random
import shutil
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pretend as Q

T, F, L, P = Q.T, Q.F, Q.L, Q.P
SEEN: dict[str, F.Page] = {}                                   # every screen that came up, to draw them all later
WAY = ["check", "load", "used", "look", "copy", "belt-look", "belt-trial", "trial-1", "belt-on", "trial-2", "trial-3", "belt-off", "status", "belt-on", "uninstall", "belt-off", "look", "load",
       "belt-on", "install", "belt-off", "status"]


@contextlib.contextmanager
def place(from_disk=False):
    with tempfile.TemporaryDirectory() as d:
        clock = Q.Clock()
        with Q.Here(Path(d), clock), contextlib.nullcontext() if from_disk else Q.Remembered():
            yield Path(d), clock, Q.Pretend(Path(d), clock)


def go(flow, seconds=2.0):
    """Time goes by, as in the window."""
    for _ in range(max(1, int(seconds / .25))):
        flow.clock.t += .25
        flow.tick()
        keep(flow)


def keep(flow):
    p = flow.page()
    SEEN.setdefault(p.key, p)
    assert p.act != "hold" or flow.ready()
    return p


def person(flow, hands, clock, card="good"):
    """Does what the screen says, once. Returns False when there is nothing more to do."""
    p = keep(flow)
    if p.act == "hold":
        assert flow.held()
    elif p.act == "menu":
        flow.press(p.choices[0][0] if flow.memory.goal else "install" if "install" in [c[0] for c in p.choices] else "goon")
    elif p.act == "buttons":
        name = p.choices[0][0]
        if name == "out":
            flow.press("out")
            hands.battery()
            go(flow, 11)
            hands.plug()
        elif name == "keep":
            with tempfile.TemporaryDirectory() as to:
                flow.keep(to)
        elif name == "back" and p.key.split()[0] in ("installed", "removed", "healthy", "tested"):
            return False
        else:
            flow.press(name)
    elif p.act == "wait":
        if p.key.startswith(("replug", "stop", "use", "cable")):
            hands.unplug()
            go(flow)
            if p.key.startswith("use"):
                hands.test()
            if not p.key.startswith("cable"):
                hands.plug()
        elif p.key.startswith("connect"):
            hands.plug()
        elif p.key.startswith("card"):
            hands.reader = [Path(card)]
    go(flow)
    hands.reader = [] if flow.card else hands.reader
    return True


def until_the_end(flow, hands, clock, turns=200):
    for _ in range(turns):
        if not person(flow, hands, clock):
            return flow.page().key.split()[0]
    raise AssertionError(("it does not end", flow.page(), hands.did))


def the_whole_way():
    with place() as (root, clock, hands):
        flow = F.Flow(hands, clock=clock)
        assert until_the_end(flow, hands, clock) == "installed" and hands.did == WAY, hands.did
        assert hands.line and hands.program and hands.alive and not hands.belt
        # the window closed and opened again at any moment: it goes on from there, whatever the camera was at
        for n in range(3):
            assert F.Flow(hands, clock=clock).plan.install() == "installed"
        flow.press("back")
        go(flow)
        hands.unplug()
        go(flow)
        hands.plug()
        go(flow)
        assert [c[0] for c in keep(flow).choices] == ["look", "remove"]
        flow.press("look")
        assert until_the_end(flow, hands, clock) == "healthy" and hands.did[len(WAY):] == ["status"]
        flow.press("back")
        flow.press("remove")
        n = len(hands.did)
        assert until_the_end(flow, hands, clock) == "removed" and hands.did[n:] == ["status", "belt-on", "uninstall", "belt-off", "look"], hands.did[n:]
        assert not (hands.line or hands.program or hands.belt)
        flow.press("back")                                     # and in again: it does not begin from nothing
        flow.press("goon")
        n = len(hands.did)
        assert until_the_end(flow, hands, clock) == "installed" and hands.did[n:] == ["load", "belt-on", "install", "belt-off", "status"], hands.did[n:]
        hands.program = hands.alive = False                    # it took itself out
        flow.press("look")
        hands.unplug()
        go(flow)
        hands.plug()
        go(flow, 4)
        assert keep(flow).key.startswith("asleep")
        flow.press("back")
        flow.press("goon")
        n = len(hands.did)
        assert until_the_end(flow, hands, clock) == "installed" and hands.did[n:] == ["belt-on", "uninstall", "belt-off", "look", "load", "belt-on", "install", "belt-off", "status"], hands.did[n:]
    with place() as (root, clock, hands):                      # closed after every step
        hands.old = True                                       # and a camera that needs belt-place
        done, way = 0, [*WAY[:6], "belt-place", *WAY[6:]]
        for _ in range(400):
            flow = F.Flow(hands, clock=clock)
            go(flow, 2)
            if not person(flow, hands, clock):
                break
            while flow.run is not None:
                go(flow, .5)
        assert hands.did == way, hands.did
    with place() as (root, clock, hands):                      # the temporary one, every day: once it has been tried, loading it is all there is to do
        for day in range(3):
            flow = F.Flow(hands, clock=clock)
            hands.plug()
            go(flow)
            flow.press("try")
            go(flow, 4)
            for _ in range(4):
                if keep(flow).key.startswith(("use", "loaded")):
                    break
                person(flow, hands, clock)
            assert keep(flow).key.startswith("loaded" if day else "use"), (day, flow.page().key)
            hands.unplug()
            go(flow)
            assert keep(flow).key.startswith("loaded" if day else "use")
            hands.test()
            if day < 2:                                        # plugged in again, it looks at how it went. It does not have to be
                hands.plug()
                go(flow, 4)
                assert keep(flow).key.startswith("tested")
            flow.press("back")
            hands.unplug()
            go(flow)
            hands.battery()
        assert hands.did == ["check", "load", "used", "used", "load", "used", "used", "load"], hands.did      # nobody told the window that the battery was out: it looks first
    with place() as (root, clock, hands):                      # only to try it
        flow = F.Flow(hands, clock=clock)
        hands.plug()
        go(flow)
        flow.press("try")
        go(flow, 4)
        for _ in range(4):
            if keep(flow).key.startswith("use"):
                break
            person(flow, hands, clock)
        hands.unplug()
        go(flow)
        hands.test("on")                                       # not all of it
        hands.plug()
        go(flow, 4)
        assert flow.again and "use.again" in keep(flow).key
        hands.unplug()
        go(flow)
        hands.test()
        hands.plug()
        go(flow, 4)
        assert keep(flow).key.startswith("tested") and hands.did == ["check", "load", "used", "used"]
        hands.unplug()                                         # the battery was out, and nobody told the window: it is loaded again
        hands.battery()
        flow.memory.goal, flow.memory.since = "install", ""
        shutil.rmtree(next(root.glob("CT6_*og4224_status")))
        for d in root.glob("CT6_*og4224_status"):
            (d / "readcheck_result.txt").write_bytes(hands.report("used"))
        flow.memory.marks |= {"warn": "2", "prepare": "2"}
        flow.look()
        assert flow.action == "load"
        flow.press("back")
        flow.press("remove")                                   # it was only in RAM
        for _ in range(30):
            if not person(flow, hands, clock):
                break
        assert keep(flow).key.startswith("removed") and hands.did[4:] == ["status"] and not hands.ram, (keep(flow), hands.did)
    print("PASS  the whole way, closed and opened again after every step, out and in again, and only to try it")


NO_ANSWER = lambda h, s: (None, "the write got no answer; the result is not read", True)
SAYS = lambda *lines: lambda h, s: (T.report(s, *lines) if s in P.STEPS else Q.loader(L.TOOLS[s][1], *lines), "", True)
ENDS = {                                                       # what goes wrong: at which step, the screen, and the only step that goes next
    "wrong": ("check", lambda h, s: (None, "this is not a ZV-E1 with firmware 2.02; nothing else is sent", False), "fail wrong", None),
    "none": ("check", lambda h, s: (None, "libusb sees 2 Sony mass-storage and 0 Sony service devices; exactly one camera is needed. Check the driver", False), "fail none", None),
    "back": ("check", lambda h, s: (None, "the camera did not come back as a service device within 20 seconds", False), "fail back", None),
    "memory": ("check", lambda h, s: (None, "the camera's memory still has a report from another tool, or from another copy", False), "fail memory", None),
    "left": ("check", lambda h, s: (None, Q.O.LEFT, False), "fail left", None),
    "left_belt": ("check", lambda h, s: (None, Q.O.LEFT_BELT, False), "stop belt_stays", "belt-off"),
    "left_writer": ("check", lambda h, s: (None, "Previous report in RAM. Nothing written. Keep power on and review the saved session.", False), "stop uncertain", "status"),
    "leftover": ("check", lambda h, s: (None, "another tool left its own file in the camera's service folder", False), "fail leftover", None),
    "refused": ("check", "refused", "fail other", None),
    "incompatible": ("check", lambda h, s: (Q.loader("check", "COMPAT=NO"), "", True), "incompatible", None),
    "load": ("load", lambda h, s: (Q.closed(Q.O.first_lines("load") + b"!! the program did not report within 15 s\n"), "", True), "fail load", None),
    "read": ("look", NO_ANSWER, "fail read", None),
    "no_updater": ("belt-look", SAYS("!! the updater is not whole"), "no_updater", None),
    "tried": ("belt-look", SAYS("mode=0 mode5=0 others=0 version=0000", "!! no"), "stop tried", "belt-off"),
    "belt-trial": ("belt-trial", NO_ANSWER, "stop belt_stays", "belt-off"),
    "belt-on": ("belt-on", NO_ANSWER, "stop belt_stays", "belt-off"),
    "belt_half": ("belt-off", SAYS("the belt did not come off whole"), "stop belt_half", "belt-off"),
    "nothing sent": ("trial-1", lambda h, s: (None, "the camera did not come back as a service device within 20 seconds", False), "fail back", None),
    "unknown": ("trial-1", NO_ANSWER, "stop unknown", "status"),
    "cut": ("trial-2", lambda h, s: (None, "cut", True), "busy", None),
    "uncertain": ("trial-2", SAYS(T.YES), "stop uncertain", "status"),
    "danger": ("trial-3", SAYS("!! DANGER: the script is not whole. Do NOT switch the camera off"), "stop danger", "uninstall"),
    "beside": ("trial-2", SAYS("DANGER: what is beside the script changed"), "stop beside", "compare"),
    "open_usr": ("trial-3", SAYS("!! /usr stayed writable"), "stop open_usr", "status"),
    "locked": ("install", SAYS("!! /setting became read-only"), "stop locked", "status"),
    "no_place": ("belt-place", SAYS("!! no"), "fail no_place", None),
    "changed": ("look2", SAYS(*T.GOOD["look"], "CHANGED"), "stop changed", "look"),
    "earlier": ("trial-3", lambda h, s: (None, "earlier", False), "stop earlier", "uninstall"),
    "reports": ("uninstall", "reports", "fail reports", None),
}


def when_it_goes_wrong(part):
    for name, (at, wrong, key, after) in list(ENDS.items())[part::4]:
        with place() as (root, clock, hands):
            hands.old = at == "belt-place"
            at, nth = ("look", 2) if at == "look2" else (at, 1)
            flow, hands.at = F.Flow(hands, clock=clock), {(at, nth): "refused" if wrong == "reports" else wrong}
            for _ in range(200):
                if not hands.at:
                    break
                person(flow, hands, clock)
            if name == "reports":
                flow.log.write_text("put in reports/ the folder of an earlier `look` or `copy` of this same camera", encoding="utf8")
                flow.fail = None
                flow.running, flow.before = "uninstall", {r.folder for r in flow.plan.all}
                flow.ended(1)
            p, writes = keep(flow), [s for s in hands.did if s in P.WRITES]
            assert p.key.startswith(key), (name, p, hands.did)
            assert all(x not in p.body for x in ("battery",)) and p.act != "hold", "the cable has to come out first"
            if name == "cut":                                  # the PC stopped in the middle: it is not known, and it waits
                d = flow.plan.newest().folder
                os.utime(d, (time.time() - 301,) * 2)
                flow.look()
                p = keep(flow)
                assert p.key.startswith("stop unknown") and flow.due() == "status", p
                continue
            again = F.Flow(hands, clock=clock)                 # closed and opened: what matters is still there
            assert (again.trouble or (None,))[0] == (key.split()[1] if key.startswith("stop") else None), name
            if after is None:
                assert flow.fail and flow.due() is None
                go(flow, 5)
                assert [s for s in hands.did if s in P.WRITES] == writes, "it does not try again by itself"
                continue
            assert p.sky == "red" and p.links[-1] == "guide" and L.NEXT[key.split()[1]] == after
            if key == "stop unknown":
                assert flow.waiting() > 100 and flow.due() is None and "stop.wait" in p.label
                hands.unplug()
                go(flow)
                hands.plug()
                go(flow, 5)
                assert hands.did[-1] == at, "it waits two minutes"
                L.WAIT, real = 0, L.WAIT
            else:
                real = L.WAIT
            try:
                assert flow.due() == after, (name, flow.due())
                n = len(hands.did)
                for _ in range(6):
                    if len(hands.did) > n:
                        break
                    person(flow, hands, clock)
                assert hands.did[n] == after, (name, hands.did[n:])
            finally:
                L.WAIT = real
            assert until_the_end(flow, hands, clock, 300) == "installed" or name in ("danger", "earlier"), (name, hands.did)
    print(f"PASS  {len(list(ENDS)[part::4])} of {len(ENDS)} ways of going wrong: each has its screen, only the step that goes next can go, and closing the window does not hide it")


def a_disk_to_mend():
    with place() as (root, clock, hands):
        flow = F.Flow(hands, clock=clock)
        hands.at = {("trial-2", 1): SAYS("DANGER: what is beside the script changed"), ("compare", 1): SAYS("the 16 pieces are as in the copy: 0"),
                    ("mend", 1): SAYS("!! DANGER: it is not mended. Do NOT switch the camera off")}
        while ("compare", 1) in hands.at:
            person(flow, hands, clock)
        assert keep(flow).key.startswith("stop pieces") and flow.due() == "mend"
        while hands.at:
            person(flow, hands, clock)
        assert keep(flow).key.startswith("stop not_mended") and flow.due() == "compare"
        assert until_the_end(flow, hands, clock, 300) == "installed"
    print("PASS  a disk that is not as in the copy is compared, mended, and compared again")


def random_hands(seed):
    """Anyone, pressing anything, with the cable in and out and steps that fail. Nothing is written without the button held, and with trouble only its step goes."""
    rnd = random.Random(seed)
    with place() as (root, clock, hands):
        flow, held = F.Flow(hands, clock=clock), 0
        failures = [w for n, (_, w, *_r) in ENDS.items() if callable(w) and n not in ("cut", "changed", "tried", "belt_half", "no_updater")]
        for _ in range(260):
            p, trouble, before = keep(flow), flow.trouble, len(hands.did)
            what = rnd.random()
            if what < .30:
                person_ok = p.act != "hold"
                if person_ok:
                    with contextlib.suppress(AssertionError) if hands.belt or hands.cable else contextlib.nullcontext():
                        person(flow, hands, clock)
            elif what < .45 and p.act == "hold":
                assert flow.held()
                held += 1
            elif what < .60:
                hands.unplug() if hands.cable else hands.plug()
            elif what < .75 and p.choices:
                name = rnd.choice(p.choices)[0]
                if name not in ("keep",):
                    flow.press(name)
            elif what < .80:
                flow.press(rnd.choice(("back", "again", "go")))
            elif what < .84:
                assert flow.close()
                flow = F.Flow(hands, clock=clock)
            elif what < .88:
                hands.wrong = rnd.choice(failures)
            go(flow, rnd.choice((.25, 1, 3)))
            hands.reader = [Path(rnd.choice(("good", "bad")))] if rnd.random() < .3 else []
            new = hands.did[before:]
            assert sum(s in P.WRITES for s in hands.did) == held, (seed, new)
            assert not trouble or not new or new[0] in (L.NEXT[trouble[0]], "status" if L.NEXT[trouble[0]] in ("compare", "mend") else ""), (seed, trouble[0], new)
            if hands.wrong is None and flow.memory.goal and flow.action == "battery" and not flow.trouble and not flow.force:
                assert not flow.plan.belt, seed
    return held


def anyone(first=0):
    n = sum(random_hands(s) for s in range(first, first + 3))
    print(f"PASS  people {first + 1} to {first + 3}, pressing anything: {n} writes, and every one with its button held")


def not_while_it_works():
    with place() as (root, clock, hands):
        flow = F.Flow(hands, clock=clock)
        while flow.due() != "trial-1" or not flow.ready():
            person(flow, hands, clock) if flow.due() != "trial-1" else (hands.unplug(), go(flow), hands.plug(), go(flow))
        hands.seconds = 3600
        assert flow.held() and not flow.held() and not flow.close() and "no_close" in keep(flow).key
        for name in ("back", "remove", "try", "again", "battery"):
            flow.press(name)
            assert flow.running == "trial-1" and flow.memory.goal == "install"
        hands.unplug()
        go(flow, 5)
        assert flow.running == "trial-1" and hands.did.count("trial-1") == 1
    with place() as (root, clock, hands):                      # a PC that is not ready, and one without the driver
        hands.components = False
        flow = F.Flow(hands, clock=clock)
        assert keep(flow).key.startswith("setup")
        hands.seconds = 3600
        flow.press("setup")
        assert keep(flow).key.startswith("setupbusy")
        flow.running, flow.run, hands.seconds, hands.components = None, None, 0, False
        flow.setup = "setupbad"
        keep(flow)
        flow.press("setup")
        go(flow)
        assert keep(flow).key.startswith("connect")
        hands.now = "other"
        go(flow)
        assert "connect.other" in keep(flow).key
    with place() as (root, clock, hands):                      # a PC where the camera is a disk: Windows has to give permission, and nothing goes to the camera before
        hands.on, hands.says = False, False
        flow = F.Flow(hands, clock=clock)
        hands.plug()
        go(flow)
        assert keep(flow).key.startswith("home")
        flow.press("try")
        go(flow, 5)
        assert keep(flow).choices[0] == ("permit", "driver.ok") and not hands.did
        flow.press("permit")                                   # the person says no
        go(flow, 5)
        assert keep(flow).key.startswith("driver ") and not hands.did
        hands.on = True                                        # yes, but something is using the card
        flow.press("permit")
        hands.now = "driver"
        go(flow)
        assert keep(flow).key.startswith("driver busy") and flow.page().act == "busy"
        go(flow, 25)
        assert keep(flow).key.startswith("driver bad") and not hands.did
        hands.unplug()
        go(flow)
        hands.plug()
        go(flow, 5)
        assert hands.did == ["check"]
    for then in ("driver", "ready"):                           # in service mode Windows took too long: the same step goes on from there, once, without touching the cable
        with place() as (root, clock, hands):
            flow = F.Flow(hands, clock=clock)
            flow.press("try")
            late = lambda h, s: (setattr(h, "now", then), (None, "EXPECTED on a first run: the camera is in service mode", False))[1]
            hands.at[("check", 1)] = hands.at[("check", 2)] = late
            hands.plug()
            go(flow, 5)
            assert flow.fail is None and len(hands.did) == 1 or then == "ready"
            hands.now = "ready"
            go(flow, 5)
            assert len(hands.did) == 2
            assert flow.fail == ("back", "check") and keep(flow)
            go(flow, 5)
            assert len(hands.did) == 2
    with place() as (root, clock, hands):                      # the camera has to stay on, and the window was closed: on opening it again, first the permission
        flow = F.Flow(hands, clock=clock)
        flow.press("install")
        while flow.due() != "trial-1":
            person(flow, hands, clock)
        hands.wrong = lambda h, s: (None, "the write got no answer; the result is not read", True)
        while hands.did[-1] != "trial-1":
            person(flow, hands, clock)
        n = len(hands.did)
        hands.unplug()
        hands.on = False
        flow = F.Flow(hands, clock=clock)
        go(flow)
        hands.plug()
        go(flow, 3)
        assert keep(flow).sky == "red" and flow.page().label.startswith("stop.wait")
        L.WAIT, real = 0, L.WAIT                               # two minutes later
        go(flow)
        assert keep(flow).sky == "red" and flow.page().choices == (("permit", "driver.ok"),) and len(hands.did) == n
        flow.press("permit")
        assert hands.now == "ready" and keep(flow).sky == "red" and flow.page().act != "buttons"
        go(flow, 3)
        assert hands.did[n:] == ["status"]
        L.WAIT = real
    print("PASS  while a step runs nothing else can be pressed and the window does not close; and a PC that is not ready is told so")


def the_copy():
    with place(from_disk=True) as (root, clock, hands), tempfile.TemporaryDirectory() as to:
        flow = F.Flow(hands, clock=clock)
        while flow.action != "keep":
            person(flow, hands, clock)
        (root / "installer").mkdir()
        (root / "installer/startBTCore.sh").write_bytes(b"script")
        real, F.shutil.copyfile = F.shutil.copyfile, lambda a, b: Path(b).write_bytes(b"cut short")
        flow.keep(to)
        F.shutil.copyfile = real
        assert flow.bad_folder and flow.action == "keep" and "keep.bad" in keep(flow).key, "a copy that is not whole is not taken as good"
        flow.keep(to)
        out = [p.relative_to(to).parts[-1] for p in Path(to).rglob("*") if p.is_file()]
        assert not flow.bad_folder and flow.action != "keep" and {"readcheck_result.txt", "startBTCore.sh"} <= set(out), out
    print("PASS  the rescue copy is read back where it was saved")


def the_window_itself():
    """The mouse and the keyboard on the real window: what writes needs its button held to the end, and a language is one press away at any moment."""
    import tkinter as tk

    import tragaluz as W
    with place() as (root_, clock, hands):
        flow = F.Flow(hands, clock=clock)
        while flow.due() != "trial-1":
            person(flow, hands, clock)
        for _ in range(2):
            hands.unplug() if hands.cable else hands.plug()
            go(flow)
        root = tk.Tk()
        w = W.Window(root, flow, "es", 1)
        root.update()

        def seconds(n):
            for _ in range(round(n / .1)):
                clock.t += .1
                w.animate()
            root.update()

        def at(name, event="<ButtonPress-1>"):
            x0, y0, x1, y1 = next(s[1] for s in w.spots if s[0] == name)
            for e in ("<Motion>", event):
                w.c.event_generate(e, x=int((x0 + x1) / 2), y=int((y0 + y1) / 2))
            root.update()

        def shown():
            return {w.c.itemcget(i, "text") for i in w.c.find_all() if w.c.type(i) == "text"}
        writes = lambda: [s for s in hands.did if s in P.WRITES]
        n = len(writes())
        assert w.page.act == "hold" and W.words("es")["hold"] in shown()
        at("hold")
        seconds(1.2)
        w.c.event_generate("<ButtonRelease-1>", x=5, y=5)      # let go too soon
        root.update()
        seconds(3)
        assert len(writes()) == n and w.press_at is None
        w.focus = 0                                            # Enter does not hold anything
        w.go()
        seconds(3)
        assert len(writes()) == n
        at("hold")
        seconds(1)
        w.let_go()                                             # another window came to the front
        seconds(3)
        assert len(writes()) == n
        for lang in ("ja", "de"):
            at("tongue_" + lang)
            assert W.words(lang)["hold"] in shown() and L.Memory().lang == lang and len(writes()) == n
        hands.seconds = 3600                                   # and now to the end; while it runs, the languages still go, and the window stays
        w.focus = 0
        w.go(True)
        seconds(1.3)
        assert len(writes()) == n
        seconds(.4)
        assert len(writes()) == n + 1 and flow.running == "trial-1" and w.page.act == "busy"
        at("tongue_fr")
        assert W.words("fr")["busy.write.t"] in " ".join(shown()) or w.lang == "fr"
        w.close()
        assert root.winfo_exists() and w.page.small == "no_close"
        at("detail")
        assert w.panel and w.panel.winfo_exists()
        at("tongue_es")
        assert w.lang == "es" and w.panel and W.words("es")["detail_close"] in [b.cget("text") for b in w.panel.winfo_children()[0].winfo_children()]
        w.focus = 0
        w.go(True)                                             # with the detail open, nothing behind it can be pressed
        w.detail(False)
        assert w.panel is None and len(writes()) == n + 1
        flow.running, flow.run = None, None
        w.close()
        try:
            assert not root.winfo_exists()
        except tk.TclError:
            pass
        said, real = [], W.ctypes.windll                       # something that nobody foresaw: said once, and the window goes on
        W.ctypes.windll = type("w", (), {"user32": type("u", (), {"MessageBoxW": staticmethod(lambda *a: said.append(a[1]))})})
        W.HERE, here = root_ / "window", W.HERE
        try:
            for _ in range(3):
                try:
                    raise ValueError("nobody foresaw this")
                except ValueError:
                    W.fault(*sys.exc_info())
        finally:
            W.ctypes.windll, W.HERE = real, here
        assert len(said) == 1 and "nobody foresaw this" in said[0]
    print("PASS  the window itself: a button let go too soon writes nothing, Enter writes nothing, the language changes at any moment, and it does not close in the middle")


def the_languages(scale):
    """The same words in every language, with the same numbers in them; and all of them fit."""
    import tkinter as tk

    import tragaluz as W
    en = W.words("en")
    source = "".join((Q.T.H.ROOT / "window" / f).read_text(encoding="utf8") for f in ("flow.py", "tragaluz.py"))
    fields = lambda s: sorted(n for _, n, _, _ in string.Formatter().parse(s) if n is not None)
    for lang in W.LANGUAGES:
        w = W.words(lang)
        assert list(w) == list(en), (lang, set(w) ^ set(en))
        for k, s in w.items():
            assert s.strip() == s and s and fields(s) == fields(en[k]) and s.count("\n") == en[k].count("\n"), (lang, k)
            assert lang == "en" or s != en[k] or k in ("p2", "p3", "p4"), (lang, k, "is still in English")
        for must in ("MSC", "2.02", "C1", "16:9", "3:2", "OPEN GATE", "BODYDATA.DAT", "Python"):
            assert must in "".join(w.values()), (lang, must)
    assert {p.stem for p in (Path(W.HERE) / "texts").glob("*.json")} == set(W.LANGUAGES) and "Tragaluz" in source
    root = tk.Tk()
    root.withdraw()

    class Still:
        """A flow that only shows one screen."""
        clock, count = staticmethod(lambda: 0), None

        class memory:
            lang = None

            @staticmethod
            def save():
                pass

        def page(self):
            return self.p

        def values(self):
            return {"n": 27, "m": 27, "failed": "12"}
    still = Still()
    still.p, bad, n = next(iter(SEEN.values())), [], 0
    used = set()
    for key, p in SEEN.items():
        used |= {k for x in (p.title, p.body, p.small, p.label, *(y for c in p.choices for y in c[1:])) if x for k in x.split(":")}
    never = {k for k in en if "." in k and k not in used}
    assert not never, ("words that no screen says", never)
    window = W.Window(root, still, "en", scale)
    same = {(p.title, p.body, p.small, p.act, p.choices, p.label, p.links, p.at is None, p.sky == "red"): p for p in SEEN.values()}        # those with the same words are drawn once
    window.logs = lambda: [Path("x")]
    for lang in W.LANGUAGES:
        window.lang, window.words = lang, W.words(lang)
        for p in same.values():
            still.p = p
            window.draw()
            n += 1
            edge = [window.c.bbox(i) for i in window.c.find_all() if window.c.type(i) == "text"]
            if not window.fits or any(b[0] < 0 or b[2] > W.W * scale or b[3] > W.H * scale for b in edge):
                bad.append((lang, p.key, scale))
            assert sum(s[0].startswith("tongue_") for s in window.spots) == len(W.LANGUAGES), "every language is on every screen"
    root.destroy()
    assert not bad, (len(bad), bad[:20])
    print(f"PASS  {len(W.LANGUAGES)} languages, {len(en)} texts each, {len(SEEN)} screens at {scale:.0%}, {n} drawings, and everything fits")


class Real(F.Hands):
    """The real tools and helpers, in the simulated camera. Only the belt and the copy answer from paper, as in test_permanent.py."""

    def __init__(self, world, step, typed, clock):
        self.world, self.tool, self.typed, self.clock = world, step, typed, clock
        self.cable, self.now, self.reader, self.belt, self.did = False, "none", [], False, []

    device, cards = lambda self: self.now, lambda self: self.reader
    ready, rest, helping = lambda self: True, lambda self: None, lambda self: True

    def plug(self):
        self.cable, self.now = True, "ready"

    def unplug(self):
        self.cable, self.now = False, "none"

    def battery(self):
        assert not self.cable and not self.belt
        self.world.battery_out()
        self.world.special["/tmp_bt/o"] = b""                  # the script with the start line leaves this when it runs
        self.world.wait(12)

    def test(self):
        for do in (lambda: self.world.hold(2), lambda: self.world.mode(T.E.MOVIE), lambda: self.world.mode(T.E.PHOTO), lambda: self.world.hold(2)):
            do()
            self.world.wait(8)

    def start(self, step, words="", where=""):
        when, folder = self.clock.stamp(), P.REPORTS / "window"
        self.clock.t += 2
        folder.mkdir(exist_ok=True)
        log, before, code = folder / f"{when}_{step}.txt", set(P.REPORTS.glob("CT6_*")), 0
        if step == "card":
            (P.REPORTS / "rescue_card.json").write_text('{"when": "today", "where": "D:"}', encoding="utf8")
            log.write_text("IT SERVES.\n", encoding="utf8")
        else:
            assert self.cable and self.now == "ready"
            self.did.append(step)
            self.now, self.belt = "after", {"belt-on": True, "belt-off": False}.get(step, self.belt)
            if step in L.TOOLS:
                name = Q.O.MODES[L.TOOLS[step][1]][0]
                raw = self.world.usb((T.H.ROOT / f"dist/t300/libJit_og4224_{name}.so").read_bytes(), raw=True)
                d = P.REPORTS / f"CT6_{when}_og4224_{name}"
                d.mkdir()
                (d / "readcheck_result.txt").write_bytes(raw)
                log.write_bytes(raw)
                self.world.wait(12)
            else:
                self.typed[:] = [words] if words else []
                code, out, _ = self.tool(step)
                log.write_text(out, encoding="utf8")
                for d in set(P.REPORTS.glob("CT6_*")) - before:
                    d.rename(P.REPORTS / f"CT6_{when}_og4224{d.name.split('_og4224')[1]}")

        class Run:
            poll = staticmethod(lambda: code)
        return Run(), log


def with_the_real_files():
    """The window, permanent.py, the USB kit and the camera's own ARM files, all together. Only the camera is simulated."""
    E, S, BT, DAEMON = T.E, T.S, T.BT, T.DAEMON
    if E.OWN is None:
        print("SKIPPED  the way with the real files: it needs your own camera's start-up script (reports/installer/startBTCore.sh)")
        return
    real = P.rescue_copy.why_not, P.rescue_copy.report, L.now
    P.rescue_copy.why_not, P.rescue_copy.report = lambda raw: None if raw.startswith(P.first_lines("copy")) else "no", lambda raw, folder: True
    clock, typed = Q.Clock(), []
    L.now = clock.stamp
    canned = {P.STEPS[s][0]: T.report(s, *T.GOOD[s]) for s in ("copy", "belt-look", "belt-trial", "belt-on", "belt-off")}
    try:
        with contextlib.closing(E.World("t300")) as w, T.camera(w, canned, typed) as step:
            w.special["/tmp_bt/startBTCore.sh.log"], w.special["/proc/77/comm"] = b"normal 1\n", b"bsa_server\n"
            hands = Real(w, step, typed, clock)
            flow = F.Flow(hands, clock=clock)
            assert until_the_end(flow, hands, clock) == "installed" and hands.did == WAY, (hands.did, flow.said()[-1500:])
            assert bytes(w.files[BT]) == S.with_line(E.OWN, T.MAN["line_digits"].encode())[0] and bytes(w.files[DAEMON]) == (T.H.ROOT / "build/t300/opengated_lean").read_bytes()
            hands.unplug()
            w.wait(8)                                          # as the screen says: a few seconds in photo mode first
            w.hold(2)
            w.wait(5)
            assert w.running() and w.state() == "open gate"
            w.hold(2)
            w.wait(5)
            flow.press("back")
            flow.press("remove")
            go(flow)
            assert until_the_end(flow, hands, clock) == "removed" and hands.did[len(WAY):] == ["status", "belt-on", "uninstall", "belt-off", "look"], (hands.did, flow.said()[-1500:])
            assert bytes(w.files[BT]) == E.OWN and DAEMON not in w.files and not w.running()
    finally:
        P.rescue_copy.why_not, P.rescue_copy.report, L.now = real
    print("PASS  the way with the real files: the window installs, open gate works, and the window takes it out again")


PARTS = {"itself": the_window_itself, "real": with_the_real_files, "way": the_whole_way, "mend": a_disk_to_mend, "works": not_while_it_works, "copy": the_copy, **{f"wrong{n}": lambda n=n: when_it_goes_wrong(n) for n in range(4)},
         **{f"anyone{n}": lambda n=n: anyone(n) for n in range(0, 24, 3)}}


def main():
    """Every part in a process of its own, all at once; then the screens that came up, in every language."""
    if len(sys.argv) > 2:
        what, file = sys.argv[1:]
        if what in PARTS:
            PARTS[what]()
            Path(file).write_bytes(pickle.dumps(SEEN))
        else:
            SEEN.update(pickle.loads(Path(file).read_bytes()))
            the_languages(float(what))
        return
    with tempfile.TemporaryDirectory() as d:
        def together(jobs):
            run = [subprocess.Popen([sys.executable, "-X", "utf8", __file__, what, str(file)]) for what, file in jobs]
            if any([p.wait() for p in run]):
                raise SystemExit("FAILED")
        started = time.monotonic()
        together([(p, Path(d) / p) for p in PARTS])
        print(f"      {time.monotonic() - started:.0f} s; and now the drawings")
        for p in PARTS:
            for k, v in pickle.loads((Path(d) / p).read_bytes()).items():
                SEEN.setdefault(k, v)
        (Path(d) / "all").write_bytes(pickle.dumps(SEEN))
        together([(s, Path(d) / "all") for s in ("1", "1.5", "2")])
        print(f"      {time.monotonic() - started:.0f} s in all")


if __name__ == "__main__":
    main()
