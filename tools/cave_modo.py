# SPDX-License-Identifier: GPL-3.0-or-later
"""Assembles src/og_by_mode.s, the code that gives the size of the 4K picture and its place on the rear screen by the sensor's mode, into
src/og_by_mode.json.

Only needed after a change in that source. tools/gen_4224.py checks that the result is that of the source, and tests/test_by_mode.py runs it."""
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

SRC = Path(__file__).resolve().parents[1] / "src"
CAVE, BACK = 0xC0FD80, 0x4C7B9C                                # the free end of the coprocessor's program, and where the code for the size goes on
JUMPS = {"by_mode_size": 0x4C7B20, "by_mode_fit": 0x1F5C60}


def branch(at: int, to: int) -> bytes:
    """b.w"""
    off = to - at - 4
    s, i1, i2 = off >> 24 & 1, off >> 23 & 1, off >> 22 & 1
    return struct.pack("<HH", 0xF000 | s << 10 | off >> 12 & 0x3FF, 0x9000 | (1 ^ i1 ^ s) << 13 | (1 ^ i2 ^ s) << 11 | off >> 1 & 0x7FF)


def main():
    s = SRC / "og_by_mode.s"
    with tempfile.TemporaryDirectory() as d:
        o = Path(d) / "by_mode.o"
        subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "thumb-freestanding-eabi", "-mcpu=cortex_a9", "-c", str(s), "-o", str(o)], check=True)
        with o.open("rb") as f:
            e = ELFFile(f)
            code = bytearray(e.get_section_by_name(".text").data())
            sym = {x.name: x["st_value"] & ~1 for x in e.get_section_by_name(".symtab").iter_symbols()}
            assert not e.get_section_by_name(".rel.text"), "it does not stand alone"
    for name in ("_p_factory_size", "_p_open_gate_size"):
        k = sym[name]
        assert code[k:k + 4] == b"\xaf\xf3\x00\x80", name
        code[k:k + 4] = branch(CAVE + k, BACK)
    assert len(code) % 4 == 0 and len(code) <= 0xE0
    (SRC / "og_by_mode.json").write_text(json.dumps({
        "source": "src/og_by_mode.s", "source_sha256": hashlib.sha256(s.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), "cave": hex(CAVE), "bytes": code.hex(),
        "jumps": {hex(at): branch(at, CAVE + sym[name]).hex() for name, at in JUMPS.items()}}, indent=1) + "\n", encoding="utf8", newline="\n")
    print("og_by_mode.json:", len(code), "bytes", {n: hex(CAVE + sym[n]) for n in JUMPS})


if __name__ == "__main__":
    main()
