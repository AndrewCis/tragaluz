/* SPDX-License-Identifier: GPL-3.0-or-later
 * installer.c - put the resident program on the camera, or take it off. MODE says which file this is:
 *   0 install      1 uninstall
 *   2 look         reads only: everything the others check before they write, and a copy of what is around the script
 *   3 trial 1      writes a small file on /setting and takes it away
 *   4 trial 2      writes on the script's block the very bytes it has
 *   5 trial 3      the start line alone, without the program: with nothing on /setting it starts nothing. Uninstall takes it off
 * From OpenGate Studio's persistent/common/installer.c; the order of the steps, what happens when one fails and the way the
 * script is written were reworked.
 *
 * Two things change on the flash: the new file /setting/opengated, and one line inside /usr/bin/startBTCore.sh,
 * the script that starts Bluetooth. That line runs the program only if the file is there and whole (its MD5).
 *
 * /usr is never made writable. The script takes two blocks of 1 KB of its partition, and all of the change is in one of them, which
 * nothing else shares: that block is found on the disk itself, compared with what the file says, and written there directly, alone.
 * Which one, OG_BT_BLOCK says. In t300 it is the first: on this camera's disk the second shares its 4 KB with the beginning of im.elf, the
 * main program, and the first with the end of /usr/bin/checkServerCert, which is data for programmers and is never loaded.
 * Neither the head of the file system, nor its tables, nor the script's entry are written.
 *
 * A failed install attempts to restore the original bytes. Only a matching final
 * read through both file paths may confirm the requested result. */
#include "og_bt_inplace.h"
#include "helper.h"
#define INSTALL    0
#define UNINSTALL  1
#define LOOK       2
#define TRIAL_FILE 3
#define TRIAL_SAME 4
#define TRIAL_LINE 5
#if MODE == UNINSTALL
#include "og_bt_stock.h"
#elif MODE == INSTALL
/* The program with everything in it (t300) does not fit in one upload together with its installer. So this one carries only its length and its
 * SHA-256, and takes the program from the camera's RAM, where the RAM test left it: what is installed is the very file that was tried. */
#include "og_payload_id.h"
#define PROGRAM_IN_RAM "/tmp_wbshd/opengated"
static uint8_t g_program[OG_DAEMON_LEN];
#define OG_DAEMON g_program
static int program_ready(void) {
    uint8_t got[32];
    if (read_all(PROGRAM_IN_RAM, g_program, OG_DAEMON_LEN) != (int64_t)OG_DAEMON_LEN) return 0;
    sha256(g_program, OG_DAEMON_LEN, got);
    return same(got, OG_DAEMON_SHA256, 32);
}
#endif

#define DAEMON        "/setting/opengated"
#define DAEMON_TMP    "/setting/opengated.tmp"
#define DAEMON_TMP_SHORT "/setting/OPENGA~1.TMP"  /* what is left of that name if the power went while it was being written */
#define SELFCHECK     "/tmp_wbshd/opengated_selfcheck.txt"
#define BT_PATH       "/usr/bin/startBTCore.sh"
#define BT_BACKUP     "/setting/startBTCore.sh.stock"
#define LINE_WRITTEN  "/tmp_wbshd/og_line_written"   /* in RAM, and so is the next: they go with the battery */
#define BESIDE_SEEN   "/tmp_wbshd/og_beside"
#define BT_DISK       "/dev/nflasha15"        /* what is mounted on /usr; a name for the partition as the camera deciphers it */
#define BT_BLOCK      1024
#define HEAD          1024u                   /* what of the script is in its first block */
#ifndef OG_BT_BLOCK
#define OG_BT_BLOCK   1                       /* the versions before t300: the line goes in the second */
#endif
#if OG_BT_BLOCK
#define OTHER_SAME(s) same(s, OG_BT_INPLACE, HEAD)
#define OTHER_BLOCK   "first"
#define ITS_BLOCK     "block"
#else
#define OTHER_SAME(s) same((s) + HEAD, OG_BT_INPLACE + HEAD, OG_BT_STOCK_SIZE - HEAD)
#define OTHER_BLOCK   "second"
#define ITS_BLOCK     "first block"          /* said in the report: a trial of the other one does not count for this one */
#endif
#define O_DIRECT      0x10000                 /* arm64: from the flash and to it, not through the kernel's memory */
#define O_RDWR        2
#define O_SYNC        0x101000

#define NR_ioctl      29
#define NR_pread64    67
#define NR_pwrite64   68
#define NR_fstat      80

#pragma clang diagnostic ignored "-Wunused-function"          /* the same steps, in the same words, for all six; each uses those it needs */

#ifndef OG_BUF
#define OG_BUF 75000                         /* it has to hold a whole program, with room to see that it does not go on */
#endif
#ifdef OG_DAEMON_LEN
_Static_assert(OG_DAEMON_LEN < OG_BUF, "OG_BUF");
#endif
static uint8_t g_buf[OG_BUF];

/* 1 yes, 0 no, -1 not known */
static int usr_is_writable(void) {
    int64_t n = read_all("/proc/mounts", g_buf, sizeof(g_buf));
    if (n <= 0) return -1;
    if (contains(g_buf, (uint64_t)n, " /usr ext2 rw")) return 1;
    return contains(g_buf, (uint64_t)n, " /usr ext2 ro") ? 0 : -1;
}
/* Make the next read come from the flash and not from memory. Without it no check below means anything. */
static int forget_cache(void) {
    sys_sync();
    int fd = open("/proc/sys/vm/drop_caches", O_WRONLY);
    if (fd < 0) return 0;
    int64_t w = write(fd, "3\n", 2);
    close(fd);
    return w == 2;
}
/* The above leaves out pages just read, still waiting in a list of each processor; and the script's are written straight to the partition,
 * under them. Asked for one file, the kernel empties those lists too and tries again (mm/fadvise.c), but only if it is told where to end:
 * "to the end of the file", 0, makes its count come out as nothing left to do. And then it is looked at: is it still in memory? */
