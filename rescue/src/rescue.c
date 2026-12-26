/* SPDX-License-Identifier: GPL-3.0-or-later
 * rescue.c - the program that runs inside a ZV-E1 that no longer switches on. It comes in through the chip's start over the cable, lives in its internal RAM and
 * answers with the camera's light. It uses neither Sony's system nor its keys: it compares and puts back the bytes as they are in the memory, already ciphered,
 * copied before with the camera healthy (permanent.py copy).
 *
 * NEVER RUN ON A REAL CAMERA. It has run only in a simulated chip and memory, on a computer.
 *
 *   without WRITES   only reads. That binary has no order to write in it.
 *   with WRITES      puts back ONE piece of 4 KB, and only if the memory is the one of the copy: the same table of partitions, the same ciphering key, and the
 *                    same version, known by the head of the disk or, if that is damaged, because at least 8 of the 16 pieces are the original ones.
 *   with MARK        something else: puts or takes off the mark with which the camera starts in Sony's updater (src/belt.h). From 2 to 4 sectors of 512
 *                    bytes, which the camera itself ciphered when it was healthy. Each one has to be one of the two that are known, the one before or the one
 *                    after: with a single different one, none is written. They go in order, and the last is the one that counts: halfway it does nothing.
 *
 * Addresses: the ones published for this chip by DavidBuchanan314/ILCE-7M4-RE. The light (port 18, pin 0) is confirmed by this camera's own kernel line:
 * error.led=18,0. The memory is spoken to by the public SDHCI and eMMC standards; on purpose in the slowest and simplest way: one wire, 400 kHz, no DMA. */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32; typedef unsigned long long u64;

#ifdef MARK
#define SECTORS 4
struct plan {
    char magic[8];
    u32 follow, crc_all;
    u32 mode;                                                  /* 4 look, 5 put it, 6 take it off, 7 put it even if one sector is not known, when another is */
    u32 crc_table, count, zero;
    struct { u32 where, before, after; } s[SECTORS];           /* in the order they are written; behind the program, how they are left */
    u32 zeros[8];
};
#else
#define PIECES 16                                              /* of 4 KB: 64 KB of the memory around what open gate changes */
struct plan {
    char magic[8];                                             /* "OGRESCAT" */
    u32 follow, crc_all;                                       /* start.S looks at these: how many bytes come after these two numbers, and their CRC-32 */
    u32 mode;                                                  /* 0 look, 1 put the piece back if it is not the original, 2 rehearsal: write it even if it is */
    u32 from;                                                  /* first sector of the 64 KB, counted from the start of the memory */
    u32 which;                                                 /* the piece that is put back, from 0 to 15 */
    u32 crc_table;                                             /* sector 0: the table of partitions */
    u32 disk_sector;                                           /* where the /usr disk begins */
    u32 crc_key;                                               /* its first KB: ciphered zeros, so the key and the place decide it */
    u32 crc_disk;                                              /* its second: the head of the disk, which changes with each firmware version */
    u32 crc[PIECES];                                           /* each piece, original */
    u32 zero;
};
#endif
_Static_assert(sizeof(struct plan) == PLAN_BYTES, "PLAN_BYTES");
extern const struct plan g_plan;
extern const u8 __fin[];                                       /* behind the program: the 4 KB that are put back */

#define R32(a) (*(volatile u32 *)(u64)(a))
#define R16(a) (*(volatile u16 *)(u64)(a))
#define R8(a)  (*(volatile u8 *)(u64)(a))
static inline void now(void) { __asm__ volatile("dsb sy" ::: "memory"); }

/* ---- clock: 4 MHz ---- */
#define CLOCK 0xF1042000u
static void us(u32 n) { for (u32 t = R32(CLOCK + 0xC); R32(CLOCK + 0xC) - t < n * 4u;) {} }
static void ms(u32 n) { while (n--) us(1000); }
static void start_clock(void) { R32(CLOCK) = 0x0030; R32(CLOCK + 4) = 0x10; R32(CLOCK) = 0x1030; now(); }

/* ---- light ---- */
#define LIGHT       0xF102F000u
#define LIGHT_READY 0xFFFF0784u                                /* a routine of the chip itself: gets the pin ready and leaves it off */
static void light(int on) { R32(LIGHT + (on ? 0x48 : 0x44)) = 1; now(); }

static u32 crc32(const u8 *p, u32 n) {
    static const u32 T[16] = { 0x00000000, 0x1db71064, 0x3b6e20c8, 0x26d930ac, 0x76dc4190, 0x6b6b51f4, 0x4db26158, 0x5005713c,
                               0xedb88320, 0xf00f9344, 0xd6d6a3e8, 0xcb61b38c, 0x9b64c2b0, 0x86d3d2d4, 0xa00ae278, 0xbdbdf21c };
    u32 c = ~0u;
    while (n--) { c ^= *p++; c = c >> 4 ^ T[c & 15]; c = c >> 4 ^ T[c & 15]; }
    return ~c;
}

