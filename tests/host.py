# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared by the PC tests: compile the camera's own C files for this PC, and the simulated camera memory.

The reference state comes from ArcaneLantern's design files, read here again and on their own: not from the tables
that tools/gen_4224.py writes, which are what is under test."""
from __future__ import annotations

import ctypes as C
import functools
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
RAM_ONLY = {"t300": "t300"}                                     # the one program that there is here. It runs from the camera's RAM only
EVERY, BASE = tuple(RAM_ONLY), RAM_ONLY
ALL = ("t300",)                                                 # the tables of the next three put together (tools/gen_all.py). Its open gate is that of NTSC as the button leaves it; all_of() has its other states
P30 = ("c300",)                                                 # 4224x2816 at 24, 30 and 60p and in S&Q at 60
P100 = ("p100n",)                                               # 3840x2560 at 100p and in S&Q at 100, on a camera set to PAL
N96 = ("p96",)                                                  # and at 95.904 in S&Q at 120, on a camera set to NTSC
BESIDE = {"t300": ("c300",)}                                    # its simulated memory also knows what c300's tables look at
ASIDE = ("c300", *ALL)                                          # those that go by the sensor's mode at every step
PRESSES = ALL                                                   # and gives the half press by itself
CP, AV, LM = 0, 2, 3
SIZES = {CP: 0x2C00000, AV: 0x1000000, LM: 0x800000}
CAVE, CAVE_LEN = 0xC0FF40, 176                               # the hot pixel code, which a put back leaves in place
CAVE_100 = 0xC0FE00                                            # and the one of 100p, so that no version finds another's code in its place
CAVES = {CAVE: CAVE_LEN, CAVE_100: CAVE_LEN, 0xC0FD80: 96}                        # and, in c300, the code that gives the 4K size and the screen by the sensor's mode
CAVE_WHICH = 0xC0FED0                                          # t300: between those two, the code that picks one of them
CAVES[CAVE_WHICH] = 24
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


def hot_pixels(at_100: bool = False) -> list[tuple[int, int, bytes, bytes]]:
    """OpenGate Studio's copy of the hot pixel fix, moved to its author's address. `at_100`: with the four instructions of 100p, written here by hand."""
    d = json.loads((ROOT / "upstream/studio_repo/designs/ddxbase_zv_202.json").read_text(encoding="utf8"))
    b, cave = bytearray(b"".join(bytes.fromhex(s["new"]) for s in d["step1_cave"]["sites"])), CAVE_100 if at_100 else CAVE
    for k, to, link in ((0x70, 0x8C1D1E, 1), (0x9E, 0x8C10B0, 1), (0xA4, 0x8C1BBE, 0), (0xA8, 0x8C10B0, 1), (0xAC, 0x8C1BBE, 0)):
        assert b[k:k + 4] == thumb_branch(0xC44500 + k, to, link), hex(k)
        b[k:k + 4] = thumb_branch(cave + k, to, link)
    if at_100:
        for k, was, now in ((0x06, "2cf4005c", "2cf0020c"),      # bic ip, ip, #0x2000 -> #2: 0x7e2 counts as 0x7e0
                            (0x0A, "bcf50c6f", "bcf5fc6f"),      # cmp ip, #0x8c0 -> #0x7e0
                            (0x10, "bcf5026f", "bcf5fc6f"),      # cmp ip, #0x820 -> #0x7e0
                            (0x8A, "00eb5100", "aff30080")):     # add r0, r0, r1, lsr #1 -> nop.w: no rows are added
            assert b[k:k + 4] == bytes.fromhex(was), hex(k)
            b[k:k + 4] = bytes.fromhex(now)
    assert len(b) == CAVE_LEN
    return [(CP, cave, bytes(CAVE_LEN), bytes(b)), (CP, 0x8C1BB8, bytes.fromhex("2b46fff7"), thumb_branch(0x8C1BB8, cave, 0))]


MODES_AT = {10: 0x820, 11: 0x2820, 12: 0x8C0, 13: 0x28C0, 14: 0x7E0, 15: 0x7E2}      # where the camera's own list has them (read on 21-Dec-2026)


def hundred(ntsc: bool) -> dict:
    """The sensor side of 3840x2560 at 100p, or at 95.904 on a camera set to NTSC."""
    return json.loads((ROOT / f"designs/{'ogh2560_96_ntsc_v1' if ntsc else 'ogh2560_100_pal_v3'}.json").read_text(encoding="utf8"))


def records(rate: str) -> dict[int, dict]:
    """{place in the camera's list: {"stock", "design"}} of the stored records that this version changes."""
    if rate in ALL:                                           # it also knows those of 100 and 120, which in NTSC wait for S&Q
        return {i: r if i < 14 else r | {"design": r["stock"]} for i, r in records("p96").items()}
    if rate in (*P100, *N96):
        d = hundred(rate in N96)
        two = {14: d["stored_records"]["0x7e0"], 15: d["stored_records"]["0x7e2"]}
        two = {i: r | {"design": r["design"][:12] + "1b20" + r["design"][16:]} for i, r in two.items()}      # and what part of the rows a 16:9 picture has, as in the 4224 design: 27/32
        if rate in N96:                                        # it has 24, 30 and 60p as well: the four before those two in the camera's list
            two = {i: design("ogh2816_zv_30_v1")["stored_records"][hex(m)] for i, m in MODES_AT.items() if i < 14} | two
        return two
    if rate in P30:
        d = design("ogh2816_zv_30_v1")["stored_records"]
        return {i: d[hex(m)] for i, m in MODES_AT.items() if i < 14}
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
    if rate in ALL:
        return all_of(False, 0, 1)
    if rate in (*P100, *N96):
        h = bytes.fromhex
        for n in ("dmmwb_zv_v1", "outsz2560_zv_v1", "lcdfill_zv_v2"):
            out += [(CP, int(s["ram_address"], 16), h(s["old"]), h(s["new"])) for s in design(n)["sites"]]
        d = hundred(rate in N96)
        out += [(CP, int(p["addr"], 16), h(p["old"]), h(p["new"])) for p in d["patches"]]
        out += [(CP, int(p["addr"], 16), h(p["old"]), h(p["new"])) for p in d["matrix"]]
        out += [(CP, 0x25D9FA4 + 0x170 * i, h(r["stock"]), h(r["design"])) for i, r in records(rate).items()]
        if rate in N96:                                        # the clock of the camera, in its two tables, and the most that the encoder's driver takes
            out += [(CP, 0xCF22E8, bytes(4), h("03000000")), (CP, 0xCF2358, bytes(4), h("03000000")), (AV, 0x219260, h("696aa752"), h("09caa852"))]
            # its group and its flag, those of 23.98p, and where two frames end inside two pulses, 1875 and 3750 of 1/180000 s
            out += [(CP, 0xCF2270, bytes(4), h("02000000")), (CP, 0xD00534, bytes(4), h("01000000")), (CP, 0xD00394, h("dc05b80b"), h("5307a60e"))]
            # and the length of its frames, taken from the class of the rate: where the coprocessor asks for class 4 it asks for 5, and gives it kind 2, 47.952, and not 3
            out += [(CP, x, bytes([4, r]), bytes([5, r])) for x, r in ((0xB09754, 0x28), (0xB09876, 0x29), (0xB098CC, 0x29), (0xB099C4, 0x29), (0xB099D4, 0x2D), (0xB09A30, 0x29))]
            out += [(CP, x, bytes([3, r]), bytes([2, r])) for x, r in ((0xB09758, 0x21), (0xB0987A, 0x20), (0xB098D0, 0x20), (0xB099C8, 0x23), (0xB099D8, 0x20), (0xB09A34, 0x21))]
            # and 24, 30 and 60p with open gate, the sensor's places and the rest of the file's
            out += [(CP, int(p["addr"], 16), h(p["old"]), h(p["new"])) for p in design("ogh2816_zv_30_v1")["patches"]] + two_cores_60()
            out += [(AV, int(p["file_off"], 16), h(p["old"]), h(p["new"])) for p in design("ogfile2560_hs_s_zv_v2")["patches"] if p["binary"] == "av-cam.bin" and p["kind"] not in ("A3-clip", "A0-unit")]
        return out + two_cores_100(rate not in N96) + (slow_96() if rate in N96 else slow_100()) + hot_pixels(True)
    for n in ("dmmwb_zv_v1", "dmm7slot_zv_v5", "outsz4224_zv_v1", "lcdfill_zv_v2"):
        out += [(CP, int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in design(n)["sites"]]
    # the size and the screen's fit are not changed as data: code answers for them
    out = [x for x in out if x[1] not in (0x0199655C, 0x1F5C88)] + by_mode()
    h = design("ogh2816_zv_30_v1")
    out += [(CP, int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in h["patches"]]
    for i, r in records(rate).items():
        out.append((CP, int(h["records_base"], 16) + 0x170 * i, bytes.fromhex(r["stock"]), bytes.fromhex(r["design"])))
    f = design("ogfile4224r300_zv_v2")
    for p in f["patches"]:
        dom = {"av-cam.bin": AV, "libmpr.so": LM}[p["binary"]]
        at = p["va"] if dom == LM else p["file_off"]
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        out.append((dom, int(at, 16), old, new))
    return out + two_cores_60_wide() + slow_and_quick() + the_other_formats() + hot_pixels()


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


# 4K at 100p: descriptor and where its profile starts, found by their size and rate in the tables read from the owner's camera and written out here
ROWS_100 = [(45, 0x3A7CA0), (47, 0x3A7EA0), (49, 0x3A80A0), (143, 0x3ADEA0), (145, 0x3AE0A0), (147, 0x3AE2A0), (386, 0x3BD3A0), (391, 0x3BD8A0), (402, 0x3BE3A0),
            (422, 0x3BF7A0), (424, 0x3BF9A0), (429, 0x3BFEA0), (431, 0x3C00A0), (437, 0x3C06A0), (439, 0x3C08A0), (533, 0x3C66A0), (535, 0x3C68A0), (555, 0x3C7CA0)]


ROWS_100_N = {n for n, _ in ROWS_100}


def two_cores_100(own=True):
    """Those eighteen at 3840x2560: 000a for the height, 0005 for the rows of the first core, and level 6 (b4) in HEVC; and what every rate
    shares: the list of sizes, the order of the memory blocks and the recorder's library."""
    h, out = bytes.fromhex, []
    f = design("ogfile2560_hs_s_zv_v2")
    for p in f["patches"]:
        if p["binary"] == "libmpr.so" or p["kind"] in ("A3-clip", "A0-unit"):
            new = struct.pack("<4I", 0x477, 0x486, 0x474, 0x47A) if p["kind"] == "A0-unit" else h(p["new"])
            out.append((LM, int(p["va"], 16), h(p["old"]), new) if p["binary"] == "libmpr.so" else (AV, int(p["file_off"], 16), h(p["old"]), new))
    assert len(out) == 8, sorted({p["kind"] for p in f["patches"]})
    for n, prof in ROWS_100 if own else ():
        avc = n < 380
        out += [(AV, 0x38F8E0 + 0x88 * n + 0x80, h("7008"), h("000a")), (AV, prof + 0x06, h("7008"), h("000a")), (AV, prof + 0x38, h("7008"), h("000a")),
                (AV, prof + 0x56, h("3004" if avc else "4004"), h("0005")), (AV, prof + (0x90 if avc else 0x8C), h("7008"), h("000a"))]
        if not avc:
            out.append((AV, prof + 0x9E, h("9c"), h("b4")))
    return out


# S&Q at 100 in a file of 25p or 50p (p100n): descriptor and level, read from the owner's camera and written out here. 131 and 135 are XAVC S-I
ROWS_SQ_100 = {27: "34", 52: "33", 55: "33", 122: "34", 124: "33", 131: "34", 135: "33", 388: "96", 399: "99", 406: "96", 412: "99", 427: "99", 452: "99",
               459: "96", 490: "96", 515: "96", 537: "99", 547: "96", 553: "99"}


# S&Q at 120 in every file (p96): descriptor and level. 130, 134 and 136 are XAVC S-I. 144 and 146, for a file of 119.88p, already say level 6
ROWS_SQ_120 = {50: "34", 51: "33", 53: "33", 54: "33", 56: "33", 121: "34", 123: "33", 125: "33", 130: "34", 134: "33", 136: "33", 140: "33", 144: "3c", 146: "3c",
               387: "96", 389: "96", 398: "99", 400: "96", 405: "96", 411: "99", 426: "99", 428: "9c", 430: "9c", 438: "9c", 451: "99", 458: "96", 460: "96", 489: "96",
               491: "96", 514: "96", 516: "96", 525: "96", 536: "99", 546: "96", 552: "99"}


def slow_96():
    return [x for x in slow_100(ROWS_SQ_120) if x[2] != x[3]]


def slow_100(rows=ROWS_SQ_100):
    """The same rule in those nineteen, and the row of XAVC S-I in the recorder's table of sizes, whose height is two bytes after its width."""
    h, out = bytes.fromhex, [(LM, 0x2B2DD6, bytes.fromhex("7008"), bytes.fromhex("000a"))]
    for n, level in rows.items():
        avc = n < 380
        prof = 0x100 * n + (0x3A4FA0 if avc else 0x3A51A0)
        out += [(AV, 0x38F8E0 + 0x88 * n + 0x80, h("7008"), h("000a")), (AV, prof + 0x06, h("7008"), h("000a")), (AV, prof + 0x38, h("7008"), h("000a")),
                (AV, prof + 0x56, h("3004" if avc else "4004"), h("0005")), (AV, prof + (0x90 if avc else 0x8C), h("7008"), h("000a")),
                (AV, prof + (0xA7 if avc else 0x9E), h(level), h("3c" if avc else "b4"))]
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


# PAL at 4224x2816 (t300): descriptor and level, from the tables read from the owner's camera (rate 50 or 25, codecs 4, 14 and 24, 10 bits at +0x48 and, in
# HEVC, 1 at +0x20). Movie at 50p: one core at factory, as at 59.94p. XAVC S-I at 50p and 25p. S&Q, whose capture limit is 100: ROWS_SQ_100, the same as at 2560
ROWS_50 = {28: "34", 37: "34", 39: "34", 71: "34", 73: "34", 81: "34", 83: "34", 381: "99", 409: "99", 420: "99", 454: "99", 531: "99", 549: "99"}
ROWS_SI_PAL = {109: "34", 113: "33", 116: "33"}
# Movie at 119.88p at 3840x2560, for a recording that starts while the camera goes from S&Q at 120 to movie. Its level is already 6 in H.264 (3c)
ROWS_120 = {25: "3c", 46: "3c", 48: "3c", 142: "3c", 385: "9c", 390: "9c", 401: "9c", 421: "9c", 423: "9c", 436: "9c", 532: "9c", 534: "9c", 554: "9c"}


def profile(n: int) -> int:
    return 0x100 * n + (0x3A4FA0 if n < 380 else 0x3A51A0)


def pal_at_4224():
    """By hand, with the rules of two_cores_60_wide() and the_other_formats()."""
    h, out = bytes.fromhex, []
    for n, level in ROWS_50.items():
        d, prof, avc = 0x38F8E0 + 0x88 * n, profile(n), n < 380
        mid = "01" if avc else "02"
        out += [(AV, d + 0x40, h("0000000001000000"), h("0200000006000000")), (AV, d + 0x78, h("000001000000000f7008"), h("0200010000008010000b")),
                (AV, prof + 0x04, h("000f7008"), h("8010000b")), (AV, prof + 0x34, h("000f000070080000"), h("80100000000b0000")),
                (AV, prof + 0x4C, h(f"801600000e00{mid}0101010000"), h(f"c01800000e00{mid}0101018005")),
                (AV, prof + (0x8E if avc else 0x8A), h("000f7008"), h("8010000b")), (AV, prof + (0xA7 if avc else 0x9E), h(level), h("3c" if avc else "b4"))]
    for n, level in (ROWS_SI_PAL | ROWS_SQ_100).items():
        d, prof, avc, si = 0x38F8E0 + 0x88 * n, profile(n), n < 380, 100 < n < 120 or n in (131, 135)
        out += [(AV, d + 0x7E, h("000f7008"), h("8010000b")), (AV, prof + 0x04, h("000f7008"), h("8010000b")),
                (AV, prof + 0x34, h("000f000070080000"), h("80100000000b0000")),
                (AV, prof + 0x4C, *((h("801600000e00010101003004"), h("c01800000e00010101008005")) if si else (h("801600000e00010101013004"), h("c01800000e00010101018005")) if avc
                                    else (h("801600000e00020101014004"), h("c01800000e00020101018005")))),
                (AV, prof + (0x8E if avc else 0x8A), h("000f7008"), h("8010000b")), (AV, prof + (0xA7 if avc else 0x9E), h(level), h("3c" if avc else "b4"))]
    return out


def which_fix() -> list[tuple[int, int, bytes, bytes]]:
    """t300: the code that picks one of the two hot pixel fixes, and the word that goes to it. What it does is looked at by running it (test_tables.py)."""
    code = bytes.fromhex(json.loads((ROOT / "src/og_which_fix.json").read_text(encoding="utf8"))["bytes"])
    assert len(code) == CAVES[CAVE_WHICH]
    return [(CP, CAVE_WHICH, bytes(24), code), (CP, 0x8C1BB8, bytes.fromhex("2b46fff7"), thumb_branch(0x8C1BB8, CAVE_WHICH, 0))]


@functools.lru_cache(None)
def all_groups():
    """What t300 changes, taken from the reference of the versions it puts together: {(domain, address): (factory byte, byte)} of what is always on, of the
    fast set, of what of it is only for NTSC, and of the encoder side at each of its two sizes."""
    h = bytes.fromhex

    def split(rows):
        out = {}
        for dom, a, o, n in rows:
            for i in range(len(o)):
                if o[i] != n[i]:
                    assert out.get((dom, a + i), (o[i], n[i])) == (o[i], n[i]), hex(a + i)
                    out[dom, a + i] = (o[i], n[i])
        return out
    rec = lambda a: 0x25D9FA4 <= a < 0x25D9FA4 + 0x170 * 39
    file = lambda x: x[0] != CP or shared(x[0], x[1])
    c, n, p = ([x for x in reference(r) if not (x[0] == CP and rec(x[1]))] for r in ("c300", "p96", "p100n"))
    base = split([x for x in c if not file(x) and x[1] != 0x8C1BB8] + [hot_pixels(True)[0]] + which_fix())
    clocks = {0xCF22E8, 0xCF2358, 0xCF2270, 0xD00534, 0xD00394, *range(0xB09000, 0xB0A000)}
    ntsc = split([x for x in n if x[1] in clocks or x[:2] == (AV, 0x219260)] + [(CP, 0x674018, h("01d1"), h("01d3")), (CP, 0x674022, h("0cd1"), h("0cd3"))])
    skip = lambda x: x[:2] in ((AV, 0x219260), (CP, 0x8C1BB8)) or x[0] == CP and (x[1] in clocks or in_cave(x[1]))
    fast = {k: v for k, v in split([x for x in (*n, *p) if not skip(x) and not file(x)]).items() if k not in base}
    quick = {*ROWS_100_N, *ROWS_SQ_100, *ROWS_SQ_120, *ROWS_120}

    def slow(a):                                                # an entry of the encoder for the rates that are at 4224x2816
        n = (a - 0x38F8E0) // 0x88 if 0x38F8E0 <= a < 0x38F8E0 + 0x88 * 0x287 else (a - 0x3A4FA0) // 0x100 if 0x3A4FA0 <= a < profile(380) else (a - 0x3A51A0) // 0x100 if profile(380) <= a < profile(0x287) else None
        return n is not None and n not in quick
    wide = split([x for x in c if file(x)] + pal_at_4224())
    small = split([x for x in (*n, *p) if file(x) and x[:2] != (AV, 0x219260) and not (x[0] == AV and slow(x[1]))] + slow_100(ROWS_120))
    small |= {k: v for k, v in wide.items() if k[0] == AV and slow(k[1])}
    assert all(wide[k][0] == small[k][0] for k in wide.keys() & small.keys())
    return base, fast, ntsc, wide, small


@functools.lru_cache(None)
def all_of(pal: bool, fast: int, file: int) -> list[tuple[int, int, bytes, bytes]]:
    """t300 in one of its states, as reference(): every place it may ever change, with its bytes now. file: 0 factory, 1 4224x2816, 2 3840x2560."""
    base, quick, ntsc, wide, small = all_groups()
    now = {k: (o, o) for g in (quick, ntsc, wide, small) for k, (o, _) in g.items()} | base
    now |= (quick if fast else {}) | (ntsc if fast and not pal else {}) | (wide if file == 1 else small if file == 2 else {})
    out, run = [], []
    caves = [(c, c + n) for c, n in sorted(CAVES.items())]
    for dom, c, n in [(CP, c, n - c) for c, n in caves]:        # whole, with the bytes of the code that are zero
        code = next((x for x in (*hot_pixels(), *hot_pixels(True), *by_mode(), *which_fix()) if x[1] == c))
        out.append(code)
        now = {k: v for k, v in now.items() if not (k[0] == dom and c <= k[1] < c + n)}
    out += [x for x in reference("c300") if x[1] == 0x2580150]  # the size of the raw buffer, whole: it goes back on its own
    now = {k: v for k, v in now.items() if not (k[0] == CP and 0x2580150 <= k[1] < 0x2580154)}
    for k, v in sorted(now.items()):
        if run and (k[0], k[1] - 1) == run[-1][0] and len(run) < 16:
            run.append((k, v))
        else:
            out += [(*run[0][0], bytes(x[1][0] for x in run), bytes(x[1][1] for x in run))] if run else []
            run = [(k, v)]
    out.append((*run[0][0], bytes(x[1][0] for x in run), bytes(x[1][1] for x in run)))
    for i, r in all_records(pal, fast).items():
        out.append((CP, 0x25D9FA4 + 0x170 * i, bytes.fromhex(r["stock"]), bytes.fromhex(r["design"])))
    order = lambda x: (x[0] != CP, any(x[1] == j for j in JUMPS), x[1])
    return sorted(out, key=order)


def all_records(pal: bool, fast: int) -> dict[int, dict]:
    """In PAL the two of 23.98p are not used, and are not read from there: they stay as the camera has them."""
    if pal:
        d = json.loads((ROOT / "designs/ogh2816_pal_v1.json").read_text(encoding="utf8"))["stored_records"]
        r = {10: d["0x820"], 11: d["0x2820"]} | records("p100n")
    else:
        r = records("p96")
    return {i: x if i < 14 or fast else x | {"design": x["stock"]} for i, x in r.items()}


def c_bytes(text: str) -> bytes:
    return bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{2})\b", text))


def table_rows(rate: str, full: bool = False) -> tuple[list, list, bytes]:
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
    if rate in ALL:                                           # {address, length, domain, step, group, where the bytes are: factory, ours, ours at 3840x2560}
        sites = [num(x) for x in re.findall(r"\{([^{}]*)\}", re.sub(r"(\{ 0x[0-9a-f]+)u", r"\1", block("OG_SITES")))]
        return rows("OG_GUARDS"), [[dom, ln, step, *((grp, o, a, b) if full else (0, o, a)), addr] for addr, ln, dom, step, grp, o, a, b in sites], pool
    return rows("OG_GUARDS"), rows("OG_SITES"), pool


# where the simulated memory manager and record chain live
CTRL, OBJ, IDS, WS = 0x1A00000, 0x1A10000, 0x1A20000, 0x1B00000
UNITS, N_OBJ, OBJ_SIZE = WS + 0x107E0, 0x580, 0x50
PARENT_USED, PARENT_FREE, PARENT_FILM = UNITS + 5 * OBJ_SIZE, UNITS + 6 * OBJ_SIZE, UNITS + 7 * OBJ_SIZE     # FILM: in use while filming
PLANE, PLANE_BIG = 13271040, 14942208


def image(rate: str, pal: bool = False) -> tuple[dict[int, bytearray], dict[int, bytearray]]:
    """(factory memory, 4224 memory). `pal`: t300 on a camera set to PAL, where 100p is on from the button's press."""
    m = {d: bytearray(n) for d, n in SIZES.items()}
    put = lambda a, *w: m[CP].__setitem__(slice(a, a + 4 * len(w)), struct.pack(f"<{len(w)}I", *w))
    versions = [*dict.fromkeys((BASE.get(rate, rate), *BESIDE.get(rate, ()), rate))]
    for r in versions:                                         # and what the version it is tried over looks at: it may run first
        guards, sites, pool = table_rows(r)
        for dom, ln, off, addr in guards:
            m[dom][addr:addr + ln] = pool[off:off + ln]
        for s in sites if r in ALL else ():                    # its reference() is only of the bytes that change, and a place has others too
            m[s[0]][s[-1]:s[-1] + s[1]] = pool[s[4]:s[4] + s[1]]
        for dom, a, old, _ in reference(r):
            m[dom][a:a + len(old)] = old
    t = (ROOT / "build" / rate / "og_dmmwb.h").read_text(encoding="utf8")
    for a, body in re.findall(r"\{ (0x[0-9a-f]+)u, (?:12u|0xffu), \{([^}]*)\} \}", t):
        m[CP][int(a, 16):int(a, 16) + 20] = c_bytes(body)
    h = design("ogh2816_zv_v1")
    put(0x017F1F64, CTRL)
    put(CTRL + 0x684, OBJ)
    put(OBJ, 0, 30, IDS, 0, int(h["records_base"], 16), 0)
    put(IDS, *[MODES_AT[i] if i in MODES_AT and (any(r in (*P30, *N96) for r in (rate, *BESIDE.get(rate, ()))) and i < 14 or rate in (*P100, *N96, *ALL) and i > 13 or i == h["mode_index"]) else 0x900 + i for i in range(30)])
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
    now = all_of(True, 1, 1) if pal else reference(rate)
    for dom, a, old, _ in now:
        m[dom][a:a + len(old)] = old
    for d in m:
        new[d] = bytearray(m[d])
    for dom, a, _, nw in now:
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


def left_behind(c: int) -> bytes:
    """The code of the versions that have it at `c`. A put back leaves it there, and nothing goes to it."""
    return by_mode()[0][3] if c == 0xC0FD80 else which_fix()[0][3] if c == CAVE_WHICH else hot_pixels(c == CAVE_100)[0][3]


def cave_ok(mem, stock, new) -> bool:
    """The code that is ours: every piece factory or ours, and all of it ours if the coprocessor goes to any of it. Where this version has
    none, the factory's zeros or, whole, what another version left."""
    at = lambda m, a, n: bytes(m[CP][a:a + n])
    mine = {c: n for c, n in CAVES.items() if any(at(new, c, n))}
    if any(at(mem, c, n) not in (at(stock, c, n), left_behind(c)) for c, n in CAVES.items() if c not in mine):
        return False
    pieces = [(k, min(32, c + n - k)) for c, n in mine.items() for k in range(c, c + n, 32)]
    ours = [at(mem, k, n) == at(new, k, n) for k, n in pieces]
    return (all(o or at(mem, k, n) == at(stock, k, n) for o, (k, n) in zip(ours, pieces))
            and (all(ours) or all(at(mem, j, 4) == at(stock, j, 4) for j in JUMPS)))


class Memory:
    """The camera's memory, with faults on demand. Undoes its own changes between cases."""

    def __init__(self, rate: str, pal: bool = False):
        self.rate = rate
        self.stock, self.new = image(rate, pal)
        self.mem = {d: bytearray(b) for d, b in self.stock.items()}
        self.ref = [(d, a, len(o)) for d, a, o, _ in (all_of(True, 1, 1) if pal else reference(rate))]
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
