/* SPDX-License-Identifier: GPL-3.0-or-later
 * status_ram.c - read-only report: is the camera's start-up as the factory left it, and what has the program done since it was loaded.
 * It reads nothing else: neither the kernel's log nor any list of the camera's files. From OpenGate Studio's status_check.c. */
#include "helper.h"

static uint8_t g_buf[100000] __attribute__((aligned(16)));      /* the program has 94,688 bytes, and what it writes, less than 25,000 */

#define NR_openat 56

static int64_t get(const char *path) {
    int fd = (int)sc6(NR_openat, AT_FDCWD, (int64_t)path, O_RDONLY, 0, 0, 0);      /* the C library's open says -1 for any reason */
    if (fd == -2) { out_s("(not there)\n"); return -1; }                 /* only this answer proves that a file is absent */
    if (fd < 0) { out_num("UNREADABLE open rc=", fd); return -1; }
    int64_t n = 0, got = 0;
    while (n < (int64_t)sizeof(g_buf) && (got = read(fd, g_buf + n, sizeof(g_buf) - (uint64_t)n)) > 0) n += got;
    close(fd);
    if (got < 0) { out_num("UNREADABLE read rc=", got); return -1; }
    return n;
}
static void show(const char *path) {
    out_s("--- "); out_s(path); out_s(" ---\n");
    int64_t n = get(path);
    if (n < 0) return;
    out_raw((const char *)g_buf, (uint64_t)n);
    if (n == 0 || g_buf[n - 1] != '\n') out_s("\n");
}
static void body(void) {
    uint8_t d[32];
    out_s("start-up script: ");
    int64_t n = get("/usr/bin/startBTCore.sh");
    if (n >= 0) {
        sha256(g_buf, (uint64_t)n, d);
        out_s(n == (int64_t)OG_BT_STOCK_SIZE && same(d, OG_BT_STOCK_SHA256, 32) ? "FACTORY\n" : "NOT THE FACTORY ONE\n");
    }
    out_s("installed program: ");
    n = get("/setting/opengated");
    if (n >= 0) out_num("THERE, bytes=", n);
    out_s("program in RAM: ");
    n = get("/tmp_wbshd/opengated");
    if (n >= 0) {
        sha256(g_buf, (uint64_t)n, d);
        out_num("there, bytes=", n);
        out_sha("  sha256=", d);
    }
    show("/tmp_wbshd/opengated_status.txt");
    show("/tmp_wbshd/opengated_events.txt");
    out_s("OUTCOME: STATUS_CHECK_DONE\n");
}
RUN_HELPER("95", "status, reads only", body)
