/* SPDX-License-Identifier: GPL-3.0-or-later
 * belt.h - the belt: while something is being written on /usr, the camera is left asking for Sony's own updater.
 *
 * Sony's way back from a firmware update that was cut halfway is a mark: two empty files, mode and mode5, in /setting/updater. While they
 * are there the camera starts in its updater, which lives on a partition of its own (1) that neither open gate nor the official update of
 * this camera touches. It reads BODYDATA.DAT from the root of the card and writes the whole system again: /usr, the system, the image it
 * wakes from. Sony's own update puts that mark before its first write and takes it away after the last one, and /usr/bin/up.sh puts it by
 * hand ("next boot... MS Crypt mode"). The updater only takes a package newer than what /setting/updater/dat4 says is installed, two bytes;
 * 00 00 there lets the same version in. Published and tried on the α7 IV and the α7R V, of the same processor; on this camera
 * it was tried on 25-Dec-2026, with a healthy system: RECOVERY.md says how it went, and what is left to try.
 *
 * It is what the camera itself does when an update is accepted in the menu (libupdaterufp.so): it writes the place of the card in setting
 * 4B0002, it runs up.sh ms, and it restarts. So the belt also wants that setting to say the card's place on the flash. That is /nondev/rm2,
 * the name Sony's libraries give the card: read on this camera on 25-Dec-2026, left there by an update accepted in its menu, whose updater
 * finished (MediaUpdateCompleteFlag). When it is not there, `BELT 4` (belt.c) writes it, a step before.
 *
 * What the real updater does, read from it and run in the virtual camera (RECOVERY.md): if /setting/updater/comp is there, it takes the
 * marks away before anything else, and so a start that writes nothing leaves the next one normal. It puts them back, and takes comp away,
 * just before its first write, so that a cut from there on comes back to it. The belt leaves comp as it is, as Sony's menu does.
 *
 * So the belt goes on before the write and off after what was written is read back. If the power goes in between, the next battery starts
 * the updater, with the card in, and not a half-written system. It is a step of its own, before and after the installer, which stays as it
 * was tried: with this inside, the installer of the daily program would not fit in one upload.
 *
 * Order, so that a cut at any point leaves one of two things, a factory start or a whole belt: on, mode5, then the version, then mode;
 * off, mode, then the version, then mode5. The updater is asked for by mode alone.
 *
 * What is on the flash is read past the kernel, by a reader of FAT of our own. That reader also checks, before anything is written, that
 * the updater the belt relies on is whole: its files against the sums Sony left beside them. */
#ifndef OG_BELT_H
#define OG_BELT_H
#include "helper.h"
#pragma clang diagnostic ignored "-Wunused-function"          /* each of the four uses those it needs */

#define BELT_DISK     "/dev/nflasha2"         /* /setting, as the camera deciphers it */
#define BELT_RAW      "/dev/pnflasha2"        /* the same, ciphered, as it is on the memory */
#define BELT_WHOLE    "/dev/pnflasha"         /* the whole memory, ciphered */
#define BELT_START    "/sys/class/block/pnflasha2/start"
#define BELT_UPDATER  "/dev/nflasha1"
#define BELT_MODE     "/setting/updater/mode"
#define BELT_MODE5    "/setting/updater/mode5"
#define BELT_VER      "/setting/updater/dat4"
#define BELT_DIRECT   0x10000                 /* arm64: O_DIRECT */
#define BELT_pread64  67
static const uint8_t BELT_VERSION[2] = { 0x02, 0x02 };                  /* 2.02, the only version this program is for */

/* ---- FAT12 and FAT16, read only */
#define FAT_WINDOW    4096
struct fat {
    int      fd;
    int64_t  tables, root, data;              /* where they begin, in bytes */
    uint32_t root_entries, cluster, count;    /* bytes of a cluster, how many there are */
    int      twelve;
    int64_t  at;                              /* where the window is; -1: nowhere */
};
struct fat_entry { int found, folder; uint32_t first, size; int64_t at; };
static uint8_t g_window[FAT_WINDOW] __attribute__((aligned(4096)));
static uint8_t g_span[65536] __attribute__((aligned(4096)));

