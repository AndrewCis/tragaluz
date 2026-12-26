# SPDX-License-Identifier: GPL-3.0-or-later
"""What the window has to do next, worked out from what the steps saved in reports/. No screen here, and nothing is sent to the camera.

The steps, their order and what each one refuses are those of tools/permanent.py and tools/opengate.py. This only chooses which one comes next, and
gives a name to the way the last one ended, so that the window can say it in any language."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import permanent as P  # noqa: E402

O = P.O
TOOLS = {"check": ("opengate.py", "check"), "load": ("opengate.py", "load"), "used": ("opengate.py", "status")}      # the others are permanent.py's, with their own name
STEP_OF = {"compat": "check", "ramtest": "load", **{v[0]: k for k, v in P.STEPS.items()}}
STOPS = {P.DANGER: "danger", P.BESIDE: "beside", P.NOT_MENDED: "not_mended", P.UNKNOWN: "unknown", P.UNCERTAIN: "uncertain", P.OPEN_USR: "open_usr", P.LOCKED: "locked",
         P.BELT_STAYS: "belt_stays", P.BELT_HALF: "belt_half", P.OTHER: "other_version", P.NOT_LOADED: "not_loaded", P.NO_PLACE: "no_place"}
# The camera stays on, and the only step that goes next
NEXT = {"danger": "uninstall", "beside": "compare", "not_mended": "compare", "pieces": "mend", "unknown": "status", "earlier": "uninstall", "uncertain": "status",
        "open_usr": "status", "locked": "status", "belt_stays": "belt-off", "belt_half": "belt-off", "tried": "belt-off", "changed": "look"}
CAUSES = (("the camera returned", "wrong"), ("is not a ZV-E1", "wrong"), ("needed", "none"), ("EXPECTED on a first run", "driver"), ("no libusb library", "driver"),
          ("did not come back", "back"), ("still has a report", "memory"), ("result file is already", "memory"), ("left its own file", "leftover"), ("libJit.so is already", "leftover"),
          ("a step with the belt", "belt_stays"), ("left the report of its last step", "left"), ("Previous report in RAM", "uncertain"))
WAIT = 120                                                     # seconds before anything else, when it is not known how a step that writes ended


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class Report(NamedTuple):
    when: str
    step: str
    folder: Path
    raw: bytes                                                 # empty: the camera gave none
    finished: bool                                             # False: the PC was still at it, or was cut short
    sent: bool                                                 # the helper left the PC
    error: str


def reports(root: Path | None = None) -> list[Report]:
    """Every step saved in reports/, oldest first."""
    out = []
    for d in sorted(p for p in (root or P.REPORTS).glob("CT6_*_og4224_*") if p.is_dir()):
        _, when, name = d.name.split("_", 2)
        step = STEP_OF.get(name.removeprefix("og4224_"))
        if step is None:
            continue
        try:
            raw = (d / "readcheck_result.txt").read_bytes()
        except OSError:
            raw = b""
        if step == "status" and b"\nstart-up script: " in raw:
            step = "used"                                      # 3-status, after the RAM test
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            m = None
        out.append(Report(when, step, d, raw, m is not None or bool(raw), m is None or bool((m["results"].get("ct6") or {}).get("library_sent")), (m or {}).get("error") or ""))
    return out


def cause(error: str) -> str:
    return next((key for words, key in CAUSES if words in error), "read")


def verdict(r: Report) -> str:
    """"good", or the name of what happened."""
    writes = r.step in P.WRITES
    if (r.folder / (P.PREVIOUS + ".sha256")).is_file():
        return "earlier"
    if not r.raw:
        if writes and r.sent:
            return STOPS[P.advice(r.step, b"")]
        return cause(r.error)
    if r.step == "check":
        return "good" if O.went_well("check", r.raw) else "incompatible" if O.whole("check", r.raw) else "read"
    if r.step in ("load", "used"):
        return "good" if O.went_well(TOOLS[r.step][1], r.raw) else "load" if r.step == "load" else "read"
    if said := P.advice(r.step, r.raw):
        return STOPS[said]
    good = P.went_well(r.step, r.raw)
    if r.step == "belt-look" and not good:
        return "tried" if b"mode=0 mode5=0 others=0 version=0000" in r.raw else "no_updater" if P.whole(r.step, r.raw) else "read"
    if r.step == "compare":
        return "good" if good and b"\nthe 16 pieces are as in the copy: 1\n" in r.raw else "pieces" if b"\nthe 16 pieces are as in the copy: 0\n" in r.raw else "read"
    if not good:
        return "uncertain" if writes or r.step == "status" else "read"
    if r.step == "copy" and P.rescue_copy.why_not(r.raw) is not None:
        return "read"
    if r.step == "look":
        first = next((raw for d, raw in P.sessions(r.folder.parent, "look") if d != r.folder and P.went_well("look", raw)), None)
        try:
            P.start_script.looked(r.raw)
            if first is not None and P.start_script.changed(r.raw, first):
                return "changed"
        except (P.start_script.NotGood, OSError):
            return "read"
    return "good"


class Memory:
    """reports/window.json: the language, the job in hand, and what the person did with their own hands and the camera cannot tell."""

    def __init__(self, folder: Path | None = None):
        self.file = (folder or P.REPORTS) / "window.json"
        try:
            j = json.loads(self.file.read_text(encoding="utf8"))
            self.lang, self.goal, self.since, self.marks = j.get("lang"), j.get("goal"), str(j.get("since", "")), {str(k): str(v) for k, v in dict(j.get("marks", {})).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            self.lang, self.goal, self.since, self.marks = None, None, "", {}

    def save(self) -> None:
        self.file.parent.mkdir(exist_ok=True)
        new = self.file.with_suffix(".new")
        new.write_text(json.dumps({"lang": self.lang, "goal": self.goal, "since": self.since, "marks": self.marks}, indent=1) + "\n", encoding="utf8")
        new.replace(self.file)

    def choose(self, goal: str | None) -> None:
        self.goal, self.since = goal, now()
        self.save()

    def mark(self, what: str) -> None:
        self.marks[what] = now()
        self.save()

    def when(self, what: str) -> str:
        return self.marks.get(what, "")


class Plan:
    """A look at reports/ and at the marks, at this moment."""

    def __init__(self, memory: Memory, root: Path | None = None):
        self.memory, self.root = memory, root
        self.all = reports(root)
        self.end = {id(r): verdict(r) for r in self.all}
        self.done = P.ladder(root)
        self.ram = P.ram_tested(root)
        self.level = len(self.done)                            # how far the camera is on the ladder. The reports stay, and the program may have gone out since
        if self.level == len(P.LADDER):
            self.level = 7 if self.last("uninstall") > self.last("install") else 6 if self.gone() else 8
        belts = [r for r in self.all if r.step in P.BELTS]
        self.belt = P.belt_is_on(root) or bool(belts) and self.end[id(belts[-1])] == "belt_stays"        # sent, and no answer: in doubt, on

    def last(self, *steps: str, good: bool = True) -> str:
        """When the newest of these ended well, or "" if none did."""
        return next((r.when for r in reversed(self.all) if r.step in steps and (not good or self.end[id(r)] == "good")), "")

    def newest(self) -> Report | None:
        return self.all[-1] if self.all else None

    def trouble(self) -> tuple[str, Report] | None:
        """The last step ended in one of the ways that ask for the camera to stay on."""
        r = self.newest()
        return (self.end[id(r)], r) if r and self.end[id(r)] in NEXT else None

    def battery(self) -> str:
        """When the battery was last out: the person said so, or a report shows that the camera started with the line in place."""
        seen = [r.when for r in self.all if r.step == "status" and b"\nthe one with the start line has run since then: 1\n" in r.raw and b"\nthe start line was written after the battery went in: 0\n" in r.raw]
        return max([self.memory.when("battery"), *seen[-1:]])

    def loaded(self) -> bool:
        """The program is in the camera's RAM, as far as is known here."""
        no = max((r.when for r in self.all if self.end[id(r)] == "not_loaded" or r.step in ("used", "status") and r.raw and b"\nrunning from /tmp_wbshd/og4224/opengated" not in r.raw
                  and b"] running from /tmp_wbshd/og4224/opengated" not in r.raw), default="")
        return self.last("load") > max(self.battery(), no)

    def running(self) -> bool:
        """The newest `status` found the program installed and running."""
        raw = next((r.raw for r in reversed(self.all) if r.step == "status" and r.raw), b"")
        return all(x in raw for x in (b"\nstartBTCore.sh: WITH THE START LINE\n", b"\n/setting/opengated: present", b"\nnote=running\n", b"\nthe Bluetooth program is running: 1\n"))

    def gone(self) -> bool:
        """The program was installed, and the newest `status` since then did not find it: it takes itself out when the camera starts badly twice."""
        raw = next((r.raw for r in reversed(self.all) if r.step == "status" and self.end[id(r)] == "good" and r.when > self.last("install")), b"")
        return b"\n/setting/opengated: absent\n" in raw

    def on_flash(self) -> bool:
        """Something of ours is in the permanent memory, by the last report that says it. One that went wrong counts as something."""
        for r in reversed(self.all):
            if r.step == "status" and self.end[id(r)] == "good":
                return not (b"\nstartBTCore.sh: FACTORY\n" in r.raw and b"\n/setting/opengated: absent\n" in r.raw)
            if r.step in ("uninstall", "look") and self.end[id(r)] == "good":
                return False
            if r.step in ("trial-3", "install", "uninstall") and (r.raw or r.sent) and self.end[id(r)] not in ("not_loaded", "other_version"):
                return True
        return False

    # ------------------------------------------------------------ the three jobs, and a look
    def ram_test(self) -> str:
        if not self.last("check"):
            return "check"
        return "use" if self.loaded() else "load"

    def belted(self, step: str) -> str:
        return step if self.belt else "belt-on"

    def updater(self) -> str | None:
        """What is missing before the belt can go on. The same as permanent.py's belt_can."""
        look = next((r.raw for r in reversed(self.all) if r.step == "belt-look" and r.raw), b"")
        if not P.went_well("belt-look", look):
            return "belt-look"
        if P.PLACE in look and not self.last("belt-place"):
            return "belt-place"
        return "card" if P.card_checked(self.root) is None else None

    def install(self) -> str:
        done, level = self.done, self.level
        if P.other_line(self.root):
            return self.updater() or self.belted("uninstall")
        if self.belt and "trial-3" in done and "line" not in done:
            return "belt-off"
        if level == len(P.LADDER):
            if self.belt:
                return "belt-off"
            if self.battery() <= self.last("install"):
                return "battery"
            return "installed" if self.last("status") > self.last("install") and self.running() else "status"
        for page in ("warn", "prepare"):
            if not self.memory.when(page):
                return page
        if not self.ram:
            return self.ram_test()
        step = P.LADDER[level]
        if step in ("look", "copy"):
            return step
        if not self.memory.when("keep"):
            return "keep"
        if step != "line" and (first := self.updater()):
            return first
        if step == "trial-1":
            return step if self.last("belt-trial", "belt-on") else "belt-trial"
        if step in ("trial-2", "trial-3", "uninstall"):
            return self.belted(step)
        if step == "line":
            return "status" if self.battery() > self.last("trial-3") else "battery"
        if self.battery() <= self.last("uninstall"):           # the program goes in only after the camera has started well without anything of ours: as it was done on the author's
            return "belt-off" if self.belt else "battery"
        if self.last("look") <= self.battery():
            return "look"
        return self.belted("install") if self.loaded() else "load"

    def remove(self) -> str:
        since = self.memory.since
        if self.last("uninstall") < since:                     # in the very same second it is after: the step begins as soon as the job is chosen
            if self.last("status") < since:
                return "status"
            if self.on_flash():
                return "uninstall" if self.updater() else self.belted("uninstall")
        if self.belt:
            return "belt-off"
        if self.memory.when("battery") <= max(since, self.last("uninstall")):
            return "battery"
        if self.last("uninstall") >= since and self.last("look") <= self.memory.when("battery"):
            return "look"
        return "removed"

    def next(self) -> str | None:
        """The step, or the page for the person, that comes now."""
        goal, since = self.memory.goal, self.memory.since
        if goal == "try":
            if since <= self.last("used", "status") > self.last("load") and self.ram and self.loaded():      # tested another day is not enough: it has to be there now
                return "tested"
            return self.ram_test()
        if goal == "look":
            return ("healthy" if self.running() else "not_running") if self.last("status") >= since else "status"
        return {"install": self.install, "remove": self.remove}[goal]() if goal in ("install", "remove") else None

    def untried(self) -> bool:
        """There is a report of the RAM test, but the camera did not go through all of it."""
        return not self.ram and self.loaded() and self.last("used", "status") > self.last("load")


