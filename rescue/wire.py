# SPDX-License-Identifier: GPL-3.0-or-later
"""The signal of the CXD90057 chip's start over the cable: how it is written and how it is understood. Only Python's own library; it runs the same on a PC and on a Pi.

Times and format are the ones published by DavidBuchanan314/ILCE-7M4-RE (α7 IV, this same chip) and dino2048/zv-e10-toolkit. All of them are exact multiples of
1/48,000 of a second, the step of this line. A "tape" is the list of those steps: 1 = line released (the camera pulls it up), 0 = line to ground."""
from __future__ import annotations

import json
import struct
import zlib

STEP = 48_000                                                  # steps per second
IDLE = 6                                                       # half a cycle of the background tone, which cannot be missing: 125 us
NOTICE = 12                                                    # half a cycle of the notice that a record is coming: 250 us
NOTICES = 30                                                   # cycles of notice before each record
LOAD = 0xFE020000
KEY, WRITE, ENTER = 0x0000, 0x0001, 0xFFFF
MAX_RECORD = 0x1000
OPENING = 256                                                  # bytes: from the entry to where the check ends
KIND = "zve1-rescue 1"


def record(kind: int, value: int, data: bytes = b"") -> bytes:
    body = struct.pack("<IHI", 10 + len(data), kind, value) + data
    assert len(body) <= MAX_RECORD
    return body + struct.pack("<I", zlib.crc32(body))


def group(program: bytes, key: int, chunk: int = 2048) -> list[bytes]:
    """The whole program. The chip ends a run when the kind of record that began it comes again, and takes for "write" any kind that is neither the key nor the
    entry. So each piece has a different kind and the run is sent round and round: wherever it starts to listen, the chip only jumps after hearing the whole round.
    The key goes first because the ZV-E10 asks for it so, and the α7 IV takes it in any order.
    The opening goes twice, at the beginning and at the end: it is what checks the rest, and one noise cannot cover both."""
    parts = [(0, program[:OPENING]), *((i, program[i:i + chunk]) for i in range(OPENING, len(program), chunk)), (0, program[:OPENING])]
    return [record(KEY, key), *(record(WRITE + k, LOAD + i, p) for k, (i, p) in enumerate(parts)), record(ENTER, LOAD)]


def idle(steps: int, notice_next: bool = True) -> list[int]:
    """The tone. Before a notice it ends high: the notice begins low, and 125 + 250 us in a row would go past the silence that the chip allows."""
    return ([1] * IDLE + [0] * IDLE) * max(1, round(steps / (2 * IDLE))) + [1] * IDLE * notice_next


def steps_of(rec: bytes) -> list[int]:
    out = ([0] * NOTICE + [1] * NOTICE) * NOTICES
    for b in rec:                                              # start, 8 bits from the lowest, odd parity, stop
        bits = [b >> k & 1 for k in range(8)]
        out += [0, *bits, 1 ^ sum(bits) & 1, 1]
    return out


def tape(recs: list[bytes], before: float = 1.0, between: float = .0144) -> list[int]:
    out = idle(int(before * STEP))
    for i, r in enumerate(recs, 1):
        out += steps_of(r) + idle(int(between * STEP), i < len(recs))
    return out


def question(seconds: float = 1.0) -> list[int]:
    """Notices without end: a chip that listens takes them for data with bad parity and answers with 13 short flashes. It loads nothing."""
    return ([0] * NOTICE + [1] * NOTICE) * round(seconds * STEP / (2 * NOTICE))


def save(path, steps: list[int], **label) -> None:
    steps = steps + [1] * (-len(steps) % 8)
    data = bytes(sum(b << 7 - k for k, b in enumerate(steps[i:i + 8])) for i in range(0, len(steps), 8))
    label = {"tape": KIND, "steps_per_second": STEP, "seconds": round(len(steps) / STEP, 3), "crc32": f"{zlib.crc32(data):08x}", **label}
    with open(path, "wb") as f:
        f.write(json.dumps(label, ensure_ascii=False).encode() + b"\n" + data)


def load(path) -> tuple[dict, bytes]:
    with open(path, "rb") as f:
        label, data = json.loads(f.readline()), f.read()
    if label.get("tape") != KIND or label["crc32"] != f"{zlib.crc32(data):08x}":
        raise SystemExit(f"{path}: this tape is not whole, or is not of this program")
    return label, data