static int belt_pread(int fd, uint8_t *to, int64_t n, int64_t at) {
    for (int t = 0; t < 3; t++) {
        if (t) usleep(100000u);
        if (sc6(BELT_pread64, fd, (int64_t)to, n, at, 0, 0) == n) return 1;
    }
    return 0;
}
static int fat_byte(struct fat *f, int64_t at) {
    const int64_t w = at / FAT_WINDOW * FAT_WINDOW;
    if (f->at != w) {
        f->at = -1;
        if (!belt_pread(f->fd, g_window, FAT_WINDOW, w)) return -1;
        f->at = w;
    }
    return g_window[at - w];
}
static int64_t fat_number(struct fat *f, int64_t at, int bytes) {
    int64_t v = 0;
    for (int i = bytes - 1; i >= 0; i--) {
        const int b = fat_byte(f, at + i);
        if (b < 0) return -1;
        v = v << 8 | b;
    }
    return v;
}
static int fat_open(struct fat *f, const char *disk) {
    f->at = -1;
    f->fd = (int)sc6(NR_openat, AT_FDCWD, (int64_t)disk, O_RDONLY | BELT_DIRECT, 0, 0, 0);
    if (f->fd < 0) return 0;
    const int64_t bps = fat_number(f, 11, 2), spc = fat_number(f, 13, 1), kept = fat_number(f, 14, 2), copies = fat_number(f, 16, 1), root = fat_number(f, 17, 2);
    int64_t total = fat_number(f, 19, 2);
    const int64_t each = fat_number(f, 22, 2);
    if (total == 0) total = fat_number(f, 32, 4);
    if (fat_number(f, 510, 2) != 0xaa55 || bps != 512 || spc < 1 || spc > 128 || (spc & (spc - 1)) || kept < 1 || copies < 1 || copies > 2 || root < 16 || root % 16 || each < 1) goto no;
    f->tables = kept * 512;
    f->root = f->tables + copies * each * 512;
    f->data = f->root + root * 32;
    f->root_entries = (uint32_t)root;
    f->cluster = (uint32_t)spc * 512;
    if (total * 512 <= f->data) goto no;
    f->count = (uint32_t)((total * 512 - f->data) / f->cluster);
    f->twelve = f->count < 4085;
    if (f->count < 1 || f->count >= 65525 || (f->twelve ? ((int64_t)f->count + 2) * 3 / 2 : ((int64_t)f->count + 2) * 2) > each * 512) goto no;
    return 1;
no: close(f->fd);
    f->fd = -1;
    return 0;
}
static int fat_valid(const struct fat *f, int64_t c) { return c >= 2 && c < (int64_t)f->count + 2; }
static int64_t fat_place(const struct fat *f, uint32_t c) { return f->data + (int64_t)(c - 2) * f->cluster; }
static int64_t fat_next(struct fat *f, uint32_t c) {
    if (!f->twelve) return fat_number(f, f->tables + (int64_t)c * 2, 2);
    const int64_t v = fat_number(f, f->tables + c + c / 2, 2);
    return v < 0 ? -1 : c & 1 ? v >> 4 : v & 0xfff;
}
/* Every entry in use of a folder, in order; the root is 0. `beyond` is 1 past the mark that ends the folder: the kernel still sees what is
 * there, and another reader may not. 0 if it could not be read whole. */
typedef void (*fat_each)(void *to, const uint8_t e[32], int64_t at, int beyond);
static int fat_walk(struct fat *f, uint32_t folder, fat_each each, void *to) {
    uint8_t e[32];
    int beyond = 0;
    int64_t c = folder;
    for (uint32_t turns = 0; turns <= f->count; turns++) {
        const int64_t from = folder ? fat_place(f, (uint32_t)c) : f->root;
        const uint32_t n = folder ? f->cluster / 32 : f->root_entries;
        for (uint32_t i = 0; i < n; i++) {
            for (int k = 0; k < 32; k++) {
                const int b = fat_byte(f, from + (int64_t)i * 32 + k);
                if (b < 0) return 0;
                e[k] = (uint8_t)b;
            }
            if (e[0] == 0) beyond = 1;
            else if (e[0] != 0xe5 && e[11] != 0x0f && !(e[11] & 8)) each(to, e, from + (int64_t)i * 32, beyond);
        }
        if (!folder) return 1;
        c = fat_next(f, (uint32_t)c);
        if (c >= (f->twelve ? 0xff8 : 0xfff8)) return 1;
        if (!fat_valid(f, c)) return 0;
    }
    return 0;
}
struct fat_wanted { const char *name; struct fat_entry *out; };
static void fat_is_it(void *to, const uint8_t e[32], int64_t at, int beyond) {
    struct fat_wanted *w = to;
    if (beyond || !same(e, (const uint8_t *)w->name, 11)) return;
    w->out->found++;
    w->out->folder = (e[11] & 0x10) != 0;
    w->out->first = (uint32_t)e[26] | (uint32_t)e[27] << 8;
    w->out->size = (uint32_t)e[28] | (uint32_t)e[29] << 8 | (uint32_t)e[30] << 16 | (uint32_t)e[31] << 24;
    w->out->at = at;
}
/* 1 if the folder was read whole; what was found, in `out` */
static int fat_find(struct fat *f, uint32_t folder, const char name[11], struct fat_entry *out) {
    struct fat_wanted w = { name, out };
    out->found = 0;
    return fat_walk(f, folder, fat_is_it, &w);
}

