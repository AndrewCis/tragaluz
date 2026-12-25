/* SPDX-License-Identifier: GPL-3.0-or-later
 * ramhelper.c - the helpers that only use the RAM disk: nothing is written to the camera's flash.
 *   -DRAM_TEST : start the resident program, the very bytes `install` would flash, from the RAM disk
 *   none of them : read-only compatibility check
 * From OpenGate Studio's ramtest.c, compat.c and probe.c. */
#include "helper.h"
#ifdef RAM_TEST
#include "og_payload_lean.h"
#else
#include "og_payload.h"
#endif
#ifdef OG_DAEMON_LEN
#include "program.h"
#endif

#define RAM_DAEMON     "/tmp_wbshd/opengated"
#define RAM_DAEMON_TMP "/tmp_wbshd/opengated.tmp"
#define STATUS_PATH    "/tmp_wbshd/opengated_status.txt"
#define EVENTS_PATH    "/tmp_wbshd/opengated_events.txt"
#define COMPAT_PATH    "/tmp_wbshd/opengated_compat.txt"
#define PROBE_PATH     "/tmp_wbshd/opengated_probe.txt"

#define DEFECTS_PATH   "/tmp_wbshd/opengated_defects.txt"
#define DEFECTS_RAW    "/tmp_wbshd/opengated_defects.bin"
#define TEMP_PATH      "/tmp_wbshd/opengated_temp.txt"
#define TEMP_RAW       "/tmp_wbshd/opengated_temp.bin"
#define SENSOR_PATH    "/tmp_wbshd/opengated_sensor.txt"
#define SENSOR_RAW     "/tmp_wbshd/opengated_sensor.bin"
#define TABLES_PATH    "/tmp_wbshd/opengated_tables.txt"
#define TABLES_RAW     "/tmp_wbshd/opengated_tables.bin"
#define LOG_PATH       "/tmp_wbshd/opengated_log.txt"
#define LOG_RAW        "/tmp_wbshd/opengated_log.bin"
#define WATCH_PATH     "/tmp_wbshd/opengated_watch.txt"
#define SIDE_NAME      "og_side"
#define SIDE_DAEMON    "/tmp_wbshd/" SIDE_NAME
#define SIDE_DAEMON_TMP "/tmp_wbshd/" SIDE_NAME ".tmp"
#define SIDE_LOCK      "/tmp_wbshd/" SIDE_NAME ".lock"
#define SIDE_PATH      "/tmp_wbshd/" SIDE_NAME "_watch.txt"

#if defined(OG_DAEMON_LEN) && OG_DAEMON_LEN >= 75000u   /* it is read back whole, with room to see that it does not go on */
static uint8_t g_buf[OG_DAEMON_LEN + 1000u];
#else
static uint8_t g_buf[75000];
#endif


static int put_on_ram_disk(void) {
    if (!program_ready()) { out_s("!! ABORT: the program inside this helper is damaged. Nothing was changed\n"); return 0; }
    if (!stop_resident()) {
        out_s("!! ABORT: a copy that is already running did not stop. Nothing was changed. Take the battery out for 10 s and try again.\n");
        return 0;
    }
    sys_unlink(RAM_DAEMON);
    sys_unlink(RAM_DAEMON_TMP);
    if (write_new(RAM_DAEMON_TMP, OG_DAEMON, OG_DAEMON_LEN, 0755) != 0 || rename(RAM_DAEMON_TMP, RAM_DAEMON) != 0 ||
        !file_is(RAM_DAEMON, g_buf, sizeof(g_buf), OG_DAEMON_LEN, OG_DAEMON_SHA256)) {
        sys_unlink(RAM_DAEMON_TMP);
        sys_unlink(RAM_DAEMON);
        out_s("!! ABORT: could not put the program on the RAM disk\n");
        return 0;
    }
    out_num("program on the RAM disk, bytes=", OG_DAEMON_LEN);
    out_sha("program sha256=", OG_DAEMON_SHA256);
    return 1;
}

#ifdef RAM_TEST
static void body(void) {
    if (!put_on_ram_disk()) return;
    sys_unlink(STATUS_PATH);
    sys_unlink(EVENTS_PATH);
    out_num("start rc=", system(RAM_DAEMON " --ram-test </dev/null >/dev/null 2>&1 &"));
    if (wait_and_copy(STATUS_PATH, "note=", 150, g_buf, sizeof(g_buf)))
        out_s("OUTCOME: RAMTEST_LAUNCHED\n");
    else
        out_s("!! the program did not report within 15 s\n");
}
RUN_HELPER("94", "RAM test, nothing written to the flash", body)
#else
static void body(void) {
    if (!put_on_ram_disk()) return;
    sys_unlink(COMPAT_PATH);
    out_num("start rc=", system(RAM_DAEMON " --compat-check </dev/null >/dev/null 2>&1 &"));
    if (wait_and_copy(COMPAT_PATH, "COMPAT_CHECK_DONE", 300, g_buf, sizeof(g_buf))) out_s("OUTCOME: COMPAT_DONE\n");
    else out_s("!! the check did not finish within 30 s\n");
    sys_unlink(RAM_DAEMON);
}
RUN_HELPER("91", "compatibility check, reads only", body)
#endif
