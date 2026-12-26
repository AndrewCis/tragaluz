# SPDX-License-Identifier: GPL-3.0-or-later
"""The camera's start-up script, /usr/bin/startBTCore.sh: where it is on the disk, the line that is added to it, and the helpers that need it.

That script is Sony's and is not in this repository, not even inside the installer. `permanent.py look` only reads the camera, and brings back the
script with a copy of the disk around it. From it, here on the PC: the same script with our line is made, the holes of dist/permanent are filled in,
and a helper is kept only if it comes out byte for byte as the one that was tested (tools/filled.json). Nothing here talks to a camera."""
from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

FACTORY = "653e36790fa01309a8d082bc5c593075c873dfb2d2fb5782f4b5983ec54253fa"       # SHA-256 of the script, as firmware 2.02 has it
LENGTH, FIRST, MARK_LEN, MARK_AT = 1475, 1024, 8, 1404         # its bytes; the ones in its first block, which never change; the digits of the program's MD5, and where they go


class NotGood(Exception):
    """What was read from the camera does not serve, and why."""


def ask(right: bool, why: str) -> None:
    if not right:
        raise NotGood(why)


def digits(program: bytes) -> bytes:
    """The first digits of the program's MD5: the start line runs it only if they match."""
    mark, part = hashlib.md5(program).hexdigest()[:MARK_LEN].encode(), hashlib.md5()
    for i in range(len(program)):                              # no shorter piece of the program may pass for the whole
        ask(part.hexdigest()[:MARK_LEN].encode() != mark, f"the first {i} bytes of the program have the same digits")
        part.update(program[i:i + 1])
    return mark


def with_line(stock: bytes, mark: bytes) -> tuple[bytes, int]:
    """The factory script with the line that starts this program, and where in it the digits of the program's sum are.

    It is as long as the factory one, and differs from it in its last 512-byte sector only: power lost in the middle of that write leaves one or the
    other, and not a mix. The Bluetooth commands stay as they are; the room comes from spaces, from if/then written as &&, and from one echo to a log.

    First it leaves an empty file in RAM, /tmp_bt/o, so that src/status.c can tell that this script is the one that ran. A redirection alone and not
    `:>`: if it fails, a shell goes on after the first and may end at the second. Then it waits up to a minute for /setting, and starts the program only
    if its MD5 is the right one: when a program crashes, the camera's kernel reads the program's own file, and if its end is missing the kernel
    crashes too, at every switch-on. `busybox md5sum` and not `md5sum`: the camera has no link with that name."""
    unknown = "the start-up script is not the one of firmware 2.02 that is known here"
    ask(len(stock) == LENGTH and hashlib.sha256(stock).hexdigest() == FACTORY, unknown)
    line = (b"(>/tmp_bt/o;P=/setting/opengated;n=0;until [ $((n+=1)) = 60 ];do case `busybox md5sum<$P` in " + mark +
            b"*)exec $P --from-fserr;esac;sleep 1;done)<>/dev/null >&0 2>&0&\n")
    tail = re.sub(rb"(?m)^ +", b"", stock[FIRST:].rstrip(b"\n") + b"\n")
    for old, new, times in ((rb"(?m)^if (\[ -e \S+ \]); then\n(mv .+)\nfi\n", rb"\1&&\2\n", 2), (rb"(?m)^echo .+\n", b"", 1), (rb"(?m) > (\S+) &$", rb" >\1&", 1)):
        tail, n = re.subn(old, new, tail)
        ask(n == times, unknown)
    tail += line
    room = len(stock) - FIRST - len(tail)
    ask(room >= 0, "the start line does not fit")
    out = stock[:FIRST] + tail + b"\n" * room
    at = out.index(mark + b"*)")
    ask(len(out) == LENGTH and at == MARK_AT and b"\r" not in out and out.endswith(b"\n"), unknown)
    return out, at


def filled(empty: bytes, holes: list, stock: bytes, mark: bytes) -> bytes:
    text, b = {"stock": stock, "ours": with_line(stock, mark)[0]}, bytearray(empty)
    for at, what in holes:
        ask(not any(b[at:at + LENGTH]), "a hole of a helper is not empty")
        b[at:at + LENGTH] = text[what]
    return bytes(b)


