# SPDX-License-Identifier: GPL-3.0-or-later
"""The one program, t300: what the tables of c300, p96 and p100n do, put together, for a camera set to NTSC or to PAL (the author's notes).

It adds up the tables of those three, which are made and checked by gen_4224.generate(), and says of each place when it changes:

- base: with open gate on, always. The sensor at 24, 25, 30, 50 and 60p, the memory, and the code that answers by the sensor's mode.
- file: the encoder side, which has three forms: the factory's, that of 4224 x 2816 and that of 3840 x 2560. S&Q at 60 and S&Q at 120 use the same
  entries of the encoder, one at each size, so the program changes them when the sensor goes from one to the other.
- fast: the sensor's two modes of 4K at 100 and 120, with 2560 rows, and the size that goes with them. In PAL, always. In NTSC, only while the dial is
  at S&Q: there 120 becomes 95.904, and movie at 120p stays the factory's.
- fast, NTSC only: the clocks, and the driver's limit.

What is new here, besides putting them together:

- The stored records of 0x820 and 0x2820 for PAL (designs/ogh2816_pal_v1.json), and the encoder's entries of 50p, 25p and S&Q in PAL at 4224 x 2816. They are the
  twins of the ones of 59.94p, 29.97p and 23.98p, with the same factory bytes, and change the same way.
- The entries of movie at 119.88p at 3840 x 2560. Turning the dial from S&Q at 120 to movie at 120p leaves the sensor as it is for a moment. A
  recording started in that moment finds an entry, and the camera goes on.
- One word of code where the camera works out the frame in which to change clocks (EXACT).
- The code that picks one of the two hot pixel fixes (src/og_which_fix.s)."""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_4224 as G  # noqa: E402

need = G.need
BASE, FAST, FAST_NTSC, FILE = 0, 1, 2, 3                       # when a place changes: what the program calls its group
MODES = (0x820, 0x2820, 0x8C0, 0x28C0, 0x7E0, 0x7E2)
H264, HEVC = 0x3A4FA0, 0x3A51A0                                # the profile of descriptor n is at one of these + 0x100 n: H.264 below 380

# The entry of NTSC, its twin of PAL and the key of the twin's profile. They were matched by codec, quality and colour in the tables read from the
# owner's camera, and differ in the code of the rate and, in S&Q, in the capture rate: 100 in place of 120.
TWINS = ((3, 28, 102802), (24, 37, 102401), (38, 39, 102403), (70, 71, 102405), (72, 73, 102407), (80, 81, 102808), (82, 83, 102810),          # movie at 50p
         (380, 381, 101503), (407, 409, 101801), (419, 420, 101515), (453, 454, 101821), (530, 531, 101517), (548, 549, 101805),
         (108, 109, 105201), (112, 113, 105205), (115, 116, 105208),                                                                    # XAVC S-I, 50p and 25p
         (50, 27, 102801), (121, 122, 102412), (130, 131, 105214), (398, 399, 101519), (411, 412, 101815), (426, 427, 101521), (451, 452, 101819),
         (536, 537, 101523), (552, 553, 101817),                                                                                         # S&Q in a file of 50p
         (51, 52, 102901), (54, 55, 102903), (123, 124, 102505), (134, 135, 105218), (389, 388, 101909), (400, 406, 101615), (460, 459, 101613),
         (491, 490, 101913), (516, 515, 101911), (525, 547, 101617))                                                                   # and in one of 25p
# Movie at 119.88p: descriptor, key and level byte. As in P100 of gen_4224.py, which are those of 100p
MOVIE_120 = ((25, 102700, 60), (46, 102702, 60), (48, 102704, 60), (142, 102413, 60), (385, 101810, 156), (390, 102110, 156), (401, 101510, 156),
             (421, 101808, 156), (423, 102108, 156), (436, 101508, 156), (532, 101812, 156), (534, 102112, 156), (554, 101512, 156))

# Where the camera works out the frame in which it goes from one of its two clocks of the system to the other (0x673f5e; the author's notes). It does it for
# rate number 3, 23.98p, whether it is the one before or the one after, and for no other: with 120 at 95.904 there is a second number that uses that
# clock, 4. "Is it 3?" becomes "is it 3 or more?", twice. Number 5, 239.76 in HD, is the only other one in NTSC that is not below 3: from it to one of
# the two, the change comes four frames later than it would.
EXACT = [(0x674018, "01d1", "01d3"), (0x674022, "0cd1", "0cd3")]
EXACT_BESIDE = [(0x674014, "e0690328"), (0x67401A, "142503e0206a0328"), (0x674024, "1025")]


