# SPDX-License-Identifier: GPL-3.0-or-later
"""A simulated ZV-E1 around the real AArch64 files.

The program and the USB helpers run instruction by instruction in Unicorn, exactly the bytes that would go to the
camera. Around them, in Python: the C library calls they make, Sony's message library, the PCI copy device, the two
processors' memories, the settings partition, the rear screen, the button and the power switch. Nothing here is Sony
code: every place holds only the bytes the programs look at.

Several programs can run at the same time; they take turns whenever one sleeps, on a simulated clock.

Whether this simulation is right is checked with a control: OpenGate Studio's own program, which is known to work on
a real ZV-E1, must work in it too (test_camera.py)."""
from __future__ import annotations

import ctypes as C
import hashlib
import mmap
import re
import struct
import threading

from elftools.elf.elffile import ELFFile
from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_HOOK_INSN, UC_HOOK_INTR, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn import arm64_const as A

import host as H

IM_PID = 812
LIBMPR, APPFW, LIBOBJ = 0x7F80000000, 0x7F90000000, 0x7FA0000000
INFRA, NODE, KEYS = 0x7FB0000000, 0x7FB0010000, 0x7FB0020000
GRM, SCR, SL0, SL1 = 0x7FB0030000, 0x7FB0031000, 0x7FB0032000, 0x7FB0033000
SYSMODE = APPFW + 0x07E388B8
AV_PHYS, DMM_PHYS, FB0, FB1 = 0x401000000, 0x43B000000, 0x440000000, 0x440200000
FB_BYTES = 640 * 480 * 2
KLOG = 0x400040000
OFF, STARTING, PHOTO, MOVIE, USB, SQ = 0, 1, 2, 3, 4, 7       # read on the camera on 18-Dec-2026. S&Q is 3 there too; 7 stands for a value nobody has seen
SENSOR = 0x017F2224                                            # the sensor's mode now, in the coprocessor
CLOCK = 0x011F573C                                             # the number of the rate now, and the one asked for
ENOENT, EIO, EACCES, EEXIST, EROFS = 2, 5, 13, 17, 30
X = [getattr(A, f"UC_ARM64_REG_X{i}") for i in range(31)]
SP, LR = A.UC_ARM64_REG_SP, X[30]
STUBS, MAGIC, HEAP, STACK, SHARED = 0x60000000, 0x6F000000, 0x70000000, 0x7F000000, 0x1000000000


class Stop(BaseException):
    """The simulation is over, or this process ends."""


class Err(Exception):
    def __init__(self, errno):
        self.errno = errno


class Exec(BaseException):
    """execv(): the same process goes on as another program, with the files it has open."""

    def __init__(self, path, argv):
        self.path, self.argv = path, argv


class Task:
    def __init__(self, world, name):
        self.w, self.name, self.wake, self.alive = world, name, world.now, True
        self.sem = threading.Semaphore(0)
        self.order = len(world.tasks)
        world.tasks.append(self)