static void forget_file(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return;
    const int64_t at = sc6(222 /* mmap */, 0, 4096, 1 /* PROT_READ */, 1 /* MAP_SHARED */, fd, 0);
    uint8_t in = 1;
    for (int t = 0; t < 20 && (in & 1); t++) {
        if (t) usleep(5000u);
        (void)sc6(223 /* fadvise64 */, fd, 0, 1 << 20, 4 /* DONTNEED */, 0, 0);
        if (at < 0 || sc6(232 /* mincore */, at, 4096, (int64_t)&in, 0, 0, 0) != 0) break;
    }
    if (at >= 0) (void)sc6(215 /* munmap */, at, 4096, 0, 0, 0, 0);
    close(fd);
}
/* A whole file into g_buf, from the flash. A read that fails says nothing about the file, so it is tried once more. */
static int64_t read_flash(const char *path) {
    int64_t n = -1;
    for (int t = 0; t < 2 && n < 0; t++) {
        if (!forget_cache()) { n = -4; continue; }
        forget_file(path);
        n = read_all(path, g_buf, sizeof(g_buf));
    }
    return n;
}
/* Check the SAME sample. A normal read alone can see an earlier boot image.
 * 4096 bytes covers the complete script, including the byte after its end. */
static int script_matches_disk(const uint8_t *sample) {
    uint8_t *at = (uint8_t *)(((uintptr_t)g_buf + 8192u + 4095u) & ~(uintptr_t)4095u);
    int64_t fd = sc6(NR_openat, AT_FDCWD, (int64_t)BT_PATH, 0x10000 /* O_DIRECT on arm64 */, 0, 0, 0);
    if (fd < 0) return 0;
    int64_t got = sc6(63 /* read */, fd, (int64_t)at, 4096, 0, 0, 0);
    return close((int)fd) == 0 && got == (int64_t)OG_BT_STOCK_SIZE && same(sample, at, OG_BT_STOCK_SIZE);
}
static int on_flash(const char *path, uint64_t len, const uint8_t want[32]) {
    uint8_t got[32];
    if (read_flash(path) != (int64_t)len) return 0;
    sha256(g_buf, len, got);
    return same(got, want, 32);
}
static int bt_is(const uint8_t want[32]) { return on_flash(BT_PATH, OG_BT_STOCK_SIZE, want); }
/* ---- the script's own blocks */
static int64_t g_at[2];                      /* where they are in the partition, in bytes. 0: not known, and then nothing is written */
static int64_t g_entry;                      /* and the block with the script's entry */
static uint8_t g_was[2][BT_BLOCK];           /* what they held when they were found */
static int     g_ours[2];                    /* this run has written there: from then on what it holds may be half a write, and it is ours to mend */
static uint8_t g_io[4096] __attribute__((aligned(4096)));

static uint32_t le32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static uint32_t le16(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8; }
static void copy(uint8_t *to, const uint8_t *from, uint64_t n) { for (uint64_t i = 0; i < n; i++) to[i] = from[i]; }
static int open_disk(int flags) { return (int)sc6(NR_openat, AT_FDCWD, (int64_t)BT_DISK, flags | O_DIRECT, 0, 0, 0); }
static int get_block(int fd, int64_t at) { return sc6(NR_pread64, fd, (int64_t)g_io, BT_BLOCK, at, 0, 0) == BT_BLOCK; }

/* The digest of 64 KB of the partition: what is around a block, before and after it is written. */
#define AROUND 65536
static int around(int fd, int64_t at, uint8_t sha[32]) {
    const int64_t from = at < AROUND / 2 ? 0 : (at - AROUND / 2) & ~4095LL;
    for (int64_t i = 0; i < AROUND; i += 4096) {
        const int64_t p = from + i;
        if ((g_at[0] < p || g_at[0] >= p + 4096) && (g_at[1] < p || g_at[1] >= p + 4096)) {
            if (sc6(NR_pread64, fd, (int64_t)g_io, 4096, p, 0, 0) != 4096) return 0;
            copy(g_buf + i, g_io, 4096);
            continue;
        }
        for (int j = 0; j < 4096; j += BT_BLOCK) {     /* the script's own blocks are looked at by themselves: they may be half written */
            const int own = p + j == g_at[0] || p + j == g_at[1];
            if (!own && !get_block(fd, p + j)) return 0;
            for (int x = 0; x < BT_BLOCK; x++) g_buf[i + j + x] = own ? 0 : g_io[x];
        }
    }
    sha256(g_buf, AROUND, sha);
    return 1;
}
static uint8_t g_seen[3][32];                /* around the script, around its entry, and the head of the partition */
static int neighbours(uint8_t sha[3][32]) {
    const int64_t at[3] = { g_at[1], g_entry, 0 };
    int fd = open_disk(O_RDONLY), ok = fd >= 0;
    for (int i = 0; i < 3 && ok; i++) ok = around(fd, at[i], sha[i]);
    if (fd >= 0) close(fd);
    return ok;
}
static int absent(const char *path) {
    int64_t fd = sc6(NR_openat, AT_FDCWD, (int64_t)path, O_RDONLY, 0, 0, 0);
    if (fd >= 0) close((int)fd);
    return fd == -2;                                   /* ENOENT, and no other error */
}
static int g_harm = 0;                       /* something else is not as it was */
/* Is everything beside the script as it was before the first write? What gives an error is as bad as what changed: next to the script is the
 * beginning of im.elf, the camera's main program, and without it the camera does not start. Until 23-Dec-2026 an error there was only a
 * note and the step passed for good (found by Gemini Neon). A moment's trouble is no alarm: it is looked at three times. */
static int unharmed(void) {
    uint8_t now[3][32];
    int seen = 0;
    if (g_harm) return 0;
    for (int t = 0; t < 3; t++) {
        if (t) usleep(200000u);
        seen = neighbours(now);
        if (seen && same(now[0], g_seen[0], 96)) return 1;
    }
    g_harm = 1;
    out_s(seen ? "!! DANGER: something else changed on /usr. Do NOT switch the camera off\n"
               : "!! DANGER: what is beside the script cannot be read. Do NOT switch the camera off\n");
    return 0;
}
/* The look before the first write, which the others are compared with. The first step after the battery leaves it in RAM, and the ones after
 * it compare with that one, not with a new look of their own: harm done by one step would be the starting point of the next, which would
 * find all well, write there again and say so (the second review by Neon, 23-Dec-2026). Without that note nothing is written. If it
 * cannot be read this first time there is nothing of ours to warn of: it only stops. */
