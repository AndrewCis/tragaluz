/* SPDX-License-Identifier: GPL-3.0-or-later
 * opengated.c - resident open-gate program for a Sony ZV-E1, firmware 2.02, NTSC: 4224 x 2816 at 23.98p.
 *
 * It is started at every power-on from /usr/bin/startBTCore.sh and always starts with the camera at factory
 * 16:9. Holding the toggle button (C1) for 1.5 s in PHOTO mode applies open gate; holding it again puts the
 * factory state back. No file of Sony's programs is changed: every picture change is made in memory only.
 *
 * Origin. The hardware layer (memory transfers, key reading, on-screen text, tally lamp, card look-up) is
 * OpenGate Studio's persistent/common/opengated.c, itself derived from ImweBa/fx3a-open-gate V8; the
 * 4224 x 2816 tables are ArcaneLantern's. See NOTICE.md. The main loop, the apply engine (og_engine.c) and
 * the start-up rules around them were rewritten for this project; the author's notes lists what and why.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <dirent.h>
#include <dlfcn.h>
#include <signal.h>
#include <time.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <spawn.h>

#include "body_config.h"
#include "og_engine.h"
#include "og_safety.h"
#include "og_rules.h"

/* The frame of a text that says something went wrong. The picture of menus takes red, green, blue and how much covers, four bits each, as
 * the owner saw on 22-Dec-2026: the first one, from OpenGate Studio, says "covers nothing", and there is no frame. The rest keep it, unchanged. */
#define OG_BAD_COLOR 0xfa0fu

/* What the 29.97p tables say otherwise in body_config.h. */
#ifndef OG_ON_SCREEN
#define OG_ON_SCREEN   "OPEN GATE 4224X2816"
#define OG_RECORD_TEXT "0x8c0"
#endif

enum { DOM_CP = 0, DOM_AVCAM = 2, DOM_LIBMPR = 3 };   /* as in og_sites.h */

/*@DEFS@*/
#define OG_POLL_US         100000u   /* one turn of the main loop */
#define OG_LOCK_PATH       "/tmp_wbshd/opengated.lock"
#define OG_STATUS_PATH     "/tmp_wbshd/opengated_status.txt"
#define OG_EVENTS_PATH     "/tmp_wbshd/opengated_events.txt"
#define OG_EVENTS_MAX      24000L
#define OG_BOOT_PATH       "/setting/opengated_boot.txt"
#define OG_BOOT_PATH_RAM   "/tmp_wbshd/opengated_boot.txt"
#define OG_SELFCHECK_PATH  "/tmp_wbshd/opengated_selfcheck.txt"
#define OG_COMPAT_PATH     "/tmp_wbshd/opengated_compat.txt"
#define OG_PROBE_PATH      "/tmp_wbshd/opengated_probe.txt"
#define OG_DEFECTS_PATH    "/tmp_wbshd/opengated_defects.txt"
#define OG_DEFECTS_RAW     "/tmp_wbshd/opengated_defects.bin"

/*@TYPES@*/
static struct og_rules g_rules;
static int             g_ram_test = 0;
static int             g_last_rc = 0;
static uint32_t        g_on_count = 0, g_off_count = 0, g_fail_count = 0;

static volatile sig_atomic_t g_stop = 0;
static void stop_signal(int sig) { (void)sig; g_stop = 1; }
static int             g_from_boot = 0;
static int             g_gone = 0;           /* its file is no longer on /setting: nothing more is written there (look_for_self) */

/* Each is used once, in main. Without this the compiler stopped folding them into main once look_for_self came in, and the program
 * grew by 700 bytes for nothing: the installer, which carries it, has to fit in one transfer over USB. */
static int read_toggle_pressed(int fd_mem, struct og_im *im) __attribute__((always_inline));
static int card_says_off(void) __attribute__((always_inline));
static int change_state(struct og_libs *libs, struct og_im *im, int on, uint32_t mode, const char *why, struct og_report *r) __attribute__((always_inline));
static void say_result(struct og_libs *libs, struct og_im *im, int fd_im_ro, int on, int rc) __attribute__((always_inline));
static int coprocessor_reset(struct og_libs *libs, struct og_im *im) __attribute__((always_inline));

/*@FILES@*/
/*@HW@*/
/* ------------------------------------------------------------------ the engine's view of the camera's memory */

/* Up to 4 KB of the coprocessor's memory in one copy, within one of its pages: only to read, as the memory watch has done with this same table on the
 * camera since 22-Dec-2026. 0: not taken, and then it is read 64 bytes at a time as always. */
static int page_read(struct og_ctx *ctx, uint32_t at, uint8_t *out, uint32_t len) {
    const uint32_t line = at & ~63u, skip = at - line, size = (skip + len + 63u) & ~63u;
    if ((ctx->dmm_phys & 0xfffu) || (line & 0xfffu) + size > 0x1000u || size > OG_DMM_BUF_SIZE) return 0;
    if (og_sen_dma_transfer(ctx->libs, 0, (uint64_t)line, ctx->dmm_phys, size) != 0) return 0;
    memcpy(out, ctx->dmm_map + skip, len);
    return 1;
}
/* Whole lines: 64 bytes in each copy, as cp_write() does, without its look at what is going to be written over. The engine has just read them. */
static int lines_out(struct og_ctx *ctx, uint32_t at, const uint8_t *data, uint32_t len) {
    ctx->cp_cache_valid = 0;
    for (uint32_t done = 0; done < len; done += OG_DMA_LINE) {
        memcpy(ctx->dmm_map, data + done, OG_DMA_LINE);
        if (og_sen_dma_transfer(ctx->libs, 1, ctx->dmm_phys, (uint64_t)at + done, OG_DMA_LINE) != 0) return OG_ERR_IO;
    }
    return OG_OK;
}
static int mem_read(void *vctx, uint8_t dom, uint32_t addr, uint8_t *out, uint32_t len) {
    struct og_ctx *ctx = (struct og_ctx *)vctx;
    if (dom == DOM_CP && len >= OG_DMA_LINE) {                                /* whole lines, as they are now: never what cp_read() keeps of the last one */
        if (page_read(ctx, addr, out, len)) return OG_OK;
        ctx->cp_cache_valid = 0;
    }
    if (dom == DOM_CP) return cp_read(ctx, addr, out, len);
    if (dom == DOM_AVCAM)
        return pread(ctx->fd_mem, out, len, (off_t)(OG_AVCAM_PHYS_BASE + addr)) == (ssize_t)len ? OG_OK : OG_ERR_IO;
    if (dom == DOM_LIBMPR)
        return pread(ctx->fd_im_mem, out, len, (off_t)(ctx->im->libmpr_base + addr)) == (ssize_t)len ? OG_OK : OG_ERR_IO;
    return OG_ERR_IO;
}

static int mem_write(void *vctx, uint8_t dom, uint32_t addr, const uint8_t *data, uint32_t len) {
    struct og_ctx *ctx = (struct og_ctx *)vctx;
    if (dom == DOM_CP && !(addr & (OG_DMA_LINE - 1u)) && len && !(len & (OG_DMA_LINE - 1u))) return lines_out(ctx, addr, data, len);
    if (dom == DOM_CP) return cp_write(ctx, addr, data, len);
    if (dom == DOM_AVCAM) {
        uint64_t start = OG_AVCAM_PHYS_BASE + (uint64_t)addr;
        uint64_t page = start & ~(OG_PAGE_SIZE - 1ULL);
        uint64_t map_len = ((start + (uint64_t)len + OG_PAGE_SIZE - 1ULL) & ~(OG_PAGE_SIZE - 1ULL)) - page;
        /* One of the places is an instruction of the driver, which runs at OG_AVCAM_KVA + its place. This camera's instruction cache is VIPT: cleaned
         * through an address of another colour, the old instruction could stay in it. So the page goes at an address with the same last 16 bits as the
         * driver's, more than what any way of these caches takes, inside a piece of address space reserved for it. */
        const uintptr_t colour = 0x10000u;
        uint8_t *room = mmap(NULL, map_len + colour, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (room == MAP_FAILED) return OG_ERR_MMAP;
        void *m = room + (((uintptr_t)(OG_AVCAM_KVA + (page - OG_AVCAM_PHYS_BASE)) - (uintptr_t)room) & (colour - 1u));
        if (mmap(m, map_len, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED, ctx->fd_mem, (off_t)page) != m) { munmap(room, map_len + colour); return OG_ERR_MMAP; }
        memcpy((uint8_t *)m + (start - page), data, len);
        __asm__ volatile("dsb ish" ::: "memory");
        for (uintptr_t at = ((uintptr_t)m + (start - page)) & ~15UL; at < (uintptr_t)m + (start - page) + len; at += 16u)
            __asm__ volatile("dc cvau, %0\n dsb ish\n ic ivau, %0" :: "r"(at) : "memory");      /* no cache has lines shorter than 16 bytes */
        __asm__ volatile("dsb ish\n isb" ::: "memory");
        munmap(room, map_len + colour);
        return OG_OK;
    }
    if (dom == DOM_LIBMPR)
        return pwrite(ctx->fd_im_mem, data, len, (off_t)(ctx->im->libmpr_base + addr)) == (ssize_t)len ? OG_OK : OG_ERR_IO;
    return OG_ERR_IO;
}

/* A change is made in one mode from its first write to its last: photo mode, or USB for a put back before stopping (og_rules.c). */
#define OG_LATE_MS     400       /* a turn of the loop takes 100 ms. A change takes seconds, and the lamp and the text too */
#define OG_LOOK_TRIES  5         /* a look that cannot be done is repeated once a second; after this many, take it as gone */
static uint32_t g_change_mode = 0xffffffffu;
static int mem_in_movie(void *vctx) {
    struct og_ctx *ctx = (struct og_ctx *)vctx;
    uint32_t sysmode = OG_SYSMODE_MOVIE;
    if (im_read_u32(ctx->fd_im_mem, ctx->im->appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) != 0) return 1;
    return sysmode == OG_SYSMODE_MOVIE || sysmode != g_change_mode;
}

static struct og_io io_of(struct og_ctx *ctx) {
    struct og_io io = { ctx, mem_read, mem_write, mem_in_movie, NULL };
    return io;
}

/* The same question in the middle of movie mode, where og_engine_aside() works: only whether the mode is still the one it began in. */
static int mem_mode_left(void *vctx) {
    struct og_ctx *ctx = (struct og_ctx *)vctx;
    uint32_t sysmode = 0;
    return im_read_u32(ctx->fd_im_mem, ctx->im->appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) != 0 || sysmode != g_change_mode;
}
static uint32_t g_text_mode = OG_MODE_PHOTO;           /* the mode the text on the screen belongs to: it goes when that mode is left */
static int text_is_late(uint32_t mode);
#define OG_PILL_OFF(mode) text_is_late(mode)
/* The version to be published: texts for somebody who reads Spanish and for somebody who reads English, with the letters that there are. */
#define OG_TEXT_NO    "ERROR"
#define OG_TEXT_BATT  "BATERIA OUT 10 S"
#define OG_TEXT_STOP  "NO REC - FOTO MODE"
#define OG_TEXT_PHOTO "FOTO MODE"
#define OG_TEXT_BACK  "FOTO MODE"
/* The button in photo mode while the camera still has the picture of movie mode in use: "FOTO MODE" would say to go where one is. */
#define OG_TEXT_STUCK "SAL DE FOTO + REGRESA"

/*@OSD@*/
/* ------------------------------------------------------------------ what happened, on the RAM disk only */

static long long now_ms(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0) return 0;
    return (long long)t.tv_sec * 1000LL + (long long)t.tv_nsec / 1000000LL;
}

__attribute__((format(printf, 1, 2)))
static void event(const char *fmt, ...) {
    struct stat st;
    if (stat(OG_EVENTS_PATH, &st) == 0 && st.st_size > OG_EVENTS_MAX) return;
    FILE *fp = fopen(OG_EVENTS_PATH, "a");
    if (!fp) return;
    va_list ap;
    fprintf(fp, "[%lld ms] ", now_ms());
    va_start(ap, fmt);
    vfprintf(fp, fmt, ap);
    va_end(ap);
    fputc('\n', fp);
    fclose(fp);
}

/* ------------------------------------------------------------------ uninstalled while it slept inside a memory image */

/* The camera may one day wake from a memory image saved while this program ran, after the program was uninstalled. The program is
 * then alive again, and the kernel still holds the file it was started from, its name and where it was on the flash: asking for
 * the path says nothing. A listing of /setting reads the folder itself, and Sony reads that again from the flash when it wakes
 * (invalidate cnflasha2; and BusPower empties the file memory). If this program is not in it two looks in a row, while a file the
 * camera always has is, it was taken away: it puts the factory state back, if it has to, and goes, and from then on it writes
 * nothing more to the flash. Started from startBTCore.sh it counts as seen there from the start: the start line has just read its
 * file. Otherwise only once a listing has shown it. In a RAM test it is not installed, and only notes what it saw the first time. Its own file is never opened
 * for this, and the camera mounts /setting with noatime. */
#define OG_SETTING_DIR   "/setting"
#define OG_SELF_NAME     "opengated"
#define OG_ALWAYS_NAME   "cxd90057.dtb"       /* the board description: the kernel is started with it */
#define OG_LIST_EVERY    20u
#define OG_LIST_TIMES    2

/* 1 = there; 0 = not there, the folder read to its end and the camera's own file in it; -1 = cannot tell. */
static int on_setting(void) {
    DIR *d = opendir(OG_SETTING_DIR);
    if (!d) return -1;
    int self = 0, always = 0;
    struct dirent *e;
    errno = 0;
    while ((e = readdir(d)) != NULL) {
        if (strcmp(e->d_name, OG_SELF_NAME) == 0) self = 1;
        else if (strcmp(e->d_name, OG_ALWAYS_NAME) == 0) always = 1;
    }
    int err = errno;
    closedir(d);
    return err || !always ? -1 : self;
}

#define OG_LOOK_AGAIN_US 300000u           /* not there, right before a write: once more, this much later, before it is believed */
static int g_seen = 0, g_missing = 0;

/* One look. As on_setting(); and two in a row that do not find it, once it has been seen there, and it stops. */
static int look_once(void) {
    static int told = 0;
    int r = on_setting();
    if (r >= 0 && !told) {
        told = 1;
        event("listing of /setting read, this program %s", r ? "in it" : "not in it");
    }
    if (g_ram_test) return r;                  /* not installed: it only says what it sees */
    if (r == 1) {
        g_seen = 1;
        g_missing = 0;
    } else if (r == 0 && g_seen && ++g_missing >= OG_LIST_TIMES) {
        g_gone = 1;
        g_stop = 1;
        g_rules.cfg = NULL;                    /* no crash note is written or taken away from here on */
        g_rules.noted = 0;
        event("no longer in the listing of /setting: it stops, writing nothing more there");
    }
    return r;
}

