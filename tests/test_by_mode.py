# SPDX-License-Identifier: GPL-3.0-or-later
"""The code that gives the 4K size and the rear screen by the sensor's mode (src/og_by_mode.s), run on this computer as the single program leaves
it in the coprocessor's memory: for every value the mode can have, next to the factory's own instructions in the same two places."""
import struct
import sys

import unicorn as U
import unicorn.arm_const as A

import host as H

SIZE, BACK, FIT, STOP, REQ, STACK = 0x4C7B20, 0x4C7B9C, 0x1F5C60, 0x5000000, 0x5001000, 0x5003000
MODE_NOW, OURS = 0x017F2728, {0x8C0, 0x820, 0x28C0, 0x2820}
WIDE, UHD = 2816 << 16 | 4224, 2160 << 16 | 3840
REGS = [getattr(A, f"UC_ARM_REG_R{i}") for i in range(13)] + [A.UC_ARM_REG_SP, A.UC_ARM_REG_LR]


class Core:
    def __init__(self, mem):
        self.u = u = U.Uc(U.UC_ARCH_ARM, U.UC_MODE_THUMB)
        u.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_A9)
        u.mem_map(0, 0x2C00000)
        u.mem_map(0x5000000, 0x10000)
        u.mem_write(0, bytes(mem[H.CP]))
        self.wrote = []
        u.hook_add(U.UC_HOOK_MEM_WRITE, lambda *a: self.wrote.append(a[2:5]))

    def go(self, start, stop, **regs):
        """Runs from start to stop; r0, and which other registers changed."""
        want = [0x1000 + i for i in range(13)] + [STACK, STOP | 1]
        for k, v in regs.items():
            want[int(k[1:])] = v
        for r, v in zip(REGS, want):
            self.u.reg_write(r, v)
        self.u.emu_start(start | 1, stop, count=64)
        assert self.u.reg_read(A.UC_ARM_REG_PC) == stop, "it did not get there"
        return self.u.reg_read(A.UC_ARM_REG_R0), [i for i, (r, v) in enumerate(zip(REGS, want)) if i and self.u.reg_read(r) != v]

    def size(self, mode):
        self.u.mem_write(REQ, struct.pack("<I", mode))
        return self.go(SIZE, BACK, r6=REQ)

    def fit(self, mode, panel):
        self.u.mem_write(MODE_NOW, struct.pack("<H", mode))
        return self.go(FIT, STOP, r2=panel)


def main():
    bad = 0

    def say(ok, text):
        nonlocal bad
        bad += not ok
        print("PASS " if ok else "FAIL ", text)

    stock, new = H.image("c300")
    f, o = Core(stock), Core(new)
    # the factory's own table answers for the factory: another value in it has to come out of ours too
    say(all(c.size(m) == (UHD, []) for c in (f,) for m in (0, 0x7E0, 0x8C0, 0x820)), "the factory's instructions give 3840 x 2160 whatever the mode")
    said = {m: o.size(m) for m in range(0x10000)}
    say(all(r == (WIDE if m & 0x1FFF in (0x8C0, 0x820) else UHD, []) for m, r in said.items()),
        "ours give 4224 x 2816 in 0x8c0 and 0x820, with or without active stabilisation, and the factory's in the other 65,520 values; no other register changes")
    say(all(o.size(m | 0xABC0000)[0] == said[m][0] for m in (0x8C0, 0x820, 0x7E0, 0x7E2, 0x5020)), "the upper half of the word says nothing")
    table = [f.fit(0x5020, p)[0] for p in range(6)]
    say(table == [3, 3, 0, 0, 0, 2], "the factory's instructions give the six answers of its table")
    modes = [*OURS, 1, 0x7E0, 0x7E2, 0xBC0, 0xB20, 0xAE0, 0xAA0, 0x5020, 0xE011, 0xA002, 0x8C1, 0x821, 0x840, 0]
    say(all(o.fit(m, p) == (0 if p == 1 and m in OURS else table[p], []) for m in modes for p in range(6)) and
        all(o.fit(m, 1)[0] == (0 if m & 0x1FFF in (0x8C0, 0x820) else 3) for m in range(0, 0x10000, 7)),
        "ours fill the rear screen in open gate's modes and give the factory's answer in the others and for every other panel; no other register changes")
    say(not f.wrote and not o.wrote, "nothing is written to memory")
    for c in (f, o):                                           # what stands at 0x1996558 on another firmware would come out as it is
        c.u.mem_write(0x0199655C, struct.pack("<HH", 1920, 1080))
    say(f.size(0x7E0) == o.size(0x7E0) == (1080 << 16 | 1920, []), "the size of the other modes is read from the factory's table, not written here")
    say(H.shared(H.CP, 0x0199655C) is False and not any(a in (0x0199655C, 0x1F5C88) for _, a, *_ in H.reference("c300")), "and that table is never changed by the single program")
    try:                                                       # the modes of the owner's camera, if there is a reading of them on this computer
        sys.path.insert(0, str(H.ROOT / "tools"))
        import sensor
        s = sorted(H.ROOT.glob("sessions/*_og4224_sensor/readcheck_result.txt"))[-1]
        rec = sensor.partes(s.read_bytes())["records"][1]
        ids = {struct.unpack_from("<H", rec, 368 * i + 0x24)[0] for i in range(39)}
        say(len(ids) == 39 and {m for m in ids if m & 0x1FFF in (0x8C0, 0x820)} == OURS, "of the camera's 39 modes, only the four that open gate changes")
    except (ImportError, IndexError, KeyError, TypeError, OSError) as e:
        print("SKIP  there is no reading of the camera's modes on this computer", type(e).__name__)
    return bad


if __name__ == "__main__":
    sys.exit(main())
