#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The permanent installer, one small step at a time. Read PERMANENT.md and RECOVERY.md first.

IT HAS BEEN INSTALLED ON ONE REAL CAMERA ONLY: the author's, on 26 December 2026. It went well, and there is no more use behind it than that.

    permanent.py                 shows what is done, what comes next, and asks for a step

Steps that only read:
    look         where the start-up script is on the disk. It also brings your camera's own script, which the installer needs
    copy         the copy with which your camera could be mended. Keep it outside this PC as well
    status       what is installed, what has run, and what the program did
    belt-look    is Sony's updater whole, and can it be used as the way back?
    compare      is what is around the script as in the copy?
    card D:      is the rescue card good? (reads the card in a reader; the camera is not touched)

Steps that WRITE in the camera's permanent memory. Each one asks for the ones before it, and for a phrase; `uninstall` asks for nothing:
    belt-trial   puts the mark that asks for Sony's updater, and takes it off, in a few seconds
    belt-on      puts it and leaves it: from here on, if the power goes, the camera starts in Sony's updater
    trial-1      a small file on /setting, written and taken away
    trial-2      the same bytes that the script's first block already has, written again
    trial-3      the start line, without the program: it starts nothing
    uninstall    takes the program and its line away, and puts Sony's script back
    install      the program, with its line
    belt-off     takes the mark off: do it BEFORE you take the battery out
    belt-place   only if belt-look says so: writes in the camera's settings where the card is
    mend         puts back what `compare` says that is not as in the copy, with the camera still switched on

Before it touches the USB port it runs the whole exchange against a simulated camera. With --rehearse it stops there."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import opengate as O  # noqa: E402
import rescue_card  # noqa: E402
import rescue_copy  # noqa: E402
import start_script  # noqa: E402

DIST, REPORTS = ROOT / "dist/permanent", ROOT / "reports"
YOURS = REPORTS / "installer"                                  # the helpers with your camera's own script in them
STEPS = {                      # helper, level line, outcome line, title
    "look": ("look", "74", "LOOK_DONE", "look before writing, reads only"),
    "copy": ("kit", "70", "KIT_DONE", "rescue copy, reads only"),
    "status": ("status", "95", "STATUS_CHECK_DONE", "status, reads only"),
    "belt-look": ("beltlook", "66", "BELT_LOOK_DONE", "the way back through Sony's updater, reads only"),
    "compare": ("mendlook", "68", "MEND_LOOK_DONE", "compare what is around the script with the copy, reads only"),
    "belt-place": ("beltplace", "60", "BELT_PLACE_DONE", "the place of the card, for Sony's updater"),
    "belt-trial": ("belttrial", "65", "BELT_TRIAL_DONE", "belt on and off"),
    "belt-on": ("belton", "64", "BELT_ON_DONE", "belt on, and left on"),
    "trial-1": ("trialfile", "73", "TRIAL_FILE_DONE", "trial 1, a small file on /setting"),
    "trial-2": ("trialsame", "72", "TRIAL_SAME_DONE", "trial 2, the same bytes on the script's first block"),
    "trial-3": ("trialline", "71", "TRIAL_LINE_DONE", "trial 3, the start line without the program"),
    "uninstall": ("uninstall", "97", "PERMANENT_UNINSTALL_DONE", "uninstall"),
    "install": ("install", "96", "PERMANENT_INSTALL_DONE", "install"),
    "belt-off": ("beltoff", "63", "BELT_OFF_DONE", "belt off"),
    "mend": ("mend", "67", "MEND_DONE", "mend what is around the script"),
}
# In this order, each in a report saved here. "line" is a `status` after the battery has been out, with the start line on the flash and its script
# the one that ran. The program is installed last, after its uninstaller has worked on this very camera.
LADDER = ("look", "copy", "trial-1", "trial-2", "trial-3", "line", "uninstall", "install")
BELTS = ("belt-trial", "belt-on", "belt-off")
WRITES = ("trial-1", "trial-2", "trial-3", "uninstall", "install", "mend", "belt-place", *BELTS)
ON_USR = ("trial-2", "trial-3", "install")                     # these go with the belt on
PHRASES = {"belt-place": "PLACE", "belt-trial": "BELT", "belt-on": "BELT ON", "belt-off": "BELT OFF", "trial-1": "TRIAL 1", "trial-2": "TRIAL 2",
           "trial-3": "TRIAL 3", "install": "INSTALL AT MY OWN RISK", "mend": "MEND"}
