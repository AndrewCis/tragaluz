# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes Tragaluz-Setup.exe and Tragaluz.zip: what is committed in this repository, plus the Python that runs this and the four components of the camera's side, plus Zadig.

    .venv/Scripts/python.exe -X utf8 setup/make.py path/to/zadig-2.9.exe        leaves them in build/setup/

It downloads nothing. The program is compiled with the C# compiler that comes with Windows."""
import hashlib
import io
import py_compile
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/setup"
CSC = Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
ZADIG = "4ecaa95df3da3621486a043aef8b3050b8bafe7c901402871e816229ef82039b"            # 2.9, signed by Akeo Consulting
PARTS = ("usb", "libusb_package", "importlib_resources", "Cryptodome", "pyusb-*.dist-info", "libusb_package-*.dist-info", "importlib_resources-*.dist-info", "pycryptodomex-*.dist-info")
NOT = re.compile(r"(^|/)(__pycache__|test|tests|idlelib|ensurepip|turtledemo|lib2to3|SelfTest|site-packages|demos|tzdata)(/|$)|^DLLs/_(test|ctypes_test)|\.(pyc|pdb|lib)$")
ABOUT = """Zadig 2.9, by Pete Batard (Akeo Consulting): https://zadig.akeo.ie
It puts the USB driver that Tragaluz needs. The file is as its author signed it, SHA-256 {sum}.
GNU General Public License, version 3 or later: the same text as LICENSE, in the folder above.
Source code: https://github.com/pbatard/libwdi/releases/tag/v1.5.1
"""


def python_files(home: Path):
    """The interpreter and its library, without tests, editors and what is only to build."""
    for f in [*home.glob("*.exe"), *home.glob("*.dll"), home / "LICENSE.txt"]:
        yield f.name, f
    for top in ("DLLs", "Lib", "tcl"):
        for f in sorted((home / top).rglob("*")):
            rel = f.relative_to(home).as_posix()
            if f.is_file() and not NOT.search(rel):
                yield rel, f


def payload(zadig: Path) -> dict[str, bytes]:
    assert not subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout, "there is something without committing"
    out = {}
    with tarfile.open(fileobj=io.BytesIO(subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout)) as t:
        for m in t.getmembers():
            if m.isfile() and m.name != ".gitignore":
                out[m.name] = t.extractfile(m).read()
    home = Path(sys.base_prefix)
    assert sys.version_info[:2] == (3, 12) and (home / "pythonw.exe").is_file(), home
    for rel, f in python_files(home):
        out["python/" + rel] = f.read_bytes()
    site = ROOT / ".venv/Lib/site-packages"
    for part in PARTS:
        found = [f for d in site.glob(part) for f in d.rglob("*") if f.is_file()]
        assert found, f"{part} is missing in .venv"
        for f in found:
            rel = f.relative_to(site).as_posix()
            if not NOT.search(rel) and f.name not in ("direct_url.json", "uv_cache.json", "RECORD", "INSTALLER", "REQUESTED"):
                out["python/Lib/site-packages/" + rel] = f.read_bytes()
    raw = zadig.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == ZADIG, "that is not Zadig 2.9"
    out["zadig/zadig.exe"], out["zadig/ABOUT.txt"] = raw, ABOUT.format(sum=ZADIG).encode()
    work = OUT / "pyc"                                         # compiled beforehand: the window opens sooner, and nothing is written there later
    for rel in [r for r in out if r.startswith("python/Lib/") and r.endswith(".py")]:
        src = work / "x.py"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(out[rel])
        try:
            py_compile.compile(str(src), cfile=str(work / "x.pyc"), dfile=rel, doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        except py_compile.PyCompileError:                      # some are not for this version, and nothing uses them
            continue
        folder, name = rel.rsplit("/", 1)
        out[f"{folder}/__pycache__/{name[:-3]}.cpython-312.pyc"] = (work / "x.pyc").read_bytes()
    shutil.rmtree(work)
    assert not any(r.split("/")[0] in ("reports", ".venv", "build") for r in out)
    return out


def zipped(files: dict[str, bytes], top: str = "") -> bytes:
    date = subprocess.run(["git", "log", "-1", "--format=%cd", "--date=format:%Y %m %d %H %M %S"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel in sorted(files):
            i = zipfile.ZipInfo(top + rel, tuple(map(int, date)))
            i.compress_type, i.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(i, files[rel])
    return b.getvalue()


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    files = payload(Path(sys.argv[1]))
    inside = zipped(files)
    work = OUT / "work"
    work.mkdir()
    (work / "payload.zip").write_bytes(inside)
    (work / "Sum.cs").write_text(f'static class Whole {{ public const string Sum = "{hashlib.sha256(inside).hexdigest()}"; }}\n', encoding="ascii")
    (work / "wall.png").write_bytes((ROOT / "window/art/100/day3.png").read_bytes())
    exe = OUT / "Tragaluz-Setup.exe"
    p = subprocess.run([str(CSC), "/nologo", "/target:winexe", "/platform:anycpu", "/optimize", "/codepage:65001", f"/win32icon:{ROOT / 'window/art/icon.ico'}", f"/win32manifest:{ROOT / 'setup/setup.manifest'}",
                        "/r:System.IO.Compression.dll", f"/resource:{work / 'payload.zip'},payload.zip", f"/resource:{work / 'wall.png'},wall.png", f"/out:{exe}", str(ROOT / "setup/Setup.cs"), str(work / "Sum.cs")],
                       capture_output=True, text=True, encoding="utf8", errors="replace")
    assert p.returncode == 0, p.stdout
    shutil.rmtree(work)
    (OUT / "Tragaluz.zip").write_bytes(zipped(files, "Tragaluz/"))                    # the same, for whoever prefers not to run a program
    sums = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in (exe, OUT / "Tragaluz.zip"))
    (OUT / "SHA256SUMS.txt").write_text(sums, encoding="ascii", newline="\n")
    print(f"{len(files)} files, {sum(map(len, files.values())) / 1e6:.0f} MB")
    print(*(f"{f.stat().st_size / 1e6:6.1f} MB  {f.name}" for f in OUT.iterdir()), sep="\n")
    print(sums, end="")


if __name__ == "__main__":
    main()