/* Every twentieth nap: every 2 s in the main loop, 4 s while it waits for the camera, 10 s while the camera application is away. */
static void look_for_self(void) {
    static unsigned naps = 0;
    if (g_gone || (!g_from_boot && !g_ram_test) || naps++ % OG_LIST_EVERY) return;
    (void)look_once();
}

/* Right before anything is written to /setting, a look then and there: the looks every 2 s leave seconds in between, and waking
 * from a memory image the program may be anywhere, even before its first look (review of 20-dic, H2). 0: it has gone, write
 * nothing. When the listing cannot be read, it writes, as it did before these looks. */
static int still_here(void) {
    if (g_gone) return 0;
    if (!g_from_boot) return 1;                /* a RAM test writes only to the RAM disk */
    for (;;) {
        int r = look_once();
        if (g_gone) return 0;
        if (r != 0 || !g_seen) return 1;
        usleep(OG_LOOK_AGAIN_US);
    }
}

/* Every loop that waits sleeps here: a look, then the nap. */
__attribute__((noinline)) static void nap(useconds_t us) {
    look_for_self();
    usleep(us);
}

static void planes_event(const char *when, const struct og_io *io) {
    struct og_planes p;
    int rc = og_engine_planes(io, &p);
    event("planes %s: rc=%d in_use: factory=%u large=%u other=%u | idle: factory=%u large=%u | raw_in_use=%d",
          when, rc, p.live_stock, p.live_big, p.live_other, p.idle_stock, p.idle_big, p.raw_live);
}

/* Let go of everything the parent handed down. In a RAM test the parent is the camera application itself (the USB helper
 * is loaded inside it): without this the program would keep the application's open devices, USB included, for as long as
 * it lives, and run at that thread's priority. On 2026-12-18 the camera restarted when the cable was plugged in again
 * with such a copy running. Started from startBTCore.sh there is little to let go of; the two starts are now alike. */
static char g_handed[1500];
static int  g_handed_n = 0, g_handed_sched = 0, g_handed_nice = 0;
static void leave_parent(void) {
    size_t used = 0;
    for (int fd = 3; fd < 1024; fd++) {
        char p[40], to[100];
        snprintf(p, sizeof(p), "/proc/self/fd/%d", fd);
        ssize_t n = readlink(p, to, sizeof(to) - 1);
        if (close(fd) != 0) continue;
        g_handed_n++;
        to[n > 0 ? n : 0] = '\0';
        int w = snprintf(g_handed + used, sizeof(g_handed) - used, " %d=%s", fd, to);
        if (w > 0 && used + (size_t)w < sizeof(g_handed)) used += (size_t)w;
        else g_handed[used] = '\0';
    }
    g_handed_sched = sched_getscheduler(0);
    if (g_handed_sched != SCHED_OTHER) {
        struct sched_param sp;
        memset(&sp, 0, sizeof(sp));
        (void)sched_setscheduler(0, SCHED_OTHER, &sp);
    }
    g_handed_nice = getpriority(PRIO_PROCESS, 0);
    if (g_handed_nice != 0) (void)setpriority(PRIO_PROCESS, 0, 0);
    (void)chdir("/");
}

static void write_status_file(const struct og_im *im, uint32_t sysmode, int key_down, const char *note) {
    char tmp[128];
    snprintf(tmp, sizeof(tmp), "%s.tmp", OG_STATUS_PATH);
    FILE *fp = fopen(tmp, "w");
    if (!fp) return;
    fprintf(fp,
        "body=%s picture=%s rate=%s ram_test=%d pid=%d im_pid=%d\n"
        "open_gate=%d clean_pending=%d raw_pending=%d inert=%d last_rc=%d on=%u off=%u failed=%u\n"
        "sysmode=%u key=0x%x key_count=%d key_down=%d\n"
        "shared_parts=%s\n"
        "note=%s\n",
        OG_BODY_NAME, OG_PICTURE, OG_RATE_TEXT, g_ram_test, (int)getpid(), im->pid,
        g_rules.on, g_rules.clean_pending, g_rules.raw_pending, g_rules.inert, g_last_rc,
        g_on_count, g_off_count, g_fail_count,
        sysmode, OG_KEY_TOGGLE, im->key_count, key_down,
        !g_rules.on ? "factory" : og_engine_file() < 0 || og_engine_fast() < 0 ? "a mixture" : og_engine_file() == OG_FILE_FACTORY ? "aside" : og_engine_file() == OG_FILE_2560 ? "open gate, 2560" : og_engine_fast() ? "open gate, 100 as well" : "open gate",
        note ? note : "");
    fclose(fp);
    (void)rename(tmp, OG_STATUS_PATH);
}

/* Start-up trace. A RAM test keeps it on the RAM disk: it must not write to the camera's flash. */
static const char *boot_path(void) { return g_ram_test ? OG_BOOT_PATH_RAM : OG_BOOT_PATH; }
static void boot_mark(const char *stage) {
    if (!still_here()) return;
    int fd = open(boot_path(), O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0) return;
    (void)!write(fd, stage, strlen(stage));
    (void)!write(fd, "\n", 1);
    close(fd);
}
static void boot_mark_reset(void) {
    if (!still_here()) return;
    int fd = open(boot_path(), O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) close(fd);
}

/*@RAM@*/
/* ------------------------------------------------------------------ read-only checks started by the USB tools */

static const char *const STEP_TEXT[OG_STEPS] = {
    "raw buffer", "output planes", "sensor side", "output size", "encoder and MP4", "rear screen", "hot pixel code", "hot pixel switch" };

struct opened { struct og_libs libs; struct og_im im; struct og_ctx ctx; struct og_io io; };

static int open_all(FILE *fp, struct opened *o) {
    memset(o, 0, sizeof(*o));
    o->ctx.fd_mem_sync = o->ctx.fd_mem = o->ctx.fd_im_mem = -1;
    int rc = load_sony_libs(&o->libs);
    fprintf(fp, "libraries: rc=%d\n", rc);
    if (rc != OG_OK) return rc;
    o->im.pid = find_im_pid();
    fprintf(fp, "camera application: pid=%d\n", o->im.pid);
    if (o->im.pid <= 0) return OG_ERR_NO_IM;
    rc = find_im_maps(&o->im);
    fprintf(fp, "its libraries: rc=%d\n", rc);
    if (rc != OG_OK) return rc;
    rc = ctx_open(&o->ctx, &o->libs, &o->im);
    fprintf(fp, "coprocessor memory: rc=%d\n", rc);
    o->io = io_of(&o->ctx);
    return rc;
}

/* Reads and reports everything. 1 if the camera is as this program expects it, in either state. */
static int report_all(FILE *fp, struct opened *o) {
    uint32_t sysmode = 0xffffffffu;
    int sm_ok = im_read_u32(o->ctx.fd_im_mem, o->im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) == 0;
    int key_n = find_key_addrs(o->ctx.fd_im_mem, &o->im);
    fprintf(fp, "mode value: readable=%d value=%u (3 = movie)\ntoggle button 0x%x: found=%d\n",
            sm_ok, sysmode, OG_KEY_TOGGLE, key_n);

    struct og_check c;
    int rc = og_engine_check(&o->io, &c);
    fprintf(fp, "guards: ok=%u bad=%u first_bad=0x%08x\n", c.guards_ok, c.guards_bad, c.first_bad_guard);
    int stock = 0, applied = 0, foreign = 0;
    for (int i = 0; i < OG_STEPS; i++) {
        fprintf(fp, "  %-16s factory=%u applied=%u unknown=%u unread=%u\n", STEP_TEXT[i],
                c.stock[i], c.applied[i], c.foreign[i], c.unread[i]);
        foreign += (int)(c.foreign[i] + c.unread[i]);
        if (i == OG_STEP_KEPT) continue;                   /* may be there in the factory state too: nothing reaches it */
        stock += (int)c.stock[i]; applied += (int)c.applied[i];
    }
    fprintf(fp, "stored record " OG_RECORD_TEXT ": rc=%d at 0x%08x state=%d\n", c.record_rc, c.record_addr, c.record_state);
    fprintf(fp, "planes: rc=%d in_use: factory=%u large=%u other=%u | idle: factory=%u large=%u | raw_in_use=%d\n",
            c.planes_rc, c.planes.live_stock, c.planes.live_big, c.planes.live_other,
            c.planes.idle_stock, c.planes.idle_big, c.planes.raw_live);
    if (c.record_rc == OG_OK) { if (c.record_state) applied++; else stock++; }
    if (c.applied[1] && c.raw_state > 0 && c.record_state > 0 && c.applied[OG_STEP_KEPT + 1]) stock = 0;      /* the first steps and the last */
    fprintf(fp, "set to %s\n", c.record_rc != OG_OK ? "?" : og_engine_region(&o->io) == OG_PAL ? "PAL" : "NTSC");
    fprintf(fp, "STATE=%s\n", (rc != OG_OK || foreign) ? "UNKNOWN" : !applied ? "FACTORY" : !stock ? "OPEN_GATE" : "MIXED");
    return rc == OG_OK && foreign == 0 && sm_ok && key_n > 0;
}

static int run_self_check(void) {
    FILE *fp = fopen(OG_SELFCHECK_PATH, "w");
    if (!fp) return 10;
    fprintf(fp, "%s %s rate=%s self-check, euid=%u\n", OG_BODY_NAME, OG_PICTURE, OG_RATE_TEXT, (unsigned)geteuid());
    static struct opened o;
    int pass = 0;
    if (open_all(fp, &o) == OG_OK) {
        pass = report_all(fp, &o);
        static const uint32_t leds[4] = OG_TALLY_LEDS;
        int led_rc = indctr_set_led(&o.libs, leds[0], 1);
        usleep(120000);
        (void)indctr_set_led(&o.libs, leds[0], 0);
        fprintf(fp, "tally lamp: rc=%d\n", led_rc);
        pass = pass && led_rc == 0;
    }
    ctx_close(&o.ctx);
    fprintf(fp, "SELF_CHECK_PASS=%d\nSELF_CHECK_DONE\n", pass);
    fclose(fp);
    return pass ? 0 : 15;
}

#ifndef OG_LEAN
static int run_compat_check(void) {
    FILE *fp = fopen(OG_COMPAT_PATH, "w");
    if (!fp) return 10;
    fprintf(fp, "== %s %s rate=%s compatibility check (reads only) ==\neuid=%u\n",
            OG_BODY_NAME, OG_PICTURE, OG_RATE_TEXT, (unsigned)geteuid());
    static struct opened o;
    int ok = (open_all(fp, &o) == OG_OK) && report_all(fp, &o);
    ctx_close(&o.ctx);
    fprintf(fp, "COMPAT=%s\nCOMPAT_CHECK_DONE\n", ok ? "YES" : "NO");
    fclose(fp);
    return ok ? 0 : 20;
}

static int run_probe(void) {
    FILE *fp = fopen(OG_PROBE_PATH, "w");
    if (!fp) return 20;
    fprintf(fp, "%s button check (reads only), euid=%u\n", OG_BODY_NAME, (unsigned)geteuid());
    static struct opened o;
    if (open_all(fp, &o) != OG_OK) {
        ctx_close(&o.ctx);
        fprintf(fp, "PROBE_DONE\n");
        fclose(fp);
        return 24;
    }
    struct og_im im = o.im;
    struct og_ctx ctx = o.ctx;
    (void)report_all(fp, &o);
/*@PROBE@*/
    ctx_close(&ctx);
    fprintf(fp, "PROBE_DONE\n");
    fclose(fp);
    return 0;
}

/* Sony's two lists of hot pixels (from the factory, and from Pixel Mapping) and the code that uses them, copied out so that
 * the PC can check on which rows of the 4224 picture they fall. Reads only. */
#define DEFECT_TABLE       0x20f0u
#define DEFECT_POOL_MAX    0x60000u
#define DEFECT_POOL_HI     0x10000000u   /* 256 MB, as ArcaneLantern's reader; the factory list of the first camera read is at 0x0947b100 */
static int copy_out(FILE *fp, FILE *raw, struct og_ctx *ctx, const char *name, uint32_t at, uint32_t len) {
    static uint8_t b[4096];
    for (uint32_t done = 0; done < len; done += sizeof(b)) {
        uint32_t n = len - done < sizeof(b) ? len - done : (uint32_t)sizeof(b);
        if (cp_read(ctx, at + done, b, n) != OG_OK || fwrite(b, 1, n, raw) != n) {
            fprintf(fp, "!! %s: not read at 0x%08x\n", name, at + done);
            return 0;
        }
    }
    fprintf(fp, "part %s at=0x%08x bytes=%u\n", name, at, len);
    return 1;
}
static int run_defects(void) {
    FILE *fp = fopen(OG_DEFECTS_PATH, "w"), *raw = fopen(OG_DEFECTS_RAW, "w");
    if (!fp || !raw) return 30;
    static struct opened o;
    int ok = open_all(fp, &o) == OG_OK;
    if (ok) {
        static const struct { const char *name; uint32_t at, len; } fixed[] = {
            { "loader", 0x8c0000u, 0x6000u }, { "writer", 0x778000u, 0x1000u }, { "lookup", 0x360000u, 0x1000u },
            { "sizes", 0xd33000u, 0x100u }, { "tail", 0xc0ff00u, 0x100u }, { "state", 0x17b4000u, 0x1100u } };
        static const struct { const char *name, *pool; uint32_t at; } list[] = {
            { "factory", "factory_pool", 0x17b5100u }, { "user", "user_pool", 0x17b71f0u } };
        for (size_t i = 0; i < sizeof(fixed) / sizeof(fixed[0]); i++)
            ok &= copy_out(fp, raw, &o.ctx, fixed[i].name, fixed[i].at, fixed[i].len);
        for (int i = 0; i < 2; i++) {
            uint32_t head[6], span[2], end = 0;
            ok &= copy_out(fp, raw, &o.ctx, list[i].name, list[i].at, DEFECT_TABLE);
            if (cp_read(&o.ctx, list[i].at, (uint8_t *)head, sizeof(head)) != OG_OK) { ok = 0; continue; }
            for (uint32_t k = 0; k < head[4] && k < 300u; k++)
                if (cp_read(&o.ctx, list[i].at + 0x978u + 8u * k, (uint8_t *)span, sizeof(span)) == OG_OK &&
                    span[0] < DEFECT_POOL_MAX && span[1] < DEFECT_POOL_MAX && span[0] + span[1] > end) end = span[0] + span[1];
            fprintf(fp, "%s: pool=0x%08x entries=%u,%u pool_bytes=%u\n", list[i].name, head[2], head[4], head[5], end);
            if (end > DEFECT_POOL_MAX) { end = DEFECT_POOL_MAX; ok = 0; }
            if (end && head[2] >= 0x100000u && head[2] < DEFECT_POOL_HI - DEFECT_POOL_MAX && !(head[2] & 3u))
                ok &= copy_out(fp, raw, &o.ctx, list[i].pool, head[2], (end + 3u) & ~3u);
        }
    }
    ctx_close(&o.ctx);
    fclose(raw);
    fprintf(fp, "DEFECTS=%s\nDEFECTS_READ_DONE\n", ok ? "YES" : "NO");
    fclose(fp);
    return ok ? 0 : 31;
}
#endif /* !OG_LEAN */