PREVIOUS = "previous_report.bin"
ALWAYS = """
  !! THIS HAS BEEN INSTALLED ON ONE REAL CAMERA ONLY: the author's ZV-E1, on 26 December 2026.
  It went well there, and there is no more use behind it than that. Yours could be the second. If a write goes wrong, your ZV-E1 may not
  switch on again, and the ways back in RECOVERY.md may not work. Nobody will repair it for you. The version in RAM (2-load.cmd) does the same
  and goes away with the battery: if you can live with loading it again, use that one."""

DANGER = ("STOP. It could not be confirmed that the camera will start. Do NOT switch it off and do NOT take the battery out. Keep this report. "
          "If the script is missing, is cut short or cannot be read, do not try again: read RECOVERY.md. If only its contents changed and the camera still answers, "
          "unplug the cable, plug it back in and run `uninstall`.")
BESIDE = ("STOP. What is next to the script in the camera's memory changed or can no longer be read, and the camera's main program begins there. Do NOT switch the camera off, "
          "do NOT take the battery out and do NOT run `uninstall`: it would write again in that same place. Leave it charging. With the copy of this camera it can be mended now, "
          "while it is still on: unplug the cable, plug it back in, run `compare` and then `mend` (RECOVERY.md).")
NOT_MENDED = ("STOP. It is not mended, or that could not be checked. Do NOT switch the camera off and do NOT take the battery out: while it is on, this can be tried again. "
              "Unplug the cable, plug it back in and run `compare` to see how it is.")
UNKNOWN = ("STOP. The report is missing or is not valid. Do NOT switch the camera off and do NOT take the battery out: the step may still be running. Wait two minutes. "
           "Then unplug the cable, plug it back in and run `status`.")
EARLIER = ("STOP. The camera still had the report of an earlier step that wrote. It is saved now, as previous_report.bin, and nothing else was done. Do NOT switch the camera off. "
           "Read it first: how did that step end? Then unplug the cable, plug it back in and run `uninstall`, which starts from there.")
UNCERTAIN = "STOP. Something is left to check. Do NOT switch the camera off. Keep this report and read its lines with `!!`."
OPEN_USR = ("STOP. /usr stayed open for writing. Do NOT switch the camera off. Unplug the cable, plug it back in and run `status` before anything else.")
OTHER = ("Another version is installed. Nothing was written. Unplug the cable, plug it back in and run `uninstall`; when it is done, take the battery out for 10 seconds, "
         "with the cable unplugged, and then install this one.")
NOT_LOADED = ("The program is not in the camera's RAM, or the one there is not this one. Nothing was written. This installer takes it from there: unplug the cable, plug it back in, "
              "run 2-load.cmd, do that again, and run `install` without taking the battery out in between.")
LOCKED = ("STOP. /setting became read-only. Do NOT cut the power. Unplug the cable, plug it back in and run `status`: what matters is that the script is whole.")
BELT_STAYS = ("STOP. The belt may still be ON. The camera goes on working; do not switch it off yet. Unplug the cable, plug it back in and run `belt-off`. If it is switched off before that, "
              "the next start may be Sony's updater: put the rescue card in, with a charged battery, and let it reinstall.")
BELT_HALF = "The belt did not come off whole, but the camera starts normally: it no longer asks for the updater. Unplug the cable, plug it back in and run `belt-off` again."
BELT_ON = ("The belt is ON: if the camera loses its power now, the next start is Sony's updater, which writes the whole system again from the rescue card. When you are done, and before you take "
           "the battery out, run `belt-off`.")
NO_PLACE = "The place of the card was not confirmed in the camera's memory. The camera starts normally all the same. Keep this report: the belt refuses to go on without it."
PLACE_FIRST = ("The settings of this camera do not say where the card is, and Sony's updater looks for it there. Before the belt can be used, `belt-place` writes it, with Sony's own function. "
               "That step has not run on any camera yet: the owner's did not need it.")
TRIED = ("The camera has already been in Sony's updater: the mark is gone, and the version is still written down as 0000. It starts normally. Run `belt-off`: it puts the version back, "
         "and after that the belt can be used again.")
PLACE = b"after the place of the card is written"


# ---------------------------------------------------------------- reports
def manifest() -> dict:
    return json.loads((DIST / "manifest.json").read_text(encoding="utf8"))


def first_lines(step: str) -> bytes:
    name, level, _, title = STEPS[step]
    m = manifest()
    return f"readcheck 1 level {level}\neuid 0\n== ZV-E1 2.02 {m['picture'] if name in m['installer'] else m['label']} rate=300M: {title} ==\n".encode()


def complete(data: bytes) -> bool:
    """Its last line counts the bytes before it."""
    end = O.END.search(data)
    return bool(end and 0 < end.start() == int(end[1]))


CLOSE = b"\n== end raw\n"