/* ---- the memory (eMMC) through its SDHCI controller ---- */
#define H 0xF10D6000u
enum { SIZE = 0x04, COUNT = 0x06, ARG = 0x08, MODE = 0x0C, COMMAND = 0x0E, RESP = 0x10, DATA = 0x20, STATE = 0x24, HOST = 0x28, CLK = 0x2C, RESET = 0x2F,
       EVENT = 0x30, ERROR = 0x32, SEE_EVENT = 0x34, SEE_ERROR = 0x36, TELL = 0x38, TELL_E = 0x3A, CAPABLE = 0x40 };
enum { NONE = 0x00, LONG = 0x01 | 0x08, SHORT = 0x02 | 0x08 | 0x10, SHORT_BARE = 0x02, BUSY = 0x03 | 0x08 | 0x10, WITH_DATA = 0x20 };
enum { DONE = 1, ALL = 2, CAN_WRITE = 0x10, CAN_READ = 0x20, BAD = 0x8000 };
enum { E_BUSY = 1, E_NO_ANSWER, E_ERROR, E_DATA, E_END, E_CARD, E_KIND, E_NOT_READY };

static u32 g_detail;                                           /* the last thing the controller or the memory said, for the report */
static u8  g_t[4096] __attribute__((aligned(16)));

static int wait_free(u32 which) {
    for (u32 i = 0; i < 50000; i++) { if (!(R32(H + STATE) & which)) return 0; us(10); }
    return E_BUSY;
}
static void clean(void) {
    R8(H + RESET) = 6; now();                                  /* only the command and the data lines */
    for (u32 i = 0; i < 10000 && R8(H + RESET) & 6; i++) us(10);
    R16(H + EVENT) = 0x7fff; R16(H + ERROR) = 0xffff; now();
}
static int wait_for(u16 what, u32 ten_us, int e) {
    for (u32 i = 0; i < ten_us; i++) {
        u16 p = R16(H + EVENT);
        if (p & BAD) { g_detail = R16(H + ERROR); clean(); return E_ERROR; }
        if (p & what) { R16(H + EVENT) = what; now(); return 0; }
        us(10);
    }
    g_detail = R32(H + STATE);
    clean();
    return e;
}
static int command(u32 n, u32 arg, u32 how) {
    if (wait_free(how & WITH_DATA || (how & 3) == 3 ? 3 : 1)) { clean(); if (wait_free(1)) return E_BUSY; }
    R16(H + EVENT) = 0x7fff; R16(H + ERROR) = 0xffff;
    R32(H + ARG) = arg; now();
    R16(H + COMMAND) = (u16)(n << 8 | how); now();
    int e = wait_for(DONE, 50000, E_NO_ANSWER);
    if (!e && (how & 3) == 3) e = wait_for(ALL, 100000, E_END);
    return e;
}
static int ready(void) {                                       /* that the memory has finished writing, and what it says of the last thing */
    for (u32 i = 0; i < 20000; i++) {
        int e = command(13, 1u << 16, SHORT);
        if (e) return e;
        u32 r = R32(H + RESP);
        if (r & 0xFDF98080u) { g_detail = r; return E_CARD; }
        if (r & 0x100 && (r >> 9 & 15) == 4) return 0;
        us(100);
    }
    return E_NOT_READY;
}
static int wake(u32 *step) {
    int e;
    clean();
    R16(H + TELL) = 0; R16(H + TELL_E) = 0;
    R16(H + SEE_EVENT) = DONE | ALL | CAN_WRITE | CAN_READ; R16(H + SEE_ERROR) = 0x01ff;
    R8(H + HOST) &= (u8)~0x26;                                 /* one wire, normal speed */
    u32 mhz = R32(H + CAPABLE) >> 8 & 0xff, div = ((mhz ? mhz : 200) * 1000 + 799) / 800;
    if (div > 1023) div = 1023;
    u16 c = (u16)((div & 0xff) << 8 | (div >> 8 & 3) << 6);
    R16(H + CLK) = 0; now();
    R16(H + CLK) = c | 1; now();
    *step = 1;
    for (u32 i = 0; !(R16(H + CLK) & 2); i++) { if (i > 20000) return E_BUSY; us(10); }
    R16(H + CLK) = c | 5; now();
    ms(2);
    *step = 2; if ((e = command(0, 0, NONE))) return e;
    ms(2);
    *step = 3;
    for (u32 i = 0;; i++) {
        if ((e = command(1, 0x40FF8080u, SHORT_BARE))) return e;
        u32 r = R32(H + RESP);
        g_detail = r;
        if (r >> 31) { if (!(r & 0x40000000u)) return E_KIND; break; }   /* it counts by sectors, not by bytes */
        if (i > 300) return E_NOT_READY;
        ms(5);
    }
    *step = 4; if ((e = command(2, 0, LONG))) return e;
    *step = 5; if ((e = command(3, 1u << 16, SHORT))) return e;
    *step = 6; if ((e = command(7, 1u << 16, BUSY))) return e;
    *step = 7; return ready();
}
static int read_once(u32 sector, u32 *a, u32 n) {
    int e = wait_free(3);
    if (e) return e;
    R16(H + SIZE) = 512; R16(H + COUNT) = (u16)n;
    R16(H + MODE) = n > 1 ? 0x36 : 0x12; now();                /* read, count; and if there are several, stop by itself */
    if ((e = command(n > 1 ? 18 : 17, sector, SHORT | WITH_DATA))) return e;
    for (u32 b = 0; b < n; b++) {
        if ((e = wait_for(CAN_READ, 50000, E_DATA))) return e;
        for (u32 i = 0; i < 128; i++) *a++ = R32(H + DATA);
    }
    if ((e = wait_for(ALL, 50000, E_END))) return e;
    return ready();
}
static int read(u32 sector, void *a, u32 n) {                  /* three attempts, waking the memory again between them */
    int e = 0;
    u32 step, d;
    for (int i = 0; i < 3; i++) {
        if (!(e = read_once(sector, a, n))) return 0;
        d = g_detail;
        ms(100);
        (void)wake(&step);
        g_detail = d;
    }
    return e;
}
#ifdef WRITES
static int write(u32 sector, const u32 *from, u32 n) {
    int e = wait_free(3);
    if (e) return e;
    R16(H + SIZE) = 512; R16(H + COUNT) = (u16)n;
    R16(H + MODE) = 0x26; now();
    if ((e = command(25, sector, SHORT | WITH_DATA))) return e;
    for (u32 b = 0; b < n; b++) {
        if ((e = wait_for(CAN_WRITE, 100000, E_DATA))) return e;
        for (u32 i = 0; i < 128; i++) R32(H + DATA) = *from++;
        now();
    }
    if ((e = wait_for(ALL, 200000, E_END))) return e;
    return ready();
}
#endif