/* ---- MD5, which is what Sony left the sums of its updater in */
static void md5_block(uint32_t s[4], const uint8_t *p) {
    static const uint8_t R[16] = { 7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21 };
    static const uint32_t K[64] = {
        0xd76aa478u,0xe8c7b756u,0x242070dbu,0xc1bdceeeu,0xf57c0fafu,0x4787c62au,0xa8304613u,0xfd469501u,0x698098d8u,0x8b44f7afu,0xffff5bb1u,0x895cd7beu,0x6b901122u,0xfd987193u,0xa679438eu,0x49b40821u,
        0xf61e2562u,0xc040b340u,0x265e5a51u,0xe9b6c7aau,0xd62f105du,0x02441453u,0xd8a1e681u,0xe7d3fbc8u,0x21e1cde6u,0xc33707d6u,0xf4d50d87u,0x455a14edu,0xa9e3e905u,0xfcefa3f8u,0x676f02d9u,0x8d2a4c8au,
        0xfffa3942u,0x8771f681u,0x6d9d6122u,0xfde5380cu,0xa4beea44u,0x4bdecfa9u,0xf6bb4b60u,0xbebfbc70u,0x289b7ec6u,0xeaa127fau,0xd4ef3085u,0x04881d05u,0xd9d4d039u,0xe6db99e5u,0x1fa27cf8u,0xc4ac5665u,
        0xf4292244u,0x432aff97u,0xab9423a7u,0xfc93a039u,0x655b59c3u,0x8f0ccc92u,0xffeff47du,0x85845dd1u,0x6fa87e4fu,0xfe2ce6e0u,0xa3014314u,0x4e0811a1u,0xf7537e82u,0xbd3af235u,0x2ad7d2bbu,0xeb86d391u };
    uint32_t w[16], a = s[0], b = s[1], c = s[2], d = s[3];
    for (int i = 0; i < 16; i++) w[i] = (uint32_t)p[i*4] | (uint32_t)p[i*4+1] << 8 | (uint32_t)p[i*4+2] << 16 | (uint32_t)p[i*4+3] << 24;
    for (int i = 0; i < 64; i++) {
        const int q = i >> 4;
        const uint32_t f = q == 0 ? (b & c) | (~b & d) : q == 1 ? (d & b) | (~d & c) : q == 2 ? b ^ c ^ d : c ^ (b | ~d);
        const int g = q == 0 ? i : q == 1 ? (5 * i + 1) & 15 : q == 2 ? (3 * i + 5) & 15 : (7 * i) & 15;
        const uint32_t t = a + f + K[i] + w[g], r = R[q * 4 + (i & 3)];
        a = d; d = c; c = b;
        b += t << r | t >> (32 - r);
    }
    s[0] += a; s[1] += b; s[2] += c; s[3] += d;
}
static void md5_end(uint32_t s[4], const uint8_t *rest, uint32_t n, uint64_t total, uint8_t out[16]) {
    uint8_t t[128];
    for (int i = 0; i < 128; i++) t[i] = 0;
    for (uint32_t i = 0; i < n; i++) t[i] = rest[i];
    t[n] = 0x80;
    const uint32_t pad = n < 56 ? 64 : 128;
    for (int i = 0; i < 8; i++) t[pad - 8 + (uint32_t)i] = (uint8_t)(total * 8 >> (i * 8));
    md5_block(s, t);
    if (pad == 128) md5_block(s, t + 64);
    for (int i = 0; i < 16; i++) out[i] = (uint8_t)(s[i / 4] >> (i % 4 * 8));
}
/* A whole file through its chain. Without `keep` only its MD5; with it, also its bytes, if they fit. */
static int fat_file(struct fat *f, const struct fat_entry *e, uint8_t md5[16], uint8_t *keep, uint32_t room) {
    uint32_t s[4] = { 0x67452301u, 0xefcdab89u, 0x98badcfeu, 0x10325476u }, left = e->size, c = e->first, n = 0;
    if (f->cluster > sizeof(g_span) || (keep && left > room)) return 0;
    for (uint32_t turns = 0; left; turns++) {
        if (turns > f->count || !fat_valid(f, c) || !belt_pread(f->fd, g_span, f->cluster, fat_place(f, c))) return 0;
        n = left < f->cluster ? left : f->cluster;
        if (keep) for (uint32_t i = 0; i < n; i++) keep[e->size - left + i] = g_span[i];
        for (uint32_t o = 0; o + 64 <= n; o += 64) md5_block(s, g_span + o);
        left -= n;
        if (left) {
            const int64_t next = fat_next(f, c);
            if (!fat_valid(f, next)) return 0;
            c = (uint32_t)next;
        }
    }
    md5_end(s, g_span + n / 64 * 64, n % 64, e->size, md5);
    return 1;
}