class World:
    """The camera, switched on, with a battery and a card in it."""

    def __init__(self, rate="t300", *, card=True, pal=False):
        self.now, self.tasks, self.over, self.errors = 0, [], False, []
        self.rate = rate
        self.pal = pal                                         # what it is set to. Only t300 asks
        self.stock, self.new = H.image(rate, pal)
        self.mem = {H.CP: bytearray(self.stock[H.CP]), H.AV: mmap.mmap(-1, H.SIZES[H.AV]), H.LM: bytearray(self.stock[H.LM])}
        self.mem[H.AV][:] = bytes(self.stock[H.AV])
        self.dmm = mmap.mmap(-1, 0x10000)
        self.fb = [mmap.mmap(-1, 0x96000), mmap.mmap(-1, 0x96000)]
        self.phys = [(AV_PHYS, self.mem[H.AV]), (DMM_PHYS, self.dmm), (FB0, self.fb[0]), (FB1, self.fb[1])]
        self.im: dict[int, bytearray] = {}
        self.files: dict[str, bytearray] = {"/usr/bin/startBTCore.sh": bytearray(stock_bt(rate)),
                                            "/setting/cxd90057.dtb": bytearray(16875)}      # the board description: every ZV-E1 has it there
        self.mlocks: list[tuple] = []                          # (program, flags, whether it had loaded Sony's libraries by then)
        self.execs: list[tuple] = []                           # (program, the program it became, its arguments)
        self.exec_fails = False                                # execv() refused, as on a RAM disk mounted noexec
        self.ram_copy_short = None                             # writes to the RAM copy of the program stop after this many bytes
        self.dirs: set[str] = set()                            # folders made on the RAM disk
        self.listings = 0                                      # listings of /setting read
        self.listing_fails = False                             # /setting cannot be listed
        self.flash_log: list[str] = []
        self.usr = UsrDisk(self)
        self.room = 64 << 20                                   # free on the RAM disk
        self.special: dict[str, bytes] = {}                    # what a test says of a path that is not a file on the flash
        self.usr_rw = False
        self.setting_ro = False                               # the kernel closed /setting after finding something wrong in it
        self.setting_free = 377                               # free clusters of 16 KB on /setting, as read from the camera; None: the kernel does not say
        self.card, self.card_files = card, set()
        self.locks: dict[str, tuple] = {}
        self.leds, self.screen, self.messages, self.ids, self.held = [], [], {}, {}, {}
        self.next_id, self.boot_base = 0x5000, 0
        self.dma = 0
        self.on_dma = self.on_flash = self.on_press = None
        self.kernel_log, self.kernel_log_opens = [], True
        self.page_reads = False
        self.presses = []                                      # half presses asked for by message: when, down or up, and by whom
        self.press_us = 25000                                  # until the application has one in its table (21 to 31 ms on the camera on 22-Dec)
        self.press_due = []                                    # the ones it has not seen yet: when, where, value
        self.dials = []                                        # turns of the dial asked for by message: when, 1 photo, 2 movie or 3 S&Q
        self.dial_due = []                                     # the changes of mode that follow: when, to which
        self.on_dial = None                                    # False: the message is not taken; None: taken, and the application follows; "deaf": taken, and nothing happens
        self.dial_us = {1: 60000, 2: 160000, 3: 160000}                   # from the message to the mode, as with the owner's hand on 21-Dec (50 to 160 ms)
        self.movie_writes = self.off_writes = self.usb_writes = 0
        self.movie_sensor = 0x8C0                              # the rate that the menu has for movie mode: 23.98p
        self.flash_modes: list[tuple] = []                     # (mode value, what, file) of every write to the flash
        self.on_fsync = None
        self.drop_mode = 0o200                                 # permission bits of drop_caches; None: there is no such file
        self.ram_ok = self.busybox = self.im_up = True         # the RAM disk takes files; there is a /bin/busybox; the camera application runs
        self.im_pid = IM_PID
        self.klog = mmap.mmap(-1, 0x40000)
        self.klog[:21] = b"\x01simulated kernel log"[:21]
        self.phys.append((KLOG, self.klog))
        self.main = Task(self, "scenario")
        self._im_setup()

    # ---- time and turns
    def sleep(self, task, us):
        task.wake = self.now + max(int(us), 1)
        self._next(task)

    def _next(self, me):
        n = min((t for t in self.tasks if t.alive), key=lambda t: (t.wake, t.order))
        self.now = max(self.now, n.wake)
        if n is me:
            return
        n.sem.release()
        if me.alive:
            me.sem.acquire()
            if self.over or not me.alive:
                raise Stop

    def wait(self, seconds):
        """The scenario lets the camera run for a while."""
        self.sleep(self.main, seconds * 1e6)
        if self.errors:
            raise self.errors[0]

    def wait_for(self, what, seconds=60):
        end = self.now + seconds * 1e6
        while not what():
            assert self.now < end, f"did not happen within {seconds} s"
            self.wait(.05)

    def close(self):
        self.over = True
        for t in self.tasks[1:]:
            t.sem.release()
        for t in self.tasks[1:]:
            t.thread.join(10)

    # ---- the camera application's memory
    def im_put(self, a, data):
        for i, b in enumerate(data):
            self.im.setdefault((a + i) >> 12, bytearray(4096))[(a + i) & 4095] = b

    def im_read(self, a, n):
        while self.press_due and self.press_due[0][0] <= self.now:
            _, places, value = self.press_due.pop(0)
            for p in places:
                self.im_put(p + 0x14, struct.pack("<I", value))
        while self.dial_due and self.dial_due[0][0] <= self.now:
            to = self.dial_due.pop(0)[1]
            if self.sysmode in (PHOTO, MOVIE):
                World.mode(self, to)                           # the application's doing, not the owner's hand
        if LIBMPR <= a and a + n <= LIBMPR + H.SIZES[H.LM]:
            return bytes(self.mem[H.LM][a - LIBMPR:a - LIBMPR + n])
        out = bytearray()
        while n:
            p = self.im.get(a >> 12)
            if p is None:
                raise Err(EIO)
            k = min(n, 4096 - (a & 4095))
            out += p[a & 4095:(a & 4095) + k]
            a, n = a + k, n - k
        return bytes(out)

    def _im_setup(self):
        q = lambda a, v: self.im_put(a, struct.pack("<Q", v))
        q(LIBOBJ + 0x2EA6E8, INFRA)
        q(LIBOBJ + 0x2EADC8, GRM)
        q(INFRA + 0xF0, NODE)
        q(NODE, 0)
        self.im_put(NODE + 0x40, struct.pack("<IIQ", 3, 0, KEYS))
        for i, k in enumerate((0x10, 0x66, 0x67)):
            self.im_put(KEYS + i * 0x50, struct.pack("<II", 0, k) + bytes(0x48))
        q(GRM + 8, SCR)
        q(SCR + 0x68, SL0)
        q(SCR + 0x70, SL1)
        q(SL0 + 0x18, FB0)
        q(SL1 + 0x18, FB1)
        self.mode(PHOTO)

    def sensor(self, mode, clock=None):
        """The sensor's own mode, high byte first, as on the camera (the author's notes). It is not a place of the program's. In t300, which asks for it, also
        the number of the rate of the clocks: in photo mode, that of the viewfinder."""
        for m in (self.mem, self.stock, self.new):
            m[H.CP][SENSOR:SENSOR + 2] = struct.pack(">H", mode)
        if self.rate in H.ALL:
            fast = mode & ~0x2002 == 0x7E0
            clock = clock if clock is not None else (9 if self.pal else 4) if fast else 3 if mode & ~0x2000 == 0x8C0 else 6 if self.pal else 0
            for m in (self.mem, self.stock, self.new):
                m[H.CP][CLOCK:CLOCK + 8] = struct.pack("<2I", clock, clock)

    def mode(self, v):
        self.sysmode = v
        if self.rate in H.ASIDE:                               # the versions that go by it at every step
            self.sensor({PHOTO: 0x5020, MOVIE: self.movie_sensor, SQ: 0x820}.get(v, 1))
        for m in (self.mem, self.stock, self.new):               # the planes for filming are in use
            m[H.CP][H.PARENT_FILM + 2] = v in (MOVIE, SQ)
        self.im_put(SYSMODE, struct.pack("<I", v))

    def key_entries(self, code):
        """Where the entries of a button are, in the lists the application has now."""
        node = struct.unpack("<Q", self.im_read(struct.unpack("<Q", self.im_read(LIBOBJ + 0x2EA6E8, 8))[0] + 0xF0, 8))[0]
        while node:
            count, _, at = struct.unpack("<IIQ", self.im_read(node + 0x40, 16))
            yield from (at + i * 0x50 for i in range(count) if self.im_read(at + i * 0x50 + 4, 4) == struct.pack("<I", code))
            node = struct.unpack("<Q", self.im_read(node, 8))[0]

    def dial_entry(self, value):
        """The application's note of the dial: the state, the one before, and the five words of the message (read on the camera on 21-Dec)."""
        for a in self.key_entries(0x71C9):
            self.im_put(a + 0x18, self.im_read(a + 0x14, 4))
            self.im_put(a + 0x14, struct.pack("<I", value))
            self.im_put(a + 0x30, struct.pack("<5I", 0x71C9, 0, value, 0x104, 1))

    def key(self, down):
        self.im_put(KEYS + 0x50 + 0x14, struct.pack("<I", 1 if down else 0))

    def hold(self, seconds=2.0):
        self.key(1)
        self.wait(seconds)
        self.key(0)
        self.wait(.3)

    # ---- what the user does
    def power_switch(self, to=None, closing=1.0, starting=5.0, signal=False):
        """Off and on with the switch, as the camera does it: the mode reads 0 from switching off until it is up again, the
        coprocessor starts again, the main processor only slept, and /proc/snsc_boot_time does NOT start again (signal=False)."""
        to = self.sysmode if to is None else to
        self.mode(OFF)
        self.wait(closing)
        self.mem[H.CP][:] = self.stock[H.CP]
        if signal:
            self.boot_base = self.now
        self.mode(OFF)
        self.wait(starting)
        self.mode(STARTING)
        self.wait(.2)
        self.mode(to)

    def battery_out(self):
        """Everything in memory goes; what is on the flash stays. Then on again."""
        for t in self.tasks[1:]:
            if t.alive:
                t.alive = False
                t.sem.release()
        for d in self.mem:
            self.mem[d][:] = bytes(self.stock[d])
        self.files = {p: b for p, b in self.files.items() if p.startswith(("/setting/", "/usr/"))}
        self.dirs = set()
        self.locks, self.messages, self.ids, self.held = {}, {}, {}, {}
        self.press_due, self.dial_due = [], []
        self.usr_rw = self.setting_ro = False
        self.mode(PHOTO)
        self.key(0)
        self.boot_base = self.now
        self.wait(8)
        self.bluetooth()

    def bluetooth(self):
        """The camera runs startBTCore.sh when Bluetooth starts."""
        line = re.search(rb"case `busybox md5sum<\$P` in ([0-9a-f]+)\*\)exec \$P --from-fserr;esac", self.files["/usr/bin/startBTCore.sh"])
        studio = b"/setting/opengated --from-fserr" in self.files["/usr/bin/startBTCore.sh"] and "/setting/opengated" in self.files       # its line does not look
        if studio or line and hashlib.md5(self.files.get("/setting/opengated", b"")).hexdigest().encode().startswith(line[1]):      # tests/test_start_line.py runs the line itself
            self.spawn("/setting/opengated", "--from-fserr", handed={10: {"path": "/usr/bin/startBTCore.sh", "handed": True}})

    def spawn(self, path, *argv, handed=None):
        return Process(self, path, bytes(self.files[path]), [path, *argv], handed=handed)

    def usb(self, so: bytes, raw=False, mode=USB):
        """A USB helper: loaded once by the service program. The cable goes in, and out again afterwards. Returns its report."""
        dial = self.sysmode
        self.mode(mode)
        self.files.pop("/tmp_wbshd/readcheck_result.txt", None)
        p = Process(self, "helper", so, [], library=True)
        while p.alive:
            self.wait(.05)
        self.mode(dial)
        if self.errors:
            raise self.errors[0]
        r = bytes(self.files.get("/tmp_wbshd/readcheck_result.txt", b""))
        return r if raw else r.decode("utf8", "replace")

    # ---- questions
    def state(self):
        """What the three memories hold: 'factory', 'open gate', 'aside' (open gate with the shared places at factory) or 'mixed'."""
        at = lambda want, cave: [bytes(self.mem[d][a:a + len(o)]) == bytes(want[d][a:a + len(o)]) for d, a, o, _ in H.reference(self.rate) if cave or d != H.CP or not H.in_cave(a)]
        if not H.cave_ok(self.mem, self.stock, self.new):
            return "mixed"
        if self.rate in H.ALL:
            s = self.sets()
            return s if isinstance(s, str) else ("aside", "open gate", "open gate 2560")[s[1]]
        if all(at(self.stock, False)):
            return "factory"
        if all(at(self.new, True)):
            return "open gate"
        if self.rate == "c300" and all(bytes(self.mem[d][a:a + len(o)]) == bytes((self.stock if H.shared(d, a) else self.new)[d][a:a + len(o)])
                                       for d, a, o, _ in H.reference(self.rate)):
            return "aside"
        return "mixed"

    def sets(self):
        """t300: (is the fast set ours, which form the encoder side has), 'factory' or 'mixed'."""
        if not hasattr(self, "forms"):
            forms: dict[tuple, dict] = {}
            for s in [(f, k) for f in (0, 1) for k in (0, 1, 2)]:
                for d, a, o, n in H.all_of(self.pal, *s):
                    if d != H.CP or not H.in_cave(a):
                        x = forms.setdefault((d, a, len(o)), {})
                        x.setdefault(o, set()).add("factory")
                        x.setdefault(n, set()).add(s)
            self.forms = sorted(forms.items(), key=lambda x: (len(x[1]) == 1, x[0]))
        left = None
        for (d, a, n), x in self.forms:
            left = x.get(bytes(self.mem[d][a:a + n]), set()) if left is None else left & x.get(bytes(self.mem[d][a:a + n]), set())
            if not left:
                return "mixed"
        return next(iter(left)) if len(left) == 1 else "mixed"

    def untouched_elsewhere(self):
        """Nothing outside the known places changed in any of the memories."""
        ref = H.all_of(True, 1, 1) if self.pal else H.reference(self.rate)
        for d, m in self.mem.items():
            now = bytearray(m)
            for dom, a, old, _ in ref:
                if dom == d:
                    now[a:a + len(old)] = self.stock[d][a:a + len(old)]
            if now != self.stock[d]:
                return False
        return True

    def temperatures(self, sensor=55.5, body=(57.5, 41.6, 58.1, 47.8), batt=43.0, pct=92):
        """The table of sensors where this camera has it (the author's notes), in the live memory and in what a restart brings back."""
        half = lambda c: int((c + 20) * 2)
        adc = lambda c: min(range(100, 941), key=lambda a: abs(thermistor(a) - c))
        for m in (self.mem, self.stock):
            put = lambda at, v: m[H.CP].__setitem__(slice(at, at + 2), int(v).to_bytes(2, "little"))
            for at, v in ((0x011BC870, adc(body[0])), (0x011BC87A, adc(body[1])), (0x011BC884, adc(sensor)), (0x011BC886, half(sensor)), (0x011BC898, 789),
                          (0x011BC8AC, adc(body[2])), (0x011BC8C0, adc(body[3])), (0x011BC8CC, half(batt)), (0x011BC75C, pct), (0x011BC7BC, pct)):
                put(at, v)

    def everyone(self):
        return [t for t in self.tasks[1:] if t.alive]

    def running(self):
        """Without the second process of a program, the temperatures on the screen: temps() is that one."""
        return [t for t in self.everyone() if not t.parent]

    def temps(self):
        return [t for t in self.everyone() if t.parent]

    def text(self, path):
        return bytes(self.files.get(path, b"")).decode()

    def leaks(self):
        return {"messages": len(self.messages), "ids": len(self.ids), "copy buffers": len(self.held)}

    # ---- memory behind addresses
    def phys_at(self, a, n):
        for base, m in self.phys:
            if base <= a and a + n <= base + len(m):
                return m, a - base
        raise Err(EIO)

    def note_write(self):
        if self.sysmode in (MOVIE, SQ):
            self.movie_writes += 1
        if self.sysmode in (OFF, STARTING):
            self.off_writes += 1
        if self.sysmode == USB:
            self.usb_writes += 1


