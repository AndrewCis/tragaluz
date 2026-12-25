# SPDX-License-Identifier: GPL-3.0-or-later
"""t300, the version that has them all: its tables, its engine with every kind of failure, and the
piece of the coprocessor's code that picks one of the two hot pixel fixes (the author's notes).

    .venv/Scripts/python.exe -X utf8 tests/test_tables.py"""
import ctypes as C
import json
import os
import random
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import host as H

STATES = [(fast, file) for fast in (0, 1) for file in (0, 1, 2)]
W = {}


# ------------------------------------------------------------------ the engine

def setup(dll):
    W["lib"] = C.CDLL(dll)


def memory(pal):
    if pal not in W:
        W[pal] = H.Memory("t300", pal)
    return W[pal]


def picture(pal, fast, file):
    """{(domain, address): bytes} of every place in this state, or of the factory."""
    k = "pic", pal, fast, file
    if k not in W:
        W[k] = {(d, a): (n if fast is not None else o) for d, a, o, n in H.all_of(pal, fast or 0, file or 0)}
    return W[k]


def holds(m, want, but=()):
    """This and not one byte more: the places that anything wrote to are among them, whole lines aside (a line goes back with what it had)."""
    return all(bytes(m.mem[d][a:a + len(b)]) == b for (d, a), b in want.items() if (d, a) not in but) and elsewhere(m)


def elsewhere(m):
    known = W.setdefault(("known", id(m)), {(d, a + i) for d, a, n in m.ref for i in range(n)})
    for d, a, n in {(d, a, len(old)) for d, a, old in m.log}:
        now, first = m.mem[d][a:a + n], m.stock[d][a:a + n]
        if now != first and any(x != y and (d, a + i) not in known for i, (x, y) in enumerate(zip(now, first))):
            return False
    return True


def put(m, pal, fast, file):
    """The memory in this state, with the engine knowing it."""
    lib = W["lib"]
    m.reset()
    lib.og_engine_region(C.byref(m.io))
    for (d, a), b in picture(pal, fast, file).items():
        if m.mem[d][a:a + len(b)] != b:
            m.poke(d, a, b)
    assert lib.og_engine_region(C.byref(m.io)) == pal
    lib.og_engine_want(fast, file)
    m.arm()


def sets(m, fast, file):
    m.arm()
    r = H.Report()
    rc = W["lib"].og_engine_sets(C.byref(m.io), fast, file, C.byref(r))
    assert rc == r.rc
    return rc, r


def run(m, on, fast=0, file=1):
    m.arm()
    r = H.Report()
    if on:
        W["lib"].og_engine_want(fast, file)
    rc = W["lib"].og_engine_run(C.byref(m.io), on, C.byref(r))
    return rc, r


def now():
    return W["lib"].og_engine_fast(), W["lib"].og_engine_file()


def no_failure(pal):
    """The button in each system, and every change from every state to every other: the reference byte for byte, and nothing else."""
    m = memory(pal)
    m.reset()
    assert W["lib"].og_engine_region(C.byref(m.io)) == pal
    out = {}
    for fast, file in STATES:
        m.reset()
        rc, r = run(m, 1, fast, file)
        assert rc == H.OK and holds(m, picture(pal, fast, file)) and now() == (fast, file), (pal, fast, file, rc)
        assert W["lib"].og_engine_gone(C.byref(m.io)) == 0 and run(m, 1, fast, file)[1].written == 0
        rc, r = run(m, 0)
        assert rc == H.OK and m.equals(m.stock) and now() == (0, 0), (pal, fast, file, rc)
    for a in STATES:
        for b in STATES:
            put(m, pal, *a)
            rc, r = sets(m, *b)
            assert rc == H.OK and holds(m, picture(pal, *b)) and now() == b, (pal, a, b, rc)
            assert a[0] == b[0] or m.writes < 700 or a[1] != b[1]
            out[a, b] = r.written, m.writes, m.reads, m.asks
            assert sets(m, *b)[1].written == 0 and m.writes == 0
            assert W["lib"].og_engine_gone(C.byref(m.io)) == 0, (a, b)
            rc, _ = run(m, 0)                                  # the button, from any of them
            assert rc == H.OK and m.equals(m.stock) and now() == (0, 0)
    rnd = random.Random(5)
    for k in range(60):                                        # from any mixture of what is changed
        a, b = rnd.choice(STATES), rnd.choice(STATES)
        put(m, pal, *a)
        for (d, at), o in picture(pal, None, None).items():
            if rnd.random() < (k % 10) / 9 and picture(pal, 0, 0)[d, at] == o:
                s = rnd.choice(STATES)
                m.poke(d, at, picture(pal, *s)[d, at])
        W["lib"].og_engine_want(-1, -1)
        rc, r = sets(m, *b)
        assert rc == H.OK and holds(m, picture(pal, *b)) and now() == b, (pal, k, a, b, rc)
        if k % 2:
            assert run(m, 0)[0] == H.OK and m.equals(m.stock)
    put(m, pal, 1, 2)                                          # the coprocessor started again: noticed, and the fast set does not go in without the rest
    m.mem[H.CP], keep = bytearray(m.stock[H.CP]), m.mem[H.CP]
    assert W["lib"].og_engine_gone(C.byref(m.io)) == 1
    assert sets(m, 0, 2)[0] == H.FOREIGN and m.writes == 0
    W["lib"].og_engine_want(0, 1)
    assert sets(m, 1, 1)[0] == H.FOREIGN and m.writes == 0
    assert run(m, 0)[0] == H.OK and m.equals(m.stock)
    m.mem[H.CP] = keep
    m.reset()
    return out