def words(data: bytes) -> bytes:
    """The report without the pieces of the memory that it brings: those are not text, and by chance they could say anything."""
    out, at = b"", 0
    while m := start_script.PIECE.search(data, at):
        end = m.end() + int(m[3])
        out += data[at:m.start()]
        if not data.startswith(CLOSE, end):                    # cut short: there is nothing after it
            return out
        at = end + len(CLOSE)
    return out + data[at:]


def whole(step: str, data: bytes) -> bool:
    """It begins and ends as this helper's do. Of a step that writes, there is only one report in it."""
    if not complete(data) or not data.startswith(first_lines(step)) or not data[:O.END.search(data).start()].endswith(f"\nOUTCOME: {STEPS[step][2]}\n".encode()):
        return False
    said = b"\n" + words(data)
    return step not in WRITES or (said.count(b"\nOUTCOME: "), said.count(b"\n== done,"), said.count(b"\nreadcheck 1 level "), said.count(b"\0")) == (1, 1, 1, 0)


def went_well(step: str, data: bytes) -> bool:
    """Done, and checked by the camera itself: the script as it should be, read from the flash, and nothing left halfway."""
    if not whole(step, data):
        return False
    if step == "copy":
        return True                                            # what it brings is looked at in rescue_copy.py
    data = words(data)
    if step == "compare":
        return b"!! " not in data
    if step == "mend":
        return b"!! " not in data and b"\nthe 16 pieces are as in the copy: 1\nOUTCOME: " in data
    if step.startswith("belt"):
        on, off, place = rb"(?:belt on: |the belt was already on$)", rb"belt off: ", rb"the settings say where the card is: /nondev/rm2$"
        want = {"belt-look": (rb"the belt can be used here(?:, after the place of the card is written)?$",), "belt-place": (place,),
                "belt-trial": (on, off, place), "belt-on": (on, place), "belt-off": (off,)}[step]
        return b"!! " not in data and all(re.search(rb"^" + x, data, re.M) for x in want)
    m = manifest()
    stock, ours = m["factory_sha256"].encode(), m["line_sha256"].encode()
    said = data.split(b"--- kernel log, bytes=", 1)[0] if step == "status" else data
    lines = said.split(b"\n")
    if lines.count(b"SCRIPT_VERIFIED=YES") != 1 or b"SCRIPT_VERIFIED=NO" in lines or any(x in said for x in (
            b"Do NOT switch", b"DANGER", b"read back from memory", b"/usr stayed writable", b"/setting became read-only", b"!! ABORT", b"!! WARNING", b"still running in memory",
            b"a small file of ours stays", b"UNREADABLE")):
        return False
    if step == "status":
        return ((b"startBTCore.sh: FACTORY\n  sha256=" + stock + b"\n" in said or b"startBTCore.sh: WITH THE START LINE\n  sha256=" + ours + b"\n" in said or
                 b"startBTCore.sh: WITH THE START LINE OF ANOTHER VERSION\n  sha256=" in said) and b"startBTCore.sh straight from the flash, bytes: 1475" in lines and
                b"the same as the normal read: 1" in lines and b" /usr ext2 ro," in said and b" /usr ext2 rw" not in said)
    if step == "uninstall":
        return b"startBTCore.sh sha256=" + stock in lines and b"the program is not on /setting any more" in lines
    if step == "install":
        return b"startBTCore.sh installed sha256=" + ours in lines and b"program installed sha256=" + m["program_sha256"].encode() in lines
    return (b"startBTCore.sh now sha256=" + stock in lines and any(x.startswith(b"the script's blocks: ") for x in lines) and
            {"look": b"read-only partition (0 = it can be written): 0", "trial-1": b"taken away=1", "trial-2": b"the same bytes written on the script's first block, and read back=1",
             "trial-3": b"startBTCore.sh installed sha256=" + ours}[step] in lines)


def advice(step: str, data: bytes) -> str:
    """What you have to do, if anything, after a step. The worst first."""
    said = words(data).split(b"--- kernel log, bytes=", 1)[0].decode("utf8", "replace")
    if step == "mend":
        return "" if complete(data) and ("nothing done" in said or "othing written" in said or went_well(step, data)) else NOT_MENDED
    if step == "belt-place":
        return "" if went_well(step, data) else NO_PLACE
    if step in BELTS:
        if not complete(data) or "WARNING: the belt is still on" in said:
            return BELT_STAYS
        return BELT_HALF if "the belt did not come off whole" in said else ""
    if step in WRITES and not complete(data):
        return UNKNOWN
    if "DANGER: what is beside the script" in said or "DANGER: something else changed on /usr" in said:
        return BESIDE
    if "Do NOT switch the camera off" in said or "DANGER" in said:
        return DANGER
    if any(x in said for x in ("read back from memory", "SCRIPT_VERIFIED=NO", "UNREADABLE", "it is not known if /usr")):
        return UNCERTAIN
    if "/usr stayed writable" in said:
        return OPEN_USR
    if "/setting became read-only" in said:
        return LOCKED
    if step == "install" and "SCRIPT_VERIFIED=YES" in said:
        if "another version is installed, nothing written" in said:
            return OTHER
        if "is not in the camera's RAM" in said:
            return NOT_LOADED
    if step in WRITES and "OUTCOME:" in said and not went_well(step, data):
        return UNCERTAIN
    return ""