/* ---- the answer ---- */
enum { GOOD = 1, DIFFERENT, PUT_BACK, PUT_BACK_MORE_LEFT, NOT_THIS_ONE, NO_MEMORY, DID_NOT_STAY, BAD_PROGRAM };
static void flash(u32 on, u32 off) { light(1); ms(on); light(0); ms(off); }
static void digit(u32 n) { while (n--) flash(250, 350); ms(1200); }
#define HALF_BIT 70                                            /* ms: a phone's video at 30 frames can follow it */
static void bit(int b) { light(b); ms(HALF_BIT); light(!b); ms(HALF_BIT); }
/* For ever: a long flash, two digits to be counted by eye, and the same with every detail for whoever films it (light.py). */
__attribute__((noreturn)) static void answer(u32 what, u32 count, u32 mask) {
    u8 m[9] = { (u8)(0xA0 | (g_plan.mode & 15)), (u8)(what << 4 | (count > 15 ? 15 : count)), (u8)mask, (u8)(mask >> 8),
                (u8)g_detail, (u8)(g_detail >> 8), (u8)(g_detail >> 16), (u8)(g_detail >> 24), 0 };
    m[8] = (u8)crc32(m, 8);
    for (;;) {
        light(0); ms(2500);
        flash(1500, 1500);
        digit(what);
        digit(count > 9 ? 9 : count);
        for (int i = 0; i < 6; i++) bit(1);
        bit(0);
        for (int i = 0; i < 9; i++) for (int k = 7; k >= 0; k--) bit(m[i] >> k & 1);
        light(0);
    }
}

#ifdef MARK
static int look_over(u32 *done, u32 *strange) {
    *done = *strange = 0;
    for (u32 k = 0; k < g_plan.count; k++) {
        int e = read(g_plan.s[k].where, g_t, 1);
        if (e) return e;
        u32 c = crc32(g_t, 512);
        if (c == g_plan.s[k].after) *done |= 1u << k;
        else if (c != g_plan.s[k].before) { *strange |= 1u << k; g_detail = c; }
    }
    return 0;
}
#else
static int piece(u32 k, int *is) {
    int e = read(g_plan.from + 8 * k, g_t, 8);
    if (!e) *is = crc32(g_t, 4096) == g_plan.crc[k];
    return e;
}
static int look_over(u32 *mask) {                              /* which pieces are not the original ones */
    *mask = 0;
    for (u32 k = 0; k < PIECES; k++) {
        int is = 0, e = piece(k, &is);
        if (e) return e;
        if (!is) *mask |= 1u << k;
    }
    return 0;
}
#endif
static u32 count_of(u32 m) { u32 n = 0; for (; m; m &= m - 1) n++; return n; }