/* The half press of the shutter button, by itself, on going from photo to movie with open gate on (the owner's idea; the author's notes,
 * section 1): it is what puts the washed preview right. The same message as the tool of its own below sends, which did it six times out
 * of six on the owner's camera on 21-Dec-2026, at 59.94p. Sony's module input.ko tells the application of every button with these five
 * words: button, 0, value (1 down, 0 up), option, 1. Nothing else is written: neither the application's memory nor the coprocessor's.
 * Not if a button moved while it waits, or if this one or the recording one is down: whoever is using the camera goes first.
 * What went down always comes up, whatever happens meanwhile: with the button held, on leaving movie mode, and when this program has
 * to stop. The main loop waits here for less than three seconds; in movie mode it has nothing else to do.
 * On 22-Dec-2026, at 23.98p, the first way to movie after going on did not put the preview right, although the application took the press
 * (0.5 s after the change); the seven after it did, with 0.5, 1 and 2 s. On 21-Dec the first way of all waited 2 s, and it did. So the
 * first one after open gate goes on waits longer, until a press has been given. The log says what happened each time.
 * Two presses since 22-Dec-2026: on going to S&Q the camera shows its slow or quick motion dial in place of the preview, and the first
 * press only closes it (seen by the owner); the second comes when the preview is there. Movie and S&Q are the same mode here, so movie
 * gets both too, and the second one is one more chance for the first way after going on. If any button moves in between, it is not given.
 * The application needs some 25 ms to have a press in its table, so the wait for the second starts when it has the first one up: on the
 * first try in the camera the program took its own press for the owner's, and gave no second one. */
#define OG_AH_QUEUE 0x807a0020u
#define OG_AH_FROM  0x00410025u         /* the module's own number */
#define OG_AH_KEY   0x1f1u
#define OG_AH_REC   0x1f0u
#define OG_AH_TOUCH 0x6000001u
#define OG_AH_LOOK  20                  /* ms */
#define OG_AH_HOLD  300                 /* ms until it comes up. the owner's lasted 160 to 360 */
#define OG_AH_MAX   96                  /* the camera's table has 47 of them */
#define OG_AH_FIRST 600                 /* ms until it goes down, the first time after open gate goes on. The owner tries 600; if it is still too soon, 2000 */
#define OG_AH_AFTER 500                 /* the times after that one */
#define OG_AH_AGAIN 1200                /* from when the first one came up until the second goes down: some 2.1 s after the change in all */
/* What the dial is at, read on the owner's camera on 22-Dec-2026: S&Q is 3, although the mode of the application is the same as in movie mode. */
#define OG_DIAL_KEY    0x71c9u
#define OG_DIAL_PHOTO  1u
#define OG_DIAL_MOVIE  2u
#define OG_DIAL_SQ     3u
struct buttons { int n; uint32_t key[OG_AH_MAX], state[OG_AH_MAX], dial; };
static int auto_half_send(struct og_libs *libs, uint32_t value) {
    void *msg = NULL;
    if (libs->osal_valloc(OG_AH_QUEUE, &msg, 20u, 1u) != 0 || !msg) return -1;
    (void)libs->osal_set_src(msg, OG_AH_FROM);
    const uint32_t m[5] = { OG_AH_KEY, 0u, value, 0u, 1u };
    memcpy(msg, m, sizeof(m));
    if (libs->osal_snd_msg(OG_AH_QUEUE, msg) == 0) return 0;
    (void)libs->osal_free_msg(OG_AH_QUEUE, msg);
    return -2;
}
/* All the buttons and the touch screen, by the same steps as the search for the button. 0 = the table could not be read, it is being
 * made again. */
static int buttons_read(int fd, const struct og_im *im, struct buttons *k) {
    uint64_t infra = 0, node = 0;
    k->n = 0;
    k->dial = 0;
    if (im_read_u64(fd, im->libobj_base + OG_LIBOBJ_INFRA_PTR_OFF, &infra) != 0 || infra < 0x10000ULL) return 0;
    if (im_read_u64(fd, infra + 0xf0ULL, &node) != 0) return 0;
    for (int hop = 0; hop < 64 && node >= 0x10000ULL; hop++) {
        uint64_t next = 0, arr = 0;
        uint32_t cnt = 0;
        uint8_t b[32 * 0x50];
        if (im_read_u64(fd, node, &next) != 0 || im_read_u32(fd, node + 0x40ULL, &cnt) != 0 || im_read_u64(fd, node + 0x48ULL, &arr) != 0) return 0;
        if (cnt > 4096u || arr < 0x10000ULL) cnt = 0;
        for (uint32_t i = 0; i < cnt; i += 32u) {
            const uint32_t take = cnt - i < 32u ? cnt - i : 32u;
            if (pread(fd, b, take * 0x50u, (off_t)(arr + i * 0x50ULL)) != (ssize_t)(take * 0x50u)) return 0;
            for (uint32_t j = 0; j < take; j++) {
                const uint32_t key = load_le32(b + j * 0x50u + 4u);
                if (key == OG_DIAL_KEY && !k->dial) k->dial = load_le32(b + j * 0x50u + 0x14u);
                if ((key >= 0x200u && key != OG_AH_TOUCH) || k->n >= OG_AH_MAX) continue;
                k->key[k->n] = key;
                k->state[k->n++] = load_le32(b + j * 0x50u + 0x14u);
            }
        }
        node = next;
    }
    return k->n > 0;
}
/* The button that is in the way: one that moved between two looks, or this one or the recording one down now. 0 = none. Three of them
 * read 1 all the time, so what tells is the change. */
static uint32_t button_first(const struct buttons *was, const struct buttons *now) {
    const int same = was->n == now->n && memcmp(was->key, now->key, (size_t)now->n * 4u) == 0;
    for (int i = 0; i < now->n; i++) {
        const uint32_t k = now->key[i], s = now->state[i];
        if ((k == OG_AH_KEY || k == OG_AH_REC) && (s == 1u || s == 2u)) return k;
        if (same && s != was->state[i]) return k;
    }
    return 0;
}
static int button_down(const struct buttons *k, uint32_t key) {
    for (int i = 0; i < k->n; i++)
        if (k->key[i] == key && (k->state[i] == 1u || k->state[i] == 2u)) return 1;
    return 0;
}
static int still_movie(int fd, const struct og_im *im) {
    uint32_t m = 0;
    return im_read_u32(fd, im->appfw_base + OG_APPFW_SYSMODE_OFF, &m) == 0 && m == OG_MODE_MOVIE;
}
/* The sensor's mode, five times a second in movie mode with open gate on, and what follows from it (the author's notes, stage 3).
 *
 * Open gate changes the sensor in two of its modes only, 0x820 (29.97p, 59.94p and S&Q at 60) and 0x8c0 (23.98p). The size of the picture, the
 * encoder side and the screen are shared by every rate: in 4K at 119.88p the sensor gives 2160 rows and the rest asks for 2816, and on
 * 22-Dec-2026 the owner's camera started again at a recording there. The coprocessor asks for the size and the screen's fit while it changes
 * mode, before this program can see it: a first version that set those two aside from here came too late, and the camera started again
 * just the same. So those two are answered in the coprocessor, by the mode (src/og_by_mode.s), and what is set aside from here is the encoder
 * side, which is asked for when a recording starts, and the focus frames. When the sensor comes back to one of the two modes, they are put
 * there again. In 4K at 119.88p the camera waits in 0x7e2 and records in 0x7e0, so this is always done before the recording. In photo mode
 * they go back as well.
 *
 * It also says when the half press is due: on coming from photo mode, and on coming back to 23.98p from S&Q or from one of those other modes
 * if no button or finger moved just before. The switch between movie and S&Q moves none of them (21 ways out of 21 between photo and movie),
 * and choosing a rate in the menu always does. The owner does not want it on going to S&Q: there they give one themselves, to leave the menu. */
#define OG_SENSOR_AT    0x017f2224u     /* the sensor's mode now, high byte first (the author's notes) */
#define OG_SENSOR_EVERY 2u              /* ticks between two looks: 0.2 s. The watch read 640 bytes twice a second for minutes, recordings included */
#define OG_SENSOR_LINES 100
#define OG_QUIET        1500            /* ms without a button or a finger */
#define OG_SOON         100             /* ms between seeing the sensor in its mode and the half press, at least */
#define OG_BACK_AFTER   250             /* ms from seeing the sensor back until the half press goes down. Another one comes 1.2 s later in any case */
#define OG_NO_SENSOR    1500            /* ms in movie mode without a known mode of the sensor: the half press goes as if there were no look */
#define OG_TELL_AFTER   500             /* ms that a change has to last to be said: choosing the capture rate of S&Q goes through 0x7e2 for a moment */
#define OG_ASIDE_TRIES  3
#define OG_BY_PHOTO     (-2)            /* what follow_sensor() gives back when the camera has to go by way of photo mode */
#define OG_PASS_AFTER   600             /* ms since the sensor's last change */
#define OG_LEVER        3000            /* ms: the sensor goes to the new mode within this from the dial's turn */
#define OG_PASS_QUIET   800             /* ms without a button or a finger: the menu is not being used */
#define OG_ASIDE_WAIT   3               /* looks, 0.6 s: with the menu open the sensor may go through 0x7e2 for less than a second on the way to 0x820 (22-Dec) */
/* The version that has them all (the author's notes). To what is said above it adds, in 4K at 100 and 120:
 *
 * - In PAL, 100p and S&Q at 100 have open gate too, at 3840 x 2560: the sensor's modes for it are ours from the moment the button is pressed.
 * - In NTSC, S&Q at 120 has it, at 95.904 frames a second, and movie at 120p does not. For the camera both are the same: the sensor's mode, the clocks'
 *   number and the encoder's entries. What tells them apart is the dial. So the fast set, which is the sensor's two modes with their size and their
 *   clocks, is ours only while the dial is at S&Q. It changes in photo mode only, where none of it is in use: on the way that by_photo() makes.
 * - The encoder side has a form for each of the two sizes. It goes by the sensor's mode, as what c300 sets aside does.
 * - Turned from S&Q to movie at 30 or 60, the sensor stays in its mode and nothing was seen: no half press came. The dial says it. */
#define OG_CLOCK_AT     0x011f573cu     /* the rate's number now, and at +4 the one asked for (the author's notes) */
#define OG_CLOCK_FAST   4u              /* that of 120 in NTSC, whose clocks the fast set changes */
#define OG_BACK_STAY    700             /* ms from the dial's turn from S&Q to movie until the half press, if the sensor stays in its mode */
#define OG_REC_SETTLE   3000            /* ms from the recording button until the sensor's mode says for sure whether it records */
#define OG_WAYS_BAD     2               /* ways by photo mode, one after the other, that did not leave the fast set as the dial wants it */
#define OG_SLOW_STAY    1500            /* ms in S&Q at another rate than 60 (50 in PAL) until it is said, and from one time to the next */
#define OG_SLOW_AGAIN   8000
/* The program's own log goes if the camera starts again by itself, and the kernel's stays: one short line each time. */
static void kernel_line(const char *line, int n) {
    const int fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (fd < 0) return;
    (void)!write(fd, line, (size_t)n);
    close(fd);
}
#define TO_KERNEL(format, ...) do { \
    char line_[128]; \
    const int n_ = snprintf(line_, sizeof(line_), "<4>og-100 t=%lld " format "\n", now_ms(), __VA_ARGS__); \
    if (n_ > 0 && n_ < (int)sizeof(line_)) kernel_line(line_, n_); \
} while (0)
/* The sensor's mode and the two numbers of the clocks, in one look. */
static int sensor_look(struct og_libs *libs, struct og_im *im, uint32_t clock[2]) {
    struct og_ctx ctx;
    uint8_t b[4], c[8];
    const int ok = ctx_open(&ctx, libs, im) == OG_OK && cp_read(&ctx, OG_SENSOR_AT, b, sizeof(b)) == OG_OK && cp_read(&ctx, OG_CLOCK_AT, c, sizeof(c)) == OG_OK;
    ctx_close(&ctx);
    if (!ok) return -1;
    clock[0] = load_le32(c);
    clock[1] = load_le32(c + 4);
    return b[0] << 8 | b[1];
}
static int sensor_mode(struct og_libs *libs, struct og_im *im) {
    uint32_t c[2];
    return sensor_look(libs, im, c);
}
static int g_region = OG_NTSC;                         /* what the camera was set to when open gate went on. It cannot change without starting again */
static int is_fast(int mode) { return mode >= 0 && (mode & ~0x2002) == 0x7e0; }      /* recording and waiting, with or without active stabilisation */
/* What the file has to be for this mode of the sensor, with the fast set as it is. -1: not one of movie mode's (in photo mode, 0x5020). */
static int shape_of(int mode, int fast) {
    const int m = mode & ~0x2000;
    if (mode < 0 || m < 0x500 || m >= 0x1000) return -1;
    if (m == 0x820 || m == 0x8c0) return OG_FILE_4224;
    return is_fast(mode) && fast > 0 ? OG_FILE_2560 : OG_FILE_FACTORY;
}
static uint32_t g_dial;                                /* where the dial was when it was last read in movie mode */
static int fast_for(uint32_t dial) { return g_region == OG_PAL || dial == OG_DIAL_SQ; }
static const char *shape_name(int shape) {
    return shape == OG_FILE_4224 ? OG_ON_SCREEN : shape != OG_FILE_2560 ? "NORMAL 16:9" : g_region == OG_PAL ? OG_ON_SCREEN_100 : OG_ON_SCREEN_96;
}
static uint32_t  g_half_given = ~0u;                   /* the going on that has already had its half press */
static long long g_tell;                               /* since when there is a change to say. 0: none */
static int       g_aside_fails;
static int       g_way;                                /* the camera has to go by way of photo mode, when it is quiet */
/* The two things that change with open gate on, to this. */
static int set_parts(struct og_libs *libs, struct og_im *im, int fast, int file, uint32_t mode) {
    struct og_ctx ctx;
    struct og_report r;
    const long long t0 = now_ms();
    memset(&r, 0, sizeof(r));
    int rc = ctx_open(&ctx, libs, im);
    if (rc == OG_OK) {
        struct og_io io = io_of(&ctx);
        uint8_t c[8];
        io.in_movie = mem_mode_left;
        g_change_mode = mode;
        /* The coprocessor goes by the tables of its clocks when it goes from one rate's number to another: they do not change under the one in use. */
        if (fast != og_engine_fast() && g_region == OG_NTSC && (cp_read(&ctx, OG_CLOCK_AT, c, sizeof(c)) != OG_OK || load_le32(c) == OG_CLOCK_FAST || load_le32(c + 4) == OG_CLOCK_FAST)) {
            event("the fast set: not now, the clocks are at its number");
            rc = OG_ERR_IN_MOVIE;
        } else
            rc = og_engine_sets(&io, fast, file, &r);
    }
    ctx_close(&ctx);
    event("parts to fast=%d file=%d: rc=%d cause=%d step=%d addr=0x%08x written=%u restored=%u lost=%u in %lld ms", fast, file,
          rc, r.cause, r.fail_step, r.fail_addr, r.written, r.restored, r.lost, now_ms() - t0);
    TO_KERNEL("parts fast=%d file=%d rc=%d", fast, file, rc);
    if (rc != OG_OK) { g_aside_fails++; g_last_rc = rc; g_fail_count++; }
    else { g_aside_fails = 0; g_tell = now_ms(); }
    return rc;
}
/* Five times a second while a half press or a text waits: did the sensor go to another mode? */
static int sensor_moved(struct og_libs *libs, struct og_im *im, int from) {
    const int mode = sensor_mode(libs, im);
    return from >= 0 && mode >= 0 && mode != from;
}
/* Asked every 0.04 s while a text is on the screen: does it have to go? In movie mode also when the sensor goes to another mode, because
 * nothing else is looked at meanwhile. */