def unpack(data: bytes) -> list[int]:
    return [b >> 7 - k & 1 for b in data for k in range(8)]


def changes(steps: list[int]) -> list[tuple[float, int]]:
    """(second, level) at each change of the line: what whoever measures it would see."""
    out, v = [(0.0, 1)], 1
    for i, b in enumerate(steps):
        if b != v:
            out.append((i / STEP, b))
            v = b
    return out


class Wrong(Exception):
    """What the chip would answer with its light: (long flashes, short ones)."""
    def __init__(self, long: int, short: int, why: str):
        super().__init__(why)
        self.light = (long, short)


WINDOW = (225.4e-6, 293.6e-6)                                  # half a cycle that counts as notice


def records(c: list[tuple[float, int]], end: float, strict: bool = True):
    """Understands the signal by the published rules, taking the strictest of each. Gives (second, record) and stops at the first error.
    With strict=False it skips what it does not understand: to listen to a real cable, where the reading can miss changes."""
    T = 1 / STEP
    n, i = 0, 1
    while i + 1 < len(c):
        width = c[i + 1][0] - c[i][0]
        if n < 59 or c[i][1] or c[i][0] >= end:                # after 59 half cycles of notice, the fall that follows is already the first byte
            n, i = n + 1 if WINDOW[0] <= width <= WINDOW[1] else 0, i + 1
            continue
        try:
            t, rec, length = c[i][0], bytearray(), 14
            while len(rec) < length:
                bits = []
                for k in range(11):
                    x = t + (k + .5) * T
                    while i + 1 < len(c) and c[i + 1][0] <= x:
                        i += 1
                    bits.append(c[i][1])
                if bits[0]:
                    raise Wrong(1, 4, "a byte does not begin where it should")
                if sum(bits[1:10]) % 2 == 0:
                    raise Wrong(0, 13, "wrong parity")
                if not bits[10]:
                    raise Wrong(1, 4, "a byte does not end")
                rec.append(sum(b << k for k, b in enumerate(bits[1:9])))
                if len(rec) == 4:
                    length = struct.unpack("<I", rec)[0] + 4
                    if not 14 <= length <= MAX_RECORD + 4:
                        raise Wrong(1, 4, f"impossible length: {length - 4}")
                if len(rec) < length:                          # the next byte begins at the next fall
                    while i + 1 < len(c) and not (c[i + 1][1] == 0 and c[i + 1][0] > t + 9.5 * T):
                        i += 1
                    if i + 1 >= len(c) or c[i + 1][0] - t > 11 * T + WINDOW[1]:
                        raise Wrong(1, 4, "the record was cut short")
                    i += 1
                    t = c[i][0]
            if zlib.crc32(rec[:-4]) != struct.unpack("<I", rec[-4:])[0]:
                raise Wrong(1, 3, "the sum does not match")
            yield t, bytes(rec)
        except Wrong:
            if strict:
                raise
        n = 0
        i += 1


def receive(c: list[tuple[float, int]], end: float, key: int, put, silence: float = WINDOW[1], key_first: bool = False) -> int:
    """Plays the chip: keeps in memory what arrives and returns where it would jump. An error is raised as Wrong, with its code of light.
    key_first: like the ZV-E10, which takes nothing before the key."""
    opened = None
    with_key, entry, seen, last = False, None, 0, 0.0
    for t, rec in records(c, end):
        if opened is not None:
            quiet = max((b[0] - a[0] for a, b in zip(c, c[1:]) if last < a[0] and b[0] < t), default=0)
            if quiet > silence:
                raise Wrong(2, 1, "the line stayed still in the middle of the run")
        last = t
        length, kind, value = struct.unpack_from("<IHI", rec)
        if opened is not None and kind == opened and seen:
            if kind == KEY:
                with_key = with_key and value == key
            if entry is None:
                raise Wrong(0, 1, "there is nowhere to jump to")
            if not with_key:
                raise Wrong(1, 2, "the key is not this camera's")
            return entry
        if opened is None:
            opened = kind
            if key_first and kind != KEY:
                raise Wrong(1, 2, "the first thing was not the key")
        seen += 1
        if kind == KEY:
            if value != key:
                raise Wrong(1, 2, "the key is not this camera's")
            with_key = True
        elif kind == ENTER:
            entry = value
        else:
            put(value, rec[10:-4])
    raise Wrong(2, 1, "the signal ended and records were missing")
