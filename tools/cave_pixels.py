# SPDX-License-Identifier: GPL-3.0-or-later
"""Assembles the hot pixel fix (ddxbase, by Maximapple, GPL v3) from its source, into upstream/ddxbase_pr49/cave.json, and the same for the sensor's two modes
of 4K at 100 and 120, into src/og_pixels_100p.json.

Only needed after a change in that source. tools/gen_4224.py compares the first with OpenGate Studio's copy.

The second one differs in four instructions: the modes that it looks at, and the rows that it adds, none. At 4224 x 2816 the camera is told that the first
row is 0, and what is left out before it has to be added; at 3840 x 2560 the first row that it is told is the real one, 140. It has an address of its own,
because a put back leaves the code in the camera's memory."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parents[1] / "upstream/ddxbase_pr49"
OUT_100 = HERE.parents[1] / "src/og_pixels_100p.json"
COMMIT = "b8ad1659d2de3d8faf4c6acf02ca460343c3e1ed"
CAVE_100 = 0xC0FE00
CHANGES = (("    bic     ip, ip, #0x2000\n", "    bic     ip, ip, #0x2\n"), ("    cmp     ip, #0x08c0\n", "    cmp     ip, #0x07e0\n"),
           ("    cmp     ip, #0x0820\n", "    cmp     ip, #0x07e0\n"), ("    add     r0, r0, r1, lsr #1\n", "    nop.w\n"))


def branch(src, dst, link):
    off = dst - (src + 4)
    s, i1, i2 = (off >> 24) & 1, (off >> 23) & 1, (off >> 22) & 1
    a = 0xF000 | s << 10 | (off >> 12) & 0x3FF
    b = (0xD000 if link else 0x9000) | (1 ^ i1 ^ s) << 13 | (1 ^ i2 ^ s) << 11 | (off >> 1) & 0x7FF
    return a.to_bytes(2, "little") + b.to_bytes(2, "little")


def assemble(asm, at):
    with tempfile.TemporaryDirectory() as d:
        s, o = Path(d) / "cave.s", Path(d) / "cave.o"
        s.write_text(asm, encoding="ascii")
        subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "thumb-freestanding-eabi", "-mcpu=cortex_a9", "-c", str(s), "-o", str(o)], check=True)
        with o.open("rb") as f:
            e = ELFFile(f)
            code = bytearray(e.get_section_by_name(".text").data())
            sym = {x.name: x["st_value"] & ~1 for x in e.get_section_by_name(".symtab").iter_symbols()}
    for name, target, link in (("_p_bl_lookup", "FN_LOOKUP_DESC", 1), ("_p_bl_load_base", "FN_LOAD_DDX", 1), ("_p_bw_resume_base", "RESUME", 0),
                               ("_p_bl_load_fast", "FN_LOAD_DDX", 1), ("_p_bw_resume_fast", "RESUME", 0)):
        k = sym[name]
        assert code[k:k + 4] == b"\xaf\xf3\x00\x80", name
        code[k:k + 4] = branch(at["CAVE"] + k, at[target], link)
    assert len(code) == 176 and len(code) % 4 == 0
    return code


def main():
    t = (HERE / "emu_ddxbase.py").read_text(encoding="utf8")
    num = lambda n: int(re.search(rf"^{n} = (0x[0-9A-Fa-f]+)", t, re.M)[1], 16)
    asm = re.search(r'asm_src = """\n(.*?)"""', t, re.S)[1]
    at = {n: num(n) for n in ("LIVE", "RESUME", "CAVE", "FN_LOOKUP_DESC", "FN_LOAD_DDX")}
    code = assemble(asm, at)
    (HERE / "cave.json").write_text(json.dumps({
        "source": "https://github.com/ArcaneLantern/zve1-open-gate-test/pull/49 contrib/zv-e1/ddxbase/emu_ddxbase.py", "revision": COMMIT,
        "cave": hex(at["CAVE"]), "bytes": code.hex(), "commit_at": hex(at["LIVE"]), "commit_bytes": branch(at["LIVE"], at["CAVE"], 0).hex(),
        "targets": {k: hex(v) for k, v in at.items()}}, indent=1) + "\n", encoding="utf8", newline="\n")
    for old, new in CHANGES:
        assert asm.count(old) == 1, old
        asm = asm.replace(old, new)
    other = assemble(asm, at | {"CAVE": CAVE_100})
    OUT_100.write_text(json.dumps({"source": "upstream/ddxbase_pr49/emu_ddxbase.py, with the four changes of tools/cave_pixels.py", "of": hashlib.sha256(code).hexdigest(),
                                   "cave": hex(CAVE_100), "bytes": other.hex(), "commit_at": hex(at["LIVE"]), "commit_bytes": branch(at["LIVE"], CAVE_100, 0).hex()}, indent=1) + "\n", encoding="utf8", newline="\n")
    print("cave.json:", len(code), "bytes;", OUT_100.name, len(other), "bytes")


if __name__ == "__main__":
    main()