OWN = H.ROOT / "reports/installer/startBTCore.sh"               # the one of your own camera, if `permanent.py look` has brought it
OWN = OWN.read_bytes() if OWN.is_file() else None


def stock_bt(rate):
    return OWN or b"stands in for the camera's start-up script, which is Sony's and is not here\n"


def host_address(m) -> int:
    return C.addressof(C.c_char.from_buffer(m))


THERMISTOR = (1312, 1136, 1008, 908, 825, 752, 688, 630, 576, 525, 476, 429, 383, 338, 292, 245, 197, 146, 90, 29, -43, -133)


def thermistor(reading):
    """Degrees of a reading of 100 to 940, with OpenGate Studio's table."""
    i, r = divmod(reading - 100, 40)
    return (THERMISTOR[i] + int((THERMISTOR[min(i + 1, 21)] - THERMISTOR[i]) * r / 40)) / 10


BT = "/usr/bin/startBTCore.sh"


class UsrDisk:
    """The partition mounted on /usr, as far as a program can ask for it here: the numbers are the ones read in the camera on 20 December
    2026, and the script's two blocks are the file itself. Everything else reads as zeros, or as `put` says, and nothing else can be written."""
    NAME, ENTRY, BLOCKS = "/dev/nflasha15", 369104128, (365239, 365240)

    def __init__(self, world):
        self.w, self.tail, self.put, self.log, self.fibmap, self.device = world, bytearray(2048 - 1475), {}, [], None, 0xFC8F
        self.asks = {0x125E: 0, 0x1268: 512, 0x127B: 512}      # read-only, smallest piece, the chip's: as the camera answered on 23 December
        self.bad: dict[int, int | None] = {}                   # blocks of 1 KB that cannot be read: how many times more, or None for good

    def read(self, at, n):
        for k in [k for k in self.bad if k * 1024 < at + n and at < (k + 1) * 1024]:
            if self.bad[k] is not None:
                self.bad[k] -= 1
                if self.bad[k] == 0:
                    del self.bad[k]
            raise Err(EIO)
        b = bytearray(n)

        def lay(where, data):
            a, z = max(at, where), min(at + n, where + len(data))
            if a < z:
                b[a - at:z - at] = data[a - where:z - where]
        script = self.w.files.get(BT, b"")
        head = bytearray(1024)
        struct.pack_into("<IIIII", head, 0, 169984, 679436, 0, 0, 0)
        struct.pack_into("<IIIII", head, 20, 1, 0, 0, 8192, 8192)
        struct.pack_into("<I", head, 40, 2048)
        struct.pack_into("<HHHHH", head, 52, 1, 0xFFFF, 0xEF53, 1, 1)
        struct.pack_into("<H", head, 88, 256)
        lay(1024, head)
        lay(2048 + 44 * 32, struct.pack("<III", 360449, 360450, 360451))
        entry = bytearray(256)
        struct.pack_into("<HHI", entry, 0, 0o100755, 0, len(script))
        struct.pack_into("<HII", entry, 26, 1, 4, 0)
        struct.pack_into("<II", entry, 40, *self.BLOCKS)
        lay(self.ENTRY, entry)
        lay(self.BLOCKS[0] * 1024, (bytes(script) + bytes(self.tail))[:2048])
        for where, data in self.put.items():
            lay(where, data)
        return bytes(b)

    def write(self, at, data):
        """What reaches the flash of one write."""
        k = {b * 1024: i for i, b in enumerate(self.BLOCKS)}[at]             # nothing but the script's own blocks may be written
        whole = bytearray((bytes(self.w.files[BT]) + bytes(self.tail))[:2048])
        whole[k * 1024:k * 1024 + len(data)] = data
        self.log.append(k)
        self.w.files[BT][:] = whole[:1475]
        self.tail[:] = whole[1475:]


GONE = object()                                                  # whose end the parent has been told