def of_a_writer(raw: bytes) -> bool:
    """A whole report of one of these steps that write: how it ended does not matter here."""
    return len(raw) <= 131072 and complete(raw) and raw.count(b"readcheck 1 level ") == 1 and raw.count(b"\n== done,") == 1 and b"\0" not in raw and \
        any(raw.startswith(first_lines(s)) for s in ("trial-1", "trial-2", "trial-3", "uninstall", "install", "mend"))


def keep_previous(session, raw: bytes) -> None:
    """The camera had a report that is not saved here. If it is of a step that writes, it is saved before anything else is done; and this step stops."""
    O.left_here(session, raw)                                  # it comes back only if the report is of a step that writes
    if not of_a_writer(raw):
        return
    digest = session.save_bytes(PREVIOUS, raw)
    with (session.dir / PREVIOUS).open("r+b") as f:
        os.fsync(f.fileno())
        if f.read() != raw or hashlib.sha256(raw).hexdigest() != digest:
            raise OSError("The copy of the previous report was not confirmed.")
    session.save_bytes(PREVIOUS + ".sha256", digest.encode("ascii"))                             # last: without it, a cut copy is not taken as good


class SavedHere(O.SavedHere):
    """And for `uninstall`, also the ones that keep_previous saved."""

    def __init__(self, root: Path, restoring: bool = False):
        super().__init__(root)
        for f in root.glob("CT6_*/" + PREVIOUS) if restoring else ():
            raw = f.read_bytes()
            digest, receipt = hashlib.sha256(raw).hexdigest(), f.with_name(PREVIOUS + ".sha256")
            if of_a_writer(raw) and receipt.is_file() and receipt.read_bytes() == digest.encode("ascii"):
                self.known.add(digest)


# ---------------------------------------------------------------- what is done already
def sessions(root: Path | None = None, names: str = "*"):
    """(folder, report) of every session saved in reports/, or in `root`, oldest first."""
    for d in sorted(p for p in (root or REPORTS).glob(f"CT6_*_og4224_{names}") if p.is_dir()):
        try:
            yield d, (d / "readcheck_result.txt").read_bytes()
        except OSError:
            continue


def ram_tested(root: Path | None = None) -> bool:
    """A saved status in which this very program, from RAM, went into open gate and out of it with the button, passing through movie mode."""
    m = manifest()
    head, program = first_lines("status"), m["program_sha256"].encode()
    for _, raw in sessions(root, "status"):
        said = raw.split(b"--- kernel log, bytes=", 1)[0]
        if (complete(raw) and raw.startswith(head) and b"UNREADABLE" not in said and b"SCRIPT_VERIFIED=NO" not in said and re.search(rb"^  sha256=" + program + rb"$", said, re.M) and
                all(x in said for x in (b"OPEN GATE (button): rc=0", b"FACTORY (button): rc=0", b"entered movie mode with open gate applied", b"running from /tmp_wbshd/og4224/opengated"))):
            return True
    return False


def line_ran(raw: bytes) -> bool:
    """A status after the battery was out, with the start line on the flash, its script the one that ran, Bluetooth working and no program there."""
    said = raw.split(b"--- kernel log, bytes=", 1)[0]
    return went_well("status", raw) and all(x in said for x in (
        b"startBTCore.sh: WITH THE START LINE\n", b"the one with the start line has run since then: 1\n", b"the start line was written after the battery went in: 0\n",
        b"the Bluetooth program is running: 1\n", b"/setting/opengated: absent\n"))


def ladder(root: Path | None = None) -> list[str]:
    """The steps of LADDER already done, in their order. One that went wrong takes back the ones from it on."""
    done: list[str] = []
    for d, raw in sessions(root):
        step = next((s for s in (*LADDER, "status") if s in STEPS and raw.startswith(first_lines(s))), None)
        if step is None:
            continue
        good = went_well(step, raw)
        if step == "status":
            if not line_ran(raw):
                continue
            step = "line"
        if good and step == "copy":
            good = rescue_copy.why_not(raw) is None
        at = LADDER.index(step)
        if good and at == len(done):
            done.append(step)
        elif not good and at < len(LADDER) - 1:
            del done[at:]
    return done