void rescue(void) {
    ((void (*)(void))(u64)LIGHT_READY)();
    start_clock();
    flash(120, 200);                                           /* a short flash: the program arrived and runs */
#ifdef MARK
    const u32 n = g_plan.count;
#ifdef WRITES
    if (g_plan.mode < 5 || g_plan.mode > 7 || !n || n > SECTORS) answer(BAD_PROGRAM, 1, 0);
    for (u32 k = 0; k < n; k++) if (crc32(__fin + 512 * k, 512) != g_plan.s[k].after) answer(BAD_PROGRAM, 1, 0);
#else
    if (g_plan.mode != 4 || !n || n > SECTORS) answer(BAD_PROGRAM, 1, 0);
#endif
#elif defined(WRITES)
    if (g_plan.mode < 1 || g_plan.mode > 2 || g_plan.which >= PIECES || crc32(__fin, 4096) != g_plan.crc[g_plan.which]) answer(BAD_PROGRAM, 1, 0);
#else
    if (g_plan.mode) answer(BAD_PROGRAM, 1, 0);
#endif
    u32 step = 0, m = 0;
    int e = 1;
    for (int i = 0; i < 3 && e; i++) { e = wake(&step); if (e) ms(200); }
    if (e) answer(NO_MEMORY, step, (u32)e);
    if ((e = read(0, g_t, 1))) answer(NO_MEMORY, 8, (u32)e);
    g_detail = crc32(g_t, 512);
    if (g_detail != g_plan.crc_table) answer(NOT_THIS_ONE, 1, 0);
#ifdef MARK
    u32 strange = 0;
    g_detail = 0;
    if ((e = look_over(&m, &strange))) answer(NO_MEMORY, 9, (u32)e);
    const u32 all = (1u << n) - 1;
    if (strange && (g_plan.mode != 7 || strange == all)) answer(NOT_THIS_ONE, 4, strange);
#ifdef WRITES
    const u32 lacking = all & ~m;
    if (!lacking) answer(GOOD, 1, m);
    for (u32 k = 0, i = 0; i < 3;) {                           /* each one is read again before the next: the last never goes without the others */
        while (m & 1u << k) k++;
        e = write(g_plan.s[k].where, (const u32 *)(const void *)(__fin + 512 * k), 1);
        u32 d = g_detail;
        if (e) { ms(200); (void)wake(&step); }
        int f = look_over(&m, &strange);
        if (!f && m == all) answer(PUT_BACK, count_of(lacking), m);
        if (e) g_detail = d; else e = f;
        if (f || !(m & 1u << k)) i++; else i = 0;
    }
    answer(DID_NOT_STAY, e ? (u32)e : 9, m);
#else
    answer(m ? DIFFERENT : GOOD, m ? count_of(m) : 1, m);
#endif
#else
    if ((e = read(g_plan.disk_sector, g_t, 4))) answer(NO_MEMORY, 8, (u32)e);
    g_detail = crc32(g_t, 1024);
    if (g_detail != g_plan.crc_key) answer(NOT_THIS_ONE, 2, 0);
    u32 disk = crc32(g_t + 1024, 1024);
    g_detail = 0;
    if ((e = look_over(&m))) answer(NO_MEMORY, 9, (u32)e);
    if (disk != g_plan.crc_disk && count_of(m) > PIECES / 2) { g_detail = disk; answer(NOT_THIS_ONE, 3, m); }
#ifdef WRITES
    u32 me = 1u << g_plan.which;
    if (!(m & me) && g_plan.mode == 1) answer(m ? DIFFERENT : GOOD, count_of(m) + !m, m);
    if (m && g_plan.mode == 2) answer(DIFFERENT, count_of(m), m);       /* the rehearsal is only for a healthy camera */
    for (int i = 0; i < 3; i++) {
        if (!(e = write(g_plan.from + 8 * g_plan.which, (const u32 *)(const void *)__fin, 8))) e = look_over(&m);
        if (!e && !(m & me)) answer(m ? PUT_BACK_MORE_LEFT : PUT_BACK, m ? count_of(m) : 1, m);
        if (e) { u32 d = g_detail; ms(200); if (wake(&step)) g_detail = d; }
    }
    answer(DID_NOT_STAY, e ? (u32)e : 9, m);
#else
    answer(m ? DIFFERENT : GOOD, m ? count_of(m) : 1, m);
#endif
#endif
}
