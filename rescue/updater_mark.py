# SPDX-License-Identifier: GPL-3.0-or-later
"""The short tape: it makes a ZV-E1 that no longer switches on start in Sony's updater, which reinstalls the whole system from the card. It speaks to no camera.

    updater_mark.py <folder of the report of belt-trial> [output folder] [--writing]

NEVER USED ON A REAL CAMERA. What has been done on one is the mark itself, put over USB with the camera healthy (RECOVERY.md).

In that report the camera, healthy, put the mark (src/belt.h), read how it is left, ciphered, in its memory, took it off and read again. Here the two pictures are
compared, and from 2 to 4 sectors of 512 bytes come out: neither its ciphering key nor its file system have to be understood when it no longer switches on.

    4-look-mark.tape      only reads: is the mark there? It has no order to write in it
and only with --writing:
    5-put-mark.tape       puts it. Afterwards: the card with BODYDATA.DAT, and a battery
    6-take-mark-off.tape  takes it off
    7-force-mark.tape     like 5, for when the power went while it was being written and one sector was left with rubbish: knowing another is enough

The key for the start over the cable comes from the copy (permanent.py copy), which is looked for beside this folder. The tapes are of that one camera: do not share them.
If the belt is used again (at every installation), the sectors change: make the tapes again from the new report."""
from __future__ import annotations

import re
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import tape  # noqa: E402
import wire  # noqa: E402
from start_script import NotGood, ask, pieces  # noqa: E402

LOOK, PUT, OFF, FORCE = 4, 5, 6, 7
MARKS = (b"MODE       ", b"MODE5      ")


def entries(folder: bytes) -> dict[bytes, bytes]:
    out = {}
    for i in range(0, len(folder), 32):
        e = folder[i:i + 32]
        if e[0] == 0:
            break
        if e[0] != 0xE5 and e[11] != 0x0F and not e[11] & 8:
            ask(e[:11] not in out, "a name is twice in the folder")
            out[e[:11]] = e
    return out


def pictures(raw: bytes) -> dict:
    """{on|off: {folder, version, …}} of what the camera brought, or NotGood. The names in the report are in Spanish (src/belt.c): carpeta = folder,
    puesto = on, cruda = ciphered, desde_todo = read from the start of the memory."""
    p = pieces(raw)
    m = re.search(rb"setting begins at sector (\d+)\n", raw)
    ask(m is not None, "where /setting begins is missing")
    begins, out = int(m[1]), {"begins": int(m[1])}
    for which, suffix in (("off", ""), ("on", "_puesto")):
        f = {}
        for n, name, length in (("folder", "carpeta", 4096), ("version", "version", 512)):
            for kind, tail in (("", ""), ("_raw", "_cruda"), *((("_whole", "_desde_todo"),) if n == "folder" else ())):
                k = name + suffix + tail
                ask(k in p and len(p[k][1]) == length, f"the piece «{k}» is missing")
                f[n + kind] = p[k]
        ask(f["folder"][0] == f["folder_raw"][0] and f["version"][0] == f["version_raw"][0], "the pieces are not of the same place")
        ask(f["folder_whole"][0] == begins * 512 + f["folder"][0] and f["folder_whole"][1] == f["folder_raw"][1], "read in the two ways, the bytes are not the same")
        out[which] = f
    return out