def other_system(_):
    """The stored records tell NTSC from PAL, at factory and with open gate; anything else is refused, and not one write."""
    lib = W["lib"]
    for pal in (False, True):
        m = memory(pal)
        for s in (None, *STATES):
            put(m, pal, *s) if s else m.reset()
            assert lib.og_engine_region(C.byref(m.io)) == pal
        for a in (0x25D9FA4 + 0x170 * i + 0x2C for i in (10, 11, 14, 15)):
            for s in ((0, 0), (1, 2)):
                put(m, pal, *s)
                if s == (0, 0):
                    m.reset()
                m.poke(H.CP, a, bytes([m.mem[H.CP][a] ^ 0x5A]))
                rc, r = run(m, s == (0, 0))
                assert (rc, m.writes) == (H.FOREIGN, 0), (pal, s, hex(a), rc)
    return True


CHANGES = [((0, 1), (0, 0)), ((0, 0), (0, 1)), ((0, 1), (1, 2)), ((1, 2), (0, 1)), ((1, 2), (1, 1)), ((1, 1), (1, 2)), ((1, 2), (0, 0)), ((0, 0), (1, 2)), ((1, 1), (0, 1)), ((0, 1), (1, 1))]


def faults(job):
    """Every kind of failure at every write, the mode left before every one, a read that fails: as before, or said to be a mixture, which the next change
    or the button completes. After the mode is left, not one write more."""
    pal, a, b, kind, part, parts = job
    m, n = memory(pal), 0
    for i in range(1 + part, 9000, parts):
        put(m, pal, *a)
        if kind == "movie":
            m.movie_at = i
        elif kind == "read":
            m.read_fault_at = i
        else:
            m.fault, m.fault_at = kind, i
        r = H.Report()
        rc = W["lib"].og_engine_sets(C.byref(m.io), *b, C.byref(r))
        if rc == H.OK:
            assert holds(m, picture(pal, *b)) and now() == b
            break
        if kind == "movie":
            assert m.after_movie == 0 and rc in (H.HALF, H.IN_MOVIE), (job, i, rc)
            assert rc == H.HALF or holds(m, picture(pal, *a)) and now() == a
            assert rc != H.HALF or -1 in now(), (job, i, now())
            assert rc != H.HALF or W["lib"].og_engine_gone(C.byref(m.io)) == 0, "a mixture is no restart"
        else:
            assert rc in (H.IO, H.FOREIGN) and r.lost == 0 and holds(m, picture(pal, *a)) and now() == a, (job, i, rc, r.lost, now())
        m.movie_at = m.read_fault_at = m.fault = m.fault_at = m.bad_addr = None
        way = n % 4
        if way < 3:
            to = (b, a, (1 - b[0], b[1]))[way]
            assert sets(m, *to)[0] == H.OK and holds(m, picture(pal, *to)) and now() == to, (job, i, to)
        assert run(m, 0)[0] == H.OK and m.equals(m.stock) and now() == (0, 0), (job, i)
        n += 1
    m.reset()
    return n