static int first_look(void) {
    static uint8_t note[128];
    const int64_t n = read_all(BESIDE_SEEN, note, sizeof(note));
    if (n == 96) { copy(g_seen[0], note, 96); return unharmed(); }
    if (!absent(BESIDE_SEEN)) { out_s("!! ABORT: the note in memory of what is beside the script is not whole: it is not touched\n"); return 0; }
    int seen = neighbours(g_seen);
    for (int t = 0; t < 2 && !seen; t++) { usleep(200000u); seen = neighbours(g_seen); }
    if (!seen) { out_s("!! ABORT: what is beside the script cannot be read: it is not touched\n"); return 0; }
    if (write_new(BESIDE_SEEN, g_seen[0], 96, 0644) == 0 && read_all(BESIDE_SEEN, note, sizeof(note)) == 96 && same(note, g_seen[0], 96)) return 1;
    (void)sys_unlink(BESIDE_SEEN);
    out_s("!! ABORT: no room for a note in memory: the script is not touched\n");
    return 0;
}

/* Where the script is on the disk, by two ways that have to agree: the file system's own tables, read from the flash, and what the
 * kernel answers (FIBMAP). And it only counts if those blocks hold, byte for byte, what the file gives, which is `sample`.
 * Only the file system this camera has: blocks of 1 KB, entries of 256 bytes, closed clean. 0 if anything is not as expected. */
static int find_script(const uint8_t *sample) {
    uint64_t f[16], d[16];
    int ok = 0, file = open(BT_PATH, O_RDONLY), disk = open_disk(O_RDONLY);
    const char *why = "cannot be opened";
    g_at[0] = g_at[1] = 0;
    if (file < 0 || disk < 0) goto out;
    why = "is not what is mounted on /usr";
    if (sc6(NR_fstat, file, (int64_t)f, 0, 0, 0, 0) != 0 || sc6(NR_fstat, disk, (int64_t)d, 0, 0, 0, 0) != 0 || ((uint32_t)d[2] & 0170000u) != 0060000u ||
        ((uint32_t)f[2] & 0170000u) != 0100000u || f[0] != d[4] || f[6] != OG_BT_STOCK_SIZE) goto out;
    why = "is not of the kind expected";
    if (!get_block(disk, 1024)) goto out;
    const uint32_t blocks = le32(g_io + 4), per = le32(g_io + 40), state = le16(g_io + 58);
    if (le16(g_io + 56) != 0xef53u || le32(g_io + 24) != 0 || le32(g_io + 20) != 1 || le16(g_io + 88) != 256 || state != 1 || !per || f[1] < 1 || f[1] > le32(g_io)) goto out;
    const uint32_t group = (uint32_t)((f[1] - 1) / per), entry = (uint32_t)((f[1] - 1) % per);
    const int64_t desc = 2048 + (int64_t)group * 32;
    if (!get_block(disk, desc & ~1023LL)) goto out;
    const uint32_t table = le32(g_io + (desc & 1023) + 8);
    const int64_t at = (int64_t)table * BT_BLOCK + (int64_t)entry * 256;
    why = "has another entry for the script";
    if (!table || table >= blocks || !get_block(disk, at & ~1023LL)) goto out;
    const uint8_t *e = g_io + (at & 1023);
    if ((le16(e) & 0170000u) != 0100000u || le32(e + 4) != OG_BT_STOCK_SIZE || le16(e + 26) != 1 || le32(e + 28) != 4 || le32(e + 32) != 0) goto out;
    const uint32_t b[2] = { le32(e + 40), le32(e + 44) };
    for (int i = 2; i < 15; i++) if (le32(e + 40 + 4 * i)) goto out;
    if (b[0] == b[1]) goto out;
    why = "does not say the same as the kernel";
    for (int k = 0; k < 2; k++) {
        int32_t n = k;
        if (sc6(NR_ioctl, file, 1 /* FIBMAP */, (int64_t)&n, 0, 0, 0) != 0 || b[k] <= table || b[k] >= blocks || (uint32_t)n != b[k]) goto out;
    }
    why = "does not hold there what the file says";
    for (int k = 0; k < 2; k++) {
        if (!get_block(disk, (int64_t)b[k] * BT_BLOCK) || !same(g_io, sample + k * HEAD, k ? OG_BT_STOCK_SIZE - HEAD : HEAD)) goto out;
        copy(g_was[k], g_io, BT_BLOCK);
    }
    g_entry = at & ~1023LL;
    g_at[0] = (int64_t)b[0] * BT_BLOCK;
    g_at[1] = (int64_t)b[1] * BT_BLOCK;
    out_s("the script's blocks: "); out_dec(b[0]); out_s(" and "); out_dec(b[1]); out_s("\n");
    ok = 1;
out:
    if (!ok) { out_s("the partition of /usr "); out_s(why); out_s("\n"); }
    if (file >= 0) close(file);
    if (disk >= 0) close(disk);
    return ok;
}
/* One block of the script, written straight to its place and read back from it. The same open file looks, writes and looks again.
 * Nothing is written if the block does not hold what it held when it was found, or already holds what is wanted (unless `always`).
 * A block this run has already written to is written again whatever it holds: that is how the factory's comes back after half a write.
 *
 * Every write there is a risk for what shares its 4 KB, so there are as few as can be, and what is beside it is looked at after each one:
 * none after harm is seen, none again if the flash refused the first or has it but does not confirm it, a second one only if the block
 * came back spoiled and the rest is well, and never more than WRITES_MAX in a run. */