def owner(a: int) -> int | None:
    """The descriptor that a place of the encoder's tables belongs to, itself or its profile. None: every rate shares it."""
    if G.DESC <= a < G.DESC + G.DESC_STEP * G.DESC_COUNT:
        return (a - G.DESC) // G.DESC_STEP
    for first, lo, hi in ((H264, 0, 380), (HEVC, 380, G.DESC_COUNT)):
        n = (a - first) // 0x100
        if lo <= n < hi:
            return n
    return None


def twins() -> list[tuple]:
    """The entries of PAL at 4224 x 2816, as rows like parse_mp's: those of their twins, moved."""
    rows: dict[int, list] = {}
    for r in G.file_60(at_4224=True) + G.file_sq() + G.file_more()["mp_av"]:
        if owner(r[0]) is not None:
            rows.setdefault(owner(r[0]), []).append(r)
    out = []
    for n, to, key in TWINS:
        need((n < 380) == (to < 380) and n in rows, f"{n} and {to}: not twins")
        d = G.DESC + G.DESC_STEP * n
        for off, ln, kind, o, w in rows[n]:
            if d <= off < d + G.DESC_STEP:
                if off == d + 0x30:
                    need(kind == 0 and ln == 4, f"{n}: the key")
                    continue
                need(not off <= d + 0x10 < off + ln and not off <= d + 0x0C < off + ln, f"{n}: a guard on what tells it from its twin")
                off += G.DESC_STEP * (to - n)
            else:
                off += 0x100 * (to - n)
            out.append((off, ln, kind, o, w))
        out.append((G.DESC + G.DESC_STEP * to + 0x30, 4, 0, struct.pack("<I", key), b""))
    return out


def as_bytes(rows) -> tuple[dict, dict]:
    """{address: (factory, new)} of the rows that change something, and {address: byte} of those that only have to be there."""
    new, there = {}, {}
    for off, n, kind, o, w in rows:
        for i in range(n):
            if kind:
                need(new.get(off + i, (o[i], w[i])) == (o[i], w[i]), f"{off + i:#x}: two new values")
                new[off + i] = (o[i], w[i])
            else:
                need(there.get(off + i, o[i]) == o[i], f"{off + i:#x}: two factory values")
                there[off + i] = o[i]
    return new, there


def file_side(c: dict):
    """The encoder side and the recorder's library: ({(dom, address): (factory, at 4224, at 2560)}, {(dom, address): byte that has to be there})."""
    wide = {G.DOM_AVCAM: [(a, len(o), 1, o, w) for s, dom, a, o, w in c["sites"] if s == G.STEP_FILE and dom == G.DOM_AVCAM] + twins(),
            G.DOM_LIBMPR: [(a, len(o), 1, o, w) for s, dom, a, o, w in c["sites"] if s == G.STEP_FILE and dom == G.DOM_LIBMPR]}
    pal, slow, ntsc, movie = G.file_100(), G.file_quick_100(), G.file_quick_100(G.QUICK_120, 120), G.file_quick_100(MOVIE_120, 0)
    small = {G.DOM_AVCAM: pal["mp_av"] + slow["mp_av"] + ntsc["mp_av"] + movie["mp_av"], G.DOM_LIBMPR: pal["mp_lm"] + slow["mp_lm"]}
    fast = {n for n, *_ in (*G.P100, *G.QUICK_100, *G.QUICK_120, *MOVIE_120)}
    out, there = {}, {}
    for dom in wide:
        (a, ga), (b, gb) = as_bytes(wide[dom]), as_bytes(small[dom])
        for x in {*a, *b}:
            old = (a.get(x) or b[x])[0]
            need((b.get(x) or a[x])[0] == old, f"{x:#x}: two factory values")
            at_4224 = a[x][1] if x in a else old
            keeps = dom == G.DOM_AVCAM and owner(x) is not None and owner(x) not in fast       # an entry of the slower rates: nobody asks for it at 2560
            out[dom, x] = (old, at_4224, at_4224 if keeps else b[x][1] if x in b else old)
        for g in (ga, gb):
            for x, v in g.items():
                need(there.get((dom, x), v) == v, f"{x:#x}: two factory values")
                there[dom, x] = v
    return out, there