def lost(job):
    """A place that takes neither the change nor the way back: said to be lost and a mixture, and the button mends it once it can."""
    pal, a, b = job
    m, n = memory(pal), 0
    want = [k for k, x in picture(pal, *a).items() if picture(pal, *b)[k] != x]
    for d, at in want[::max(1, len(want) // 25)]:
        put(m, pal, *a)
        real, seen = m._write, []

        def w(c, dom, x, data, k):
            if dom == d and x <= at < x + k:
                if not seen:
                    seen.append(real(c, dom, x, data, k))
                return H.IO
            return real(c, dom, x, data, k)
        io, r = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie), H.Report()
        rc = W["lib"].og_engine_sets(C.byref(io), *b, C.byref(r))
        assert rc == H.LOST and r.lost >= 1 and -1 in now(), (job, hex(at), rc, r.lost, now())
        assert run(m, 0)[0] == H.OK and m.equals(m.stock)
        n += 1
    m.reset()
    return n


def foreign(job):
    """One wrong byte in any place that the change looks at: refused, and not a single write."""
    pal, a, b, part = job
    m, n = memory(pal), 0
    file = lambda d, at: d != H.CP or H.shared(d, at)
    for d, at in sorted(picture(pal, *a))[part::4]:
        if (d, at) == (H.AV, 0x219260) or H.in_cave(at) and d == H.CP:
            continue
        put(m, pal, *a)
        ln = len(picture(pal, *a)[d, at])
        off = 0x2C if ln == 0x170 else 0
        before = m.mem[d][at + off]
        m.poke(d, at + off, bytes([before ^ 0x5A]))
        rc, r = sets(m, *b)
        looked = file(d, at) and a[1] != b[1] or not file(d, at) and a[0] != b[0] and any(picture(pal, 1, f)[d, at] != picture(pal, 0, f)[d, at] for f in (0,))
        assert (rc, m.writes) == (H.FOREIGN, 0) if looked else m.mem[d][at + off] == before ^ 0x5A or rc == H.FOREIGN, (job, d, hex(at), rc, m.writes)
        n += looked
    m.reset()
    return n


def engine(say):
    dll = str(H.build_dll("todo", ["src/og_engine.c"], "t300", ["-DOG_ASIDE", "-DOG_SETS"]))
    with ProcessPoolExecutor(int(os.environ.get("OG_ENGINE_WORKERS", max(4, min(10, (os.cpu_count() or 8) // 2)))), initializer=setup, initargs=(dll,)) as ex:
        plain = [ex.submit(no_failure, pal) for pal in (False, True)]
        other = ex.submit(other_system, 0)
        many = {k: [ex.submit(faults, (pal, a, b, k, p, 24)) for pal in (False, True) for a, b in (CHANGES if not pal else CHANGES[4:6]) for p in range(0, 24, 3)] for k in ("fail", "half", "lie", "stuck", "movie", "read")}
        gone = [ex.submit(lost, (pal, a, b)) for pal in (False, True) for a, b in (CHANGES if not pal else CHANGES[4:6])]
        wrong = [ex.submit(foreign, (pal, a, b, p)) for pal in (False, True) for a, b in (((0, 1), (1, 2)), ((1, 2), (1, 1))) for p in range(4)]
        a = [f.result() for f in plain]
        say(True, f"the button in the six states of each system, and the {len(a[0]) * 2} changes between them: the reference byte for byte, from any mixture too, and back to factory from all")
        w = lambda x, y: a[0][x, y]
        print(f"      writes: 4224 -> factory {w((0, 1), (0, 0))[1]}, 4224 -> 2560 with the fast set {w((0, 1), (1, 2))[1]}, the fast set alone {w((0, 1), (1, 1))[1]}, 4224 -> 2560 alone {w((1, 1), (1, 2))[1]}")
        say(other.result(), "NTSC and PAL are told apart by the stored records, and any other thing there is refused")
        for k, f in many.items():
            got = [x.result() for x in f]
            say(min(got) >= 1 and sum(got) > 300, f"'{k}' at every place of ten changes: {sum(got)} cases")
        say(sum(x.result() for x in gone) > 200, "a place that cannot go back is said to be lost, and the button mends it")
        say(sum(x.result() for x in wrong) > 500, "one wrong byte in any place it looks at: not one write")


# ------------------------------------------------------------------ the tables

def tables(say):
    base, fast, ntsc, wide, small = H.all_groups()
    _, sites, pool = H.table_rows("t300", full=True)
    got = {k: {} for k in (0, 1, 2, "wide", "small")}
    for dom, ln, _, grp, o, a, b, addr in sites:
        for i in range(ln):
            for name, x in (("wide", a), ("small", b)) if grp == 3 else ((grp, a),):
                if pool[o + i] != pool[x + i]:
                    got[name][dom, addr + i] = pool[o + i], pool[x + i]
    raw = {(H.CP, a) for a in range(0x2580150, 0x2580154)}
    say(all(got[k] == {x: v for x, v in ref.items() if x not in raw} for k, ref in ((0, base), (1, fast), (2, ntsc), ("wide", wide), ("small", small))),
        f"the tables are what c300, p96 and p100n change, put together: {len(base)} bytes always, {len(fast)} + {len(ntsc)} of the fast set, {len(wide)} and {len(small)} of the encoder side")
    parts = {n: {(d, a + i): (o[i], w[i]) for d, a, o, w in H.reference(n) for i in range(len(o)) if o[i] != w[i] and not (d == H.CP and 0x25D9FA4 <= a < 0x25DD7A4)} for n in ("c300", "p96", "p100n")}
    states = {"c300": {**base, **wide}, "p96": {**base, **fast, **ntsc, **small}, "p100n": {**base, **fast, **small}}
    odd = {n: {k for k, v in p.items() if states[n].get(k) != v} for n, p in parts.items()}
    jump = {(H.CP, a) for a in range(0x8C1BB8, 0x8C1BBC)}
    slow = {k for k in small if small[k] == wide.get(k) and k[0] == H.AV}
    say(odd["c300"] <= jump and odd["p100n"] <= jump and odd["p96"] - jump <= slow, "in the state of each of them, every byte that one changes has the same value, but the hot pixels' word and, for p96, the entries of the other rates, which are at 4224")
    say(not ({k for k in fast} | {k for k in ntsc}) & (set(wide) | set(small)) and not set(base) & (set(fast) | set(ntsc) | set(wide) | set(small)), "no place is in two groups")
    rec = [H.all_records(pal, 1) for pal in (False, True)]
    say(set(rec[0]) == {10, 11, 12, 13, 14, 15} and set(rec[1]) == {10, 11, 14, 15}, "six stored records in NTSC, four in PAL")
    n = {k: bytes.fromhex(H.design("ogh2816_zv_30_v1")["stored_records"][k]["design"]) for k in ("0x820", "0x2820")}
    p = {i: bytes.fromhex(rec[1][i]["design"]) for i in (10, 11)}
    published = bytes.fromhex(H.design("ogh2816_zv_pal25_v1")["stored_record"]["design"])
    diff = lambda a, b: {i for i in range(0x170) if a[i] != b[i]}
    kept = {int(x, 16) for x in json.loads((H.ROOT / "designs/ogh2816_pal_v1.json").read_text(encoding="utf8"))["record_offsets"]}
    say(diff(n["0x820"], n["0x2820"]) == {0x25} and diff(p[10], p[11]) & kept == set() and diff(p[10], published) & kept == set(),
        "PAL: the record of 0x820 is the published one of 25p in every byte that is changed, and that of 0x2820 is the same, which is how the published ones of NTSC are")


# ------------------------------------------------------------------ the coprocessor's code

def hot_pixels(say):
    import unicorn as U
    import unicorn.arm_const as A
    now = H.image("t300")[1][H.CP]
    u = U.Uc(U.UC_ARCH_ARM, U.UC_MODE_THUMB)
    u.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_A9)
    u.mem_map(0, 0x2C00000)
    u.mem_map(0x5000000, 0x1000)
    u.mem_write(0, bytes(now))
    regs = [getattr(A, f"UC_ARM_REG_R{i}") for i in range(12)] + [A.UC_ARM_REG_SP, A.UC_ARM_REG_LR]
    ends, seen, writes = (H.CAVE_100, H.CAVE), [], []
    u.hook_add(U.UC_HOOK_CODE, lambda u, at, n, _: (seen.append(at), u.emu_stop()) if at in ends else None)
    u.hook_add(U.UC_HOOK_MEM_WRITE, lambda *a: writes.append(a))
    bad = 0
    for mode in range(0x10000):
        want = [0x1000 + i for i in range(12)] + [0x5000800, 0x777]
        want[6] = 0x5000000
        for r, v in zip(regs, want):
            u.reg_write(r, v)
        u.mem_write(0x5000000, struct.pack("<I", mode))
        u.emu_start(0x8C1BB8 | 1, 0, count=16)
        bad += seen[-1] != (H.CAVE_100 if mode & ~2 == 0x7E0 else H.CAVE) or [u.reg_read(r) for r in regs] != want
    say(not bad and len(seen) == 0x10000 and not writes, "the hot pixels' word goes to the fix of 100 and 120 in 0x7e0 and 0x7e2, and to the other in the other 65,534 values; only ip changes")


def main():
    t0, bad = time.time(), 0

    def say(ok, text):
        nonlocal bad
        bad += not ok
        print("PASS " if ok else "FAIL ", text, flush=True)
    for part in sys.argv[1:] or ("tables", "hot_pixels", "engine"):
        globals()[part](say)
    print(f"{time.time() - t0:.0f} s, {bad} failed")
    return bad


if __name__ == "__main__":
    sys.exit(main())
