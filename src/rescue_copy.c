/* SPDX-License-Identifier: GPL-3.0-or-later
 * rescue_copy.c - reads only: the copy with which a camera can be mended, taken while it is well (RECOVERY.md). It brings the start of the
 * first boot partition, where the key of this camera for the start over the cable is, the table of partitions, and the head and 64 KB of
 * the disk of /usr around the start-up script, both as they are on the memory (ciphered) and as the system sees them. The ciphered ones are
 * read twice, through the partition and through the whole memory, so that the PC can tell that the place is right (tools/rescue_copy.py).
 *
 * What comes back is Sony's and of one camera: it stays in reports/, and it is not to be shared.
 * The names of the pieces are in Spanish because these are the very bytes that ran on a real camera on 25 December 2026. */
#include "helper.h"

#define NR_pread64       67
#define NR_newfstatat    79
#define NOFOLLOW         0x100
#define CHUNK            65536u
#pragma clang diagnostic ignored "-Wunused-function"

static uint8_t g_buf[CHUNK + 256] __attribute__((aligned(16)));
static uint8_t g_small[16384] __attribute__((aligned(16)));
static int     g_files;

typedef struct { int64_t size, ino, mode, mtime, blocks; } info_t;

static int look_at(const char *p, info_t *o) {
    uint64_t st[16];                                                    /* arm64: ino at 8, mode at 16, size at 48, blocks at 64, mtime at 88 */
    if (sc6(NR_newfstatat, AT_FDCWD, (int64_t)p, (int64_t)st, NOFOLLOW, 0, 0) != 0) return 0;
    o->ino = (int64_t)st[1]; o->mode = (int64_t)(st[2] & 0xffffffffu); o->size = (int64_t)st[6]; o->blocks = (int64_t)st[8]; o->mtime = (int64_t)st[11];
    return 1;
}
/* /proc files say they are empty: read first, then say how many bytes came */
static void proc_file(const char *path) {
    out_s("file "); out_s(path);
    int64_t n = read_all(path, g_buf, CHUNK);
    if (n < 0) { out_num(n == -1 ? " not there " : " left out ", n); return; }
    out_num(" bytes=", n);
    out_s("== raw f"); out_dec(++g_files); out_num(" ", n);
    out_raw((const char *)g_buf, (uint64_t)n);
    out_s("\n== end raw\n");
}
static uint32_t le32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static void piece(int fd, const char *what, int64_t at, int64_t n) {
    out_s("piece "); out_s(what); out_num(" at ", at);
    int64_t got = sc6(NR_pread64, fd, (int64_t)g_buf, n, at, 0, 0);
    if (got != n) { out_num("!! not read: ", got); return; }
    out_s("== raw f"); out_dec(++g_files); out_num(" ", n);
    out_raw((const char *)g_buf, (uint64_t)n);
    out_s("\n== end raw\n");
}
#define KIT_BYTES   65536
#define KIT_PIECE   4096
static int64_t at_most(int fd, int64_t at, int64_t n) { return sc6(NR_pread64, fd, (int64_t)g_small, n, at, 0, 0); }
/* Where the 64 KB begin: the 4 KB with the second block of the script are the ninth of the sixteen. */
static int64_t kit_place(int clear) {
    info_t i;
    if (at_most(clear, 0, 4096) != 4096 || !look_at("/usr/bin/startBTCore.sh", &i) || i.ino < 1) return -1;
    const uint8_t *sb = g_small + 1024;
    int64_t per = le32(sb + 40), isz = sb[88] | sb[89] << 8;
    if (sb[56] != 0x53 || sb[57] != 0xef || le32(sb + 24) != 0 || per <= 0 || isz < 128 || isz > 1024) return -1;
    int64_t group = (i.ino - 1) / per;
    if (group * 32 + 32 > 2048) return -1;
    int64_t entry = (int64_t)le32(g_small + 2048 + group * 32 + 8) * 1024 + ((i.ino - 1) % per) * isz;
    if (at_most(clear, entry, 128) != 128) return -1;
    int64_t one = le32(g_small + 40), two = le32(g_small + 44);
    if (!one || two != one + 1) return -1;
    return two * 1024 / KIT_PIECE * KIT_PIECE - 8 * KIT_PIECE;
}
static void body(void) {
    proc_file("/proc/partitions");
    proc_file("/sys/class/block/pnflasha15/start");
    proc_file("/sys/class/block/pnflasha15/size");
    int boot = open("/dev/nflashaB0", O_RDONLY), all = open("/dev/pnflasha", O_RDONLY), raw = open("/dev/pnflasha15", O_RDONLY), clear = open("/dev/cnflasha15", O_RDONLY);
    out_num("opened: ", (boot >= 0) + (all >= 0) * 2 + (raw >= 0) * 4 + (clear >= 0) * 8);
    if (boot < 0 || all < 0 || raw < 0 || clear < 0) { out_s("!! a disk could not be opened\n"); return; }
    int64_t size = read_all("/sys/class/block/pnflasha15/start", g_small, 32), start = 0;
    for (int64_t k = 0; k < size && g_small[k] >= '0' && g_small[k] <= '9'; k++) start = start * 10 + g_small[k] - '0';
    int64_t place = kit_place(clear);
    out_num("the partition begins at sector ", start);
    out_num("the 64 KB begin at ", place);
    piece(boot, "arranque", 0, 65536);
    piece(all, "tabla", 0, 4096);
    piece(raw, "cabeza_cruda", 0, 4096);
    piece(clear, "cabeza", 0, 4096);
    if (start > 0) piece(all, "cabeza_desde_todo", start * 512, 4096);
    if (place > 0 && start > 0) {
        piece(raw, "zona_cruda", place, KIT_BYTES);
        piece(clear, "zona", place, KIT_BYTES);
        piece(all, "zona_desde_todo", start * 512 + place, KIT_BYTES);
        out_s("OUTCOME: KIT_DONE\n");
    } else out_s("!! the script's place was not found\n");
    close(boot); close(all); close(raw); close(clear);
}
RUN_HELPER("70", "rescue copy, reads only", body)
