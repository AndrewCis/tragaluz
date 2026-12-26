/* SPDX-License-Identifier: GPL-3.0-or-later
 * helper.h - what the USB helpers share: system calls, the report file, SHA-256 and whole-file reads and writes.
 * From OpenGate Studio's persistent/common/installer.c, ramtest.c and compat.c, joined in one place.
 *
 * A helper is a library that the camera's service program loads once. It has no C library of its own. */
#ifndef OG_HELPER_H
#define OG_HELPER_H
#include <stdint.h>
#include <stddef.h>
#include "body_config.h"

#define UNUSED __attribute__((unused))
#define RESULT_PATH   "/tmp_wbshd/readcheck_result.txt"
#define LOCK_PATH     "/tmp_wbshd/opengated.lock"

#define O_RDONLY      0
#define O_WRONLY      1
#define O_CREAT       0x40
#define O_EXCL        0x80
#define O_TRUNC       0x200
#define LOCK_EX_NB    (2 | 4)
#define AT_FDCWD      (-100)

#define NR_flock      32
#define NR_unlinkat   35
#define NR_mount      40
#define NR_statfs     43
#define NR_fchmodat   53
#define NR_openat     56
#define NR_sync       81
#define NR_kill       129
#define NR_geteuid    175

extern void   *dlsym(void *handle, const char *symbol);
extern int     open(const char *path, int flags, ...);
extern int     close(int fd);
extern int64_t read(int fd, void *buf, uint64_t count);
extern int64_t write(int fd, const void *buf, uint64_t count);
extern int64_t pwrite(int fd, const void *buf, uint64_t count, int64_t offset);
extern int     fsync(int fd);
extern int     rename(const char *oldpath, const char *newpath);
extern int     usleep(uint32_t usec);
extern int     system(const char *cmd);

static inline int64_t sc6(int64_t nr, int64_t a0, int64_t a1, int64_t a2, int64_t a3, int64_t a4, int64_t a5) {
    register int64_t x8 __asm__("x8") = nr;
    register int64_t x0 __asm__("x0") = a0;
    register int64_t x1 __asm__("x1") = a1;
    register int64_t x2 __asm__("x2") = a2;
    register int64_t x3 __asm__("x3") = a3;
    register int64_t x4 __asm__("x4") = a4;
    register int64_t x5 __asm__("x5") = a5;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory");
    return x0;
}
UNUSED static int64_t sys_chmod(const char *p, uint32_t m) { return sc6(NR_fchmodat, AT_FDCWD, (int64_t)p, (int64_t)m, 0, 0, 0); }
UNUSED static int64_t sys_unlink(const char *p) { return sc6(NR_unlinkat, AT_FDCWD, (int64_t)p, 0, 0, 0, 0); }
UNUSED static void    sys_sync(void) { sc6(NR_sync, 0, 0, 0, 0, 0, 0); }
UNUSED static int     am_root(void) { return sc6(NR_geteuid, 0, 0, 0, 0, 0, 0) == 0; }

/* ---- the report */
static int      g_fd = -1;
static uint64_t g_tot = 0;

UNUSED static void out_raw(const char *p, uint64_t n) {
    for (int failed = 0; g_fd >= 0 && n > 0;) {
        int64_t w = write(g_fd, p, n);
        if (w > 0) { p += w; n -= (uint64_t)w; g_tot += (uint64_t)w; failed = 0; }
        else if (++failed < 5) usleep(20000u);
        else { close(g_fd); g_fd = -1; }                   /* the PC sees that the last line is missing */
    }
}
UNUSED static void out_s(const char *s) { uint64_t n = 0; while (s[n]) n++; out_raw(s, n); }
UNUSED static void out_dec(int64_t v) {
    char b[32]; int i = 0; uint64_t u;
    if (v < 0) { out_raw("-", 1); u = (uint64_t)(-(v + 1)) + 1ULL; } else u = (uint64_t)v;
    if (u == 0) { out_raw("0", 1); return; }
    while (u > 0) { b[i++] = (char)('0' + (u % 10)); u /= 10; }
    while (i > 0) out_raw(&b[--i], 1);
}
UNUSED static int put_dec(char *p, int64_t v) {
    char b[24];
    int i = 0, k = 0;
    do { b[i++] = (char)('0' + v % 10); v /= 10; } while (v > 0);
    while (i > 0) p[k++] = b[--i];
    return k;
}
UNUSED static void out_num(const char *label, int64_t v) { out_s(label); out_dec(v); out_s("\n"); }
UNUSED static void out_sha(const char *label, const uint8_t d[32]) {
    static const char hx[] = "0123456789abcdef";
    char b[64];
    for (int i = 0; i < 32; i++) { b[i*2] = hx[d[i] >> 4]; b[i*2+1] = hx[d[i] & 0xf]; }
    out_s(label); out_raw(b, 64); out_s("\n");
}

