# SPDX-License-Identifier: GPL-3.0-or-later
"""og_engine.c, as it is on the camera, against a simulated memory with every kind of failure at every write.

    .venv/Scripts/python.exe -X utf8 tests/test_engine.py"""
import ctypes as C
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import host as H

W = {}


def pieces(m):
    """The code that a put back leaves in place, in the pieces it is written in: that of the hot pixels, and in c300 the one that answers by the mode."""
    return [k for c, n in sorted(H.CAVES.items()) if any(m.new[H.CP][c:c + n]) for k in range(c, c + n, 32)]


def jumps(m):
    return [j for j in sorted(H.JUMPS) if m.new[H.CP][j:j + 4] != m.stock[H.CP][j:j + 4]]




def setup(dlls):
    for r, p in dlls.items():
        lib = C.CDLL(p)
        if r in H.ALL:                                        # its other states, and all that goes from one to another: test_tables.py
            lib.og_engine_run = with_want(lib, lib.og_engine_run)
        W[r] = (lib, H.Memory(r))


def with_want(lib, real):
    def go(io, on, report):
        lib.og_engine_want(0, 1)                               # to_state() leaves the bytes of that form: here the engine is told, in the camera it wrote them
        return real(io, on, report)
    return go


def run(lib, m, on):
    m.arm()
    r = H.Report()
    rc = lib.og_engine_run(C.byref(m.io), on, C.byref(r))
    assert rc == r.rc
    return rc, r


def to_state(m, on):
    m.reset()
    if on:
        for d, a, n in m.ref:
            m.poke(d, a, bytes(m.new[d][a:a + n]))


def places(m):
    """The places as they are written. reference() of the version with everything is cut elsewhere."""
    if m.rate not in H.ALL:
        return m.ref
    return [(x[0], x[-1], x[1]) for x in H.table_rows(m.rate)[1]] + [(d, a, n) for d, a, n in m.ref if n == 0x170 or a == 0x2580150]


def mixture(m, to, pick):
    """Some places in the other state, as after a wake-up or a killed program. Never the hot pixel word without its code."""
    for d, a, n in places(m):
        if pick() or (d == H.CP and H.in_cave(a) and to is m.new):
            m.poke(d, a, bytes(to[d][a:a + n]))


