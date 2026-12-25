# SPDX-License-Identifier: GPL-3.0-or-later
"""src/unpack.h, what a helper of c300 does with the program it carries, against Python's zlib: the same bytes back, and never a byte outside
its buffer or a wrong program taken for good, whatever the compressed data holds.

    .venv/Scripts/python.exe -X utf8 tests/test_unpack.py"""
import ctypes as C
import hashlib
import random
import re
import sys
import time
import zlib

import host as H

sys.path.insert(0, str(H.ROOT / "tools"))
GUARD = b"\xa5" * 256


def library():
    H.OUT.mkdir(parents=True, exist_ok=True)
    src = H.OUT / "unpack.c"
    src.write_text('#include "unpack.h"\n__declspec(dllexport) int try_it(const uint8_t *a, uint32_t n, uint8_t *b, uint32_t m) { return unpack(a, n, b, m); }\n', encoding="utf8")
    return C.CDLL(str(H.build_dll("unpack", [str(src.relative_to(H.ROOT))], "c300", ["-fsanitize=undefined", "-fsanitize-trap=undefined"])))


def main():
    t0, lib = time.time(), library()

    def undo(z, n):
        """(accepted, what came out). Both buffers have an exact copy of the size asked for, with a fence after it."""
        a = (C.c_uint8 * (len(z) + 256)).from_buffer_copy(z + GUARD)
        b = (C.c_uint8 * (n + 512)).from_buffer_copy(GUARD + bytes(n) + GUARD)
        ok = lib.try_it(a, len(z), C.byref(b, 256), n)
        out = bytes(b)
        assert out[:256] == GUARD and out[256 + n:] == GUARD, "it wrote outside its buffer"
        return ok, out[256:256 + n]
    import build as B
    rnd = random.Random(5)
    for name, h in (("opengated", "og_payload.h"), ("opengated_lean", "og_payload_lean.h")):        # the checks carry one, the installer the other
        real = (H.ROOT / "build/t300" / name).read_bytes()
        z = B.pack(real)
        assert undo(z, len(real)) == (1, real), name
        text = (H.ROOT / "build/t300" / h).read_text(encoding="utf8")
        assert H.c_bytes(re.search(r"OG_DAEMON_PACKED\[\d+\] = \{(.*?)\};", text, re.S)[1]) == z and "OG_DAEMON[" not in text
        assert H.c_bytes(re.search(r"OG_DAEMON_SHA256\[32\] = \{(.*?)\};", text, re.S)[1]) == hashlib.sha256(real).digest()
        print(f"PASS  {name}: {len(real):,} bytes from {len(z):,}")
    kinds = [0] * 4
    for k in range(400):                                       # other data: repeats of every distance and length, few symbols, long codes
        size = rnd.choice((1, 2, 3, 257, 258, 259, 4000, 33000, 70000))
        few = bytes(rnd.sample(range(256), rnd.choice((1, 2, 7, 60, 256))))
        data = bytearray(rnd.choices(few, [2 ** -min(i, 40) for i in range(len(few))] if k % 2 else None, k=size))
        for _ in range(rnd.randrange(30)):
            ln, at = rnd.randrange(3, 400), rnd.randrange(size)
            data[at:at + ln] = data[rnd.randrange(size):][:ln]
        data = bytes(data) or b"x"
        c = zlib.compressobj(rnd.choice((0, 1, 6, 9, 9, 9)), zlib.DEFLATED, -15, rnd.randrange(1, 10), rnd.choice((0, 0, zlib.Z_FILTERED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE, zlib.Z_FIXED)))
        w = c.compress(data) + c.flush()
        kinds[w[0] >> 1 & 3] += 1
        assert undo(w, len(data)) == (1, data), k
        assert not undo(w, len(data) + 1)[0] and not undo(w, len(data) - 1)[0], "another length is refused"
    assert min(kinds[:3]) > 20, kinds
    print(f"PASS  400 other pieces of data come back, {kinds[:3]} of each kind of block; the wrong length is always refused")
    wrong = same = 0
    for k in range(4000):                                      # damaged: refused, or another program, which the SHA-256 then refuses
        w = bytearray(z)
        if k % 4 == 0:
            w = w[:rnd.randrange(len(w))]
        elif k % 4 == 1:
            w += bytes(rnd.randrange(1, 9))
        else:
            for _ in range(rnd.choice((1, 1, 2, 40))):
                w[rnd.randrange(300 if k % 8 > 4 else len(w))] ^= 1 << rnd.randrange(8)
        ok, out = undo(bytes(w), len(real))
        wrong += not ok
        assert not (ok and out == real) or bytes(w) == z or k % 4 > 1, k
        same += ok and out == real
        assert not ok or out == real or hashlib.sha256(out).digest() != hashlib.sha256(real).digest()
    for k in range(3000):                                      # and pure noise
        undo(rnd.randbytes(rnd.randrange(1, 600)), rnd.randrange(1, 9000))
    print(f"PASS  4000 damaged copies: {wrong} refused at once, the rest by the sum; 3000 pieces of noise; nothing outside the buffers, {time.time() - t0:.0f} s")


if __name__ == "__main__":
    sys.exit(main())
