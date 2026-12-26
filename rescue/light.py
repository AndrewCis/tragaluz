# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads in a video what the camera answers with its light. On the PC:

    light.py <the phone's video>
    light.py 1 1                   the two digits counted by eye

Film the light from near, with the phone still, for 50 seconds or more. It finds by itself the part of the picture that blinks.
The video needs opencv-python and scipy (pip install opencv-python scipy); the two digits need nothing."""
from __future__ import annotations

import sys
import zlib
from pathlib import Path

HALF = .070
WHAT = {1: "EVERYTHING ORIGINAL. The 64 KB around the script are those of the copy.",
        2: "THERE ARE CHANGED PIECES. Nothing was written.",
        3: "PUT BACK. The piece was written, read again, and the 16 are the original ones.",
        4: "THIS PIECE IS RIGHT NOW, but others are left.",
        5: "IT IS NOT THE CAMERA OF THE COPY, or its version changed. Nothing was written.",
        6: "IT COULD NOT READ THE CAMERA'S MEMORY. Nothing was written.",
        7: "IT DID NOT STAY. It tried to write three times, and what it reads back is not the same.",
        8: "THE TAPE IS BADLY MADE, or arrived damaged. Nothing was written."}
# the tapes of the mark (updater_mark.py) answer with the same digits
WHAT_MARK = {**WHAT, 1: "IT IS SO ALREADY. With the tape that looks: there is no mark, the camera starts normally. With the others: it was already as asked, nothing was written.",
             2: "THE MARK IS ON: the camera starts in Sony's updater. Nothing was written.",
             3: "DONE. It was written, read again, and is as asked.",
             5: "IT IS NOT THE CAMERA OF THE REPORT (5 and 1), or its updater folder has changed since then (5 and 4). Nothing was written."}
MODE = {0: "look", 1: "restore", 2: "rehearsal of writing", 4: "look at the mark", 5: "put the mark of Sony's updater", 6: "take the mark off", 7: "force the mark"}


def stretches(light: list[tuple[float, int]], end: float) -> list[tuple[int, float, float]]:
    """(on, since when, how long), joining what does not change."""
    out = []
    for (t, v), (nxt, _) in zip(light, light[1:] + [(end, 0)]):
        if out and out[-1][0] == v:
            out[-1][2] = nxt - out[-1][1]
        else:
            out.append([v, t, nxt - t])
    return [tuple(x) for x in out]


def digits(light, end) -> list[tuple[int, int]]:
    """The two digits of each round: a long flash of 1.5 s and then flashes of a quarter of a second."""
    s, out = stretches(light, end), []
    for i, (v, _, how) in enumerate(s):
        if v and 1.2 < how < 1.9:
            c, groups, j = 0, [], i + 2
            while j < len(s) and len(groups) < 2:
                if .16 < s[j][2] < .36:
                    c += 1
                    if j + 1 < len(s) and s[j + 1][2] > .9:
                        groups.append(c)
                        c = 0
                else:
                    break
                j += 2
            if len(groups) == 2:
                out.append(tuple(groups))
    return out


def detail(light, end) -> list[dict]:
    """The burst: each bit is two halves of 70 ms, on-off for a 1. It goes after six ones and a zero, with its sum at the end."""
    s, out = stretches(light, end), []
    halves = [(v, t, round(c / HALF)) for v, t, c in s]
    for i, (v, t, n) in enumerate(halves):
        if not v or n != 1:
            continue
        strip, j = [], i
        while j < len(halves) and len(strip) < 160:
            v2, _, n2 = halves[j]
            if n2 > 2 or n2 < 1:
                if not v2:                                     # the last dark half joins the wait
                    strip.append(0)
                break
            strip += [v2] * n2
            j += 1
        if len(strip) < 158:
            continue
        bits = [a if a != b else None for a, b in zip(strip[::2], strip[1::2])][:79]
        if None in bits or bits[:7] != [1] * 6 + [0]:
            continue
        m = bytes(int("".join(map(str, bits[7 + 8 * k:15 + 8 * k])), 2) for k in range(9))
        if m[0] >> 4 == 10 and m[8] == zlib.crc32(m[:8]) & 0xff:
            out.append({"mode": m[0] & 15, "what": m[1] >> 4, "count": m[1] & 15, "mask": m[2] | m[3] << 8, "detail": int.from_bytes(m[4:8], "little")})
    return out


def explain(what: int, count: int, d: dict | None = None) -> str:
    mark = bool(d) and d["mode"] >= 4
    out = [f"{what} and {count}: {(WHAT_MARK if mark else WHAT).get(what, 'this is not an answer of this program')}"]
    if d:
        out.append(f"Tape: {MODE.get(d['mode'], '?')}.")
        if what in (2, 4, 7) and d["mask"] and not mark:
            out.append("Pieces that are not the original ones: " + ", ".join(str(k) for k in range(16) if d["mask"] >> k & 1) + ".")
        if what in (5, 6, 7):
            out.append(f"For the report: {d['mask']:04x} {d['detail']:08x}.")
    elif what in (2, 4):
        out.append("Which ones comes from the video, not from counting by eye.")
    return "\n".join(out)


def of_video(path: Path) -> tuple[list[tuple[float, int]], float]:
    """The brightness of the corner that blinks most, frame by frame, turned into on or off."""
    import cv2
    import numpy as np
    v = cv2.VideoCapture(str(path))
    t, small = [], []
    while True:
        ok, f = v.read()
        if not ok:
            break
        ms = v.get(cv2.CAP_PROP_POS_MSEC)
        t.append(ms / 1000 if ms or not t else t[-1] + 1 / (v.get(cv2.CAP_PROP_FPS) or 30))
        g = f.max(axis=2) if f.ndim == 3 else f
        small.append(cv2.resize(g, (96, 96 * g.shape[0] // g.shape[1] or 1), interpolation=cv2.INTER_AREA))
    if len(t) < 60:
        raise SystemExit("The video could not be opened, or it is too short.")
    a = np.stack(small).astype(np.float32)
    dance = np.abs(np.diff(a, axis=0)).mean(axis=0)            # a blink changes at once; a reflection or a hand, little by little
    dance = cv2.GaussianBlur(dance, (3, 3), 0)
    y, x = np.unravel_index(dance.argmax(), dance.shape)
    b = a[:, max(0, y - 1):y + 2, max(0, x - 1):x + 2].mean(axis=(1, 2))
    width = max(15, len(b) // 12) | 1
    import scipy.ndimage as nd
    high, low = nd.maximum_filter1d(b, width * 2 + 1), nd.minimum_filter1d(b, width * 2 + 1)
    if (high - low).max() < 12:
        raise SystemExit("No light that blinks was found in that video. Film from nearer and with less light around.")
    middle = (high + low) / 2
    out, before = [(t[0], int(b[0] > middle[0]))], int(b[0] > middle[0])
    for i in range(1, len(b)):
        on = int(b[i] > middle[i])
        if on != before:                                       # the change falls between two frames: how much, the brightness of the one left halfway says
            f = (middle[i] - b[i - 1]) / (b[i] - b[i - 1])
            out.append((t[i - 1] + float(f) * (t[i] - t[i - 1]), on))
            before = on
    return out, t[-1] + 1 / 30


def read(light, end) -> str:
    c, d = digits(light, end), detail(light, end)
    if d and any(x != d[0] for x in d):
        return "The rounds of the video do not say the same. Film it again."
    if d:
        if c and any(x != (d[0]["what"], min(9, d[0]["count"])) for x in c):
            return "The digits and the detail do not say the same. Film it again."
        return explain(d[0]["what"], d[0]["count"], d[0])
    if c and len(set(c)) == 1:
        return explain(*c[0]) + "\n(The detail could not be read; the digits could.)"
    return "It cannot be understood. Film 50 seconds in a row, from near, with the phone resting on something."


def main(argv: list[str]) -> int:
    if len(argv) == 2 and all(x.isdigit() for x in argv):
        print(explain(int(argv[0]), int(argv[1])))
    elif len(argv) == 1:
        print(read(*of_video(Path(argv[0]))))
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
