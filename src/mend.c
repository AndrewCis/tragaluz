/* SPDX-License-Identifier: GPL-3.0-or-later
 * mend.c - over USB, with the camera still running: is what is around the start script as it was when the rescue copy was read
 * (permanent.py copy)? With OG_MEND it also writes back the pieces that are not.
 *
 * For the case the installer stops at: a write on the script's block that left what shares its place in the flash changed or
 * unreadable. The camera goes on working from its memory until the battery is taken out, and until then the flash can be mended.
 *
 * The copy is of one camera, so what is built here is empty: tools/rescue_copy.py fills in g_plan, on the PC, and an empty one does nothing.
 * It works on 16 pieces of 4 KB and can write the eight in the middle. It writes nothing unless /usr is read-only and the disk is the one
 * of the copy: the same head, or at least half of the pieces as they were. */
#include "helper.h"
#define NR_pread64    67
#define NR_pwrite64   68
#define O_DIRECT      0x10000                 /* arm64: from the flash and to it, not through the kernel's memory */
#define O_RDWR        2
#define O_SYNC        0x101000
#define DISK          "/dev/nflasha15"        /* what is mounted on /usr, as the camera deciphers it */
#define PIECES        16
#define PIECE         4096
#define FIRST         4                       /* the first of the pieces that can be written */
#define CARRIED       8

struct plan {
    char     mark[8];                         /* "OGREPONE" */
    uint32_t full;                            /* 1 once it is filled in */
    uint32_t place;                           /* where the pieces begin, in pieces from the start of the partition */
    uint8_t  head[32];                        /* SHA-256 of the first 2 KB of the partition */
    uint8_t  sha[PIECES][32];
#ifdef OG_MEND
    uint8_t  data[CARRIED][PIECE];
#endif
};
__attribute__((used, aligned(16))) static volatile struct plan g_plan = { .mark = { 'O', 'G', 'R', 'E', 'P', 'O', 'N', 'E' } };