#define WRITES_MAX 4
static int g_writes = 0;
static int put_block(int k, const uint8_t *want, int always) {
    static uint8_t held[BT_BLOCK];                         /* what the block held before the write, to know if anything reached it */
    int fd = g_at[k] ? open_disk(O_RDWR | O_SYNC) : -1, ok = 0;
    if (fd < 0) { out_num("the partition cannot be opened to write: ", fd); return 0; }
    if (g_harm) { close(fd); return 0; }
    uint64_t f[16], d[16];
    int file = open(BT_PATH, O_RDONLY);
    const int here = file >= 0 && sc6(NR_fstat, file, (int64_t)f, 0, 0, 0, 0) == 0 && sc6(NR_fstat, fd, (int64_t)d, 0, 0, 0, 0) == 0 && f[0] == d[4];
    if (file >= 0) close(file);
    const int read = here && get_block(fd, g_at[k]);
    if (!here || (!read && !g_ours[k])) { out_s("the block cannot be read before writing it\n"); goto out; }
    if (read && same(g_io, want, BT_BLOCK) && !always) { ok = 1; goto out; }
    if (!g_ours[k] && !same(g_io, g_was[k], BT_BLOCK)) { out_s("the block changed since it was found: not written\n"); goto out; }
    const int before = g_ours[k];
    int known = read;
    if (read) copy(held, g_io, BT_BLOCK);
    for (int attempt = 1; attempt <= 2; attempt++) {
        if (g_writes >= WRITES_MAX) { out_s("!! that is enough writing on that block: not written again\n"); break; }
        copy(g_io, want, BT_BLOCK);
        g_ours[k] = 1;
        g_writes++;
        const int64_t w = sc6(NR_pwrite64, fd, (int64_t)g_io, BT_BLOCK, g_at[k], 0, 0);
        int sure = fsync(fd) == 0;
        for (int t = 0; t < 2 && !sure; t++) { usleep(100000u); sure = fsync(fd) == 0; }
        const int back = get_block(fd, g_at[k]), there = back && same(g_io, want, BT_BLOCK);
        const int refused = w < 0 && back && known && same(g_io, held, BT_BLOCK);          /* and nothing reached it */
        known = back;
        if (back) copy(held, g_io, BT_BLOCK);
        ok = there && w == BT_BLOCK && sure;
        if (!ok) out_num(refused ? "!! the flash refused the write, rc=" : there ? "!! the block holds what was written, but the flash does not confirm it, rc="
                                 : "!! the block did not read back as written, rc=", w);
        if (refused && attempt == 1) g_ours[k] = before;
        if (!unharmed()) ok = 0;
        if (ok || g_harm || refused || there) break;
    }
out:
    if (close(fd) != 0) ok = 0;
    if (ok) copy(g_was[k], want, BT_BLOCK);
    return ok;
}
#if MODE == INSTALL
/* When /setting is down to 200 KB, the camera itself (im.elf) runs its disk repair on it, and does so even if it could not unmount it
 * first, which is how it is while a program runs from there. So we never take it near that. */
#define ROOM_WANTED   (1024 * 1024)
static int64_t setting_room(void) {
    uint64_t st[15] = {0};                             /* struct statfs: type, block size, blocks, free blocks... */
    return sc6(NR_statfs, (int64_t)"/setting", (int64_t)st, 0, 0, 0, 0) == 0 ? (int64_t)(st[1] * st[3]) : -1;
}
#endif
/* The kernel does this by itself when it meets something wrong there, and it lasts until the camera wakes up again. */
static int setting_is_locked(void) {
    int64_t n = read_all("/proc/mounts", g_buf, sizeof(g_buf));
    return n > 0 && contains(g_buf, (uint64_t)n, " /setting vfat ro");
}
static int g_copy_runs = 0;                  /* a copy that did not stop is still in memory */
static const char *g_done = 0;               /* everything was done and checked: what to say if at the very end the script is whole and /usr read-only */
static int g_blinks = 0;                     /* and the lamp with it */
static const uint8_t *g_final = 0;           /* the digest the script has to end with, if this run asked for one */
static void blink_tally(int count);

/* The last words of every run. Taking the battery out is only good advice with a good script on the flash, and that is looked at
 * here, after everything else, also if this run did not touch it. */
static void last_words(void) {
    const int open_now = usr_is_writable();                /* this step never opens it */
    const int locked = open_now == 0;
    int64_t n = read_flash(BT_PATH);
    for (int t = 0; t < 3 && n < 0; t++) { usleep(300000u); n = read_flash(BT_PATH); }      /* no alarm for a moment's trouble */
    uint8_t sha[32];
    if (n > 0) sha256(g_buf, (uint64_t)n, sha);
    if (open_now > 0) out_s("!! WARNING: /usr stayed writable\n");
    else if (!locked) out_s("!! WARNING: the list of disks cannot be read, so it is not known if /usr is read-only\n");
    if (n < 0) {
        out_s("!! The start-up script cannot be read now. Do NOT switch the camera off. Keep the report\n");
    } else if (n != (int64_t)OG_BT_STOCK_SIZE) {
        out_s("!! DANGER: unexpected script size. Do NOT switch the camera off. Service required\n");
    } else if (!script_matches_disk(g_buf)) {
        out_s("!! ABORT: direct read not confirmed. Do NOT switch the camera off\n");
    } else if (g_done && g_final && !same(sha, g_final, 32)) {
        out_s("!! DANGER: wrong final script. Do NOT switch the camera off\n");
    } else if (!same(sha, OG_BT_STOCK_SHA256, 32) && !same(sha, OG_BT_INPLACE_SHA256, 32) && !start_line_of_another(g_buf)) {
        out_s("!! DANGER: startBTCore.sh is neither the factory one nor ours. Do NOT switch the camera off\n");
    } else {
        if (!locked || g_harm) return;
        out_s("SCRIPT_VERIFIED=YES\n");
        if (g_copy_runs) out_s("note: a copy is still running in memory; take the battery out for 10 s\n");
        if (setting_is_locked()) { out_s("note: /setting became read-only: take the battery out for 10 s, and then run this same step again\n"); return; }
        if (g_done) { out_s(g_done); if (g_fd >= 0) blink_tally(g_blinks); }
    }
}
/* The whole script: of its two blocks, the ones that differ. Between the factory script and ours that is one alone. Then it is
 * read as the file, from the flash, both ways; and nothing around may have changed. */
