#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sends a rescue tape from a Raspberry Pi 3. It uses only what Raspberry Pi OS already brings: Python and aplay.

NEVER RUN ON A REAL RASPBERRY PI, and never connected to a camera. It has been tested only with a simulated Pi, on a PC. Read RECOVERY.md first.

    python3 play.py check                      is the Pi ready?
    python3 play.py listen 1-look.tape         the Pi hears itself: checks the transistor and the wires. WITHOUT THE CAMERA
    python3 play.py send 0-question.tape       sends it again and again until Ctrl+C
    python3 play.py send 1-look.tape --by-hand      waits with the background tone and sends the tape each time you press Enter

The signal comes out as digital sound on pin 40 (GPIO21). The board's audio part makes it, with its own clock, and not the program: Linux can pause a program in the
middle of a signal, and not the audio, because it has half a second in advance. Each sample is all ones or all zeros, so the pin stays still, high or low.
The pin never goes to the camera: it moves a transistor that only pulls the line to ground and lets it go. Connections and order: RECOVERY.md."""
from __future__ import annotations

import argparse
import cmath
import math
import mmap
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wire  # noqa: E402

RATE = 192_000                                                 # samples per second: 4 for each step
TIMES = RATE // wire.STEP
AHEAD_US = 500_000
CONFIG = "dtoverlay=hifiberry-dac"
EAR = 16                                                       # GPIO16, pin 36: only for "listen"


def card(text: str) -> str | None:
    """The number of the digital sound output in /proc/asound/cards."""
    m = re.search(r"^\s*(\d+)\s+\[[^\]]*hifiberry[^\]]*\]", text, re.M | re.I)
    return m and m[1]


def samples(data: bytes) -> bytes:
    """From the tape to the sound: line to ground = pin high (the transistor inverts), two equal channels of 32 bits."""
    one = [b"".join((b"\x00" if v >> 7 - k & 1 else b"\xff") * (8 * TIMES) for k in range(8)) for v in range(256)]
    return b"".join(one[v] for v in data)


def tone(seconds: float) -> bytes:
    steps = wire.idle(int(seconds * wire.STEP), False)
    steps = steps[:len(steps) // 24 * 24]                      # whole rounds of 12 steps, and whole bytes
    return samples(bytes(sum(b << 7 - k for k, b in enumerate(steps[i:i + 8])) for i in range(0, len(steps), 8)))


class Sound:
    def __init__(self, number: str):
        self.p = subprocess.Popen(["aplay", "-q", "-D", f"hw:{number}", "-t", "raw", "-f", "S32_LE", "-r", str(RATE), "-c", "2", f"--buffer-time={AHEAD_US}"],
                                  stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.said = b""
        threading.Thread(target=self._hear, daemon=True).start()

    def _hear(self):
        for l in self.p.stderr:
            self.said += l

    def put(self, b: bytes) -> None:
        try:
            self.p.stdin.write(b)
        except BrokenPipeError:
            self.p.wait(2)
            raise SystemExit("The sound output closed: " + self.said.decode("utf8", "replace").strip() + "\nIf it says \"busy\", another program is using it: use Raspberry Pi OS Lite, or close the desktop session.")
        if b"run!!!" in self.said:
            raise SystemExit("THE SIGNAL WAS CUT for a moment. Close whatever else runs on the Pi and start again.")

    def stop(self) -> None:
        self.p.kill()                                          # without sound the pin stays low: the transistor lets the line go
        self.p.wait()


class Pins:
    """The level of a pin, read directly. Only Pi 2, 3 and Zero 2 (BCM2837)."""
    def __init__(self):
        f = os.open("/dev/gpiomem", os.O_RDWR | os.O_SYNC)
        self.m = memoryview(mmap.mmap(f, 4096)).cast("I")

    def pull_up(self, pin: int) -> None:                       # internal resistor to 3.3 V
        for v, k in ((2, 1 << pin), (0, 0)):
            self.m[0x94 // 4] = v
            time.sleep(.001)
            self.m[0x98 // 4] = k
            time.sleep(.001)
        self.m[0x98 // 4] = 0

    def level(self, pin: int = EAR):
        m, b = self.m, 1 << pin
        return lambda: 1 if m[13] & b else 0


def hear(level, clock, seconds: float) -> tuple[list[tuple[float, int]], float]:
    """(second, level) at each change, looking at the pin without stopping. clock: in nanoseconds."""
    a, end = clock(), clock() + int(seconds * 1e9)
    v = level()
    out, before, t = [(0.0, v)], a, a
    while t < end:
        n = level()
        t = clock()
        if n != v:                                             # it changed between the last look and this one: in the middle
            out.append((((before + t) / 2 - a) / 1e9, n))
            v = n
        before = t
    return out, (t - a) / 1e9


def judge(c: list[tuple[float, int]], end: float, data: bytes) -> tuple[bool, str]:
    """What was heard against the tape, step by step. Linux pauses this program now and then and pieces are lost there, different in each round; a bad wire fails
    always in the same place. So each step of the tape has to have been heard well at least once, and nearly everything, always."""
    if len(c) < 1000:
        return False, f"there were hardly any changes on the line ({len(c)})"
    want, w = bytes(wire.unpack(data)), wire.STEP
    phase = {}
    for v in (0, 1):                                           # where the rises and the falls are inside the step
        z = [cmath.exp(2j * math.pi * t * w) for t, n in c[1:] if n == v]
        phase[v] = sum(z) / len(z)
    if min(abs(z) for z in phase.values()) < .5:
        return False, "the rhythm is not the tape's"
    late = cmath.phase(phase[1] / phase[0]) / (2 * math.pi) * 1e6 / w
    if abs(late) > 6:
        return False, f"the line rises {abs(late):.0f} us {'late' if late > 0 else 'early'} with respect to the fall: too much or too little resistance"
    centre = cmath.phase(phase[0] / abs(phase[0]) + phase[1] / abs(phase[1])) / (2 * math.pi) % 1
    heard, i = bytearray(), 0
    for k in range(int(end * w) - 1):
        x = (centre + k + .5) / w
        while i + 1 < len(c) and c[i + 1][0] <= x:
            i += 1
        heard.append(c[i][1])
    n, double = len(want), want * 2
    only = [k for k in range(0, n, 300) if double.find(want[k:k + 600], 0) == k and double.find(double[k:k + 600], k + 1) == k + n] or [0]
    for k in only:                                             # a piece that is only once in the tape, and that arrived whole, says where it begins
        d = heard.find(double[k:k + 600])
        if d >= 0:
            break
    else:
        return False, "what is heard does not look like the tape"
    d = (d - k) % n
    good, bad = bytearray(n), 0
    for k, v in enumerate(heard):
        j = (k - d) % n
        if v == want[j]:
            good[j] = 1
        else:
            bad += 1
    never, wrong = n - sum(good), bad / len(heard)
    text = f"{1 - wrong:.2%} of the signal arrived the same, in {len(heard) / n:.1f} rounds; the line rises {late:+.1f} us with respect to the fall"
    if never:
        return False, text + f"; and {never} steps did not arrive well even once"
    return wrong < .05, text


def model() -> str:
    p = Path("/proc/device-tree/model")
    return p.read_bytes().rstrip(b"\0").decode() if p.is_file() else "this is not a Raspberry Pi"


def ready() -> str:
    """The number of the sound card, or it ends saying what is missing."""
    cards = Path("/proc/asound/cards")
    n = card(cards.read_text()) if cards.is_file() else None
    if n is None:
        raise SystemExit(f"The digital sound output is missing. Add this line at the end of /boot/firmware/config.txt (in old versions, /boot/config.txt) and restart the Pi:\n\n{CONFIG}")
    return n


def listen(path: str) -> int:
    if not re.search(r"Raspberry Pi (3|2|Zero 2)", model()):
        raise SystemExit(f"\"listen\" only knows how to read the pins of a Pi 3, and this one says: {model()}")
    n, (label, data) = ready(), wire.load(path)
    p = Pins()
    p.pull_up(EAR)
    time.sleep(.05)
    level = p.level()
    if not all(level() for _ in range(2000)):
        print("BAD: without a signal, the line is at ground and it should be released.\nNearly always it is the transistor's legs swapped, or the wire from A7 to pin 36 missing. DO NOT CONNECT THE CAMERA.")
        return 1
    s = Sound(n)
    try:
        b = samples(data)
        t = threading.Thread(target=lambda: [s.put(b) for _ in range(60)], daemon=True)
        t.start()
        time.sleep(1.2)
        c, end = hear(level, time.perf_counter_ns, max(8.0, 4 * label["seconds"]))
    finally:
        s.stop()
    good, text = judge(c, end, data)
    time.sleep(.1)
    free = all(level() for _ in range(2000))
    print(("GOOD: " if good and free else "BAD: ") + text + ("" if free else "; and when it goes silent, the line was not released"))
    print("The transistor and the wires pass the whole signal. TAKE OFF the wire from A7 to pin 36 before connecting the camera." if good and free else "DO NOT CONNECT THE CAMERA. Check the connections and repeat.")
    return 0 if good and free else 1


def send(path: str, by_hand: bool, minutes: float) -> int:
    n, (label, data) = ready(), wire.load(path)
    b, t0 = samples(data), time.monotonic()
    print(f"{Path(path).name}: {label['what']}\nTHE SIGNAL IS COMING OUT of pin 40. To end: first take the connector out of the camera, and then Ctrl+C.", flush=True)
    s, presses = Sound(n), []
    if by_hand:
        print("Only the background sounds. Enter sends the tape once.", flush=True)
        f = tone(.1)
        threading.Thread(target=lambda: [presses.append(1) for _ in sys.stdin], daemon=True).start()
    try:
        while time.monotonic() - t0 < minutes * 60:
            if not by_hand:
                s.put(b)
            elif presses:
                presses.pop()
                s.put(b + b)                                   # two rounds: the second tells the chip that the first ended
                print("sent", flush=True)
            else:
                s.put(f)
        print("The time is over.")
    except KeyboardInterrupt:
        print("\nSignal off.")
    finally:
        s.stop()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("check", "listen", "send"))
    ap.add_argument("tape", nargs="?")
    ap.add_argument("--by-hand", action="store_true")
    ap.add_argument("--minutes", type=float, default=15)
    a = ap.parse_args()
    if a.what == "check":
        print(model())
        print(f"Digital sound output: card {ready()}. Ready.")
        return 0
    if not a.tape:
        ap.error("the tape is missing")
    return listen(a.tape) if a.what == "listen" else send(a.tape, a.by_hand, a.minutes)


if __name__ == "__main__":
    raise SystemExit(main())
