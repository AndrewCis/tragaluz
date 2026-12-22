#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the persistent daemon's tables for 4224 x 2816 on a ZV-E1 2.02 (NTSC, 23.98p).

No Sony firmware file is read. Every byte comes from three sources that must agree:

  1. the ArcaneLantern design files            upstream/arcanelantern/designs/*.json
  2. the headers their helpers are built from  upstream/arcanelantern/helper/expected_*.h
  3. the pinned helper libraries themselves    upstream/arcanelantern/helper_zv/libJit_zv_*.so
     (the exact files that ran on the owner's camera in December 2026)

and, where OpenGate Studio has the same site or guard, with its generated tables too. Any
disagreement stops the generator.

Steps, in the order the camera has accepted them: L13, N16, H5, K16, K19 or R19, S16. After them, the hot pixel fix
(ddxbase): its code first, and last the one word that makes the coprocessor use it.

The two versions "30p300" and "30pnormal" also change what 29.97p uses. They are for RAM tests only: tools/build.py makes no installer
for them. Their sensor and encoder tables come from Maximapple's public work (branch feat/og-30p-zv, commit 7ec7b25f; GPL v3), kept in
upstream/maximapple_og30p, with the same agreement between design file, header and library, and two more checks: the sensor's places and
records are those of ArcaneLantern's designs for 23.98p and for 25p together, and every place of the 23.98p version is there, unchanged.

The version "60p" records 3840 x 2560 at 59.94p, and is for RAM tests only as well (the author's notes, phase 3). It ran on the owner's
camera on 21-Dec-2026. Its sensor side is the one of the 29.97p versions, which ran on the owner's camera on 21-Dec-2026 with the sensor at 59.94 frames a
second; its size is ArcaneLantern's outsz2560; its encoder side is put together in file_60().

The version "60p4224" is "30p300" and, besides, the 13 descriptors of 59.94p with the rule of the 4224 x 2816 file: the three rates at that
size, 59.94p with the menu's bit rate. For RAM tests only (phase 4).

The version "3en1" is "60p4224" and, besides, the ten descriptors that S&Q asks for in a 23.98p file (file_sq()); and its program also
gives the half press of the shutter by itself on going to movie (-DOG_AUTO_HALF, in tools/build.py). For RAM tests only as well.

The version "sq72" is "3en1" with one thing changed: the sensor mode of S&Q at 60 (and of movie at 29.97p and 59.94p) runs at 71.93 frames
a second in place of 59.94 (sensor_72()). It is meant only for S&Q with the capture at 60 in a 23.98p file, where every frame of the
sensor is kept: three times slower. Made on 22 December 2026 (the author's notes, step 2); it has not run on a camera. For RAM tests only.

The version "fluido" is "3en1" and, besides, what is missing to change the format freely with open gate on (the author's notes, stage 2):
the 19 descriptors of file_more() (XAVC S-I 4K, and S&Q in files of 29.97p and 59.94p) and the row of XAVC S-I 4K in libmpr.so; its program
also gives the half press on coming back from S&Q at 60 to movie at 23.98p (-DOG_DIAL). For RAM tests only.

The version "completo" is "fluido" with a way out for the rates that open gate does not cover (4K at 119.88p, HD; the author's notes, stage 3). The
size of the 4K picture and the rear screen's fit are not changed as data: a small piece of code in the coprocessor answers by the sensor's mode
(by_mode(), src/og_by_mode.s). And its program (-DOG_ASIDE) puts the encoder side back at factory when the sensor leaves the two modes of open
gate, and there again on the way back. It is the one meant to be installed: it has an installer, which carries the program compressed. An
earlier form, without that code, ran on the owner's camera on 22 December 2026 and did not protect 119.88p. This one has not run on a camera.

Usage: gen_4224.py --rate 300 | normal | 30p300 | 30pnormal | 60p | 60p4224 | 3en1 | sq72 | fluido | completo   [--out build/r300]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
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
MARK_LEN = 8                                                   # digits of the program's MD5 in the start line

RATES = {
    "300": {"step": "R19", "design": "ogfile4224r300_zv_v1", "text": "300M", "sites": 251},
    "normal": {"step": "K19", "design": "ogfile4224_zv_v1", "text": "normal", "sites": 218},
    "30p300": {"step": "WR19", "design": "ogfile4224r300_zv_v2", "text": "300M", "sites": 364, "p30": True, "holds": "ogfile4224r300_zv_v1"},
    "30pnormal": {"step": "W19", "design": "ogfile4224_zv_v2", "text": "normal", "sites": 316, "p30": True, "holds": "ogfile4224_zv_v1"},
    "60p": {"step": "M19+Y19", "design": "ogfile2560_60p_zv_v1", "text": "normal", "sites": 198, "p30": True, "p60": True},
    "60p4224": {"step": "WR19+Y19", "design": "ogfile4224r300_zv_v2", "text": "300M", "sites": 455, "p30": True, "add60": True, "holds": "ogfile4224r300_zv_v1"},
}
RATES["3en1"] = RATES["60p4224"] | {"half": True, "sq": True, "sites": 455 + 10 * 6}
RATES["sq72"] = RATES["3en1"] | {"fps72": True}
RATES["fluido"] = RATES["3en1"] | {"more": True, "tight": True, "sites": 455 + (10 + 19) * 6 + 1}
RATES["completo"] = RATES["fluido"] | {"whole": True, "by_mode": True}
FOLDERS = {"300": "r300", "normal": "normal", "30p300": "p30r300", "30pnormal": "p30normal", "60p": "p60normal", "60p4224": "p60r300", "3en1": "u3r300", "sq72": "s72r300", "fluido": "f3r300", "completo": "c300"}      # under build/ and dist/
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


def hot_pixels():
    """ddxbase: (code address, code, commit address, commit stock, commit changed, guards).

    The code is assembled from its author's source (tools/cave_pixeles.py). OpenGate Studio has it too, at another address:
    both must be the same instructions with the same destinations."""
    c = json.loads((ROOT / "upstream/ddxbase_pr49/cave.json").read_text(encoding="utf8"))
    d = json.loads((ROOT / "upstream/studio_repo/designs/ddxbase_zv_202.json").read_text(encoding="utf8"))
    need(d["build"] == "zve1_202" and d["cpapp_sha256"] == SHA["cpapp-b.bin"], "ddxbase: cpapp-b.bin of another build")
    at, code = int(c["cave"], 16), bytes.fromhex(c["bytes"])
    sites = d["step1_cave"]["sites"]
    at2, code2 = int(sites[0]["ram_address"], 16), b"".join(bytes.fromhex(s["new"]) for s in sites)
    need(all(int(s["ram_address"], 16) == at2 + 4 * i and s["old"] == "00000000" for i, s in enumerate(sites)), "ddxbase: Studio's code has gaps")
    need(len(code) == len(code2) == 176, "ddxbase: length of the code")
    i = calls = 0
    while i < len(code):
        if code[i:i + 2] == code2[i:i + 2] and code[i + 2:i + 4] == code2[i + 2:i + 4]:
            i += 2
            continue
        if code[i:i + 2] == code2[i:i + 2]:            # only the second half differs: look from the next one
            h = struct.unpack("<H", code[i:i + 2])[0]
            if h >> 11 != 0b11110:
                i += 2
                continue
        need(branch_target(at + i, code[i:i + 4]) == branch_target(at2 + i, code2[i:i + 4]), f"ddxbase: the two copies differ at +{i:#x}")
        i, calls = i + 4, calls + 1
    need(calls == 5, f"ddxbase: {calls} calls out of the code, expected 5")
    w = d["step2_commit"]["sites"]
    live, old, new = int(c["commit_at"], 16), bytes.fromhex(w[0]["old"]), bytes.fromhex(c["commit_bytes"])
    need(len(w) == 1 and int(w[0]["ram_address"], 16) == live and live % 4 == 0, "ddxbase: commit word")
    need(branch_target(live, new) == (at, False) and branch_target(live, bytes.fromhex(w[0]["new"])) == (at2, False), "ddxbase: the commit word does not go to the code")
    need(CP_CODE[0] <= live and CP_CODE[0] <= at and at + len(code) + 16 <= CP_CODE[1], "ddxbase: outside the part that the coprocessor may run")
    guards = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d["step2_commit"]["guards"]]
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


def sensor_72(rows, records, offs):
    """The same with modes 0x820 and 0x2820 at 71.93 frames a second: 3192 lines a frame, of the length that 0x8c0 has (313 and 34/57 clocks).

    The line is that of the 23.98p version, so what depends only on it is copied from that mode's record; and the frame takes 3192/4788 of
    its time: 72 MHz / (313.596 x 3192) = 71.93. The 2832 rows are read in 12.34 ms of the 13.90, 89 %; Sony's own 4K at 120p takes 92 %. The
    fields that follow from the length of the frame are the rules that all of the camera's 39 factory records keep, checked here on them:
    a quarter of the lines, and the frame in clocks of 128 MHz, rounded up, and in thousands of them. The last ones are 0xd0, 0xf0,
    0x13c and 0x15c: no other version changes them, because the others keep the factory's frames a second in every mode."""
    lines, d = 3192, design("ogh2816_zv_30_v1")
    word = lambda b, o, f="<I": struct.unpack_from(f, b, o)[0]
    quarter, period, thousands = (0xC6, 0xC8, 0xEC, 0x132, 0x134, 0x158), (0xD0, 0x13C), (0xF0, 0x15C)

    def frame(b):                                              # in 128 MHz clocks, rounded up: whole numbers only
        p = b[0x31] or 1
        return -(-(word(b, 0x28) * p + (b[0x32] if b[0x31] else 0)) * word(b, 0x2C) * 128 // (36 * p))

    def follows(b):
        t = frame(b)
        return ({word(b, o, "<H") * 4 for o in quarter} == {word(b, 0x2C)} and {word(b, o) for o in period} == {t}
                and {word(b, o, "<H") for o in thousands} == {round(t / 1000)})
    ref = json.loads((LIBS / "zv_reference.json").read_text(encoding="utf8"))
    full = {int(m, 16): (bytes.fromhex(v["stock"]), bytes.fromhex(v["design"])) for m, v in d["stored_records"].items()}
    need(len(ref["emulated_stock_records"]) == 39 and all(follows(bytes.fromhex(x)) for x in ref["emulated_stock_records"].values())
         and all(follows(n) for _, n in full.values()), "71.93: the rules of the frame's length")
    like, order = full[0x8C0][1], [int(x, 16) for x in ref["mode_ids"]]
    row = like[0x28:0x2C] + struct.pack("<I", lines) + like[0x30:0x34]
    need(lines % 4 == 0 and lines % like[0x31] == 0, "71.93: lines")
    for m in (0x820, 0x2820):
        old = full[m][1]
        b = bytearray(like)
        b[0x24:0x28] = struct.pack("<I", m)
        b[0x28:0x40] = row + row
        for places, form, v in ((quarter, "<H", lines // 4), (period, "<I", frame(b)), (thousands, "<H", round(frame(b) / 1000))):
            for o in places:
                struct.pack_into(form, b, o, v)
        need(follows(b) and frame(b) == 3559112 and b[0xE8:0xEC] == like[0xE8:0xEC], "71.93: the new record")
        need({i for i in range(0x170) if b[i] != old[i]} <= TIMED | {0xF2, 0xF6}, f"71.93: another difference than the timing in {m:#x}")
        full[m] = full[m][0], bytes(b)
        at = TIMING_59 + 24 * order.index(m)
        need(sum(a == at and n == old[0x28:0x40] for a, _, _, n in rows) == 1, f"71.93: the timing row of {m:#x}")
        rows = [(a, ln, o, row + row if a == at else n) for a, ln, o, n in rows]
    offs = sorted(set(offs) | {i for o, n in full.values() for i in range(0x170) if o[i] != n[i]})
    return rows, offs, [(m, bytes(full[m][0][i] for i in offs), bytes(full[m][1][i] for i in offs)) for m, _, _ in records]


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
    bit rates stay: each picture has 57 % of the bits for each pixel that it has in 16:9. There is no HEVC at 29.97p on this camera's menu."""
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


COMBS = tuple(0x2B2CFC + 0x18 * n for n in (0, 2, 5, 7))         # rows of g_videoParamComb that the 4224 file changes
COMB_SI = 0x2B2CFC + 0x18 * 9                                  # XAVC S-I 4K. OpenGate Studio's og_xavcsi_zv_202 changes its height


# --------------------------------------------------------------------------- generate

def generate(rate: str, out: Path) -> dict:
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
    if cfg.get("p30"):
        old_offs = offs
        rows, offs, records = sensor_30((rec_old, rec_new), rows)
        need(offs == old_offs, "stored records: other offsets than in the 23.98p version")
        if cfg.get("fps72"):
            rows, offs, records = sensor_72(rows, records, offs)
    for a, _, o, n in rows:
        sites += [(STEP_SENSOR, DOM_CP, ra, ro, rn) for ra, ro, rn in runs(a, o, n)]

    # K19 / R19: av-cam.bin's data and libmpr.so
    if cfg.get("p60"):
        tabs = file_60()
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
    at, code, live, old, new, g = hot_pixels()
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
    head = f"/* Generated by tools/gen_4224.py ({"3840 x 2560" if cfg.get("p60") else "4224 x 2816"}, encoder step {cfg['step']}). Do not edit. */"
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

    one = len(records) == 1
    pairs = bool(cfg.get("fps72"))                             # what is written is the same for the two modes of each pair: kept once
    need(not pairs or len(records) == 4 and all(records[i][2] == records[i + 1][2] for i in (0, 2)), "stored records: not in pairs")
    table = lambda name, k: ([f"static const uint8_t {name}[REC_BYTES]{'' if name == 'rec_stock' else '  '} = {{ " + hx(records[0][k]) + " };"] if one else
                             ["#define REC_NEW_PAIRS 1"] * (pairs and k == 2) + [f"static const uint8_t {name}[{'REC_COUNT / 2' if pairs and k == 2 else 'REC_COUNT'}][REC_BYTES] = {{"] +
                             ["    { " + hx(r[k]) + " }," for r in (records[::2] if pairs and k == 2 else records)] + ["};"])
    R = [head, "#ifndef OG_L5_RECORDS_H", "#define OG_L5_RECORDS_H", "#include <stdint.h>",
         "#define L5_IMAGER        0x017f1f64u", "#define L5_CTRL_DRVPARAM 0x684u", "#define L5_REC           0x170u",
         "#define L5_CP_LO         0x00108000u", "#define L5_CP_HI         0x10000000u",
         *([f"#define REC_MODE  0x{mode:x}u"] if one else
           [f"#define REC_COUNT {len(records)}u     /* one after the other in the camera's list, in this order */",
            "static const uint32_t rec_modes[REC_COUNT] = { " + ", ".join(f"0x{r[0]:x}u" for r in records) + " };"]), f"#define REC_BYTES {len(offs)}u",
         "static const uint16_t rec_offs[REC_BYTES] = { " + ", ".join(hex(o) for o in offs) + " };",
         *table("rec_stock", 1), *table("rec_new", 2), "#endif", ""]
    (out / "og_l5_records.h").write_text("\n".join(R), encoding="utf8", newline="\n")
    st5 = (STUDIO / "og_l5_records.h").read_text(encoding="utf8")
    for k in ("L5_IMAGER        0x017f1f64u", "L5_CTRL_DRVPARAM 0x684u", "L5_REC           0x170u"):
        need(k in st5, f"OpenGate Studio has another {k.split()[0]}")

    (out / "og_dmmwb.h").write_text(dm.replace("/* Auto-generated by gen_target.py for ZV-E1 2.02 DMM raw write buffer. Do not edit. */",
                                               head + "\n/* Taken from OpenGate Studio (GPL v3), byte for byte. */"), encoding="utf8", newline="\n")
    bc = (STUDIO / "body_config.h").read_text(encoding="utf8")
    need('#define OG_BODY_NAME            "ZV-E1 2.02"' in bc, "body_config.h: not the ZV-E1's")
    picture = "3840x2560 59.94p" if cfg.get("p60") else "4224x2816 23.98p/29.97p/59.94p" if cfg.get("add60") else "4224x2816 23.98p/29.97p" if cfg.get("p30") else "4224x2816 23.98p"
    if cfg.get("half"):
        picture += "+half"
    if cfg.get("fps72"):
        picture = "4224x2816 23.98p/71.93 S&Q"
    if cfg.get("more"):
        picture += "+dial"
    if cfg.get("whole"):
        picture = "4224x2816 24-60p, 16:9 otherwise"
    bc = bc.replace('#define OG_BODY_NAME            "ZV-E1 2.02"',
                    '#define OG_BODY_NAME            "ZV-E1 2.02"\n'
                    f'#define OG_PICTURE              "{picture}"\n'
                    f'#define OG_RATE_TEXT            "{cfg["text"]}"' +
                    ('' if one else f'\n#define OG_RECORD_TEXT          "{records[0][0]:#x}"\n#define OG_ON_SCREEN            "OPEN GATE {"4224" if cfg.get("whole") else "72 SQ 60" if cfg.get("fps72") else "FLUIDO" if cfg.get("more") else "2560 60P" if cfg.get("p60") else "24-30-60P" if cfg.get("half") else "4224 60P" if cfg.get("add60") else "4224 30P"}"'))
    bc = bc.replace("/* Auto-generated by gen_target.py for ZV-E1 2.02. Do not edit. */", head)

    # the factory bytes of the start-up script: Studio's, checked. The script with our line is made in start_script(), once the program exists
    (out / "body_config.h").write_text(bc, encoding="utf8", newline="\n")
    if (STUDIO / "og_bt_stock.h").exists():                    # not in the public copy, which has no installer: nothing else needs it
        factory_script(out, bc)

    res = {"rate": rate, "encoder_step": cfg["step"], "guards": len(grow), "sites": len(srow), "pool": len(pool),
           "sites_per_step": {STEP_NAMES[i]: n for i, n in per_step.items()},
           "bytes_changed": sum(len(s[3]) for s in sites), "bytes_that_agree_with_studio": agree}
    (out / "tables.json").write_text(json.dumps(res, indent=1), encoding="utf8", newline="\n")
    return res