def plain(rate):
    """No failure: both ways, twice, from a mixed memory, with the raw buffer in use."""
    lib, m = W[rate]
    m.reset()
    rc, r = run(lib, m, 1)
    n = r.written
    assert rc == H.OK and m.equals(m.new), ("apply", rc)
    counts = (n, m.writes, m.reads, m.asks)
    rc, r = run(lib, m, 1)
    assert (rc, r.written, m.writes) == (H.OK, 0, 0), "a second apply writes nothing"
    p = H.Planes()
    assert lib.og_engine_planes(C.byref(m.io), C.byref(p)) == 0 and (p.live_stock, p.idle_stock, p.raw_live) == (0, 9, 0)
    rc, r = run(lib, m, 0)
    assert rc == H.OK and r.written == n - len(pieces(m)) and m.equals(m.stock), "all but the code, which stays"
    rnd = random.Random(1)
    for k in range(60):                                       # any mixture, as after a wake-up or a killed program
        m.reset()
        mixture(m, m.new, lambda: rnd.random() < (k % 10) / 9)
        on = k & 1
        rc, r = run(lib, m, on)
        assert rc == H.OK and m.equals(m.new if on else m.stock), ("mixed", k, rc)
    # the coprocessor's part gone, the encoder side still there: noticed, and only then
    gone = lambda: lib.og_engine_gone(C.byref(m.io))
    m.reset()
    assert gone() == 1
    to_state(m, 1)
    assert gone() == 0 and m.writes == 0
    m.read_fault_at = m.reads + 3
    assert gone() == -1, "a place that cannot be read is not taken for granted"
    m.read_fault_at = None
    m.mem[H.CP], keep = bytearray(m.stock[H.CP]), m.mem[H.CP]
    assert gone() == 1
    m.mem[H.CP] = keep
    _, sites, _ = H.table_rows(rate)
    for step in sorted({s[2] for s in sites if s[0] == H.CP and s[2] != 6}):     # any one step of it alone
        to_state(m, 1)
        for s in sites:
            if s[0] == H.CP and s[2] == step:
                m.poke(H.CP, s[-1], bytes(m.stock[H.CP][s[-1]:s[-1] + s[1]]))
        assert gone() == 1, ("step", step)
    to_state(m, 1)
    first = next(s for s in sites if s[0] == H.CP)
    m.poke(H.CP, first[-1], b"\x5a" * first[1])
    assert gone() == 0, "strange bytes in one place are no sign of a new start while the others are ours"
    for s in sites:
        if s[0] == H.CP:
            m.poke(H.CP, s[-1], b"\xff" * s[1])
    assert gone() == -1, "and if all are strange, nobody knows"
    m.reset()
    # planes in use: the camera is filming, whatever its mode value says. Nothing is written, either way
    for on in (1, 0):
        to_state(m, not on)
        m.poke(H.CP, H.PARENT_FILM + 2, b"\1")
        before = m.snapshot()
        rc, r = run(lib, m, on)
        assert (rc, m.writes) == (H.IN_MOVIE, 0) and m.same_as(before)
    m.reset()
    # the raw buffer is in use: an apply writes nothing, a put back leaves only that one word and says so
    m.reset()
    m.poke(H.CP, H.RAW_OBJ_PARENT, H.PARENT_USED.to_bytes(4, "little"))
    rc, r = run(lib, m, 1)
    assert (rc, m.writes) == (H.BUSY, 0)
    to_state(m, 1)
    m.poke(H.CP, H.RAW_OBJ_PARENT, H.PARENT_USED.to_bytes(4, "little"))
    rc, r = run(lib, m, 0)
    raw, parent = 0x2580150, H.RAW_OBJ_PARENT
    assert rc == H.OK and r.raw_pending == 1 and m.equals(m.stock, (raw, parent)) and m.mem[H.CP][raw:raw + 4] == m.new[H.CP][raw:raw + 4]
    m.poke(H.CP, H.RAW_OBJ_PARENT, H.PARENT_FREE.to_bytes(4, "little"))
    rc, r = run(lib, m, 0)
    assert rc == H.OK and r.raw_pending == 0 and r.written == 1 and m.equals(m.stock)
    # it comes into use in the middle of a put back, seconds after the look at the start
    ats = (1, 300, n - len(pieces(m)) - 2 - len(jumps(m)))                            # up to the write just before it
    if m.rate in H.ALL:                                                              # the sensor's places go line by line: as many writes as there are
        to_state(m, 1)
        m.arm()
        assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock)
        ats = (1, m.writes // 2, m.writes - 2)
    for at in ats:
        to_state(m, 1)
        real = m._write

        def w(c, dom, a, data, k):
            if m.writes == at:
                m.poke(H.CP, parent, H.PARENT_USED.to_bytes(4, "little"))
            assert not (dom == H.CP and a == raw), "never while it is in use"
            return real(c, dom, a, data, k)
        io, r = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie), H.Report()
        m.arm()
        assert lib.og_engine_run(C.byref(io), 0, C.byref(r)) == H.OK and r.raw_pending == 1 and m.equals(m.stock, (raw, parent)), at
    # the dial goes to movie while it is looking whether the buffer is in use: not one write after that
    to_state(m, 1)
    movie, real_r, real_w = [], m._read, m._write

    def rd(c, dom, a, out, k):
        if m.writes and dom == H.CP and H.UNITS <= a < H.UNITS + H.N_OBJ * H.OBJ_SIZE and not movie:
            movie.append(1)
        return real_r(c, dom, a, out, k)

    def wr(c, dom, a, data, k):
        assert not movie, "a write after the dial moved"
        return real_w(c, dom, a, data, k)
    io, r = H.Io(None, H.Io.RD(rd), H.Io.RD(wr), H.Io.MV(lambda _c: len(movie))), H.Report()
    m.arm()
    assert lib.og_engine_run(C.byref(io), 0, C.byref(r)) == H.HALF and movie
    m.reset()
    return counts


def half_written(rate):
    """One of our own writes, longer than one line of the copy device, left half done and not undone: the next put back takes it."""
    lib, m = W[rate]
    n = 0
    for d, a, ln in [x for x in m.ref if x[0] == H.CP and not H.in_cave(x[1])]:
        cuts = [k for k in range(1, ln) if (a + k) % 64 == 0]
        for cut in cuts:
            for first, then in ((m.new, m.stock), (m.stock, m.new)):
                to_state(m, 1)
                m.poke(d, a, bytes(first[d][a:a + cut]) + bytes(then[d][a + cut:a + ln]))
                before = m.snapshot()
                rc, r = run(lib, m, 1)
                assert rc in (H.FOREIGN, H.OK) and (rc == H.OK or (m.writes == 0 and m.same_as(before))), "an apply does not build on it"
                if rc == H.FOREIGN:
                    n += 1
                rc, r = run(lib, m, 0)
                assert rc == H.OK and m.equals(m.stock), (hex(a), cut, rc)
    assert n >= 4, n
    # and the same through a real failure: it lands half, and then that place takes nothing for a while
    rec = next((a, ln) for d, a, ln in m.ref if d == H.CP and ln == 0x170)                 # the stored record
    differ = [k for k in range(rec[1]) if m.stock[H.CP][rec[0] + k] != m.new[H.CP][rec[0] + k]]
    cut = next(k for k in range(1, rec[1]) if (rec[0] + k) % 64 == 0 and differ[0] < k <= differ[-1])
    for on in (1, 0):
        to_state(m, not on)
        real, hit = m._write, {}

        def w(c, dom, a, data, k):
            if (dom, a) == (H.CP, rec[0]):
                if not hit:
                    hit["x"] = 1
                    real(c, dom, a, data, cut)
                return H.IO
            return real(c, dom, a, data, k)
        io, r = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie), H.Report()
        m.arm()
        assert lib.og_engine_run(C.byref(io), on, C.byref(r)) == H.LOST and r.lost == 1
        rc, r = run(lib, m, 0)
        assert rc == H.OK and m.equals(m.stock), (on, rc)
    m.reset()
    return n