def which_fix():
    """The code that picks the hot pixel fix by the mode: (address, code, the word that goes to it)."""
    j = json.loads((G.ROOT / "src/og_which_fix.json").read_text(encoding="utf8"))
    need(j["source_sha256"] == hashlib.sha256((G.ROOT / j["source"]).read_bytes().replace(b"\r\n", b"\n")).hexdigest(), "og_which_fix.json is not that of its source: run tools/cave_which.py")
    at, code, word = int(j["cave"], 16), bytes.fromhex(j["bytes"]), bytes.fromhex(j["commit_bytes"])
    need(int(j["commit_at"], 16) == 0x8C1BB8 and G.branch_target(0x8C1BB8, word) == (at, False) and len(code) == 24, "which_fix: the word does not go to it")
    need([G.branch_target(at + i, code[i:i + 4]) for i in (14, 18)] == [(0xC0FE00, False), (0xC0FF40, False)], "which_fix: it does not go to the two fixes")
    need(G.CP_CODE[0] <= at - 16 and at + len(code) + 16 <= 0xC0FF30, "which_fix: no room")
    return at, code, word


def stored(c: dict, n: dict, p: dict):
    """The six stored records of each system: offsets, and for NTSC and PAL [(factory, new)], None for the ones that the system does not use."""
    j = json.loads((G.ROOT / "designs/ogh2816_pal_v1.json").read_text(encoding="utf8"))
    need(j["design"] == "ogh2816_pal_v1" and j["build"] == "zve1_202" and [int(x, 16) for x in j["record_offsets"]] == c["offs"], "the stored records of PAL: other offsets")
    ref = json.loads((G.LIBS / "zv_reference.json").read_text(encoding="utf8"))
    order = [int(x, 16) for x in ref["mode_ids"]]
    need(tuple(order[order.index(MODES[0]):][:6]) == MODES, "the six stored records do not follow one another in the camera's list")
    h, full = bytes.fromhex, lambda name, m: json.loads((G.ROOT / f"designs/{name}.json").read_text(encoding="utf8"))["stored_records"][hex(m)]
    offs = sorted({*c["offs"], *n["offs"], *p["offs"]})
    whole = {"NTSC": {m: h(G.design("ogh2816_zv_30_v1")["stored_records"][hex(m)]["stock"]) for m in MODES[:4]} | {m: h(full("ogh2560_96_ntsc_v1", m)["stock"]) for m in MODES[4:]},
             "PAL": {m: h(full("ogh2816_pal_v1", m)["stock"]) for m in MODES[:2]} | {m: h(full("ogh2560_100_pal_v3", m)["stock"]) for m in MODES[4:]}}
    changed = {"NTSC": [(c["offs"], r) for r in c["records"]] + [(n["offs"], r) for r in n["records"] if r[0] in MODES[4:]],
               "PAL": [(c["offs"], (m, bytes(whole["PAL"][m][o] for o in c["offs"]), bytes(h(full("ogh2816_pal_v1", m)["design"])[o] for o in c["offs"]))) for m in MODES[:2]] +
                      [(p["offs"], r) for r in p["records"]]}
    out = {}
    for system, recs in changed.items():
        rows = dict.fromkeys(MODES)
        for have, (m, o, w) in recs:
            old = bytearray(whole[system][m])
            need(bytes(old[i] for i in have) == o and rows[m] is None, f"stored record {m:#x}, {system}: factory bytes")
            new = bytearray(old)
            for i, x in zip(have, w):
                new[i] = x
            rows[m] = bytes(old[i] for i in offs), bytes(new[i] for i in offs)
        out[system] = [rows[m] for m in MODES]
    need(all(out["NTSC"]) and [m for m, r in zip(MODES, out["PAL"]) if r is None] == [0x8C0, 0x28C0], "stored records: not the ones of each system")
    need(all(a[0] != b[0] for a, b in zip(out["NTSC"], out["PAL"]) if b), "stored records: NTSC and PAL cannot be told apart")
    return offs, out