static int bt_put(const uint8_t *bytes, const uint8_t sha[32]) {
    static uint8_t want[BT_BLOCK];
    int ok = 1;
    for (int k = 1; k >= 0 && ok; k--) {
        copy(want, g_was[k], BT_BLOCK);
        copy(want, bytes + k * HEAD, k ? OG_BT_STOCK_SIZE - HEAD : HEAD);
        ok = put_block(k, want, 0);
    }
    if (!unharmed()) return 0;
    return ok && bt_is(sha) && script_matches_disk(bytes);
}
/* The start line did not go in as asked: the factory script again, unless something beside it is not well. Then nothing more is written. */
static void put_script_back(const uint8_t *factory) {
    const int back = !g_harm && bt_put(factory, OG_BT_STOCK_SHA256);
    out_s(back ? "!! ABORT: the start line could not be written; the factory script is back and checked\n"
          : g_harm ? "!! the script is not written any more in this run, because of what is beside it\n"
                   : "!! DANGER: startBTCore.sh could not be written nor put back. Do NOT switch the camera off; run uninstall now\n");
}
/* A start line that is written now may run before the battery is taken out, so the RAM keeps note of it until then: src/status.c tells it.
 * Without that note nothing is written. */
static int note_line(void) {
    static const uint8_t one[2] = { '1', '\n' };
    if (write_new(LINE_WRITTEN, one, sizeof(one), 0644) == 0) return 1;
    out_s("!! ABORT: no room for a note in memory: the start line is not written\n");
    return 0;
}
/* The conditions for writing there at all: /usr read-only, the script found on the disk, and its surroundings read. */
static int ready_to_write(const uint8_t *sample) {
    const int open_now = usr_is_writable();
    if (open_now > 0) { out_s("!! ABORT: /usr is not read-only, and this step did not do it: the script is not touched\n"); return 0; }
    if (open_now < 0) { out_s("!! ABORT: it cannot be seen if /usr is read-only: the script is not touched\n"); return 0; }
    if (!find_script(sample)) { out_s("!! ABORT: the script was not found on the disk as expected: it is not touched\n"); return 0; }
    return first_look();
}
/* Take a name off /setting with its file held open: the name goes, the flash confirms it, and only at close is its room freed. All in
 * one go, power lost in between can leave the name with its contents gone, and the kernel makes /setting read-only when it meets one. */
static int64_t take_away(const char *path) {
    int fd = open(path, O_RDONLY);
    int64_t rc = sys_unlink(path);
    if (fd >= 0) { (void)fsync(fd); close(fd); }
    return rc;
}
/* Power lost at the very change of names can leave both on the same contents: the kernel takes the old name off before it writes the new
 * one, but the flash may keep the second of two writes and not the first. Taking only one away would empty the other under it. So both
 * names go, the flash confirms it, and then their room; it is freed twice, for which the kernel makes /setting read-only until the next
 * battery, and by then there is nothing left to trip over. */
static void untwin(void) {
    uint8_t sha[32];
    const int64_t n = read_flash(DAEMON);
    if (n <= 0) return;
    sha256(g_buf, (uint64_t)n, sha);
    if (!on_flash(DAEMON_TMP, (uint64_t)n, sha)) return;
    const int a = open(DAEMON, O_RDONLY), b = open(DAEMON_TMP, O_RDONLY);
    (void)sys_unlink(DAEMON);
    (void)sys_unlink(DAEMON_TMP);
    if (a >= 0) { (void)fsync(a); close(a); }
    if (b >= 0) { (void)fsync(b); close(b); }
    out_s("a change of names was left halfway by an earlier run: both are gone\n");
}
/* Gone for sure: taken away now, or there is no such file (ENOENT). Any other error may mean that it is still there. */
static int gone(const char *path) {
    int64_t rc = take_away(path);
    return rc == 0 || rc == -2;
}
/* The last of each first, and no further if one stays: the second without the first is a doubt, and the program removes itself. */
static int remove_marks(void) {
    return gone("/setting/og_nocard.2") && gone("/setting/og_nocard.1") &&
           gone("/setting/og_attempt.3") && gone("/setting/og_attempt.2") && gone("/setting/og_attempt.1") &&
           gone("/setting/og_start.2") && gone("/setting/og_start.1");
}
/* Without the program the start line does nothing, so this alone leaves a factory start-up. */
static int remove_program(void) {
    int ok = 0;
    untwin();
    (void)gone(DAEMON_TMP);
    (void)gone(DAEMON_TMP_SHORT);
    for (int t = 0; t < 5 && !ok; t++) {
        ok = take_away(DAEMON) == -2;                 /* until the answer is that there is no such file */
        sys_sync();
    }
    out_s(ok ? "the program is not on /setting any more\n"
             : "!! the program could not be removed from /setting. Put a file named OPENGATE.OFF on the card, and run uninstall again\n");
    return ok;
}

struct indctr_state { int32_t on; int32_t ptn; int32_t kind; char str[8]; };
static void blink_tally(int count) {
    void *(*get)(void) = (void *(*)(void))dlsym(NULL, "_ZN14CIFInfraIndctr11GetInstanceEv");
    void (*put)(void) = (void (*)(void))dlsym(NULL, "_ZN14CIFInfraIndctr15ReleaseInstanceEv");
    int (*set)(void *, int, struct indctr_state *) =
        (int (*)(void *, int, struct indctr_state *))dlsym(NULL, "_ZN14CIFInfraIndctr8SetStateEiRN11InfraIndctr6TStateE");
    void *inst = (get && set) ? get() : NULL;
    if (!inst) return;
    static const int leds[4] = OG_TALLY_LEDS;
    for (int b = 0; b < count * 2; b++) {
        struct indctr_state st = { !(b & 1), -1, -1, {0} };
        for (int i = 0; i < 4; i++) set(inst, leds[i], &st);
        usleep(120000u);
    }
    if (put) put();
}

#if MODE == INSTALL
static uint8_t g_stock[OG_BT_STOCK_SIZE + 1];