def faults(job):
    """One kind of failure at a range of writes: the memory must be exactly what it was before."""
    rate, on, kind, first, last, mixed = job
    lib, m = W[rate]
    done = 0
    for i in range(first, last):
        to_state(m, not on)
        if mixed:
            rnd = random.Random(i)
            if on:
                mixture(m, m.new, lambda: rnd.random() < .5)
            else:                                            # the memory holds open gate: the code must stay where it is
                for d, a, n in places(m):
                    if not (d == H.CP and H.in_cave(a)) and rnd.random() < .5:
                        m.poke(d, a, bytes(m.stock[d][a:a + n]))
        before = m.snapshot()
        m.arm()
        if kind == "movie":
            m.movie_at = i + 1
        elif kind == "fail, then movie":                     # the dial moves while a failed change is being undone
            m.fault, m.fault_at, m.movie_at = "fail", 400, 401 + i
        else:
            m.fault, m.fault_at = kind, i
        rc, r = run(lib, m, on)
        if "movie" in kind:
            # not one write after the dial moved; photo mode then clears whatever was left
            if rc == (H.OK if kind == "movie" else H.IO):
                break
            assert m.after_movie == 0 and H.cave_ok(m.mem, m.stock, m.new), (job, i)
            assert rc == (H.HALF if m.writes else H.IN_MOVIE) and (rc == H.HALF or m.same_as(before)), (job, i, rc, m.writes)
            m.movie_at = m.fault = m.fault_at = m.bad_addr = None
            rc, r = run(lib, m, 0)
            assert rc == H.OK and m.equals(m.stock), (job, i, rc)
            done += 1
            continue
        if m.bad_addr is None:
            break                                            # fewer writes than i: the run was complete
        if kind == "stuck":
            # the address never takes a write. What it held was never changed, so nothing is lost
            assert rc == H.IO and r.lost == 0, (job, i, rc)
        else:
            assert rc == H.IO and r.lost == 0, (job, i, rc, r.lost)
        assert m.same_as(before), (job, i, "memory not as before")
        done += 1
    return done


def lost(rate):
    """A write that lands and then cannot be undone must be reported, and the other sites still go back."""
    lib, m = W[rate]
    m.reset()
    hit = {"a": None}
    real = m._write

    def w(c, dom, a, data, n):
        if m.writes == 300 and hit["a"] is None:
            hit["a"] = (dom, a, n)
            real(c, dom, a, data, n)
            return H.IO
        if hit["a"] and (dom, a) == hit["a"][:2]:
            m.writes += 1
            return H.IO
        return real(c, dom, a, data, n)
    io = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie)
    r = H.Report()
    m.arm()
    rc = lib.og_engine_run(C.byref(io), 1, C.byref(r))
    assert rc == H.LOST and r.lost == 1 and r.cause == H.IO
    dom, a, n = hit["a"]
    assert m.mem[dom][a:a + n] == m.new[dom][a:a + n] != m.stock[dom][a:a + n], "the one that stayed"
    m.poke(dom, a, bytes(m.stock[dom][a:a + n]))
    assert m.equals(m.stock), "everything else is factory"
    return r.restored


def started_again(rate):
    """The coprocessor starts again by itself at any write of a change: all it held is factory at once. The jump of the hot pixel
    fix is never put there without its code, and what is reported is what there is."""
    lib, m = W[rate]
    real, n, wrong = m._write, 0, []
    for on in (0, 1):
        to_state(m, not on)
        run(lib, m, on)
        top = m.writes
        for k in range(1, top + 1):
            for blind in (0, 1):
                to_state(m, not on)

                def w(c, dom, a, data, ln):
                    if dom == H.CP and a in jumps(m) and C.string_at(data, 4) == bytes(m.new[H.CP][a:a + 4]) and H.caves(m.mem) != H.caves(m.new):
                        wrong.append((on, k, "a jump to nothing"))
                    rc = real(c, dom, a, data, ln)
                    if m.writes == k:
                        for d, b, size in m.ref:
                            if d == H.CP and m.mem[d][b:b + size] != m.stock[d][b:b + size]:
                                m.poke(d, b, bytes(m.stock[d][b:b + size]))
                        if blind:
                            m.read_fault_at = m.reads + 1
                    return rc
                io = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie)
                r = H.Report()
                m.arm()
                rc = lib.og_engine_run(C.byref(io), on, C.byref(r))
                assert not wrong and H.cave_ok(m.mem, m.stock, m.new), (on, k, blind, wrong)
                if rc == H.OK:
                    assert m.equals(m.new if on else m.stock), (on, k, blind)
                elif rc != H.LOST:
                    assert m.equals(m.stock if on else m.new), (on, k, blind, rc)
                m.read_fault_at = None
                assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock), "and the next put back clears it"
                n += 1
    return n


