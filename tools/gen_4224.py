#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tables of what the program changes, from ArcaneLantern's, Maximapple's and OpenGate Studio's own files (GPL v3), and from the design files of designs/.

Every byte that is changed goes in with the factory byte it replaces, and with bytes around it that have to be there: with one that is not the expected
one, the program does nothing. Whatever two of those projects say of the same place has to agree, or this stops.

There are three sets of tables, and tools/gen_all.py puts them together in the one program that there is here, t300:

- "4224" (c300): 4224 x 2816 at 23.98, 29.97 and 59.94p and in S&Q at 60. In XAVC S, HS and S-I. The size of the 4K picture and the rear screen's fit
  are not changed as data: a small piece of code in the coprocessor answers by the sensor's mode (by_mode(), src/og_by_mode.s), so 4K at 120p and HD
  stay 16:9.
- "96" (p96): 3840 x 2560 in S&Q at 120, for a camera set to NTSC. The sensor and the camera's clock go at 95.904 (sensor_100(), clocks_96(), kinds_96()).
- "100" (p100n): 3840 x 2560 at 100p and in S&Q at 100, for a camera set to PAL.

The sensor side of the last two is in designs/: the two modes of 4K at 100 and 120, 0x7e0 and 0x7e2, with 2560 rows in place of 2160. There, the stored
records have only the bytes that are changed; every other byte is written as 00.

Usage: gen_4224.py --rate 4224 | all   [--out build/t300]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AL = ROOT / "upstream" / "arcanelantern"
DESIGNS, HELPER, LIBS = AL / "designs", AL / "helper", AL / "helper_zv"
P30 = ROOT / "upstream" / "maximapple_og30p"
P60 = ROOT / "upstream" / "maximapple_og60p"
STUDIO = ROOT / "upstream" / "studio_repo" / "persistent" / "zve1_202" / "build"

DOM_CP, DOM_AVCAM, DOM_LIBMPR = 0, 2, 3
STEP_PLANES, STEP_SENSOR, STEP_SIZE, STEP_FILE, STEP_SCREEN, STEP_CAVE, STEP_PIXELS = 1, 2, 3, 4, 5, 6, 7
STEP_NAMES = {0: "raw", 1: "planes", 2: "sensor", 3: "size", 4: "file", 5: "screen", 6: "cave", 7: "pixels"}
# The only part of the coprocessor's program that it may run. OpenGate Studio keeps the hot pixel code at 0xc44500, outside it.
CP_CODE = (0x128000, 0xC10000)
TIMING_59 = 0xDCCEE4                                           # the 59.94 Hz table: one row of 24 bytes per mode, in the order of the camera's list
# bytes of a stored record that follow from the timing: those that differ between the 50 Hz and the 59.94 Hz one of the same mode, 0x820
TIMED = {0x2C, 0x2D, 0x31, 0x32, 0x38, 0x39, 0x3D, 0x3E, 0xB0, 0xB4, 0xBC, 0xBD, 0xC6, 0xC7, 0xC8, 0xC9, 0xD0, 0xD1, 0xD2, 0xE8, 0xE9, 0xEC, 0xED,
         0xF0, 0xF1, 0xF4, 0xF8, 0x11C, 0x120, 0x128, 0x132, 0x133, 0x134, 0x135, 0x13C, 0x13D, 0x13E, 0x154, 0x158, 0x159, 0x15C, 0x15D}
MAX_RUN = 32

RATES = {
    "4224": {"step": "WR19+Y19", "design": "ogfile4224r300_zv_v2", "sites": 630, "add60": True, "holds": "ogfile4224r300_zv_v1", "sq": True, "more": True, "by_mode": True},
    "96": {"step": "M19+100", "design": "ogh2560_96_ntsc_v1", "sites": 408, "p60": True, "ntsc": True, "p100": True},
    "100": {"step": "M19+100", "design": "ogh2560_100_pal_v3", "sites": 225, "p60": True, "quick": True, "p100": True},
}
FOLDERS = {"4224": "c300", "96": "p96", "100": "p100n"}
# The three libraries of the 29.97p tables. The bytes are GitHub's (same blob hash) at commit 7ec7b25f658c856b51d02a5e282ae52fcb4e2636.
PINS30 = {
    "W5": "4c6e02c2554e79492d5b71a3ff57e02ee2c818e6b4f6bcaebb822457a5d6951a",
    "W19": "1e3bfcd0cdcb31992b58e2e95f9f70b2d80223a9203c506d7f116c72ae78d466",
    "WR19": "c78bb169022a8fa261f45d363f10d6655a4836ff0697e9e62c0956faf4e0304e",
}
# The one of the 59.94p descriptors, at commit c5073a5c739a35085c7d8f234354981f1a2c1b13 of the same author.
PINS60 = {"Y19": "71e3b5fda0b09a6ab1d3217183eeb78c11e9fb6220d80a0c430835a2264d8ca6"}

SHA = {
    "cpapp-b.bin": "8e1ee4c48ee1c94c9edd6fe71f6633b7ba689d71ca4998feb1a421bf7b49de2a",
    "DmmCfg.bin": "602f44a9f5675c9706ce5ea8998541e4d761e35bdf8d79b661c5e7ba75ff3792",
    "av-cam.bin": "36b49addab28db7010966b2ac2b89b75a0c99e8a8fa0e33c331f2733d15eb455",
    "libmpr.so": "e45dde41291cf45dd80897e0d9fa03818c1cdc14ae4d466c64f3d48af419e7cd",
}


class Mismatch(Exception):
    pass


def need(cond: bool, text: str) -> None:
    if not cond:
        raise Mismatch(text)


def hexbytes(text: str) -> bytes:
    return bytes(int(x, 16) for x in re.findall(r"0x([0-9a-fA-F]{1,2})\b", text))


def either(folder: Path, sub: str, name: str) -> Path:
    """A file of ArcaneLantern's kit, or of the 29.97p or 59.94p tables if the kit has none with that name."""
    found = [p for p in (folder / name, P30 / sub / name, P60 / sub / name) if p.is_file()]
    need(len(found) == 1, f"{name}: in more than one place or in none")
    return found[0]


def design(name: str) -> dict:
    d = json.loads(either(DESIGNS, "designs", f"{name}.json").read_text(encoding="utf8"))
    need(d["design"] == name and d["build"] == "zve1_202", f"{name}: not the ZV-E1 2.02 design")
    return d


def pinned_library(step: str) -> bytes:
    """The helper library of a step, checked against the SHA-256 the kit's runner pins (the 29.97p and 59.94p ones: PINS30, PINS60)."""
    for folder, pins in ((P30, PINS30), (P60, PINS60)):
        if step in pins:
            data = (folder / "helper_zv" / f"libJit_zv_{step}.so").read_bytes()
            need(hashlib.sha256(data).hexdigest() == pins[step], f"{step}: SHA-256 is not the pinned one")
            return data
    run = (AL / "zv_run.py").read_text(encoding="utf8")
    m = re.search(rf'"{step}": \("(libJit_zv_{step}\.so)", "([0-9a-f]{{64}})"', run)
    need(m is not None, f"{step}: no pin in zv_run.py")
    data = (LIBS / m[1]).read_bytes()
    need(hashlib.sha256(data).hexdigest() == m[2], f"{m[1]}: SHA-256 is not the pinned one")
    return data


# --------------------------------------------------------------------------- headers

def parse_words(name: str):
    """expected_words_<name>.h: (address, stock, changed) and (address, bytes)."""
    t = (HELPER / f"expected_words_{name}.h").read_text(encoding="utf8")
    need(f'WORDS_DESIGN "{name}"' in t, f"{name}: header of another design")
    a, b = t.split("ram_guards[]")
    words = [(int(m[1], 16), hexbytes(m[2]), hexbytes(m[3]))
             for m in re.finditer(r"\{ (0x[0-9a-f]+), \{([^}]*)\}, \{([^}]*)\} \}", a)]
    guards = [(int(m[1], 16), hexbytes(m[3])[:int(m[2])])
              for m in re.finditer(r"\{ (0x[0-9a-f]+), (\d+), \{([^}]*)\} \}", b)]
    need(bool(words) and bool(guards), f"{name}: empty table")
    return words, guards


def parse_sites(name: str):
    """expected_sites_<name>.h: the sensor sites and the stored record."""
    t = (HELPER / f"expected_sites_{name}.h").read_text(encoding="utf8")
    arr = {m[1]: hexbytes(m[3]) for m in
           re.finditer(r"static const u8 (\w+)\[(\d+)\] = \{([^}]*)\};", t)}
    offs = [int(x, 16) for x in re.search(r"rec_offs\[\d+\] = \{([^}]*)\}", t)[1].split(",")]
    body = t[t.index("cp_sites[] = {"):]
    rows = [(int(m[1], 16), int(m[2], 0), arr[m[3]], arr[m[4]]) for m in
            re.finditer(r"\{ (0x[0-9a-f]+)\w*, (\w+), (\w+), (\w+)", body)]
    mode = int(re.search(r"#define MODE_ID (0x[0-9a-f]+)", t)[1], 16)
    for addr, n, o, w in rows:
        need(len(o) == len(w) == n, f"{name} {addr:#x}: length")
    return rows, offs, arr["rec_stock"], arr["rec_new"], mode