def other_line(root: Path | None = None) -> bool:
    """The camera has the start line of another version of this tool, as far as the reports saved here know: it goes out before anything else goes in."""
    ours, there = manifest()["line_sha256"].encode(), False
    for _, raw in sessions(root):
        step = next((s for s in ("trial-3", "install", "uninstall", "status") if raw.startswith(first_lines(s))), None)
        if step is None or not complete(raw):
            continue
        said = words(raw).split(b"--- kernel log, bytes=", 1)[0]
        if (step == "uninstall" and went_well(step, raw)) or b"\nstartBTCore.sh: FACTORY\n" in said or b"\nstartBTCore.sh: WITH THE START LINE\n" in said:
            there = False
        elif b"\nstartBTCore.sh: WITH THE START LINE OF ANOTHER VERSION\n" in said:
            there = True
        elif step in ("trial-3", "install") and (m := re.search(rb"^startBTCore\.sh installed sha256=([0-9a-f]{64})$", said, re.M)) and b"\nOUTCOME: " in said:
            there = m[1] != ours
    return there


def belt_is_on(root: Path | None = None) -> bool:
    """What the last step about the belt left, as far as the reports saved here know. In doubt, on."""
    for d, raw in reversed(list(sessions(root, "belt*"))):
        step = next((s for s in BELTS if d.name.endswith("_" + STEPS[s][0])), None)
        if step:
            return step == "belt-on" and went_well(step, raw) or advice(step, raw) == BELT_STAYS
    return False


def belt_can(root: Path | None = None) -> str | None:
    """Why the belt cannot go on yet, or None."""
    looks = [raw for _, raw in sessions(root, "beltlook")]
    if not looks or not went_well("belt-look", looks[-1]):
        return "run `belt-look` first: it says if Sony's updater is whole"
    if PLACE in looks[-1] and not any(went_well("belt-place", raw) for _, raw in sessions(root, "beltplace")):
        return "this camera needs `belt-place` first"
    if card_checked(root) is None:
        return "check the rescue card first: put it in a card reader and run `card D:`, with the letter of the reader"
    return None


def card_checked(root: Path | None = None) -> str | None:
    try:
        return json.loads(((root or REPORTS) / "rescue_card.json").read_text(encoding="utf8"))["when"]
    except (OSError, ValueError, KeyError):
        return None


def last_copy(root: Path | None = None) -> Path | None:
    """The newest copy of this camera that would serve."""
    return next((d for d, raw in reversed(list(sessions(root, "kit"))) if went_well("copy", raw) and rescue_copy.why_not(raw) is None), None)


def missing(step: str, root: Path | None = None, belt: bool = True) -> list[str]:
    """What has to be done before this step. Empty: it can go."""
    if step in ("belt-trial", "belt-on"):
        why = belt_can(root)
        return [why] if why else []
    if step in ("compare", "mend"):
        return [] if last_copy(root) else ["there is no copy of this camera here that serves: `copy` makes it, while the camera is well"]
    if step not in ("trial-1", "trial-2", "trial-3", "install"):
        return []
    if other_line(root):
        return ["`uninstall`: the start line that is in the camera is of another version of this tool"]
    out = [] if ram_tested(root) else ["the RAM test of this very program: 2-load.cmd, open gate on with C1, movie mode, photo mode, open gate off with C1, and 3-status.cmd"]
    done = ladder(root)
    names = {"line": "take the battery out for 10 seconds with the start line in place, try Bluetooth, and run `status`"}
    out += [names.get(s, f"`{s}`") for s in LADDER[:LADDER.index(step)] if s not in done]
    if belt and step in ON_USR and not belt_is_on(root):
        out.append("`belt-on`, so that a power cut in the middle ends in Sony's updater and not in a camera that does not start (or --without-belt, at your own risk)")
    return out