def error_then_start(job):
    """The other way round: a read fails, and the coprocessor starts again while that is being undone. At any read and any write
    from there on, the jump never goes back without its code, and its code never goes while the jump is there. One case nobody can avoid: the
    restart falls in the very write of the jump, after the last look at its code. Then the next write is the one that takes it out, within ten
    operations. It is tried on purpose in every version (24-Dec-2026: until then it was left to chance, which had never picked it)."""
    rate, on, part = job
    lib, m = W[rate]
    real_r, real_w = m._read, m._write
    to_state(m, not on)
    run(lib, m, on)
    reads, n = m.reads, 0
    words = jumps(m)
    at = {"bad": 0, "start": 0, "ops": 0, "gone": False, "race": 0, "jump": 0}
    wrong = []

    def step():
        at["ops"] += 1
        if at["ops"] == at["start"]:
            at["gone"] = True
            for d, b, size in m.ref:
                if d == H.CP and m.mem[d][b:b + size] != m.stock[d][b:b + size]:
                    m.poke(d, b, bytes(m.stock[d][b:b + size]))

    def r(c, dom, a, out, ln):
        step()
        return H.IO if at["ops"] == at["bad"] else real_r(c, dom, a, out, ln)

    def w(c, dom, a, data, ln):
        step()
        rc = real_w(c, dom, a, data, ln)
        alone = [j for j in words if m.mem[H.CP][j:j + 4] == m.new[H.CP][j:j + 4]] if H.caves(m.mem) != H.caves(m.new) else []
        if at["race"] and (alone or at["ops"] - at["race"] > 10):
            wrong.append((on, dict(at), hex(a), "it stayed"))
        at["race"] = 0
        if alone == [a] and dom == H.CP and at["ops"] == at["start"]:
            at["race"] = at["ops"]
            raced.append(a)
        elif dom == H.CP and alone:
            wrong.append((on, dict(at), hex(a)))
        if on and dom == H.CP and a in words and C.string_at(data, 4) == bytes(m.new[H.CP][a:a + 4]):
            at["jump"] = at["ops"]
        return rc
    raced = []
    rnd = random.Random(part)
    total = reads + m.writes
    io = H.Io(None, H.Io.RD(r), H.Io.RD(w), m.io.in_movie)
    picks = []
    if on:                                                     # where the last jump goes in, without any failure: the restart falls there
        to_state(m, 0)
        m.arm()
        assert lib.og_engine_run(C.byref(io), 1, C.byref(H.Report())) == H.OK and at["jump"] and not wrong
        picks = [(0, at["jump"]), (at["jump"] - 8, at["jump"])]   # in c300 the second falls in the last look, which is longer there: no jump at all
    for i in range(220):
        to_state(m, not on)
        bad = rnd.randrange(total // 2, total + 1)
        start = bad + rnd.choice((1, 2, 3, 5, 8, 13, rnd.randrange(1, total)))
        if i < len(picks):
            bad, start = picks[i]
        at.update(bad=bad, start=start, ops=0, gone=False, race=0)
        m.arm()
        rep = H.Report()
        rc = lib.og_engine_run(C.byref(io), on, C.byref(rep))
        assert not wrong and H.cave_ok(m.mem, m.stock, m.new), (wrong, dict(at))
        if not at["gone"] and rc != H.OK:
            assert m.equals(m.stock if on else m.new), dict(at)
        assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock), "and the next put back clears it"
        n += 1
    assert not on or raced, "the restart in the very write of the jump was not tried"
    return n


def jump_that_stays(rate):
    """The jump goes in, and then nothing can be read or written for a while: its code is not taken from under it."""
    lib, m = W[rate]
    n = 0
    real_r, real_w = m._read, m._write
    for jump, fails in ((j, f) for j in jumps(m) for f in range(1, 40)):
        m.reset()
        left = [None]

        def broken():
            if not left[0]:
                return False
            left[0] -= 1
            return True

        def w(c, dom, a, data, ln):
            if broken():
                return H.IO
            rc = real_w(c, dom, a, data, ln)
            if left[0] is None and dom == H.CP and a == jump:
                left[0] = fails
            return rc
        io = H.Io(None, H.Io.RD(lambda c, dom, a, out, ln: H.IO if broken() else real_r(c, dom, a, out, ln)), H.Io.RD(w), m.io.in_movie)
        rep = H.Report()
        m.arm()
        rc = lib.og_engine_run(C.byref(io), 1, C.byref(rep))
        if m.mem[H.CP][jump:jump + 4] == m.new[H.CP][jump:jump + 4]:
            assert H.caves(m.mem) == H.caves(m.new) and rc == H.LOST, (fails, rc)
        assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock), fails
        n += 1
    return n