def factory_script(out: Path, bc: str) -> None:
    stock_h = (STUDIO / "og_bt_stock.h").read_text(encoding="utf8")
    stock = hexbytes(re.search(r"OG_BT_STOCK\[\d+\] = \{([^}]*)\}", stock_h)[1])
    want = hexbytes(re.search(r"OG_BT_STOCK_SHA256\[32\] = \{([^}]*)\}", bc)[1])
    need(hashlib.sha256(stock).digest() == want and len(stock) == 1475, "factory startBTCore.sh: SHA-256")
    (out / "og_bt_stock.h").write_text(stock_h, encoding="utf8", newline="\n")


def start_script(stock: bytes, program: bytes) -> tuple[bytes, int]:
    """The factory script with the line that starts this program, and where in it the digits of the program's sum are.

    It differs from the factory one in its last 512-byte sector only. OpenGate Studio rewrites all three sectors: power lost in the middle
    of that write can leave some old and some new, and in three of those six mixes Bluetooth does not start. With one sector there is no
    mix: it is the factory script or ours. The Bluetooth commands stay as they are; the room comes from spaces, from if/then written as
    &&, and from one echo to a log, only for DEBUG with NOTLOAD.

    The line waits up to a minute for /setting, like Studio's, and starts the program only if its MD5 is the right one. When a program
    crashes, the camera's kernel reads the program's own file, and if its end is missing the kernel crashes too, at every switch-on
    (the author's notes). A whole file does not do that. `busybox md5sum` and not `md5sum`: the camera has no link with that name."""
    cut = stock.rindex(b"g/bsa_log.txt &\n    else\n")
    need(cut == 1024 and len(stock) == 1475, "factory startBTCore.sh: the last sector is not the one known")
    digits = hashlib.md5(program).hexdigest()[:MARK_LEN].encode()
    part = hashlib.md5()
    for i in range(len(program)):                              # no shorter piece of the program may pass for the whole
        need(part.hexdigest()[:MARK_LEN].encode() != digits, f"the first {i} bytes of the program have the same digits")
        part.update(program[i:i + 1])
    line = (b"(P=/setting/opengated;n=0;until [ $((n+=1)) = 60 ];do case `busybox md5sum<$P` in " + digits +
            b"*)exec $P --from-fserr;;esac;sleep 1;done)<>/dev/null >&0 2>&0&\n")
    tail = (b"g/bsa_log.txt &\nelse\n"
            b"[ -e /log/snoop.cfa ] && mv -f /log/snoop.cfa /log/snoop_previous.cfa\n"
            b"[ -e /log/bsa_log.txt ] && mv -f /log/bsa_log.txt /log/bsa_log_previous.txt\n"
            b"/usr/bin/bsa_server -r 14 -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -b /log/snoop.cfa -all=5 > /log/bsa_log.txt &\n"
            b"fi\nfi\n") + line
    room = len(stock) - cut - len(tail)
    need(room >= 0, f"the start line does not fit in the last sector, by {-room} bytes")
    script = stock[:cut] + tail + b"\n" * room
    need(len(script) == len(stock) and b"\r" not in script and script.startswith(b"#!/bin/sh\n") and script.endswith(b"\n"), "bt_inplace.sh")
    return script, script.index(digits + b"*)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", choices=sorted(RATES), default="300")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out = a.out or ROOT / "build" / FOLDERS[a.rate]
    try:
        res = generate(a.rate, out)
    except Mismatch as e:
        print("STOP:", e)
        return 1
    print("GEN  ", json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