static struct og_libs *g_text_libs;
static struct og_im   *g_text_im;
static int             g_text_sensor;
static int text_is_late(uint32_t mode) {
    static unsigned n;
    return mode != g_text_mode || (mode == OG_MODE_MOVIE && ++n % 5u == 0u && sensor_moved(g_text_libs, g_text_im, g_text_sensor));
}
static void text_in_movie(struct og_libs *libs, struct og_im *im, int fd, const char *text, uint16_t color, int ms) {
    g_text_libs = libs;
    g_text_im = im;
    g_text_sensor = sensor_mode(libs, im);
    g_text_mode = OG_MODE_MOVIE;
    show_osd_pill(im, fd, text, color, ms);
    g_text_mode = OG_MODE_PHOTO;
}
static int g_ways_bad;                                 /* ways by photo mode that did not leave the fast set as the dial wants it, one after the other */
/* S&Q at 30 or less with open gate gives a purple file, cut short (22-Dec-2026, C6820), and why is not known. At 60 it is good, and at 50 it is its twin.
 * The sensor's mode is the same: the clocks' number tells them apart. Said on the screen; nothing else is done. */
static void tell_slow(struct og_libs *libs, struct og_im *im, int fd, int slow) {
    static long long since, told;
    const long long t = now_ms();
    if (!slow) { since = told = 0; return; }
    if (!since) since = t;
    if (t - since < OG_SLOW_STAY || (told && t - told < OG_SLOW_AGAIN)) return;
    if (!told) event("S&Q at a rate that open gate does not record well: said on the screen");
    told = t;
    tally_blink(libs, 3, 80, 80);
    text_in_movie(libs, im, fd, g_region == OG_PAL ? "NO GRABES: PON SQ 50" : "NO GRABES: PON SQ 60", OG_BAD_COLOR, 2500);
}
/* Every turn of the main loop in movie mode with open gate on. `fresh`: movie mode began since the last one, and `photo`: from photo mode.
 * What it gives back is how many ms from now the half press is due, -1: none, or OG_BY_PHOTO. */
static int follow_sensor(struct og_libs *libs, struct og_im *im, int fd, int fresh, int photo) {
    static struct buttons was, now;
    static long long began, moved, looked, changed, turned, backed;                /* backed: when the dial went from S&Q to movie. 0: that is done with */
    static uint32_t key, had[2];
    static unsigned turns;
    static int last, shape, due, lines, want, wait;    /* shape: what the picture was set up for. want: what the file has to be, -1 nothing. wait: looks until it is done */
    if (fresh) { began = moved = looked = changed = now_ms(); g_dial = 0; turned = backed = 0; last = 0; shape = -1; due = photo; turns = 0; key = 0; was.n = 0; g_aside_fails = 0; want = -1; g_way = 0; }
    if (buttons_read(fd, im, &now)) {
        const uint32_t k = button_first(&was, &now);
        if (k) { key = k; moved = now_ms(); }
        if (now.dial && now.dial != g_dial) {
            if (g_dial) {
                turned = now_ms();
                backed = g_dial == OG_DIAL_SQ && now.dial == OG_DIAL_MOVIE ? turned : 0;
                g_ways_bad = 0;
                event("the dial: %u, was %u", now.dial, g_dial);
            }
            g_dial = now.dial;
        }
        memcpy(&was, &now, sizeof(was));
    }
    const int look = ++turns % OG_SENSOR_EVERY == 0u;
    int mode = last, before = last, from_photo = 0;
    long long since = looked, t = now_ms();            /* since: the look before this one, in which the sensor was still in the old mode */
    if (look) {
        uint32_t c[2] = { 0, 0 };
        looked = t;
        mode = sensor_look(libs, im, c);
        t = now_ms();
        if ((mode != last || c[0] != had[0] || c[1] != had[1]) && lines < OG_SENSOR_LINES && ++lines) {
            event("sensor 0x%x, was 0x%x, rate number %u, asked for %u, read in %lld ms; last button 0x%03x, %lld ms before", (unsigned)mode, (unsigned)last, c[0], c[1], t - looked, key, t - moved);
            TO_KERNEL("sensor=%04x clock=%u,%u movie=%d", (unsigned)mode, c[0], c[1], 1);
        }
        had[0] = c[0];
        had[1] = c[1];
        if (shape_of(mode, 0) < 0) {                   /* it has not left photo mode's yet, or it could not be read */
            if (!due || t - began < OG_NO_SENSOR) return -1;
            due = 0;
            event("sensor 0x%x: not known after %lld ms", (unsigned)mode, t - began);
            return 0;
        }
    }
    if (!mode) return -1;                              /* no look yet */
    const long long quiet = t - moved;
    const int fast = og_engine_fast(), now_shape = shape_of(mode, fast), rec = button_down(&now, OG_AH_REC) || (key == OG_AH_REC && moved >= since);
    /* Only in 4K at 100 and 120 does the fast set count: movie at 120p with S&Q's, S&Q at 120 with movie's, or a mixture. */
    const int wrong = is_fast(mode) && g_dial && fast != fast_for(g_dial);
    if (mode != before || now_shape != shape) {
        const int shape_before = shape;
        last = mode;
        shape = now_shape;
        if (mode != before) {
            changed = t;
            from_photo = due;
            due = 0;
        }
        if (shape_before >= 0 && shape_before != shape) {
            /* Turned to S&Q, the camera sets the picture up by itself: at 60, right after movie mode at 119.88p, the file came out whole and with
             * its colours without going by way of photo mode (C6862, 22-Dec-2026). Only that case is known: not the one from 2560 rows. */
            g_way = !(shape == OG_FILE_4224 && shape_before == OG_FILE_FACTORY && g_dial == OG_DIAL_SQ && turned && t - turned < OG_LEVER);
            if (!g_way) event("by way of photo mode: no need, the dial was turned to S&Q");
        }
        want = shape == og_engine_file() ? -1 : shape;
        wait = shape != OG_FILE_FACTORY || from_photo || quiet >= OG_QUIET ? 1 : OG_ASIDE_WAIT;
        if (want > 0 && og_engine_file() == OG_FILE_FACTORY && rec) {               /* the encoder is being opened with the factory's places: they stay */
            event("parts: not touched, the recording button came first");
            want = -1;
        }
    }
    /* On the way to another size the recording button is no reason to stay out of it: as they are, the camera would stop. */
    if (want >= 0 && (rec || (look && --wait <= 0))) {
        const int to = want;
        want = -1;
        if (set_parts(libs, im, fast, to, OG_MODE_MOVIE) != OG_OK) {
            if (g_aside_fails < OG_ASIDE_TRIES) { want = to; wait = 1; }      /* again in 0.2 s */
            else {
                tally_blink(libs, 5, 80, 80);
                text_in_movie(libs, im, fd, OG_TEXT_STOP, OG_BAD_COLOR, 2500);
            }
        }
    }
    if (wrong && !g_way && g_ways_bad < OG_WAYS_BAD) g_way = 1;
    /* Photo mode would cut a recording. At 100 and 120 the sensor's mode tells it, so the way only waits until it is over; the button is first by a moment.
     * At the other rates nothing does: then the way is not made. */
    const int busy = is_fast(mode) && ((mode & ~0x2000) == 0x7e0 || (key == OG_AH_REC && t - moved < OG_REC_SETTLE));
    if (g_way && !is_fast(mode) && (rec || (key == OG_AH_REC && moved >= changed))) {
        g_way = 0;
        event("by way of photo mode: no, the recording button came first");
    }
    if (g_way && !busy && want < 0 && (og_engine_file() == shape || wrong) && t - changed >= OG_PASS_AFTER && t - turned >= OG_PASS_AFTER && t - moved >= OG_PASS_QUIET) {
        g_way = 0;
        return OG_BY_PHOTO;
    }
    if (g_way || shape == OG_FILE_FACTORY || og_engine_file() != shape) return -1;
    tell_slow(libs, im, fd, g_dial == OG_DIAL_SQ && shape == OG_FILE_4224 && had[0] == had[1] && had[0] != 0u && had[0] != 1u && had[0] != 6u && had[0] != 7u);
    if (mode == before) {
        /* Turned while it records: when that is over. At the slower rates nothing tells it, and the half press only focuses again. */
        if (backed && busy) backed = t;
        if (!backed || t - backed < OG_BACK_STAY) return -1;
        const int theirs = moved >= backed;
        backed = 0;
        event("back from S&Q, the sensor still in 0x%x: %s", (unsigned)mode, theirs ? "no half press, a button came first" : "half press");
        return theirs ? -1 : 0;
    }
    const int back = backed != 0;
    backed = 0;
    if (from_photo && key) { event("half press: none, button 0x%03x came first", key); return -1; }
    const int first = g_on_count != g_half_given ? OG_AH_FIRST : OG_AH_AFTER;
    if (from_photo) return t - began + OG_SOON > first ? OG_SOON : (int)(first - (t - began));
    if (back) return OG_BACK_AFTER;
    return (mode & ~0x2000) == 0x8c0 && before != 0 && (before & ~0x2000) != 0x8c0 && quiet >= OG_QUIET ? OG_BACK_AFTER : -1;
}
static void tell_aside(struct og_libs *libs, struct og_im *im, int fd, uint32_t mode) {
    if (!g_tell || (g_way && mode == OG_MODE_MOVIE) || now_ms() - g_tell < OG_TELL_AFTER) return;
    g_tell = 0;
    if (mode != OG_MODE_MOVIE) return;                 /* in photo mode open gate is simply on, as the button left it */
    const int file = og_engine_file(), aside = file <= OG_FILE_FACTORY;
    tally_blink(libs, aside ? 1 : 2, aside ? 450 : 120, 120);
    text_in_movie(libs, im, fd, shape_name(file), aside ? 0x49ffu : 0x3f6fu, 1100);
}
/* By way of photo mode, by itself (the author's notes, "Pasar por foto"). When the rate changes in movie mode between one of open gate's and
 * one of the others, the camera does not set all of the picture up again. On 22-Dec-2026 the owner saw it on their camera: the preview keeps the
 * shape of the rate before, and a recording at 23.98p after one visit to 119.88p gave a file without one frame, and the camera had to be left without
 * battery. Going to photo mode and back, by hand, puts both right. So this turns the dial by message: the camera tells the application of the
 * dial with the same five words as of a button (0x71c9, 0, 1 photo, 2 movie or 3 S&Q, 0x104, 1), and the application changes mode some 50 to 160 ms after
 * (16 turns seen on 21-Dec). The words are the ones that the application has of the dial's last turn, and only the third one is changed.
 *
 * Whatever happens, the dial is told where it is before this ends, or the camera would stay in photo mode with the dial at movie; but not if the owner
 * turned it to photo mode meanwhile (then the entry says photo twice in a row), nor while the camera goes off. If the application does not follow, it
 * is not tried again until the program starts again, and the screen asks for it. The main loop waits here for some 3 seconds, and never sees
 * photo mode: what open gate shares stays as the new rate needs it. */