static void install(void) {
#ifdef OG_FROM_RAM
    if (!program_ready()) { out_s("!! ABORT: the program is not in the camera's RAM, or it is not this version. Do the RAM test first. Nothing written\n"); return; }
#else
    if (!program_ready()) { out_s("!! ABORT: the program inside this helper is damaged, nothing written\n"); return; }
#endif
    /* 1. Look first. If the start-up script is not one of the two known versions, nothing is written at all. */
    if (!forget_cache()) { out_s("!! ABORT: the flash cannot be read back here, nothing written\n"); return; }
    uint8_t sha[32];
    int64_t n = read_all(BT_PATH, g_stock, sizeof(g_stock));
    if (n != (int64_t)OG_BT_STOCK_SIZE || OG_BT_INPLACE_LEN != OG_BT_STOCK_SIZE) {
        out_num("!! ABORT: unexpected length of startBTCore.sh, nothing written: ", n);
        return;
    }
    sha256(g_stock, OG_BT_STOCK_SIZE, sha);
    out_sha("startBTCore.sh now sha256=", sha);
    int was_stock = same(sha, OG_BT_STOCK_SHA256, 32), was_ours = same(sha, OG_BT_INPLACE_SHA256, 32);
    if (!was_stock && !was_ours && start_line_of_another(g_stock)) {
        out_s("!! ABORT: another version is installed, nothing written. Uninstall it first\n");
        return;
    }
    if (!was_stock && !was_ours) { out_s("!! ABORT: startBTCore.sh is not a known version, nothing written\n"); return; }
    if (!script_matches_disk(g_stock)) { out_s("!! ABORT: direct read not confirmed, nothing written\n"); return; }
    if (!OTHER_SAME(g_stock)) { out_s("!! ABORT: the start line would change the " OTHER_BLOCK " block too, nothing written\n"); return; }
    if (!ready_to_write(g_stock)) return;
    const int64_t room = setting_room();
    out_num("free bytes on /setting=", room);
    if (room < ROOM_WANTED) { out_s("!! ABORT: less than 1 MB free on /setting, nothing written\n"); return; }
    if (!stop_resident()) {
        g_copy_runs = 1;                                   /* last_words() says what to do, if the script is whole */
        out_s("!! ABORT: the copy that is running did not stop: open gate is applied and could not be put back. Nothing written\n");
        return;
    }

    /* 2. The program, checked from the flash and run once in its read-only check. Until it takes its place, a program that
     *    was installed before stays as it is, and so do its marks. */
    uint8_t old_sha[32];
    untwin();
    const int64_t old_n = read_flash(DAEMON);
    if (old_n > 0) sha256(g_buf, (uint64_t)old_n, old_sha);
    (void)gone(DAEMON_TMP);
    if (old_n < 0 && !absent(DAEMON)) { out_s("!! ABORT: a program is installed and cannot be read. Nothing written. Run this step again, or uninstall\n"); return; }
    if (g_fd < 0) return;                                  /* without a report nothing is written */
    if (write_new(DAEMON_TMP, OG_DAEMON, OG_DAEMON_LEN, 0755) != 0) { out_s("!! ABORT: no room or no write on /setting\n"); goto undo_copy; }
    if (!on_flash(DAEMON_TMP, OG_DAEMON_LEN, OG_DAEMON_SHA256)) { out_s("!! ABORT: the program did not read back as written\n"); goto undo_copy; }
    out_num("program written and read back, bytes=", OG_DAEMON_LEN);
    sys_unlink(SELFCHECK);
    out_num("--- self-check, rc=", system(DAEMON_TMP " --self-check </dev/null >/dev/null 2>&1 &"));
    n = wait_and_copy(SELFCHECK, "SELF_CHECK_DONE", 200, g_buf, sizeof(g_buf));       /* and no longer than 20 s */
    int pass = n > 0 && contains(g_buf, (uint64_t)n, "SELF_CHECK_PASS=1");
    sys_unlink(SELFCHECK);
    if (!pass) { out_s("!! ABORT: the self-check did not pass\n"); goto undo_copy; }
    out_s("--- self-check passed\n");

    if (g_fd < 0) goto undo_copy;                          /* nobody would read what comes now */

    /* 3. A copy of the factory script, beside the one inside the uninstaller. Then the program takes its place, and after that the
     *    marks of the one before go: whatever stops in between leaves a program that removes itself, not one that should have. */
    if (was_stock && (write_new(BT_BACKUP, g_stock, OG_BT_STOCK_SIZE, 0644) != 0 || !on_flash(BT_BACKUP, OG_BT_STOCK_SIZE, OG_BT_STOCK_SHA256))) {
        out_s("!! ABORT: could not keep a copy of the factory script\n");
        (void)gone(BT_BACKUP);
        goto undo_copy;
    }
    const int before = open(DAEMON, O_RDONLY);             /* the one that was there, if any: held like in take_away() */
    const int renamed = rename(DAEMON_TMP, DAEMON);
    if (before >= 0) { (void)fsync(before); close(before); }
    if (renamed != 0) {
        out_s("!! ABORT: rename on /setting failed\n");
        if (was_stock) (void)gone(BT_BACKUP);
        goto undo_copy;
    }
    if (!on_flash(DAEMON, OG_DAEMON_LEN, OG_DAEMON_SHA256)) { out_s("!! ABORT: the program did not read back in its place\n"); goto undo_program; }
    if (!remove_marks()) {
        out_s("!! ABORT: the marks of earlier starts cannot be removed, and with them the program would remove itself\n");
        goto undo_program;
    }

    /* 4. The start line. */
    if (was_stock) {
        if (g_fd < 0 || !note_line()) goto undo_program;   /* nobody would read that it went wrong */
        int ok = bt_put(OG_BT_INPLACE, OG_BT_INPLACE_SHA256);
        if (!ok) { put_script_back(g_stock); goto undo_program; }
    } else out_s("the start line was already there\n");

    /* 5. Both, once more, from the flash. */
    if (!bt_is(OG_BT_INPLACE_SHA256) || !on_flash(DAEMON, OG_DAEMON_LEN, OG_DAEMON_SHA256)) {
        out_s("!! ABORT: the last check failed\n");
        if (was_stock && !bt_is(OG_BT_STOCK_SHA256)) put_script_back(g_stock);
        goto undo_program;
    }
    out_sha("startBTCore.sh installed sha256=", OG_BT_INPLACE_SHA256);
    out_sha("program installed sha256=", OG_DAEMON_SHA256);
    g_done = "it starts by itself with the next battery: take it out for 10 s (the power switch is not enough)\n"
             "OUTCOME: PERMANENT_INSTALL_DONE\n";
    g_final = OG_BT_INPLACE_SHA256;
    g_blinks = 2;
    return;

undo_copy:
    (void)gone(DAEMON_TMP);
    sys_sync();
    n = read_flash(DAEMON);
    if (n > 0) sha256(g_buf, (uint64_t)n, sha);
    if (n < 0) out_s(absent(DAEMON) ? "nothing stays on /setting\n" : "!! the program that was installed before cannot be read now; run this step again, or uninstall\n");
    else if (n > 0 && n == old_n && same(sha, old_sha, 32)) out_s("the program that was installed before is still there, as it was; it starts again with the next battery\n");
    else (void)remove_program();                       /* neither of the two: half a change of names */
    return;
undo_program:
    (void)remove_program();
}
static void body(void) { install(); last_words(); }
RUN_HELPER("96", "install", body)