/* A few bytes from the middle of a file. */
static int fat_at(struct fat *f, const struct fat_entry *e, uint32_t from, uint8_t *to, uint32_t n) {
    if (from > e->size || n > e->size - from) return 0;
    uint32_t c = e->first, k = 0;
    for (uint32_t i = 0; i < n; i++) {
        for (; k < (from + i) / f->cluster; k++) {
            const int64_t next = fat_valid(f, c) ? fat_next(f, c) : -1;
            if (!fat_valid(f, next)) return 0;
            c = (uint32_t)next;
        }
        if (!fat_valid(f, c)) return 0;
        const int b = fat_byte(f, fat_place(f, c) + (from + i) % f->cluster);
        if (b < 0) return 0;
        to[i] = (uint8_t)b;
    }
    return 1;
}

/* ---- the place of the card, among the camera's settings (/setting/Backup.bin), as it is on the flash */
#define BELT_PLACE    0x4B0002u
static const uint8_t BELT_CARD[12] = "/nondev/rm2";
/* The value of a setting, up to `room` bytes: its length, or -1. The file is a table of groups, a table of settings, and the values. */
static int belt_setting(uint32_t id, uint8_t *to, uint32_t room) {
    struct fat f;
    struct fat_entry e;
    uint8_t h[6];
    int n = -1;
    if (!fat_open(&f, BELT_DISK)) return -1;
#define LE16(p) ((uint32_t)(p)[0] | (uint32_t)(p)[1] << 8)
#define LE32(p) (LE16(p) | (uint32_t)(p)[2] << 16 | (uint32_t)(p)[3] << 24)
    do {
        if (!fat_find(&f, 0, "BACKUP  BIN", &e) || e.found != 1 || e.folder) break;
        if (!fat_at(&f, &e, 12, h, 3) || !same(h, (const uint8_t *)"BK4", 3) || !fat_at(&f, &e, 16, h, 4)) break;
        const uint32_t groups = LE32(h), group = id >> 16, item = id & 0xffff;
        if (groups > 65536 || group >= groups || !fat_at(&f, &e, 0x100 + 6 * group, h, 6) || item >= LE16(h)) break;
        const uint32_t first = LE32(h + 2);
        if (first > 0x1000000 || !fat_at(&f, &e, 0x100 + 6 * groups + 6 * (first + item) + 2, h, 4)) break;
        const uint32_t kind = h[3], at = LE32(h) & 0xffffff;
        if (LE32(h) == 0xffffffffu) break;
        uint32_t size = kind;
        if (kind == 0 || kind == 0xff) { if (!fat_at(&f, &e, at, h, 2)) break; size = LE16(h); }
        if (fat_at(&f, &e, at + (kind == 0 ? 4 : kind == 0xff ? 2 : 0), to, size < room ? size : room)) n = (int)size;
    } while (0);
    close(f.fd);
    return n;
}
/* 1 the card's place is there; 0 something else is; -1 it cannot be read as expected. And it says which. */
static int belt_card(void) {
    uint8_t v[24];
    const int n = belt_setting(BELT_PLACE, v, sizeof(v));
    if (n != (int)sizeof(v)) { out_s("the place of the card cannot be read as expected in the settings\n"); return -1; }
    if (same(v, BELT_CARD, sizeof(BELT_CARD))) { out_s("the settings say where the card is: /nondev/rm2\n"); return 1; }
    out_s("the settings do not say where the card is:");
    for (int i = 0; i < 24; i++) { out_s(" "); out_dec(v[i]); }
    out_s("\n");
    return 0;
}

