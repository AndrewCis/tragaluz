#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Send one of the three helpers to the camera over USB, and save its report in reports/.

    opengate.py check      reads only: is it the right camera, with the right firmware, and is its memory as expected?
    opengate.py load       puts the program in the camera's RAM. Taking the battery out removes it
    opengate.py status     reads only: what the program has done since it was loaded

Before it touches the USB port it runs the whole exchange against a simulated camera. With --rehearse it stops there.
Nothing here installs anything in the camera's permanent memory: that is tools/permanent.py, which has been run on one real camera only."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CT1, CT6 = ROOT / "transport/camera_tests/CT1_usb_first_contact", ROOT / "transport/camera_tests/CT6_memory_read_check"
sys.path[:0] = [str(CT1), str(CT6), str(ROOT / "tools")]
import ct1_common as c  # noqa: E402
import ct6_level1_run as R  # noqa: E402

DIST, REPORTS = ROOT / "dist/t300", ROOT / "reports"
FIRMWARE, MODEL = "2.02", "ZV-E1"
DEVICE_INFO_SHA = "e44713178fad970870ead845c93abdfcf150c418de11b306da91f2d09d67c1b7"      # /usr/share/pmbp/DeviceInfo.xml of firmware 2.02
MODES = {                      # helper, level line, outcome line
    "check": ("compat", "91", "OUTCOME: COMPAT_DONE"),
    "load": ("ramtest", "94", "OUTCOME: RAMTEST_LAUNCHED"),
    "status": ("status", "95", "OUTCOME: STATUS_CHECK_DONE"),
}
HELPER_SECONDS = 120           # a helper answers when it is done; the kit's own 5 s are too short
TITLES = {"check": "compatibility check, reads only", "load": "RAM test, nothing written to the flash", "status": "status, reads only"}
END = re.compile(rb"^== done, bytes written before this line: ([0-9]{1,8})\n\Z", re.M)
OTHER = "other_report.bin"
OURS = re.compile(rb"readcheck 1 level [0-9]+\neuid 0\n== ZV-E1 2\.02 [^\n]{1,80} rate=[0-9]+M: ([^\n]{1,90}) ==\n")
LEFT = ("another copy of this tool left the report of its last step in the camera's memory. That step left nothing halfway. The report is saved here now, as other_report.bin, and nothing "
        "else was done. Unplug the cable, plug it back in and do this same step again")
LEFT_BELT = ("another copy of this tool left the report of a step with the belt in the camera's memory. It is saved here now, as other_report.bin, and nothing else was done. The belt may still "
             "be ON: do not switch the camera off yet. Unplug the cable, plug it back in and run `permanent.py belt-off`")
KEEP_ON = ("STOP. The camera still has the report of a step that writes in its permanent memory, done from another copy of this tool, and how it ended is not known here. Nothing else was done. "
           "Do NOT switch the camera off and do NOT take the battery out. Go back to that other copy if you have it. If you do not, unplug the cable, plug it back in and run `permanent.py status`, "
           "which saves that report.")
make_sim = R.make_sim


class SlowRead:
    """The kit's USB device, with a longer wait for the answer."""

    def __init__(self, inner):
        self._inner = inner

    def read(self, length, ep=0, timeout=None):
        return self._inner.read(length, ep, HELPER_SECONDS * 1000 if timeout is None else timeout)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class SavedHere:
    """Equal to the SHA-256 of any report saved in reports/. The kit deletes a report left in the camera's RAM only if it equals its
    CLEAR_SHA: so only one that is already here, byte for byte."""

    def __init__(self, root: Path):
        self.known = {hashlib.sha256(f.read_bytes()).hexdigest() for name in ("readcheck_result.txt", OTHER) for f in root.glob("CT6_*/" + name)}

    def __eq__(self, other):
        return other in self.known

    __hash__ = None