#elif MODE == UNINSTALL
static void uninstall(void) {
    uint8_t sha[32];
    sha256(OG_BT_STOCK, OG_BT_STOCK_LEN, sha);
    if (OG_BT_STOCK_LEN != OG_BT_STOCK_SIZE || !same(sha, OG_BT_STOCK_SHA256, 32)) {
        out_s("!! ABORT: the factory script inside this helper is damaged, nothing written\n");
        return;
    }
    /* Do not erase the only on-device backup or remove files on a structurally
     * damaged volume. This helper cannot safely resize or recreate an inode. */
    int64_t pre = read_flash(BT_PATH);
    if (pre != (int64_t)OG_BT_STOCK_SIZE || !script_matches_disk(g_buf)) {
        out_num("!! ABORT: script size or direct read, not touched: ", pre);
        return;
    }
    /* Once the script can be recovered, remove the program first. */
    g_copy_runs = !stop_resident();
    int removed = remove_program();

    const int64_t n = read_flash(BT_PATH);                 /* one reading decides: a script that could not be read is not a bad one */
    if (n != (int64_t)OG_BT_STOCK_SIZE || !script_matches_disk(g_buf)) { out_num("!! ABORT: startBTCore.sh not verified, not touched: ", n); return; }
    sha256(g_buf, OG_BT_STOCK_SIZE, sha);
    if (!same(sha, OG_BT_STOCK_SHA256, 32)) {
        if (!same(sha, OG_BT_INPLACE_SHA256, 32) && !start_line_of_another(g_buf)) out_s("note: startBTCore.sh was neither factory nor with the start line; the factory one goes back\n");
        if (g_fd < 0) return;                              /* nobody would read that it went wrong, and the start line does nothing now */
        static uint8_t now[OG_BT_STOCK_SIZE];              /* without knowing where it is on the disk it is not touched: the program is gone by now, and the start line does nothing */
        copy(now, g_buf, OG_BT_STOCK_SIZE);
        if (!ready_to_write(now) || g_fd < 0) return;      /* it said something in between */
        int ok = bt_put(OG_BT_STOCK, OG_BT_STOCK_SHA256);
        if (g_harm) return;                                /* said already, and running it again would not mend that */
        if (!ok || !bt_is(OG_BT_STOCK_SHA256)) { out_s("!! ABORT: the factory script did not read back as written. Run uninstall again\n"); return; }
    } else {
        out_s("startBTCore.sh was already factory\n");
        static uint8_t now[OG_BT_STOCK_SIZE];              /* an earlier step may have left harm beside it: that is told again */
        copy(now, g_buf, OG_BT_STOCK_SIZE);
        if (!absent(BESIDE_SEEN)) {                        /* one was here since the battery, and then the script could be found */
            if (!find_script(now)) { g_harm = 1; out_s("!! DANGER: what is beside the script cannot be looked at any more. Do NOT switch the camera off\n"); return; }
            if (!first_look()) return;
        }
    }

    if (!script_matches_disk(OG_BT_STOCK)) { out_s("!! ABORT: factory read not confirmed. Do NOT switch the camera off\n"); return; }
    int clean = remove_marks();
    clean &= gone("/setting/og_trial") & gone(BT_BACKUP) & gone("/setting/opengated_boot.txt") & gone("/setting/open_gate.dat");
    sys_sync();
    if (!clean) { out_s("!! ABORT: remaining files on /setting, check status\n"); return; }
    if (!removed) return;                                  /* said above; without the start line nothing runs it */
    out_sha("startBTCore.sh sha256=", OG_BT_STOCK_SHA256);
    g_done = "OUTCOME: PERMANENT_UNINSTALL_DONE\n";
    g_final = OG_BT_STOCK_SHA256;
    g_blinks = 1;
}
static void body(void) { uninstall(); last_words(); }
RUN_HELPER("97", "uninstall", body)

#else
static uint8_t g_script[OG_BT_STOCK_SIZE + 1];
/* What every one of these asks first: the factory script, whole, found on the disk. */
static int factory_and_found(void) {
    uint8_t sha[32];
    int64_t n = read_flash(BT_PATH);
    if (n != (int64_t)OG_BT_STOCK_SIZE) { out_num("!! ABORT: unexpected length of startBTCore.sh, nothing written: ", n); return 0; }
    copy(g_script, g_buf, OG_BT_STOCK_SIZE);
    sha256(g_script, OG_BT_STOCK_SIZE, sha);
    out_sha("startBTCore.sh now sha256=", sha);
    if (!same(sha, OG_BT_STOCK_SHA256, 32)) { out_s("!! ABORT: startBTCore.sh is not the factory one, nothing written\n"); return 0; }
    if (!script_matches_disk(g_script)) { out_s("!! ABORT: direct read not confirmed, nothing written\n"); return 0; }
#if MODE == LOOK
    /* The copy to hand out has none of Sony's text (tools/start_script.py): this one brings the script from the camera so that the PC can fill in
     * the others. There is no line of ours in it to compare with yet. It is read as it is in the file, not as the compiler knew it. */
    if (*(const volatile uint8_t *)OG_BT_INPLACE == 0) { out_s("note: this copy has no start line in it\n"); return ready_to_write(g_script); }
#endif
    if (!OTHER_SAME(g_script)) { out_s("!! ABORT: the start line would change the " OTHER_BLOCK " block too, nothing written\n"); return 0; }
    return ready_to_write(g_script);
}