/* ---- the updater the belt relies on */
/* `boot/initrd.img` to `INITRD  IMG`. 0 if a part of it is not that kind of name. */
static const char *belt_part(const char *p, const char *end, char name[11]) {
    for (int i = 0; i < 11; i++) name[i] = ' ';
    int k = 0, dot = 0;
    for (; p < end && *p != '/'; p++) {
        if (*p == '.') { if (dot || !k) return 0; dot = 1; k = 8; continue; }
        if (k >= (dot ? 11 : 8)) return 0;
        name[k++] = (char)(*p >= 'a' && *p <= 'z' ? *p - 32 : *p);
    }
    return k ? p : 0;
}
static int belt_hex(const char *p, uint8_t *to) {
    for (int i = 0; i < 32; i++) {
        const int v = p[i] >= '0' && p[i] <= '9' ? p[i] - '0' : p[i] >= 'a' && p[i] <= 'f' ? p[i] - 'a' + 10 : -1;
        if (v < 0) return 0;
        to[i / 2] = (uint8_t)(i & 1 ? to[i / 2] | v : v << 4);
    }
    return 1;
}
/* 1 only if the list of sums is there, names at least the kernel and the first disk of the updater, and each file it names agrees. */
static int updater_whole(void) {
    static uint8_t list[4096];
    uint8_t md5[16], want[16];
    struct fat f;
    struct fat_entry e;
    int good = 0, bad = 0, kernel = 0, disk = 0;
    if (!fat_open(&f, BELT_UPDATER)) { out_s("the updater's partition cannot be read as expected\n"); return 0; }
    if (!fat_find(&f, 0, "P1CHKSUM   ", &e) || e.found != 1 || e.folder || !e.size || !fat_file(&f, &e, md5, list, sizeof(list) - 1)) {
        out_s("the updater's list of sums is not there\n");
        close(f.fd);
        return 0;
    }
    const char *p = (const char *)list, *end = p + e.size;
    while (p < end && !bad) {
        const char *q = p;
        while (q < end && *q != '\n') q++;
        const char *line_end = q > p && q[-1] == '\r' ? q - 1 : q;
        if (line_end == p) { p = q + 1; continue; }
        if (line_end - p < 36 || !belt_hex(p, want)) { bad++; break; }
        const char *name = p + 32;
        while (name < line_end && (*name == ' ' || *name == '*')) name++;
        if (line_end - name > 2 && name[0] == '.' && name[1] == '/') name += 2;
        uint32_t folder = 0;
        const char *at = name;
        char part[11];
        e.found = 0;
        for (int depth = 0; depth < 4; depth++) {
            const char *next = belt_part(at, line_end, part);
            if (!next || !fat_find(&f, folder, part, &e) || e.found != 1 || e.folder != (next < line_end)) { e.found = 0; break; }
            if (next == line_end) break;
            folder = e.first;
            e.found = 0;
            if (!fat_valid(&f, folder)) break;
            at = next + 1;
        }
        const int ok = e.found == 1 && !e.folder && e.size && fat_file(&f, &e, md5, 0, 0) && same(md5, want, 16);
        out_s(ok ? "updater file whole: " : "!! updater file NOT whole: "); out_raw(name, (uint64_t)(line_end - name)); out_num("  bytes=", ok ? (int64_t)e.size : -1);
        ok ? good++ : bad++;
        kernel |= ok && line_end - at == 11 && same((const uint8_t *)at, (const uint8_t *)"vmlinux.bin", 11);
        disk |= ok && line_end - at == 10 && same((const uint8_t *)at, (const uint8_t *)"initrd.img", 10);
        p = q + 1;
    }
    close(f.fd);
    out_num("updater files that agree with their sums: ", good);
    return !bad && good >= 2 && kernel && disk;
}

