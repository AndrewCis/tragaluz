/* SPDX-License-Identifier: GPL-3.0-or-later
 * status.c - read-only report of the installation and of what the resident program has done since power-on.
 * From OpenGate Studio's status_check.c. */
#include "og_bt_inplace.h"
#include "helper.h"

#ifndef OG_BUF
#define OG_BUF 75000                         /* it has to hold a whole program */
#endif
static uint8_t g_buf[OG_BUF] __attribute__((aligned(16)));

#define NR_openat     56
#define NR_read       63
#define NR_readlinkat 78
#define NR_newfstatat 79
#define O_DIRECT      0x10000        /* arm64: straight from the flash, not through the kernel's memory */
#define NR_syslog     116
#define NR_munmap     215
#define NR_mmap       222

static int64_t sys_open(const char *path, int flags) { return sc6(NR_openat, AT_FDCWD, (int64_t)path, flags, 0, 0, 0); }

/* Only ENOENT from the original open proves absence. Other failures include an
 * incomplete read or an oversized file. Never retry an open just to infer errno. */
static int64_t observe(const char *path, int section) {
    int64_t fd = sys_open(path, O_RDONLY);
    if (fd == -2) { out_s(section ? "(not there)\n" : ": absent\n"); return -1; }
    uint64_t size = 0;
    int64_t rc = fd;
    const char *what = "open rc=";
    if (fd >= 0) {
        what = "read rc=";
        while (size < sizeof(g_buf)) {
            rc = read((int)fd, g_buf + size, sizeof(g_buf) - size);
            if (rc <= 0) break;
            size += (uint64_t)rc;
        }
        if (size == sizeof(g_buf)) {
            uint8_t extra;
            rc = read((int)fd, &extra, 1);
            if (rc > 0) what = "exceeds limit, extra bytes read=";
        }
        close((int)fd);
        if (rc == 0) return (int64_t)size;
    }
    out_s(section ? "UNREADABLE " : ": UNREADABLE ");
    out_num(what, rc);
    return -1;
}

static void show(const char *path) {
    out_s("--- "); out_s(path); out_s(" ---\n");
    int64_t n = observe(path, 1);
    if (n < 0) return;
    out_raw((const char *)g_buf, (uint64_t)n);
    if (n == 0 || g_buf[n-1] != '\n') out_s("\n");
}
static void presence(const char *path) {
    out_s(path);
    int64_t n = observe(path, 0);
    if (n < 0) return;
    out_num(": present, bytes=", n);
    if (n > 0) { uint8_t d[32]; sha256(g_buf, (uint64_t)n, d); out_sha("  sha256=", d); }
}

static void can_open(const char *path) {
    int64_t fd = sys_open(path, O_RDONLY);
    out_s(path);
    if (fd >= 0) { out_s(": there\n"); close((int)fd); }
    else if (fd == -2) out_s(": not there\n");
    else out_num(": UNREADABLE open rc=", fd);
}

/* How the installer could read the flash back on this camera. Opens, looks and reads; writes nothing. */
static void try_open(const char *label, const char *path, int flags) {
    int64_t fd = sys_open(path, flags);
    out_num(label, fd < 0 ? fd : 0);
    if (fd >= 0) close((int)fd);
}
static void read_back(int64_t n, const uint8_t first_sha[32], int known) {
    out_s("--- reading the flash back (0 = it can be opened, below 0 = -errno) ---\n");
    try_open("/proc/sys/vm: ", "/proc/sys/vm", O_RDONLY);
    try_open("drop_caches for reading: ", "/proc/sys/vm/drop_caches", O_RDONLY);
    try_open("drop_caches for writing: ", "/proc/sys/vm/drop_caches", O_WRONLY);
    static uint32_t st[64];                                             /* static: no call to clear it */
    int64_t rc = sc6(NR_newfstatat, AT_FDCWD, (int64_t)"/proc/sys/vm/drop_caches", (int64_t)st, 0, 0, 0);
    out_num("drop_caches stat: ", rc);
    if (rc == 0) out_num("drop_caches permission bits: ", st[4] & 0777u);
    /* Compare against the very read whose digest we reported, not a second
     * buffered read which may already differ from the one we classified. */
    uint8_t *at = (uint8_t *)(((uintptr_t)g_buf + 8192u + 4095u) & ~(uintptr_t)4095u);      /* such a read wants whole, aligned blocks */
    int64_t fd = sys_open("/usr/bin/startBTCore.sh", O_RDONLY | O_DIRECT), got = fd;
    if (fd >= 0) { got = sc6(NR_read, fd, (int64_t)at, 4096, 0, 0, 0); close((int)fd); }
    out_num("startBTCore.sh straight from the flash, bytes: ", got);
    uint8_t direct_sha[32];
    int matches = 0;
    if (n > 0 && got == n && got <= 4096) {
        sha256(at, (uint64_t)got, direct_sha);
        matches = same(first_sha, direct_sha, 32);
    }
    out_num("the same as the normal read: ", matches);
    out_s(known && matches ? "SCRIPT_VERIFIED=YES\n" : "SCRIPT_VERIFIED=NO\n");
}