def pieces(places: dict[tuple, tuple], most: int) -> list[tuple]:
    """{(dom, address): (byte of each form)} as runs: [(dom, address, [bytes of each form])]."""
    out = []
    for (dom, a), v in sorted(places.items()):
        if out and out[-1][0] == dom and out[-1][1] + len(out[-1][2]) == a and len(out[-1][2]) < most:
            out[-1][2].append(v)
        else:
            out.append((dom, a, [v]))
    return [(dom, a, [bytes(x) for x in zip(*vs)]) for dom, a, vs in out]


def generate(out: Path) -> dict:
    parts: dict[str, dict] = {r: {} for r in ("4224", "96", "100")}
    for r, x in parts.items():
        G.generate(r, out, collect=x)
    c, n, p = parts.values()
    of = lambda v, *steps: {s[1:] for s in v["sites"] if s[0] in steps}
    sites, guards = [], {}                                     # (step, group, dom, address, [factory, at 4224, at 2560])

    def add(step, group, dom, a, old, new, small=None):
        sites.append((step, group, dom, a, [old, new, small or new]))

    def there(dom, a, b):
        for i, x in enumerate(b):
            need(guards.get((dom, a + i), x) == x, f"two different guards at {a + i:#x}")
            guards[dom, a + i] = x

    # base: what c300 changes and is not the encoder side
    for step in (G.STEP_PLANES, G.STEP_SENSOR, G.STEP_CAVE):
        for s in of(c, step):
            add(step, BASE, *s)
    for s in of(c, G.STEP_SCREEN):
        add(G.STEP_SCREEN, FILE, *s)                           # the focus frames: the same at both sizes
    need(not of(c, G.STEP_SIZE) and of(c, G.STEP_SENSOR) <= of(n, G.STEP_SENSOR), "c300's sensor side is not in p96's")
    # fast: what p96 and p100n change in the two modes of 100 and 120. All of it is the same in both but the rows of the timing, one set for 59.94 Hz and
    # another for 50 Hz, in places of their own: each system uses its own, as with the rows of 4224. And p96's clocks
    split = lambda ss: {(dom, a + i, o[i:i + 1], w[i:i + 1]) for dom, a, o, w in ss for i in range(len(o)) if o[i] != w[i]}
    own = split((G.DOM_CP, a, o, w) for part in (G.clocks_96(), G.kinds_96()) for a, o, w in part[0])
    side = [split(of(v, G.STEP_SENSOR) - of(c, G.STEP_SENSOR)) for v in (n, p)]
    need(own <= side[0], "the clocks of 95.904 are not in p96")
    side[0] -= own
    alone = [{x[1] for x in side[k] - side[1 - k]} for k in (0, 1)]
    need(all(a and all(lo <= x < lo + 0x30 for x in a) for a, lo in zip(alone, (0xDCD034, 0xDCD3DC))), "p96 and p100n differ in more than the rows of the timing")
    fast = {(dom, a, o, w) for dom, a, (o, w) in pieces({(dom, a): (o[0], w[0]) for dom, a, o, w in side[0] | side[1]}, G.MAX_RUN)}
    own = {(dom, a, o, w) for dom, a, (o, w) in pieces({(dom, a): (o[0], w[0]) for dom, a, o, w in own}, G.MAX_RUN)}
    words = {s for s in of(n, G.STEP_SIZE, G.STEP_SCREEN) if s[1] in (G.BY_MODE_SIZE, G.BY_MODE_FIT)}
    need(len(words) == 2 and of(n, G.STEP_SIZE, G.STEP_SCREEN) == of(p, G.STEP_SIZE, G.STEP_SCREEN) == words | of(c, G.STEP_SCREEN), "the size and the screen")
    limit = {s for s in of(n, G.STEP_FILE) if s[1] == G.ENC_LIMIT}
    need(len(limit) == 1, "the driver's limit")
    for s in fast | words:
        add(G.STEP_SENSOR, FAST, *s)
    for s in own | limit | {(G.DOM_CP, a, bytes.fromhex(o), bytes.fromhex(w)) for a, o, w in EXACT}:
        add(G.STEP_SENSOR, FAST_NTSC, *s)
    for a, b in EXACT_BESIDE:
        there(G.DOM_CP, a, bytes.fromhex(b))
    # the encoder side, in its three forms
    places, beside = file_side(c)
    for (dom, a), x in beside.items():
        there(dom, a, bytes([x]))
    for dom, a, (o, wide, small) in pieces(places, G.MAX_RUN):
        need(o != wide or o != small, f"{a:#x}: nothing changes")
        add(G.STEP_FILE, FILE, dom, a, o, wide, small)
    # both hot pixel fixes, what picks one of them, and the three words that go to code of ours
    for s in of(p, G.STEP_CAVE):
        add(G.STEP_CAVE, BASE, *s)
    at, code, word = which_fix()
    for a, b in ((at - 16, bytes(16)), (at + len(code), bytes(16))):
        there(G.DOM_CP, a, b)
    add(G.STEP_CAVE, BASE, G.DOM_CP, at, bytes(len(code)), code)
    for dom, a, o, w in of(c, G.STEP_PIXELS):
        add(G.STEP_PIXELS, BASE, dom, a, o, word if a == 0x8C1BB8 else w)
    # what has to be there and nobody changes. What one version only looks at and another one changes is looked at by the change itself
    for v in (c, n, p):
        for (dom, a), b in v["guards"].items():
            there(dom, a, b)
    seen: dict[tuple, int] = {}
    for step, group, dom, a, forms in sites:
        need(len({len(f) for f in forms}) == 1 and 1 <= len(forms[0]) <= G.MAX_RUN and set(forms) != {forms[0]}, f"site {a:#x}: its forms")
        for i, x in enumerate(forms[0]):
            need((dom, a + i) not in seen, f"two sites at {a + i:#x}")
            seen[dom, a + i] = x
    for k in [k for k in guards if k in seen]:
        need(guards.pop(k) == seen[k], f"{k[1]:#x}: a guard and a site do not agree")
    held = pieces({k: (x,) for k, x in guards.items()}, 16)
    offs, recs = stored(c, n, p)

    out.mkdir(parents=True, exist_ok=True)
    sites.sort(key=lambda s: (s[0], s[2], s[3]))
    pool, where = bytearray(), {}

    def put(b: bytes) -> int:
        if b not in where:
            k = pool.find(b)
            where[b] = k if k >= 0 else len(pool)
            if k < 0:
                pool.extend(b)
        return where[b]

    grow = [(dom, len(b), put(b), a) for dom, a, (b,) in held]
    srow = [(dom, len(f[0]), step, group, *(put(x) for x in f), a) for step, group, dom, a, f in sites]
    need(len(pool) <= 1 << 14 and all(a < 1 << 26 for *_, a in srow), "a site does not fit in 12 bytes")
    hx = G.hx
    head = "/* Generated by tools/gen_all.py (4224 x 2816, and 3840 x 2560 at 100 and 95.9). Do not edit. */"
    L = [head, "#ifndef OG_SITES_H", "#define OG_SITES_H", "#include <stdint.h>", "#ifndef OG_SETS", '#error "these tables are for a program built with -DOG_SETS"', "#endif", "",
         "enum { DOM_CP = 0, DOM_AVCAM = 2, DOM_LIBMPR = 3 };",
         "enum { " + ", ".join(f"STEP_{x.upper()} = {i}" for i, x in G.STEP_NAMES.items()) + f", STEP_COUNT = {len(G.STEP_NAMES)} }};",
         f"enum {{ GRP_BASE = {BASE}, GRP_FAST = {FAST}, GRP_FAST_NTSC = {FAST_NTSC}, GRP_FILE = {FILE} }};     /* when it changes: tools/gen_all.py */",
         f"#define OG_GUARD_COUNT {len(grow)}u", f"#define OG_SITE_COUNT  {len(srow)}u", f"#define OG_MAX_RUN     {G.MAX_RUN}u", "",
         "struct og_guard { uint8_t dom; uint8_t len; uint16_t off; uint32_t addr; };",
         "/* old: the factory's bytes; a: ours, in the encoder side those of 4224 x 2816; b: there, those of 3840 x 2560 */",
         "struct og_site  { uint32_t addr : 26, len : 6, dom : 2, step : 3, grp : 3, old_off : 14, a_off : 14, b_off : 14; };", "",
         f"static const uint8_t OG_POOL[{len(pool)}] = {{"]
    L += ["    " + hx(bytes(pool[i:i + 16])) + "," for i in range(0, len(pool), 16)]
    L += ["};", "", "static const struct og_guard OG_GUARDS[OG_GUARD_COUNT] = {"]
    L += [f"    {{ {dom}, {ln}, {o}u, 0x{a:08x}u }}," for dom, ln, o, a in grow]
    L += ["};", "", "static const struct og_site OG_SITES[OG_SITE_COUNT] = {"]
    L += [f"    {{ 0x{a:07x}u, {ln}, {dom}, {st}, {gr}, {o}, {w}, {s} }}," for dom, ln, st, gr, o, w, s, a in srow]
    L += ["};", "#endif", ""]
    (out / "og_sites.h").write_text("\n".join(L), encoding="utf8", newline="\n")

    none = bytes(len(offs))
    table = lambda k: ["    { " + ", ".join("{ " + hx(r[k] if r else none) + " }" for r in recs[s]) + " }," for s in ("NTSC", "PAL")]
    used = [sum(1 << i for i, r in enumerate(recs[s]) if r) for s in ("NTSC", "PAL")]
    R = [head, "#ifndef OG_L5_RECORDS_H", "#define OG_L5_RECORDS_H", "#include <stdint.h>",
         "#define L5_IMAGER        0x017f1f64u", "#define L5_CTRL_DRVPARAM 0x684u", "#define L5_REC           0x170u",
         "#define L5_CP_LO         0x00108000u", "#define L5_CP_HI         0x10000000u",
         f"#define REC_COUNT {len(MODES)}u     /* one after the other in the camera's list, in this order */",
         "#define REC_FAST  4u     /* from this one on they are those of 100 and 120 */",
         "static const uint32_t rec_modes[REC_COUNT] = { " + ", ".join(f"0x{m:x}u" for m in MODES) + " };", f"#define REC_BYTES {len(offs)}u",
         "#define OG_REGIONS 2u    /* what the camera is set to: 0 NTSC, 1 PAL */",
         f"static const uint8_t rec_used[OG_REGIONS] = {{ {', '.join(hex(u) for u in used)} }};     /* a bit for each one that is changed there */",
         "static const uint16_t rec_offs[REC_BYTES] = { " + ", ".join(hex(o) for o in offs) + " };",
         "static const uint8_t rec_stock[OG_REGIONS][REC_COUNT][REC_BYTES] = {", *table(0), "};",
         "static const uint8_t rec_new[OG_REGIONS][REC_COUNT][REC_BYTES] = {", *table(1), "};", "#endif", ""]
    (out / "og_l5_records.h").write_text("\n".join(R), encoding="utf8", newline="\n")
    other = out.parent / G.FOLDERS["4224"]                  # the raw buffer and what is of the camera: c300's, which are written before
    (out / "og_dmmwb.h").write_text((other / "og_dmmwb.h").read_text(encoding="utf8"), encoding="utf8", newline="\n")
    bc = (other / "body_config.h").read_text(encoding="utf8")
    for old, new in (('"4224x2816 24-60p, 16:9 otherwise"', '"4224x2816, 2560 at 100 and 95.9"'), ('"OPEN GATE 4224"', '"OPEN GATE 4224"\n#define OG_ON_SCREEN_96         "OPEN GATE 2560 96"\n#define OG_ON_SCREEN_100        "OPEN GATE 2560 100"')):
        need(bc.count(old) == 1, "body_config.h of c300")
        bc = bc.replace(old, new)
    (out / "body_config.h").write_text(bc, encoding="utf8", newline="\n")
    names = {BASE: "base", FAST: "fast", FAST_NTSC: "fast_ntsc", FILE: "file"}
    res = {"rate": "all", "guards": len(grow), "sites": len(srow), "pool": len(pool), "record_bytes": len(offs),
           "sites_per_group": {v: sum(s[1] == k for s in sites) for k, v in names.items()},
           "sites_per_step": {G.STEP_NAMES[i]: sum(s[0] == i for s in sites) for i in range(1, len(G.STEP_NAMES))}}
    (out / "tables.json").write_text(json.dumps(res, indent=1), encoding="utf8", newline="\n")
    return res