/* The report file must not exist yet: it is also what keeps this helper from running twice. */
static int report_begin(const char *level, const char *title) {
    int fd = open(RESULT_PATH, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) return 0;
    g_fd = fd; g_tot = 0;
    out_s("readcheck 1 level "); out_s(level); out_s("\neuid ");
    out_dec(sc6(NR_geteuid, 0, 0, 0, 0, 0, 0));
    out_s("\n== " OG_BODY_NAME " " OG_PICTURE " rate=" OG_RATE_TEXT ": "); out_s(title); out_s(" ==\n");
    return g_fd >= 0;                                  /* without a report nothing is done */
}
static void report_end(void) {
    out_num("== done, bytes written before this line: ", (int64_t)g_tot);
    if (g_fd >= 0) close(g_fd);
    g_fd = -1;
}

/* ---- files */
UNUSED static int64_t read_all(const char *path, uint8_t *buf, uint64_t max_len) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    uint64_t got = 0;
    while (got < max_len) {
        int64_t n = read(fd, buf + got, max_len - got);
        if (n < 0) { close(fd); return -2; }
        if (n == 0) break;
        got += (uint64_t)n;
    }
    uint8_t extra;
    int64_t more = read(fd, &extra, 1);
    close(fd);
    return more < 0 ? -2 : more > 0 ? -3 : (int64_t)got;
}
UNUSED static int write_new(const char *path, const uint8_t *buf, uint64_t len, uint32_t mode) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, (int)mode);
    if (fd < 0) return -1;
    uint64_t pos = 0;
    while (pos < len) {
        int64_t w = write(fd, buf + pos, len - pos);
        if (w <= 0) { close(fd); return -2; }
        pos += (uint64_t)w;
    }
    int f = fsync(fd);
    if (close(fd) != 0 || f != 0) return -3;
    sys_chmod(path, mode);
    return 0;
}
UNUSED static int same(const uint8_t *a, const uint8_t *b, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) if (a[i] != b[i]) return 0;
    return 1;
}
#ifdef OG_BT_MARK_AT
#ifdef OG_BT_LAST_MARK_AT
/* A script of ours, known by its digest with the digits of the program's sum as zeros, wherever they are in it. By its digest, and not beside the
 * one that this helper carries: `look` also goes with that place empty. */
UNUSED static void sha256(const uint8_t *data, uint64_t len, uint8_t out[32]);
UNUSED static int ours_but_the_digits(const uint8_t *s, uint32_t at, const uint8_t want[32]) {
    static uint8_t b[OG_BT_INPLACE_LEN];
    uint8_t sha[32];
    for (uint32_t i = 0; i < OG_BT_INPLACE_LEN; i++) {
        const int hex = (s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f'), digit = i - at < OG_BT_MARK_LEN;
        if (digit && !hex) return 0;
        b[i] = digit ? 0 : s[i];
    }
    sha256(b, OG_BT_INPLACE_LEN, sha);
    return same(sha, want, 32);
}
/* The script with the start line of another build of this program: where it goes now, or in the last sector, where it was until 25-Dec-2026. */
UNUSED static int start_line_of_another(const uint8_t *s) {
    return ours_but_the_digits(s, OG_BT_MARK_AT, OG_BT_ANY_SHA256) || ours_but_the_digits(s, OG_BT_LAST_MARK_AT, OG_BT_LAST_SHA256);
}
#else
/* The script with the start line of another build of this program: every byte is ours but the digits of the program's sum. */
UNUSED static int start_line_of_another(const uint8_t *s) {
    for (uint32_t i = 0; i < OG_BT_INPLACE_LEN; i++) {
        const int hex = (s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f');
        if (i - OG_BT_MARK_AT < OG_BT_MARK_LEN ? !hex : s[i] != OG_BT_INPLACE[i]) return 0;
    }
    return 1;
}
#endif
#endif
UNUSED static int contains(const uint8_t *hay, uint64_t n, const char *needle) {
    uint64_t m = 0;
    while (needle[m]) m++;
    for (uint64_t i = 0; i + m <= n; i++) if (same(hay + i, (const uint8_t *)needle, m)) return 1;
    return 0;
}

/* ---- SHA-256 */
static const uint32_t K256[64] = {
    0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
    0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
    0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
    0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
    0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
    0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
    0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
    0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u
};
static inline uint32_t ror32(uint32_t x, uint32_t n) { return (x >> n) | (x << (32u - n)); }
static void sha256_block(uint32_t h[8], const uint8_t b[64]) {
    uint32_t w[64];
    for (int i = 0; i < 16; i++)
        w[i] = ((uint32_t)b[i*4] << 24) | ((uint32_t)b[i*4+1] << 16) | ((uint32_t)b[i*4+2] << 8) | (uint32_t)b[i*4+3];
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = ror32(w[i-15], 7) ^ ror32(w[i-15], 18) ^ (w[i-15] >> 3);
        uint32_t s1 = ror32(w[i-2], 17) ^ ror32(w[i-2], 19) ^ (w[i-2] >> 10);
        w[i] = w[i-16] + s0 + w[i-7] + s1;
    }
    uint32_t a=h[0],bb=h[1],c=h[2],d=h[3],e=h[4],f=h[5],g=h[6],hh=h[7];
    for (int i = 0; i < 64; i++) {
        uint32_t t1 = hh + (ror32(e, 6) ^ ror32(e, 11) ^ ror32(e, 25)) + ((e & f) ^ ((~e) & g)) + K256[i] + w[i];
        uint32_t t2 = (ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22)) + ((a & bb) ^ (a & c) ^ (bb & c));
        hh = g; g = f; f = e; e = d + t1; d = c; c = bb; bb = a; a = t1 + t2;
    }
    h[0]+=a; h[1]+=bb; h[2]+=c; h[3]+=d; h[4]+=e; h[5]+=f; h[6]+=g; h[7]+=hh;
}
UNUSED static void sha256(const uint8_t *data, uint64_t len, uint8_t out[32]) {
    uint32_t h[8] = { 0x6a09e667u,0xbb67ae85u,0x3c6ef372u,0xa54ff53au,0x510e527fu,0x9b05688cu,0x1f83d9abu,0x5be0cd19u };
    uint64_t off = 0;
    while (off + 64ULL <= len) { sha256_block(h, data + off); off += 64ULL; }
    uint8_t tail[128];
    for (int i = 0; i < 128; i++) tail[i] = 0;
    uint64_t rem = len - off;
    for (uint64_t i = 0; i < rem; i++) tail[i] = data[off + i];
    tail[rem] = 0x80u;
    uint64_t pad_len = (rem < 56ULL) ? 64ULL : 128ULL, bits = len * 8ULL;
    for (int i = 0; i < 8; i++) tail[pad_len - 1u - (uint64_t)i] = (uint8_t)(bits >> (i * 8));
    sha256_block(h, tail);
    if (pad_len == 128ULL) sha256_block(h, tail + 64);
    for (int i = 0; i < 8; i++) {
        out[i*4] = (uint8_t)(h[i] >> 24); out[i*4+1] = (uint8_t)(h[i] >> 16);
        out[i*4+2] = (uint8_t)(h[i] >> 8); out[i*4+3] = (uint8_t)(h[i]);
    }
}
/* 1 if the file has exactly this length and this SHA-256 */
UNUSED static int file_is(const char *path, uint8_t *buf, uint64_t cap, uint64_t len, const uint8_t want[32]) {
    uint8_t got[32];
    if (read_all(path, buf, cap) != (int64_t)len) return 0;
    sha256(buf, len, got);
    return same(got, want, 32);
}