/* ---- the mark */
struct belt { int known, mode, mode5, others, version_there; uint8_t version[2]; int64_t folder, version_at; };
static void belt_entry(void *to, const uint8_t e[32], int64_t at, int beyond) {
    struct belt *b = to;
    const int empty_file = !(e[11] & 0x10) && !(e[26] | e[27] | e[28] | e[29] | e[30] | e[31]);
    (void)at;
    if (same(e, (const uint8_t *)"MODE       ", 11)) { if (empty_file && !beyond) b->mode++; else b->others++; }
    else if (same(e, (const uint8_t *)"MODE5      ", 11)) { if (empty_file && !beyond) b->mode5++; else b->others++; }
    else if (same(e, (const uint8_t *)"MODE", 4) || same(e, (const uint8_t *)"UINCOMP ", 8)) b->others++;
}
/* As it is on the flash, not as the kernel remembers it. */
static void belt_look(struct belt *b) {
    struct fat f;
    struct fat_entry e;
    b->known = b->mode = b->mode5 = b->others = b->version_there = 0;
    b->folder = b->version_at = 0;
    if (!fat_open(&f, BELT_DISK)) return;
    if (fat_find(&f, 0, "UPDATER    ", &e) && e.found == 1 && e.folder && fat_valid(&f, e.first)) {
        const uint32_t folder = e.first;
        b->folder = fat_place(&f, folder);
        if (fat_walk(&f, folder, belt_entry, b) && fat_find(&f, folder, "DAT4       ", &e)) {
            b->known = 1;
            if (e.found == 1 && !e.folder && e.size == 2 && fat_valid(&f, e.first)) {
                b->version_at = fat_place(&f, e.first);
                const int64_t v = fat_number(&f, b->version_at, 2);
                b->version_there = v >= 0;
                b->version[0] = (uint8_t)v;
                b->version[1] = (uint8_t)(v >> 8);
            }
        }
    }
    close(f.fd);
}
static int belt_version_is(const struct belt *b, uint8_t a, uint8_t c) { return b->version_there && b->version[0] == a && b->version[1] == c; }
static int belt_is_off(const struct belt *b) { return b->known && !b->mode && !b->mode5 && !b->others && belt_version_is(b, BELT_VERSION[0], BELT_VERSION[1]); }
static int belt_is_on(const struct belt *b)  { return b->known && b->mode == 1 && b->mode5 == 1 && !b->others && belt_version_is(b, 0, 0); }
static void belt_say(const struct belt *b) {
    static const char hx[] = "0123456789abcdef";
    if (!b->known) { out_s("the updater's folder cannot be read as expected\n"); return; }
    out_s("on the flash: mode="); out_dec(b->mode); out_s(" mode5="); out_dec(b->mode5); out_s(" others="); out_dec(b->others); out_s(" version=");
    if (!b->version_there) out_s("?");
    else for (int i = 1; i >= 0; i--) { const char h[2] = { hx[b->version[i] >> 4], hx[b->version[i] & 15] }; out_raw(h, 2); }
    out_s("\n");
}
static int belt_set_version(uint8_t a, uint8_t c) {
    const uint8_t v[2] = { a, c };
    int fd = open(BELT_VER, O_WRONLY);                     /* over the same two bytes: no room is asked for nor given back */
    if (fd < 0) return 0;
    const int ok = pwrite(fd, v, 2, 0) == 2, sure = fsync(fd) == 0;
    return close(fd) == 0 && ok && sure;
}
static int belt_touch(const char *path) {
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) return 0;
    const int sure = fsync(fd) == 0;
    return close(fd) == 0 && sure;
}
/* sync() alone writes the folder but does not ask the memory to keep it for good: it may still take the next write first, and a cut there
 * would leave mode without the version it needs (24-Dec-2026, found in the virtual camera). fsync of the folder does ask. */