def note_first(rate):
    """The crash note: asked for once, before the first write and after everything was looked at; without it nothing is written."""
    lib, m = W[rate]
    for on in (1, 0):
        for answer in (H.OK, -1):
            to_state(m, not on)
            before, calls = m.snapshot(), []
            m.arm()
            io = H.Io(None, m.io.read, m.io.write, m.io.in_movie, H.Io.MV(lambda _c: calls.append(m.writes) or answer))
            rep = H.Report()
            rc = lib.og_engine_run(C.byref(io), on, C.byref(rep))
            assert calls == [0] and (rc == H.OK if answer == H.OK else rc == H.NOTE and m.same_as(before) and not m.writes), (on, answer, rc)
            calls.clear()
            if rc == H.OK:
                assert lib.og_engine_run(C.byref(io), on, C.byref(rep)) == H.OK and not calls, "nothing to write, no note"
    to_state(m, 1)
    flag = m.mem[H.CP][H.PARENT_FILM + 2]
    m.mem[H.CP][H.PARENT_FILM + 2] = flag | 1                 # a plane in use
    calls.clear()
    rc = lib.og_engine_run(C.byref(io), 0, C.byref(rep))
    m.mem[H.CP][H.PARENT_FILM + 2] = flag
    assert rc == H.IN_MOVIE and not calls, "and none if it may not write"
    return True


def short_visit(rate):
    """Movie mode for a moment while it only looks: it is noticed wherever it falls, so that the owner can be told."""
    lib, m = W[rate]
    for on in (0, 1):
        to_state(m, not on)
        m.arm()
        run(lib, m, on)
        asks = m.asks
        noted = [0]                                            # the question after which the crash note is asked for
        top = 400 if rate in H.ALL else 300                   # it looks at more places before the first write
        for at in [0, *range(1, top), *range(top, asks, 16)]:
            to_state(m, not on)
            left, notes, since, wrong = [0], [], [0], []

            def visit(_c):
                left[0] += 1
                since[0] = 0
                return int(left[0] == at)                      # one answer only: it is in photo mode again at the next
            def note(_c):
                notes.append(left[0])
                wrong.append(since[0])
                return H.OK

            def read(*a):
                since[0] += 1
                return m.io.read(*a)
            io = H.Io(None, type(m.io.read)(read), m.io.write, H.Io.MV(visit), H.Io.MV(note))
            rep = H.Report()
            m.arm()
            rc = lib.og_engine_run(C.byref(io), on, C.byref(rep))
            assert not any(wrong), "the mode is asked right before the note, with nothing read in between"
            if not at:
                assert rc == H.OK and len(notes) == 1 and 200 < notes[0] < top - 1 < asks, (rc, notes, asks)
                noted = notes
                continue
            assert rc == (H.HALF if m.writes else H.IN_MOVIE) and (at > noted[0] + 1) == bool(m.writes), (on, at, rc, asks)
            assert notes == ([] if at <= noted[0] else noted), "no note on the flash if it was already filming, or going off"
    return True


def list_of_modes(rate):
    """Another order of the camera's own list of modes, one mode missing, or the list ending in the middle: refused, and not one write."""
    lib, m = W[rate]
    at = sorted(H.records(rate))
    ids = {i: H.MODES_AT[i] for i in at}
    n = 0
    changes = [{i: 0x777} for i in at] + [{a: ids[b], b: ids[a]} for a in at for b in at if a < b]
    for on in (1, 0):
        for change in changes:
            to_state(m, not on)
            for i, v in change.items():
                m.poke(H.CP, H.IDS + 4 * i, v.to_bytes(4, "little"))
            rc, _ = run(lib, m, on)
            assert (rc, m.writes) == (H.FOREIGN, 0), (rate, on, change, rc)
            n += 1
        for count in at:
            to_state(m, not on)
            m.poke(H.CP, H.OBJ + 4, count.to_bytes(4, "little"))
            rc, _ = run(lib, m, on)
            assert (rc, m.writes) == (H.FOREIGN, 0), (rate, on, count, rc)
            n += 1
    m.reset()
    return n