static uint8_t g_io[PIECE] __attribute__((aligned(4096)));
static int open_disk(int flags) { return (int)sc6(NR_openat, AT_FDCWD, (int64_t)DISK, flags | O_DIRECT, 0, 0, 0); }
/* A piece, from the flash. A read that fails is tried three times: it says nothing about what is written there. */
static int get(int fd, int64_t at) {
    for (int t = 0; t < 3; t++) {
        if (t) usleep(100000u);
        if (sc6(NR_pread64, fd, (int64_t)g_io, PIECE, at, 0, 0) == PIECE) return 1;
    }
    return 0;
}
static int is(const uint8_t *p, uint64_t n, const volatile uint8_t *want) {
    uint8_t got[32], w[32];
    for (int i = 0; i < 32; i++) w[i] = want[i];
    sha256(p, n, got);
    return same(got, w, 32);
}
static uint32_t g_bad, g_deaf;                /* the pieces that are not the copy's, and of those the ones that cannot be read */
static int count(uint32_t m) { int n = 0; for (; m; m &= m - 1) n++; return n; }
static void look(int fd) {
    g_bad = g_deaf = 0;
    for (int k = 0; k < PIECES; k++) {
        if (!get(fd, ((int64_t)g_plan.place + k) * PIECE)) g_deaf |= 1u << k;
        else if (is(g_io, PIECE, g_plan.sha[k])) continue;
        g_bad |= 1u << k;
    }
}
static void say(const char *label, uint32_t m) {
    out_s(label);
    if (!m) out_s(" none");
    for (int k = 0; k < PIECES; k++) if (m >> k & 1) { out_s(" "); out_dec(k); }
    out_s("\n");
}
/* 1 if /usr is read-only, as the camera has it */
static int usr_is_closed(void) {
    static uint8_t b[16384];
    static const char want[] = " /usr ext2 ro";
    const int64_t n = read_all("/proc/mounts", b, sizeof(b));
    for (int64_t i = 0; i + (int64_t)sizeof(want) - 1 <= n; i++) if (same(b + i, (const uint8_t *)want, sizeof(want) - 1)) return 1;
    return 0;
}
#ifdef OG_MEND
/* One piece to its place, and read back. Twice at most. 1 only if the flash confirms it and gives it back as it was written. */
static int put(int fd, int k) {
    const int64_t at = ((int64_t)g_plan.place + k) * PIECE;
    for (int t = 0; t < 2; t++) {
        for (int i = 0; i < PIECE; i++) g_io[i] = g_plan.data[k - FIRST][i];
        const int64_t w = sc6(NR_pwrite64, fd, (int64_t)g_io, PIECE, at, 0, 0);
        const int sure = fsync(fd) == 0;
        if (get(fd, at) && is(g_io, PIECE, g_plan.sha[k]) && w == PIECE && sure) return 1;
        out_num("note: that piece did not read back as written, rc=", w);
        usleep(200000u);
    }
    return 0;
}
static void mend(int fd) {
    for (int k = FIRST; k < FIRST + CARRIED; k++) {        /* what it carries is what the copy says, or nothing is written */
        for (int i = 0; i < PIECE; i++) g_io[i] = g_plan.data[k - FIRST][i];
        if (!is(g_io, PIECE, g_plan.sha[k])) { out_s("!! ABORT: what this helper carries is damaged, nothing written\n"); return; }
    }
    const uint32_t mine = ((1u << CARRIED) - 1) << FIRST;
    for (int k = 0; k < PIECES; k++) {
        if (!(g_bad & mine & 1u << k)) continue;
        if (g_fd < 0) return;                              /* nobody would read what comes now */
        const uint32_t before = g_bad;
        out_num("writing piece ", k);
        const int ok = put(fd, k);
        look(fd);
        if (g_bad & ~before) { say("!! DANGER: writing it changed others, so nothing more is written:", g_bad & ~before); return; }
        if (!ok) return;
    }
}
#endif
static void body(void) {
    if (g_plan.full != 1) { out_s("!! ABORT: this copy was not filled in, nothing done\n"); return; }
    if (!usr_is_closed()) { out_s("!! ABORT: /usr is not read-only, nothing done\n"); return; }
#ifdef OG_MEND
    int fd = open_disk(O_RDWR | O_SYNC);
#else
    int fd = open_disk(O_RDONLY);
#endif
    if (fd < 0) { out_num("!! ABORT: the partition cannot be opened: ", fd); return; }
    look(fd);
    const int head = get(fd, 0) && is(g_io, 2048, g_plan.head);
    out_num("the head of the disk is the copy's: ", head);
    say("pieces that are not the copy's:", g_bad);
    say("pieces that cannot be read:", g_deaf);
    if (!head && count(g_bad) > PIECES / 2) out_s("!! ABORT: this is not the disk of the copy, or it has another version. Nothing written\n");
    else {
#ifdef OG_MEND
        if (g_bad) {
            mend(fd);
            say("after writing, pieces that are not the copy's:", g_bad);
        }
#endif
        sys_sync();
        const int drop = open("/proc/sys/vm/drop_caches", O_WRONLY);       /* and what the kernel kept of them goes */
        if (drop >= 0) { (void)!write(drop, "3\n", 2); close(drop); }
        out_num("the 16 pieces are as in the copy: ", !g_bad);
#ifdef OG_MEND
        if (!g_bad) out_s("OUTCOME: MEND_DONE\n");
        else out_s("!! DANGER: it is not mended. Do NOT switch the camera off\n");
#else
        out_s("OUTCOME: MEND_LOOK_DONE\n");
#endif
    }
    close(fd);
}
#ifdef OG_MEND
RUN_HELPER("67", "mend what is around the script", body)
#else
RUN_HELPER("68", "compare what is around the script with the copy, reads only", body)
#endif
