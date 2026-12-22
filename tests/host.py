# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared by the PC tests: compile the camera's own C files for this PC, and the simulated camera memory.

The reference state comes from ArcaneLantern's design files, read here again and on their own: not from the tables
that tools/gen_4224.py writes, which are what is under test."""
from __future__ import annotations

import ctypes as C
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESIGNS = ROOT / "upstream/arcanelantern/designs"
DESIGNS_30 = ROOT / "upstream/maximapple_og30p/designs"
OUT = ROOT / "build/tests"
DESIGNS_60 = ROOT / "upstream/maximapple_og60p/designs"
RAM_ONLY = {"c300": "c300"}
INSTALLED = ()                          # the versions with an installer. c300 has the tables of f3r300 (the author's notes, stages 3 and 4)
EVERY = (*INSTALLED, *RAM_ONLY)
BASE = {"c300": "c300"}                              # whose helpers a version uses for what it has none of its own
P30 = tuple(BASE)                                              # those with the sensor's design for 29.97p
FORMATS = ("f3r300", "c300")                                   # and those with XAVC S-I and S&Q in every file
CP, AV, LM = 0, 2, 3
SIZES = {CP: 0x2C00000, AV: 0x1000000, LM: 0x800000}
CAVE, CAVE_LEN = 0xC0FF40, 176                               # the hot pixel code, which a put back leaves in place
CAVES = {CAVE: CAVE_LEN, 0xC0FD80: 96}                        # and, in c300, the code that gives the 4K size and the screen by the sensor's mode
JUMPS = (0x8C1BB8, 0x1F5C60, 0x4C7B20)                        # the words that make the coprocessor go to them
OK, IN_MOVIE, FOREIGN, IO, LOST, BUSY, HALF, NOTE = 0, -2, -8, -9, -10, -14, -15, -16


def build_dll(name: str, sources: list[str], rate: str, extra: list[str] = ()) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{name}_{rate}.dll"
    subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1", "-Wall", "-Wextra",
                    "-Werror", "-shared", *extra, "-I", str(ROOT / "build" / rate), "-I", str(ROOT / "src"),
                    *[str(ROOT / s) for s in sources], "-o", str(out)], check=True)
    return out


class Io(C.Structure):
    RD = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_uint8, C.c_uint32, C.c_void_p, C.c_uint32)
    MV = C.CFUNCTYPE(C.c_int, C.c_void_p)
    _fields_ = [("ctx", C.c_void_p), ("read", RD), ("write", RD), ("in_movie", MV), ("begin", MV)]


class Report(C.Structure):
    _fields_ = [("rc", C.c_int), ("cause", C.c_int), ("fail_step", C.c_int), ("fail_addr", C.c_uint32), ("written", C.c_uint32),
                ("restored", C.c_uint32), ("lost", C.c_uint32), ("raw_pending", C.c_int)]


class Planes(C.Structure):
    _fields_ = [(n, C.c_uint32) for n in ("live_stock", "live_big", "live_other", "idle_stock", "idle_big")] + [("raw_live", C.c_int)]


def design(name: str) -> dict:
    p = next(q for q in (d / f"{name}.json" for d in (DESIGNS, DESIGNS_30, DESIGNS_60)) if q.is_file())
    return json.loads(p.read_text(encoding="utf8"))


def thumb_branch(at: int, to: int, link: bool) -> bytes:
    off = to - at - 4
    s, i1, i2 = off >> 24 & 1, off >> 23 & 1, off >> 22 & 1
    return struct.pack("<HH", 0xF000 | s << 10 | off >> 12 & 0x3FF, (0xD000 if link else 0x9000) | (1 ^ i1 ^ s) << 13 | (1 ^ i2 ^ s) << 11 | off >> 1 & 0x7FF)


def hot_pixels() -> list[tuple[int, int, bytes, bytes]]:
    """OpenGate Studio's copy of the hot pixel fix, moved to its author's address."""
    d = json.loads((ROOT / "upstream/studio_repo/designs/ddxbase_zv_202.json").read_text(encoding="utf8"))
    b = bytearray(b"".join(bytes.fromhex(s["new"]) for s in d["step1_cave"]["sites"]))
    for k, to, link in ((0x70, 0x8C1D1E, 1), (0x9E, 0x8C10B0, 1), (0xA4, 0x8C1BBE, 0), (0xA8, 0x8C10B0, 1), (0xAC, 0x8C1BBE, 0)):
        assert b[k:k + 4] == thumb_branch(0xC44500 + k, to, link), hex(k)
        b[k:k + 4] = thumb_branch(CAVE + k, to, link)
    assert len(b) == CAVE_LEN
    return [(CP, CAVE, bytes(CAVE_LEN), bytes(b)), (CP, 0x8C1BB8, bytes.fromhex("2b46fff7"), thumb_branch(0x8C1BB8, CAVE, 0))]


WITH_HALF = ("u3r300", "s72r300", "f3r300", "c300")                            # the versions whose program gives the half press by itself
SQ_72 = bytes.fromhex("39010000780c000001392200" * 2)          # 313 clocks and 34/57, 3192 lines: 71.93 frames a second


def record_72(r: dict) -> dict:
    """The stored record of 0x820 or 0x2820 at 71.93, by hand: that of 0x8c0 at 23.98p, whose line is the same, with 3192 lines (780c), a
    quarter of them (1e03) in six places, and the frame, 3192/4788 of its 5,338,667 clocks (c84e3600) and in thousands (e70d)."""
    b = bytearray.fromhex(design("ogh2816_zv_30_v1")["stored_records"]["0x8c0"]["design"])
    b[0x24:0x28] = bytes.fromhex(r["stock"])[0x24:0x28]
    b[0x28:0x40] = SQ_72
    for o in (0xC6, 0xC8, 0xEC, 0x132, 0x134, 0x158):
        b[o:o + 2] = bytes.fromhex("1e03")
    for o in (0xD0, 0x13C):
        b[o:o + 4] = bytes.fromhex("c84e3600")
    for o in (0xF0, 0x15C):
        b[o:o + 2] = bytes.fromhex("e70d")
    return {"stock": r["stock"], "design": b.hex()}


MODES_AT = {10: 0x820, 11: 0x2820, 12: 0x8C0, 13: 0x28C0}      # where the camera's own list has them (read on 21-Dec-2026)


def records(rate: str) -> dict[int, dict]:
    """{place in the camera's list: {"stock", "design"}} of the stored records that this version changes."""
    if rate in P30:
        d = design("ogh2816_zv_30_v1")["stored_records"]
        return {i: record_72(d[hex(m)]) if rate == "s72r300" and m & 0xFFF == 0x820 else d[hex(m)] for i, m in MODES_AT.items()}
    d = design("ogh2816_zv_v1")
    return {d["mode_index"]: d["stored_record"]}


def by_mode() -> list[tuple[int, int, bytes, bytes]]:
    """c300: the code that answers by the sensor's mode, and its two jumps. What the code does is looked at by running it (test_by_mode.py)."""
    code = bytes.fromhex(json.loads((ROOT / "src/og_by_mode.json").read_text(encoding="utf8"))["bytes"])
    assert len(code) == CAVES[0xC0FD80]
    return [(CP, 0xC0FD80, bytes(96), code), (CP, 0x4C7B20, bytes.fromhex("46f2c440"), thumb_branch(0x4C7B20, 0xC0FD80, 0)),
            (CP, 0x1F5C60, bytes.fromhex("08a050f8"), thumb_branch(0x1F5C60, 0xC0FD80 + 0x30, 0))]


def reference(rate: str) -> list[tuple[int, int, bytes, bytes]]:
    """Every (domain, address, factory bytes, 4224 bytes) of the six steps, as ArcaneLantern wrote them, and of the hot pixel fix."""
    out = []
    p60 = rate == "p60normal"
    for n in ("dmmwb_zv_v1", *(("outsz2560_zv_v1",) if p60 else ("dmm7slot_zv_v5", "outsz4224_zv_v1")), "lcdfill_zv_v2"):
        out += [(CP, int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in design(n)["sites"]]
    if rate == "c300":                                         # the size and the screen's fit are not changed there: code answers for them
        out = [x for x in out if x[1] not in (0x0199655C, 0x1F5C88)] + by_mode()
    h = design("ogh2816_zv_30_v1" if rate in P30 else "ogh2816_zv_v1")
    out += [(CP, int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in h["patches"]]
    if rate == "s72r300":                                      # the two timing rows, 24 bytes each, that the design has at 29.97p
        rows = {0xDCCFD4, 0xDCCFEC}
        assert sum(a in rows and len(n) == 24 for _, a, _, n in out) == 2
        out = [(d, a, o, SQ_72 if a in rows else n) for d, a, o, n in out]
    for i, r in records(rate).items():
        out.append((CP, int(h["records_base"], 16) + 0x170 * i, bytes.fromhex(r["stock"]), bytes.fromhex(r["design"])))
    f = design({"r300": "ogfile4224r300_zv_v1", "normal": "ogfile4224_zv_v1", "p30r300": "ogfile4224r300_zv_v2", "p30normal": "ogfile4224_zv_v2",
                "p60normal": "ogfile2560_hs_s_zv_v2", "p60r300": "ogfile4224r300_zv_v2", "u3r300": "ogfile4224r300_zv_v2", "s72r300": "ogfile4224r300_zv_v2",
                "f3r300": "ogfile4224r300_zv_v2", "c300": "ogfile4224r300_zv_v2"}[rate])
    for p in f["patches"]:
        dom = {"av-cam.bin": AV, "libmpr.so": LM}[p["binary"]]
        at = p["va"] if dom == LM else p["file_off"]
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        if p60 and p["kind"] == "A0-unit":                     # the 4224 file's order of the same four memory blocks
            new = struct.pack("<4I", 0x477, 0x486, 0x474, 0x47A)
        out.append((dom, int(at, 16), old, new))
    return out + (two_cores_60() if p60 else two_cores_60_wide() if rate in ("p60r300", *WITH_HALF) else []) + (slow_and_quick() if rate in WITH_HALF else []) + (the_other_formats() if rate in FORMATS else []) + hot_pixels()


# 59.94p on a ZV-E1: descriptor, its profile's key, where the profile starts. From Y19's notes, written out here so that the test does
# not read them the way the generator does. The first seven are H.264, the other six HEVC.
ROWS_60 = [(3, 40, 0x3A52A0), (24, 102400, 0x3A67A0), (38, 102402, 0x3A75A0), (70, 102404, 0x3A95A0), (72, 102406, 0x3A97A0), (80, 102807, 0x3A9FA0),
           (82, 102809, 0x3AA1A0), (380, 101502, 0x3BCDA0), (407, 101800, 0x3BE8A0), (419, 101514, 0x3BF4A0),
           (453, 101820, 0x3C16A0), (530, 101516, 0x3C63A0), (548, 101804, 0x3C75A0)]


def two_cores_60():
    """3840x2560 at 59.94p with both cores, place by place as the A7C II's 59.94p file has it (and the FX30's at 50p).
    The pair at +0x40 is what tells Sony's own two-core entries of 59.94p (50, 121, 398, 411...) from the one-core ones, in the tables
    read from the owner's camera."""
    h, out, rows = bytes.fromhex, [], {n: (key, at) for n, key, at in ROWS_60}
    for x in design("ogfile2560_60p_zv_v1")["descriptors"]:
        if x["rate"] != "59.94p":
            continue
        n, key = x["descriptor"], x["profile_key"]
        d, avc = 0x38F8E0 + 0x88 * n, x["codec"] == 4
        prof = rows[n][1]
        assert rows[n][0] == key, (n, key)
        out += [(AV, d + 0x40, h("0000000001000000"), h("0200000006000000")), (AV, d + 0x78, h("000001000000000f7008"), h("020001000000000f000a")),
                (AV, prof + 0x06, h("7008"), h("000a")), (AV, prof + 0x38, h("70080000"), h("000a0000")), (AV, prof + 0x56, h("0000"), h("0005")),
                (AV, prof + (0x90 if avc else 0x8C), h("7008"), h("000a")), (AV, prof + (0xA7 if avc else 0x9E), h("34" if avc else "99"), h("3c" if avc else "b4"))]
    assert len(out) == 13 * 7
    return out


def two_cores_60_wide():
    """The same 13 entries at 4224x2816, written out by hand from what the 4224 file does to its own: width and height together (8010 000b),
    1.5 times the width at +0x4c (c018) and 1408 rows for the first core at +0x56 (8005)."""
    h, out = bytes.fromhex, []
    for n, _, prof in ROWS_60:
        d, avc = 0x38F8E0 + 0x88 * n, prof < 0x3B0000          # the H.264 profiles come before the HEVC ones
        mid = "01" if avc else "02"
        out += [(AV, d + 0x40, h("0000000001000000"), h("0200000006000000")), (AV, d + 0x78, h("000001000000000f7008"), h("0200010000008010000b")),
                (AV, prof + 0x04, h("000f7008"), h("8010000b")), (AV, prof + 0x34, h("000f000070080000"), h("80100000000b0000")),
                (AV, prof + 0x4C, h(f"801600000e00{mid}0101010000"), h(f"c01800000e00{mid}0101018005")),
                (AV, prof + (0x8E if avc else 0x8A), h("000f7008"), h("8010000b")), (AV, prof + (0xA7 if avc else 0x9E), h("34" if avc else "99"), h("3c" if avc else "b4"))]
    return out


# S&Q in a 23.98p file: the descriptors whose capture limit, at +0x0c, is 120. Found by their size, rate and limit in the tables read from
# the owner's camera, and written out here so that the test does not take them from the generator.
ROWS_SQ = [(53, 0x3A84A0), (56, 0x3A87A0), (125, 0x3ACCA0), (140, 0x3ADBA0), (389, 0x3BD6A0), (400, 0x3BE1A0), (460, 0x3C1DA0), (491, 0x3C3CA0),
           (516, 0x3C55A0), (525, 0x3C5EA0)]


def slow_and_quick():
    """Those ten at 4224x2816, by hand: 8010 000b for the size, c018 and 8005 at +0x4c, level 6 (3c, b4). Sony's own two cores stay."""
    h, out = bytes.fromhex, []
    for n, prof in ROWS_SQ:
        d, avc = 0x38F8E0 + 0x88 * n, prof < 0x3B0000
        out += [(AV, d + 0x7E, h("000f7008"), h("8010000b")), (AV, prof + 0x04, h("000f7008"), h("8010000b")),
                (AV, prof + 0x34, h("000f000070080000"), h("80100000000b0000")),
                (AV, prof + 0x4C, h("801600000e0001010101 3004" if avc else "801600000e0002010101 4004"), h("c01800000e0001010101 8005" if avc else "c01800000e0002010101 8005")),
                (AV, prof + (0x8E if avc else 0x8A), h("000f7008"), h("8010000b")), (AV, prof + (0xA7 if avc else 0x9E), h("33" if avc else "96"), h("3c" if avc else "b4"))]
    return out


# XAVC S-I 4K (movie: 108, 112, 114, 115 and 117; S&Q: 130, 134 and 136), and S&Q in files of 29.97p and 59.94p (H.264, then HEVC): descriptor,
# profile, level byte
ROWS_SI = ((108, 0x3ABBA0, "34"), (112, 0x3ABFA0, "33"), (114, 0x3AC1A0, "33"), (115, 0x3AC2A0, "33"), (117, 0x3AC4A0, "33"), (130, 0x3AD1A0, "34"),
           (134, 0x3AD5A0, "33"), (136, 0x3AD7A0, "33"))
ROWS_SQ_MORE = ((50, 0x3A81A0, "34"), (51, 0x3A82A0, "33"), (54, 0x3A85A0, "33"), (121, 0x3AC8A0, "34"), (123, 0x3ACAA0, "33"), (398, 0x3BDFA0, "99"),
                (411, 0x3BECA0, "99"), (426, 0x3BFBA0, "99"), (451, 0x3C14A0, "99"), (536, 0x3C69A0, "99"), (552, 0x3C79A0, "99"))


def the_other_formats():
    """Those nineteen at 4224x2816, by hand like the ten above, and the row of XAVC S-I 4K in the recorder's library."""
    h = bytes.fromhex
    out = [(LM, 0x2B2DD4, h("000f7008"), h("8010000b"))]
    for n, prof, level in ROWS_SI + ROWS_SQ_MORE:
        d, avc, si = 0x38F8E0 + 0x88 * n, n < 380, 100 < n < 120 or n in (130, 134, 136)
        out += [(AV, d + 0x7E, h("000f7008"), h("8010000b")), (AV, prof + 0x04, h("000f7008"), h("8010000b")),
                (AV, prof + 0x34, h("000f000070080000"), h("80100000000b0000")),
                (AV, prof + 0x4C, *((h("801600000e00010101003004"), h("c01800000e00010101008005")) if si else (h("801600000e00010101013004"), h("c01800000e00010101018005")) if avc
                                    else (h("801600000e00020101014004"), h("c01800000e00020101018005")))),
                (AV, prof + (0x8E if avc else 0x8A), h("000f7008"), h("8010000b")), (AV, prof + (0xA7 if avc else 0x9E), h(level), h("3c" if avc else "b4"))]
    return out


def c_bytes(text: str) -> bytes:
    return bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{2})\b", text))


def table_rows(rate: str) -> tuple[list, list, bytes]:
    """The generated guards and sites, only to know where to put the bytes the program looks at but never changes."""
    t = (ROOT / "build" / rate / "og_sites.h").read_text(encoding="utf8")
    pool = c_bytes(re.search(r"OG_POOL\[\d+\] = \{(.*?)\};", t, re.S).group(1))
    num = lambda s: [int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\b\d+\b", s.replace("u", ""))]
    block = lambda n: re.search(n + r"\[[^\]]*\] = \{(.*?)\n\};", t, re.S).group(1)
    dom = {"DOM_CP": "0", "DOM_AVCAM": "2", "DOM_LIBMPR": "3"}

    def rows(n):
        b = block(n)
        for k, v in dom.items():
            b = b.replace(k, v)
        b = re.sub(r"STEP_(\w+)", lambda m: str(["RAW", "PLANES", "SENSOR", "SIZE", "FILE", "SCREEN", "CAVE", "PIXELS"].index(m.group(1))), b)
        return [num(r) for r in re.findall(r"\{([^{}]*)\}", b)]
    return rows("OG_GUARDS"), rows("OG_SITES"), pool


# where the simulated memory manager and record chain live
CTRL, OBJ, IDS, WS = 0x1A00000, 0x1A10000, 0x1A20000, 0x1B00000
UNITS, N_OBJ, OBJ_SIZE = WS + 0x107E0, 0x580, 0x50
PARENT_USED, PARENT_FREE, PARENT_FILM = UNITS + 5 * OBJ_SIZE, UNITS + 6 * OBJ_SIZE, UNITS + 7 * OBJ_SIZE     # FILM: in use while filming
PLANE, PLANE_BIG = 13271040, 14942208


def image(rate: str) -> tuple[dict[int, bytearray], dict[int, bytearray]]:
    """(factory memory, 4224 memory)"""
    m = {d: bytearray(n) for d, n in SIZES.items()}
    put = lambda a, *w: m[CP].__setitem__(slice(a, a + 4 * len(w)), struct.pack(f"<{len(w)}I", *w))
    for r in dict.fromkeys((BASE.get(rate, rate), rate)):   # and what the version it is tried over looks at: it may run first
        guards, _, pool = table_rows(r)
        for dom, ln, off, addr in guards:
            m[dom][addr:addr + ln] = pool[off:off + ln]
        for dom, a, old, _ in reference(r):
            m[dom][a:a + len(old)] = old
    t = (ROOT / "build" / rate / "og_dmmwb.h").read_text(encoding="utf8")
    for a, body in re.findall(r"\{ (0x[0-9a-f]+)u, (?:12u|0xffu), \{([^}]*)\} \}", t):
        m[CP][int(a, 16):int(a, 16) + 20] = c_bytes(body)
    h = design("ogh2816_zv_v1")
    put(0x017F1F64, CTRL)
    put(CTRL + 0x684, OBJ)
    put(OBJ, 0, 30, IDS, 0, int(h["records_base"], 16), 0)
    put(IDS, *[MODES_AT[i] if i in MODES_AT and (rate in P30 or i == h["mode_index"]) else 0x900 + i for i in range(30)])
    put(0x019CF000 + 0x8F0, WS)
    put(0x019CF000 + 0x444, UNITS)
    m[CP][PARENT_USED + 2] = 1
    for i in range(7):                                        # seven planes of the division for filming, two left over from an older one
        o = UNITS + (20 + i) * OBJ_SIZE
        put(o + 0x14, PLANE)
        put(o + 0x20, PARENT_FILM, 0x3F1)
    for i in range(2):
        o = UNITS + (40 + i) * OBJ_SIZE
        put(o + 0x14, PLANE)
        put(o + 0x20, PARENT_FREE, 0x3F1)
    raw = UNITS + 60 * OBJ_SIZE
    put(raw + 0x14, 10325504)
    put(raw + 0x20, PARENT_FREE, 0x57F)
    new = {}
    for dom, a, old, _ in reference(rate):
        m[dom][a:a + len(old)] = old
    for d in m:
        new[d] = bytearray(m[d])
    for dom, a, _, nw in reference(rate):
        new[dom][a:a + len(nw)] = nw
    return m, new


RAW_OBJ_PARENT = UNITS + 60 * OBJ_SIZE + 0x20


def shared(dom: int, a: int) -> bool:
    """Is it one of the places that every rate shares: the encoder and MP4 side, and the focus frames of the rear screen? c300 sets them aside."""
    return dom != CP or a in (0xE9B420, 0xE9B424, 0xE9B498, 0xE9B49C)


def in_cave(a: int) -> bool:
    return any(k <= a < k + n for k, n in CAVES.items())


def caves(mem) -> bytes:
    return b"".join(bytes(mem[CP][k:k + n]) for k, n in CAVES.items())


def cave_ok(mem, stock, new) -> bool:
    """The code that is ours: every piece factory or ours, and all of it ours if the coprocessor goes to any of it."""
    at = lambda m, a, n: bytes(m[CP][a:a + n])
    pieces = [(k, min(32, c + n - k)) for c, n in CAVES.items() for k in range(c, c + n, 32)]
    ours = [at(mem, k, n) == at(new, k, n) for k, n in pieces]
    return (all(o or at(mem, k, n) == at(stock, k, n) for o, (k, n) in zip(ours, pieces))
            and (all(ours) or all(at(mem, j, 4) == at(stock, j, 4) for j in JUMPS)))


class Memory:
    """The camera's memory, with faults on demand. Undoes its own changes between cases."""

    def __init__(self, rate: str):
        self.stock, self.new = image(rate)
        self.mem = {d: bytearray(b) for d, b in self.stock.items()}
        self.ref = [(d, a, len(o)) for d, a, o, _ in reference(rate)]
        self.log: list = []
        self.reset()
        self.io = Io(None, Io.RD(self._read), Io.RD(self._write), Io.MV(self._movie))

    def reset(self):
        for dom, a, old in reversed(self.log):
            self.mem[dom][a:a + len(old)] = old
        self.log = []
        self.reads = self.writes = self.asks = self.after_movie = 0
        self.fault = self.fault_at = self.read_fault_at = self.movie_at = None
        self.bad_addr = None

    def arm(self):
        self.reads = self.writes = self.asks = self.after_movie = 0

    def poke(self, dom, a, data: bytes):
        self.log.append((dom, a, bytes(self.mem[dom][a:a + len(data)])))
        self.mem[dom][a:a + len(data)] = data

    def _read(self, _c, dom, a, out, n):
        self.reads += 1
        if self.read_fault_at == self.reads:
            return IO
        C.memmove(out, (C.c_char * n).from_buffer(self.mem[dom], a), n)
        return OK

    def _write(self, _c, dom, a, data, n):
        self.writes += 1
        self.after_movie += self.movie_at is not None and self.asks >= self.movie_at
        b = C.string_at(data, n)
        if self.fault_at == self.writes:
            self.bad_addr = a
        if self.bad_addr == a and (self.fault == "stuck" or self.fault_at == self.writes):
            if self.fault == "half":
                self.poke(dom, a, b[:max(1, n // 2)])
            return OK if self.fault == "lie" else IO
        self.poke(dom, a, b)
        return OK

    def _movie(self, _c):
        self.asks += 1
        return int(self.movie_at is not None and self.asks >= self.movie_at)

    def spans(self):
        return self.ref + [(d, a, len(o)) for d, a, o in self.log]

    def equals(self, want: dict, skip=()) -> bool:
        """want = stock: the hot pixel code may have stayed."""
        return cave_ok(self.mem, self.stock, self.new) and all(self.mem[d][a:a + n] == want[d][a:a + n] for d, a, n in self.spans()
                                         if a not in skip and not (want is self.stock and d == CP and in_cave(a)))

    def snapshot(self):
        return {(d, a): bytes(self.mem[d][a:a + n]) for d, a, n in self.spans()}

    def same_as(self, snap) -> bool:
        """As before, except that pieces of the hot pixel code may have stayed."""
        return cave_ok(self.mem, self.stock, self.new) and all(
            self.mem[d][a:a + len(b)] == b for (d, a), b in snap.items() if not (d == CP and in_cave(a)))