def every_record(rate):
    """Each stored record left as in the factory, or as in open gate, by itself: seen by the check, and mended both ways."""
    lib, m = W[rate]
    base = int(H.design("ogh2816_zv_v1")["records_base"], 16)
    for i in H.records(rate):
        a = base + 0x170 * i
        for on, other in ((1, m.stock), (0, m.new)):
            to_state(m, on)
            m.poke(H.CP, a, bytes(other[H.CP][a:a + 0x170]))
            rc, r = run(lib, m, on)
            assert (rc, r.written) == (H.OK, int(H.records(rate)[i]["stock"] != H.records(rate)[i]["design"])) and m.equals(m.new if on else m.stock), (rate, i, on, rc, r.written)
    m.reset()
    return len(H.records(rate))


def pixels(rate):
    """The hot pixel fix: the coprocessor must never find the changed word without the whole code behind it."""
    lib, m = W[rate]
    m.reset()
    seen = []
    real = m._write
    bad = {"a": None}

    def w(c, dom, a, data, n):
        if bad["a"] == a and bad.get("landed"):
            return H.IO                                       # cannot be undone
        rc = real(c, dom, a, data, n)
        seen.append(a)
        assert H.cave_ok(m.mem, m.stock, m.new), hex(a)
        if bad["a"] == a:
            bad["landed"] = True
            return H.IO
        return rc
    io = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie)
    go = lambda on: lib.og_engine_run(C.byref(io), on, C.byref(H.Report()))
    words, cave = jumps(m), pieces(m)
    k = len(words)
    assert k == (3 if rate in H.ASIDE else 1) and len(cave) == (16 if rate in H.ALL else 9 if rate == "c300" else 6)
    assert go(1) == H.OK and seen[-len(cave) - k:] == cave + words, "code first, the words last of all"
    seen.clear()
    assert go(0) == H.OK and seen[:k] == words[::-1] and not set(seen) & set(cave), "the words first of all, the code stays"
    seen.clear()
    assert go(1) == H.OK and seen[-k:] == words and not set(seen) & set(cave) and m.equals(m.new), "a second apply finds the code"
    assert go(0) == H.OK
    for live in words:
        m.reset()
        bad.update(a=live, landed=False)
        assert go(1) == H.LOST and m.mem[H.CP][live:live + 4] == m.new[H.CP][live:live + 4]
        assert H.caves(m.mem) == H.caves(m.new), "if the word cannot go back, the code stays"
    m.reset()
    return True


def foreign(job):
    """One wrong byte in any place the program looks at: refused, and not a single write."""
    rate, on, part = job
    lib, m = W[rate]
    guards, sites, _ = H.table_rows(rate)
    spots = [(g[0], g[3], g[1]) for g in guards] + [(s[0], s[-1], s[1]) for s in sites]
    n = 0
    for dom, a, ln in spots[part::4]:
        to_state(m, not on)
        b = bytearray(m.mem[dom][a:a + ln])
        b[n % ln] ^= 0x5A
        m.poke(dom, a, bytes(b))
        rc, r = run(lib, m, on)
        assert (rc, m.writes) == (H.FOREIGN, 0), (rate, on, hex(a), rc, m.writes)
        n += 1
    return n


def reads(job):
    """Any single read failing: never a wrong result, never a half state."""
    rate, on, part, total = job
    lib, m = W[rate]
    n = 0
    for i in range(1 + part, total, 24):
        to_state(m, not on)
        before = m.snapshot()
        m.arm()
        m.read_fault_at = i
        rc, r = run(lib, m, on)
        left = (0x2580150,) if not on and r.raw_pending else ()                    # its last look could not be done: it stays larger for now
        assert (rc == H.OK and m.equals(m.new if on else m.stock, left)) or (rc in (H.IO, H.FOREIGN) and m.same_as(before)), (job, i, rc)
        n += 1
    return n


# ------------------------------------------------------------------ c300: the parts that every rate shares, aside and back, in movie mode

def turn(lib, m, on):
    m.arm()
    r = H.Report()
    rc = lib.og_engine_aside(C.byref(m.io), on, C.byref(r))
    assert rc == r.rc
    return rc, r


def picture(m, aside):
    """What the memory has to hold, place by place: open gate, or the same with the shared places at factory."""
    return {(d, a): bytes((m.stock if aside and H.shared(d, a) else m.new)[d][a:a + n]) for d, a, n in m.ref}


def holds(m, want):
    """And not one byte more: every place that anything wrote to is among them."""
    known = {(d, a) for d, a, _ in m.ref}
    return all((d, a) in known for d, a, _ in m.log) and all(bytes(m.mem[d][a:a + len(b)]) == b for (d, a), b in want.items())


def ready(lib, m, on):
    """Open gate as the button leaves it, and set aside if what comes next is to put it there again. The program knows which."""
    to_state(m, 1)
    if on:
        assert turn(lib, m, 0)[0] == H.OK
    else:
        assert turn(lib, m, 1)[0] == H.OK
    assert lib.og_engine_is_aside() == on
    m.log_from = len(m.log)