/* ---- the resident program */

/* By the number it left in its lock file, if that is still a program of this name. OpenGate Studio does it by name with
 * busybox, which has not been seen at work on this camera, and older copies leave no number: so both. */
UNUSED static void ask_to_stop(void) {
    uint8_t b[32];
    char p[48] = "/proc/";
    int64_t pid = 0, n = read_all(LOCK_PATH, b, sizeof(b));
    for (int64_t i = 0; i < n && b[i] >= '0' && b[i] <= '9' && pid < 100000000; i++) pid = pid * 10 + (b[i] - '0');
    if (pid > 1) {
        int k = 6 + put_dec(p + 6, pid);
        for (const char *a = "/comm"; *a; a++) p[k++] = *a;
        p[k] = 0;
        if (read_all(p, b, sizeof(b)) == 10 && same(b, (const uint8_t *)"opengated\n", 10)) sc6(NR_kill, pid, 15 /* TERM */, 0, 0, 0, 0);
    }
    (void)system("/bin/busybox killall opengated 2>/dev/null");
}

/* Ask a running copy to stop. It puts the factory picture back first, in photo mode or with the cable in, so this
 * waits for it. 1 = none is running now, 0 = one still is. */
UNUSED static int stop_resident(void) {
    ask_to_stop();
    for (int t = 0; t < 75; t++) {
        usleep(200000u);
        int fd = open(LOCK_PATH, O_WRONLY | O_CREAT, 0600);
        if (fd < 0) continue;
        int64_t rc = sc6(NR_flock, fd, LOCK_EX_NB, 0, 0, 0, 0);
        close(fd);
        if (rc == 0) return 1;
    }
    return 0;
}

/* Wait for `token` in a file the resident program writes, then copy the file into the report.
 * The length of what is in `buf`, or 0 if the token never came. */
UNUSED static int64_t wait_and_copy(const char *path, const char *token, int tenths, uint8_t *buf, uint64_t cap) {
    int64_t n = -1;
    int seen = 0;
    for (int t = 0; t < tenths && !seen; t++) {
        n = read_all(path, buf, cap);
        seen = n > 0 && contains(buf, (uint64_t)n, token);
        if (!seen) usleep(100000u);
    }
    if (n > 0) { out_raw((const char *)buf, (uint64_t)n); if (buf[n-1] != '\n') out_s("\n"); }
    else out_s("(nothing written)\n");
    return seen ? n : 0;
}

#define RUN_HELPER(level, title, body)                                          \
    __attribute__((constructor)) static void helper_ctor(void) {                \
        if (!report_begin(level, title)) return;                                \
        if (am_root()) body(); else out_s("!! ABORT: not root; nothing done\n"); \
        report_end();                                                           \
    }
#endif