def parse_sites_30(name: str):
    """The same header with several stored records: (sites, offsets, {mode: (stock, changed)})."""
    t = either(HELPER, "helper", f"expected_sites_{name}.h").read_text(encoding="utf8")
    arr = {m[1]: hexbytes(m[3]) for m in re.finditer(r"static const u8 (\w+)\[(\d+)\] = \{([^}]*)\};", t)}
    offs = [int(x, 16) for x in re.search(r"rec_offs\[\d+\] = \{([^}]*)\}", t)[1].split(",")]
    modes = [int(x, 16) for x in re.search(r"rec_modes\[N_RECS\] = \{([^}]*)\}", t)[1].split(",")]
    need(f"#define N_RECS {len(modes)}\n" in t and "#define REC_VARIANTS 1\n" in t and f"#define REC_BYTES {len(offs)}\n" in t, f"{name}: records")
    body = t[t.index("cp_sites[] = {"):]
    body = body[:body.index("\n};")]
    rows = [(int(m[1], 16), int(m[2]), arr[m[3]], arr[m[4]]) for m in re.finditer(r"\{ (0x[0-9a-f]+), (\d+), (\w+), (\w+), 0, 0 \}", body)]
    need(len(rows) == body.count("\n    {") and all(len(o) == len(w) == n for _, n, o, w in rows), f"{name}: rows")
    return rows, offs, {m: (arr[f"rec_stock_{i}_0"], arr[f"rec_new_{i}_0"]) for i, m in enumerate(modes)}


def parse_mp(name: str):
    """expected_mp_<name>.h: rows (off, len, kind, stock, changed) for av-cam.bin and libmpr.so."""
    t = either(HELPER, "helper", f"expected_mp_{name}.h").read_text(encoding="utf8")
    need(f'MP_DESIGN "{name}"' in t, f"{name}: header of another design")
    out = {}
    for tab in ("mp_av", "mp_lm"):
        body = t[t.index(f"{tab}[] = {{"):]
        body = body[:body.index("\n};")]
        out[tab] = [(int(m[1], 16), int(m[2]), int(m[3]), hexbytes(m[4]), hexbytes(m[5])) for m in
                    re.finditer(r"\{ (0x[0-9a-f]+), (\d+), ([01]), \{([^}]*)\}, \{([^}]*)\} \}", body)]
        need(bool(out[tab]), f"{name}: {tab} is empty")
    return out


def studio_tables():
    """Guards and sites of OpenGate Studio's 2560 build, {(dom, addr): bytes}; its bytes were read from the firmware."""
    t = (STUDIO / "og_sites.h").read_text(encoding="utf8")
    pool = hexbytes(re.search(r"OG_POOL\[\d+\] = \{([^}]*)\}", t)[1])
    g = t[t.index("OG_GUARDS["):t.index("OG_SITES[")]
    s = t[t.index("OG_SITES["):]
    guards, stock = {}, {}
    for m in re.finditer(r"\{ (\d), \d, (\d+), 0, (\d+)u, 0, (0x[0-9a-f]+)u \}", g):
        guards[int(m[1]), int(m[4], 16)] = pool[int(m[3]):int(m[3]) + int(m[2])]
    for m in re.finditer(r"\{ (\d), \d, (\d+), \d, (\d+)u, (\d+)u, (0x[0-9a-f]+)u \}", s):
        stock[int(m[1]), int(m[5], 16)] = pool[int(m[3]):int(m[3]) + int(m[2])]
    return guards, stock


# --------------------------------------------------------------------------- agreement