# The whole way, to say how much is left: the step or page, and how many steps of the ladder are done when its turn comes
WAY = (("check", 0, 8), ("load", 0, 6), ("use", 0, 6), ("look", 0, 6), ("copy", 0, 6), ("keep", 0, 6), ("belt-look", 0, 8), ("card", 0, 8), ("belt-trial", 0, 8), ("trial-1", 0, 8), ("belt-on", 0, 5),
       ("trial-2", 0, 8), ("trial-3", 0, 8), ("belt-off", 0, 5), ("battery", 0, 5), ("status", 0, 6), ("belt-on", 6, 6), ("uninstall", 0, 8), ("belt-off", 7, 7), ("battery", 7, 7), ("look", 7, 7),
       ("load", 7, 7), ("belt-on", 7, 7), ("install", 0, 8), ("belt-off", 8, 8), ("battery", 8, 8), ("status", 8, 8))
PHASES = (3, 8, 21, 24, 27)                                    # try, look over, rehearse, install, check: where each one ends in WAY


def place(action: str, level: int) -> int:
    """Its position in WAY, from 0."""
    action = {"warn": "check", "prepare": "check", "belt-place": "belt-look", "used": "use"}.get(action, action)
    return next((n for n, (what, low, high) in enumerate(WAY) if what == action and low <= level <= high), len(WAY) if action == "installed" else 0)


def phase(at: int) -> int:
    return next((n for n, end in enumerate(PHASES) if at < end), len(PHASES))
