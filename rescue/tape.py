# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes, on the PC, the long tapes from the copy of a camera (permanent.py copy). It speaks to no camera.

    tape.py <folder of the report of the copy> [output folder] [--writing]
    tape.py question             only number 0, which carries nothing of any camera

NEVER USED ON A REAL CAMERA, nor played from a real Raspberry Pi. Read RECOVERY.md before anything else.

It makes:  0-question.tape      a signal without meaning: is the chip listening? It loads nothing.
           1-look.tape          only reads: says if the 64 KB around the script are the original ones. It has no order to write in it.
and only with --writing:
           2-rehearsal-NN.tape  writes again what is already in the script's piece. It only works with everything original.
           3-restore-NN.tape    puts back piece NN, of 4 KB; one tape for each piece.

The tapes hold Sony's data of that camera: do not publish or share them."""
from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import wire  # noqa: E402

PLAN = 112
PIECES = 16
LOOK, RESTORE, REHEARSE = 0, 1, 2
QUESTION = "question: a chip that listens answers with 13 short flashes"


def program(writes: bool, mark: bool = False) -> bytes:
    """Compiles the program that runs inside the camera. The one that only looks is compiled without the part that writes. With `mark`, the one of updater_mark.py."""
    from elftools.elf.elffile import ELFFile
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d) / "r.elf"
        p = subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-freestanding-none", "-mcpu=cortex_a35+strict_align-neon-fp_armv8", "-mgeneral-regs-only",
                            "-Oz", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-fno-builtin", "-fno-inline-functions", "-fno-stack-protector", "-fno-pic", "-fno-unwind-tables",
                            "-fno-asynchronous-unwind-tables", "-nostdlib", f"-DPLAN_BYTES={PLAN}", *(["-DWRITES"] if writes else []), *(["-DMARK"] if mark else []), f"-Wl,-T,{HERE / 'src/rescue.ld'}",
                            "-Wl,--build-id=none", "-o", str(elf), str(HERE / "src/start.S"), str(HERE / "src/rescue.c")], capture_output=True, text=True, encoding="utf8", errors="replace")
        if p.returncode:
            raise SystemExit(p.stderr)
        with elf.open("rb") as f:
            e, mem = ELFFile(f), {}
            assert e["e_entry"] == wire.LOAD
            for s in e.iter_sections():
                if s["sh_flags"] & 2 and s["sh_type"] == "SHT_PROGBITS" and s["sh_size"]:
                    mem[s["sh_addr"]] = s.data()
    first = mem[wire.LOAD]
    end = struct.unpack_from("<Q", first, 8 + PLAN)[0]
    assert max(a + len(b) for a, b in mem.items()) <= end < wire.LOAD + 8000 and end % 8 == 0
    out = bytearray(end - wire.LOAD)
    for a, b in mem.items():
        out[a - wire.LOAD:a - wire.LOAD + len(b)] = b
    assert len(out) == end - wire.LOAD and out[8:16] == b"OGRESCAT"
    return bytes(out)


def with_plan(prog: bytes, r: dict, mode: int, which: int = 0) -> bytes:
    """The program with that camera's measures in it. r: what rescue_copy.opened gives."""
    pieces = [r["zone"][i:i + 4096] for i in range(0, len(r["zone"]), 4096)]
    assert len(pieces) == PIECES and all(len(t) == 4096 for t in pieces) and r["from"] % 8 == 0
    data = pieces[which] if mode else b""
    assert len(r["table"]) == 512 and len(r["head"]) == 2048
    plan = struct.pack("<7I16II", mode, r["from"], which, zlib.crc32(r["table"]), r["disk_sector"], zlib.crc32(r["head"][:1024]), zlib.crc32(r["head"][1024:]),
                       *(zlib.crc32(t) for t in pieces), 0)
    assert len(plan) == PLAN - 16
    rest = plan + prog[8 + PLAN:] + data
    return prog[:8] + b"OGRESCAT" + struct.pack("<II", len(rest), zlib.crc32(rest)) + rest


def make(r: dict, out_dir: Path, writing: bool = False) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    reads, out, which = program(False), [], r["script"]

    def one(name: str, steps: list[int], what: str):
        out.append(out_dir / name)
        wire.save(out[-1], steps, what=what)
    one("0-question.tape", wire.question(), QUESTION)
    one("1-look.tape", wire.tape(wire.group(with_plan(reads, r, LOOK), r["key"])), "look: only reads")
    if writing:
        writes = program(True)
        one(f"2-rehearsal-{which:02d}.tape", wire.tape(wire.group(with_plan(writes, r, REHEARSE, which), r["key"])), f"REHEARSAL: writes in piece {which} the same that it already has")
        for k in range(PIECES):
            one(f"3-restore-{k:02d}.tape", wire.tape(wire.group(with_plan(writes, r, RESTORE, k), r["key"])), f"RESTORE: writes the original piece {k} if it is not there")
    return out


def main(argv: list[str]) -> int:
    writing = "--writing" in argv
    argv = [a for a in argv if a != "--writing"]
    if len(argv) not in (1, 2):
        raise SystemExit(__doc__)
    if argv[0] == "question":
        wire.save(HERE / "0-question.tape", wire.question(), what=QUESTION)
        return 0
    import rescue_copy
    folder = Path(argv[0])
    try:
        r = rescue_copy.opened((folder / "readcheck_result.txt").read_bytes())
    except (rescue_copy.NotGood, OSError) as e:
        print(f"No tape comes out of this folder: {e}.")
        return 1
    out = Path(argv[1]) if len(argv) == 2 else folder / "tapes"
    for p in make(r, out, writing):
        label, _ = wire.load(p)
        print(f"{p.name:24s} {label['seconds']:6.2f} s   {label['what']}")
    print(f"\nThey are in {out}. They hold Sony's data of this camera: do not share them." + ("" if writing else " The ones that write come only with --writing."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