#define OG_PASS_GO     1500             /* ms for the application to go to photo mode */
#define OG_PASS_SENSOR 2000             /* ms in photo mode for the sensor to leave the rate's mode */
#define OG_PASS_STAY   1500             /* ms more. By hand it was 2.4 s or longer in all */
#define OG_PASS_BACK   2500             /* ms for the application to go back to movie mode, three times */
static int g_no_way;                                   /* the application did not follow */
static int g_anew;                                     /* the camera has just been in photo mode, and the main loop did not see it */
/* The dial's entry: the state now, the one before, and the words of its last message. 0 = not there, or not as it is known. */
static int dial_read(int fd, const struct og_im *im, uint32_t *now, uint32_t *before, uint32_t m[5]) {
    uint64_t infra = 0, node = 0;
    if (im_read_u64(fd, im->libobj_base + OG_LIBOBJ_INFRA_PTR_OFF, &infra) != 0 || infra < 0x10000ULL) return 0;
    if (im_read_u64(fd, infra + 0xf0ULL, &node) != 0) return 0;
    for (int hop = 0; hop < 64 && node >= 0x10000ULL; hop++) {
        uint64_t next = 0, arr = 0;
        uint32_t cnt = 0;
        uint8_t b[32 * 0x50];
        if (im_read_u64(fd, node, &next) != 0 || im_read_u32(fd, node + 0x40ULL, &cnt) != 0 || im_read_u64(fd, node + 0x48ULL, &arr) != 0) return 0;
        if (cnt > 4096u || arr < 0x10000ULL) cnt = 0;
        for (uint32_t i = 0; i < cnt; i += 32u) {
            const uint32_t take = cnt - i < 32u ? cnt - i : 32u;
            if (pread(fd, b, take * 0x50u, (off_t)(arr + i * 0x50ULL)) != (ssize_t)(take * 0x50u)) return 0;
            for (uint32_t j = 0; j < take; j++) {
                const uint8_t *e = b + j * 0x50u;
                if (load_le32(e + 4u) != OG_DIAL_KEY) continue;
                *now = load_le32(e + 0x14u);
                *before = load_le32(e + 0x18u);
                for (int k = 0; k < 5; k++) m[k] = load_le32(e + 0x30u + 4u * (uint32_t)k);
                return m[0] == OG_DIAL_KEY && m[1] == 0u && m[2] == *now && m[4] == 1u;
            }
        }
        node = next;
    }
    return 0;
}
static int dial_send(struct og_libs *libs, const uint32_t words[5], uint32_t value) {
    void *msg = NULL;
    if (libs->osal_valloc(OG_AH_QUEUE, &msg, 20u, 1u) != 0 || !msg) return -1;
    (void)libs->osal_set_src(msg, OG_AH_FROM);
    const uint32_t m[5] = { words[0], words[1], value, words[3], words[4] };
    memcpy(msg, m, sizeof(m));
    if (libs->osal_snd_msg(OG_AH_QUEUE, msg) == 0) return 0;
    (void)libs->osal_free_msg(OG_AH_QUEUE, msg);
    return -2;
}
static uint32_t mode_now(int fd, const struct og_im *im) {
    uint32_t m = 0xffffffffu;
    return im_read_u32(fd, im->appfw_base + OG_APPFW_SYSMODE_OFF, &m) == 0 ? m : 0xffffffffu;
}
/* How many ms until the camera is in that mode, or -1. */
static long long wait_mode(int fd, const struct og_im *im, uint32_t mode, int ms) {
    const long long t0 = now_ms();
    for (;;) {
        if (mode_now(fd, im) == mode) return now_ms() - t0;
        if (now_ms() - t0 >= ms) return -1;
        nap(OG_AH_LOOK * 1000);
    }
}
/* 1: the camera has been in photo mode and is in movie mode again. */
static int by_photo(struct og_libs *libs, struct og_im *im, int fd) {
    static unsigned ways;
    uint32_t m[5] = { 0 }, now = 0, before = 0, home;  /* home: where the dial is, movie or S&Q */
    int ask = g_no_way;                                /* the screen asks for it */
    ways++;
    if (!ask && (!dial_read(fd, im, &now, &before, m) || (now != OG_DIAL_MOVIE && now != OG_DIAL_SQ))) {
        event("by way of photo mode %u: no, the dial reads %u: %x %x %x %x %x", ways, now, m[0], m[1], m[2], m[3], m[4]);
        if (now == OG_DIAL_PHOTO) return 0;            /* the owner is already on the way there */
        ask = 1;
    }
    long long in = -1, left = -1, back = -1;
    home = now;
    if (!ask) {
        const int from = sensor_mode(libs, im);
        const long long t0 = now_ms();
        int rc = dial_send(libs, m, OG_DIAL_PHOTO), theirs = 0, off = 0, sent = 0;
        if (rc == 0) {
            in = wait_mode(fd, im, OG_MODE_PHOTO, OG_PASS_GO);
            if (in < 0) ask = g_no_way = 1;
            for (long long t = now_ms(); in >= 0 && left < 0 && now_ms() - t < OG_PASS_SENSOR && !g_stop && mode_now(fd, im) == OG_MODE_PHOTO; nap(2 * OG_AH_LOOK * 1000)) {
                uint32_t c[2];
                const int s = sensor_look(libs, im, c);
                if (s >= 0 && s != from && shape_of(s, 0) < 0 && c[0] != OG_CLOCK_FAST && c[1] != OG_CLOCK_FAST) left = now_ms() - t0;
            }
            const long long quiet_since = now_ms();
            if (left >= 0) {
                const int fast = fast_for(home);
                (void)set_parts(libs, im, fast, shape_of(from, fast) < 0 ? OG_FILE_4224 : shape_of(from, fast), OG_MODE_PHOTO);
            }
            int hand = 0;                              /* the dial was seen out of photo mode since our message: if it is there afterwards, they took it there */
            for (long long t = quiet_since; in >= 0 && now_ms() - t < OG_PASS_STAY && !g_stop && mode_now(fd, im) == OG_MODE_PHOTO; nap(OG_AH_LOOK * 1000)) {
                uint32_t w[5], d = 0, b = 0;
                if (dial_read(fd, im, &d, &b, w) && (d == OG_DIAL_MOVIE || d == OG_DIAL_SQ)) hand = 1;
            }
            for (int i = 0; i < 3 && back < 0; i++) {
                uint32_t w[5];
                const uint32_t mode = mode_now(fd, im);
                off = mode == OG_MODE_OFF || mode == OG_MODE_STARTING;
                const int known = dial_read(fd, im, &now, &before, w);
                theirs = known && now == OG_DIAL_PHOTO && (before == OG_DIAL_PHOTO || hand);
                if (off || theirs) break;
                if (known && (now == OG_DIAL_MOVIE || now == OG_DIAL_SQ)) home = now;      /* the owner turned it meanwhile */
                for (int k = 0; k < 20 && dial_send(libs, m, home) != 0; k++) usleep(100000);
                sent++;
                back = wait_mode(fd, im, OG_MODE_MOVIE, OG_PASS_BACK);
            }
        }
        event("by way of photo mode %u: rc=%d, in photo mode after %lld ms, the sensor after %lld, %s again %lld ms after asking for it (%d)%s, %lld ms in all", ways, rc, in, left, home == OG_DIAL_SQ ? "S&Q" : "movie mode", back, sent,
              off ? ", the camera goes off" : theirs ? ", the dial was turned to photo mode" : "", now_ms() - t0);
    }
    if (is_fast(sensor_mode(libs, im)) && og_engine_fast() != fast_for(home) && ++g_ways_bad >= OG_WAYS_BAD) {
        event("the fast set is not as the dial wants it after %d ways: it is asked for on the screen", g_ways_bad);
        ask = 1;
    }
    if (g_tell) g_tell = now_ms();
    if (ask && !g_stop && still_movie(fd, im)) {
        tally_blink(libs, 3, 80, 80);
        text_in_movie(libs, im, fd, og_engine_fast() < 0 ? OG_TEXT_STOP : OG_TEXT_PHOTO, OG_BAD_COLOR, 2500);
    }
    return in >= 0 && back >= 0;
}
static int g_half_after;                               /* what follow_sensor() gave back */
static void auto_half(struct og_libs *libs, const struct og_im *im, int fd) {
    static struct buttons was, now;
    static unsigned ways;
    unsigned turns = 0;
    int after = g_half_after;
    const int sensor = sensor_mode(libs, (struct og_im *)im);
#define given g_half_given
    ways++;
    for (int press = 1; press <= 2; press++, after = OG_AH_AGAIN) {
        long long t0 = now_ms();
        int looks = 0;
        was.n = 0;
        for (;;) {
            if (g_stop || !still_movie(fd, im)) { event("half press %u.%d: none, movie mode was left after %lld ms", ways, press, now_ms() - t0); return; }
            if (buttons_read(fd, im, &now)) {
                const uint32_t k = button_first(&was, &now);
                if (k) { event("half press %u.%d: none, button 0x%03x came first, after %lld ms", ways, press, k, now_ms() - t0); return; }
                memcpy(&was, &now, sizeof(was));
                looks++;
            }
            if (++turns % 10u == 0u && sensor_moved(libs, (struct og_im *)im, sensor)) { event("half press %u.%d: none, the sensor went to another mode after %lld ms", ways, press, now_ms() - t0); return; }
            if (now_ms() - t0 >= after) break;
            nap(OG_AH_LOOK * 1000);
        }
        if (!looks) { event("half press %u.%d: none, the buttons cannot be read", ways, press); return; }
        const long long t1 = now_ms();
        long long taken = -1;
        int rc = auto_half_send(libs, 1u);
        if (rc == 0) {
            given = g_on_count;
            while (now_ms() - t1 < OG_AH_HOLD && !g_stop && still_movie(fd, im)) {
                nap(OG_AH_LOOK * 1000);
                if (taken < 0 && buttons_read(fd, im, &now) && button_down(&now, OG_AH_KEY)) taken = now_ms() - t1;
            }
            for (int i = 0; i < 20 && (rc = auto_half_send(libs, 0u)) != 0; i++) usleep(100000);
            for (int i = 0; i < 25 && !(buttons_read(fd, im, &now) && !button_down(&now, OG_AH_KEY)); i++) nap(OG_AH_LOOK * 1000);
        }
        event("half press %u.%d: rc=%d, down after %lld ms, taken by the application after %lld, up after %lld", ways, press, rc, t1 - t0, taken, now_ms() - t1);
    }
}




/* Where the copy of itself is that it runs from (run_from_ram(), below). */
#define OG_RUN_DIR   "/tmp_wbshd/og4224"
#define OG_RUN_PATH  OG_RUN_DIR "/opengated"

/* OG_TEMPS: the temperatures are part of the program, which starts them as a second process of its own (temps_look(), below). */
/* The temperatures on the rear screen while the camera is used, for a tool of its own (built with -DOG_THERMO, never installed;
 * the author's notes) or inside the program (OG_TEMPS). It reads the camera's table of sensors from the coprocessor once a second, with the 64-byte read the program
 * uses for open gate, and paints them in the picture of menus and symbols, the same way as the texts of the program: S for the sensor
 * and C for the body, one above the other, only the letters and a dark edge, in a colour that follows the temperature. It is not in
 * the clips. Nothing else of the camera is written. It runs beside a RAM test or without one, and ends by itself after four hours; inside
 * the program it ends with it.
 *
 * The table was found on this camera on 21-Dec-2026 by comparing it cold and hot: rows of 10 bytes, and the battery's charge, twice. */
#define OG_THERMO_PATH   "/tmp_wbshd/og_temp_watch.txt"
#define OG_THERMO_LOCK   "/tmp_wbshd/og_temp.lock"
#define OG_THERMO_BUSY   60          /* how it ends when another one is on the screen */
#define OG_THERMO_MS     0x7fffffffffffLL
#define OG_THERMO_MAX    200000L
#define OG_THERMO_NOTE   20000LL     /* between two lines of the file: twelve hours of use, and then it begins again */
#define OG_THERMO_EVERY  1000u       /* between two looks at the letters. The camera paints its picture anew and shows it some milliseconds later:
                                      * with 5 ms between looks the letters were seen to blink, on the camera, 22-Dec-2026 */
#define OG_THERMO_ASK    5u          /* one look in so many also asks the camera for its mode and where the pictures are */
#define OG_THERMO_ALL    100u        /* and one in so many looks at every row */
#define OG_THERMO_READ   1000LL
#define OG_THERMO_SETTLE 1500LL      /* after a change of the mode value: the camera is making its screens again */
#define OG_THERMO_SAME   4           /* times in a row that asking has to give the same two pictures before anything is painted in them */
#define THERMO_AT        0x011bc870u /* the table */
#define THERMO_LEN       0x60u
#define THERMO_PCT       0x011bc75cu
#define THERMO_PCT2      0x011bc7bcu
#define THERMO_X         448u        /* columns and widths are whole lines of the processor's cache: 32 pixels */
#define THERMO_W         96u
#define THERMO_Y         56u
#define THERMO_H         36u
#define THERMO_LINE      18u         /* from one line of text to the next */
#define THERMO_KEY       8u          /* the row that is looked at in each line: every letter has ink there */
#define THERMO_ROW       (THERMO_W * 2u)
#define THERMO_NONE      (-1000)
/* A point is red, green, blue and how solid it is, four bits each, as the colours of Studio's texts say; 0 is nothing at all. */
#define THERMO_EDGE      0x000du
#define THERMO_GREY      0xcccfu
#define THERMO_RED       0xf22fu
/* The degrees at which the camera switches itself off. Not known yet on this camera: it was still working with 61 and 65. Until they
 * are, red is never shown. */
#define THERMO_OFF_SENSOR 0
#define THERMO_OFF_BODY   0

struct thermo { int sensor, body, batt, pct; uint16_t raw[9]; };           /* tenths of a degree */

static int thermo_half(uint32_t v) { return v == 0xffffu || v > 300u ? THERMO_NONE : (int)v * 5 - 200; }
/* OpenGate Studio's table of Sony's thermistor. */
static int thermo_adc(uint32_t v) {
    static const int16_t lut[22] = { 1312, 1136, 1008, 908, 825, 752, 688, 630, 576, 525, 476, 429, 383, 338, 292, 245, 197, 146, 90, 29, -43, -133 };
    if (v < 100u || v > 940u) return THERMO_NONE;
    const uint32_t i = (v - 100u) / 40u;
    return i >= 21u ? lut[21] : lut[i] + (lut[i + 1u] - lut[i]) * (int)((v - 100u) % 40u) / 40;
}
/* 1 = read, and it is that table: the sensor's two forms say the same, the four of the body are thermistors, and the charge is there twice. */
static int thermo_read(struct opened *o, struct thermo *t) {
    static const uint8_t at[9] = { 0x00, 0x0a, 0x14, 0x16, 0x28, 0x3c, 0x50, 0x5c, 0x5e }, body[4] = { 0, 1, 5, 6 };
    struct og_ctx ctx;
    uint8_t b[THERMO_LEN], p[2], q[2];
    const int ok = ctx_open(&ctx, &o->libs, &o->im) == OG_OK && cp_read(&ctx, THERMO_AT, b, THERMO_LEN) == OG_OK &&
                   cp_read(&ctx, THERMO_PCT, p, 2) == OG_OK && cp_read(&ctx, THERMO_PCT2, q, 2) == OG_OK;
    ctx_close(&ctx);
    if (!ok) return 0;
    for (unsigned i = 0; i < 9; i++) t->raw[i] = (uint16_t)(b[at[i]] | b[at[i] + 1u] << 8);
    t->pct = p[0] | p[1] << 8;
    t->sensor = thermo_half(t->raw[3]);
    t->batt = thermo_half(t->raw[7]);
    t->body = THERMO_NONE;
    for (unsigned i = 0; i < 4; i++) {
        const int c = thermo_adc(t->raw[body[i]]);
        if (c == THERMO_NONE) return -1;
        if (c > t->body) t->body = c;
    }
    const int other = thermo_adc(t->raw[2]), apart = other - t->sensor;
    return other != THERMO_NONE && t->sensor != THERMO_NONE && apart <= 15 && apart >= -15 && t->pct >= 1 && t->pct <= 100 && !memcmp(p, q, 2) ? 1 : -1;
}

/* The two pictures of menus and symbols, found as show_osd_pill() finds them, but looked for each time. The camera paints one while it
 * shows the other, and then the two places change over: the lower address goes first here, so that this is not taken for a change. */
