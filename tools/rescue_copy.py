# SPDX-License-Identifier: GPL-3.0-or-later
"""Opens what `permanent.py copy` brought, which only reads, and checks on the PC that it serves to mend that camera, before it is needed.

    rescue_copy.py <folder of the report>

Everything in it is Sony's or of that one camera: it stays in the folder of the report, it is not shown, and it is not to be shared."""
from __future__ import annotations

import hashlib
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from start_script import FACTORY, LENGTH, NotGood, ask, pieces  # noqa: E402

# the names are in Spanish because these are the bytes that ran on a real camera (src/rescue_copy.c). cruda: ciphered, as it is on the memory
PIECES = {"arranque": 65536, "tabla": 4096, "cabeza_cruda": 4096, "cabeza": 4096, "cabeza_desde_todo": 4096, "zona_cruda": 65536, "zona": 65536, "zona_desde_todo": 65536}
KEY_AT = 0x200
MARK, PIECE, FIRST, CARRIED = b"OGREPONE", 4096, 4, 8          # the hole of src/mend.c


def number(raw: bytes, file: str) -> int:
    m = re.search(rb"file " + re.escape(file.encode()) + rb" bytes=\d+\n== raw \w+ \d+\n(\d+)\n", raw)
    ask(m is not None, f"{file} is missing")
    return int(m[1])


def opened(raw: bytes) -> dict:
    """What the rescue needs, or NotGood. Everything is checked in two ways."""
    p = pieces(raw)
    for n, length in PIECES.items():
        ask(n in p and len(p[n][1]) == length, f"the piece «{n}» is missing or is not whole")
    start, size = number(raw, "/sys/class/block/pnflasha15/start"), number(raw, "/sys/class/block/pnflasha15/size")
    # the memory's own table of partitions says the same as the system: the 15th is entry 14, of 16 bytes each, from byte 32
    table = p["tabla"][1]
    ask(table[:8] == b"82462.00" and struct.unpack_from("<II", table, 32 + 14 * 16) == (start, size), "the table of partitions does not say where the script's disk begins")
    # the factory script is where it is thought to be, inside the 64 KB
    place, clear = p["zona"]
    two = place // 1024 + 32
    ask(place % 4096 == 0, "the 64 KB do not begin at a piece of 4 KB")
    hits = [d for d in range(two, two + 4) if hashlib.sha256(clear[(d - 1) * 1024 - place:][:LENGTH]).hexdigest() == FACTORY]
    ask(len(hits) == 1, "the factory script is not in the 64 KB. Is something installed? The copy is made before installing")
    # ciphered, and in its place counting from the start of the memory
    ask(p["zona_cruda"][0] == place and p["zona_desde_todo"][0] == start * 512 + place and p["cabeza_desde_todo"][0] == start * 512, "the pieces are not of the same place")
    ask(p["zona_cruda"][1] == p["zona_desde_todo"][1] and p["cabeza_cruda"][1] == p["cabeza_desde_todo"][1], "read in the two ways, the bytes are not the same")
    raw_zone, head = p["zona_cruda"][1], p["cabeza"][1]
    ciphered = raw_zone != clear
    ask(head[1024 + 56:1024 + 58] == b"\x53\xef" and not any(head[:1024]), "the head of the disk is not the one expected")
    if ciphered:
        same = sum(raw_zone[i:i + 16] == clear[i:i + 16] for i in range(0, len(clear), 16))
        ask(same == 0 and p["cabeza_cruda"][1][:1024] != bytes(1024), "one part comes ciphered and another does not")
    # this camera's key: 4 bytes and their check, at the beginning of its first program
    a = p["arranque"][1]
    ask(zlib.crc32(a[KEY_AT:KEY_AT + 8]) == 0xFFFFFFFF and any(a[KEY_AT:KEY_AT + 4]), "the key for the start over the cable is not where the α7 IV has it, or does not pass its check")
    return {"key": struct.unpack_from("<I", a, KEY_AT)[0], "from": start + place // 512, "zone": raw_zone, "table": table[:512], "disk_sector": start,
            "head": p["cabeza_cruda"][1][:2048], "head_clear": head[:2048], "script": (hits[0] * 1024 - place) // 4096, "ciphered": ciphered, "place": place, "zone_clear": clear}


def script(raw: bytes) -> bytes:
    """The factory script, from a copy of this camera."""
    zone = opened(raw)["zone_clear"]
    return next(b for i in range(0, len(zone), 1024) if hashlib.sha256(b := zone[i:i + LENGTH]).hexdigest() == FACTORY)


def why_not(raw: bytes) -> str | None:
    """Why this copy does not serve, or None."""
    try:
        opened(raw)
    except (NotGood, struct.error) as e:
        return str(e)
    return None


def report(raw: bytes, folder: Path) -> bool:
    why = why_not(raw)
    if why:
        print(f"THIS COPY DOES NOT SERVE for a rescue: {why}. The camera did not change: this only read.")
        return False
    print("The copy SERVES. The 64 KB around the script, read in two ways, are the same, the script is the factory one, and this camera's key passes its check.")
    print(f"Keep a copy of the whole folder {folder} outside this PC. Do not share it: it is of this one camera, and holds pieces of Sony's files.")
    return True


def fill(empty: Path, sha: str, folder: Path) -> Path:
    """A copy of the helper of `compare` or `mend` with this camera's copy in it, kept in the folder of that report."""
    b, r = empty.read_bytes(), opened((folder / "readcheck_result.txt").read_bytes())
    ask(hashlib.sha256(b).hexdigest() == sha, f"{empty.name} is not the one that was published")
    t = [r["zone_clear"][i:i + PIECE] for i in range(0, len(r["zone_clear"]), PIECE)]
    plan = MARK + struct.pack("<II", 1, r["place"] // PIECE) + hashlib.sha256(r["head_clear"]).digest() + b"".join(hashlib.sha256(x).digest() for x in t)
    if b"mend what is around" in b:
        plan += b"".join(t[FIRST:FIRST + CARRIED])
    at = b.index(MARK)
    ask(b.count(MARK) == 1 and b[at + 8:at + len(plan)] == bytes(len(plan) - 8), "the helper's hole is not empty")
    out = folder / "mend" / empty.name
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(b[:at] + plan + b[at + len(plan):])
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit(__doc__)
    return 0 if report((Path(argv[0]) / "readcheck_result.txt").read_bytes(), Path(argv[0])) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
