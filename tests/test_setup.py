# SPDX-License-Identifier: GPL-3.0-or-later
"""The installer for the PC, once setup/make.py has made it. It installs in a folder of its own, away from the person's, and never looks for a camera.

    .venv/Scripts/python.exe -X utf8 tests/test_setup.py [another folder]"""
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MADE = ROOT / "build/setup"
EXE, ZIP = MADE / "Tragaluz-Setup.exe", MADE / "Tragaluz.zip"
CLEAN = {k: os.environ[k] for k in ("SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE") if k in os.environ} | {"PATH": r"C:\Windows\System32;C:\Windows"}       # a PC without Python


def setup(where: Path, *more: str, exe: Path = EXE) -> int:
    return subprocess.run([str(exe), "/quiet", "/dir", str(where), *more], env=CLEAN, timeout=120).returncode


def tree(d: Path) -> dict[str, str]:
    return {f.relative_to(d).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in d.rglob("*") if f.is_file()}


def inside(d: Path, code: str) -> str:
    """Some lines in the Python that came with it."""
    p = subprocess.run([str(d / "python/python.exe"), "-I", "-B", "-X", "utf8", "-c", code], cwd=d, env=CLEAN, capture_output=True, text=True, encoding="utf8", timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def main() -> None:
    top = Path(tempfile.mkdtemp(prefix="tragaluz setup ", dir=sys.argv[1] if len(sys.argv) > 1 else None))
    try:
        d = top / "Jos\u00e9 \u00d1and\u00fa \u65e5\u672c \u042f & (1)" / "Tragaluz"
        with zipfile.ZipFile(ZIP) as z:
            want = {n.split("/", 1)[1]: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()}
        assert not any(n.split("/")[0] in ("reports", ".venv") for n in want)
        assert setup(d, "/links", str(top / "desk \u00f1")) == 0
        got = tree(d)
        assert got.pop("installed.txt") and got == want, (set(got) ^ set(want))
        print(f"PASS  {len(want)} files, each one as it was packed, in a folder with letters of four alphabets")

        lnk = (top / "desk \u00f1/Tragaluz.lnk").read_bytes()
        assert all(x.encode("utf-16-le") in lnk for x in (r"python\pythonw.exe", r"window\tragaluz.py", r"window\art\icon.ico")) and str(d).encode("utf-16-le") in lnk
        said = inside(d, "import sys, tkinter, ctypes, usb, usb.backend.libusb0, usb.backend.libusb1, libusb_package, importlib_resources, Cryptodome.Cipher.AES, Cryptodome.Hash.SHA256\n"
                         "sys.path[:0] = ['window', 'tools', 'transport/third_party/sony-pmca-re']\n"
                         "import flow, plan, tragaluz, permanent, opengate\n"
                         "from pmca.usb.driver.generic import libusb\n"
                         "h = flow.Hands(); print(h.ready(), h.whole, h.python.is_file(), h.helping() is False, libusb_package.find_library('libusb-1.0') is not None)\n"
                         "r = tkinter.Tk(); r.withdraw(); print(r.tk.call('info', 'patchlevel')); r.destroy()\n"
                         "import os\n"
                         "mine = os.getcwd().lower(); print(*{m.__file__ for m in list(sys.modules.values()) if getattr(m, '__file__', None) and not os.path.abspath(m.__file__).lower().startswith(mine)})")
        assert said.splitlines()[0] == "True True True True True" and len(said.splitlines()) <= 3 and not "".join(said.splitlines()[2:]).strip(), said
        print("PASS  it runs with its own Python, its own components and nothing of this PC's; the shortcut opens the window")

        notes = d / "reports/CT6_a/readcheck_result.txt"        # what has to be there to take the permanent version out
        notes.parent.mkdir(parents=True)
        notes.write_text("the camera's own script")
        (d / "mine.txt").write_text("something of the person's")
        (d / "gone").mkdir()
        (d / "gone/x").write_text("of another version")
        with (d / "installed.txt").open("a", encoding="utf8") as f:
            f.write("gone\nreports\n..\n")                      # an older version had it; and nobody can make it take `reports`, or go out of the folder
        (d / "window/flow.py").write_text("an old one")
        assert setup(d) == 0
        assert notes.read_text() == "the camera's own script" and (d / "mine.txt").is_file() and not (d / "gone").exists() and hashlib.sha256((d / "window/flow.py").read_bytes()).hexdigest() == want["window/flow.py"]
        print("PASS  another version on top: everything new, and the reports as they were")

        (d / "window/flow.py").write_text("an old one")
        before = tree(d)
        with (d / "tools/permanent.py").open("rb"):             # in use: Windows does not let the folder be moved
            assert setup(d) == 1
        after = {k: v for k, v in tree(d).items() if not k.startswith(".new/")}
        assert after == before, sorted(set(after.items()) ^ set(before.items()))[:6]
        name = "Tragaluz ZV-E1 " + str(d.resolve()).lower().replace("\\", "/")
        lock = ctypes.windll.kernel32.CreateMutexW(None, False, name)
        assert setup(d) == 2 and tree(d) == before | {k: v for k, v in tree(d).items() if k.startswith(".new/")}
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(lock))
        print("PASS  with a file in use the old version comes back whole, and with the window open it waits")

        (d / ".old").mkdir()                                    # the power went in the middle of the change
        (d / "tools").rename(d / ".old/tools")
        (d / "window").rename(d / ".old/window")
        assert setup(d) == 0
        got = tree(d)
        assert {k: got[k] for k in want} == want and set(got) - set(want) == {"installed.txt", "mine.txt", "reports/CT6_a/readcheck_result.txt"}
        print("PASS  cut in half, the next time it puts everything right")

        raw = bytearray(EXE.read_bytes())
        raw[len(raw) // 2] ^= 1
        (top / "bad.exe").write_bytes(raw)
        assert setup(top / "none", exe=top / "bad.exe") != 0 and not (top / "none/window").exists()
        print("PASS  damaged in the download, it installs nothing")
    finally:
        shutil.rmtree(top, ignore_errors=True)


if __name__ == "__main__":
    main()