static int thermo_where(const struct og_im *im, int fd, uint64_t phys[2]) {
    static const uint64_t slot[2] = { OG_GRM_SL0_OFF, OG_GRM_SL1_OFF };
    uint64_t grm = 0, scr = 0;
    phys[0] = phys[1] = 0;
    if (im_read_u64(fd, im->libobj_base + OG_LIBOBJ_GRM_PTR_OFF, &grm) != 0 || grm < 0x10000ULL ||
        im_read_u64(fd, grm + 0x08ULL, &scr) != 0 || scr < 0x10000ULL) return 0;
    for (int i = 0; i < 2; i++) {
        uint64_t sl = 0;
        if (im_read_u64(fd, scr + slot[i], &sl) != 0 || sl < 0x10000ULL || im_read_u64(fd, sl + 0x18ULL, &phys[i]) != 0 ||
            phys[i] < 0x400000000ULL || phys[i] >= 0x500000000ULL - OG_OSD_BYTES || (phys[i] & 63u)) phys[i] = 0;
    }
    if (phys[1] < phys[0]) { const uint64_t p = phys[0]; phys[0] = phys[1]; phys[1] = p; }
    return phys[0] || phys[1];
}

struct strip {
    int       n, same, fresh;                              /* pictures mapped; times that asking gave the same; pictures the new text is not in yet */
    uint64_t  phys[2], seen[2];
    void     *map[2];
    size_t    len[2];
    uint16_t *fb[2];
    unsigned  paints;
};
static uint16_t g_strip[THERMO_H * THERMO_W];                                              /* the letters; 0 where the camera's picture stays */
static uint16_t g_strip_is[2][THERMO_H * THERMO_W];                                        /* what this program has put in each picture */
static uint16_t g_strip_under[2][THERMO_H * THERMO_W];                                     /* and what the camera had there */
static uint16_t g_strip_row[THERMO_W] __attribute__((aligned(64)));

/* White up to 40 degrees, yellow at 52, and from there towards orange. Red is only for the limit. */
static uint16_t thermo_color(int degrees, int limit) {
    if (limit && degrees >= limit) return THERMO_RED;
    const int blue = degrees <= 40 ? 15 : degrees >= 52 ? 0 : (52 - degrees) * 15 / 12;
    const int green = degrees <= 52 ? 15 : degrees >= 70 ? 7 : 15 - (degrees - 52) * 8 / 18;
    return (uint16_t)(0xf00fu | (unsigned)green << 8 | (unsigned)blue << 4);
}
/* Whole degrees that do not go back and forth when the temperature is between two of them. */
static int thermo_whole(int tenths, int shown) { return tenths >= shown * 10 - 5 && tenths < shown * 10 + 15 ? shown : tenths / 10; }

static uint16_t *strip_at(const struct strip *s, int i, uint32_t y) { return s->fb[i] + (THERMO_Y + y) * OG_OSD_W + THERMO_X; }
/* What the processor holds of the row goes, so that the next read brings what the camera has painted since. It loses nothing: what
 * this program writes is written through at once, in strip_put(). */
static const uint16_t *strip_get(const struct strip *s, int i, uint32_t y) {
    const uint8_t *p = (const uint8_t *)strip_at(s, i, y);
    for (uint32_t k = 0; k < THERMO_ROW; k += 64u) __asm__ volatile("dc civac, %0" :: "r"(p + k) : "memory");
    __asm__ volatile("dsb sy" ::: "memory");
    memcpy(g_strip_row, p, THERMO_ROW);
    return g_strip_row;
}
/* Are the letters there? */
static int strip_is_right(const struct strip *s, int i, int all) {
    if (s->fresh >> i & 1) return 0;
    for (uint32_t y = all ? 0 : THERMO_KEY; y < THERMO_H; y += all ? 1u : THERMO_LINE) {
        const uint16_t *row = strip_get(s, i, y);
        for (uint32_t x = 0; x < THERMO_W; x++)
            if (g_strip[y * THERMO_W + x] && row[x] != g_strip[y * THERMO_W + x]) return 0;
    }
    return 1;
}
/* The letters go in, and where there were others before, what the camera had comes back. A point that is not as this program left it
 * has been painted by the camera since: then that is what the camera has there. Only the points that change are written. */
static void strip_put(struct strip *s, int i) {
    for (uint32_t y = 0; y < THERMO_H; y++) {
        const uint16_t *row = strip_get(s, i, y);
        uint16_t *to = strip_at(s, i, y);
        int wrote = 0;
        for (uint32_t x = 0, k = y * THERMO_W; x < THERMO_W; x++, k++) {
            if (!g_strip_is[i][k] || row[x] != g_strip_is[i][k]) g_strip_under[i][k] = row[x];
            g_strip_is[i][k] = g_strip[k];
            const uint16_t want = g_strip[k] ? g_strip[k] : g_strip_under[i][k];
            if (row[x] != want) { to[x] = want; wrote = 1; }
        }
        if (wrote) dcache_clean_range(to, THERMO_ROW);
    }
    s->fresh &= ~(1 << i);
}
static void strip_line(uint32_t line, const char *text, uint16_t color) {
    static const uint8_t degree[7] = { 0x0c, 0x12, 0x12, 0x0c, 0, 0, 0 };
    for (uint32_t c = 0; text[c] && 2u + c * 12u + 11u <= THERMO_W; c++) {
        const uint8_t *g = text[c] == '*' ? degree : font5x7_glyph(text[c]);
        for (uint32_t y = 0; y < 14u; y++)
            for (uint32_t x = 0; x < 10u; x++)
                if (g[y / 2u] & (0x10u >> (x / 2u))) g_strip[(line * THERMO_LINE + 2u + y) * THERMO_W + 2u + c * 12u + x] = color;
    }
}
/* The edge: every free point beside a letter. */
static void strip_edge(void) {
    for (uint32_t y = 0; y < THERMO_H; y++)
        for (uint32_t x = 0; x < THERMO_W; x++) {
            int near = 0;
            if (g_strip[y * THERMO_W + x]) continue;
            for (uint32_t v = y ? y - 1u : 0; v <= y + 1u && v < THERMO_H; v++)
                for (uint32_t u = x ? x - 1u : 0; u <= x + 1u && u < THERMO_W; u++) near |= g_strip[v * THERMO_W + u] > THERMO_EDGE;
            if (near) g_strip[y * THERMO_W + x] = THERMO_EDGE;
        }
}
static void strip_unmap(struct strip *s) {
    for (int i = 0; i < 2; i++) {
        if (s->map[i]) munmap(s->map[i], s->len[i]);
        s->map[i] = NULL;
        s->fb[i] = NULL;
        s->phys[i] = 0;
    }
    memset(g_strip_is, 0, sizeof(g_strip_is));
    s->n = 0;
}
/* One look at the letters in both pictures: where they are not as they should be, the camera has painted since, and they go on top
 * again. Before anything is written it is asked anew which mode the camera is in and where the pictures are. */
static void strip_turn(struct strip *s, const struct og_im *im, int fd, unsigned turn, uint32_t mode) {
    uint64_t phys[2];
    uint32_t m = 0;
    const int ask = turn % OG_THERMO_ASK == 0;
    int wrong = 0;
    for (int i = 0; i < 2; i++) if (s->fb[i] && !strip_is_right(s, i, turn % OG_THERMO_ALL == 0)) wrong |= 1 << i;
    if (!ask && !wrong) return;
    if (im_read_u32(fd, im->appfw_base + OG_APPFW_SYSMODE_OFF, &m) != 0 || m != mode) return;
    const int known = thermo_where(im, fd, phys);
    if (known && s->n == 2 && phys[0] == phys[1] && (phys[0] == s->phys[0] || phys[0] == s->phys[1])) {      /* read in the middle of changing over */
        phys[0] = s->phys[0];
        phys[1] = s->phys[1];
    }
    if (!known) { s->same = 0; return; }
    if (!s->n || s->phys[0] != phys[0] || s->phys[1] != phys[1]) {       /* others than the ones it has: only when they stay */
        if (phys[0] != s->seen[0] || phys[1] != s->seen[1]) { s->same = 0; s->seen[0] = phys[0]; s->seen[1] = phys[1]; return; }
        if (ask && s->same < OG_THERMO_SAME) s->same++;
        if (s->same < OG_THERMO_SAME) return;
        strip_unmap(s);
        const int mfd = open("/dev/mem", O_RDWR);
        if (mfd < 0) return;
        for (int i = 0; i < (phys[1] == phys[0] ? 1 : 2); i++) {
            s->map[i] = map_osd_phys(mfd, phys[i], &s->fb[i], &s->len[i]);
            if (s->map[i]) s->n++;
        }
        close(mfd);
        s->phys[0] = phys[0];
        s->phys[1] = phys[1];
        wrong = 3;
    }
    for (int i = 0; i < 2; i++) if (s->fb[i] && wrong >> i & 1) { strip_put(s, i); s->paints++; }
}
/* Take them off, if the pictures are still the same two. */
static void strip_off(struct strip *s, const struct og_im *im, int fd) {
    uint64_t phys[2];
    memset(g_strip, 0, sizeof(g_strip));
    if (s->n && fd >= 0 && thermo_where(im, fd, phys) && phys[0] == s->phys[0] && phys[1] == s->phys[1])
        for (int i = 0; i < 2; i++) if (s->fb[i]) strip_put(s, i);
    strip_unmap(s);
    s->same = 0;
}

struct thermo_log { FILE *fp; long long t0; unsigned looks; long long late; };
static void thermo_note(struct thermo_log *l, uint32_t mode, int got, const struct thermo *t, const struct strip *s) {
    struct stat st;
    struct rusage u;
    memset(&u, 0, sizeof(u));
    (void)getrusage(RUSAGE_SELF, &u);
    if (stat(OG_THERMO_PATH, &st) == 0 && st.st_size >= OG_THERMO_MAX) {
        if (ftruncate(fileno(l->fp), 0) != 0) return;
        rewind(l->fp);
        fprintf(l->fp, "%s temperatures on the screen, begun again\n", OG_BODY_NAME);
    }
    fprintf(l->fp, "t=%lld mode=%u rc=%d raw=", now_ms() - l->t0, mode, got);
    for (unsigned i = 0; i < 9; i++) fprintf(l->fp, "%s%u", i ? "," : "", t->raw[i]);
    fprintf(l->fp, " pct=%d at=%llx,%llx paints=%u cpu_ms=%lld looks=%u late=%lld\n", t->pct, (unsigned long long)s->phys[0], (unsigned long long)s->phys[1],
            s->paints, (long long)(u.ru_utime.tv_sec + u.ru_stime.tv_sec) * 1000LL + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1000, l->looks, l->late);
    fflush(l->fp);
    l->late = 0;
}

static volatile sig_atomic_t g_thermo_hidden = 0;
static void thermo_hide(int sig) { (void)sig; g_thermo_hidden = !g_thermo_hidden; }
static int run_thermo(int hidden) {
    g_thermo_hidden = hidden;
    signal(SIGUSR1, thermo_hide);                          /* before anything else: the program may send it at any time */
    (void)prctl(PR_SET_PDEATHSIG, SIGTERM);                /* it goes when the program goes, however that ends */
    (void)prctl(PR_SET_NAME, "og_temp");                   /* the name and the lock of the tool of its own, whose reader works for this one too */
    const pid_t boss = getppid();
    int blank = 0;
    if (boss == 1) return 63;                              /* gone already */
    (void)setsid();                                        /* outlive the service program that started it */
    signal(SIGPIPE, SIG_IGN);
    signal(SIGHUP, SIG_IGN);
    signal(SIGINT, stop_signal);
    signal(SIGTERM, stop_signal);
    int lock = open(OG_THERMO_LOCK, O_WRONLY | O_CREAT, 0600);
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) != 0) return OG_THERMO_BUSY;           /* held until this ends: its helper stops it by this pid */
    char path[64];
    int n = snprintf(path, sizeof(path), "%-10d\n", (int)getpid());
    (void)!pwrite(lock, path, (size_t)n, 0);
    FILE *fp = fopen(OG_THERMO_PATH, "w");
    if (!fp) return 61;
    struct timespec wall = { 0, 0 };
    (void)clock_gettime(CLOCK_REALTIME, &wall);            /* the camera's clock, to match the lines with the clips */
    fprintf(fp, "%s temperatures on the screen, euid=%u, clock=%lld\n", OG_BODY_NAME, (unsigned)geteuid(), (long long)wall.tv_sec);
    static struct opened o;
    static struct strip s;
    struct thermo t = { 0 };
    int ok = open_all(fp, &o) == OG_OK;
    ctx_close(&o.ctx);                                     /* nothing is held between two readings */
    const int first = ok ? thermo_read(&o, &t) : 0;
    snprintf(path, sizeof(path), "/proc/%d/mem", o.im.pid);
    int fd = first == 1 ? open(path, O_RDONLY) : -1;
    fprintf(fp, "THERMO_START=%s\n", fd >= 0 ? "YES" : first < 0 ? "NO, what is there is not the table" : "NO");
    fflush(fp);
    if (fd < 0) { fclose(fp); return 62; }
    const long long t0 = now_ms();
    long long stable = t0, read_at = t0 - OG_THERMO_READ, noted = t0 - OG_THERMO_NOTE;
    long long before = t0;
    uint32_t mode = 0xffffffffu, reads = 0, bad = 0;
    int have = 0, got = first, shown[2] = { THERMO_NONE, THERMO_NONE };
    struct thermo_log l = { fp, t0, 0, 0 };
    const char *why = "stopped";
    for (unsigned turn = 0; !g_stop; turn++) {
        const long long now = now_ms();
        if (turn % 1000u == 0u && getppid() != boss) { why = "the program is gone"; break; }
        if (now - t0 > OG_THERMO_MS) { why = "four hours"; break; }
        uint32_t m = mode;
        if ((!have || turn % OG_THERMO_ASK == 0) && im_read_u32(fd, o.im.appfw_base + OG_APPFW_SYSMODE_OFF, &m) != 0) {
            fprintf(fp, "t=%lld camera application gone\n", now - t0);
            fflush(fp);
            strip_unmap(&s);
            have = 0;
            close(fd);
            fd = -1;
            while (fd < 0 && !g_stop && now_ms() - t0 <= OG_THERMO_MS) {      /* wait for the next one, as the resident program does */
                nap(1000000);
                memset(&o.im, 0, sizeof(o.im));
                o.im.pid = find_im_pid();
                if (o.im.pid <= 0 || find_im_maps(&o.im) != OG_OK) continue;
                snprintf(path, sizeof(path), "/proc/%d/mem", o.im.pid);
                fd = open(path, O_RDONLY);
            }
            if (fd < 0) break;
            fprintf(fp, "t=%lld camera application: pid %d\n", now_ms() - t0, o.im.pid);
            mode = 0xffffffffu;
            continue;
        }
        if (m != mode) {                                   /* the camera makes its screens again: nothing is touched, and it is painted anew later */
            if (have) thermo_note(&l, mode, got, &t, &s);  /* the last ones in the mode that is left: also if it was the heat that ended it */
            fprintf(fp, "t=%lld mode=%u\n", now - t0, m);
            fflush(fp);
            strip_unmap(&s);
            s.same = 0;
            mode = m;
            stable = now;
            noted = now - OG_THERMO_NOTE;                  /* a line at once in the new mode */
        }
        const int awake = (m == OG_MODE_PHOTO || m == OG_MODE_MOVIE) && now - stable >= OG_THERMO_SETTLE;
        if (!awake) {
            have = 0;
            nap(50000);
            before = now_ms();
            continue;
        }
        if (now - read_at >= OG_THERMO_READ) {
            read_at = now;
            reads++;
            got = thermo_read(&o, &t);
            if (got != 1) bad++;
            const int now2[2] = { got == 1 ? thermo_whole(t.sensor, shown[0]) : THERMO_NONE, got == 1 ? thermo_whole(t.body, shown[1]) : THERMO_NONE };
            if (blank) { have = 0; blank = g_thermo_hidden; }
            if (!have || memcmp(now2, shown, sizeof(shown)) != 0) {
                static const int limit[2] = { THERMO_OFF_SENSOR, THERMO_OFF_BODY };
                memset(g_strip, 0, sizeof(g_strip));
                for (unsigned i = 0; i < 2; i++) {
                    char text[8];
                    shown[i] = now2[i];
                    if (shown[i] == THERMO_NONE) snprintf(text, sizeof(text), "%c --", "SC"[i]);
                    else snprintf(text, sizeof(text), "%c %d*", "SC"[i], shown[i]);
                    strip_line(i, text, shown[i] == THERMO_NONE ? THERMO_GREY : thermo_color(shown[i], limit[i]));
                }
                strip_edge();
                s.fresh = 3;
            }
            have = 1;
            if (now - noted >= OG_THERMO_NOTE || got != 1) { thermo_note(&l, m, got, &t, &s); noted = now; }
        }
        if (now - before > l.late && have) l.late = now - before;
        before = now;
        l.looks++;
        if (g_thermo_hidden) {                             /* it goes on measuring and noting, and paints nothing */
            if (s.n) strip_off(&s, &o.im, fd);
            blank = 1;
            nap(20000);
            before = now_ms();
            continue;
        }
        strip_turn(&s, &o.im, fd, turn, mode);
        if (turn % 1000u == 0u) nap(OG_THERMO_EVERY); else usleep(OG_THERMO_EVERY);
    }
    strip_off(&s, &o.im, fd);
    fprintf(fp, "t=%lld reads=%u bad=%u paints=%u\nTHERMO_DONE %s\n", now_ms() - t0, reads, bad, s.paints, why);
    if (fd >= 0) close(fd);
    fclose(fp);
    return 0;
}