/* What a process has open. pid 0: the camera application, in which this helper runs. */
static void open_files(const char *label, int64_t pid) {
    out_s("--- "); out_s(label); out_s(" ---\n");
    int any = 0;
    for (int fd = 0; fd < 512; fd++) {
        char p[64], to[160];
        int k = 0;
        const char *a = "/proc/";
        while (*a) p[k++] = *a++;
        if (pid == 0) { a = "self"; while (*a) p[k++] = *a++; } else k += put_dec(p + k, pid);
        a = "/fd/";
        while (*a) p[k++] = *a++;
        k += put_dec(p + k, fd);
        p[k] = 0;
        int64_t n = sc6(NR_readlinkat, AT_FDCWD, (int64_t)p, (int64_t)to, sizeof(to), 0, 0);
        if (n <= 0) continue;
        any = 1;
        out_dec(fd); out_s(" "); out_raw(to, (uint64_t)n); out_s("\n");
    }
    if (!any) out_s("(none, or not running)\n");
}
static int64_t resident_pid(void) {
    int64_t n = read_all("/tmp_wbshd/opengated_status.txt", g_buf, sizeof(g_buf)), v = 0;
    for (int64_t i = 0; i + 5 < n; i++)
        if (same(g_buf + i, (const uint8_t *)" pid=", 5)) {
            for (i += 5; i < n && g_buf[i] >= '0' && g_buf[i] <= '9' && v < 1000000; i++) v = v * 10 + (g_buf[i] - '0');
            return v;
        }
    return 0;
}

/* Which start script has run since the battery went in, by what they leave in RAM: both leave the factory's log, and the one with the
 * start line leaves a file of its own as well (tools/start_script.py). Bluetooth can start again without the battery, so a start
 * line just written may have run already: the installer leaves a note in RAM when it writes one, and that note goes with the battery.
 * And whether the Bluetooth program that either script starts is running. Until 23-Dec-2026 this took the log for a sign of the factory
 * script alone, which it is not since the start line fits in one sector (found by Gemini Neon). */
static void there(const char *label, const char *path) {
    const int64_t fd = sys_open(path, O_RDONLY);
    if (fd >= 0) close((int)fd);
    out_s(label);
    out_s(fd >= 0 ? "1\n" : fd == -2 ? "0\n" : "UNREADABLE\n");
}
static void which_script_ran(void) {
    there("a start-up script has run since the battery went in: ", "/tmp_bt/startBTCore.sh.log");
    there("the one with the start line has run since then: ", "/tmp_bt/o");
    there("the start line was written after the battery went in: ", "/tmp_wbshd/og_line_written");
    /* Every process there is, whatever its number: it looked at the first 3000 only until 23-Dec-2026. */
    int found = 0;
    static uint8_t d[4096] __attribute__((aligned(8)));
    int64_t n, dir = sys_open("/proc", 0x4000 /* O_DIRECTORY */);
    while (dir >= 0 && !found && (n = sc6(61 /* getdents64 */, dir, (int64_t)d, sizeof(d), 0, 0, 0)) > 0)
        for (int64_t at = 0; at < n && !found; at += d[at + 16] | d[at + 17] << 8) {
            const char *who = (const char *)d + at + 19;
            char p[32] = "/proc/", name[16];
            int k = 6, pid = 0;
            for (; *who >= '0' && *who <= '9' && k < 20; who++) { pid = pid * 10 + *who - '0'; p[k++] = *who; }
            if (*who || !pid) continue;
            for (const char *a = "/comm"; *a; a++) p[k++] = *a;
            p[k] = 0;
            if (read_all(p, (uint8_t *)name, sizeof(name)) == 11 && same((const uint8_t *)name, (const uint8_t *)"bsa_server\n", 11)) found = pid;
        }
    if (dir >= 0) close((int)dir);
    out_num("the Bluetooth program is running: ", found > 0);
    if (found) out_num("its process number: ", found);
}