def taken(raw: bytes) -> dict:
    """{sectors: [(number from the start of the memory, without the mark, with it)]}, in the order they are written to put it."""
    f = pictures(raw)
    a, b = f["off"], f["on"]
    ask(a["folder"][0] == b["folder"][0] and a["version"][0] == b["version"][0], "the folder moved between the two pictures")
    ea, eb = entries(a["folder"][1]), entries(b["folder"][1])
    ask(not any(n[:4] == b"MODE" for n in ea) and all(n in eb and eb[n][26:] == bytes(6) for n in MARKS), "the pictures are not of the mark on and off")
    ask(a["version"][1][:2] == b"\x02\x02" and b["version"][1][:2] == b"\0\0", "the version written down is not the one expected")
    rest = lambda e: {n: x for n, x in e.items() if n not in MARKS}
    no_time = lambda e: {n: x[:11] + x[26:] for n, x in rest(e).items()}
    ask(no_time(ea) == no_time(eb), "something else changed in the folder between the two pictures")
    out = []
    for n in ("version", "folder"):                            # the folder last: it is the one that has "mode"
        place = f["begins"] + a[n][0] // 512
        for i in range(0, len(a[n][1]), 512):
            x, y = a[n + "_raw"][1][i:i + 512], b[n + "_raw"][1][i:i + 512]
            ask((x == y) == (a[n][1][i:i + 512] == b[n][1][i:i + 512]), "the ciphered bytes do not change where the clear ones do")
            if x != y:
                out.append((place + i // 512, x, y, b"MODE       " in {b[n][1][k:k + 11] for k in range(i, i + 512, 32)} if n == "folder" else False))
    with_mode = [s for s in out if s[3]]
    ask(2 <= len(out) <= 4 and len(with_mode) == 1, f"{len(out)} sectors change, and from 2 to 4 were expected")
    out = [s for s in out if not s[3]] + with_mode             # and inside it, the sector of "mode" the last
    return {"sectors": [s[:3] for s in out], "ciphered": a["folder"][1] != a["folder_raw"][1]}


def with_plan(prog: bytes, s: list[tuple[int, bytes, bytes]], table: bytes, mode: int) -> bytes:
    if mode == OFF:                                            # backwards: first it stops being asked for, and then the rest
        s = [(n, y, x) for n, x, y in reversed(s)]
    ask(1 <= len(s) <= 4 and len(table) == 512, "too many sectors")
    plan = struct.pack("<4I", mode, zlib.crc32(table), len(s), 0)
    plan += b"".join(struct.pack("<3I", n, zlib.crc32(x), zlib.crc32(y)) for n, x, y in s) + bytes(12 * (4 - len(s)) + 32)
    assert len(plan) == tape.PLAN - 16
    rest = plan + prog[8 + tape.PLAN:] + (b"".join(y for _, _, y in s) if mode != LOOK else b"")
    return prog[:8] + b"OGRESCAT" + struct.pack("<II", len(rest), zlib.crc32(rest)) + rest


def make(r: dict, key: int, table: bytes, out_dir: Path, writing: bool = False) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    out, all_ = [], [("4-look-mark", LOOK, "look at the mark: only reads")]
    if writing:
        all_ += [("5-put-mark", PUT, "WRITES: puts the mark that starts Sony's updater"), ("6-take-mark-off", OFF, "WRITES: takes that mark off"),
                 ("7-force-mark", FORCE, "WRITES: puts the mark even if one sector is damaged")]
    for name, mode, what in all_:
        out.append(out_dir / f"{name}.tape")
        wire.save(out[-1], wire.tape(wire.group(with_plan(tape.program(mode != LOOK, True), r["sectors"], table, mode), key)), what=what)
    return out


def the_copy(folder: Path) -> dict:
    import rescue_copy
    for d in sorted(folder.resolve().parent.glob("CT6_*_kit"), reverse=True):
        try:
            return rescue_copy.opened((d / "readcheck_result.txt").read_bytes())
        except (NotGood, OSError):
            continue
    raise NotGood("there is no copy beside this folder that serves (permanent.py copy), and the key and the table of partitions come from there")


def main(argv: list[str]) -> int:
    writing = "--writing" in argv
    argv = [a for a in argv if a != "--writing"]
    if len(argv) not in (1, 2):
        raise SystemExit(__doc__)
    folder = Path(argv[0])
    try:
        r = taken((folder / "readcheck_result.txt").read_bytes())
        k = the_copy(folder)
    except (NotGood, OSError) as e:
        print(f"No tape comes out of this folder: {e}.")
        return 1
    out = Path(argv[1]) if len(argv) == 2 else folder / "tapes"
    for p in make(r, k["key"], k["table"], out, writing):
        label, _ = wire.load(p)
        print(f"{p.name:24s} {label['seconds']:6.2f} s   {label['what']}")
    print(f"\n{len(r['sectors'])} sectors of 512 bytes. They are in {out}. Keep a copy outside this PC, and do not share them." +
          ("" if writing else " The ones that write come only with --writing."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