def aside(rate):
    """No failure: there and back from open gate, from any mixture of the shared places, and what the button does from there."""
    lib, m = W[rate]
    n = sum(H.shared(d, a) for d, a, _ in m.ref)
    assert n == 634, n                                         # 616 + 14 of the encoder side, 4 of the focus frames
    for on in (0, 1, 0, 1):
        ready(lib, m, on)
        assert holds(m, picture(m, on))
        gone = lib.og_engine_gone(C.byref(m.io))
        assert gone == 0, "set aside is no restart of the coprocessor"
        rc, r = turn(lib, m, on)
        ops = r.written
        assert rc == H.OK and holds(m, picture(m, not on)) and lib.og_engine_is_aside() == (not on), (on, rc)
        rc, r = turn(lib, m, on)
        assert (rc, r.written, m.writes) == (H.OK, 0, 0), "a second time writes nothing"
    rnd = random.Random(3)
    for k in range(40):
        ready(lib, m, k & 1)
        for d, a, ln in m.ref:
            if H.shared(d, a) and rnd.random() < (k % 10) / 9:
                m.poke(d, a, bytes((m.stock if rnd.random() < .5 else m.new)[d][a:a + ln]))
        on = k >> 1 & 1
        assert turn(lib, m, on)[0] == H.OK and holds(m, picture(m, not on)), k
    for start in (0, 1):                                       # the button, from aside: off is factory, and on again is all of it
        for on in (0, 1):
            ready(lib, m, 1)
            if start:                                          # with the coprocessor at factory, as after the power switch
                m.mem[H.CP], keep = bytearray(m.stock[H.CP]), m.mem[H.CP]
                assert lib.og_engine_gone(C.byref(m.io)) == 1, "a restart is noticed while they are aside"
            rc, r = run(lib, m, on)
            assert rc == H.OK and m.equals(m.new if on else m.stock) and not lib.og_engine_is_aside(), (start, on, rc)
            if start:
                m.mem[H.CP] = keep
    for on in (0, 1):                                          # one wrong byte in a shared place: refused, not one write. In any other: it is not looked at
        for d, a, ln in m.ref[:: 1 if on else 3]:
            ready(lib, m, on)
            b = bytearray(m.mem[d][a:a + ln])
            b[0] ^= 0x5A
            m.poke(d, a, bytes(b))
            rc, r = turn(lib, m, on)
            assert (rc, m.writes) == (H.FOREIGN, 0) if H.shared(d, a) else rc == H.OK and bytes(m.mem[d][a:a + ln]) == bytes(b), (hex(a), rc)
    m.reset()
    return ops


def aside_faults(job):
    """Every kind of failure at every write, and the mode left before every one of them: as before, or said to be a half that the next change completes."""
    rate, on, kind, part, parts = job
    lib, m = W[rate]
    n = 0
    for i in range(1 + part, 800, parts):
        ready(lib, m, on)
        before = picture(m, on)
        m.arm()
        if kind == "movie":
            m.movie_at = i
        elif kind == "read":
            m.read_fault_at = i
        else:
            m.fault, m.fault_at = kind, i
        m.asks = 0
        r = H.Report()
        rc = lib.og_engine_aside(C.byref(m.io), on, C.byref(r))
        if rc == H.OK:
            assert holds(m, picture(m, not on))
            if kind == "read" and m.reads >= i:                # a read that failed once, and was asked again
                n += 1
                continue
            break
        if kind == "movie":
            assert m.after_movie == 0 and rc == (H.HALF if r.written else H.IN_MOVIE), (job, i, rc)
            assert rc == H.HALF or holds(m, before)
            assert rc != H.HALF or lib.og_engine_is_aside(), "a half counts as aside, so that it is put right"
        else:
            assert rc == H.IO and r.lost == 0 and holds(m, before) and lib.og_engine_is_aside() == on, (job, i, rc, r.lost)
        m.movie_at = m.read_fault_at = m.fault = m.fault_at = m.bad_addr = None
        for want in ((on, not on) if n % 2 else (not on, on)):       # and either way from there
            assert turn(lib, m, want)[0] == H.OK and holds(m, picture(m, not want)), (job, i, want)
        assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock)
        n += 1
    m.reset()
    return n


def aside_lost(rate):
    """A place that takes neither the change nor the way back: said to be lost, still aside, and the button's put back mends it once it can."""
    lib, m = W[rate]
    n = 0
    for on in (0, 1):
        for d, a, ln in [x for x in m.ref if H.shared(x[0], x[1])][::25]:
            ready(lib, m, on)
            real, seen = m._write, []

            def w(c, dom, at, data, k):
                if (dom, at) == (d, a):
                    if not seen:
                        seen.append(real(c, dom, at, data, k))
                    return H.IO
                return real(c, dom, at, data, k)
            io, r = H.Io(None, m.io.read, H.Io.RD(w), m.io.in_movie), H.Report()
            m.arm()
            rc = lib.og_engine_aside(C.byref(io), on, C.byref(r))
            if not seen:
                continue                                       # it is written together with the one before it
            assert (rc, r.lost) == (H.LOST, 1) and lib.og_engine_is_aside() == 1, (on, hex(a), rc, r.lost)
            assert run(lib, m, 0)[0] == H.OK and m.equals(m.stock)
            n += 1
    m.reset()
    return n


