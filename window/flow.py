# SPDX-License-Identifier: GPL-3.0-or-later
"""What the window shows at each moment, and what each press does. The drawing is in tragaluz.py, and what comes next is in plan.py.

A step that writes only goes when the person has held its button down on this very screen. Everything else that a step needs is asked for again by
tools/permanent.py, which is what runs: the window cannot skip any of it."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import NamedTuple

import devices
import driver
import plan as L

P, ROOT = L.P, L.ROOT
GUIDE = "https://github.com/AndrewCis/tragaluz/blob/main/RECOVERY.md"
NEEDS = ("usb", "libusb_package", "importlib_resources", "Cryptodome")
STEPS = (*L.TOOLS, *P.STEPS)
GOALS = {"try": "try", "install": "install", "goon": "install", "remove": "remove", "look": "look"}


class Page(NamedTuple):
    key: str                                                   # changes when the screen has to be drawn again
    sky: str = "day"                                           # night: nobody there. day: it can be touched. dusk: it is being read or written. red: leave it on
    level: int = 0                                             # how open the skylight is, from 16:9 (0) to 3:2 (6)
    title: str = ""
    body: str = ""
    small: str = ""
    act: str = ""                                              # menu, hold, buttons, wait, busy, count
    choices: tuple = ()                                        # (name, words, words below)
    label: str = ""
    seconds: float = 1.5                                       # how long it has to be held
    art: str = "plugged"                                       # plugged, out, moving, battery, camera
    at: int | None = None                                      # step of WAY
    links: tuple = ()


class Hands:
    """The real ones: Windows' list of devices, and the tools as programs of their own."""

    whole = (ROOT / "python/python.exe").is_file()             # the installer's folder brings its own Python, with the four components in it
    python = ROOT / ("python/python.exe" if whole else ".venv/Scripts/python.exe")
    helper = None                                              # driver.py as administrator, once the person has said yes

    def device(self) -> str:
        return devices.camera(devices.sony())

    def helping(self) -> bool:
        """The permission was given, and whoever puts the USB driver is there."""
        return driver.alive(self.helper)

    def permit(self) -> None:
        if not self.helping():
            self.helper = driver.permit()

    def cards(self) -> list[Path]:
        return devices.cards()

    def ready(self) -> bool:
        """The four components that talk to the camera are here."""
        return self.python.is_file() and all((ROOT / ("python" if self.whole else ".venv") / "Lib/site-packages" / n).is_dir() for n in NEEDS)

    def start(self, step: str, words: str = "", where: str = ""):
        """The step, on its own: if this window were to die, the step goes on. What it says goes to a file."""
        folder = P.REPORTS / "window"
        folder.mkdir(parents=True, exist_ok=True)
        log = folder / f"{L.now()}_{step}.txt"
        if step == "setup":
            line = [str(Path(sys.executable).with_name("python.exe")), "-I", "-B", "-X", "utf8", "-u", str(ROOT / "window/setup.py")]
        else:
            tool, word = L.TOOLS.get(step, ("permanent.py", step))
            line = [str(self.python), "-I", "-B", "-X", "utf8", "-u", str(ROOT / "tools" / tool), word, *([where] if where else [])]
        with log.open("wb") as out:
            p = subprocess.Popen(line, cwd=ROOT, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT, creationflags=0x08000000,
                                 env=os.environ | ({"TRAGALUZ_USB": "1"} if self.helping() else {}))
        try:
            p.stdin.write((words + "\n").encode())
            p.stdin.close()
        except OSError:                                        # it ended before it asked
            pass
        devices.awake(True)
        return p, log

    def rest(self) -> None:
        devices.awake(False)

    def open(self, what: str) -> None:
        webbrowser.open(what) if what.startswith("https:") else os.startfile(what)


def save_copy(source: Path, to: Path) -> Path:
    """The rescue copy, and the installer's files that go with it, read back and compared."""
    out = to / f"ZV-E1 rescue copy {source.name.split('_')[1]}"
    files = [f for d in (source, P.YOURS) if d.is_dir() for f in d.rglob("*") if f.is_file()]
    for f in files:
        there = out / f.relative_to(P.REPORTS)
        there.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, there)
        if hashlib.sha256(there.read_bytes()).digest() != hashlib.sha256(f.read_bytes()).digest():
            raise OSError(f"{there} is not as it was copied")
    return out