# What the kit says when it stops, where it names options of its own script that are not here, and what to do with this one.
PLAIN = (
    ("a result file is already on the RAM disk",
     "the camera's memory still has a report from another tool, or one that is cut. Nothing was changed. Unplug the USB cable, switch the "
     "camera off, take the battery out for 10 seconds and start again from 1-check. The cable has to be out: with it in, the camera may keep its memory. "
     "That also removes the program, if it was loaded"),
    ("a libJit.so is already on the service partition",
     "another tool left its own file in the camera's service folder. It was left alone, and nothing was changed. Taking the battery out does not remove it: "
     "use the tool that put it there, or open an issue with the folder that is named below"),
    ("THE LIBRARY MAY STILL BE ON THE SERVICE PARTITION",
     "!! The file that was sent may still be in the camera's service folder. The camera does not run it by itself. Unplug the cable, plug it back in and run "
     "1-check from this same folder: it deletes the file first"),
)


def plain(text):
    return next((mine for theirs, mine in PLAIN if text and theirs in text), text)


class Session(c.Session):
    """The kit's, with those three messages in plain words. The kit's own go to transcript.jsonl, for whoever reads the report."""

    def say(self, text):
        if plain(text) != text:
            self.log("kit", text=text)
        super().say(plain(text))

    def finish(self, status, error=None):
        if plain(error) != error:
            self.log("kit", text=error)
        return super().finish(status, plain(error))


def left_here(session, old: bytes) -> None:
    """The camera has a report that is not saved here. Of a step that leaves nothing halfway, it is saved, and the next try goes on. It comes back only
    if the report is of a step that writes: then nobody should take the battery out before knowing how it ended."""
    ours, end = OURS.match(old), END.search(old)
    if not ours:
        raise c.StopTest(PLAIN[0][0])
    title, done = ours[1].decode("utf8", "replace"), bool(end and 0 < end.start() == int(end[1]))
    reads = title.endswith(("reads only", "nothing written to the flash"))
    if done and (reads or title.startswith(("belt ", "the place of the card"))):
        session.save_bytes(OTHER, old)
        raise c.StopTest(LEFT_BELT if title.startswith("belt ") else LEFT)
    if reads:
        raise c.StopTest(PLAIN[0][0])
    session.keep_on = True


def manifest() -> dict:
    return json.loads((DIST / "manifest.json").read_text(encoding="utf8"))


def first_lines(mode: str) -> bytes:
    return f"readcheck 1 level {MODES[mode][1]}\neuid 0\n== ZV-E1 2.02 {manifest()['picture']} rate=300M: {TITLES[mode]} ==\n".encode()


def whole(mode: str, data: bytes) -> bool:
    """The report begins and ends as this helper's do, and its last line counts the bytes before it."""
    end = END.search(data)
    return bool(end and end.start() == int(end[1]) and data.startswith(first_lines(mode)) and
                data[:end.start()].endswith(b"\n" + MODES[mode][2].encode() + b"\n"))


