# SPDX-License-Identifier: GPL-3.0-or-later
"""The hot pixel fix's own instructions, run in an emulated coprocessor, as tools/gen_4224.py leaves them in the tables.

Sony's two functions that it calls are replaced by stand-ins that note how they were called: this says what our code does with
its answers, not whether Sony's list of hot pixels lines up with the 4224 picture. Only the camera can say that.

    .venv/Scripts/python.exe -X utf8 tests/test_pixels.py"""
import struct
import sys

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn import arm_const as A

import host as H

LIVE, RESUME, LOOKUP, LOAD = 0x8C1BB8, 0x8C1BBE, 0x8C1D1E, 0x8C10B0
RECT, MODE, DESC, TABLE, STACK = 0x2000000, 0x2000100, 0x2000200, 0x2000300, 0x2010000
REGS = [getattr(A, f"UC_ARM_REG_R{i}") for i in range(13)]


def coprocessor(rate):
    """Only what the generated tables say is in memory; the code region ends where the coprocessor may no longer run."""
    guards, sites, pool = H.table_rows(rate)
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(0x8C0000, 0x3000)
    u.mem_map(0xC0F000, 0x1000)
    u.mem_map(0x2000000, 0x20000)
    for dom, ln, off, a in guards:
        if dom == H.CP and (0x8C0000 <= a < 0x8C3000 or 0xC0F000 <= a < 0xC10000):
            u.mem_write(a, pool[off:off + ln])
    n = 0
    for dom, ln, step, _, _, new, a in sites:
        if step in (6, 7) and (a == LIVE or H.CAVE <= a < H.CAVE + H.CAVE_LEN):       # the other piece of code of c300: test_by_mode.py
            u.mem_write(a, pool[new:new + ln])
            n += ln
    assert n == H.CAVE_LEN + 4
    return u


def call(u, mode=0x8C0, flips=0, rect_h=2832, y=0, entry=0x1000, attr=0, entry_h=2408, base_attr=2):
    """From the changed word to the instruction after Sony's call. Returns what the loader received and the row offset."""
    u.mem_write(RECT, struct.pack("<HHII", rect_h, 2152, y, 0))
    u.mem_write(MODE, struct.pack("<IB", mode, 1 | flips))
    d = bytearray(0x28)
    struct.pack_into("<I", d, 0, entry)
    d[0x14] = attr
    struct.pack_into("<H", d, 0x1C, entry_h)
    u.mem_write(DESC, bytes(d))
    start = [0x11, 0x22, DESC, 0x44, 0x55, RECT, MODE, 0x77, 0x88, TABLE, 0xAA, 0xBB, 0xCC]
    for r, v in zip(REGS, start):
        u.reg_write(r, v)
    u.reg_write(A.UC_ARM_REG_SP, STACK)
    log = {"load": [], "lookup": []}

    def step(uc, at, _n, _d):
        r = [uc.reg_read(x) for x in REGS[:4]]
        if at == LOOKUP:
            log["lookup"].append((r[2], *struct.unpack("<IB", uc.mem_read(r[1], 5))))
            out = bytearray(0x20)
            out[0:4] = b"BASE"
            out[0x14] = base_attr
            uc.mem_write(r[0], bytes(out))
        elif at == LOAD:
            log["load"].append((r[0], r[1], bytes(uc.mem_read(r[2], 4)), r[2], r[3], uc.reg_read(A.UC_ARM_REG_SP)))
        else:
            assert at == LIVE or H.CAVE <= at < H.CAVE + H.CAVE_LEN, hex(at)
            return
        for x in (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3, A.UC_ARM_REG_R12):
            uc.reg_write(x, 0xDEAD)                            # what a called function may lose
        uc.reg_write(A.UC_ARM_REG_PC, uc.reg_read(A.UC_ARM_REG_LR))
    k = u.hook_add(UC_HOOK_CODE, step)
    u.emu_start(LIVE | 1, RESUME, count=400)
    u.hook_del(k)
    assert u.reg_read(A.UC_ARM_REG_PC) & ~1 == RESUME and u.reg_read(A.UC_ARM_REG_SP) == STACK
    assert [u.reg_read(r) for r in REGS[4:12]] == start[4:12], "the registers of the function it sits in"
    assert len(log["load"]) == 1, "Sony's loader runs exactly once, as in the factory"
    a0, a1, name, at, a3, sp = log["load"][0]
    assert (a0, a1, a3) == (0x11, 0x22, RECT) and sp % 8 == STACK % 8 and (at == DESC or at >= sp), "its arguments, and the list lives above the stack pointer"
    h, w, off, _ = struct.unpack("<HHII", u.mem_read(RECT, 12))
    assert (h, w) == (rect_h, 2152)
    return name == b"BASE", off, log["lookup"]


def main():
    for rate in H.EVERY:
        u = coprocessor(rate)
        for mode in (0x8C0, 0x28C0, 0x820, 0x2820):
            for flips in (0, 0x20, 0x40, 0x60):
                assert call(u, mode, flips) == (True, 8, [(TABLE, 0x8000, 0x10 | flips)]), hex(mode)
                assert call(u, mode, flips, rect_h=2848) == (True, 0, [(TABLE, 0x8000, 0x10 | flips)])
        assert call(u, y=5)[:2] == (True, 13)
        assert call(u, base_attr=0) == (False, 0, [(TABLE, 0x8000, 0x10)]), "no full list in this camera: Sony's own, row offset untouched"
        for same in (dict(rect_h=2408), dict(mode=0xE011, rect_h=2848), dict(mode=0x824), dict(entry=0xFFFF), dict(attr=2), dict(entry_h=2832), dict(rect_h=1200)):
            assert call(u, **same) == (False, 0, []), ("factory behaviour", same)
        print(f"PASS  {rate}: open gate uses the full list, 8 rows down at 2832 rows; any other mode, photo included, goes on as in the factory")


if __name__ == "__main__":
    sys.exit(main())