def next_step(root: Path | None = None) -> str:
    """One line for the person."""
    if other_line(root):
        return ("" if belt_is_on(root) else (belt_can(root) or "belt-on") + ". Then ") + "`uninstall`: the start line that is in the camera is of another version of this tool"
    if belt_is_on(root) and "trial-3" in ladder(root) and "line" not in ladder(root):
        return "belt-off. Then unplug the cable, take the battery out for 10 seconds, switch on, try Bluetooth, and run `status`"
    if not ram_tested(root):
        return "the RAM test, with 1-check.cmd, 2-load.cmd and 3-status.cmd (README.md). It has to have been switched on, used in movie mode, and switched off"
    done = ladder(root)
    if len(done) == len(LADDER):
        return "nothing: it is installed. If the belt is on, belt-off" if belt_is_on(root) else "nothing: it is installed. Take the battery out for 10 seconds, switch on, and hold C1"
    step = LADDER[len(done)]
    if step == "line":
        return "unplug the cable, take the battery out for 10 seconds, switch on, try Bluetooth, and run `status`"
    if step in (*ON_USR, "trial-1", "uninstall") and not belt_is_on(root):
        why = belt_can(root)
        return f"{why or 'belt-on'}. Then `{step}`" + (", with 2-load.cmd right before it" if step == "install" else "")
    return step + (". 2-load.cmd goes right before it: the installer takes the program from the camera's RAM" if step == "install" else "")


# ---------------------------------------------------------------- sending one
def scripts():
    """Your camera's own script, from wherever it is saved here: beside the helpers, or in the report of a `look` or of a `copy`."""
    with contextlib.suppress(OSError):
        yield (YOURS / "startBTCore.sh").read_bytes()
    for names, bring in (("look", lambda raw: start_script.looked(raw)[0]), ("kit", rescue_copy.script)):
        for _, raw in reversed(list(sessions(REPORTS, names))):
            with contextlib.suppress(start_script.NotGood, struct.error):
                yield bring(raw)


def file_for(step: str) -> tuple[Path, str]:
    """The helper of a step, and the SHA-256 it has to have."""
    name = STEPS[step][0]
    h = manifest()["helpers"][name]
    if step in ("compare", "mend"):
        folder = last_copy()
        if folder is None:
            raise SystemExit("There is no copy of this camera here that serves. Nothing was sent.")
        out = rescue_copy.fill(DIST / h["file"], h["sha256"], folder)
        return out, hashlib.sha256(out.read_bytes()).hexdigest()
    if h["holes"]:
        mine = YOURS / h["file"]
        good = lambda: mine.is_file() and hashlib.sha256(mine.read_bytes()).hexdigest() == h["filled_sha256"]
        for script in () if good() else scripts():             # not made here, or with an earlier version of this folder: with the script that is saved here.
            with contextlib.suppress(start_script.NotGood):    # `look` could not bring it now if the start line is in place, and `uninstall` has to go
                start_script.fill(DIST, manifest(), script, YOURS)
                break
        if good():
            return mine, h["filled_sha256"]
        if step != "look":                                     # that one works with its hole empty: it is what brings the script
            raise SystemExit("Run `look` first: it brings your camera's own start-up script, and with it this step is made on your PC. If the start line is in the camera already, `look` cannot bring it: "
                             "put in reports/ the folder of an earlier `look` or `copy` of this same camera. Nothing was sent.")
    return DIST / h["file"], h["sha256"]


def set_up(step: str) -> bytes:
    """The helper's bytes, checked, with the kit told what to expect of it. Everything else is opengate.py's."""
    path, sha = file_for(step)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SystemExit(f"{path} is not the file expected (its SHA-256 differs). Nothing was sent.")
    name, level, _, _ = STEPS[step]
    O.set_up("check")                                          # the paths, the firmware and the check of DeviceInfo.xml are the same for all
    R, c = O.R, O.c

    def check_result(data: bytes) -> dict:
        lines = data.decode("utf8", "replace").split("\n")
        return {"bytes": len(data), "sha256": c.sha256(data), "header_ok": lines[0] == f"readcheck 1 level {level}",
                "euid": next((x[5:] for x in lines if x.startswith("euid ")), None), "sections": [x for x in lines if x.startswith("== ")],
                "problems": sum(x.startswith("!!") for x in lines), "complete": complete(data), "done": whole(step, data)}
    R.LEVEL, R.DESIGN, R.LIB, R.LIB_SHA256, R.check_result = int(level) + 100, f"og4224_{name}", path, sha, check_result
    R.KNOWN_LIBS = {x: f"og4224 {n}" for m in (manifest(), O.manifest()) for n, h in m["helpers"].items() for x in (h["sha256"], h.get("filled_sha256")) if x} | {sha: f"og4224 {name}"}
    return R.library()


def rehearse(step: str, lib: bytes, report: bytes | None = None) -> int:
    """opengate.py's rehearsal, with this step in the place of its `check`."""
    head = first_lines(step) + f"OUTCOME: {STEPS[step][2]}\n".encode()
    return O.rehearse("check", lib, report or head + f"== done, bytes written before this line: {len(head)}\n".encode())