#if MODE == LOOK
/* The partition says of itself: 1 if it may not be written, and the size of its smallest piece. Asking changes nothing. */
static void ask(int fd, const char *label, int64_t request) {
    int32_t v[2] = { -1, -1 };
    const int64_t rc = sc6(NR_ioctl, fd, request, (int64_t)v, 0, 0, 0);
    out_num(label, rc == 0 ? v[0] : rc);
}
static void bring(int fd, const char *name, int64_t at, int64_t n) {
    out_s("piece "); out_s(name); out_num(" at ", at);
    out_s("== raw "); out_s(name); out_num(" ", n);
    for (int64_t i = 0; i < n; i += 4096) {
        for (int k = 0; k < 4096; k++) g_io[k] = 0;
        if (sc6(NR_pread64, fd, (int64_t)g_io, 4096, at + i, 0, 0) != 4096) { g_harm = 1; }
        out_raw((const char *)g_io, 4096);
    }
    out_s("\n== end raw\n");
    if (g_harm) out_s("!! ABORT: a piece of the partition could not be read\n");
}
static void run(void) {
    const int found = factory_and_found();
    int fd = open_disk(O_RDONLY);
    if (fd < 0) { out_num("!! ABORT: the partition cannot be opened: ", fd); return; }
    ask(fd, "read-only partition (0 = it can be written): ", 0x125e);
    ask(fd, "smallest piece it takes, bytes: ", 0x1268);
    ask(fd, "smallest piece the chip says, bytes: ", 0x127b);
    if (found) {
        out_sha("around the script sha256=", g_seen[0]);
        out_sha("around its entry sha256=", g_seen[1]);
        out_sha("head of the partition sha256=", g_seen[2]);
        bring(fd, "script", (g_at[1] - AROUND) & ~4095LL, 2 * AROUND);
        bring(fd, "entry", (g_entry - AROUND / 2) & ~4095LL, AROUND);
        bring(fd, "head", 0, AROUND);
    }
    close(fd);
    if (found && !g_harm) g_done = "OUTCOME: LOOK_DONE\n";
    g_final = OG_BT_STOCK_SHA256;
}
#define LEVEL "74"
#define TITLE "look before writing, reads only"

#elif MODE == TRIAL_FILE
#define TRIAL "/setting/og_trial"
static void run(void) {
    static uint8_t b[4096], sha[32];
    if (!factory_and_found() || g_fd < 0) return;
    uint64_t st[15] = {0};
    const int64_t room = sc6(NR_statfs, (int64_t)"/setting", (int64_t)st, 0, 0, 0, 0) == 0 ? (int64_t)(st[1] * st[3]) : -1;
    out_num("free bytes on /setting=", room);
    if (room < 1024 * 1024) { out_s("!! ABORT: less than 1 MB free on /setting, nothing written\n"); return; }
    for (int i = 0; i < 4096; i++) b[i] = (uint8_t)(i * 7 + (i >> 8));
    sha256(b, sizeof(b), sha);
    const int put = write_new(TRIAL, b, sizeof(b), 0644), there = put == 0 && on_flash(TRIAL, sizeof(b), sha);
    out_num("written, rc=", put);
    out_num("read back from the flash as written=", there);
    const int away = gone(TRIAL);
    sys_sync();
    const int left = !away || !forget_cache() || !absent(TRIAL);
    out_num("taken away=", !left);
    if (there && !left) g_done = "OUTCOME: TRIAL_FILE_DONE\n";
    else out_s("!! ABORT: /setting did not do as asked\n");
    g_final = OG_BT_STOCK_SHA256;
}
#define LEVEL "73"
#define TITLE "trial 1, a small file on /setting"

#elif MODE == TRIAL_SAME
static void run(void) {
    static uint8_t b[BT_BLOCK];
    if (!factory_and_found()) return;
    if (g_fd < 0) return;
    copy(b, g_was[OG_BT_BLOCK], BT_BLOCK);
    const int put = put_block(OG_BT_BLOCK, b, 1), whole = bt_put(g_script, OG_BT_STOCK_SHA256);
    out_num("the same bytes written on the script's " ITS_BLOCK ", and read back=", put);
    if (put && whole && !g_harm) g_done = "OUTCOME: TRIAL_SAME_DONE\n";
    else out_s("!! ABORT: that block did not do as asked\n");
    g_final = OG_BT_STOCK_SHA256;
}
#define LEVEL "72"
#define TITLE "trial 2, the same bytes on the script's " ITS_BLOCK

#elif MODE == TRIAL_LINE
static void run(void) {
    if (!factory_and_found()) return;
    if (!absent(DAEMON)) { out_s("!! ABORT: there is a program on /setting, or it cannot be seen that there is none. Uninstall it first. Nothing written\n"); return; }
    if (g_fd < 0 || !note_line()) return;
    if (!bt_put(OG_BT_INPLACE, OG_BT_INPLACE_SHA256)) { put_script_back(g_script); return; }
    out_sha("startBTCore.sh installed sha256=", OG_BT_INPLACE_SHA256);
    if (!g_harm) g_done = "the start line is there and there is no program for it to start. Take the battery out for 10 s, and look with status\nOUTCOME: TRIAL_LINE_DONE\n";
    g_final = OG_BT_INPLACE_SHA256;
}
#define LEVEL "71"
#define TITLE "trial 3, the start line without the program"
#endif
static void body(void) { run(); last_words(); }
RUN_HELPER(LEVEL, TITLE, body)
#endif