def main():
    t0 = time.time()
    dlls = {r: str(H.build_dll("engine", ["src/og_engine.c"], r, ["-DOG_ASIDE"] if r == "c300" else ["-DOG_ASIDE", "-DOG_SETS"] if r in H.ALL else [])) for r in sys.argv[1:] or H.EVERY}
    with ProcessPoolExecutor(int(os.environ.get("OG_ENGINE_WORKERS", 6 if len(dlls) > 1 else 2)), initializer=setup, initargs=(dlls,)) as ex:
        base = {r: ex.submit(plain, r) for r in dlls}
        lostf = {r: ex.submit(lost, r) for r in dlls}
        pix = {r: ex.submit(pixels, r) for r in dlls}
        again = {r: ex.submit(started_again, r) for r in dlls}
        half = {r: ex.submit(half_written, r) for r in dlls}
        modes = {r: (ex.submit(list_of_modes, r), ex.submit(every_record, r)) for r in dlls}
        late = {r: [ex.submit(error_then_start, (r, on, p)) for on in (0, 1) for p in range(3)] for r in dlls}
        more = {r: [ex.submit(f, r) for f in (jump_that_stays, note_first, short_visit)] for r in dlls}
        counts = {r: f.result() for r, f in base.items()}
        for r, (n, w, rd, asks) in counts.items():
            print(f"PASS  {r}: {n} operations, factory -> 4224 = ArcaneLantern's designs byte for byte, and back")
            print(f"PASS  {r}: after an unrecoverable write the other {lostf[r].result()} go back and it is reported")
            assert pix[r].result()
            print(f"PASS  {r}: the hot pixel word is never in place without its code, whatever fails")
            print(f"PASS  {r}: the coprocessor starting again in the middle ({again[r].result()} ways)")
            print(f"PASS  {r}: and starting again while an error is being undone ({sum(f.result() for f in late[r])} ways)")
            assert all(f.result() for f in more[r])
            print(f"PASS  {r}: a jump that stays keeps its code; the crash note goes first, and only before a write; a short visit to movie mode is seen")
            print(f"PASS  {r}: {modes[r][1].result()} stored record(s), each by itself; another list of modes is refused ({modes[r][0].result()} ways)")
            print(f"PASS  {r}: a write left half done is refused by an apply and cleared by a put back ({half[r].result()} ways)")
        ff = {}
        if "c300" in dlls:
            one, two = ex.submit(aside, "c300"), ex.submit(aside_lost, "c300")
            many = {k: [ex.submit(aside_faults, ("c300", on, k, p, 6)) for on in (0, 1) for p in range(6)] for k in ("fail", "half", "lie", "stuck", "movie", "read")}
            print(f"PASS  c300: the shared parts aside and back, {one.result()} operations, from any mixture; the button from there; the restart noticed")
            for k, f in many.items():
                got = [x.result() for x in f]
                assert min(got) > 20, (k, got)
                print(f"PASS  c300: aside and back with '{k}' at every place: {sum(got)} cases")
            print(f"PASS  c300: a place that cannot go back is said to be lost ({two.result()} ways)")
        for r, (n, w, rd, asks) in counts.items():
            for on in (1, 0):
                for kind in ("fail", "half", "lie", "stuck", "movie"):
                    top = (asks if kind == "movie" else w) + 1
                    for a in range(1, top, 64):
                        ff[ex.submit(faults, (r, on, kind, a, min(a + 64, top), False))] = (r, kind)
                for a in range(0, 400, 64):
                    ff[ex.submit(faults, (r, on, "fail, then movie", a, min(a + 64, 400), False))] = (r, "fail, then movie")
                for a in range(1, w // 2, 64):
                    ff[ex.submit(faults, (r, on, "half", a, a + 64, True))] = (r, "half, mixed start")
                for p in range(4):
                    ff[ex.submit(foreign, (r, on, p))] = (r, "foreign")
                    ff[ex.submit(reads, (r, on, p * 6, rd))] = (r, "read")
        tot = {}
        for f, k in ff.items():
            tot[k] = tot.get(k, 0) + f.result()
    for (r, kind), n in sorted(tot.items()):
        print(f"PASS  {r}: {n} cases, {kind}")
    print(f"{sum(tot.values())} failure cases, {time.time() - t0:.0f} s")


if __name__ == "__main__":
    sys.exit(main())