def confirm(step: str, without_belt: bool) -> bool:
    """What is about to be written, and the phrase."""
    print({"belt-place": "\nThis WRITES in the camera's settings where the card is (/nondev/rm2, Sony's own name for it), with the same function that the camera's menu uses when an "
                         "update is accepted. It does not ask for the updater: the camera goes on starting normally. If it is there already, nothing is written.",
           "belt-trial": "\nThis WRITES on /setting the mark with which this camera starts in Sony's updater, reads how it is left, and takes it off. A few seconds in all. If the power "
                         "went right in the middle, the camera would start in that updater: it asks for the card with BODYDATA.DAT 2.02 and reinstalls the system.",
           "belt-on": "\nThis WRITES on /setting the mark with which this camera starts in Sony's updater, and LEAVES it there. It is for two things: as a belt while something else is "
                      "written, or to have the whole system of Sony reinstalled at the next start.",
           "belt-off": "\nThis takes the mark of Sony's updater off: the camera starts normally again.",
           "mend": "\nThis WRITES in the camera's permanent memory: it puts back the 4 KB pieces that are no longer as in the copy. It is for a write that went wrong, with the camera "
                   "still on. If `compare` said that the 16 pieces are as in the copy, it is not needed."}.get(step, "\nThis WRITES in the camera's permanent memory." + ALWAYS))
    print("\nBefore you go on:\n  - original battery at 50 % or more, card inside, dial in photo mode, Bluetooth ON in the camera's menu\n"
          "  - do not unplug the cable and do not switch the camera off until it says DONE")
    if step not in ("belt-place", "mend"):
        print(f"  - rescue card: {'checked on ' + card_checked() if card_checked() else 'NOT checked yet (`card D:`)'}. Have it at hand, and read RECOVERY.md now, not later")
    if step in (*ON_USR, "uninstall"):
        print("  - the belt is on, by the last report" if belt_is_on() else "  - the belt is NOT on. With it, a power cut would end in Sony's updater: `belt-on` before, `belt-off` after" +
              (". You chose to go without it" if without_belt else ""))
    return input(f"\nType {PHRASES[step]} to go on, or only Enter to leave: ").strip() == PHRASES[step]


def after_look(folder: Path, raw: bytes) -> bool:
    """Your camera's script, the helpers that need it, and whether the disk is as in the first look."""
    stock, said = start_script.looked(raw)
    print(said)
    start_script.fill(DIST, manifest(), stock, YOURS)
    print(f"The six helpers that need your camera's start-up script are made, in {YOURS}. They are byte for byte the ones that were tested. They hold a file of Sony's: do not share them.")
    first = next((r for d, r in sessions(REPORTS, "look") if d != folder and went_well("look", r)), None)
    if first is None:
        print("This is the first look: there is no other to compare it with.")
        return True
    if what := start_script.changed(raw, first):
        print(f"STOP: this changed since the first look: {what}. Do not go on with a step that writes, and do not switch the camera off until you know why.")
        return False
    print("The same, byte for byte, as in the first look.")
    return True


RAW = re.compile(r"== raw (\w+) \d+\n(.*?)\n== end raw\n", re.S)


def send(step: str, without_belt: bool = False, only_rehearse: bool = False) -> int:
    lack = missing(step, belt=not without_belt)
    if lack and not only_rehearse:
        print(f"Before `{step}`, this is missing:\n  - " + "\n  - ".join(lack) + "\nNothing was sent.")
        return 2
    lib = set_up(step)
    n = rehearse(step, lib)
    print(f"Rehearsal passed: {O.R.LIB.name} ({len(lib):,} bytes), {n} forbidden packets refused.")
    if only_rehearse:
        print("The USB port was not touched.")
        return 0
    if step in PHRASES and not confirm(step, without_belt):
        print("Left. Nothing was sent.")
        return 2

    import ct1_stage2_service as service
    O.PLAIN = tuple((a, b.replace("run 1-check from this same folder: it deletes the file first", "run `status`, or `look` if nothing is installed: they delete the file first")) for a, b in O.PLAIN)
    O.R.CLEAR_SHA = SavedHere(REPORTS, restoring=step == "uninstall")
    REPORTS.mkdir(exist_ok=True)
    raw, exchanged = b"", False
    with O.Session(f"og4224_{STEPS[step][0]}", test="CT6") as session:
        session.archive_previous = keep_previous
        session.results.update(firmware=O.FIRMWARE, model=O.MODEL, which=step, library_sha256=O.R.LIB_SHA256, pc={"platform": platform.platform(), "python": sys.version.split()[0]})
        inner = O.SlowRead(service.connect(session))
        try:
            O.R.service_session(session, inner, lambda camera: O.R.body_run(session, camera, lib), lib)
            exchanged = True
        except BaseException:
            if step in WRITES:
                print(BELT_STAYS if step in BELTS else UNKNOWN)
            raise
        finally:
            time.sleep(2)
            f = session.dir / "readcheck_result.txt"
            raw = f.read_bytes() if f.is_file() else b""
    return finish(step, session.dir, raw, exchanged)