/* The kernel's log: what this start has written, and the fixed place in memory where the kernel keeps it
 * (klog.addr and klog.size on its command line), which may still hold the end of the start before this one. */
#define KLOG_PHYS 0x400040000LL
#define KLOG_SIZE 0x40000
static void kernel_log(void) {
    int64_t n = sc6(NR_syslog, 3, (int64_t)g_buf, sizeof(g_buf), 0, 0, 0);
    out_num("--- kernel log, bytes=", n);
    if (n > 0) { out_raw((const char *)g_buf, (uint64_t)n); out_s("\n"); }
    int fd = open("/dev/mem", O_RDONLY);
    if (fd < 0) { out_s("log memory: not readable\n"); return; }
    int64_t at = sc6(NR_mmap, 0, KLOG_SIZE, 1 /* read */, 1 /* shared */, fd, KLOG_PHYS);
    close(fd);
    if (at < 0 && at > -4096) { out_num("log memory: not mapped, ", at); return; }
    out_num("== raw klog ", KLOG_SIZE);
    for (uint32_t o = 0; o < KLOG_SIZE; o += 4096) {                     /* whole aligned words: right for any kind of memory */
        for (uint32_t i = 0; i < 1024; i++) ((uint32_t *)(void *)g_buf)[i] = ((volatile uint32_t *)at)[o / 4 + i];
        out_raw((const char *)g_buf, 4096);
    }
    out_s("\n== end raw\n");
    sc6(NR_munmap, at, KLOG_SIZE, 0, 0, 0, 0);
}

static void body(void) {
    out_s("startBTCore.sh");
    int64_t n = observe("/usr/bin/startBTCore.sh", 0);
    uint8_t d[32];
    if (n > 0) sha256(g_buf, (uint64_t)n, d);
    int stock = n == (int64_t)OG_BT_STOCK_SIZE && same(d, OG_BT_STOCK_SHA256, 32);
    int modified = n == (int64_t)OG_BT_STOCK_SIZE && same(d, OG_BT_INPLACE_SHA256, 32);
    int other = !modified && n == (int64_t)OG_BT_STOCK_SIZE && start_line_of_another(g_buf);
    if (n >= 0) out_s(stock ? ": FACTORY\n" : modified ? ": WITH THE START LINE\n" : other ? ": WITH THE START LINE OF ANOTHER VERSION\n" : ": UNKNOWN\n");
    if (n > 0) out_sha("  sha256=", d);
    presence("/setting/opengated");
    presence("/tmp_wbshd/opengated");
    presence("/setting/startBTCore.sh.stock");
    presence("/setting/og_attempt.1");
    presence("/setting/og_attempt.2");
    presence("/setting/og_attempt.3");
    presence("/setting/og_nocard.1");
    presence("/setting/og_nocard.2");
    presence("/setting/og_start.1");
    presence("/setting/og_start.2");
    presence("/tmp_wbshd/opengated.boot.claim");
    can_open("/bin/busybox");
    read_back(n, d, stock || modified || other);
    which_script_ran();
    show(LOCK_PATH);
    show("/setting/opengated_boot.txt");
    show("/tmp_wbshd/opengated_boot.txt");
    show("/tmp_wbshd/opengated_status.txt");
    show("/tmp_wbshd/opengated_events.txt");
    show("/tmp_wbshd/card_probe.log");
    show("/proc/mounts");
    open_files("open in the camera application", 0);
    int64_t pid = resident_pid();
    if (pid > 0) open_files("open in the resident program", pid);
    kernel_log();
    out_s("OUTCOME: STATUS_CHECK_DONE\n");
}
RUN_HELPER("95", "status, reads only", body)