static int belt_settle(void) {
    sys_sync();
    int fd = open("/setting/updater", O_RDONLY);
    if (fd < 0) return 0;
    const int sure = fsync(fd) == 0;
    return close(fd) == 0 && sure;
}
static int belt_remove(const char *path) {
    const int64_t rc = sys_unlink(path);
    return belt_settle() && (rc == 0 || rc == -2);
}
/* Off, from whatever there is of ours. mode goes first, and nothing else is touched until the flash says that it is gone. */
static int belt_off(void) {
    struct belt b;
    for (int t = 0; t < 3; t++) {
        if (t) usleep(300000u);
        belt_look(&b);
        if (b.known && b.others) break;                    /* a mark of another kind: not ours, and not touched */
        if (!belt_remove(BELT_MODE)) continue;             /* also when there is none: what is written next comes after it for sure */
        belt_look(&b);
        if (!b.known || b.mode) continue;
        if (belt_version_is(&b, 0, 0)) { (void)belt_set_version(BELT_VERSION[0], BELT_VERSION[1]); (void)belt_settle(); belt_look(&b); }
        if (!belt_version_is(&b, BELT_VERSION[0], BELT_VERSION[1])) continue;
        (void)belt_remove(BELT_MODE5);
        belt_look(&b);
        if (belt_is_off(&b)) { out_s("belt off: the next start is a normal one\n"); return 1; }
    }
    belt_say(&b);
    out_s(b.known && !b.mode ? "!! the belt did not come off whole, but the next start is a normal one. Run this step again\n"
                             : "!! WARNING: the belt is still on: the next start is in Sony's updater. Have the card with BODYDATA.DAT in the camera, or run belt off\n");
    return 0;
}
/* On, and read back. Only from a factory state, and only if the updater is whole. */
static int belt_on(void) {
    struct belt b;
    belt_look(&b);
    if (belt_is_on(&b)) { out_s("the belt was already on\n"); return belt_card() == 1 && updater_whole(); }
    if (b.known && !b.mode && !b.others && !belt_is_off(&b) && (b.mode5 || belt_version_is(&b, 0, 0))) {      /* one that was cut halfway */
        out_s("a belt that was left halfway is taken off first\n");
        if (!belt_off()) return 0;
        belt_look(&b);
    }
    if (!belt_is_off(&b)) { belt_say(&b); out_s("!! ABORT: the updater's folder is not as the factory leaves it with version 2.02: no belt, nothing written there\n"); return 0; }
    if (belt_card() != 1) { out_s("!! ABORT: Sony's updater would not know where the card is: no belt, nothing written there\n"); return 0; }
    if (!updater_whole()) { out_s("!! ABORT: Sony's updater is not whole, or cannot be checked: no belt, nothing written there\n"); return 0; }
    int ok = belt_touch(BELT_MODE5) && belt_settle();
    belt_look(&b);
    ok = ok && b.known && b.mode5 == 1 && !b.mode && !b.others && belt_set_version(0, 0) && belt_settle();
    belt_look(&b);
    ok = ok && b.known && b.mode5 == 1 && !b.mode && belt_version_is(&b, 0, 0) && belt_touch(BELT_MODE) && belt_settle();
    belt_look(&b);
    if (ok && belt_is_on(&b)) { out_s("belt on: if the power goes now, the next start is in Sony's updater\n"); return 1; }
    belt_say(&b);
    out_s("!! ABORT: the belt could not be put on\n");
    (void)belt_off();
    return 0;
}

/* ---- the same places, as they are on the memory: what the rescue from outside writes (rescue/updater_mark.py) */
static void belt_piece(const char *disk, const char *name, int64_t at, int64_t n) {
    static int count;
    int fd = (int)sc6(NR_openat, AT_FDCWD, (int64_t)disk, O_RDONLY | BELT_DIRECT, 0, 0, 0);
    const int ok = fd >= 0 && belt_pread(fd, g_span, n, at);
    if (fd >= 0) close(fd);
    if (!ok) { out_s("note: not read: "); out_s(name); out_s("\n"); return; }
    out_s("piece "); out_s(name); out_num(" at ", at);
    out_s("== raw b"); out_dec(++count); out_num(" ", n);
    out_raw((const char *)g_span, (uint64_t)n);
    out_s("\n== end raw\n");
}
static void belt_photo(const char *folder, const char *folder_raw, const char *folder_all, const char *version, const char *version_raw) {
    struct belt b;
    uint8_t t[32];
    int64_t start = 0;
    const int64_t n = read_all(BELT_START, t, sizeof(t));
    for (int64_t k = 0; k < n && t[k] >= '0' && t[k] <= '9'; k++) start = start * 10 + t[k] - '0';
    belt_look(&b);
    if (!b.known || !b.version_there) return;
    out_num("setting begins at sector ", start);
    belt_piece(BELT_DISK, folder, b.folder, 4096);
    belt_piece(BELT_RAW, folder_raw, b.folder, 4096);
    if (start > 0) belt_piece(BELT_WHOLE, folder_all, start * 512 + b.folder, 4096);
    belt_piece(BELT_DISK, version, b.version_at, 512);
    belt_piece(BELT_RAW, version_raw, b.version_at, 512);
}
#endif