def finish(step: str, folder: Path, raw: bytes, exchanged: bool = True) -> int:
    """What the report says, in words, and what to do next."""
    if (folder / (PREVIOUS + ".sha256")).is_file():
        print(EARLIER, folder)
        return 1
    if (folder / O.OTHER).is_file():
        print("NOT COMPLETED. The camera had a report from another copy of this tool: the reason is above.", folder)
        return 1
    ok = exchanged and went_well(step, raw)
    if raw:
        print("\n" + RAW.sub(lambda m: f"({m[1]}, {len(m[2]):,} characters: saved, not shown)\n", words(raw).decode("utf8", "replace")))
    try:
        if ok and step == "look":
            ok = after_look(folder, raw)
        elif ok and step == "copy":
            ok = rescue_copy.report(raw, folder)
    except (start_script.NotGood, OSError) as e:
        print(f"The report is saved, but it does not serve: {e}. The camera did not change: this only read.")
        ok = False
    if todo := advice(step, raw):
        print("\n" + todo)
        ok = False
    elif not ok and (step in WRITES or step == "status"):
        print("\n" + UNCERTAIN)
    if step == "belt-look" and ok and PLACE in raw:
        print(PLACE_FIRST)
    if step == "belt-look" and not ok and b"mode=0 mode5=0 others=0 version=0000" in raw:
        print(TRIED)
    if step == "belt-on" and ok or step in WRITES and step not in BELTS and belt_is_on():
        print(BELT_ON)
    if ok and step == "trial-3":
        print("The start line is in place, and there is no program for it to start. Now: `belt-off` if the belt is on; unplug the cable; battery out for 10 seconds; switch on; try Bluetooth; `status`.")
    if ok and step == "install":
        print("Installed. Open gate still has to be switched on with C1, every time: by itself the camera starts in normal 16:9. Now: `belt-off` if the belt is on; unplug the cable; battery out "
              "for 10 seconds; switch on, and hold C1. Tell us how it went, also if it went wrong.")
    if ok and step == "belt-trial":
        print("From this report rescue/updater_mark.py makes the short tapes (RECOVERY.md). They are of this camera only.")
    print(("DONE. " if ok else "NOT COMPLETED. ") + f"Saved in {folder}. Unplug the cable and plug it back in before another step.")
    if step in LADDER or step in BELTS or step == "status":
        print(f"Next: {next_step()}.")
    return 0 if ok else 1


def show(root: Path | None = None) -> None:
    done = ladder(root)
    print(ALWAYS + "\n")
    print(f"  [{'x' if ram_tested(root) else ' '}] RAM test of this same program (2-load.cmd)")
    for s in LADDER:
        print(f"  [{'x' if s in done else ' '}] " + ("status, after the battery was out and with the start line in place" if s == "line" else s))
    print(f"\n  Rescue card: {'checked on ' + card_checked(root) if card_checked(root) else 'not checked'}.   Belt: {'ON' if belt_is_on(root) else 'off'}, by the last report.")
    print(f"  Next: {next_step(root)}.")


def card(where: str) -> int:
    if rescue_card.main([where]):
        return 1
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "rescue_card.json").write_text(json.dumps({"when": datetime.now().strftime("%d %b %Y, %H:%M"), "where": where}) + "\n", encoding="utf8")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", nargs="?", choices=[*STEPS, "card"])
    ap.add_argument("where", nargs="?", help="for `card`: the letter of the card reader, or a BODYDATA.DAT")
    ap.add_argument("--rehearse", action="store_true", help="only the simulated camera; the USB port is not touched")
    ap.add_argument("--without-belt", action="store_true", help="for trial-2, trial-3 and install: go on without the belt. A power cut could then leave a camera that does not start")
    a = ap.parse_args(argv)
    if a.step is None:
        show()
        try:
            said = input("\nType a step and press Enter (help: what each one does; only Enter: leave): ").split()
        except EOFError:                                       # there is nobody to type
            said = []
        if not said:
            return 0
        if said[0] == "help":
            print("\n" + __doc__)
            return 0
        return main(said) if said[0] in (*STEPS, "card") else print(f"There is no step called {said[0]}.") or 2
    if a.step == "card":
        if not a.where:
            print("Say where the card is: `card D:`, with the letter of the reader.")
            return 2
        return card(a.where)
    return send(a.step, a.without_belt, a.rehearse)


if __name__ == "__main__":
    sys.exit(main())