def check_words(name: str, step: str, words, guards):
    d = design(name)
    lib = pinned_library(step)
    js = {int(s["ram_address"], 16): (bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in d["sites"]}
    need(js == {a: (o, n) for a, o, n in words}, f"{name}: header and design file differ")
    jg = {int(g["ram_address"], 16): bytes.fromhex(g["bytes"]) for g in d["guards"]}
    need(jg == dict(guards), f"{name}: guards of header and design file differ")
    for a, o, n in words:
        need(struct.pack("<I", a) + o + n in lib, f"{name} {a:#x}: row not in {step}'s library")
    for a, b in guards:
        need(struct.pack("<II", a, len(b)) + b.ljust(16, b"\0") in lib, f"{name} guard {a:#x}: not in {step}'s library")


def check_mp(name: str, step: str, tabs):
    d = design(name)
    for k in ("av-cam.bin", "libmpr.so"):
        need(d["artifact_sha256"][k] == SHA[k], f"{name}: {k} of another build")
    lib = pinned_library(step)
    for tab, binary in (("mp_av", "av-cam.bin"), ("mp_lm", "libmpr.so")):
        js = {int(p["file_off"], 16): (bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
              for p in d["patches"] if p["binary"] == binary}
        hd = {off: (o[:n], w[:n]) for off, n, kind, o, w in tabs[tab] if kind == 1}
        need(js == hd, f"{name}: {binary} sites of header and design file differ")
        for off, n, kind, o, w in tabs[tab]:
            row = struct.pack("<IBB", off, n, kind) + o + w
            need(row in lib, f"{name} {binary} {off:#x}: row not in {step}'s library")
    for cg in d.get("libmpr_code_guards", []):
        for g in cg["guards"]:
            ga, gb = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
            need(any(off == ga and o[:n] == gb for off, n, kind, o, w in tabs["mp_lm"]),
                 f"{name}: code guard {ga:#x} missing in the header")


def runs(addr: int, old: bytes, new: bytes):
    """The changed bytes of one block as runs of at most MAX_RUN; single equal bytes inside a run stay in it."""
    i, n, out = 0, len(old), []
    while i < n:
        if old[i] == new[i]:
            i += 1
            continue
        j = i + 1
        while j < n and j - i < MAX_RUN and (old[j] != new[j] or (j + 1 < n and old[j + 1] != new[j + 1])):
            j += 1
        while old[j - 1] == new[j - 1]:
            j -= 1
        out.append((addr + i, old[i:j], new[i:j]))
        i = j
    return out


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def branch_target(at: int, b: bytes) -> tuple[int, bool]:
    """Where a 4-byte Thumb BL or B.W at this address goes, and whether it is a BL."""
    h, l = struct.unpack("<HH", b)
    need(h >> 11 == 0b11110 and (l >> 12 & 0b1101) in (0b1101, 0b1001), f"{at:#x}: not a BL or B.W")
    s, j1, j2 = h >> 10 & 1, l >> 13 & 1, l >> 11 & 1
    off = s << 24 | (1 ^ j1 ^ s) << 23 | (1 ^ j2 ^ s) << 22 | (h & 0x3FF) << 12 | (l & 0x7FF) << 1
    return at + 4 + off - (s << 25), bool(l & 0x4000)


def same_code(at: int, code: bytes, at2: int, code2: bytes) -> set[int]:
    """Two copies of the hot pixel code at two addresses: the offsets of what differs, once its five calls out are seen to go to the same places."""
    i = calls = 0
    out = set()
    while i < len(code):
        a, b = code[i:i + 4], code2[i:i + 4]
        if a[:2] == b[:2] and (a[2:] == b[2:] or struct.unpack("<H", a[:2])[0] >> 11 != 0b11110):       # the second half is looked at on its own
            i += 2
        elif struct.unpack("<H", a[:2])[0] >> 11 == 0b11110 and a[3] & 0x80:                          # a branch
            need(branch_target(at + i, a) == branch_target(at2 + i, b), f"ddxbase: the two copies differ at +{i:#x}")
            i, calls = i + 4, calls + 1
        else:
            out.add(i)
            i += 2
    need(calls == 5, f"ddxbase: {calls} calls out of the code, expected 5")
    return out


def hot_pixels(at_100: bool = False):
    """ddxbase: (code address, code, commit address, commit stock, commit changed, guards).

    The code is assembled from its author's source (tools/cave_pixels.py). OpenGate Studio has it too, at another address:
    both must be the same instructions with the same destinations. `at_100`: the one for 0x7e0 and 0x7e2, where four of them are others: the modes it
    looks at, and the rows it adds, none, because there the first row that the camera is told is the real one."""
    c = json.loads((ROOT / "upstream/ddxbase_pr49/cave.json").read_text(encoding="utf8"))
    d = json.loads((ROOT / "upstream/studio_repo/designs/ddxbase_zv_202.json").read_text(encoding="utf8"))
    need(d["build"] == "zve1_202" and d["cpapp_sha256"] == SHA["cpapp-b.bin"], "ddxbase: cpapp-b.bin of another build")
    at, code = int(c["cave"], 16), bytes.fromhex(c["bytes"])
    sites = d["step1_cave"]["sites"]
    at2, code2 = int(sites[0]["ram_address"], 16), b"".join(bytes.fromhex(s["new"]) for s in sites)
    need(all(int(s["ram_address"], 16) == at2 + 4 * i and s["old"] == "00000000" for i, s in enumerate(sites)), "ddxbase: Studio's code has gaps")
    need(len(code) == len(code2) == 176, "ddxbase: length of the code")
    need(same_code(at, code, at2, code2) == set(), "ddxbase: the two copies differ")
    w = d["step2_commit"]["sites"]
    live, old, new = int(c["commit_at"], 16), bytes.fromhex(w[0]["old"]), bytes.fromhex(c["commit_bytes"])
    need(len(w) == 1 and int(w[0]["ram_address"], 16) == live and live % 4 == 0, "ddxbase: commit word")
    need(branch_target(live, new) == (at, False) and branch_target(live, bytes.fromhex(w[0]["new"])) == (at2, False), "ddxbase: the commit word does not go to the code")
    need(CP_CODE[0] <= live and CP_CODE[0] <= at and at + len(code) + 16 <= CP_CODE[1], "ddxbase: outside the part that the coprocessor may run")
    guards = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d["step2_commit"]["guards"]]
    if at_100:
        o = json.loads((ROOT / "src/og_pixels_100p.json").read_text(encoding="utf8"))
        at2, code2, new = int(o["cave"], 16), bytes.fromhex(o["bytes"]), bytes.fromhex(o["commit_bytes"])
        need(o["of"] == hashlib.sha256(code).hexdigest() and len(code2) == len(code), "og_pixels_100p.json is not of this code: run tools/cave_pixels.py")
        need(same_code(at, code, at2, code2) == {0x06, 0x08, 0x0A, 0x0C, 0x10, 0x12, 0x8A, 0x8C}, "og_pixels_100p.json does not change just its four instructions")
        need(int(o["commit_at"], 16) == live and branch_target(live, new) == (at2, False), "og_pixels_100p.json: the commit word does not go to the code")
        need(at2 % 64 == 0 and CP_CODE[0] <= at2 - 16 and at2 + len(code2) + 16 <= at - 16, "og_pixels_100p.json: outside the part that the coprocessor may run")
        at, code = at2, code2
    return at, code, live, old, new, guards + [(at - 16, bytes(16)), (at + len(code), bytes(16))]


BY_MODE_SIZE, BY_MODE_FIT = 0x0199655C, 0x001F5C88             # the 4K size that every rate shares, and how a 16:9 picture fills the rear screen


def by_mode():
    """The size of the 4K picture and its place on the rear screen, answered by the sensor's mode at the moment the coprocessor asks
    (src/og_by_mode.s): (address, code, [(jump's address, stock, changed)], guards).

    The two places, their factory bytes and the free room are those of OpenGate Studio's hfr_fallback_zv_202; the code is ours."""
    j = json.loads((ROOT / "src/og_by_mode.json").read_text(encoding="utf8"))
    need(j["source_sha256"] == hashlib.sha256((ROOT / j["source"]).read_bytes().replace(b"\r\n", b"\n")).hexdigest(), "og_by_mode.json is not that of its source: run tools/cave_modo.py")
    at, code = int(j["cave"], 16), bytes.fromhex(j["bytes"])
    d = json.loads((ROOT / "upstream/studio_repo/designs/hfr_fallback_zv_202.json").read_text(encoding="utf8"))
    need(d["build"] == "zve1_202" and d["artifact_sha256"]["cpapp-b.bin"] == SHA["cpapp-b.bin"], "hfr_fallback: cpapp-b.bin of another build")
    p = {x["id"]: x for x in d["patches"]}
    need(int(p["CP-cave"]["ram_address"], 16) == at and len(code) % 4 == 0 and len(code) + 16 <= p["CP-cave"]["length"] and not any(bytes.fromhex(p["CP-cave"]["old"])), "by_mode: no room")
    need(CP_CODE[0] <= at and at + len(code) + 16 <= CP_CODE[1], "by_mode: outside the part that the coprocessor may run")
    jumps, guards = [], [(at - 16, bytes(16)), (at + len(code), bytes(16))]
    need(set(j["jumps"]) == {p["CP-size3"]["ram_address"], p["CP-lcdfill"]["ram_address"]}, "by_mode: jumps")
    for x in (p["CP-lcdfill"], p["CP-size3"]):
        a, old, new = int(x["ram_address"], 16), bytes.fromhex(x["old"]), bytes.fromhex(j["jumps"][x["ram_address"]])
        to, link = branch_target(a, new)
        need(a % 4 == 0 and len(new) == 4 and not link and at <= to < at + len(code), "by_mode: a jump does not go to the code")
        jumps.append((a, old[:4], new))
        guards.append((a + 4, old[4:]))                        # what the jump leaves unused stays as it is
    guards += [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d["guards"] if "CP-size3" in g["note"] or "CP-lcdfill" in g["note"]]
    return at, code, jumps, guards


def sensor_30(rec_8c0: tuple[bytes, bytes], old_rows):
    """H5's place for 23.98p and 29.97p together: (sites, offsets, [(mode, stock, changed)] in the order of the camera's own list).

    rec_8c0 and old_rows are those of the 23.98p version, which must be in it as they are."""
    name = "ogh2816_zv_30_v1"
    rows, offs, recs = parse_sites_30(name)
    d, lib = design(name), pinned_library("W5")
    need(d["artifact_sha256"] == SHA["cpapp-b.bin"], f"{name}: cpapp-b.bin of another build")
    js = {int(p["addr"], 16): (bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"]}
    need(js == {a: (o, n) for a, _, o, n in rows}, f"{name}: header and design file differ")
    for a, _, o, n in rows:
        need(o in lib and n in lib and struct.pack("<I", a) in lib, f"{name} {a:#x}: not in W5's library")
    need(d["record_size"] == 0x170 and [int(x, 16) for x in d["record_offsets"]] == offs, "stored records: offsets")
    need({int(m, 16) for m in d["stored_records"]} == set(recs) == {0x8C0, 0x28C0, 0x820, 0x2820}, "stored records: modes")
    need(struct.pack(f"<{len(offs)}H", *offs) in lib, "stored records: offsets not in W5's library")
    parts = [design(n) for n in ("ogh2816_zv_a_v1", "ogh2816_zv_pal25a_v1")]
    union, stored = {}, {}
    for p in parts:
        need(p["artifact_sha256"] == SHA["cpapp-b.bin"] and p["records_base"] == d["records_base"], f"{p['design']}: another build")
        for s in p["patches"]:
            a, v = int(s["addr"], 16), (bytes.fromhex(s["old"]), bytes.fromhex(s["new"]))
            need(union.setdefault(a, v) == v, f"{a:#x}: the designs for 23.98p and 25p differ")
        stored.update(p["stored_records"])
    need(union == js, f"{name}: not the designs for 23.98p and 25p together")
    need(all(stored[m] == d["stored_records"][m] for m in ("0x8c0", "0x28c0")), "stored records: 0x8c0 and 0x28c0 are not those of the 23.98p design")
    need(all(js.get(a) == (o, n) for a, _, o, n in old_rows), f"{name}: a place of the 23.98p version is missing or changed")
    need(recs[0x8C0] == rec_8c0, "stored record 0x8c0: not that of the 23.98p version")
    for m, (o, n) in recs.items():
        so, sn = (bytes.fromhex(d["stored_records"][hex(m)][k]) for k in ("stock", "design"))
        need(len(so) == len(sn) == 0x170 and [i for i in range(0x170) if so[i] != sn[i]] == offs, f"stored record {m:#x}: offsets differ")
        need(bytes(so[i] for i in offs) == o and bytes(sn[i] for i in offs) == n, f"stored record {m:#x}: bytes differ")
        need(o in lib and n in lib, f"stored record {m:#x}: not in W5's library")
        need(struct.unpack_from("<I", so, 0x24)[0] == m, f"stored record {m:#x}: it is of another mode")
        if m & 0xFFF == 0x820:                                 # the 25p design has them for the 50 Hz system: all but the timing must be the same
            pn = bytes.fromhex(stored[hex(m)]["design"])
            need({i for i in range(0x170) if sn[i] != pn[i]} <= TIMED, f"stored record {m:#x}: another difference than the timing with the 25p design")
    ref = json.loads((LIBS / "zv_reference.json").read_text(encoding="utf8"))
    for m, (o, _) in recs.items():
        em = bytes.fromhex(ref["emulated_stock_records"][hex(m)])
        need(bytes(em[i] for i in offs) == o, f"stored record {m:#x}: its factory bytes are not those ArcaneLantern's emulator gives")
    order = [int(x, 16) for x in ref["mode_ids"]]
    need(order.index(0x8C0) == design("ogh2816_zv_v1")["mode_index"], "the camera's list of modes")
    first = min(order.index(m) for m in recs)
    chain = order[first:first + len(recs)]
    need(set(chain) == set(recs), "the stored records do not follow one another in the camera's list")
    # each record says its timing again: it must be that of its row in the 59.94 Hz table, and what follows from it must follow
    new = lambda m: bytes.fromhex(d["stored_records"][hex(m)]["design"])
    word = lambda b, o, f="<I": struct.unpack_from(f, b, o)[0]
    line = lambda b: word(b, 0x28) + b[0x32] / b[0x31]         # length of a line, in clocks
    for m in chain:
        b, row = new(m), js[TIMING_59 + 24 * order.index(m)][1]
        need(b[0x28:0x34] == row[:12] and b[0x34:0x40] == row[:12], f"stored record {m:#x}: its timing is not that of its row")
        need({word(b, o, "<H") * 4 for o in (0xC6, 0xC8, 0xEC, 0x132, 0x134, 0x158)} == {word(b, 0x2C)}, f"stored record {m:#x}: rows")
        need(round(word(b, 0xE8) / 1000) == word(b, 0xF4, "<H"), f"stored record {m:#x}: readout")
        for o in (0xE8, 0xBC):
            need(abs(word(b, o) / word(new(0x8C0), o) - line(b) / line(new(0x8C0))) < 1e-5, f"stored record {m:#x}: readout against 0x8c0's")
    return rows, offs, [(m, *recs[m]) for m in chain]


DESC, DESC_STEP, DESC_COUNT = 0x38F8E0, 0x88, 556                # av-cam.bin's list of recording descriptors
UNIT_ROW_3 = 0x38F878                                          # the encoder's memory blocks for pictures above 8,847,360 pixels


def file_60(at_4224=False):
    """The encoder side for 3840x2560 at 59.94p: rows like parse_mp's, {"mp_av": [...], "mp_lm": [...]}. With `at_4224`, only the rows of
    the 13 descriptors, with the values that the 4224 x 2816 file itself puts in its own: they go beside that file, not beside M19.

    M19 (ArcaneLantern's 3840x2560 file at 23.98p and 25p) as it is, but for the order of the memory blocks; and for each of the 13
    descriptors of 59.94p that Y19 (Maximapple) names, the rule of the 4224 x 2816 file, which records on the owner's camera, at 3840 x
    2560: both encoder cores, half of the rows for the first one, and Level 6. Y19 changes only the heights, with one core. But the 3:2
    cameras that recorded H.264 at 59.94p (A7C II) and 50p (FX30) did it with both cores and Level 6, with these same values and the same
    factory bytes; with one core only the A7R V did, in HEVC, and it was not tried in H.264 there. The blocks go in the order of the 4224
    file: at 59.94p in 4:2:2 the A7R V's encoder asked for 59.0 MB of the second one (LD), and in M19's order that one has 50.8.

    The factory bytes of these places were read from the owner's camera on 21 December 2026 (`camera.py tablas`), and
    tests/test_real_memory.py compares every place with that reading. The pair of the cores is at +0x40 of a descriptor counted from
    DESC, although the notes of the 4224 file call it +0x38: so the places of the rule are taken from the addresses, never the notes."""
    base, name = parse_mp("ogfile2560_hs_s_zv_v2"), "ogfile2560_60p_zv_v1"
    check_mp("ogfile2560_hs_s_zv_v2", "M19", base)
    y = parse_mp(name)
    check_mp(name, "Y19", y)
    need(not [1 for r in y["mp_lm"] if r[2]], f"{name}: changes in libmpr.so")
    after = {t: {off + i: (w if kind else o)[i] for off, n, kind, o, w in base[t] for i in range(n)} for t in base}
    keys = {}                                                  # its guards: what M19 leaves there, and the key of each descriptor
    for t in y:
        for off, n, kind, o, _ in y[t]:
            if not kind and all(after[t].get(off + i) == o[i] for i in range(n)):
                continue
            if not kind:
                need(t == "mp_av" and n == 4 and (off - DESC) % DESC_STEP == 0x30, f"{name}: guard {off:#x}")
                keys[(off - DESC) // DESC_STEP] = struct.unpack("<I", o[:4])[0]
    ds = design(name)
    need(ds["apply_after"] == "ogfile2560_hs_s_zv_v2" and {x["descriptor"]: x["profile_key"] for x in ds["descriptors"]} == keys and len(keys) == 26,
         f"{name}: descriptors")
    heights = {off: (o[:n], w[:n]) for off, n, kind, o, w in y["mp_av"] if kind}
    at = {}                                                    # where each profile starts: its +0x06 is the height
    for p in ds["patches"]:
        if m := re.fullmatch(r"profile key (\d+): raster height \+0x06 -> 2560", p["note"]):
            at[int(m[1])] = int(p["file_off"], 16) - 6
    # the rule, from every descriptor of the 4224 file: one old and one new value at each place, but for the level
    rule: dict[tuple, set] = {}
    big = design("ogfile4224_zv_v1")
    family = {str(x["profile_key"]): x["family"] for x in big["descriptors"]}
    key_of = lambda p: re.search(r"key (\d+)", p["note"])[1]
    start = {key_of(p): int(p["file_off"], 16) - 4 for p in big["patches"] if p["kind"] == "A2-profile" and "raster +0x04 " in p["note"]}
    for p in big["patches"]:
        if p["kind"] in ("A1-desc", "A2-profile", "A2-level"):
            key, off = key_of(p), int(p["file_off"], 16)
            place = (off - DESC) % DESC_STEP if p["kind"] == "A1-desc" else off - start[key]
            rule.setdefault((p["kind"], place, family[key] == "s"), set()).add((p["old"], p["new"]))
    one = lambda kind, place, avc: next(iter(rule[kind, place, avc])) if len(rule[kind, place, avc]) == 1 else (None, None)
    for avc in (True, False):
        need(one("A1-desc", 0x40, avc) == ("0000000001000000", "0200000006000000"), "4224 rule: +0x40")
        need(one("A1-desc", 0x78, avc) == ("000001000000000f7008", "0200010000008010000b"), "4224 rule: +0x78")
        need(one("A2-profile", 0x4C, avc)[0][-4:] == "0000" and one("A2-profile", 0x4C, avc)[1][-4:] == "8005", "4224 rule: +0x56")
        need(one("A2-profile", 0x8E if avc else 0x8A, avc)[0] == "000f7008", "4224 rule: second raster")
        need(one("A2-level", 0xA7 if avc else 0x9E, avc)[1] == ("3c" if avc else "b4"), "4224 rule: level")
    out, tall, half = [r for r in base["mp_av"] if r[0] != UNIT_ROW_3], struct.pack("<H", 2560), struct.pack("<H", 1280)
    old, units = next((r[3], r[4]) for r in base["mp_av"] if r[0] == UNIT_ROW_3)
    wide = next(p for p in big["patches"] if int(p["file_off"], 16) == UNIT_ROW_3)
    need(bytes.fromhex(wide["old"]) == old and sorted(struct.unpack("<4I", units)) == sorted(struct.unpack("<4I", bytes.fromhex(wide["new"]))), "memory blocks")
    out.append((UNIT_ROW_3, 16, 1, old, bytes.fromhex(wide["new"])))
    add = lambda off, o, w: out.append((off, len(o), 1, o, w))
    used, n60, first = set(), 0, len(out)
    for x in ds["descriptors"]:
        d, p, avc = DESC + DESC_STEP * x["descriptor"], at[x["profile_key"]], x["codec"] == 4
        mine = {d + 0x80, p + 6, p + 0x38} | (set() if avc else {p + 0x8C})
        need(x["descriptor"] < DESC_COUNT and all(k in heights for k in mine) and not mine & used, f"{name}: places of descriptor {x['descriptor']}")
        need(all(heights[k][0][:2] == b"\x70\x08" and heights[k][1][:2] == tall for k in mine), f"{name}: heights of descriptor {x['descriptor']}")
        used |= mine
        if x["rate"] != "59.94p":                              # 50p is not on this camera's menu, which is set to NTSC
            need(x["rate"] == "50p", f"{name}: rate")
            continue
        need(x["level_byte"] == (52 if avc else 153) and x["one_core"] == 1, f"{name}: descriptor {x['descriptor']}")
        n60 += 1
        out.append((d + 0x30, 4, 0, struct.pack("<I", x["profile_key"]), b""))
        if at_4224:
            for kind, start_at, place in (("A1-desc", d, 0x40), ("A1-desc", d, 0x78), ("A2-profile", p, 0x04), ("A2-profile", p, 0x34),
                                          ("A2-profile", p, 0x4C), ("A2-profile", p, 0x8E if avc else 0x8A)):
                o, w = map(bytes.fromhex, one(kind, place, avc))
                need(all(heights[k][0][:2] == o[k - start_at - place:][:2] for k in mine if start_at + place <= k < start_at + place + len(o)),
                     f"4224 rule: {kind} {place:#x} does not hold the height where {name} has it")
                add(start_at + place, o, w)
            add(p + (0xA7 if avc else 0x9E), bytes([x["level_byte"]]), bytes.fromhex(one("A2-level", 0xA7 if avc else 0x9E, avc)[1]))
            continue
        add(d + 0x40, bytes.fromhex("0000000001000000"), bytes.fromhex("0200000006000000"))
        add(d + 0x78, bytes.fromhex("000001000000000f7008"), bytes.fromhex("020001000000000f") + tall)
        add(p + 0x06, *heights[p + 6])
        add(p + 0x38, *heights[p + 0x38])
        add(p + 0x56, bytes(2), half)
        add(p + (0x90 if avc else 0x8C), b"\x70\x08", tall)
        add(p + (0xA7 if avc else 0x9E), bytes([x["level_byte"]]), bytes([60 if avc else 180]))
    need(used == set(heights) and n60 == 13, f"{name}: a place that no descriptor explains")
    if at_4224:
        need(sum(1 for r in out[first:] if r[2]) == 13 * 7, "4224 rule: places")
        return out[first:]
    return {"mp_av": out, "mp_lm": base["mp_lm"]}


# S&Q in a 23.98p file: descriptor, key of its profile, where the profile starts. The first four are H.264, the other six HEVC.
SQ_24 = ((53, 103000, 0x3A84A0), (56, 103001, 0x3A87A0), (125, 102605, 0x3ACCA0), (140, 102606, 0x3ADBA0), (389, 102004, 0x3BD6A0),
         (400, 101706, 0x3BE1A0), (460, 101707, 0x3C1DA0), (491, 102006, 0x3C3CA0), (516, 102005, 0x3C55A0), (525, 101708, 0x3C5EA0))


def file_sq():
    """S&Q at 4224x2816 in a 23.98p file: the rule of the 4224 file in ten more descriptors, as rows like parse_mp's of av-cam.bin.

    The driver's search (0x220e84 of av-cam.bin, read from the owner's camera on 22 December 2026 with `camera.py codificador`) looks at the
    capture rate too, at +0x0C of a descriptor. A recording without one, as in movie, takes only descriptors with 0 there; S&Q, at 30 as
    well as at 60, takes only those whose limit is not below its rate: in 4K, those with 120. Width and height have to be equal, so with
    open gate on it found none, the encoder did not open, and the camera restarted (the author's notes, at the end). These ten are the twins
    of ten that the 4224 file changes: same codec, file rate, quality and format. They already have both cores and the pair of +0x40; the
    places left are the size, the rows of the first core (1072 or 1088 -> 1408) and the level. The new values are taken from the rows of
    59.94p, which records on the owner's camera. Those for files of 29.97p and 59.94p, and HD, stay as they are."""
    like = {off: w for off, _, kind, _, w in file_60(at_4224=True) if kind}
    out = []
    for n, key, p in SQ_24:
        avc, d = p < 0x3B0000, DESC + DESC_STEP * n
        q = 0x3A52A0 if avc else 0x3BCDA0                      # the profile of 59.94p to copy from: descriptor 3 or 380
        raster, level = (0x8E, 0xA7) if avc else (0x8A, 0x9E)
        need(like[DESC + DESC_STEP * (3 if avc else 380) + 0x78][:2] == b"\x02\x00", "S&Q: both cores")
        out.append((d + 0x30, 4, 0, struct.pack("<I", key), b""))
        size = bytes.fromhex("000f7008")
        for at, o, w in ((d + 0x7E, size, like[q + 0x04]), (p + 0x04, size, like[q + 0x04]), (p + 0x34, bytes.fromhex("000f000070080000"), like[q + 0x34]),
                         (p + 0x4C, bytes.fromhex("801600000e00010101013004" if avc else "801600000e00020101014004"), like[q + 0x4C]),
                         (p + raster, size, like[q + raster]), (p + level, bytes([51 if avc else 150]), like[q + level])):
            need(len(o) == len(w) and o != w, f"S&Q: {at:#x}")
            out.append((at, len(o), 1, o, w))
    return out


# The others that a 4K recording can ask for on this camera (NTSC): descriptor, key of its profile, where the profile starts, level byte.
MORE_SI = ((108, 105200, 0x3ABBA0, 52), (112, 105204, 0x3ABFA0, 51), (114, 105206, 0x3AC1A0, 51), (115, 105207, 0x3AC2A0, 51),      # XAVC S-I: movie at
           (117, 105209, 0x3AC4A0, 51), (130, 105213, 0x3AD1A0, 52), (134, 105217, 0x3AD5A0, 51), (136, 105219, 0x3AD7A0, 51))      # 59.94p, 29.97p and 23.98p; S&Q
MORE_SQ = ((50, 102803, 0x3A81A0, 52), (51, 102900, 0x3A82A0, 51), (54, 102902, 0x3A85A0, 51), (121, 102411, 0x3AC8A0, 52), (123, 102504, 0x3ACAA0, 51),    # H.264
           (398, 101518, 0x3BDFA0, 153), (411, 101814, 0x3BECA0, 153), (426, 101520, 0x3BFBA0, 153), (451, 101818, 0x3C14A0, 153),  # HEVC, 59.94p
           (536, 101522, 0x3C69A0, 153), (552, 101816, 0x3C79A0, 153))


def file_more():
    """XAVC S-I 4K, and S&Q in a file of 29.97p or 59.94p, at 4224x2816: {"mp_av": [...], "mp_lm": [...]}, rows like parse_mp's.

    The same rule as in file_sq(), in 19 more descriptors: their factory bytes are those of the ten, but for the level, and for one byte
    of XAVC S-I at +0x55 of the profile, which stays as it is. All of them already have both cores and the pair of +0x40 with 2 in it
    (XAVC S-I has 7 or 8 beside it, not 6: it stays). XAVC S-I also needs its own row of libmpr.so's table of pictures, the tenth.

    XAVC S-I at this size was recorded on two other ZV-E1 with 2.02, at 25p and at 23.98p, with the same places changed (issue 60 of
    ArcaneLantern's repository, 5 and 6 December 2026: every frame decoded). At 29.97p and 59.94p, and in S&Q, nobody says so. The menu's
    bit rates stay: each picture has 70 % of the bits for each pixel that it has in 16:9. There is no HEVC at 29.97p on this camera's menu."""
    like = {off: w for off, _, kind, _, w in file_60(at_4224=True) if kind}
    av = []
    for n, key, p, lv in MORE_SI + MORE_SQ:
        avc, intra, d = p < 0x3B0000, (n, key, p, lv) in MORE_SI, DESC + DESC_STEP * n
        q = 0x3A52A0 if avc else 0x3BCDA0
        raster, level = (0x8E, 0xA7) if avc else (0x8A, 0x9E)
        size, cores = bytes.fromhex("000f7008"), bytearray(like[q + 0x4C])
        need(n < DESC_COUNT and len(cores) == 12 and cores[9] == 1, f"{n}: the rule")
        cores[9] = 0 if intra else 1
        av.append((d + 0x30, 4, 0, struct.pack("<I", key), b""))
        for at, o, w in ((d + 0x7E, size, like[q + 0x04]), (p + 0x04, size, like[q + 0x04]), (p + 0x34, bytes.fromhex("000f000070080000"), like[q + 0x34]),
                         (p + 0x4C, bytes.fromhex("801600000e000101" + ("0100" if intra else "0101") + "3004" if avc else "801600000e00020101014004"), bytes(cores)),
                         (p + raster, size, like[q + raster]), (p + level, bytes([lv]), like[q + level])):
            need(len(o) == len(w) and o != w, f"{n}: {at:#x}")
            av.append((at, len(o), 1, o, w))
    comb = [r for r in parse_mp("ogfile4224r300_zv_v2")["mp_lm"] if r[2] and r[0] in COMBS]
    need(len(comb) == 4 and len({(r[3][:4], r[4][:4]) for r in comb}) == 1, "libmpr.so: the table of pictures")
    old, new = comb[0][3][:4], comb[0][4][:4]
    return {"mp_av": av, "mp_lm": [(COMB_SI - 4, 4, 0, bytes(4), b""), (COMB_SI, 4, 1, old, new)]}


# 4K at 100p: descriptor, key of its profile, frames a second asked for (100 in S&Q). The first six are H.264, the other twelve HEVC.
P100 = ((45, 102701, 0), (47, 102703, 0), (49, 102705, 0), (143, 102414, 0), (145, 102707, 100), (147, 102416, 100), (386, 101811, 0), (391, 102111, 0),
        (402, 101511, 0), (422, 101809, 0), (424, 102109, 0), (429, 102115, 100), (431, 101823, 100), (437, 101509, 0), (439, 101525, 100), (533, 101813, 0),
        (535, 102113, 0), (555, 101513, 0))


def file_100():
    """The encoder side for 3840x2560 at 100p: what file_60() changes for every rate (the list of sizes, the memory blocks, libmpr.so), and in the
    18 descriptors of 4K at 100p the rule that records at 59.94p. Sony's own at 100p already use both cores and the pair of +0x40, as those
    of S&Q (file_sq()), so what is left is the height, the rows of the first core and, in HEVC, the level: 5.2 does not take a picture this
    large. The H.264 ones already say 6.0, whose limits are 139,264 blocks a picture and 4,177,920 a second; this takes 38,400 and 3,840,000."""
    base = file_60()
    first = DESC + 0x30
    out = [r for r in base["mp_av"] if r[0] < DESC]
    need({r[0] for r in out if r[2]} == {0x38D800, UNIT_ROW_3} and all(r[0] < first or (r[0] - DESC) % DESC_STEP < DESC_STEP for r in base["mp_av"]), "100p: what every rate shares")
    tall, half = struct.pack("<H", 2560), struct.pack("<H", 1280)
    for n, key, _ in P100:
        avc, d = n < 380, DESC + DESC_STEP * n
        p = (0x3A4FA0 if avc else 0x3A51A0) + 0x100 * n
        out.append((d + 0x30, 4, 0, struct.pack("<I", key), b""))
        out.append((d + 0x40, 8, 0, bytes.fromhex("0200000006000000"), b""))              # both cores, as they are
        for at, o, w in ((d + 0x80, b"\x70\x08", tall), (p + 0x06, b"\x70\x08", tall), (p + 0x38, b"\x70\x08", tall), (p + 0x56, struct.pack("<H", 1072 if avc else 1088), half),
                         (p + (0x90 if avc else 0x8C), b"\x70\x08", tall), *(() if avc else ((p + 0x9E, bytes([156]), bytes([180])),))):
            out.append((at, len(o), 1, o, w))
        out.append((p + 0x04, 2, 0, struct.pack("<H", 3840), b""))
        if avc:
            out.append((p + 0xA7, 1, 0, bytes([60]), b""))
    return {"mp_av": out, "mp_lm": base["mp_lm"]}


# S&Q at 100 in a file of 25p or 50p, on a camera set to PAL: descriptor, key of its profile, level byte. H.264, XAVC S-I (131 and 135) and HEVC.
QUICK_100 = ((27, 102801, 52), (52, 102901, 51), (55, 102903, 51), (122, 102412, 52), (124, 102505, 51), (131, 105214, 52), (135, 105218, 51),
             (388, 101909, 150), (399, 101519, 153), (406, 101615, 150), (412, 101815, 153), (427, 101521, 153), (452, 101819, 153), (459, 101613, 150),
             (490, 101913, 150), (515, 101911, 150), (537, 101523, 153), (547, 101617, 150), (553, 101817, 153))


# S&Q at 120 in every file, on a camera set to NTSC: descriptor, key, level byte. 130, 134 and 136 are XAVC S-I; those with 60 or 156, for a file of 119.88p
QUICK_120 = ((50, 102803, 52), (51, 102900, 51), (53, 103000, 51), (54, 102902, 51), (56, 103001, 51), (121, 102411, 52), (123, 102504, 51), (125, 102605, 51),
             (130, 105213, 52), (134, 105217, 51), (136, 105219, 51), (140, 102606, 51), (144, 102706, 60), (146, 102415, 60),
             (387, 101908, 150), (389, 102004, 150), (398, 101518, 153), (400, 101706, 150), (405, 101614, 150), (411, 101814, 153), (426, 101520, 153),
             (428, 102114, 156), (430, 101822, 156), (438, 101524, 156), (451, 101818, 153), (458, 101612, 150), (460, 101707, 150), (489, 101912, 150),
             (491, 102006, 150), (514, 101910, 150), (516, 102005, 150), (525, 101708, 150), (536, 101522, 153), (546, 101616, 150), (552, 101816, 153))
ENC_LIMIT = 0x219260                                           # av-cam.bin: mov w9, #0x3b530000, and movk w9, #0x8000: 995,328,000 with it


def file_96():
    """The encoder side of S&Q at 95.904 in NTSC (the author's notes): all of file_60(), so that the way there goes through 24p with open gate
    (24-Dec-2026: with the factory's 24p in between, the picture would change size on the way to S&Q), the same 3840x2560 in the 35 descriptors
    of 4K whose capture rate is 120, and one number of the driver. Its rule at 0x218ea8 multiplies the picture by the rate of the menu, 120, and
    refuses above 995,328,000: 3840 x 2560 x 120 is 1,179,648,000, although the real load, at 95.904, is 942,790,000, below that of the
    factory's own 4K at 120p. 0x46508000 lets that picture in at 120 and nothing larger. The movies at 119.88p stay at factory: with open gate they
    find none, as every rate that a version does not have."""
    base = file_60()
    more = file_quick_100(QUICK_120, 120)
    limit = [(ENC_LIMIT - 8, 8, 0, bytes.fromhex("1f0309ebe8020054"), b""), (ENC_LIMIT, 4, 1, bytes.fromhex("696aa752"), struct.pack("<I", 0x52A00009 | 0x4650 << 5)),
             (ENC_LIMIT + 4, 12, 0, bytes.fromhex("090090723f0309eb68020054"), b"")]
    return {"mp_av": base["mp_av"] + limit + more["mp_av"], "mp_lm": base["mp_lm"] + more["mp_lm"]}


# Where the coprocessor turns the class of a rate into the kind of its frames: 0 is 59.94, 1 is 50, 2 is 47.952 and 3 is 48. All six say the same: class 3
# (23.98p) is kind 2, class 4 (24.00p, which this camera does not have) is kind 3, and any other is what the camera is set to, NTSC or PAL.
# (the comparison with 4, the factory's; the move of 3, the factory's; what is between and around, which has to be there)
KIND_96 = ((0xB09754, "0428", 0xB09758, "0321", (0xB09750, "032803d0"), (0xB09756, "08bf"), (0xB0975A, "00e002210846")),
           (0xB09876, "0429", 0xB0987A, "0320", (0xB09870, "0329616103d0"), (0xB09878, "08bf"), (0xB0987C, "00e00220")),
           (0xB098CC, "0429", 0xB098D0, "0320", (0xB098C6, "0329e16303d0"), (0xB098CE, "08bf"), (0xB098D2, "00e00220")),
           (0xB099C4, "0429", 0xB099C8, "0323", (0xB099BC, "6161e563a26403d0"), (0xB099C6, "08bf"), (0xB099CA, "00e00223")),
           (0xB099D4, "042d", 0xB099D8, "0320", (0xB099CE, "032da36103d0"), (0xB099D6, "08bf"), (0xB099DA, "00e00220")),
           (0xB09A30, "0429", 0xB09A34, "0321", (0xB09A2C, "03291cd0"), (0xB09A32, "1cd1"), (0xB09A36, "1fe0")))


def kinds_96():
    """Class 5, that of 120, made of the kind of 47.952: sites and guards like clocks_96()'s.

    p96 as it first went to the camera (24-Dec-2026) changed the clocks of number 4 and nothing of this. With each frame the coprocessor writes down
    how long it lasts, and takes it from the class: for 120, 8,341 us and a group of four of 33,366. The clock gave 10,427 and 41,708. So it held the
    first stage of the picture late, frame after frame, and at the eleventh it starts the camera again on purpose (0x4B2D86). That was 0.75 s after
    S&Q was reached; the dump it left has those 33,366 in a register. Stabilisation, the screen and the encoder's level take the same kind.

    Class 4 is not used here: the comparison with 4 becomes one with 5, and its result the kind of 23.98p. For the other classes nothing changes, so
    it does no harm if one part of the code is seen changed a moment before another."""
    sites, guards = [], []
    for at, cmp4, to, mov3, *beside in KIND_96:
        c, m = bytes.fromhex(cmp4), bytes.fromhex(mov3)
        sites += [(at, c, bytes([5, c[1]])), (to, m, bytes([2, m[1]]))]
        guards += [(x, bytes.fromhex(b)) for x, b in beside]
    return sites, guards


def clocks_96():
    """The coprocessor's rate number 4, the one of 120 in NTSC: its clock of the system from 59.94 to 47.952 and the camera's from 119.88 to 95.904, both periods
    Sony's own (the author's notes, at the end). Sites and guards: (address, factory, new) and (address, factory).

    What goes with them, read in the coprocessor's code on 24-Dec-2026. The camera has two clocks of the system going at the same time, one of 59.94 and one
    of 47.952, and a switch between them. Which one a number needs is its group, in a table of its own: 0 is 59.94, 1 is 50 and 2 is 47.952 or 48. From one
    group to another the code picks how to change; within a group it does nothing. So number 4 has to go to group 2, with 23.98p's: left in group 0, the
    sensor would go at 95.904 and the screen and the recording at 59.94. Its flag, which only the two numbers of group 2 have, picks which of the two clocks'
    interrupts is attended. The last pair is how far into two pulses of the system each of two frames ends, in 1/180000 of a second, as for 120 and 100: 1/96 and 1/48."""
    rows = [struct.pack("<2I", n, s) for n, s in ((3, 3), (4, 0), (5, 0))]
    cam = [struct.pack("<3I", *x) for x in ((3, 7, 0), (4, 0, 1), (5, 0, 2))]
    new = struct.pack("<I", 3)
    group = [struct.pack("<2I", *x) for x in ((3, 2), (4, 0), (5, 0))]
    flag = [struct.pack("<2I", *x) for x in ((3, 1), (4, 0), (5, 0))]
    ends = [struct.pack("<I4H", *x) for x in ((4, 1500, 3000, 0, 0), (5, 750, 1500, 2250, 3000))]
    return [(0xCF22E8, rows[1][4:], new), (0xCF2358, cam[1][4:8], new), (0xCF2270, group[1][4:], group[0][4:]), (0xD00534, flag[1][4:], flag[0][4:]),
            (0xD00394, ends[0][4:8], struct.pack("<2H", 1875, 3750))], [(0xCF22DC, rows[0]), (0xCF22E4, rows[1][:4]), (0xCF22EC, rows[2]), (0xCF2348, cam[0]),
           (0xCF2354, cam[1][:4]), (0xCF235C, cam[1][8:]), (0xCF2360, cam[2]), (0xE77C04 + 120 + 36, struct.pack("<3I", 1, 563061, 1)),
           (0xCF21F8, struct.pack("<3I", 0, 2, 4)), (0xCF2228, struct.pack("<3I", 2, 0, 5)), (0xCF2240, struct.pack("<3I", 2, 2, 7)),      # from group, to group, how
           (0xCF2264, group[0]), (0xCF226C, group[1][:4]), (0xCF2274, group[2]), (0xD00528, flag[0]), (0xD00530, flag[1][:4]), (0xD00538, flag[2]),
           (0xD00390, ends[0][:4]), (0xD00398, ends[0][8:]), (0xD0039C, ends[1])]


def file_quick_100(rows=QUICK_100, capture=100):
    """The same picture, 3840x2560, in what S&Q at 100 needs for its slow motion: {"mp_av": [...], "mp_lm": [...]}, rows like parse_mp's.

    As in file_sq(): the driver's search takes for S&Q only the descriptors whose capture rate, at +0x0C, is not below the one asked for: in PAL
    those with 100 there. The ones for a file of 100p are in P100 already; these nineteen are every other one of 3840x2160 with 100, for files of
    25p and 50p. They already have both cores, so what changes is the height, the rows of the first core and the level: neither 5.1 nor 5.2 takes
    a picture of 38,400 blocks. XAVC S-I also needs its own row in libmpr.so's table of pictures, as in file_more(). The sensor works in the same
    two modes as in 4K at 100p (measured on 23-Dec-2026), and 3840 x 2560 x 100 is inside the 995,328,000 that the driver allows."""
    tall, half, size = struct.pack("<H", 2560), struct.pack("<H", 1280), bytes.fromhex("000f7008")
    av = []
    for n, key, lv in rows:
        avc, d = n < 380, DESC + DESC_STEP * n
        p = (0x3A4FA0 if avc else 0x3A51A0) + 0x100 * n
        av += [(d + 0x30, 4, 0, struct.pack("<I", key), b""), (d + 0x0C, 4, 0, struct.pack("<I", capture), b""), (d + 0x40, 4, 0, struct.pack("<I", 2), b""),
               (p + 0x04, 2, 0, size[:2], b"")]
        for at, o, w in ((d + 0x80, size[2:], tall), (p + 0x06, size[2:], tall), (p + 0x38, size[2:], tall), (p + 0x56, struct.pack("<H", 1072 if avc else 1088), half),
                         (p + (0x90 if avc else 0x8C), size[2:], tall), (p + (0xA7 if avc else 0x9E), bytes([lv]), bytes([60 if avc else 180]))):
            av.append((at, len(o), int(o != w), o, w))
    return {"mp_av": av, "mp_lm": [(COMB_SI - 4, 6, 0, bytes.fromhex("00000000000f"), b""), (COMB_SI + 2, 2, 1, size[2:], tall)]}


def sensor_100(ntsc: bool = False):
    """The sensor side of 3840 x 2560 at 100, or at 95.904: (sites, guards, offsets, records), from a design file of designs/. The sensor's mode number
    stays the factory's. The part of the rows that a 16:9 picture has, 27/32, goes in the stored records here, as every 4224 design has it."""
    name = "ogh2560_96_ntsc_v1" if ntsc else "ogh2560_100_pal_v3"
    d = json.loads((ROOT / f"designs/{name}.json").read_text(encoding="utf8"))
    need(d["design"] == name and d["build"] == "zve1_202" and d["artifact_sha256"] == SHA["cpapp-b.bin"], "100p: design of another build")
    ref = json.loads((LIBS / "zv_reference.json").read_text(encoding="utf8"))
    rows = [(int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"]]
    guards = []

    def register(a: int, reg: int) -> bytes:
        row, col = divmod(a - 0x10CDAF0, 16)                    # each row begins with the register it goes to
        need(col == 4 + 3 and int(ref["matrix"][row][0]) == reg, f"100p: {a:#x} is not that register's column 3")
        guards.append((a - col, struct.pack("<I", reg)))
        return bytes.fromhex(ref["matrix"][row][1])[3:4]
    for x in d["matrix"]:
        a = int(x["addr"], 16)
        need(register(a, int(x["register"], 16)) == bytes.fromhex(x["old"]), f"100p: {a:#x}: factory byte")
        rows.append((a, bytes.fromhex(x["old"]), bytes.fromhex(x["new"])))
    guards.append((0x10CDB07, register(0x10CDB07, 0x11BD92C)))   # the mode number has to be the factory's
    guards += [(a - 0x2C, struct.pack("<4H", 498, 0, 489, 489)) for a in (0xD4F318, 0xD4F588)]      # the table that the last line of the phase focus is in
    order = [int(x, 16) for x in ref["mode_ids"]]
    modes = [int(m, 16) for m in d["mode_ids"]]
    need(modes == [0x7E0, 0x7E2] and order.index(0x7E2) == order.index(0x7E0) + 1, "100p: the two modes do not follow one another")
    need([m for m, c in zip(order, ref["column_map"]) if c[0] == 3] == modes, "100p: column 3 serves other modes")
    for m in modes:                                             # the column map stays as it is
        guards.append((0xDCDD00 + 8 * order.index(m), struct.pack("<2I", 3, 3)))
    full = {int(m, 16): (bytes.fromhex(v["stock"]), bytes.fromhex(v["design"])) for m, v in d["stored_records"].items()}
    need(all(o[6:8] == n[6:8] == b"\x01\x01" for o, n in full.values()) and 2560 * 27 == 2160 * 32, "100p: the ratio of the stored records")
    full = {m: (o, n[:6] + bytes([27, 32]) + n[8:]) for m, (o, n) in full.items()}
    offs = [6, 7, *(int(o, 16) for o in d["record_offsets"])]
    for m, (o, n) in full.items():
        need(len(o) == len(n) == 0x170 and struct.unpack_from("<I", o, 0x24)[0] == m and all(o[i] == n[i] for i in range(0x170) if i not in offs), f"100p: stored record {m:#x}")
    return rows, guards, offs, [(m, bytes(full[m][0][i] for i in offs), bytes(full[m][1][i] for i in offs)) for m in modes]


def records_together(slow, quick):
    """The stored records of 24, 30 and 60p and those of 0x7e0 and 0x7e2 in one list: (offsets, records). The six follow one another in the camera's
    list, and the program writes the same offsets in all of them: where only the others change, a record is given its own factory byte."""
    ref = json.loads((LIBS / "zv_reference.json").read_text(encoding="utf8"))
    order = [int(x, 16) for x in ref["mode_ids"]]
    stock = {int(m, 16): bytes.fromhex(v["stock"]) for n in ("ogh2816_zv_30_v1", "ogh2560_96_ntsc_v1") for m, v in
             json.loads((ROOT / f"designs/{n}.json").read_text(encoding="utf8") if n.endswith("ntsc_v1") else json.dumps(design(n)))["stored_records"].items()}
    offs = sorted({*slow[0], *quick[0]})
    out = []
    for have, recs in (slow, quick):
        for m, o, n in recs:
            old = bytearray(stock[m])
            need(bytes(old[i] for i in have) == o, f"stored record {m:#x}: factory bytes")
            new = bytearray(old)
            for i, x in zip(have, n):
                new[i] = x
            out.append((m, bytes(old[i] for i in offs), bytes(new[i] for i in offs)))
    first = order.index(out[0][0])
    need(order[first:first + len(out)] == [m for m, _, _ in out], "the six stored records do not follow one another in the camera's list")
    return offs, out


COMBS = tuple(0x2B2CFC + 0x18 * n for n in (0, 2, 5, 7))         # rows of g_videoParamComb that the 4224 file changes
COMB_SI = 0x2B2CFC + 0x18 * 9                                  # XAVC S-I 4K. OpenGate Studio's og_xavcsi_zv_202 changes its height


# --------------------------------------------------------------------------- generate

def generate(rate: str, out: Path, collect: dict | None = None) -> dict:
    cfg = RATES[rate]
    sites: list[tuple] = []          # (step, dom, addr, old, new)
    guards: dict[tuple, bytes] = {}  # (dom, addr) -> bytes

    def add_guard(dom, addr, b):
        need(guards.get((dom, addr), b) == b, f"two different guards at {addr:#x}")
        guards[dom, addr] = b

    # N16, K16, S16: words of the coprocessor's RAM tables
    for step, name, idx in (*((("L16", "outsz2560_zv_v1", STEP_SIZE),) if cfg.get("p60") else      # 12,288,000 bytes: they fit the factory's planes
                              (("N16", "dmm7slot_zv_v5", STEP_PLANES), ("K16", "outsz4224_zv_v1", STEP_SIZE))), ("S16", "lcdfill_zv_v2", STEP_SCREEN)):
        words, g = parse_words(name)
        check_words(name, step, words, g)
        if cfg.get("by_mode"):                                 # these two stay at factory: code of our own answers for them, by the mode (by_mode)
            for a, o, _ in words:
                if a in (BY_MODE_SIZE, BY_MODE_FIT):
                    add_guard(DOM_CP, a, o)
            words = [w for w in words if w[0] not in (BY_MODE_SIZE, BY_MODE_FIT)]
        sites += [(idx, DOM_CP, a, o, n) for a, o, n in words]
        for a, b in g:
            add_guard(DOM_CP, a, b)
    need(design("dmm7slot_zv_v5")["dmmcfg_sha256"] == SHA["DmmCfg.bin"], "dmm7slot_zv_v5: DmmCfg.bin of another build")

    # H5: the sensor side and the stored record
    rows, offs, rec_old, rec_new, mode = parse_sites("ogh2816_zv_v1")
    d = design("ogh2816_zv_v1")
    need(d["artifact_sha256"] == SHA["cpapp-b.bin"], "ogh2816_zv_v1: cpapp-b.bin of another build")
    lib = pinned_library("H5")
    js = {int(p["addr"], 16): (bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"]}
    need(js == {a: (o, n) for a, _, o, n in rows}, "ogh2816_zv_v1: header and design file differ")
    for a, _, o, n in rows:
        need(o in lib and n in lib and struct.pack("<I", a) in lib, f"ogh2816_zv_v1 {a:#x}: not in H5's library")
    sr = d["stored_record"]
    so, sn = bytes.fromhex(sr["stock"]), bytes.fromhex(sr["design"])
    need(len(so) == len(sn) == d["record_size"] == 0x170, "stored record: size")
    need([i for i in range(len(so)) if so[i] != sn[i]] == offs, "stored record: offsets differ")
    need(bytes(so[i] for i in offs) == rec_old and bytes(sn[i] for i in offs) == rec_new, "stored record: bytes differ")
    need(rec_old in lib and rec_new in lib and struct.pack(f"<{len(offs)}H", *offs) in lib, "stored record: not in H5's library")
    need(mode == 0x8C0 == int(d["mode_id"], 16), "stored record: mode")
    records = [(mode, rec_old, rec_new)]
    if cfg.get("p30", True):
        old_offs = offs
        rows, offs, records = sensor_30((rec_old, rec_new), rows)
        need(offs == old_offs, "stored records: other offsets than in the 23.98p version")
    if cfg.get("p100"):                                        # nothing of the other rates: the sensor's other modes stay at factory. Not in p96: "beside"
        slow = (rows, offs, records)
        rows, g, offs, records = sensor_100(bool(cfg.get("ntsc")))
        if cfg.get("ntsc"):
            for part in (clocks_96(), kinds_96()):
                for have, more in zip((rows, g), part):
                    have += more
        rows = [(a, len(o), o, n) for a, o, n in rows]
        for a, b in g:
            add_guard(DOM_CP, a, b)
        if cfg.get("ntsc"):
            rows = slow[0] + rows
            offs, records = records_together(slow[1:], (offs, records))
    for a, _, o, n in rows:
        sites += [(STEP_SENSOR, DOM_CP, ra, ro, rn) for ra, ro, rn in runs(a, o, n)]

    # K19 / R19: av-cam.bin's data and libmpr.so
    if cfg.get("p60"):
        tabs = file_96() if cfg.get("ntsc") else file_100() if cfg.get("p100") else file_60()
        if cfg.get("quick"):
            more = file_quick_100()
            tabs = {k: tabs[k] + more[k] for k in tabs}
    else:
        tabs = parse_mp(cfg["design"])
        check_mp(cfg["design"], cfg["step"].split("+")[0], tabs)
        if cfg.get("add60"):
            tabs = {"mp_av": tabs["mp_av"] + file_60(at_4224=True) + (file_sq() if cfg.get("sq") else []), "mp_lm": tabs["mp_lm"]}
            if cfg.get("more"):
                more = file_more()
                tabs = {k: tabs[k] + more[k] for k in tabs}
    n_file = 0
    for tab, dom in (("mp_av", DOM_AVCAM), ("mp_lm", DOM_LIBMPR)):
        for off, n, kind, o, w in tabs[tab]:
            if kind:
                sites.append((STEP_FILE, dom, off, o[:n], w[:n]))
                n_file += 1
            else:
                add_guard(dom, off, o[:n])
    need(n_file == cfg["sites"], f"{cfg['design']}: {n_file} sites, expected {cfg['sites']}")
    if cfg.get("holds"):                                       # every place of the 23.98p version is there, with the same bytes
        here = {(s[1], s[2]): s[3:] for s in sites if s[0] == STEP_FILE}
        for tab, dom in (("mp_av", DOM_AVCAM), ("mp_lm", DOM_LIBMPR)):
            for off, n, kind, o, w in parse_mp(cfg["holds"])[tab]:
                need(not kind or here.get((dom, off)) == (o[:n], w[:n]), f"{cfg['design']}: {off:#x} of {cfg['holds']} is missing or changed")

    # ddxbase: the code in pieces, then the word that makes the coprocessor go through it
    at, code, live, old, new, g = hot_pixels(bool(cfg.get("p100")))
    sites += [(STEP_CAVE, DOM_CP, at + i, bytes(len(code[i:i + MAX_RUN])), code[i:i + MAX_RUN]) for i in range(0, len(code), MAX_RUN)]
    sites.append((STEP_PIXELS, DOM_CP, live, old, new))
    for a, b in g:
        add_guard(DOM_CP, a, b)
    if cfg.get("by_mode"):
        at, code, jumps, g = by_mode()
        sites += [(STEP_CAVE, DOM_CP, at + i, bytes(len(code[i:i + MAX_RUN])), code[i:i + MAX_RUN]) for i in range(0, len(code), MAX_RUN)]
        sites += [(STEP_PIXELS, DOM_CP, a, o, n) for a, o, n in jumps]
        for a, b in g:
            add_guard(DOM_CP, a, b)

    # agreement with OpenGate Studio, whose stock bytes come from the unpacked firmware
    sg, ss = studio_tables()
    known: dict[tuple, int] = {}
    for (dom, a), b in list(sg.items()) + list(ss.items()):
        for k, x in enumerate(b):
            known[dom, a + k] = x
    agree = 0
    for dom, a, b in [(s[1], s[2], s[3]) for s in sites] + [(dm, a, b) for (dm, a), b in guards.items()]:
        for k, x in enumerate(b):
            if (dom, a + k) in known:
                need(known[dom, a + k] == x, f"OpenGate Studio has another stock byte at dom {dom} {a + k:#x}")
                agree += 1

    # no two sites share a byte, and no guard covers a site
    seen: set[tuple] = set()
    for _, dom, a, o, n in sites:
        need(len(o) == len(n) and o != n and 1 <= len(o) <= MAX_RUN, f"site {a:#x}: length")
        for k in range(len(o)):
            need((dom, a + k) not in seen, f"two sites at {a + k:#x}")
            seen.add((dom, a + k))
    for (dom, a), b in guards.items():
        need(1 <= len(b) <= 16 and not any((dom, a + k) in seen for k in range(len(b))), f"guard {a:#x} covers a site")

    # L13: the raw write buffer, from Studio's header, checked against ArcaneLantern's
    dm = (STUDIO / "og_dmmwb.h").read_text(encoding="utf8")
    site = re.search(r"\{ 0x02580150u, \{([^}]*)\}, \{([^}]*)\} \}", dm)
    l13 = design("dmmwb_zv_v1")["sites"][0]
    need(int(l13["ram_address"], 16) == 0x2580150 and bytes.fromhex(l13["old"]) == hexbytes(site[1])
         and bytes.fromhex(l13["new"]) == hexbytes(site[2]), "dmmwb_zv_v1: Studio's header and the design file differ")
    need(struct.pack("<I", 0x2580150) + hexbytes(site[1]) + hexbytes(site[2]) in pinned_library("L13"),
         "dmmwb_zv_v1: row not in L13's library")
    need(not any(dom == DOM_CP and 0x2580144 <= a < 0x2580158 for dom, a in seen), "raw buffer record overlaps a site")

    if collect is not None:                                    # for tools/gen_all.py, which puts three versions together: nothing is written
        collect |= {"sites": sites, "guards": guards, "offs": offs, "records": records}
        return {}

    # write
    out.mkdir(parents=True, exist_ok=True)
    sites.sort(key=lambda s: (s[0], s[1], s[2]))
    pool, where = bytearray(), {}

    def put(b: bytes) -> int:
        if b not in where:
            where[b] = len(pool)
            pool.extend(b)
        return where[b]

    grow = [(dom, len(b), put(b), a) for (dom, a), b in sorted(guards.items())]
    srow = [(dom, len(o), step, put(o), put(n), a) for step, dom, a, o, n in sites]
    need(len(pool) < 65536, "pool too large")
    need(not cfg.get("tight") or len(pool) <= 1 << 13 and all(a < 1 << 26 and n < 1 << 6 for _, n, _, _, _, a in srow) and len(STEP_NAMES) <= 1 << 3, "a site does not fit in 8 bytes")
    head = f"/* Generated by tools/gen_4224.py (4224 x 2816, encoder step {cfg['step']}). Do not edit. */"
    per_step = {i: sum(1 for s in sites if s[0] == i) for i in range(1, len(STEP_NAMES))}
    L = [head, "#ifndef OG_SITES_H", "#define OG_SITES_H", "#include <stdint.h>", "",
         "enum { DOM_CP = 0, DOM_AVCAM = 2, DOM_LIBMPR = 3 };",
         "enum { " + ", ".join(f"STEP_{n.upper()} = {i}" for i, n in STEP_NAMES.items()) + f", STEP_COUNT = {len(STEP_NAMES)} }};",
         f"#define OG_GUARD_COUNT {len(grow)}u", f"#define OG_SITE_COUNT  {len(srow)}u", f"#define OG_MAX_RUN     {MAX_RUN}u", "",
         "struct og_guard { uint8_t dom; uint8_t len; uint16_t off; uint32_t addr; };",
         "struct og_site  { uint8_t dom; uint8_t len; uint8_t step; uint8_t pad; uint16_t old_off; uint16_t new_off; uint32_t addr; };" if not cfg.get("tight") else
         "struct og_site  { uint64_t dom : 2, len : 6, step : 3, pad : 1, old_off : 13, new_off : 13, addr : 26; };     /* 8 bytes, not 12: room in the helper that carries it */", "",
         f"static const uint8_t OG_POOL[{len(pool)}] = {{"]
    L += ["    " + hx(bytes(pool[i:i + 16])) + "," for i in range(0, len(pool), 16)]
    L += ["};", "", "static const struct og_guard OG_GUARDS[OG_GUARD_COUNT] = {"]
    L += [f"    {{ {dom}, {n}, {o}u, 0x{a:08x}u }}," for dom, n, o, a in grow]
    L += ["};", "", "static const struct og_site OG_SITES[OG_SITE_COUNT] = {"]
    L += [f"    {{ {dom}, {n}, {st}, 0, {oo}u, {no}u, 0x{a:08x}u }}," for dom, n, st, oo, no, a in srow]
    L += ["};", "#endif", ""]
    (out / "og_sites.h").write_text("\n".join(L), encoding="utf8", newline="\n")

    R = [head, "#ifndef OG_L5_RECORDS_H", "#define OG_L5_RECORDS_H", "#include <stdint.h>",
         "#define L5_IMAGER        0x017f1f64u", "#define L5_CTRL_DRVPARAM 0x684u", "#define L5_REC           0x170u",
         "#define L5_CP_LO         0x00108000u", "#define L5_CP_HI         0x10000000u",
         f"#define REC_COUNT {len(records)}u     /* one after the other in the camera's list, in this order */",
         "static const uint32_t rec_modes[REC_COUNT] = { " + ", ".join(f"0x{r[0]:x}u" for r in records) + " };", f"#define REC_BYTES {len(offs)}u",
         "static const uint16_t rec_offs[REC_BYTES] = { " + ", ".join(hex(o) for o in offs) + " };",
         *(line for name, k in (("rec_stock", 1), ("rec_new", 2)) for line in
           (f"static const uint8_t {name}[REC_COUNT][REC_BYTES] = {{", *("    { " + hx(r[k]) + " }," for r in records), "};")), "#endif", ""]
    (out / "og_l5_records.h").write_text("\n".join(R), encoding="utf8", newline="\n")
    st5 = (STUDIO / "og_l5_records.h").read_text(encoding="utf8")
    for k in ("L5_IMAGER        0x017f1f64u", "L5_CTRL_DRVPARAM 0x684u", "L5_REC           0x170u"):
        need(k in st5, f"OpenGate Studio has another {k.split()[0]}")

    (out / "og_dmmwb.h").write_text(dm.replace("/* Auto-generated by gen_target.py for ZV-E1 2.02 DMM raw write buffer. Do not edit. */",
                                               head + "\n/* Taken from OpenGate Studio (GPL v3), byte for byte. */"), encoding="utf8", newline="\n")
    bc = (STUDIO / "body_config.h").read_text(encoding="utf8")
    need('#define OG_BODY_NAME            "ZV-E1 2.02"' in bc, "body_config.h: not the ZV-E1's")
    picture = "4224x2816 24-60p, 16:9 otherwise"
    bc = bc.replace('#define OG_BODY_NAME            "ZV-E1 2.02"',
                    '#define OG_BODY_NAME            "ZV-E1 2.02"\n'
                    f'#define OG_PICTURE              "{picture}"\n'
                    '#define OG_RATE_TEXT            "300M"' +
                    f'\n#define OG_RECORD_TEXT          "{records[0][0]:#x}"\n#define OG_ON_SCREEN            "OPEN GATE 4224"')
    bc = bc.replace("/* Auto-generated by gen_target.py for ZV-E1 2.02. Do not edit. */", head)

    (out / "body_config.h").write_text(bc, encoding="utf8", newline="\n")
    res = {"rate": rate, "encoder_step": cfg["step"], "guards": len(grow), "sites": len(srow), "pool": len(pool),
           "sites_per_step": {STEP_NAMES[i]: n for i, n in per_step.items()},
           "bytes_changed": sum(len(s[3]) for s in sites), "bytes_that_agree_with_studio": agree}
    (out / "tables.json").write_text(json.dumps(res, indent=1), encoding="utf8", newline="\n")
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", choices=("4224", "all"), default="all")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out = a.out or ROOT / "build" / (FOLDERS | {"all": "t300"})[a.rate]
    try:
        if a.rate == "all":                                   # every version in one: tools/gen_all.py
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import gen_all
            res = gen_all.generate(out)
        else:
            res = generate(a.rate, out)
    except Mismatch as e:
        print("STOP:", e)
        return 1
    print("GEN  ", json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