class Process(Task):
    def __init__(self, world, path, data, argv, library=False, handed=None):
        super().__init__(world, path)
        self.data, self.argv, self.library = data, argv, library
        self.fds, self.next_fd, self.handlers, self.pending, self.maps = dict(handed or {}), 3, {}, None, {}
        self.rooms, self.cleans = {}, False
        self.sched, self.nice = 0, 0
        if library:                                            # it runs inside the camera application, with its devices open
            self.fds = {7: {"path": "/dev/uipc", "handed": True}, 41: {"path": "/dev/usb_function/ep1", "handed": True}}
            self.sched, self.nice = 2, -5
        self.next_fd = max([3, *self.fds])
        self.exit_code = None
        self.dlopened = False
        self.parent, self.dies_with_it, self.called = None, 0, None
        self.thread = threading.Thread(target=self._thread, daemon=True)
        self.wake = world.now + 1
        self.thread.start()

    # ---- life
    def _thread(self):
        self.sem.acquire()
        try:
            if self.w.over or not self.alive:
                return
            while True:
                self._load()
                try:
                    self._run()
                    break
                except Exec as x:                              # what the kernel does: the new program, the same pid and open files
                    self.data, self.argv, self.name, self.dlopened = bytes(self.w.files[x.path]), x.argv, x.path, False
        except Stop:
            pass
        except BaseException as e:                             # noqa: BLE001 - shown by the scenario
            self.w.errors.append(e)
        finally:
            was, self.alive = self.alive, False
            for fd in list(self.fds):
                self._close(fd)
            for t in self.w.everyone():                        # what the kernel does when the parent of a process ends
                if t.parent is self:
                    t.pending = t.dies_with_it or t.pending
            if was and not self.w.over:
                try:
                    self.w._next(self)
                except Stop:
                    pass

    def _load(self):
        import io
        uc = self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.reg_write(A.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        e = ELFFile(io.BytesIO(self.data))
        base = 0x20000000 if self.library else 0
        seg = [(s["p_vaddr"], s["p_memsz"], s.data()) for s in e.iter_segments() if s["p_type"] == "PT_LOAD"]
        lo = min(v for v, _, _ in seg) & ~4095
        hi = (max(v + n for v, n, _ in seg) + 4095) & ~4095
        uc.mem_map(base + lo, hi - lo, UC_PROT_ALL)
        for v, _, d in seg:
            uc.mem_write(base + v, d)
        for a, n in ((STUBS, 0x2000), (MAGIC, 0x1000), (HEAP, 0x1000000), (STACK, 0x400000)):
            uc.mem_map(a, n, UC_PROT_ALL)
        uc.mem_write(STUBS, struct.pack("<I", 0xD65F03C0) * 0x800)
        uc.mem_write(MAGIC, struct.pack("<I", 0xD4200000) * 4)
        self.heap, self.shared, self.stubs = HEAP + 64, SHARED, []
        dyn = e.get_section_by_name(".dynsym")
        for sec in e.iter_sections():
            if sec["sh_type"] != "SHT_RELA":
                continue
            for r in sec.iter_relocations():
                t, at = r["r_info_type"], base + r["r_offset"]
                if t == 1027:
                    val = base + r["r_addend"]
                else:
                    s = dyn.get_symbol(r["r_info_sym"])
                    val = (base + s["st_value"] if s["st_shndx"] != "SHN_UNDEF" else 0 if s.name == "__gmon_start__" else self.stub(s.name)) + r["r_addend"]
                uc.mem_write(at, struct.pack("<Q", val))
        uc.hook_add(UC_HOOK_CODE, self._hook, begin=STUBS, end=STUBS + 0x1FFF)
        uc.hook_add(UC_HOOK_INTR, self._syscall)
        for v, _, d in seg:                                    # `ic ivau`, and the `dc cvau` right before it: only the version that changes an instruction has them
            for i in range(0, len(d) - 3, 4):
                if struct.unpack_from("<I", d, i)[0] & ~31 == 0xD50B7520:
                    uc.hook_add(UC_HOOK_INSN, self._cleaned, None, base + v + i - 32, base + v + i, A.UC_ARM64_INS_SYS)
                    self.cleans = True
        self.entry = base + e["e_entry"]
        self.ctors = []
        if self.library:
            s = e.get_section_by_name(".init_array")
            self.ctors = list(struct.unpack(f"<{s['sh_size'] // 8}Q", bytes(uc.mem_read(base + s["sh_addr"], s["sh_size"]))))

    def _run(self):
        sp = STACK + 0x3F0000
        if self.library:
            for c in self.ctors:
                self._call(c, sp)
            return
        at = [self.alloc(a.encode() + b"\0") for a in self.argv]
        argv = self.alloc(struct.pack(f"<{len(at) + 1}Q", *at, 0))
        self.start = (len(at), argv)
        self.exit_code = self._call(self.entry, sp)

    def _call(self, pc, sp, *regs):
        uc = self.uc
        uc.reg_write(SP, sp)
        uc.reg_write(LR, MAGIC)
        for i, v in enumerate(regs):
            uc.reg_write(X[i], v)
        while True:
            self.act = self.exc = None
            uc.emu_start(pc, MAGIC)
            if self.exc:
                raise self.exc
            if self.act is None:
                return C.c_int32(uc.reg_read(X[0]) & 0xFFFFFFFF).value
            kind, v = self.act
            if kind == "main":                                 # __libc_start_main(main, ...)
                uc.reg_write(X[0], self.start[0])
                uc.reg_write(X[1], self.start[1])
                uc.reg_write(LR, MAGIC)
                pc = v
            else:                                              # a signal arrived while it slept
                back, regs_now = uc.reg_read(LR), [uc.reg_read(x) for x in X]
                h = self.handlers.get(v, 0)
                if h == 0:
                    raise Stop
                if h != 1:
                    self._call(h, uc.reg_read(SP) - 0x400, v)
                for x, r in zip(X, regs_now):
                    uc.reg_write(x, r)
                uc.reg_write(SP, uc.reg_read(SP) + (0x400 if h != 1 else 0))
                pc = back

    # ---- calls out
    def stub(self, name):
        if name not in self.stubs:
            self.stubs.append(name)
        return STUBS + 16 * self.stubs.index(name)

    def _hook(self, uc, address, _size, _data):
        name = self.stubs[(address - STUBS) // 16]
        try:
            if self.w.over or not self.alive:
                raise Stop
            f = getattr(self, "c_" + name, None)
            if f is None:
                raise NotImplementedError(name)
            n = f.__code__.co_argcount - 1
            args = [uc.reg_read(X[i]) for i in range(n)]
            try:
                r = f(*args)
            except Err as e:
                uc.mem_write(HEAP, struct.pack("<I", e.errno))
                r = -1
            if r is not None:
                uc.reg_write(X[0], r & 0xFFFFFFFFFFFFFFFF)
        except BaseException as e:                             # noqa: BLE001 - raised again by _call
            self.exc = e
            uc.emu_stop()

    def _syscall(self, uc, _no, _data):
        try:
            nr = uc.reg_read(X[8])
            a = [uc.reg_read(X[i]) for i in range(6)]
            w = self.w
            if nr == 175:
                r = 0
            elif nr == 81:
                r = 0
            elif nr == 32:
                r = self._flock(a[0] & 0xFFFFFFFF, a[1])
            elif nr == 35:
                r = self.c_unlink(a[1])
            elif nr == 53:
                r = 0 if self.s(a[1]) in w.files else -ENOENT
            elif nr in (56, 79):                               # as the kernel gives them: the error is the result
                try:
                    if nr == 56:
                        r = self._open(self.s(a[1]), a[2] & ~0x111000)          # O_DIRECT and O_SYNC
                    elif self.s(a[1]) == "" and a[3] & 0x1000:             # fstat of an open file (AT_EMPTY_PATH): the type and the size
                        data = w.files.get(self.fds[a[0] & 0xFFFFFFFF]["path"])
                        st = bytearray(128)
                        struct.pack_into("<I", st, 16, 0o100644)
                        struct.pack_into("<q", st, 48, len(data or b""))
                        self.wr(a[2], bytes(st))
                        r = 0
                    else:
                        assert self.s(a[1]) == "/proc/sys/vm/drop_caches"
                        if w.drop_mode is None:
                            raise Err(ENOENT)
                        self.wr(a[2] + 16, struct.pack("<I", 0o100000 | w.drop_mode))
                        r = 0
                except Err as e:
                    r = -e.errno
            elif nr == 61:                                      # getdents64, few names at a time, so that it has to ask again
                names, out = self.fds[a[0] & 0xFFFFFFFF]["names"], b""
                while names:
                    n = names[0].encode()
                    size = (19 + len(n) + 1 + 7) & ~7
                    if len(out) + size > min(a[2], 96):
                        break
                    out += struct.pack("<QqHB", 5, 0, size, 0) + n + b"\0" * (size - 19 - len(n))
                    names.pop(0)
                self.wr(a[1], out)
                r = len(out)
            elif nr == 63:
                r = self.c_read(a[0], a[1], a[2])
            elif nr == 67:                                      # pread64: the reader of hashes reads at an offset
                b = self._read(a[0] & 0xFFFFFFFF, a[2], a[3])
                self.wr(a[1], b)
                r = len(b)
            elif nr == 68:
                r = self.sys_pwrite(a[0] & 0xFFFFFFFF, a[1], a[2], a[3])
            elif nr == 80:
                f = self.fds[a[0] & 0xFFFFFFFF]
                st, disk = bytearray(128), f.get("dev") == w.usr.NAME
                struct.pack_into("<QQII", st, 0, 5 if disk else 0xFC8F, 1074 if disk else 90122, 0o60600 if disk else 0o100755, 1)
                struct.pack_into("<Q", st, 32, w.usr.device if disk else 0)
                struct.pack_into("<q", st, 48, 0 if disk else len(w.files[f["path"]]))
                self.wr(a[1], bytes(st))
                r = 0
            elif nr == 29:
                f = self.fds[a[0] & 0xFFFFFFFF]
                if a[1] == 1:                                   # FIBMAP
                    k = struct.unpack("<i", self.rd(a[2], 4))[0]
                    assert f["path"] == BT and k in (0, 1)
                    v = (w.usr.fibmap or w.usr.BLOCKS)[k]
                else:
                    assert f.get("dev") == w.usr.NAME
                    v = w.usr.asks[a[1]]
                self.wr(a[2], struct.pack("<I", v))
                r = 0
            elif nr == 223:                                     # forget what is kept of a file
                r = 0
            elif nr == 222 and self.fds[a[4]].get("dev") != "/dev/mem":       # to see if a file is still in memory: here there is no such memory
                r = -12
            elif nr == 113:
                r = self.c_clock_gettime(a[0], a[1])
            elif nr == 78:
                r = self._readlink(self.s(a[1]), a[2], a[3])
            elif nr == 116:
                t = b"<6>[    0.000000] simulated\n"
                assert a[0] == 3 and a[2] > len(t)
                self.wr(a[1], t)
                r = len(t)
            elif nr == 222:
                assert a[2] == 1 and a[3] == 1, "read-only, shared"
                r = self.c_mmap(0, a[1], a[2], a[3], a[4], a[5])
            elif nr == 215:
                r = self.c_munmap(a[0], a[1])
            elif nr == 129:
                assert a[1] == 15
                t = next((t for t in w.everyone() if t.c_getpid() == a[0]), None)
                if t:
                    t.pending = 15
                r = 0 if t else -3
            elif nr == 43:
                assert self.s(a[0]) == "/setting"
                r = -5 if w.setting_free is None else 0
                if not r:
                    self.wr(a[1], struct.pack("<5Q", 0x4D44, 16384, 1278, w.setting_free, w.setting_free))
            elif nr == 40:
                assert self.s(a[1]) == "/usr" and a[3] & 32
                want = not a[3] & 1
                if w.on_flash and w.on_flash("remount", "rw" if want else "ro", b"") is False:
                    r = -EROFS
                else:
                    w.usr_rw, r = want, 0
                    w.flash_log.append("usr " + ("rw" if want else "ro"))
            else:
                raise NotImplementedError(f"syscall {nr}")
            uc.reg_write(X[0], r & 0xFFFFFFFFFFFFFFFF)
        except Err as e:
            uc.reg_write(X[0], -e.errno & 0xFFFFFFFFFFFFFFFF)
        except BaseException as e:                             # noqa: BLE001
            self.exc = e
            uc.emu_stop()

    # ---- guest memory
    def alloc(self, data):
        a = self.heap = (self.heap + 15) & ~15
        self.heap += len(data) + 16
        if self.heap > HEAP + 0xF00000:
            raise MemoryError("the simulated heap is full: a leak?")
        self.uc.mem_write(a, bytes(data))
        return a

    def s(self, a):
        out = b""
        while b"\0" not in out:
            out += bytes(self.uc.mem_read(a + len(out), 64))
            assert len(out) < 8192
        return out[:out.index(b"\0")].decode("latin1")

    def rd(self, a, n):
        return bytes(self.uc.mem_read(a, n))

    def wr(self, a, b):
        self.uc.mem_write(a, bytes(b))

    def i32(self, v):
        return C.c_int32(v & 0xFFFFFFFF).value

    # ---- printf and scanf
    def _format(self, fmt, nxt):
        def one(m):
            flags, width, prec, size, c = m.groups()
            if c == "%":
                return "%"
            v = nxt()
            if c == "s":
                t = self.s(v)
                return f"{t:<{width or 0}}" if "-" in flags else f"{t:>{width or 0}}"
            if c == "c":
                return chr(v & 255)
            bits = 64 if size in ("l", "ll", "z") else 32
            v &= (1 << bits) - 1
            if c in "di" and v >> (bits - 1):
                v -= 1 << bits
            return f"{v:{'<' if '-' in flags else '0' if '0' in flags else ''}{width or ''}{'x' if c == 'x' else 'd'}}"
        out = re.sub(r"%([-0 +#]*)(\d+)?(?:\.(\d+))?(hh|h|ll|l|z)?([diuxcs%])", one, fmt)
        return out.encode("latin1")

    def _varargs(self, fixed):
        uc = self.uc
        st = {"i": fixed, "sp": uc.reg_read(SP)}

        def nxt():
            if st["i"] < 8:
                st["i"] += 1
                return uc.reg_read(X[st["i"] - 1])
            st["sp"] += 8
            return struct.unpack("<Q", self.rd(st["sp"] - 8, 8))[0]
        return nxt

    def c_snprintf(self, out, n, fmt):
        b = self._format(self.s(fmt), self._varargs(3))
        if n:
            self.wr(out, b[:n - 1] + b"\0")
        return len(b)

    def c_fprintf(self, fp, fmt):
        b = self._format(self.s(fmt), self._varargs(2))
        self._write(fp, b)
        return len(b)

    def c_vfprintf(self, fp, fmt, va):
        stack, top, _, off, _ = struct.unpack("<QQQii", self.rd(va, 32))
        st = {"off": off, "stack": stack}

        def nxt():
            if st["off"] < 0:
                st["off"] += 8
                return struct.unpack("<Q", self.rd(top + st["off"] - 8, 8))[0]
            st["stack"] += 8
            return struct.unpack("<Q", self.rd(st["stack"] - 8, 8))[0]
        b = self._format(self.s(fmt), nxt)
        self._write(fp, b)
        return len(b)

    def c___isoc99_sscanf(self, text, fmt):
        t, f, pos, n, nxt = self.s(text), self.s(fmt), 0, 0, self._varargs(2)
        for m in re.finditer(r"%(\d+)?(ll|l)?([dusx])|(\s+)|(.)", f):
            width, size, c, space, lit = m.groups()
            if space or c:
                while pos < len(t) and t[pos].isspace():
                    pos += 1
            if space:
                continue
            if lit:
                if pos >= len(t) or t[pos] != lit:
                    break
                pos += 1
                continue
            g = re.match({"s": r"\S{1,%s}" % (width or 4096), "x": r"(0x)?[0-9a-fA-F]+"}.get(c, r"-?\d+"), t[pos:])
            if not g:
                break
            pos += g.end()
            a = nxt()
            if c == "s":
                self.wr(a, g.group().encode("latin1") + b"\0")
            else:
                self.wr(a, struct.pack("<Q" if size else "<I", int(g.group(), 16 if c == "x" else 10) & (2**64 - 1 if size else 2**32 - 1)))
            n += 1
        return n

    # ---- files
    def c_statvfs(self, path, out):
        assert self.s(path) == "/tmp_wbshd", self.s(path)
        self.wr(out, struct.pack("<5Q", 4096, 4096, 1 << 15, self.w.room >> 12, self.w.room >> 12))      # block, fragment, blocks, free, free to all
        return 0

    def _special(self, p):
        w = self.w
        if p in w.special:
            return w.special[p].decode()
        if p == "/proc/mounts":
            t = f"none /tmp_wbshd tmpfs rw,relatime 0 0\n/dev/nflasha2 /setting vfat {'ro' if w.setting_ro else 'rw'},sync,noatime,nodiratime 0 0\n"      # as on the camera
            t += f"/dev/nflasha10 /tmp vfat rw,sync 0 0\n/dev/nflasha15 /usr ext2 {'rw' if w.usr_rw else 'ro'},sync,noatime,nodiratime 0 0\n"
            return t + ("/dev/mmcb1 /image_msa exfat rw 0 0\n" if w.card else "")
        if p == "/proc/meminfo":
            return "MemTotal:         500000 kB\nMemFree:           40600 kB\nMemAvailable:      55940 kB\n"          # as on the camera, 23-dic
        if p == "/proc/partitions":
            return "major minor  #blocks  name\n\n 8 0 1024 nflasha\n" + (" 179 0 62500000 mmcb\n" if w.card else "")
        if p == "/proc/snsc_boot_time":
            return f"{(w.now - w.boot_base) // 1000000}\n"
        if p == f"/proc/{w.im_pid}/comm":
            return "im.elf\n" if w.im_up else None
        if p in ("/proc/1/comm", "/proc/77/comm"):
            return "init\n"
        m = re.fullmatch(r"/proc/(\d+)/comm", p)
        t = m and next((t for t in w.everyone() if t.c_getpid() == int(m.group(1))), None)
        if t:
            return t.comm() + "\n"
        if p == f"/proc/{w.im_pid}/maps":
            return "".join(f"{b:x}-{b + 0x100000:x} r-xp 00000000 1f:0f 99 /usr/lib/{n}\n{b + 0x100000:x}-{b + 0x200000:x} rw-p 00100000 1f:0f 99 /usr/lib/{n}\n"
                           for b, n in ((LIBMPR, "libmpr.so"), (APPFW, "appFw.so"), (LIBOBJ, "libObj.so")))
        return None

    def _open(self, p, flags):
        w = self.w
        acc, creat, excl, trunc, app = flags & 3, flags & 0x40, flags & 0x80, flags & 0x200, flags & 0x400
        f = {"path": p, "pos": 0, "acc": acc, "app": app}
        sp = self._special(p)
        if sp is not None:
            f["data"] = bytearray(sp.encode())
        elif p == "/proc/sys/vm/drop_caches":
            if w.drop_mode is None:
                raise Err(ENOENT)
            if not w.drop_mode & (0o200 if acc else 0o400):
                raise Err(EACCES)                              # the kernel refuses these to root as well
            f["dev"] = p
        elif p == "/proc/self/exe":                           # the file this program was started from
            if acc:
                raise Err(EACCES)
            f["data"] = bytearray(self.data)
        elif p == "/dev/kmsg":                                 # the kernel's log: ten lines at most from one opening
            if not w.kernel_log_opens:
                raise Err(ENOENT)
            assert acc, "only to write"
            f.update(dev=p, lines=0)
        elif p in ("/dev/mem", "/dev/pcidma", "/dev/null", w.usr.NAME) or p == f"/proc/{w.im_pid}/mem":
            f["dev"] = p
        elif p == "/proc":                                     # its list: the processes that `_special` knows, and what is not a process
            pids = {1, 77, w.im_pid} | {t.c_getpid() for t in w.everyone()} | {int(m[1]) for k in w.special if (m := re.fullmatch(r"/proc/(\d+)/comm", k))}
            f.update(dev="dir", names=[".", "..", *map(str, sorted(pids)), "mounts", "self", "sys"])
        elif p in ("/setting", "/tmp_wbshd", "/proc/sys/vm") or p == "/bin/busybox" and w.busybox:
            f["dev"] = "dir"
        elif p.startswith("/image_msa/"):
            if not (w.card and p in w.card_files):
                raise Err(ENOENT)
            f["data"] = bytearray()
        else:
            there = p in w.files
            if there and creat and excl:
                raise Err(EEXIST)
            if not there and not creat:
                raise Err(ENOENT)
            if acc and p.startswith("/usr/") and not w.usr_rw:
                raise Err(EROFS)
            if not p.startswith(("/setting/", "/tmp_wbshd/", "/usr/", "/tmp/")):
                raise Err(ENOENT)
            if not there and p.startswith("/tmp_wbshd/") and not w.ram_ok:
                raise Err(EROFS)
            if not there or trunc:
                self._flash("create" if not there else "truncate", p, b"")
                w.files[p] = bytearray()
            f["data"] = w.files[p]
        if app:
            f["pos"] = len(f["data"])
        self.next_fd += 1
        self.fds[self.next_fd] = f
        return self.next_fd

    def _flash(self, what, p, data):
        if not p.startswith(("/setting", "/usr")):
            return True
        if self.w.setting_ro and p.startswith("/setting"):
            raise Err(EROFS)
        self.w.flash_log.append(f"{what} {p}")
        self.w.flash_modes.append((self.w.sysmode, what, p))
        if self.w.on_flash:
            r = self.w.on_flash(what, p, data)
            if r is False:
                raise Err(EIO)
            if isinstance(r, bytes):
                return r
        return True

    def _readlink(self, p, out, n):
        m = re.fullmatch(r"/proc/(self|\d+)/fd/(\d+)", p)
        who = self if m.group(1) == "self" else next((t for t in self.w.everyone() if t.c_getpid() == int(m.group(1))), None)
        fds = who.fds if who else {}
        fd = int(m.group(2))
        if fd not in fds:
            raise Err(ENOENT)
        b = fds[fd]["path"].encode()[:n]
        self.wr(out, b)
        return len(b)

    def c_readlink(self, p, out, n):
        return self._readlink(self.s(p), out, n)

    def c_sched_getscheduler(self, _p):
        return self.sched

    def c_sched_setscheduler(self, _p, policy, _sp):
        self.sched = policy
        return 0

    def c_getpriority(self, _w, _p):
        return self.nice

    def c_setpriority(self, _w, _p, v):
        self.nice = self.i32(v)
        return 0

    def _close(self, fd):
        f = self.fds.pop(fd, None)
        if f is None:
            raise Err(9)
        if self.w.locks.get(f["path"]) == (self, fd):
            del self.w.locks[f["path"]]
        return 0

    def _write(self, fd, b, at=None):
        f, w = self.fds[fd], self.w
        dev = f.get("dev")
        if dev in ("/dev/null", "/proc/sys/vm/drop_caches"):
            return len(b)
        if dev == "/dev/kmsg":                                 # one write, one line; the kernel refuses more than 992 bytes
            assert re.fullmatch(rb"<\d>[ -~]+\n", b), b
            if len(b) > 992:
                raise Err(22)
            f["lines"] += 1
            if f["lines"] <= 10:
                w.kernel_log.append((w.now, b.decode()))
            return len(b)
        if dev == f"/proc/{w.im_pid}/mem":
            assert LIBMPR <= at < LIBMPR + H.SIZES[H.LM], hex(at)
            w.note_write()
            w.mem[H.LM][at - LIBMPR:at - LIBMPR + len(b)] = b
            return len(b)
        assert dev is None, f["path"]
        if f["path"].startswith("/usr/") and not w.usr_rw:
            raise Err(EROFS)
        if w.ram_copy_short is not None and f["path"].startswith("/tmp_wbshd/og4224/"):
            b = b[:max(0, w.ram_copy_short - len(f["data"]))]       # a short write: the caller is told how much went in
        r = self._flash("write", f["path"], b)
        landed = r if isinstance(r, bytes) else b
        pos = len(f["data"]) if f["app"] else f["pos"] if at is None else at
        f["data"][pos:pos + len(b)] = landed
        if at is None:
            f["pos"] = pos + len(b)
        return len(b)

    def _read(self, fd, n, at=None):
        f, w = self.fds[fd], self.w
        dev = f.get("dev")
        if dev == "/dev/mem":
            m, o = w.phys_at(at, n)
            return bytes(m[o:o + n])
        if dev and dev.endswith("/mem"):
            return w.im_read(at, n)
        if dev == "/dev/null":
            return b""
        if dev == w.usr.NAME:
            assert n % 512 == 0 and at % 512 == 0, "a direct read of whole pieces"
            return w.usr.read(at, n)
        pos = f["pos"] if at is None else at
        b = bytes(f["data"][pos:pos + n])
        if at is None:
            f["pos"] += len(b)
        return b

    def sys_pwrite(self, fd, buf, n, at):
        """Straight to the partition of /usr. What reaches it can be spoiled like any write of the script."""
        f, b = self.fds[fd], self.rd(buf, n)
        assert f.get("dev") == self.w.usr.NAME and f["acc"] and n == 1024 and buf % 512 == 0, (f["path"], n)
        r = self._flash("write", BT, b)
        self.w.usr.write(at, r if isinstance(r, bytes) else b)
        return n

    def c_open(self, p, flags):
        return self._open(self.s(p), flags)

    def c_close(self, fd):
        return self._close(fd & 0xFFFFFFFF)

    def c_read(self, fd, buf, n):
        b = self._read(fd & 0xFFFFFFFF, n)
        self.wr(buf, b)
        return len(b)

    def c_write(self, fd, buf, n):
        return self._write(fd & 0xFFFFFFFF, self.rd(buf, n))

    def c_pread(self, fd, buf, n, at):
        b = self._read(fd & 0xFFFFFFFF, n, at)
        self.wr(buf, b)
        return len(b)

    def c_pwrite(self, fd, buf, n, at):
        return self._write(fd & 0xFFFFFFFF, self.rd(buf, n), at)

    def c_fsync(self, fd):
        f = self.fds[fd & 0xFFFFFFFF]
        if self.w.on_fsync and self.w.on_fsync(f["path"]) is False:
            raise Err(EIO)
        return 0

    def c_fopen(self, p, mode):
        try:
            return self._open(self.s(p), {"r": 0, "w": 1 | 0x40 | 0x200, "a": 1 | 0x40 | 0x400}[self.s(mode)[0]])
        except Err:
            return 0

    c_fclose = c_close

    def c_fileno(self, fp):
        return fp

    def c_ftruncate(self, fd, n):
        assert n == 0 and not self.fds[fd]["path"].startswith("/setting")
        self.fds[fd]["data"][:] = b""
        return 0

    def c_rewind(self, fp):
        self.fds[fp]["pos"] = 0

    def c_fflush(self, fp):
        return 0

    def c_fgets(self, buf, n, fp):
        f = self.fds[fp]
        rest = bytes(f["data"][f["pos"]:f["pos"] + self.i32(n) - 1])
        if not rest:
            return 0
        line = rest[:rest.index(b"\n") + 1] if b"\n" in rest else rest
        f["pos"] += len(line)
        self.wr(buf, line + b"\0")
        return buf

    def c_fputs(self, s, fp):
        self._write(fp, self.s(s).encode("latin1"))
        return 1

    def c_fputc(self, c, fp):
        self._write(fp, bytes([c & 255]))
        return c & 255

    def c_fwrite(self, buf, size, n, fp):
        if size * n:
            self._write(fp, self.rd(buf, size * n))
        return n

    def c___xstat(self, _v, p, buf):
        path = self.s(p)
        if path not in self.w.files:
            raise Err(ENOENT)
        self.wr(buf, bytes(48) + struct.pack("<Q", len(self.w.files[path])) + bytes(72))
        return 0

    def c_unlink(self, p):
        path = self.s(p)
        if self.w.setting_ro and path.startswith("/setting"):          # the kernel looks at this before it looks for the name
            raise Err(EROFS)
        if path not in self.w.files:
            raise Err(ENOENT)
        self._flash("unlink", path, b"")
        del self.w.files[path]
        return 0

    def c_rename(self, a, b):
        a, b = self.s(a), self.s(b)
        if self.w.setting_ro and a.startswith("/setting"):
            raise Err(EROFS)
        if a not in self.w.files:
            raise Err(ENOENT)
        self._flash("rename", a, b.encode())
        self.w.files[b] = self.w.files.pop(a)
        return 0

    def c_opendir(self, p):
        p = self.s(p)
        if p == "/setting":                                    # what the folder holds on the flash: the top names only, as readdir gives them
            if self.w.listing_fails:
                self.uc.mem_write(HEAP, struct.pack("<I", EIO))
                return 0
            self.w.listings += 1
            names = [".", "..", *sorted({k[9:].split("/")[0] for k in self.w.files if k.startswith("/setting/")})]
        else:
            assert p == "/proc", p
            names = ["1", "77", "self", str(self.w.im_pid), "mounts"]
        self.next_fd += 1
        self.fds[self.next_fd] = {"path": p, "list": names}
        return self.next_fd

    def c_readdir(self, d):
        left = self.fds[d]["list"]
        if not left:
            return 0
        if not hasattr(self, "dirent"):
            self.dirent = self.alloc(bytes(280))
        self.wr(self.dirent, bytes(19) + left.pop(0).encode() + b"\0")
        return self.dirent

    c_closedir = c_close

    def _flock(self, fd, op):
        f = self.fds[fd]
        held = self.w.locks.get(f["path"])
        if held and held != (self, fd):
            assert op & 4
            raise Err(11)
        self.w.locks[f["path"]] = (self, fd)
        return 0

    def c_flock(self, fd, op):
        return self._flock(fd & 0xFFFFFFFF, op)

    def c_getrusage(self, _who, out):
        self.wr(out, bytes(144))
        return 0

    # ---- memory
    def c_mmap(self, _a, n, _prot, _flags, fd, off):
        if fd & 0xFFFFFFFF == 0xFFFFFFFF:                      # a piece of address space, with nothing in it, for a map that needs a given address
            assert _prot == 0 and _flags & 0x32 == 0x22 and n & 4095 == 0
            at = self.shared + 0x3000                          # of any colour
            self.shared += n + 0x200000
            self.rooms[at] = [n, None]
            return at
        if _flags & 0x10:                                      # and that map
            room = next(r for r, (size, _) in self.rooms.items() if r <= _a and _a + n <= r + size)
            assert self.rooms[room][1] is None and _a & 4095 == 0 and self.fds[fd & 0xFFFFFFFF].get("dev") == "/dev/mem" and AV_PHYS <= off < AV_PHYS + H.SIZES[H.AV]
            assert self.cleans
            assert (_a - (0xFFFFFFC001000000 + off - AV_PHYS)) & 0xFFFF == 0, "an address of another colour: the driver would keep the old instruction"
            m, o = self.w.phys_at(off, n)
            self.uc.mem_map_ptr(_a, n, UC_PROT_ALL, host_address(m) + o)
            self.rooms[room][1] = (_a, n, off, bytes(m[o:o + n]), set())
            self.w.note_write()
            return _a
        assert self.fds[fd & 0xFFFFFFFF].get("dev") == "/dev/mem" and off & 4095 == 0
        n = (n + 4095) & ~4095
        m, o = self.w.phys_at(off, n)
        at = self.shared
        self.shared += n + 0x200000
        self.uc.mem_map_ptr(at, n, UC_PROT_ALL, host_address(m) + o)
        self.maps[at] = (n, off)
        if AV_PHYS <= off < AV_PHYS + H.SIZES[H.AV]:
            self.w.note_write()
        return at

    def _cleaned(self, _uc, _reg, cp, _data):
        """`dc cvau` and `ic ivau`: which 16 bytes of a map of the driver's were cleaned; the second one counts only after the first."""
        op = {11: "dc", 5: "ic"}.get(cp.crm) if (cp.op1, cp.crn, cp.op2) == (3, 7, 1) else None
        assert op, "an instruction on the caches that nobody expects here"
        for _, inside in self.rooms.values():
            if inside and inside[0] <= cp.val < inside[0] + inside[1]:
                i = (cp.val - inside[0]) & ~15
                if op == "dc" or ("dc", i) in inside[4]:
                    inside[4].add((op, i))
        return 1

    def c_munmap(self, a, n):
        if a in self.rooms:
            size, inside = self.rooms.pop(a)
            assert size == n and inside
            at, k, off, before, clean = inside
            now = bytes(self.uc.mem_read(at, k))
            for i in range(0, k, 16):                          # whatever changed was cleaned from both caches
                assert now[i:i + 16] == before[i:i + 16] or {("dc", i), ("ic", i)} <= clean, "a change that the driver may not see"
            self.uc.mem_unmap(at, k)
            return 0
        size, off = self.maps.pop(a)
        assert size == (n + 4095) & ~4095
        if off == FB0:
            self.w.screen.append((self.w.now, "restored"))
        self.uc.mem_unmap(a, size)
        return 0

    def c_malloc(self, n):
        return self.alloc(bytes(n))

    def c_free(self, _p):
        return None

    def c_memcpy(self, d, s, n):
        if n:
            self.wr(d, self.rd(s, n))
        return d

    def c_memset(self, d, v, n):
        if n:
            self.wr(d, bytes([v & 255]) * n)
        return d

    def c_bcmp(self, a, b, n):
        return int(self.rd(a, n) != self.rd(b, n))

    def c_strlen(self, a):
        return len(self.s(a))

    def c_strcmp(self, a, b):
        a, b = self.s(a), self.s(b)
        return (a > b) - (a < b)

    def c_strstr(self, a, b):
        i = self.s(a).find(self.s(b))
        return a + i if i >= 0 else 0

    def c_atoi(self, a):
        m = re.match(r"\s*-?\d+", self.s(a))
        return int(m.group()) if m else 0

    def c___errno_location(self):
        return HEAP

    # ---- process
    def c___libc_start_main(self, main):
        self.act = ("main", main)
        self.uc.emu_stop()

    def c__exit(self, code):
        self.exit_code = self.i32(code)
        raise Stop

    def c_abort(self):
        raise AssertionError("abort()")

    def c_fork(self):
        return 0                                               # goes on as the child

    def comm(self):
        return self.called or self.name.rsplit("/", 1)[-1][:15]

    def c_posix_spawn(self, pid, p, actions, attr, argv, _env):
        path, args = self.s(p), []
        assert not actions and not attr
        while (a := struct.unpack("<Q", self.rd(argv + 8 * len(args), 8))[0]):
            args.append(self.s(a))
        if path not in self.w.files or self.w.exec_fails:
            return ENOENT
        t = self.w.spawn(path, *args[1:], handed={n: dict(f, handed=True) for n, f in self.fds.items()})
        t.parent, t.sched, t.nice = self, self.sched, self.nice
        self.wr(pid, struct.pack("<i", t.c_getpid()))
        return 0

    def c_prctl(self, what, v, *_):
        if what == 1:                                          # PR_SET_PDEATHSIG
            self.dies_with_it = v
        else:
            assert what == 15                                  # PR_SET_NAME
            self.called = self.s(v)[:15]
        return 0

    def c_getppid(self):
        return self.parent.c_getpid() if self.parent and self.parent.alive else 1

    def c_waitpid(self, pid, how, options):
        assert options == 1                                    # WNOHANG
        t = next((t for t in self.w.tasks[1:] if t.parent is self and t.c_getpid() == pid), None)
        if not t:
            raise Err(10)                                      # ECHILD
        if t.alive:
            return 0
        if how:
            self.wr(how, struct.pack("<i", ((t.exit_code or 0) & 255) << 8))
        t.parent = GONE
        return pid

    def c_kill(self, pid, n):
        t = next((t for t in self.w.everyone() if t.c_getpid() == pid), None)
        if not t:
            raise Err(3)                                       # ESRCH
        t.pending = n
        return 0

    def c_setsid(self):
        return 1

    def c_chdir(self, _p):
        return 0

    def c_dup2(self, _a, b):
        return b

    def c_getpid(self):
        return 2000 + self.order

    def c_geteuid(self):
        return 0

    def c_signal(self, n, h):
        old = self.handlers.get(n, 0)
        self.handlers[n] = h
        return old

    def c_usleep(self, us):
        self.w.sleep(self, us & 0xFFFFFFFF)
        self.uc.reg_write(X[0], 0)
        if self.pending:
            self.act, self.pending = ("signal", self.pending), None
            self.uc.emu_stop()

    def c_mkdir(self, p, _mode):
        p = self.s(p)
        if not p.startswith("/tmp_wbshd/") or "/" in p[len("/tmp_wbshd/"):]:
            raise Err(EACCES)                                  # nothing else is expected
        if not self.w.ram_ok:
            raise Err(EROFS)
        if p in self.w.dirs:
            raise Err(EEXIST)
        self.w.dirs.add(p)
        return 0

    def c_execv(self, p, argv):
        path, args = self.s(p), []
        while (a := struct.unpack("<Q", self.rd(argv + 8 * len(args), 8))[0]):
            args.append(self.s(a))
        if path not in self.w.files:
            raise Err(ENOENT)
        if self.w.exec_fails:
            raise Err(EACCES)
        if path.startswith("/tmp_wbshd/") and path.rsplit("/", 1)[0] not in self.w.dirs | {"/tmp_wbshd"}:
            raise Err(ENOENT)
        self.w.execs.append((self.argv[0], path, args))
        raise Exec(path, args)

    def c_mlockall(self, flags):
        self.w.mlocks.append((self.argv[0], flags, self.dlopened))
        return 0

    def c_clock_gettime(self, _c, t):
        self.wr(t, struct.pack("<QQ", self.w.now // 1000000, self.w.now % 1000000 * 1000))
        return 0

    def c_system(self, cmd):
        cmd = self.s(cmd)
        w = self.w
        m = re.fullmatch(r"(/\S+) (--\S+)(?: </dev/null >/\S+ 2>&1)?( &)?", cmd)
        if m:
            if m.group(1) not in w.files:
                return 127 << 8
            p = w.spawn(m.group(1), m.group(2), handed={n: dict(f, handed=True) for n, f in self.fds.items()})
            p.sched, p.nice = self.sched, self.nice
            if m.group(3):
                return 0
            while p.alive:
                w.sleep(self, 1000)
            return ((p.exit_code or 0) & 255) << 8
        m = re.fullmatch(r"/bin/busybox killall opengated 2>/dev/null", cmd)
        assert m, cmd
        if not w.busybox:
            return 127 << 8
        for p in w.everyone():
            if p.comm() == "opengated":                        # by its name, wherever it runs from
                p.pending = 15
        return 0

    # ---- Sony's message library, the lamp and the PCI copy device
    def c_dlopen(self, p, _f):
        self.dlopened = True
        return 0x77 if self.s(p) == "/usr/lib/libosal_uipc.so" else 0

    def c_dlsym(self, _h, name):
        return self.stub(self.s(name))

    def c_osal_dynamic_id(self, cmd, _a, b):
        w = self.w
        if cmd & 0xFFFFFFFF == 42:
            w.next_id += 1
            w.ids[w.next_id] = []
            self.wr(b, struct.pack("<I", w.next_id))
        else:
            assert cmd & 0xFFFFFFFF == 74
            del w.ids[b & 0xFFFFFFFF]
        return 0

    def c_osal_valloc_msg_wait(self, qid, out, size, _f):
        if not hasattr(self, "pool"):
            self.pool = [self.alloc(bytes(0x200)) for _ in range(8)]
        a = next(p for p in self.pool if p not in self.w.messages)
        self.wr(a, bytes(0x200))
        self.w.messages[a] = {"q": qid & 0xFFFFFFFF, "src": None}
        self.wr(out, struct.pack("<Q", a))
        return 0

    def c_osal_set_msg_src(self, msg, src):
        self.w.messages[msg]["src"] = src & 0xFFFFFFFF
        return 0

    def c_osal_snd_msg(self, qid, msg):
        w, q = self.w, qid & 0xFFFFFFFF
        b, src = self.rd(msg, 0x40), w.messages.pop(msg)["src"]
        if q == 0x807E002F:
            w.leds.append((w.now, struct.unpack_from("<I", b, 4)[0], struct.unpack_from("<I", b, 12)[0]))
            return 0
        if q == 0x807A0020:                                    # a button, told to the application as Sony's input.ko does (read on the camera on 21-Dec)
            if self.w.on_press and self.w.on_press() is False:
                w.messages[msg] = {"q": q, "src": src}         # not taken: it is still the sender's
                return -1
            code, zero, value, option, one = struct.unpack_from("<5I", b, 0)
            if code == 0x71C9:                                 # the dial, with the words that its own entry has
                took = w.on_dial(value) if w.on_dial else None
                if took is False:
                    w.messages[msg] = {"q": q, "src": src}
                    return -1
                assert src == 0x00410025 and (zero, option, one) == (0, 0x104, 1) and value in (1, 2, 3), b[:20].hex()
                w.dials.append((w.now, value))
                w.dial_entry(value)
                if took != "deaf" and w.sysmode in (PHOTO, MOVIE):
                    w.dial_due.append((w.now + w.dial_us[value], PHOTO if value == 1 else MOVIE))
                return 0
            assert src == 0x00410025 and (zero, one) == (0, 1) and code == 0x1F1 and value in (0, 1) and option == 0, b[:20].hex()
            w.presses.append((w.now, value, self.name))
            w.press_due.append((w.now + w.press_us, list(w.key_entries(code)), value))
            return 0
        assert q == 0x0061003C
        cmd = struct.unpack_from("<H", b, 0)[0]
        r = bytearray(0x40)
        if cmd == 0x20:
            size = struct.unpack_from("<H", b, 0x14)[0]
            w.next_id += 1
            slot = next(i for i in range(8) if i not in w.held.values())
            w.held[w.next_id] = slot
            struct.pack_into("<I", r, 0x0C, w.next_id)
            struct.pack_into("<QI", r, 0x18, DMM_PHYS + slot * 0x1000, size)
        else:
            assert cmd == 0x23
            del w.held[struct.unpack_from("<I", b, 8)[0]]
        w.ids[src].append(bytes(r))
        return 0

    def c_osal_rcv_msg_tmo(self, qid, out, _t):
        q = self.w.ids[qid & 0xFFFFFFFF]
        if not q:
            return -1
        b = q.pop(0)
        self.c_osal_valloc_msg_wait(qid, out, 0, 0)
        a = struct.unpack("<Q", self.rd(out, 8))[0]
        self.wr(a, b)
        return 0

    def c_osal_snd_sync_msg(self, qid, msg):
        assert qid & 0xFFFFFFFF == 0x928A0770
        cp, size = struct.unpack("<QI", self.rd(msg + 0x18, 12))
        assert cp % 64 == 0 and (size == 64 or (self.w.page_reads or self.w.rate in H.ALL) and size % 64 == 0 and (cp & 0xFFF) + size <= 4096), size
        self.wr(msg + 1, b"\1")
        return 0

    def c_osal_free_msg(self, _q, msg):
        del self.w.messages[msg]
        return 0

    def c_ioctl(self, fd, req, p):
        w = self.w
        assert self.fds[fd & 0xFFFFFFFF]["path"] == "/dev/pcidma" and req == 0x40185001
        b0, b1, way, _, size, src, dst = struct.unpack("<BBBBIQQ", self.rd(p, 24))
        # 64 bytes, always; the memory watch, and the version that has them all, copy up to a page at a time, only to read, and never across a page
        assert (b0, b1) == (0, 5) and (size == 64 or (w.page_reads or w.rate in H.ALL) and way == 0 and size % 64 == 0 and (src & 0xFFF) + size <= 4096 and (dst & 0xFFF) + size <= 4096), size
        w.dma_size = size
        w.now += 40
        w.dma += 1
        w.copier, w.dma_by = self, self.called or self.name     # which program makes this copy
        if w.on_dma and w.on_dma(w.dma, way, dst if way else src) is False:
            return -1
        if (dst if way else src) + size > len(w.mem[H.CP]):         # past the end of the coprocessor's memory
            return -1
        if way == 0:
            m, o = w.phys_at(dst, size)
            m[o:o + size] = bytes(w.mem[H.CP][src:src + size])
        else:
            m, o = w.phys_at(src, size)
            w.note_write()
            w.mem[H.CP][dst:dst + size] = m[o:o + size]
        return 0

    # ---- the lamp, as the helpers drive it
    def c__ZN14CIFInfraIndctr11GetInstanceEv(self):
        return HEAP

    def c__ZN14CIFInfraIndctr15ReleaseInstanceEv(self):
        return 0

    def c__ZN14CIFInfraIndctr8SetStateEiRN11InfraIndctr6TStateE(self, _i, led, st):
        self.w.leds.append((self.w.now, led, struct.unpack("<i", self.rd(st, 4))[0]))
        return 0