/* The temperatures on the screen are a second process of this same program, started from its copy in RAM: this one waits a tenth of a
 * second between two looks, and works for seconds on end when it switches; the letters need a look every millisecond. Side by side is
 * how both ran on the camera on 22-Dec-2026. They share nothing but the camera: each has its own messages and its own copy buffer. */
static char    **g_env = NULL;             /* what this program was started with: the libraries are found with it */
#define TEMPS_TRIES 5
#define TEMPS_AGAIN 60000LL
static pid_t     g_temps = 0;
static int       g_temps_hidden = 0, g_temps_tries = 0, g_temps_busy = 0;
static long long g_temps_at = 0, g_temps_since = 0;

static void temps_end(void) {
    if (g_temps <= 0) return;
    (void)kill(g_temps, SIGTERM);
    for (int t = 0; t < 100 && waitpid(g_temps, NULL, WNOHANG) == 0; t++) usleep(20000);
    g_temps = 0;
}
/* Once a tick. Ended by itself: again in a minute, a few times; while the tool of its own is on the screen, every minute, and noted once.
 * That it does not run is no trouble for open gate. */
static void temps_look(int ready) {
    int how = 0;
    if (g_temps > 0 && waitpid(g_temps, &how, WNOHANG) == g_temps) {
        const int busy = how == OG_THERMO_BUSY << 8;
        if (!busy || !g_temps_busy) event("temperatures: ended, 0x%x", how);
        g_temps_busy = busy;
        g_temps = 0;
        g_temps_at = now_ms() + TEMPS_AGAIN;
        if (now_ms() - g_temps_since > TEMPS_AGAIN || busy) g_temps_tries = 0;       /* it did run, or could not yet: only the starts in vain are counted */
    }
    if (g_temps || !ready || g_temps_tries >= TEMPS_TRIES || now_ms() < g_temps_at) return;
    g_temps_tries++;
    g_temps_since = now_ms();
    char *const args[] = { (char *)OG_RUN_PATH, (char *)"--thermo", (char *)(g_temps_hidden ? "hidden" : "shown"), NULL };
    const int rc = posix_spawn(&g_temps, OG_RUN_PATH, NULL, NULL, args, g_env);
    if (rc != 0) { g_temps = 0; g_temps_at = now_ms() + TEMPS_AGAIN; }
    if (!g_temps_busy) event("temperatures: start %d, error %d, pid %d", g_temps_tries, rc, (int)g_temps);
}
/* The button of open gate, held for as long, but in movie mode, where it does nothing else: hides them, or shows them again. */
static void temps_button(int movie, int down) {
    static unsigned held = 0;
    static int let_go = 0;
    if (!movie) { held = 0; let_go = 0; return; }          /* a press that began in photo mode is not for this */
    if (down <= 0) { held = 0; if (!down) let_go = 1; return; }       /* not read: neither let go nor held */
    if (!let_go || ++held < OG_HOLD_TICKS) return;
    held = 0;
    let_go = 0;
    g_temps_hidden = !g_temps_hidden;
    if (g_temps > 0) (void)kill(g_temps, SIGUSR1);
    event("temperatures: %s", g_temps_hidden ? "hidden" : "shown");
}


/*@CARD@*/
/*@BOOT_TIME@*/
/* A card can take a few seconds to appear. Only after ten seconds without one does this power-on count as "no card". */
static int card_present_patient(void) {
    for (int t = 0; t < 50; t++) {
        if (card_present()) return 1;
        usleep(200000);
    }
    return 0;
}

/* A file named OPENGATE.OFF on the card keeps open gate off, whatever the button does. */
static int card_says_off(void) {
    static char at[256];
    char p[256];
    if (find_sd_or_setting_file("OPENGATE.OFF", p, sizeof(p))) {
        memcpy(at, p, sizeof(at));
        return 1;
    }
    /* It was there: only "no such file" means that it is not any more. A card that does not answer changes nothing. */
    int fd = at[0] ? open(at, O_RDONLY) : -1;
    if (fd >= 0) close(fd);
    if (at[0] && (fd >= 0 || (errno != ENOENT && errno != ENOTDIR))) return 1;
    at[0] = 0;
    return 0;
}

/* One program at a time. A RAM test started while another copy is still putting the memory back waits for it.
 * Without the lock nothing goes on: two copies would write to the same memory. The file tells the USB tools whom to stop. */
static int take_lock(void) {
    int fd = open(OG_LOCK_PATH, O_WRONLY | O_CREAT, 0600);
    if (fd < 0) return 0;
    for (int t = 0; t < 150; t++) {
        if (flock(fd, LOCK_EX | LOCK_NB) == 0) {           /* held until this process ends */
            char pid[16];
            int n = snprintf(pid, sizeof(pid), "%-10d\n", (int)getpid());
            (void)!pwrite(fd, pid, (size_t)n, 0);
            return 1;
        }
        usleep(200000);
    }
    close(fd);
    return 0;
}

/* ------------------------------------------------------------------ apply or put back, and say so */

static int note_put(void *ctx)     { (void)ctx; return og_rules_begin(&g_rules, 1); }
static int note_restore(void *ctx) { (void)ctx; return og_rules_begin(&g_rules, 0); }
static int change_state(struct og_libs *libs, struct og_im *im, int on, uint32_t mode, const char *why, struct og_report *r) {
    struct og_ctx ctx;
    long long t0 = now_ms();
    memset(r, 0, sizeof(*r));
    int rc = ctx_open(&ctx, libs, im);
    if (rc == OG_OK) {
        struct og_io io = io_of(&ctx);
        g_change_mode = mode;                              /* the one the rules decided in */
        io.begin = on ? note_put : note_restore;
        if (on) planes_event("before", &io);
        {
            uint8_t c[8];
            if (on) {
                const int region = og_engine_region(&io);
                if (region >= 0) g_region = region;    /* if it is neither, the engine finds the same and writes nothing */
                og_engine_want(fast_for(OG_DIAL_MOVIE), OG_FILE_4224);
                event("the camera is set to %s", region == OG_PAL ? "PAL" : region == OG_NTSC ? "NTSC" : "neither NTSC nor PAL");
            }
            /* As in set_parts(). In photo mode the camera asks for another number, so this is not to be seen; if it is, it waits as for a picture in use. */
            if (g_region == OG_NTSC && cp_read(&ctx, OG_CLOCK_AT, c, sizeof(c)) == OG_OK && (load_le32(c) == OG_CLOCK_FAST || load_le32(c + 4) == OG_CLOCK_FAST)) {
                event("the clocks are still at rate number %u, asked for %u", load_le32(c), load_le32(c + 4));
                rc = OG_ERR_IN_MOVIE;
            }
        }
        if (rc == OG_OK)
        rc = og_engine_run(&io, on, r);
        if (on && rc == OG_OK) planes_event("after", &io);
    }
    ctx_close(&ctx);
    r->rc = rc;
    g_last_rc = rc;
    event("%s (%s): rc=%d cause=%d step=%d addr=0x%08x written=%u restored=%u lost=%u raw_pending=%d in %lld ms",
          on ? "OPEN GATE" : "FACTORY", why, rc, r->cause, r->fail_step, r->fail_addr,
          r->written, r->restored, r->lost, r->raw_pending, now_ms() - t0);
    TO_KERNEL("%s %s rc=%d", OG_RATE_TEXT, on ? "on" : "off", rc);
    return rc;
}

/* The text is only drawn in photo mode, so after a change that the dial cut short it is the lamp that tells. */
static void say_result(struct og_libs *libs, struct og_im *im, int fd_im_ro, int on, int rc) {
    if (rc == OG_OK && on) {
        tally_blink(libs, 2, 120, 120);
        show_osd_pill(im, fd_im_ro, OG_ON_SCREEN, 0x3f6fu, 1400);
    } else if (rc == OG_OK) {
        tally_blink(libs, 1, 450, 0);
        show_osd_pill(im, fd_im_ro, "NORMAL 16:9", 0x49ffu, 1100);
    } else {
        char text[32];
        snprintf(text, sizeof(text), (rc == OG_ERR_ROLLBACK_FAILED) ? OG_TEXT_BATT : (rc == OG_ERR_LEFT_HALF) ? OG_TEXT_BACK :
                 (rc == OG_ERR_IN_MOVIE) ? OG_TEXT_STUCK :
                 (rc == OG_ERR_IN_MOVIE) ? OG_TEXT_PHOTO : OG_TEXT_NO ": %d", -rc);
        tally_blink(libs, 5, 80, 80);
        show_osd_pill(im, fd_im_ro, text, OG_BAD_COLOR, 2500);
    }
}

static const struct og_safety_cfg *rules_cfg(void) { return g_ram_test ? NULL : &OG_CFG; }

static void remove_self(const char *why) {
    if (!still_here()) return;                            /* its name may be another file's by now */
    int rc = og_remove_self(&OG_CFG);
    for (int t = 0; rc != 0 && t < 10 && !g_stop; t++) {
        usleep(3000000);
        rc = og_remove_self(&OG_CFG);
    }
    event("%s: %s", rc == 0 ? "removed itself" : "could not remove itself, the next start tries again", why);
}

/* Asked to stop by the USB tools: the camera is up and well, so this was no failed start, however short. */
static int leave(int rc) {
    temps_end();
    if (!still_here()) return rc;
    if (!g_ram_test) og_clear_starts(&OG_CFG);
    if (g_rules.noted) og_clear_attempts(&OG_CFG);
    return rc;
}
/* It cannot work here. The note of this start stays: if three in a row come to nothing, the program goes. */
static int give_up(const char *stage, int rc) {
    boot_mark(stage);
    return g_stop ? leave(rc) : rc;
}

/* The power switch makes the coprocessor start again, and the main processor only sleeps: the encoder side stays at 4224, and the
 * next clip would be a 16:9 picture in a 3:2 frame, with no warning. The switch always shows: the mode value reads 0 for almost
 * four seconds, until the camera is up again, so then nothing has to be read to know. Taking the card out can do the same on other
 * bodies, and nothing announces it (/proc/snsc_boot_time does not start again on this camera): so three seconds after every change
 * of the mode value or of the card, and after an apply, look. */
static int coprocessor_reset(struct og_libs *libs, struct og_im *im) {
    struct og_ctx ctx;
    int gone = -1;
    if (ctx_open(&ctx, libs, im) == OG_OK) {
        struct og_io io = io_of(&ctx);
        gone = og_engine_gone(&io);
    }
    ctx_close(&ctx);
    return gone;
}

/* It runs from a copy of itself on the RAM disk, not from its file on /setting. While a program runs, the kernel keeps the file it
 * was started from in memory, with where that file was in the folder. Should the camera save a memory image then, and the program
 * be taken away later, waking from that image would bring back a file that is no longer there, and the kernel could hand it to a
 * new file that took its place in the folder (fat_build_inode looks for the place, not for the name: review of 20-dic, H3). A copy
 * in RAM is in the image with everything else, and started from it, nothing of /setting stays open. The same name: the USB tools
 * stop it by its name. If the copy cannot be made, or does not read back the same as the file it came from, it runs from /setting,
 * as it did before. Only the first copy of a power-on gets here. A RAM test does the same from its file on the RAM disk, so that the
 * camera runs all of this before anything is installed. */
/* What leave_parent() found, said once: before starting again from the copy, which finds nothing left to close. */
static void say_handed(void) {
    static int told = 0;
    if (told++) return;
    event("handed down and closed: %d, scheduler %d, nice %d:%s", g_handed_n, g_handed_sched, g_handed_nice, g_handed);
}

#define OG_RUN_MAX   (128 * 1024)
static void run_from_ram(const char *how) {
    static char a[4096], b[4096];
    const char *tmp = OG_RUN_PATH ".tmp";
    int in = open("/proc/self/exe", O_RDONLY);
    (void)mkdir(OG_RUN_DIR, 0700);
    (void)unlink(tmp);
    int out = in < 0 ? -1 : open(tmp, O_RDWR | O_CREAT | O_EXCL, 0700);
    int ok = out >= 0;
    ssize_t n, total = 0;
    while (ok && (n = read(in, a, sizeof(a))) > 0) {
        total += n;
        ok = total <= OG_RUN_MAX && write(out, a, (size_t)n) == n;
    }
    for (ssize_t at = 0; ok && at < total; at += n) {       /* both again, from the start: the same bytes, and no more */
        n = total - at < (ssize_t)sizeof(a) ? total - at : (ssize_t)sizeof(a);
        ok = pread(in, a, (size_t)n, at) == n && pread(out, b, (size_t)n, at) == n && memcmp(a, b, (size_t)n) == 0;
    }
    ok = ok && total > 0 && pread(out, b, 1, total) == 0;
    if (out >= 0) close(out);
    if (in >= 0) close(in);
    if (ok && rename(tmp, OG_RUN_PATH) == 0) {
        char *const args[] = { (char *)OG_RUN_PATH, (char *)how, (char *)"--from-ram", NULL };
        say_handed();
        execv(OG_RUN_PATH, args);
    }
    (void)unlink(tmp);
    event("it could not start from its copy (%d bytes, error %d): it runs from its file", (int)total, errno);
}