def fill(folder: Path, man: dict, stock: bytes, out: Path) -> dict[str, Path]:
    """The seven helpers with this script in them, in `out`. Nothing is saved unless every one comes out as the one that was tested."""
    done = {}
    for name, h in man["helpers"].items():
        if not h["holes"]:
            continue
        b = (folder / h["file"]).read_bytes()
        ask(hashlib.sha256(b).hexdigest() == h["sha256"], f"{h['file']} is not the one that was published")
        b = filled(b, h["holes"], stock, man["line_digits"].encode())
        ask(hashlib.sha256(b).hexdigest() == h["filled_sha256"], f"{h['file']} did not come out as the one that was tested")
        done[name] = (out / h["file"], b)
    out.mkdir(parents=True, exist_ok=True)
    for path, b in done.values():
        path.write_bytes(b)
    (out / "startBTCore.sh").write_bytes(stock)
    return {n: p for n, (p, _) in done.items()}


# ---- the disk: what `look` and `copy` bring
PIECE = re.compile(rb"piece (\w+) at (\d+)\n== raw \w+ (\d+)\n")


def pieces(raw: bytes) -> dict[str, tuple[int, bytes]]:
    """{name: (where it is, in bytes, and what it has)}, opened by length: inside there may be anything."""
    out, at = {}, 0
    while m := PIECE.search(raw, at):
        n = int(m[3])
        ask(raw[m.end() + n:].startswith(b"\n== end raw\n"), "a piece does not end where it says")
        out[m[1].decode()] = (int(m[2]), raw[m.end():m.end() + n])
        at = m.end() + n
    return out


def where(got: dict[str, tuple[int, bytes]]) -> tuple[int, int, bytes, bytes]:
    """The script's two blocks, its bytes, and what follows them in the second: from the file system's own tables, and not from what the camera says."""
    def at(p: int, n: int) -> bytes:
        for start, b in got.values():
            if start <= p and p + n <= start + len(b):
                return b[p - start:p - start + n]
        raise NotGood(f"the report does not bring what is at {p}")
    ask({"script", "entry", "head"} <= set(got), "the report does not bring the three pieces of the disk")
    sb = at(1024, 1024)
    ask(struct.unpack_from("<H", sb, 56)[0] == 0xEF53 and struct.unpack_from("<I", sb, 24)[0] == 0 and struct.unpack_from("<H", sb, 88)[0] == 256, "this is not the disk expected")
    _, b = got["entry"]
    hits = []
    for i in range(0, len(b) - 255, 256):                      # the entry whose two blocks hold the script
        mode, _, size = struct.unpack_from("<HHI", b, i)
        one, two, *rest = struct.unpack_from("<15I", b, i + 40)
        if size == LENGTH and mode >> 12 == 8 and not any(rest):
            try:
                data = at(one * 1024, 1024) + at(two * 1024, 1024)
            except NotGood:
                continue
            if hashlib.sha256(data[:LENGTH]).hexdigest() == FACTORY:
                hits.append((one, two, data[:LENGTH], data[LENGTH:]))
    ask(len(hits) == 1, f"{len(hits)} entries of the disk lead to the factory script")
    return hits[0]


def looked(raw: bytes) -> tuple[bytes, str]:
    """The script, from what `look` brought, and a line about where it is. NotGood if the camera and the PC do not agree on the place."""
    one, two, stock, tail = where(pieces(raw))
    said = re.search(rb"^the script's blocks: (\d+) and (\d+)$", raw, re.M)
    ask(said is not None and (int(said[1]), int(said[2])) == (one, two), f"the camera says other blocks than the ones found here ({one} and {two})")
    return stock, (f"The script is in blocks {one} and {two}, by the camera and by what was read here. Only {two} would ever be written, and after the "
                   f"script that block has {'zeros' if not any(tail) else 'other data, which does not change'}.")


def changed(now: bytes, before: bytes) -> str | None:
    """What of the disk is not as in an earlier look, or None. The camera itself never writes there."""
    a, b = pieces(before), pieces(now)
    out = []
    for name, (at, x) in b.items():
        was = a.get(name, (at, b""))[1]
        if was != x:
            first = next((i for i, (p, q) in enumerate(zip(was, x)) if p != q), min(len(was), len(x)))
            out.append(f"{name}, from block {(at + first) // 1024}")
    return "; ".join(out) or None