def set_up(mode: str) -> bytes:
    """The helper's bytes, checked against the manifest, with the kit told what to expect of it."""
    name, level, _ = MODES[mode]
    helpers = manifest()["helpers"]
    path, sha = DIST / helpers[name]["file"], helpers[name]["sha256"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SystemExit(f"{path.name} is not the file named in the manifest (SHA-256 differs). Nothing was sent.")

    def check_result(data: bytes) -> dict:
        lines = data.decode("utf8", "replace").split("\n")
        return {"bytes": len(data), "sha256": c.sha256(data), "header_ok": lines[0] == f"readcheck 1 level {level}",
                "euid": next((x[5:] for x in lines if x.startswith("euid ")), None), "sections": [x for x in lines if x.startswith("== ")],
                "problems": sum(x.startswith("!!") for x in lines),
                "complete": whole(mode, data), "done": whole(mode, data)}

    def known_answer(session, camera):
        there, data = R.read_known(session, camera, R.KNOWN_PATH)
        if not there or c.sha256(data) != DEVICE_INFO_SHA:
            raise c.StopTest(f"this is not a {MODEL} with firmware {FIRMWARE}; nothing else is sent")
        session.say(f"Camera: {MODEL}, firmware {FIRMWARE}")

    R.LEVEL, R.DESIGN, R.LIB, R.LIB_SHA256 = int(level) + 100, f"og4224_{name}", path, sha
    R.KNOWN_LIBS = {h["sha256"]: f"og4224 {n}" for n, h in helpers.items()}
    R.check_result, R.known_answer = check_result, known_answer
    c.EXPECTED_FIRMWARE, c.PRIVATE_ROOT = FIRMWARE, REPORTS
    c.EXTRACTED, R.KNOWN_FILE = ROOT, "LICENSE"                # the kit's simulated camera opens a file of Sony's here; rehearse() gives it a stand-in
    return R.library()


def rehearse(mode: str, lib: bytes, report: bytes | None = None) -> int:
    """The whole exchange with the kit's simulated camera, and the packets that must be refused. `report`: what the helper answers."""
    global DEVICE_INFO_SHA
    head = first_lines(mode) + MODES[mode][2].encode() + b"\n"
    answer = report or head + f"== done, bytes written before this line: {len(head)}\n".encode()
    stand_in = b"stands in for the camera's DeviceInfo.xml"        # the camera's own file is not in this repository

    def sim(lib_, files=None, fault=None):
        return make_sim(lib_, {"/usr/share/pmbp/DeviceInfo.xml": stand_in, **(files or {})}, fault)

    real, DEVICE_INFO_SHA = DEVICE_INFO_SHA, hashlib.sha256(stand_in).hexdigest()
    R.make_sim, R.run_helper = sim, lambda _data: (answer, "canned")
    try:
        s, camera, stopped = R.simulate(lib, R.body_run)
    finally:
        DEVICE_INFO_SHA = real
    res = s.results["ct6"].get("result", {})
    if stopped or camera.unexpected or not (res.get("header_ok") and res.get("complete") and res.get("done")):
        raise SystemExit(f"The rehearsal with the simulated camera failed: {stopped} {camera.unexpected} {res}. Nothing was sent.")
    if R.sent(s).count("SET_FILE2") != 1 or R.sent(s).count("FILE_DELETE2") != 1 or "/tmp/jiritsu/libJit.so" in camera.fs or camera.loads != 1:
        raise SystemExit("The rehearsal left something in the simulated camera. Nothing was sent.")
    return len(R.refusals(lib))


def went_well(mode: str, data: bytes) -> bool:
    if not whole(mode, data):
        return False
    if mode == "check":
        return b"\nCOMPAT=YES\n" in data
    return mode == "load" or b"start-up script: FACTORY\n" in data and b"installed program: (not there)\n" in data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=list(MODES))
    ap.add_argument("--rehearse", action="store_true", help="only the simulated camera; the USB port is not touched")
    a = ap.parse_args(argv)
    lib = set_up(a.command)
    n = rehearse(a.command, lib)
    print(f"Rehearsal passed: {R.LIB.name} ({len(lib):,} bytes), {n} forbidden packets refused.")
    if a.rehearse:
        print("The USB port was not touched.")
        return 0

    import ct1_stage2_service as service
    R.CLEAR_SHA = SavedHere(REPORTS)
    REPORTS.mkdir(exist_ok=True)
    raw, exchanged = b"", False
    with Session(f"og4224_{MODES[a.command][0]}", test="CT6") as session:
        session.results.update(firmware=FIRMWARE, model=MODEL, which=a.command, library_sha256=R.LIB_SHA256,
                               pc={"platform": platform.platform(), "python": sys.version.split()[0]})
        session.archive_previous = left_here
        inner = SlowRead(service.connect(session))
        try:
            R.service_session(session, inner, lambda camera: R.body_run(session, camera, lib), lib)
            exchanged = True
        finally:
            time.sleep(2)
            f = session.dir / "readcheck_result.txt"
            raw = f.read_bytes() if f.is_file() else b""
    if raw:
        print("\n" + raw.decode("utf8", "replace"))
    ok = exchanged and went_well(a.command, raw)
    if getattr(session, "keep_on", False):
        print(KEEP_ON)
    elif (session.dir / OTHER).is_file():
        print("NOT COMPLETED. The camera had a report from another copy of this tool: the reason is above.")
    else:
        print("DONE." if ok else "NOT COMPLETED. If you are in doubt, unplug the cable and take the battery out for 10 seconds: that removes the program.")
    print(f"Saved in {session.dir}. Unplug the cable and plug it back in before another step.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
