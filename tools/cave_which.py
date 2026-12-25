# SPDX-License-Identifier: GPL-3.0-or-later
"""Assembles src/og_which_fix.s, the code that picks one of the two hot pixel fixes by the sensor's mode, into src/og_which_fix.json.

Only needed after a change in that source. tools/gen_all.py checks that the result is that of the source, and tests/test_tables.py runs it."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cave_modo import SRC, branch  # noqa: E402

CAVE, LIVE = 0xC0FED0, 0x8C1BB8                                # between the two pieces, with 16 zeros before and more after; and the word that comes here
TO = {"_p_at_100": 0xC0FE00, "_p_at_4224": 0xC0FF40}


def main():
    s = SRC / "og_which_fix.s"
    with tempfile.TemporaryDirectory() as d:
        o = Path(d) / "which.o"
        subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "thumb-freestanding-eabi", "-mcpu=cortex_a9", "-c", str(s), "-o", str(o)], check=True)
        with o.open("rb") as f:
            e = ELFFile(f)
            code = bytearray(e.get_section_by_name(".text").data())
            sym = {x.name: x["st_value"] & ~1 for x in e.get_section_by_name(".symtab").iter_symbols()}
            assert not e.get_section_by_name(".rel.text"), "it does not stand alone"
    for name, to in TO.items():
        k = sym[name]
        assert code[k:k + 4] == b"\xaf\xf3\x00\x80", name
        code[k:k + 4] = branch(CAVE + k, to)
    assert len(code) % 4 == 0 and len(code) <= 0x40 and sym["which_fix"] == 0
    (SRC / "og_which_fix.json").write_text(json.dumps({
        "source": "src/og_which_fix.s", "source_sha256": hashlib.sha256(s.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), "cave": hex(CAVE), "bytes": code.hex(),
        "commit_at": hex(LIVE), "commit_bytes": branch(LIVE, CAVE).hex()}, indent=1) + "\n", encoding="utf8", newline="\n")
    print("og_which_fix.json:", len(code), "bytes")


if __name__ == "__main__":
    main()
