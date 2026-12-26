#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the program and its helpers into dist/. Needs the packages in requirements.txt and nothing else.

    python -X utf8 tools/build.py            build
    python -X utf8 tools/build.py --check    build, and fail unless the result is byte for byte what dist/ had before
    python -X utf8 tools/build.py --script reports/installer/startBTCore.sh
                                             after a change in the sources: with your own camera's start-up script, works out again what
                                             the six helpers with holes have to be once they are filled in (tools/filled.json)

dist/t300 has the three helpers of the RAM version. dist/permanent has the ones of the installer and of the rescue (PERMANENT.md). Six of
those need the camera's start-up script, which is Sony's: they are built with filler in its place, and the filler is then set to zeros.
tools/start_script.py fills them in, on your PC, with the script read from your own camera."""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import re
import subprocess
import sys
import zlib
from pathlib import Path

from elftools.elf.elffile import ELFFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import start_script as script  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC, BUILD, DIST = ROOT / "src", ROOT / "build/t300", ROOT / "dist/t300"
LIB_MAX = 65520                # the most that the camera takes in one upload
WITH = ["-DOG_SETS"]            # the tables of tools/gen_all.py ask for it
ZIG = [sys.executable, "-m", "ziglang", "cc"]
WARN = ["-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-Wl,-s", "-fno-asynchronous-unwind-tables", "-fno-unwind-tables"]
# only the GNU symbol table, as Sony's own programs on the camera have, and the tiny code model: the program has to fit in an upload
DAEMON = ["-target", "aarch64-linux-gnu.2.17", *WARN, "-Wl,--dynamic-linker=/lib/ld-linux-aarch64.so.1", "-Wl,--hash-style=gnu", "-mcmodel=tiny"]
HELPER = ["-target", "aarch64-linux-gnu", *WARN, "-fPIC", "-shared", "-fvisibility=hidden", "-nostdlib", "-ffreestanding",
          "-fno-stack-protector", "-fno-builtin", "-Wl,-z,max-page-size=4096"]
DAEMON_SRC = ["opengated.c", "og_engine.c", "og_rules.c", "og_safety.c"]
THERE = {"open", "close", "read", "write", "pwrite", "fsync", "rename", "system", "usleep", "dlsym"}      # what a helper may ask of the camera's own C library
PERMANENT, FILLED = ROOT / "dist/permanent", ROOT / "tools/filled.json"
HELPERS = {"compat": ("ramhelper.c", []), "ramtest": ("ramhelper.c", ["-DRAM_TEST"]), "status": ("status_ram.c", [])}


# The installer (PERMANENT.md). They have to read the whole program: a larger buffer
BIG = "-DOG_BUF=100000u"
INSTALLER = {"status": ("status.c", [BIG]), "look": ("installer.c", ["-DMODE=2", BIG]), "trialfile": ("installer.c", ["-DMODE=3", BIG]),
             "trialsame": ("installer.c", ["-DMODE=4", BIG]), "trialline": ("installer.c", ["-DMODE=5", BIG]),
             "uninstall": ("installer.c", ["-DMODE=1", BIG]), "install": ("installer.c", ["-DMODE=0", BIG, "-DOG_FROM_RAM"])}
# The rescue (RECOVERY.md). They know nothing of the program, and are built with the label that they had when they ran on a real camera, on
# 25 December 2026, so that these are the same bytes: all but `beltplace` and `mend`, which have only run on the PC.
LABEL = "4224x2816 23.98p"
RESCUE = {"kit": ("rescue_copy.c", []), "mendlook": ("mend.c", []), "mend": ("mend.c", ["-DOG_MEND"]), "beltlook": ("belt.c", ["-DBELT=0"]),
          "beltplace": ("belt.c", ["-DBELT=4"]), "belttrial": ("belt.c", ["-DBELT=1"]), "belton": ("belt.c", ["-DBELT=2"]), "beltoff": ("belt.c", ["-DBELT=3"])}
CAMERA_OWN = {"beltplace": {"Backup_read", "Backup_write", "Backup_sync_subsystem"}}      # of the camera's own application, and only as weak symbols


def run(args: list[str]) -> None:
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf8", errors="replace")
    if p.returncode:
        raise SystemExit(f"{' '.join(args[-6:])}\n{p.stdout}{p.stderr}")


def c_array(name: str, data: bytes, sha: bool = True) -> str:
    def rows(b: bytes) -> str:
        return "".join("    " + ",".join(f"0x{x:02x}" for x in b[i:i + 16]) + ",\n" for i in range(0, len(b), 16))
    return (f"#define {name}_LEN {len(data)}u\n" + (f"static const uint8_t {name}_SHA256[32] = {{\n{rows(hashlib.sha256(data).digest())}}};\n" if sha else "") +
            f"static const uint8_t {name}[{len(data)}] = {{\n{rows(data)}}};\n")


def pack(data: bytes) -> bytes:
    """Raw deflate, the smallest of a few settings: src/unpack.h undoes it in the camera."""
    best = min((c.compress(data) + c.flush() for c in (zlib.compressobj(9, zlib.DEFLATED, -15, m, s) for m in range(1, 10) for s in (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FILTERED))), key=len)
    if zlib.decompress(best, -15) != data:
        raise SystemExit("the compressed program does not come back as it was")
    return best


def daemon(name: str, extra: list[str]) -> bytes:
    out = BUILD / name
    run([*ZIG, *DAEMON, *extra, *WITH, "-I", str(BUILD), "-I", str(SRC), *[str(SRC / s) for s in DAEMON_SRC], "-ldl", "-o", str(out)])
    return out.read_bytes()


def helper(name: str) -> bytes:
    return compiled(name, *HELPERS[name], DIST, BUILD)


def compiled(name: str, src: str, extra: list[str], where: Path, headers: Path) -> bytes:
    out = where / f"libJit_og4224_{name}.so"
    run([*ZIG, *HELPER, *extra, "-DOG_PACKED", "-I", str(headers), "-I", str(SRC), str(SRC / src), "-o", str(out)])
    own = CAMERA_OWN.get(name, set())
    with out.open("rb") as f:
        undefined = [s for s in ELFFile(f).get_section_by_name(".dynsym").iter_symbols() if s.name and s["st_shndx"] == "SHN_UNDEF"]
        wanted = {s.name for s in undefined}
        strong = {s.name for s in undefined if s.name in own and s["st_info"]["bind"] != "STB_WEAK"}
    if strong or not wanted <= THERE | own:
        raise SystemExit(f"{out.name} needs {sorted(wanted - THERE | strong)}, which OpenGate Studio's helpers do not")
    if out.stat().st_size > LIB_MAX:
        raise SystemExit(f"{out.name}: {out.stat().st_size:,} B, over the {LIB_MAX:,} B of one upload")
    return out.read_bytes()


def filler(which: str) -> bytes:
    """As long as the start-up script, and of it only the first letter of each of its two blocks, which the compiler puts inside the code."""
    b = bytearray((b"#" + b"".join(hashlib.sha256(f"tragaluz filler {which} {i}".encode()).digest() for i in range(47)))[:script.LENGTH])
    b[1024] = b'g'[0]
    return bytes(b)


def permanent(lean: bytes, own: bytes | None) -> dict:
    """The helpers of dist/permanent, with zeros where Sony's script goes, and what each one has to be once it is filled in."""
    PERMANENT.mkdir(parents=True, exist_ok=True)
    digits, sums = script.digits(lean), json.loads(FILLED.read_text(encoding="utf8"))
    program = hashlib.sha256(lean).hexdigest()
    if own is not None:
        sums = {"program_sha256": program, "line_sha256": hashlib.sha256(script.with_line(own, digits)[0]).hexdigest(), "helpers": {}}
    elif sums["program_sha256"] != program:
        raise SystemExit("The program is not the one of tools/filled.json. After a change in it, build once with --script and your own camera's start-up "
                         "script. The three helpers of the RAM version are built already.")
    text = {"stock": filler("stock"), "ours": filler("ours")}
    head = "/* Generated by tools/build.py, with filler where Sony's script goes. Do not edit. */\n#pragma once\n#include <stdint.h>\n"
    whole = c_array("OG_DAEMON", lean)
    (BUILD / "og_payload_id.h").write_text(head + whole[:whole.index("static const uint8_t OG_DAEMON[")], encoding="utf8", newline="\n")
    (BUILD / "og_bt_stock.h").write_text(head + c_array("OG_BT_STOCK", text["stock"], sha=False), encoding="utf8", newline="\n")
    line = c_array("OG_BT_INPLACE", text["ours"])
    sha = "".join("    " + ",".join(f"0x{x:02x}" for x in bytes.fromhex(sums["line_sha256"])[i:i + 16]) + ",\n" for i in (0, 16))
    line = re.sub(r"(_SHA256\[32\] = \{\n).*?\};", lambda m: m[1] + sha + "};", line, flags=re.S)
    (BUILD / "og_bt_inplace.h").write_text(head + f"#define OG_BT_MARK_AT  {script.MARK_AT}u      /* the first digits of the program's MD5 in it */\n"
                                           f"#define OG_BT_MARK_LEN {script.MARK_LEN}u\n#define OG_BT_BLOCK    0        /* which of the script's two blocks changes */\n"
                                           f"static const uint8_t OG_BT_ANY_SHA256[32] = {{{', '.join(f'0x{x:02x}' for x in bytes.fromhex(script.ANY))}}};\n"
                                           f"#define OG_BT_LAST_MARK_AT {script.OLDER_MARK_AT}u  /* a line of the first installer published here, in the last sector */\n"
                                           f"static const uint8_t OG_BT_LAST_SHA256[32] = {{{', '.join(f'0x{x:02x}' for x in bytes.fromhex(script.OLDER))}}};\n"
                                           + line, encoding="utf8", newline="\n")
    label = BUILD / "label"
    label.mkdir(exist_ok=True)
    body = (BUILD / "body_config.h").read_text(encoding="utf8")
    (label / "body_config.h").write_text(re.sub(r'(#define OG_PICTURE\s+)"[^"]+"', rf'\1"{LABEL}"', body), encoding="utf8", newline="\n")
    with cf.ThreadPoolExecutor(4) as pool:
        jobs = {n: pool.submit(compiled, n, *x, PERMANENT, BUILD if n in INSTALLER else label) for n, x in (INSTALLER | RESCUE).items()}
        built = {n: j.result() for n, j in jobs.items()}
    said = {}
    for n, b in built.items():
        empty, holes = bytearray(b), []
        for what, x in text.items():
            while (at := empty.find(x)) >= 0:
                empty[at:at + len(x)] = bytes(len(x))
                holes.append([at, what])
        if any(x[i:i + 16] in empty for x in text.values() for i in range(1, len(x) - 16)):
            raise SystemExit(f"{n}: filler is left in it")
        file, holes = f"libJit_og4224_{n}.so", sorted(holes)
        (PERMANENT / file).write_bytes(empty)
        said[n] = {"file": file, "bytes": len(empty), "sha256": hashlib.sha256(empty).hexdigest(), "holes": holes}
        if holes and own is not None:
            sums["helpers"][n] = hashlib.sha256(script.filled(bytes(empty), holes, own, digits)).hexdigest()
        if holes:
            said[n]["filled_sha256"] = sums["helpers"][n]
    if own is not None:
        FILLED.write_text(json.dumps(sums, indent=1) + "\n", encoding="utf8", newline="\n")
        print(f"{FILLED.name} is new: what the six helpers have to be once they are filled in. They have not run on any camera.")
    picture = re.search(r'#define OG_PICTURE\s+"([^"]+)"', body)[1]
    man = {"picture": picture, "label": LABEL, "body": "ZV-E1 2.02", "program_sha256": program, "factory_sha256": script.FACTORY, "line_sha256": sums["line_sha256"],
           "line_digits": digits.decode(), "installer": list(INSTALLER), "rescue": list(RESCUE), "helpers": said}
    (PERMANENT / "manifest.json").write_text(json.dumps(man, indent=1) + "\n", encoding="utf8", newline="\n")
    return man


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--script", type=Path)
    a = ap.parse_args()
    own = a.script.read_bytes() if a.script else None
    if own is not None and hashlib.sha256(own).hexdigest() != script.FACTORY:
        raise SystemExit(f"{a.script} is not the factory start-up script of firmware 2.02")
    there = lambda: {f"{d.name}/{p.name}": p.read_bytes() for d in (DIST, PERMANENT) if d.exists() for p in d.glob("*") if p.is_file()}
    before = there()
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    run([sys.executable, "-I", "-X", "utf8", str(ROOT / "tools/join_daemon.py")])
    run([sys.executable, "-I", "-X", "utf8", str(ROOT / "tools/gen_4224.py"), "--rate", "4224"])
    run([sys.executable, "-I", "-X", "utf8", str(ROOT / "tools/gen_4224.py"), "--rate", "all"])
    with cf.ThreadPoolExecutor(3) as pool:
        full, lean = pool.map(lambda x: daemon(*x), (("opengated", []), ("opengated_lean", ["-DOG_LEAN"])))
        head = "/* Generated by tools/build.py. Do not edit. */\n#pragma once\n#include <stdint.h>\n"
        for name, data in (("og_payload.h", full), ("og_payload_lean.h", lean)):
            whole = c_array("OG_DAEMON", data)
            (BUILD / name).write_text(head + whole[:whole.index("static const uint8_t OG_DAEMON[")] + c_array("OG_DAEMON_PACKED", pack(data), sha=False),
                                      encoding="utf8", newline="\n")
        built = dict(zip(HELPERS, pool.map(helper, HELPERS)))
    if pack(lean) not in built["ramtest"]:
        raise SystemExit("the RAM helper does not carry the program")
    picture = re.search(r'#define OG_PICTURE\s+"([^"]+)"', (BUILD / "body_config.h").read_text(encoding="utf8"))[1]
    man = {"picture": picture, "body": "ZV-E1 2.02", "program_sha256": hashlib.sha256(lean).hexdigest(),
           "helpers": {n: {"file": f"libJit_og4224_{n}.so", "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in built.items()}}
    (DIST / "manifest.json").write_text(json.dumps(man, indent=1) + "\n", encoding="utf8", newline="\n")
    for n, h in man["helpers"].items():
        print(f"{h['sha256']}  {h['file']}  {h['bytes']:,} B")
    print(f"{man['program_sha256']}  the program inside, {len(lean):,} B")
    print("dist/permanent, whose last step, `install`, has never been run on any camera (PERMANENT.md):")
    for h in permanent(lean, own)["helpers"].values():
        print(f"{h['sha256']}  {h['file']}  {h['bytes']:,} B" + (", with holes" if h["holes"] else ""))
    if a.check:
        now = there()
        if now != before:
            print("DIFFERENT from what dist/ had:", ", ".join(sorted(n for n in now | before if now.get(n) != before.get(n))))
            return 1
        print("The same, byte for byte, as what dist/ had.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
