# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/opengate.py: its rehearsal with the reports that the real helpers give in the simulated camera, and what it must refuse.

    .venv/Scripts/python.exe -X utf8 tests/test_opengate.py"""
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import types
from pathlib import Path

import emu as E
import host as H

sys.path.insert(0, str(H.ROOT / "tools"))
import opengate as O  # noqa: E402

FACTORY = b"start-up script: FACTORY\n"


def refused(f, *a):
    try:
        f(*a)
    except SystemExit as e:
        assert "Nothing was sent" in str(e), e
        return
    raise AssertionError("it was accepted")


def without_rehearse(answers):
    """The three steps as the owner runs them, down to the USB port: only the device itself is the kit's simulated camera, first in mass storage mode and
    then in service mode. Issue 1: --rehearse stops before it loads the USB side, and two of its files were missing here."""
    import ct1_sim
    import ct1_stage2_service as service
    import usb.core  # noqa: F401 - what service.connect() loads once a camera is there
    O.c.use_pmca()
    from pmca.usb import MscDevice  # noqa: F401
    from pmca.usb.driver.generic import libusb
    from pmca.usb.sony import isSonyMscCamera  # noqa: F401
    assert libusb.MscContext and libusb.VendorSpecificContext
    O.time = types.SimpleNamespace(sleep=lambda _s: None)       # the wait for a real camera to settle
    real, reports, info, sha = service.connect, O.REPORTS, b"stands in for the camera's DeviceInfo.xml", O.DEVICE_INFO_SHA
    with tempfile.TemporaryDirectory() as folder:
        O.REPORTS = Path(folder)
        def step(mode, answer, files=None, fault=None):
            cameras = []

            def connect(session):
                O.R.run_helper = lambda _data: (answer, "canned")
                O.DEVICE_INFO_SHA = O.hashlib.sha256(info).hexdigest()
                msc = ct1_sim.SimDriver("msc")
                service.phase_a(session, msc)
                cameras.extend((msc, O.make_sim(O.R.library(), {"/usr/share/pmbp/DeviceInfo.xml": info, **(files or {})}, fault)))
                return cameras[1]

            service.connect, out = connect, io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    rc = O.main([mode])
            finally:
                service.connect, O.DEVICE_INFO_SHA = real, sha
            for d in O.REPORTS.glob("CT6_2*"):                 # two steps in the same second would ask for the same folder
                d.rename(O.REPORTS / f"CT6_step{len(list(O.REPORTS.iterdir()))}_{d.name[4:]}")
            assert not cameras[0].unexpected and not cameras[1].unexpected
            assert re.search(r"--[a-z]", out.getvalue()) is None, "it names an option that is not here"
            return rc, cameras[1], out.getvalue()

        for mode, answer in answers.items():
            rc, camera, out = step(mode, answer)
            assert rc == 0 and "\nDONE." in out, out[-1500:]
            assert camera.loads == 1 and "/tmp/jiritsu/libJit.so" not in camera.fs
            saved = [f for f in O.REPORTS.glob("CT6_*/readcheck_result.txt") if f.read_bytes() == answer]
            assert len(saved) == 1, "the report is saved"

        # what it finds in the camera: its own report of the step before goes; anything of another tool stays as it was, nothing is sent, and it says what to do
        report, lib = "/tmp_wbshd/readcheck_result.txt", "/tmp/jiritsu/libJit.so"
        rc, camera, out = step("load", answers["load"], {report: answers["check"]})
        assert rc == 0 and camera.loads == 1 and camera.fs[report] == answers["load"], out[-1500:]
        for path, words in ((report, "The cable has to be out"), (lib, "Taking the battery out does not remove it")):
            for mode, answer in answers.items():
                rc, camera, out = step(mode, answer, {path: b"another tool's"})
                assert rc == 1 and camera.loads == 0 and camera.fs[path] == b"another tool's" and words in out and "NOT COMPLETED." in out, out[-1500:]
        rc, camera, out = step("check", answers["check"], fault="sticky")       # the file that was sent cannot be deleted; the next run does it
        assert "it deletes the file first" in out and lib in camera.fs
        rc, camera, out = step("check", answers["check"], {lib: camera.fs[lib]})
        assert rc == 0 and lib not in camera.fs, out[-1500:]
        O.REPORTS = reports
    print("PASS  the three steps without --rehearse, down to the USB port, also with something left in the camera")


def main():
    answers = {}
    w, program = E.World("t300"), (H.ROOT / "build/t300/opengated_lean").read_bytes()
    try:
        for mode in ("check", "load", "status"):
            lib = O.set_up(mode)
            r = w.usb(lib, raw=True)                           # the real helper, in the simulated camera
            w.wait(5)
            if mode == "status" and E.OWN is None:             # the simulated camera's start-up script is a stand-in, and the report says so
                assert b"start-up script: NOT THE FACTORY ONE\n" in r and not O.went_well(mode, r)
                head, end = r.split(b"start-up script: NOT THE FACTORY ONE\n")
                r = head + FACTORY + end[:end.rindex(b"== done")]
                r += f"== done, bytes written before this line: {len(r)}\n".encode()
            if mode == "status":
                assert b"program in RAM: there, bytes=%d\n  sha256=%s\n" % (len(program), O.manifest()["program_sha256"].encode()) in r, r[:600]
                assert b"kernel log" not in r
            assert O.whole(mode, r) and O.went_well(mode, r), (mode, r[-600:])
            answers[mode] = r
            n = O.rehearse(mode, lib, r)
            assert n == 15
            for damaged in (r[:-1], r[1:], r.replace(b"euid 0", b"euid 1"), r[:len(r) // 2], b"", r + r):
                assert not O.whole(mode, damaged) and not O.went_well(mode, damaged)
            refused(O.rehearse, mode, lib, r[:len(r) // 2])
            assert not any(O.went_well(m, r) for m in O.MODES if m != mode), "one step's report is not another's"
            print("PASS ", mode, f"{len(r):,} bytes of report")
        assert w.flash_log == [], "something was written to the permanent memory"
    finally:
        w.close()
    no = O.first_lines("check") + b"COMPAT=NO\nOUTCOME: COMPAT_DONE\n"
    no += f"== done, bytes written before this line: {len(no)}\n".encode()
    assert O.whole("check", no) and not O.went_well("check", no)

    there = b"".join((O.first_lines("status"), FACTORY, b"installed program: THERE, bytes=5\n", b"OUTCOME: STATUS_CHECK_DONE\n"))
    there += f"== done, bytes written before this line: {len(there)}\n".encode()
    assert O.whole("status", there) and not O.went_well("status", there)

    real, O.DIST = O.DIST, H.OUT / "dist_damaged"              # a helper that is not the one in the manifest is not sent
    shutil.rmtree(O.DIST, ignore_errors=True)
    shutil.copytree(real, O.DIST)
    f = O.DIST / json.loads((real / "manifest.json").read_text(encoding="utf8"))["helpers"]["ramtest"]["file"]
    b = bytearray(f.read_bytes())
    b[len(b) // 2] ^= 1
    f.write_bytes(b)
    refused(O.set_up, "load")
    O.DIST = real

    # another camera, or another firmware: it stops before anything is sent
    lib = O.set_up("load")
    O.R.make_sim = lambda x, files=None, fault=None: O.make_sim(x, {"/usr/share/pmbp/DeviceInfo.xml": b"another camera"}, fault)
    s, camera, stopped = O.R.simulate(lib, O.R.body_run)
    assert "nothing else is sent" in stopped and "SET_FILE2" not in O.R.sent(s) and camera.loads == 0, stopped
    print("PASS  another camera, a damaged helper and reports that are not whole are refused")
    for mode in O.MODES:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert O.main([mode, "--rehearse"]) == 0
        assert "The USB port was not touched." in out.getvalue()
    print("PASS  --rehearse")
    O.R.make_sim = O.make_sim
    without_rehearse(answers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