/* RAM test only: the mode values the camera goes through, and what the boot time says. Takes no time: a RAM test has to behave
 * exactly as the installed program does. */
static void watch(uint32_t sysmode) {
    static uint32_t mode = 0xffffffffu;
    static int lines = 0;
    if (sysmode == mode || lines >= 80) return;
    event("mode %d -> %u, boot time %lld", (int)mode, sysmode, read_boot_time());
    mode = sysmode;
    lines++;
}

int main(int argc, char **argv) {
    leave_parent();
    if (argc >= 2 && strcmp(argv[1], "--self-check") == 0) return run_self_check();
#ifndef OG_LEAN
    if (argc >= 2 && strcmp(argv[1], "--compat-check") == 0) return run_compat_check();
    if (argc >= 2 && strcmp(argv[1], "--probe") == 0) return run_probe();
    if (argc >= 2 && strcmp(argv[1], "--defects") == 0) return run_defects();
#endif
    if (argc >= 3 && strcmp(argv[1], "--thermo") == 0) return run_thermo(strcmp(argv[2], "hidden") == 0);
    g_env = argv + argc + 1;
    g_ram_test = (argc >= 2 && strcmp(argv[1], "--ram-test") == 0);
    int from_boot = (argc >= 2 && strcmp(argv[1], "--from-fserr") == 0);
    if (!g_ram_test && !from_boot) return 1;
    g_from_boot = from_boot;
    const int from_ram = argc >= 3 && strcmp(argv[2], "--from-ram") == 0;               /* the copy run_from_ram() started */

    if (from_boot && !from_ram) {
        /* startBTCore.sh runs again whenever Bluetooth does, the camera filming or not. So a copy that is not the first of this
         * power-on writes nothing at all to the flash. */
        daemonize();
        for (int t = 0; t < 300 && !ram_dir_writable(OG_CFG.ram_dir); t++) usleep(200000);
        enum og_claim c = (enum og_claim)og_claim_boot(&OG_CFG);
        if (c == OG_CLAIM_DOUBT && still_here() && og_note_start(&OG_CFG) != 0) remove_self("no RAM disk");
        if (c != OG_CLAIM_WON) return 0;
        run_from_ram(argv[1]);                             /* does not come back if the copy starts */
    }
    if (g_ram_test && !from_ram) run_from_ram(argv[1]);
    if (g_ram_test) (void)setsid();                        /* outlive the service program that started it */
    signal(SIGPIPE, SIG_IGN);
    signal(SIGHUP, SIG_IGN);
    signal(SIGINT, stop_signal);
    signal(SIGTERM, stop_signal);
    if (!take_lock()) { event("another copy did not stop, or the lock cannot be made"); return 5; }
    /* All of this program in memory, now and for as long as it runs, before anything else is loaded: should the camera ever save
     * a memory image with it running, the image holds all of it, and nothing of it has to be read again from a file that may be
     * gone by then. About 1 MB with the C library; memory locks are not passed on to a child, so after daemonize. */
    if (mlockall(MCL_CURRENT) != 0) event("memory lock: error %d", errno);
    event("running from %s", from_ram ? OG_RUN_PATH : argv[0]);
    /* The brakes, before anything else is looked for or done. A look at /setting first. It was there: the start line read its file a
     * moment ago. Not there now, twice, and it was taken away since: it goes, having written nothing. */
    g_seen = from_boot;
    if (from_boot && !still_here()) return 0;
    if (from_boot && (og_crash_gate(&OG_CFG) != OG_ACT_PROCEED || og_note_start(&OG_CFG) != 0)) {
        remove_self("two crashes, or two starts that ended early");
        return 0;
    }
    boot_mark_reset();
    boot_mark("exec");
    if (from_boot) {
        usleep(1000000);
        int dc = open("/proc/sys/vm/drop_caches", O_WRONLY);
        if (dc >= 0) { (void)!write(dc, "3\n", 2); close(dc); }
    }

    struct og_libs libs;
    memset(&libs, 0, sizeof(libs));
    for (int tries = 0; tries < 300 && !g_stop; tries++) {
        if (load_sony_libs(&libs) == OG_OK) break;
        nap(200000);
    }
    if (g_gone) return leave(0);
    if (!libs.osal_valloc || !libs.osal_dyn_id) return give_up("giveup_libs", 2);

    struct og_im im;
    memset(&im, 0, sizeof(im));
    int found = 0;
    for (int tries = 0; tries < 900 && !found && !g_stop; tries++) {
        im.pid = find_im_pid();
        found = im.pid > 0 && find_im_maps(&im) == OG_OK;
        if (!found) nap(200000);
    }
    if (g_gone) return leave(0);
    if (!found) return give_up("giveup_im", 3);
    boot_mark("camera_found");

    char mem_path[64];
    snprintf(mem_path, sizeof(mem_path), "/proc/%d/mem", im.pid);
    int fd_im_ro = open(mem_path, O_RDONLY);
    if (fd_im_ro < 0) return give_up("giveup_mem", 4);

    int inert = 0;
    if (!g_ram_test) {
        int card = card_present_patient();
        dump_card_probe(card);
        boot_mark(card ? "card=yes" : "card=no");
        if (!still_here()) return 0;                       /* nothing of it is in the camera yet */
        int act = og_safety_gate(&OG_CFG, card);
        if (act == OG_ACT_REMOVE) {
            remove_self("no card twice in a row");
            write_status_file(&im, 99, 0, "self_remove");
            return 0;
        }
        inert = (act == OG_ACT_RUN_STOCK);
    }
    og_rules_init(&g_rules, rules_cfg(), inert);
    event("start: %s %s rate=%s ram_test=%d inert=%d", OG_BODY_NAME, OG_PICTURE, OG_RATE_TEXT, g_ram_test, inert);
    if (!from_ram) say_handed();                        /* the copy finds nothing: said before it started */
    boot_mark(inert ? "inert_no_card" : "armed");
    write_status_file(&im, 99, 0, "armed");

    int was_movie = -1, was_off = 0, card_off = 0, count_planes = 0, card = -1, look = 0, tries = 0, blind = 0;
    uint32_t last_mode = 0xffffffffu, up = 0;
    long long key_seen = 0;

    for (uint32_t tick = 0;; tick++) {
        struct og_tick in;
        memset(&in, 0, sizeof(in));
        uint32_t sysmode = OG_SYSMODE_MOVIE;
        if (im_read_u32(fd_im_ro, im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) != 0) {
            int old_pid = im.pid;
            close(fd_im_ro);
            fd_im_ro = -1;
            while (fd_im_ro < 0) {                         /* the camera application went away: wait for the next one */
                if (g_stop && !g_rules.on && !g_rules.clean_pending) return leave(0);      /* otherwise it has to put back first */
                nap(500000);
                memset(&im, 0, sizeof(im));
                im.pid = find_im_pid();
                if (im.pid <= 0 || find_im_maps(&im) != OG_OK) continue;
                snprintf(mem_path, sizeof(mem_path), "/proc/%d/mem", im.pid);
                fd_im_ro = open(mem_path, O_RDONLY);
            }
            event("camera application: pid %d, was %d", im.pid, old_pid);
            if (im.pid != old_pid) og_rules_app_restarted(&g_rules);
            else if (!look) { look = OG_SETTLE_TICKS; tries = 0; }     /* the power switch may have gone by unseen */
            continue;
        }
        const int photo = (sysmode == OG_MODE_PHOTO), movie = (sysmode == OG_MODE_MOVIE);
        const int awake = photo || movie || sysmode == OG_MODE_USB;
        in.mode = sysmode;
        if (sysmode != last_mode) { look = OG_SETTLE_TICKS; tries = 0; }
        const int photo_before = last_mode == OG_MODE_PHOTO;
        last_mode = sysmode;
        if (from_boot && awake && ++up == OG_HEALTHY_TICKS && still_here()) og_clear_starts(&OG_CFG);
        if (sysmode == OG_MODE_OFF) was_off = 1;
        else if (awake && was_off) {
            was_off = 0;
            in.woke = 1;
            if (g_rules.on || g_rules.raw_pending) event("back from the power switch: the coprocessor is at factory again");
        }

        if (was_movie >= 0 && movie != was_movie && g_rules.on) {
            event("%s movie mode with open gate applied", movie ? "entered" : "left");
            count_planes = !movie;
            if (!movie) g_aside_fails = 0;             /* what could not be written in movie mode is tried again here, where it does no harm */
        }
        if (movie && g_rules.on) {
            g_half_after = follow_sensor(&libs, &im, fd_im_ro, was_movie != 1 || g_anew, photo_before || g_anew);
            g_anew = g_half_after == OG_BY_PHOTO && by_photo(&libs, &im, fd_im_ro);
            if (g_half_after >= 0) auto_half(&libs, &im, fd_im_ro);
        } else if (photo && g_rules.on && (og_engine_file() != OG_FILE_4224 || og_engine_fast() != fast_for(g_dial)) && !look && !blind && g_rules.settle >= OG_SETTLE_TICKS && !g_rules.hold && g_aside_fails < OG_ASIDE_TRIES) {
            if (set_parts(&libs, &im, fast_for(g_dial), OG_FILE_4224, OG_MODE_PHOTO) == OG_OK) g_ways_bad = 0;
        }
        tell_aside(&libs, &im, fd_im_ro, sysmode);
        was_movie = movie;
        if (count_planes && photo && g_rules.settle >= OG_SETTLE_TICKS && !g_rules.hold) {   /* read only, not during the switch, nor while the button is held */
            struct og_ctx ctx;
            count_planes = 0;
            if (ctx_open(&ctx, &libs, &im) == OG_OK) {
                struct og_io io = io_of(&ctx);
                planes_event("after movie", &io);
            }
            ctx_close(&ctx);
        }

        if (photo && tick % 20u == 0u && !g_rules.hold) find_key_addrs(fd_im_ro, &im);
        if (photo) in.key = read_toggle_pressed(fd_im_ro, &im);
        static unsigned steady = 0;
        steady = photo || movie ? steady + 1u : 0;
        temps_look(from_ram && steady >= OG_SETTLE_TICKS && !g_rules.hold && !g_stop);
        if (movie && tick % 20u == 0u) find_key_addrs(fd_im_ro, &im);
        temps_button(movie, movie ? read_toggle_pressed(fd_im_ro, &im) : -1);
        in.late = now_ms() - key_seen > OG_LATE_MS;
        key_seen = now_ms();
        /* Every two seconds, and in the tick in which the button does its work: the card may have just gone in. After the button, and
         * not in the middle of a press: a slow card must not make it look as if nobody had been watching the button. */
        if (photo && (g_rules.hold ? g_rules.hold + 1u >= OG_HOLD_TICKS : tick % 20u == 0u)) card_off = card_says_off();
        in.card_off = card_off;
        /* og_rules_tick takes the crash note away in this tick: after a wake, or 20 s after the last change */
        if (g_rules.noted && awake && (in.woke || g_rules.healthy + 1u >= OG_HEALTHY_TICKS)) (void)still_here();
        in.stop = g_stop ? 1 : 0;

        if (tick % 10u == 0u) {
            int c = card_present();
            if (c != card) {
                if (card >= 0) { look = OG_SETTLE_TICKS; tries = 0; }
                event("card: %d (%s)", c, g_card_diag);
                card = c;
            }
        }
        if (look && awake && --look == 0 && g_rules.on) {
            int gone = coprocessor_reset(&libs, &im);
            blind = gone < 0 && ++tries < OG_LOOK_TRIES;       /* until a look says something, whatever happens in between */
            if (blind) look = 10;
            else {
                tries = 0;
                in.gone = gone != 0;
                if (gone) event(gone > 0 ? "the coprocessor is at factory again" : "the coprocessor cannot be read");
            }
        }
        in.blind = blind && g_rules.on;
        if (g_ram_test) watch(sysmode);

        enum og_do what = og_rules_tick(&g_rules, &in);
        if (what == OG_DO_REMOVE) {                        /* the crash note could not be written: do not go on */
            remove_self("the crash note cannot be written");
            write_status_file(&im, sysmode, in.key, "note_failed_self_remove");
            return 0;
        }
        if (what == OG_DO_EXIT) {
            event("stopped");
            write_status_file(&im, sysmode, 0, "stopped");
            return leave(0);
        }
        static int said;                                   /* that it has to go to photo mode: then it is also said when it is done */
        if (what == OG_DO_WARN) {
            tally_blink(&libs, 3, 80, 80);
            if (movie && g_rules.clean_pending) {          /* switched on again in movie mode, or a change cut in half: the light alone does not say it */
                said = 1;
                text_in_movie(&libs, &im, fd_im_ro, OG_TEXT_STOP, OG_BAD_COLOR, 2500);
            }
            if (photo && g_rules.fails >= OG_FAILS_WARN) show_osd_pill(&im, fd_im_ro, OG_TEXT_BATT, OG_BAD_COLOR, 2500);   /* it has tried by itself, and cannot */
        }
        if (what == OG_DO_APPLY && !still_here()) what = OG_DO_NOTHING;          /* it has gone: no open gate, and no note for it */
        if (what == OG_DO_RESTORE) (void)still_here();     /* gone: the factory state goes back all the same, with no note */
        if (what == OG_DO_APPLY || what == OG_DO_RESTORE) {
            int on = (what == OG_DO_APPLY), asked = g_rules.by_button;
            struct og_report r;
            int rc = change_state(&libs, &im, on, sysmode, asked ? "button" : "automatic", &r);
            og_rules_result(&g_rules, on, rc, r.raw_pending);
            if (rc != OG_OK) g_fail_count++;
            else if (on) g_on_count++;
            else g_off_count++;
            if (said && !on && rc == OG_OK) { asked = 1; said = 0; }
            if (asked) say_result(&libs, &im, fd_im_ro, on, rc);
            look = OG_SETTLE_TICKS;                        /* for these seconds nobody was looking at the mode value */
            tries = 0;
            write_status_file(&im, sysmode, in.key, on ? "open_gate_asked" : "factory_asked");
        }
        if ((tick % 50u) == 0u) write_status_file(&im, sysmode, in.key, "running");
        nap(OG_POLL_US);
    }
}