class Flow:
    STEADY = 1.5                                               # seconds that the camera has to have been there

    def __init__(self, hands, memory: L.Memory | None = None, clock=time.monotonic):
        self.hands, self.memory, self.clock = hands, memory or L.Memory(), clock
        self.run = self.log = self.running = None
        self.fail: tuple[str, str] | None = None
        self.device, self.seen, self.used = "none", clock(), False
        self.count = self.card = None
        self.force = self.again = self.closing = self.bad_folder = self.twice = False
        self.asked = 0.0
        self.setup = "" if hands.ready() else "setup"
        self.before: set = set()
        self.look()

    # ------------------------------------------------------------ what there is
    def look(self) -> None:
        self.plan = L.Plan(self.memory)
        self.trouble = self.plan.trouble()
        self.action = self.plan.next()
        self.looked = self.clock()

    def elsewhere(self) -> bool:
        """A step that this window did not start, or started before it was closed, is still running."""
        r = self.plan.newest()
        return bool(r and not r.finished and time.time() - r.folder.stat().st_mtime < 300)

    def waiting(self) -> int:
        """Seconds left before the camera is asked anything, when it is not known how a step ended."""
        if not self.trouble or self.trouble[0] != "unknown":
            return 0
        return max(0, int(L.WAIT - (time.time() - self.trouble[1].folder.stat().st_mtime)))

    def after(self) -> str:
        """The only step that goes after a bad end. Without a copy that serves there is nothing to compare with: then it looks at how the camera is."""
        step = L.NEXT[self.trouble[0]]
        return "status" if step in ("compare", "mend") and P.last_copy() is None else step

    def due(self) -> str | None:
        """The step that goes as soon as the camera is there."""
        if self.run or self.fail or self.setup or self.force or self.card or self.elsewhere():
            return None
        if self.trouble:
            return None if self.waiting() else self.after()
        return "used" if self.action == "use" else self.action if self.action in STEPS else None

    def ready(self) -> bool:
        return self.device == "ready" and not self.used and self.clock() - self.seen >= self.STEADY

    # ------------------------------------------------------------ time goes by
    def tick(self) -> None:
        now = self.clock()
        if self.run is not None:
            code = self.run.poll()
            if code is None:
                return
            self.ended(code)
        seen = self.hands.device()
        if seen != self.device:
            self.device, self.seen = seen, now
        if seen == "none" and now - self.seen >= .5:
            self.used = False
        if self.count is not None:
            if seen != "none":                                 # the cable is back in: it has to be done again
                self.count = None
            elif now >= self.count:
                self.count, self.force = None, False
                self.memory.mark("battery")
                self.fail = None
                self.look()
        if self.elsewhere() and now - self.looked > 2:
            self.look()
        if self.action == "card" and not self.card and not self.trouble and not self.fail and (found := self.hands.cards()):
            self.card = "busy"
            self.start("card", str(found[0]))
        elif self.card == "bad" and not self.hands.cards():
            self.card = None
        step = self.due()
        if step and step not in P.WRITES and self.ready():
            self.start(step)

    def start(self, step: str, where: str = "") -> None:
        self.running, self.closing = step, False
        self.before = {r.folder for r in self.plan.all}
        if step not in ("card", "setup"):
            self.used = True
        self.run, self.log = self.hands.start(step, P.PHRASES.get(step, ""), where)

    def said(self) -> str:
        try:
            return self.log.read_text(encoding="utf8", errors="replace") if self.log else ""
        except OSError:
            return ""

    def ended(self, code: int) -> None:
        step, self.run, self.running, self.closing = self.running, None, None, False
        self.hands.rest()
        self.look()
        if step == "setup":
            self.setup = "" if code == 0 and self.hands.ready() else "setupbad"
            return
        if step == "card":
            self.card = "good" if code == 0 else "bad"
            return
        r = self.plan.newest()
        if r is None or r.folder in self.before:               # it stopped before it asked the camera anything
            self.fail = ("reports" if "an earlier `look`" in self.said() else "other", step)
            return
        end = self.plan.end[id(r)]
        if end == "driver" and not self.twice and self.hands.device() in ("driver", "ready"):          # it waits in service mode, and nothing was sent: the same step goes on from there
            self.fail, self.used, self.twice = None, False, True
        elif end == "driver":
            self.fail = ("back", step)
        else:
            self.twice = False
            self.fail = None if end == "good" or end in L.NEXT or end in ("not_loaded", "other_version") else (end, step)
        self.again = step == "used" and self.plan.untried()

    # ------------------------------------------------------------ what the person does
    def press(self, name: str) -> None:
        if self.run is not None:
            return
        if name in GOALS:
            self.fail, self.again = None, False
            self.memory.choose(GOALS[name])
        elif name == "back":
            self.fail, self.count, self.force, self.card = None, None, False, None
            self.memory.choose(None)
        elif name in ("warn", "prepare", "later"):
            self.memory.mark("keep" if name == "later" else name)
        elif name == "again":
            self.fail = None
        elif name == "go":                                     # the card is good, and goes in the camera
            self.card = None
        elif name == "battery":
            self.force, self.fail = True, None
        elif name == "out":
            if self.device == "none":
                self.count = self.clock() + 10
        elif name == "setup":
            self.start("setup")
        elif name == "permit":
            self.hands.permit()
            self.asked = self.clock()
        elif name == "guide":
            self.hands.open(GUIDE)
        elif name == "folder":
            self.hands.open(str(P.REPORTS))
        self.look()

    def keep(self, to: str) -> None:
        """The rescue copy, to the folder that was chosen."""
        source = P.last_copy()
        try:
            save_copy(source, Path(to))
        except (OSError, AttributeError):
            self.bad_folder = True
            return
        self.bad_folder = False
        self.memory.mark("keep")
        self.look()

    def held(self) -> bool:
        """The button of a step that writes was held down until the end."""
        step = self.due()
        if step in P.WRITES and self.ready() and self.page().act == "hold":
            self.start(step)
            return True
        return False

    def close(self) -> bool:
        """Whether the window may close now."""
        self.closing = self.run is not None and self.running not in ("setup", "card")
        return not self.closing

    # ------------------------------------------------------------ what is seen
    def values(self) -> dict:
        """The numbers that go in the words."""
        plan, raw = self.plan, next((r.raw for r in reversed(self.plan.all) if r.step == "status" and r.raw), b"")
        failed = raw.partition(b"\nopen_gate=")[2].partition(b" failed=")[2].split(b"\n")[0].decode("ascii", "replace")
        at = L.place(self.action if self.memory.goal == "install" and self.action else plan.install(), plan.level)
        return {"n": min(at + 1, len(L.WAY)), "m": len(L.WAY), "failed": failed or "0"}

    def level(self) -> int:
        goal, a = self.memory.goal, self.action
        if goal == "install":
            return min(6, 6 * L.place(a, self.plan.level) // len(L.WAY))
        if goal == "remove":
            return {"status": 6, "belt-on": 5, "uninstall": 4, "belt-off": 3, "battery": 2, "look": 1, "removed": 0}.get(a, 6)
        if goal == "try":
            return {"check": 0, "load": 2, "use": 4, "tested": 6}.get(a, 0)
        return 6 if self.plan.level == 8 else 0

    def page(self) -> Page:
        p = self._page()
        at = L.place(self.action, self.plan.level) if self.memory.goal == "install" and self.action and not self.setup else None
        return p._replace(level=self.level(), at=at, key=" ".join((p.key, p.act, p.sky, p.small, p.label, *(c[0] for c in p.choices))), links=("detail", *p.links))

    def name(self, step: str) -> str:
        """The words of a step that writes. The first `uninstall` is only to see that there is a way out."""
        return "wayout" if step == "uninstall" and self.memory.goal == "install" and self.plan.level == 6 and not self.plan.last("install") else step

    def _page(self) -> Page:
        goal, action, device = self.memory.goal, self.action, self.device
        if self.running == "setup":
            return Page("setupbusy", "dusk", title="setupbusy.t", body="setupbusy.b", act="busy", art="camera")
        if self.setup:
            return Page(self.setup, "night", title=self.setup + ".t", body=self.setup + ".b", act="buttons", choices=(("setup", "setup.ok" if self.setup == "setup" else "again"),), art="out")
        if self.running == "card":
            return Page("cardbusy", "dusk", title="cardbusy.t", body="cardbusy.b", act="busy", art="card")
        if self.running or self.elsewhere():
            step = self.running or self.plan.newest().step
            how = "write" if step in P.WRITES else "load" if step == "load" else "read"
            return Page("busy " + step, "dusk", title=f"busy.{how}.t", body="busy.b", act="busy", small="no_close" if self.closing else "")
        if self.force:
            return self.battery()
        if self.fail:
            key, step = self.fail
            if key in ("incompatible", "no_updater"):
                return Page(key, "night", title=key + ".t", body=key + ".b", act="buttons", choices=(("back", "back"), ("again", "again")), art="camera")
            choices = (("battery", "go"), ("back", "back")) if key in ("memory", "load") else (("again", "again"), ("back", "back"))
            return Page("fail " + key, "night", title="fail.t", body="e." + key, act="buttons", choices=choices, art="camera")
        if self.trouble:
            return self.stop()
        if device == "driver" and goal:
            return self.permission()
        if goal is None:
            return self.home()
        if self.card == "good":
            return Page("cardok", title="cardok.t", body="cardok.b", act="buttons", choices=(("go", "go"),), art="card")
        if self.card == "bad":
            return Page("cardbad", "night", title="cardbad.t", body="cardbad.b", act="wait", label="card.w", art="card")
        if action in STEPS or action == "use":
            return self.step(action)
        if action in ("warn", "prepare"):
            return Page(action, "night" if action == "warn" else "day", title=action + ".t", body=action + ".b", act="buttons", choices=((action, action + ".ok"), ("back", "back")), art="camera",
                        links=("guide",) if action == "warn" else ())
        if action == "battery":
            return self.battery()
        if action == "keep":
            return Page("keep", title="keep.t", body="keep.b", small="keep.bad" if self.bad_folder else "", act="buttons", choices=(("keep", "keep.ok"), ("later", "later")), art="camera")
        if action == "card":
            return Page("card", title="card.t", body="card.b", act="wait", label="card.w", art="card")
        if action == "tested":
            return Page("tested", title="tested.t", body="tested.b", act="buttons", choices=(("install", "install"), ("back", "back")), art="camera")
        key = {"installed": "installed", "removed": "removed", "healthy": "healthy", "not_running": "asleep"}[action]
        return Page(key, "night" if key == "asleep" else "day", title=key + ".t", body=key + ".b", act="buttons", choices=(("look", "again"), ("back", "back")) if key == "asleep" else (("back", "back"),), art="camera")

    def home(self) -> Page:
        plan = self.plan
        if self.device not in ("ready", "after", "driver"):
            return Page("connect", "night", title="connect.t", body="connect.b", small="connect.other" if self.device == "other" else "", act="wait", label="connect.w", art="out")
        if plan.level == 8:
            menu = ("look", "remove")
        elif plan.done or self.memory.when("prepare"):
            menu = ("goon", "try", "remove") if not plan.done or "trial-3" not in plan.done else ("goon", "remove")
        else:
            menu = ("try", "install", "remove")
        return Page("home", title="home.t", small="home.belt" if plan.belt else "", act="menu", choices=tuple((m, m, m + ".b") for m in menu))

    def step(self, action: str) -> Page:
        writes = action in P.WRITES
        words = ("w." + self.name(action) + ".b", "r." + action)[not writes] if action != "use" else "use.b"
        if action == "use" and self.memory.goal == "try" and self.plan.ram and not self.again:         # it was tried once already: now it is only to use it
            return Page("loaded", title="loaded.t", body="loaded.b", act="buttons", choices=(("back", "back"),), art="moving" if self.device != "none" else "out")
        if action == "use":
            return Page("use", title="use.t", body="use.b", small="use.again" if self.again else "", act="wait", label="replug.w", art="moving" if self.device != "none" else "out")
        if self.ready() and writes:
            label = "hold_install" if action == "install" else "hold_remove" if action == "uninstall" and self.memory.goal == "remove" else "hold"
            return Page("hold " + action, title=f"w.{self.name(action)}.t", body=words, small="w.all", act="hold", label=label, seconds=3 if action == "install" else 1.5)
        body = "next:w." + self.name(action) + ".t" if writes else words
        if self.device == "none" and not self.used:
            back = self.memory.when("battery") > max((r.when for r in self.plan.all), default="")
            return Page("connect " + action, "night", title="connect.t", body="battery.back" if back else "connect.b", small=body, act="wait", label="connect.w", art="out")
        if self.device == "ready" and not self.used:           # it is there, and in a moment it goes
            return Page("soon " + action, title="busy.load.t" if action == "load" else "busy.read.t" if not writes else f"w.{self.name(action)}.t", body=words, act="wait", label="connect.w")
        return Page("replug " + action, title="replug.t", body=body, small="connect.other" if self.device == "other" else "", act="wait", label="replug.w", art="moving")

    def permission(self) -> Page:
        """Windows has the camera as a disk, or in service mode has no driver for it."""
        if not self.hands.helping():
            return Page("driver", "night", title="driver.t", body="driver.b", act="buttons", choices=(("permit", "driver.ok"), ("back", "back")))
        if self.clock() - max(self.seen, self.asked) < 20:
            return Page("driver busy", "dusk", title="driver.go", body="busy.b", act="busy")
        return Page("driver bad", "night", title="fail.t", body="driver.bad", act="wait", label="replug.w", art="moving")

    def battery(self) -> Page:
        if self.count is not None:
            return Page("count", title="battery.t", body="battery.count", act="count", art="battery")
        if self.device != "none":
            return Page("cable", title="battery.t", body="battery.cable", act="wait", label="", art="moving")
        return Page("battery", title="battery.t", body="battery.out", act="buttons", choices=(("out", "battery.ok"),), art="battery")

    def stop(self) -> Page:
        key, _ = self.trouble
        step, wait = self.after(), self.waiting()
        page = Page("stop " + key, "red", title="stop.t", body="stop." + key, act="wait", label="replug.w", art="moving", links=("guide",))
        if wait:
            return page._replace(label=f"stop.wait:{wait}", art="plugged")
        if self.device == "driver" and not self.hands.helping():
            return page._replace(act="buttons", choices=(("permit", "driver.ok"),), small="driver.s", art="plugged")
        if step in P.WRITES and self.ready():
            return page._replace(act="hold", label="hold_remove" if step == "uninstall" else "hold", small=f"w.{step}.b" if step == "mend" else "", art="plugged")
        return page
