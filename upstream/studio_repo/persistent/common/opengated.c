/* Standalone Sony BIONZ XR permanent Open-Gate daemon (/setting/opengated).
 * Parameterized via body_config.h (FX3 7.02, ZV-E1 2.02).
 *
 * Launched at cold boot in the background from /usr/bin/startBTCore.sh (guarded line
 * `[ -x /setting/opengated ] && /setting/opengated --from-fserr ... &`), then captured across
 * normal sleep/wake cycles in Sony's nflasha5 Warm Boot Image hibernation snapshot.
 * Zero Sony ELF binaries are modified on flash. All imaging/encoder/muxer/display patches
 * remain 100% volatile RAM-only, guarded by sysmode != OG_SYSMODE_MOVIE and og_safety.{c,h}.
 *
 * GPLv3 — derived from ImweBa/fx3a-open-gate V8 and ArcaneLantern/{fx3,zve1}-open-gate-test.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <dirent.h>
#include <dlfcn.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/ioctl.h>

#include "body_config.h"
#include "og_sites.h"
#include "og_l5_records.h"
#include "og_safety.h"
#if OG_HAS_DMMWB
#include "og_dmmwb.h"
#endif

enum {
    OG_OK                  = 0,
    OG_ERR_BAD_MODE        = -1,
    OG_ERR_IN_MOVIE        = -2,
    OG_ERR_DLSYM           = -3,
    OG_ERR_MAPS            = -4,
    OG_ERR_DMM_ALLOC       = -5,
    OG_ERR_OPEN            = -6,
    OG_ERR_MMAP            = -7,
    OG_ERR_FOREIGN         = -8,
    OG_ERR_IO              = -9,
    OG_ERR_ROLLBACK_FAILED = -10,
    OG_ERR_PERSIST         = -11,
    OG_ERR_ICACHE          = -12,
    OG_ERR_NO_IM           = -13,
    OG_ERR_DMM_BUSY        = -14,
};

enum {
    OG_MODE_OFF       = 0,  /* Normal (stock 16:9) */
    OG_MODE_OPEN_GATE = 1,  /* Open Gate 3:2 (+ 3:2 playback if OG_HAS_PLAYBACK) */
    OG_MODE_COUNT     = 2,
};

#define OG_OSD_W           640u
#define OG_OSD_H           480u
#define OG_OSD_PIXELS      (OG_OSD_W * OG_OSD_H)
#define OG_OSD_BYTES       (OG_OSD_PIXELS * 2u)
#define OG_VIPT_ALIGN      0x200000ULL
#define OG_PAGE_SIZE       4096ULL
#define OG_DMM_BUF_SIZE    0x1000u
#define OG_DMA_LINE        64u

#define OG_POLL_US         100000u   /* 100 ms poll interval */
#define OG_HOLD_TICKS      15u       /* ~1.5 s continuous hold to toggle */
#define OG_LOCK_PATH       "/tmp_wbshd/opengated.lock"
#define OG_STATUS_PATH     "/tmp_wbshd/opengated_status.txt"
#define OG_BOOT_PATH       "/setting/opengated_boot.txt"
#define OG_SELFCHECK_PATH  "/tmp_wbshd/opengated_selfcheck.txt"
#define OG_COMPAT_PATH     "/tmp_wbshd/opengated_compat.txt"
#define OG_PROBE_PATH      "/tmp_wbshd/opengated_probe.txt"

typedef int (*osal_valloc_fn)(uint32_t qid, void **out_msg, uint32_t size, uint32_t flag);
typedef int (*osal_set_src_fn)(void *msg, uint32_t src_qid);
typedef int (*osal_snd_msg_fn)(uint32_t qid, void *msg);
typedef int (*osal_snd_sync_fn)(uint32_t qid, void *msg);
typedef int (*osal_rcv_tmo_fn)(uint32_t qid, void **out_msg, uint32_t tmo_ms);
typedef int (*osal_free_msg_fn)(uint32_t qid, void *msg);
typedef int (*osal_dyn_id_fn)(uint32_t cmd, uint32_t arg1, uintptr_t arg2);

struct og_libs {
    void             *h_uipc;
    osal_valloc_fn    osal_valloc;
    osal_set_src_fn   osal_set_src;
    osal_snd_msg_fn   osal_snd_msg;
    osal_snd_sync_fn  osal_snd_sync;
    osal_rcv_tmo_fn   osal_rcv_tmo;
    osal_free_msg_fn  osal_free_msg;
    osal_dyn_id_fn    osal_dyn_id;
};

struct og_im {
    int      pid;
    uint64_t libmpr_base;
    uint64_t appfw_base;
    uint64_t libobj_base;
    uint64_t key_addrs[8];
    int      key_count;
};

struct og_ctx {
    struct og_libs *libs;
    struct og_im   *im;
    uint64_t        dmm_phys;
    uint32_t        dmm_id;
    int             dmm_held;
    int             fd_mem_sync;
    int             fd_mem;
    int             fd_im_mem;
    uint8_t        *dmm_map;
    uint32_t        cp_cache_line;
    int             cp_cache_valid;
    uint8_t         cp_cache[OG_DMA_LINE];
};

static uint8_t   g_start_state[OG_SITE_COUNT];
static uint16_t  g_touched[OG_SITE_COUNT];
static uint32_t  g_cur_mode = OG_MODE_OFF;
static uint32_t  g_want_mode = OG_MODE_OFF;
static int       g_applied_once = 0;
static int       g_splash_shown = 0;
static long long g_last_boot_time = -1;
static char      g_splash_diag[192] = "none";
static int       g_last_rc = 0;
static uint32_t  g_toggle_count = 0;
static uint32_t  g_apply_count = 0;
static int       g_ae_inert = 0;
static int       g_ae_noted = 0;
static uint32_t  g_last_apply_tick = 0;

static volatile sig_atomic_t g_ram_test = 0;
static volatile sig_atomic_t g_stop = 0;
static void ram_test_signal(int sig) { (void)sig; g_stop = 1; }

static uint64_t read_ctr_el0(void) {
    uint64_t v;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(v));
    return v;
}

static uint32_t load_le32(const uint8_t *b) {
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) |
           ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

static int file_exists(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    close(fd);
    return 1;
}

static int find_sd_or_setting_file(const char *filename, char *out_path, size_t cap) {
    FILE *mf = fopen("/proc/mounts", "r");
    if (mf) {
        char line[512];
        while (fgets(line, sizeof(line), mf)) {
            char dev[128], mnt[192], fstype[64];
            if (sscanf(line, "%127s %191s %63s", dev, mnt, fstype) == 3) {
                if (strcmp(fstype, "vfat") == 0 || strcmp(fstype, "exfat") == 0 ||
                    strcmp(fstype, "msdos") == 0 || strncmp(fstype, "fuse", 4) == 0 ||
                    strncmp(dev, "/dev/mmc", 8) == 0 || strncmp(mnt, "/image_ms", 9) == 0 ||
                    strncmp(mnt, "/mnt/sd", 7) == 0) {
                    int n = snprintf(out_path, cap, "%s/%s", mnt, filename);
                    if (n > 0 && (size_t)n < cap && file_exists(out_path)) {
                        fclose(mf);
                        return 1;
                    }
                }
            }
        }
        fclose(mf);
    }
    static const char *const dirs[] = {
        "/image_msa", "/image_msb", "/mnt/sd0", "/mnt/sd1", "/setting"
    };
    for (size_t i = 0; i < sizeof(dirs) / sizeof(dirs[0]); i++) {
        int n = snprintf(out_path, cap, "%s/%s", dirs[i], filename);
        if (n > 0 && (size_t)n < cap && file_exists(out_path)) return 1;
    }
    return 0;
}

static int check_override(uint32_t *out_mode) {
    char p[256];
    if (find_sd_or_setting_file("OPENGATE.OFF", p, sizeof(p))) { *out_mode = OG_MODE_OFF; return 1; }
    if (find_sd_or_setting_file("OPENGATE.ON",  p, sizeof(p))) { *out_mode = OG_MODE_OPEN_GATE; return 1; }
    return 0;
}

static int load_sony_libs(struct og_libs *libs) {
    memset(libs, 0, sizeof(*libs));
    libs->h_uipc = dlopen("/usr/lib/libosal_uipc.so", RTLD_NOW | RTLD_GLOBAL);
    if (!libs->h_uipc) return OG_ERR_DLSYM;
    libs->osal_valloc   = (osal_valloc_fn)dlsym(libs->h_uipc, "osal_valloc_msg_wait");
    libs->osal_set_src  = (osal_set_src_fn)dlsym(libs->h_uipc, "osal_set_msg_src");
    libs->osal_snd_msg  = (osal_snd_msg_fn)dlsym(libs->h_uipc, "osal_snd_msg");
    libs->osal_snd_sync = (osal_snd_sync_fn)dlsym(libs->h_uipc, "osal_snd_sync_msg");
    libs->osal_rcv_tmo  = (osal_rcv_tmo_fn)dlsym(libs->h_uipc, "osal_rcv_msg_tmo");
    libs->osal_free_msg = (osal_free_msg_fn)dlsym(libs->h_uipc, "osal_free_msg");
    libs->osal_dyn_id   = (osal_dyn_id_fn)dlsym(libs->h_uipc, "osal_dynamic_id");
    if (!libs->osal_valloc || !libs->osal_set_src || !libs->osal_snd_msg ||
        !libs->osal_snd_sync || !libs->osal_rcv_tmo || !libs->osal_free_msg || !libs->osal_dyn_id) {
        return OG_ERR_DLSYM;
    }
    return OG_OK;
}

/* Pure-UIPC implementation of libsencore.so _Z9dmm_allocjPj */
static uint64_t og_dmm_alloc(struct og_libs *libs, uint32_t size, uint32_t *out_id) {
    uint32_t reply_qid = 0;
    if (libs->osal_dyn_id(42u, 0x3du, (uintptr_t)&reply_qid) != 0) return 0;

    void *msg = NULL;
    if (libs->osal_valloc(0x0061003cu, &msg, 40u, 1u) != 0 || !msg) {
        (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
        return 0;
    }
    (void)libs->osal_set_src(msg, reply_qid);
    uint8_t *m = (uint8_t *)msg;
    *(uint16_t *)(m + 0x00) = 0x20u;
    *(uint32_t *)(m + 0x04) = 0x192u;
    *(uint32_t *)(m + 0x0c) = 10000u;
    *(uint16_t *)(m + 0x14) = (uint16_t)size;
    *(uint16_t *)(m + 0x16) = 1u;

    if (libs->osal_snd_msg(0x0061003cu, msg) != 0) {
        (void)libs->osal_free_msg(0x0061003cu, msg);
        (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
        return 0;
    }

    void *rep = NULL;
    uint64_t phys = 0;
    if (libs->osal_rcv_tmo(reply_qid, &rep, 10000u) == 0 && rep) {
        uint8_t *r = (uint8_t *)rep;
        int16_t status = *(int16_t *)(r + 0x02);
        uint32_t got_sz = *(uint32_t *)(r + 0x20);
        if (status == 0 && size <= got_sz) {
            if (out_id) *out_id = *(uint32_t *)(r + 0x0c);
            phys = *(uint64_t *)(r + 0x18);
        }
        (void)libs->osal_free_msg(reply_qid, rep);
    }
    (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
    return phys;
}

static void og_dmm_free(struct og_libs *libs, uint32_t id) {
    uint32_t reply_qid = 0;
    if (libs->osal_dyn_id(42u, 0x3du, (uintptr_t)&reply_qid) != 0) return;

    void *msg = NULL;
    if (libs->osal_valloc(0x0061003cu, &msg, 40u, 1u) != 0 || !msg) {
        (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
        return;
    }
    (void)libs->osal_set_src(msg, reply_qid);
    uint8_t *m = (uint8_t *)msg;
    *(uint16_t *)(m + 0x00) = 0x23u;
    *(uint32_t *)(m + 0x08) = id;
    *(uint16_t *)(m + 0x16) = 2u;

    if (libs->osal_snd_msg(0x0061003cu, msg) != 0) {
        (void)libs->osal_free_msg(0x0061003cu, msg);
        (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
        return;
    }
    void *rep = NULL;
    if (libs->osal_rcv_tmo(reply_qid, &rep, 10000u) == 0 && rep) {
        (void)libs->osal_free_msg(reply_qid, rep);
    }
    (void)libs->osal_dyn_id(74u, 0u, (uintptr_t)reply_qid);
}

static int og_sen_control_cache_cp(struct og_libs *libs, uint32_t dir, uint64_t cp_addr, uint32_t size) {
    void *msg = NULL;
    if (libs->osal_valloc(0x928a0770u, &msg, 0x150u, 1u) != 0 || !msg) return -1;
    uint8_t *m = (uint8_t *)msg;
    *(uint64_t *)(m + 0x18) = cp_addr;
    *(uint32_t *)(m + 0x20) = size;
    *(uint16_t *)(m + 0x26) = (dir != 0u) ? 1u : 0u;
    int rc = libs->osal_snd_sync(0x928a0770u, msg);
    int ok = (rc == 0 && m[1] == 1u);
    (void)libs->osal_free_msg(0x928a0770u, msg);
    return ok ? 0 : -1;
}

static int og_sen_control_dmm_cp(struct og_libs *libs, uint32_t dir, uint8_t mode, uint64_t *addr, uint32_t size) {
    void *msg = NULL;
    if (libs->osal_valloc(0x928a0770u, &msg, 0x150u, 1u) != 0 || !msg) return -1;
    uint8_t *m = (uint8_t *)msg;
    m[0] = mode;
    *(uint64_t *)(m + 0x18) = *addr;
    *(uint32_t *)(m + 0x20) = size;
    *(uint16_t *)(m + 0x26) = (dir == 0u) ? 0x10u : 0x11u;
    int rc = libs->osal_snd_sync(0x928a0770u, msg);
    int ok = (rc == 0 && m[1] == 1u);
    if (ok && mode == 1u) {
        *addr = *(uint64_t *)(m + 0x10);
    }
    (void)libs->osal_free_msg(0x928a0770u, msg);
    return ok ? 0 : -1;
}

static uint32_t og_sen_dma_transfer(struct og_libs *libs, uint32_t dir, uint64_t src, uint64_t dst, uint32_t size) {
    uint64_t cp_addr = (dir == 0u) ? src : dst;
    if (og_sen_control_cache_cp(libs, dir, cp_addr, size) != 0) return 1u;

    uint64_t mapped = cp_addr;
    int need_dmm_cp = (cp_addr >= 0xf0000000ULL && cp_addr <= 0xffffffffULL);
    if (need_dmm_cp) {
        if (og_sen_control_dmm_cp(libs, dir, 1u, &mapped, size) != 0) return 2u;
        if (dir == 0u) src = mapped;
        else           dst = mapped;
    }

    int fd = open("/dev/pcidma", O_RDWR);
    if (fd < 0) return 3u;

    struct {
        uint8_t  b0;
        uint8_t  b1;
        uint8_t  dir;
        uint8_t  b3;
        uint32_t size;
        uint64_t src;
        uint64_t dst;
    } req;
    memset(&req, 0, sizeof(req));
    req.b0   = 0u;
    req.b1   = 5u;
    req.dir  = (uint8_t)dir;
    req.size = size;
    req.src  = src;
    req.dst  = dst;

    int rc = ioctl(fd, 0x40185001UL, &req);
    close(fd);
    if (rc != 0) return 4u;

    if (cp_addr > 0xefffffffULL) {
        if (og_sen_control_dmm_cp(libs, dir, 8u, &mapped, size) != 0) return 5u;
    }
    return 0u;
}

static int indctr_set_led(struct og_libs *libs, uint32_t led_id, int on) {
    if (!libs->osal_valloc || !libs->osal_set_src || !libs->osal_snd_msg) return -1;
    void *msg = NULL;
    int rc = libs->osal_valloc(0x807e002fU, &msg, 36, 1);
    if (rc != 0 || !msg) return -2;
    libs->osal_set_src(msg, 0x807e0030U);
    uint32_t *m = (uint32_t *)msg;
    memset(m, 0, 36);
    m[0] = 1u;
    m[1] = led_id;
    m[2] = 0u;
    m[3] = on ? 1u : 0u;
    m[4] = 0xffffffffu;
    m[5] = 0xffffffffu;
    rc = libs->osal_snd_msg(0x807e002fU, msg);
    if (rc != 0 && libs->osal_free_msg) {
        libs->osal_free_msg(0x807e002fU, msg);
    }
    return rc;
}

static void tally_blink(struct og_libs *libs, uint32_t count, uint32_t on_ms, uint32_t off_ms) {
    static const uint32_t leds[4] = OG_TALLY_LEDS;
    for (uint32_t k = 0; k < count; k++) {
        for (int i = 0; i < 4; i++) (void)indctr_set_led(libs, leds[i], 1);
        usleep(on_ms * 1000u);
        for (int i = 0; i < 4; i++) (void)indctr_set_led(libs, leds[i], 0);
        if (k + 1u < count) usleep(off_ms * 1000u);
    }
}

static int find_im_pid(void) {
    DIR *d = opendir("/proc");
    if (!d) return -1;
    struct dirent *de;
    int found = -1;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] < '0' || de->d_name[0] > '9') continue;
        char path[64], comm[64];
        snprintf(path, sizeof(path), "/proc/%s/comm", de->d_name);
        int fd = open(path, O_RDONLY);
        if (fd < 0) continue;
        ssize_t n = read(fd, comm, sizeof(comm) - 1);
        close(fd);
        if (n > 0) {
            comm[n] = '\0';
            if (strncmp(comm, "im.elf", 6) == 0 && (comm[6] == '\n' || comm[6] == '\0')) {
                found = atoi(de->d_name);
                break;
            }
        }
    }
    closedir(d);
    return found;
}

static int find_im_maps(struct og_im *im) {
    char path[64];
    snprintf(path, sizeof(path), "/proc/%d/maps", im->pid);
    FILE *fp = fopen(path, "r");
    if (!fp) return OG_ERR_MAPS;

    im->libmpr_base = 0;
    im->appfw_base  = 0;
    im->libobj_base = 0;
    char line[512];
    while (fgets(line, sizeof(line), fp) != NULL) {
        if (!strstr(line, " 00000000 ")) continue;
        unsigned long long start = 0;
        if (sscanf(line, "%llx-", &start) != 1) continue;
        if (!im->libmpr_base && strstr(line, "libmpr.so")) im->libmpr_base = (uint64_t)start;
        if (!im->appfw_base  && strstr(line, "appFw.so"))  im->appfw_base  = (uint64_t)start;
        if (!im->libobj_base && strstr(line, "libObj.so")) im->libobj_base = (uint64_t)start;
        if (im->libmpr_base && im->appfw_base && im->libobj_base) break;
    }
    fclose(fp);
    return (im->libmpr_base && im->appfw_base && im->libobj_base) ? OG_OK : OG_ERR_MAPS;
}

static int im_read_u32(int fd_mem, uint64_t addr, uint32_t *out) {
    return (pread(fd_mem, out, 4, (off_t)addr) == 4) ? 0 : -1;
}

static int im_read_u64(int fd_mem, uint64_t addr, uint64_t *out) {
    return (pread(fd_mem, out, 8, (off_t)addr) == 8) ? 0 : -1;
}

static int find_key_addrs(int fd_mem, struct og_im *im) {
    im->key_count = 0;
    uint64_t infra = 0;
    if (im_read_u64(fd_mem, im->libobj_base + OG_LIBOBJ_INFRA_PTR_OFF, &infra) != 0 || infra < 0x10000ULL) {
        return 0;
    }
    uint64_t node = 0;
    if (im_read_u64(fd_mem, infra + 0xf0ULL, &node) != 0) return 0;

    for (int hop = 0; hop < 64 && node >= 0x10000ULL; hop++) {
        uint32_t cnt = 0;
        uint64_t arr = 0, next = 0;
        if (im_read_u64(fd_mem, node + 0x00ULL, &next) != 0) break;
        if (im_read_u32(fd_mem, node + 0x40ULL, &cnt)  != 0) break;
        if (im_read_u64(fd_mem, node + 0x48ULL, &arr)  != 0) break;
        if (cnt > 0 && cnt <= 4096 && arr >= 0x10000ULL) {
            uint8_t chunk[32 * 0x50];
            uint32_t i = 0;
            while (i < cnt) {
                uint32_t take = cnt - i;
                if (take > 32) take = 32;
                ssize_t got = pread(fd_mem, chunk, take * 0x50u, (off_t)(arr + (uint64_t)i * 0x50ULL));
                if (got != (ssize_t)(take * 0x50u)) break;
                for (uint32_t j = 0; j < take; j++) {
                    uint32_t kc = load_le32(chunk + j * 0x50u + 0x04u);
                    if (kc == OG_KEY_TOGGLE && im->key_count < 8) {
                        im->key_addrs[im->key_count++] = arr + (uint64_t)(i + j) * 0x50ULL + 0x14ULL;
                    }
                }
                i += take;
            }
        }
        node = next;
    }
    return im->key_count;
}

static int read_toggle_pressed(int fd_mem, struct og_im *im) {
    if (im->key_count == 0) {
        find_key_addrs(fd_mem, im);
    }
    for (int i = 0; i < im->key_count; i++) {
        uint32_t v = 0;
        if (im_read_u32(fd_mem, im->key_addrs[i], &v) == 0 && (v == 1u || v == 2u)) {
            return 1;
        }
    }
    return 0;
}

static int ctx_open(struct og_ctx *ctx, struct og_libs *libs, struct og_im *im) {
    memset(ctx, 0, sizeof(*ctx));
    ctx->libs = libs;
    ctx->im = im;
    ctx->fd_mem_sync = -1;
    ctx->fd_mem = -1;
    ctx->fd_im_mem = -1;

    ctx->dmm_phys = og_dmm_alloc(libs, OG_DMM_BUF_SIZE, &ctx->dmm_id);
    if (ctx->dmm_phys < 0x400000000ULL || ctx->dmm_phys >= 0x500000000ULL) {
        return OG_ERR_DMM_ALLOC;
    }
    ctx->dmm_held = 1;

    ctx->fd_mem_sync = open("/dev/mem", O_RDWR | O_SYNC);
    if (ctx->fd_mem_sync < 0) return OG_ERR_OPEN;
    void *m = mmap(NULL, OG_DMM_BUF_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED,
                   ctx->fd_mem_sync, (off_t)(ctx->dmm_phys & ~0xFFFULL));
    if (m == MAP_FAILED) return OG_ERR_MMAP;
    ctx->dmm_map = (uint8_t *)m + (ctx->dmm_phys & 0xFFFULL);

    ctx->fd_mem = open("/dev/mem", O_RDWR);
    if (ctx->fd_mem < 0) return OG_ERR_OPEN;

    char p[64];
    snprintf(p, sizeof(p), "/proc/%d/mem", im->pid);
    ctx->fd_im_mem = open(p, O_RDWR);
    if (ctx->fd_im_mem < 0) return OG_ERR_OPEN;
    return OG_OK;
}

static void ctx_close(struct og_ctx *ctx) {
    if (ctx->fd_im_mem >= 0) close(ctx->fd_im_mem);
    if (ctx->fd_mem >= 0) close(ctx->fd_mem);
    if (ctx->dmm_map) {
        munmap((void *)((uintptr_t)ctx->dmm_map & ~(uintptr_t)0xFFFULL), OG_DMM_BUF_SIZE);
    }
    if (ctx->fd_mem_sync >= 0) close(ctx->fd_mem_sync);
    if (ctx->dmm_held && ctx->libs && ctx->libs->osal_dyn_id) {
        og_dmm_free(ctx->libs, ctx->dmm_id);
    }
    ctx->dmm_held = 0;
}

static int cp_read(struct og_ctx *ctx, uint32_t cp_addr, uint8_t *out, uint32_t len) {
    uint32_t done = 0;
    while (done < len) {
        uint32_t cur = cp_addr + done;
        uint32_t line = cur & ~(OG_DMA_LINE - 1u);
        uint32_t loff = cur - line;
        uint32_t chunk = OG_DMA_LINE - loff;
        if (chunk > len - done) chunk = len - done;
        if (!ctx->cp_cache_valid || ctx->cp_cache_line != line) {
            if (og_sen_dma_transfer(ctx->libs, 0, (uint64_t)line, ctx->dmm_phys, OG_DMA_LINE) != 0) {
                ctx->cp_cache_valid = 0;
                return OG_ERR_IO;
            }
            memcpy(ctx->cp_cache, ctx->dmm_map, OG_DMA_LINE);
            ctx->cp_cache_line = line;
            ctx->cp_cache_valid = 1;
        }
        memcpy(out + done, ctx->cp_cache + loff, chunk);
        done += chunk;
    }
    return OG_OK;
}

static int cp_write(struct og_ctx *ctx, uint32_t cp_addr, const uint8_t *data, uint32_t len) {
    uint32_t done = 0;
    while (done < len) {
        uint32_t cur = cp_addr + done;
        uint32_t line = cur & ~(OG_DMA_LINE - 1u);
        uint32_t loff = cur - line;
        uint32_t chunk = OG_DMA_LINE - loff;
        if (chunk > len - done) chunk = len - done;
        if (og_sen_dma_transfer(ctx->libs, 0, (uint64_t)line, ctx->dmm_phys, OG_DMA_LINE) != 0) {
            ctx->cp_cache_valid = 0;
            return OG_ERR_IO;
        }
        memcpy(ctx->dmm_map + loff, data + done, chunk);
        if (og_sen_dma_transfer(ctx->libs, 1, ctx->dmm_phys, (uint64_t)line, OG_DMA_LINE) != 0) {
            ctx->cp_cache_valid = 0;
            return OG_ERR_IO;
        }
        ctx->cp_cache_valid = 0;
        done += chunk;
    }
    return OG_OK;
}

#if OG_HAS_DMMWB
/* Verify DmmCfg runtime record + parent 0x38 records on coprocessor RAM.
 * Sets *out_state to 0 (stock) or 1 (enlarged). Returns OG_OK or OG_ERR_FOREIGN / OG_ERR_IO. */
static int dmm_check_records(struct og_ctx *ctx, int *out_state) {
    uint8_t buf[20];
    const struct dmm_rec *dr = &dmm_recs[0];
    if (cp_read(ctx, dr->address, buf, 20u) != OG_OK) return OG_ERR_IO;
    for (uint32_t k = 0; k < 20u; k++) {
        if (k >= dr->site_off && k < dr->site_off + 4u) continue;
        if (buf[k] != dr->file[k]) return OG_ERR_FOREIGN;
    }
    if (memcmp(buf + dr->site_off, dmm_sites[0].stock, 4u) == 0) {
        *out_state = 0;
    } else if (memcmp(buf + dr->site_off, dmm_sites[0].changed, 4u) == 0) {
        *out_state = 1;
    } else {
        return OG_ERR_FOREIGN;
    }
    for (uint32_t p = 0; p < (uint32_t)(sizeof(dmm_parents) / sizeof(dmm_parents[0])); p++) {
        if (cp_read(ctx, dmm_parents[p].address, buf, 20u) != OG_OK) return OG_ERR_IO;
        if (memcmp(buf, dmm_parents[p].file, 20u) != 0) return OG_ERR_FOREIGN;
    }
    return OG_OK;
}

/* Scan DMM unit objects for an active division holding DMM_BUSY_KEY (0x57f).
 * Returns 0 = free, 1 = busy, -1 = invalid pointers or IO error. */
static int dmm_is_busy(struct og_ctx *ctx) {
    uint8_t b4[4];
    if (cp_read(ctx, DMM_GLOBALS + DMM_G_WORKSPACE, b4, 4u) != OG_OK) return -1;
    uint32_t ws = load_le32(b4);
    if (cp_read(ctx, DMM_GLOBALS + DMM_G_UNITS, b4, 4u) != OG_OK) return -1;
    uint32_t units = load_le32(b4);
    if (ws < L5_CP_LO || ws >= L5_CP_HI || units < L5_CP_LO || units >= L5_CP_HI) return -1;
    if (units != ws + DMM_WS_UNITS_AT) return -1;
    if ((uint64_t)units + (uint64_t)DMM_N_OBJ * DMM_OBJ > (uint64_t)L5_CP_HI) return -1;

    uint8_t chunk[8 * DMM_OBJ];
    uint32_t idx = 0;
    while (idx < DMM_N_OBJ) {
        uint32_t take = DMM_N_OBJ - idx;
        if (take > 8u) take = 8u;
        if (cp_read(ctx, units + idx * DMM_OBJ, chunk, take * DMM_OBJ) != OG_OK) return -1;
        for (uint32_t j = 0; j < take; j++) {
            const uint8_t *o = chunk + j * DMM_OBJ;
            uint32_t size   = load_le32(o + 0x14u);
            uint32_t parent = load_le32(o + 0x20u);
            uint32_t key    = load_le32(o + 0x24u);
            if (key == DMM_BUSY_KEY && (key || size)) {
                int live = 1;
                uint64_t pool_end = (uint64_t)units + (uint64_t)DMM_N_OBJ * DMM_OBJ;
                if ((uint64_t)parent >= (uint64_t)units && (uint64_t)parent < pool_end &&
                    ((parent - units) % DMM_OBJ) == 0u) {
                    uint8_t pflag = 1u;
                    if (cp_read(ctx, parent + 2u, &pflag, 1u) != OG_OK) return -1;
                    live = (pflag & 1u) ? 1 : 0;
                }
                if (live) return 1;
            }
        }
        idx += take;
    }
    return 0;
}

static int dmm_write_state(struct og_ctx *ctx, int want_enlarged) {
    const struct dmm_site *s = &dmm_sites[0];
    const uint8_t *val = want_enlarged ? s->changed : s->stock;
    if (cp_write(ctx, s->address, val, 4u) != OG_OK) return OG_ERR_IO;
    uint8_t chk[4];
    if (cp_read(ctx, s->address, chk, 4u) != OG_OK) return OG_ERR_IO;
    return (memcmp(chk, val, 4u) == 0) ? OG_OK : OG_ERR_IO;
}
#endif

struct l5_rec_loc { uint32_t addr[N_RECS]; int variant; };

static int l5_chain_read(struct og_ctx *ctx, uint32_t addr, uint32_t len, uint8_t *out) {
    if (addr < L5_CP_LO || (uint64_t)addr + len > (uint64_t)L5_CP_HI) return 0;
    return cp_read(ctx, addr, out, len) == OG_OK;
}
static int l5_bad_ptr(uint32_t v) { return (v & 3u) || v < L5_CP_LO || v >= L5_CP_HI; }

/* 0 = resolved; 1 = pointer chain broken; 2 = neither NTSC nor PAL variant fits */
static int l5_resolve_records(struct og_ctx *ctx, struct l5_rec_loc *loc) {
    uint8_t b[64], idbuf[64 * 4];
    if (!l5_chain_read(ctx, L5_IMAGER, 4, b)) return 1;
    uint32_t ctrl = load_le32(b);
    if (l5_bad_ptr(ctrl) || !l5_chain_read(ctx, ctrl + L5_CTRL_DRVPARAM, 4, b)) return 1;
    uint32_t obj = load_le32(b);
    if (l5_bad_ptr(obj) || !l5_chain_read(ctx, obj, 0x18, b)) return 1;
    uint32_t count = load_le32(b + 4), ids = load_le32(b + 8), base = load_le32(b + 0x10);
    if (count == 0 || count > 64 || l5_bad_ptr(ids) || l5_bad_ptr(base)) return 1;
    if (!l5_chain_read(ctx, ids, count * 4u, idbuf)) return 1;
    for (uint32_t r = 0; r < N_RECS; r++) {
        uint32_t index = 0xffu;
        for (uint32_t i = 0; i < count; i++)
            if (load_le32(idbuf + 4u * i) == rec_modes[r] && index == 0xffu) index = i;
        if (index == 0xffu) return 1;
        uint64_t a = (uint64_t)base + (uint64_t)index * L5_REC;
        if (a + L5_REC > (uint64_t)L5_CP_HI) return 1;
        loc->addr[r] = (uint32_t)a;
    }
    int fits = 0, which = 0;
    for (int v = 0; v < REC_VARIANTS; v++) {
        int all = 1;
        for (uint32_t r = 0; r < N_RECS && all; r++) {
            uint8_t rec[L5_REC];
            if (cp_read(ctx, loc->addr[r], rec, L5_REC) != OG_OK) return 1;
            int s_ok = 1, n_ok = 1;
            for (int k = 0; k < REC_BYTES; k++) {
                uint8_t cur = rec[rec_offs[k]];
                if (cur != rec_stock[r][v][k]) s_ok = 0;
                if (cur != rec_new[r][v][k])   n_ok = 0;
            }
            if (!s_ok && !n_ok) all = 0;
        }
        if (all) { fits++; which = v; }
    }
    if (fits != 1) return 2;
    loc->variant = which;
    return 0;
}

static int l5_write_record(struct og_ctx *ctx, const struct l5_rec_loc *loc, uint32_t r,
                           int want_new, uint8_t *save) {
    uint8_t rec[L5_REC];
    if (cp_read(ctx, loc->addr[r], rec, L5_REC) != OG_OK) return OG_ERR_IO;
    memcpy(save, rec, L5_REC);
    const uint8_t *want = want_new ? rec_new[r][loc->variant] : rec_stock[r][loc->variant];
    for (int k = 0; k < REC_BYTES; k++) rec[rec_offs[k]] = want[k];
    if (cp_write(ctx, loc->addr[r], rec, L5_REC) != OG_OK) return OG_ERR_IO;
    uint8_t chk[L5_REC];
    if (cp_read(ctx, loc->addr[r], chk, L5_REC) != OG_OK) return OG_ERR_IO;
    for (int k = 0; k < REC_BYTES; k++) if (chk[rec_offs[k]] != want[k]) return OG_ERR_IO;
    return OG_OK;
}

static int l5_restore_record(struct og_ctx *ctx, const struct l5_rec_loc *loc, uint32_t r,
                             const uint8_t *save) {
    return cp_write(ctx, loc->addr[r], save, L5_REC);
}

static int avcam_code_write_verify(struct og_ctx *ctx, uint32_t file_off, const uint8_t *data, uint32_t len) {
    if (len != 4u || (file_off & 3u) != 0u) return OG_ERR_IO;
    uint32_t l1ip = (uint32_t)(read_ctr_el0() >> 14) & 3u;
    if (l1ip < 2u) return OG_ERR_ICACHE;

    uint64_t page = (uint64_t)file_off & ~(OG_PAGE_SIZE - 1ULL);
    uint64_t poff = (uint64_t)file_off - page;
    void *res = mmap(NULL, OG_VIPT_ALIGN + OG_PAGE_SIZE, PROT_NONE,
                     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (res == MAP_FAILED) return OG_ERR_MMAP;

    uint64_t want = (OG_AVCAM_KVA + page) & (OG_VIPT_ALIGN - 1ULL);
    uint64_t va = (uint64_t)(uintptr_t)res + ((want - (uint64_t)(uintptr_t)res) & (OG_VIPT_ALIGN - 1ULL));
    void *m = mmap((void *)(uintptr_t)va, OG_PAGE_SIZE, PROT_READ | PROT_WRITE,
                   MAP_SHARED | MAP_FIXED, ctx->fd_mem, (off_t)(OG_AVCAM_PHYS_BASE + page));
    if (m == MAP_FAILED || (uint64_t)(uintptr_t)m != va) {
        munmap(res, OG_VIPT_ALIGN + OG_PAGE_SIZE);
        return OG_ERR_MMAP;
    }

    volatile uint32_t *slot = (volatile uint32_t *)((uintptr_t)m + (uintptr_t)poff);
    uint32_t word = load_le32(data);
    *slot = word;
    uint64_t addr_va = (uint64_t)(uintptr_t)slot;
    __asm__ volatile(
        "dc cvau, %0\n"
        "dsb ish\n"
        "ic ivau, %0\n"
        "dsb ish\n"
        "isb\n"
        :: "r"(addr_va) : "memory"
    );
    uint32_t rb = *slot;
    munmap(res, OG_VIPT_ALIGN + OG_PAGE_SIZE);
    if (rb != word) return OG_ERR_IO;

    uint8_t kv[4];
    ssize_t r = pread(ctx->fd_mem, kv, 4, (off_t)(OG_AVCAM_PHYS_BASE + file_off));
    if (r != 4 || memcmp(kv, data, 4) != 0) return OG_ERR_IO;
    return OG_OK;
}

static int dom_read(struct og_ctx *ctx, uint8_t dom, uint32_t addr, uint8_t *out, uint32_t len) {
    if (dom == DOM_CP || dom == DOM_CP_STORED) {
        return cp_read(ctx, addr, out, len);
    } else if (dom == DOM_AVCAM || dom == DOM_AVCAM_CODE) {
        ssize_t r = pread(ctx->fd_mem, out, len, (off_t)(OG_AVCAM_PHYS_BASE + addr));
        return (r == (ssize_t)len) ? OG_OK : OG_ERR_IO;
    } else if (dom == DOM_LIBMPR) {
        ssize_t r = pread(ctx->fd_im_mem, out, len, (off_t)(ctx->im->libmpr_base + addr));
        return (r == (ssize_t)len) ? OG_OK : OG_ERR_IO;
    }
    return OG_ERR_IO;
}

static int dom_write_verify(struct og_ctx *ctx, uint8_t dom, uint32_t addr, const uint8_t *data, uint32_t len) {
    if (dom == DOM_AVCAM_CODE) {
        return avcam_code_write_verify(ctx, addr, data, len);
    }
    int rc;
    if (dom == DOM_CP || dom == DOM_CP_STORED) {
        rc = cp_write(ctx, addr, data, len);
    } else if (dom == DOM_AVCAM) {
        uint64_t start = OG_AVCAM_PHYS_BASE + (uint64_t)addr;
        uint64_t page = start & ~(OG_PAGE_SIZE - 1ULL);
        uint64_t end_p = (start + (uint64_t)len + OG_PAGE_SIZE - 1ULL) & ~(OG_PAGE_SIZE - 1ULL);
        uint64_t map_len = end_p - page;
        void *m = mmap(NULL, map_len, PROT_READ | PROT_WRITE, MAP_SHARED, ctx->fd_mem, (off_t)page);
        if (m == MAP_FAILED) return OG_ERR_MMAP;
        memcpy((uint8_t *)m + (start - page), data, len);
        __asm__ volatile("dsb ish" ::: "memory");
        munmap(m, map_len);
        rc = OG_OK;
    } else if (dom == DOM_LIBMPR) {
        ssize_t w = pwrite(ctx->fd_im_mem, data, len, (off_t)(ctx->im->libmpr_base + addr));
        rc = (w == (ssize_t)len) ? OG_OK : OG_ERR_IO;
    } else {
        return OG_ERR_IO;
    }
    if (rc != OG_OK) return rc;

    uint8_t check[64];
    rc = dom_read(ctx, dom, addr, check, len);
    if (rc != OG_OK) return rc;
    return (memcmp(check, data, len) == 0) ? OG_OK : OG_ERR_IO;
}

static uint32_t mode_group_mask(uint32_t m) {
    if (m == OG_MODE_OPEN_GATE) {
        return (1u << GRP_REC) | (OG_HAS_PLAYBACK ? (1u << GRP_PB) : 0u);
    }
    return 0u;
}

static uint8_t want_site_on(uint32_t target_mode, uint8_t grp) {
    return (uint8_t)((mode_group_mask(target_mode) >> grp) & 1u);
}

#if !defined(OG_LEAN) && OG_HAS_PLAYBACK
#define OG_ASPECT_PATH "/tmp_wbshd/opengated_aspect.txt"
static void log_aspect_state(struct og_ctx *ctx, uint32_t target_mode) {
    static const struct { uint32_t off; uint32_t stock; uint32_t patched; const char *what; } asp[3] = {
        {0x23fbfcu, 0x52821c08u, 0x52814008u, "rows==2560 gate"},
        {0x23fc0cu, 0x32170fe9u, 0x5281e009u, "cols==3840 gate"},
        {0x23fc18u, 0x321f03e9u, 0x52800029u, "return 3:2 code"},
    };
    FILE *fp = fopen(OG_ASPECT_PATH, "w");
    if (!fp) return;
    int pb_on = (mode_group_mask(target_mode) >> GRP_PB) & 1u;
    fprintf(fp, "aspect get_aspect_ratio (mode=%u, playback_fix=%s)\n", target_mode, pb_on ? "ON" : "off");
    for (int k = 0; k < 3; k++) {
        uint8_t b4[4];
        int r = dom_read(ctx, DOM_AVCAM_CODE, asp[k].off, b4, 4);
        uint32_t w = (r == OG_OK) ? load_le32(b4) : 0xffffffffu;
        const char *st = (r != OG_OK) ? "read_err"
                       : (w == asp[k].stock)   ? "STOCK(off)"
                       : (w == asp[k].patched) ? "PATCHED(on)" : "FOREIGN";
        fprintf(fp, "   0x%06x %-16s live=0x%08x -> %s\n", asp[k].off, asp[k].what, w, st);
    }
    fclose(fp);
}
#endif

static int reconcile(struct og_libs *libs, struct og_im *im, uint32_t target_mode) {
    if (target_mode >= OG_MODE_COUNT) return OG_ERR_BAD_MODE;

    struct og_ctx ctx;
    int rc = ctx_open(&ctx, libs, im);
    if (rc != OG_OK) { ctx_close(&ctx); return rc; }

    /* Safety gate: read im.elf appFw.so *sysmode directly. Refuse in Movie mode. */
    uint32_t sysmode = OG_SYSMODE_MOVIE;
    if (im_read_u32(ctx.fd_im_mem, im->appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) != 0 ||
        sysmode == OG_SYSMODE_MOVIE) {
        ctx_close(&ctx);
        return OG_ERR_IN_MOVIE;
    }

    uint8_t cur[64];
    for (uint32_t i = 0; i < OG_GUARD_COUNT; i++) {
        const struct og_guard *g = &OG_GUARDS[i];
        rc = dom_read(&ctx, g->dom, g->addr, cur, g->len);
        if (rc != OG_OK) { ctx_close(&ctx); return rc; }
        if (memcmp(cur, OG_POOL + g->off, g->len) != 0) {
            ctx_close(&ctx);
            return OG_ERR_FOREIGN;
        }
    }

    for (uint32_t i = 0; i < OG_SITE_COUNT; i++) {
        const struct og_site *s = &OG_SITES[i];
        rc = dom_read(&ctx, s->dom, s->addr, cur, s->len);
        if (rc != OG_OK) { ctx_close(&ctx); return rc; }
        if (memcmp(cur, OG_POOL + s->old_off, s->len) == 0) {
            g_start_state[i] = 0;
        } else if (memcmp(cur, OG_POOL + s->new_off, s->len) == 0) {
            g_start_state[i] = 1;
        } else {
            ctx_close(&ctx);
            return OG_ERR_FOREIGN;
        }
    }

#if OG_HAS_DMMWB
    int dmm_state = 0;
    rc = dmm_check_records(&ctx, &dmm_state);
    if (rc != OG_OK) { ctx_close(&ctx); return rc; }
#endif

    struct l5_rec_loc l5loc;
    memset(&l5loc, 0, sizeof(l5loc));
    static uint8_t l5save[N_RECS][L5_REC];
    int l5_written[N_RECS];
    for (uint32_t r = 0; r < N_RECS; r++) l5_written[r] = 0;
    int fr = l5_resolve_records(&ctx, &l5loc);
    if (fr != 0) { ctx_close(&ctx); return OG_ERR_FOREIGN; }
    uint8_t want_rec = want_site_on(target_mode, GRP_REC);

#if OG_HAS_DMMWB
    int dmm_enlarged_now = 0;
    if (want_rec && dmm_state == 0) {
        int busy = dmm_is_busy(&ctx);
        if (busy != 0) {
            ctx_close(&ctx);
            return (busy > 0) ? OG_ERR_DMM_BUSY : OG_ERR_FOREIGN;
        }
        rc = dmm_write_state(&ctx, 1);
        if (rc != OG_OK) { ctx_close(&ctx); return rc; }
        dmm_enlarged_now = 1;
    }
#endif

    uint32_t n_touched = 0;
    for (uint32_t i = 0; i < OG_SITE_COUNT; i++) {
        const struct og_site *s = &OG_SITES[i];
        uint8_t want = want_site_on(target_mode, s->grp);
        if (g_start_state[i] == want) continue;
        const uint8_t *bytes = OG_POOL + (want ? s->new_off : s->old_off);
        rc = dom_write_verify(&ctx, s->dom, s->addr, bytes, s->len);
        if (rc != OG_OK) {
            for (int32_t k = (int32_t)n_touched - 1; k >= 0; k--) {
                uint16_t idx = g_touched[k];
                const struct og_site *rs = &OG_SITES[idx];
                const uint8_t *rb = OG_POOL + (g_start_state[idx] ? rs->new_off : rs->old_off);
                if (dom_write_verify(&ctx, rs->dom, rs->addr, rb, rs->len) != OG_OK) {
                    ctx_close(&ctx);
                    return OG_ERR_ROLLBACK_FAILED;
                }
            }
#if OG_HAS_DMMWB
            if (dmm_enlarged_now) (void)dmm_write_state(&ctx, 0);
#endif
            ctx_close(&ctx);
            return rc;
        }
        g_touched[n_touched++] = (uint16_t)i;
    }

    for (uint32_t r = 0; r < N_RECS; r++) {
        rc = l5_write_record(&ctx, &l5loc, r, want_rec ? 1 : 0, l5save[r]);
        if (rc != OG_OK) {
            for (uint32_t rr = 0; rr < N_RECS; rr++)
                if (l5_written[rr]) (void)l5_restore_record(&ctx, &l5loc, rr, l5save[rr]);
            for (int32_t k = (int32_t)n_touched - 1; k >= 0; k--) {
                uint16_t idx = g_touched[k];
                const struct og_site *rs = &OG_SITES[idx];
                const uint8_t *rb = OG_POOL + (g_start_state[idx] ? rs->new_off : rs->old_off);
                if (dom_write_verify(&ctx, rs->dom, rs->addr, rb, rs->len) != OG_OK) {
                    ctx_close(&ctx);
                    return OG_ERR_ROLLBACK_FAILED;
                }
            }
#if OG_HAS_DMMWB
            if (dmm_enlarged_now) (void)dmm_write_state(&ctx, 0);
#endif
            ctx_close(&ctx);
            return rc;
        }
        l5_written[r] = 1;
    }

#if OG_HAS_DMMWB
    /* When returning to Normal: restore raw write buffer ONLY if key 0x57f is free. */
    if (!want_rec && dmm_state == 1) {
        if (dmm_is_busy(&ctx) == 0) {
            (void)dmm_write_state(&ctx, 0);
        }
    }
#endif

#if !defined(OG_LEAN) && OG_HAS_PLAYBACK
    log_aspect_state(&ctx, target_mode);
#endif
    ctx_close(&ctx);
    return OG_OK;
}

static void dcache_clean_range(const void *ptr, size_t len) {
    uintptr_t p = (uintptr_t)ptr & ~(uintptr_t)63u;
    uintptr_t end = (uintptr_t)ptr + len;
    while (p < end) {
        __asm__ volatile("dc cvac, %0" :: "r"(p) : "memory");
        p += 64u;
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

static void *map_osd_phys(int mfd, uint64_t phys, uint16_t **out_fb, size_t *out_len) {
    if (phys < 0x400000000ULL || phys >= 0x500000000ULL) return NULL;
    uint64_t pbase = phys & ~0xFFFULL;
    uint64_t poff  = phys - pbase;
    size_t   mlen  = (size_t)((poff + OG_OSD_BYTES + 0xFFFULL) & ~0xFFFULL);
    void *m = mmap(NULL, mlen, PROT_READ | PROT_WRITE, MAP_SHARED, mfd, (off_t)pbase);
    if (m == MAP_FAILED) return NULL;
    *out_fb  = (uint16_t *)((uintptr_t)m + (uintptr_t)poff);
    *out_len = mlen;
    return m;
}

static const uint8_t *font5x7_glyph(char c) {
    static const struct { char ch; uint8_t rows[7]; } tbl[] = {
        {'A',{0x0e,0x11,0x11,0x1f,0x11,0x11,0x11}}, {'B',{0x1e,0x11,0x11,0x1e,0x11,0x11,0x1e}},
        {'C',{0x0e,0x11,0x10,0x10,0x10,0x11,0x0e}}, {'D',{0x1c,0x12,0x11,0x11,0x11,0x12,0x1c}},
        {'E',{0x1f,0x10,0x10,0x1e,0x10,0x10,0x1f}}, {'F',{0x1f,0x10,0x10,0x1e,0x10,0x10,0x10}},
        {'G',{0x0e,0x11,0x10,0x17,0x11,0x11,0x0f}}, {'K',{0x11,0x12,0x14,0x18,0x14,0x12,0x11}},
        {'L',{0x10,0x10,0x10,0x10,0x10,0x10,0x1f}}, {'M',{0x11,0x1b,0x15,0x15,0x11,0x11,0x11}},
        {'N',{0x11,0x19,0x15,0x13,0x11,0x11,0x11}}, {'O',{0x0e,0x11,0x11,0x11,0x11,0x11,0x0e}},
        {'P',{0x1e,0x11,0x11,0x1e,0x10,0x10,0x10}}, {'Q',{0x0e,0x11,0x11,0x11,0x15,0x12,0x0d}},
        {'R',{0x1e,0x11,0x11,0x1e,0x14,0x12,0x11}}, {'S',{0x0f,0x10,0x10,0x0e,0x01,0x01,0x1e}},
        {'T',{0x1f,0x04,0x04,0x04,0x04,0x04,0x04}}, {'U',{0x11,0x11,0x11,0x11,0x11,0x11,0x0e}},
        {'X',{0x11,0x11,0x0a,0x04,0x0a,0x11,0x11}}, {'Z',{0x1f,0x01,0x02,0x04,0x08,0x10,0x1f}},
        {'0',{0x0e,0x11,0x13,0x15,0x19,0x11,0x0e}}, {'1',{0x04,0x0c,0x04,0x04,0x04,0x04,0x0e}},
        {'2',{0x0e,0x11,0x01,0x06,0x08,0x10,0x1f}}, {'3',{0x1e,0x01,0x01,0x0e,0x01,0x01,0x1e}},
        {'4',{0x02,0x06,0x0a,0x12,0x1f,0x02,0x02}}, {'5',{0x1f,0x10,0x1e,0x01,0x01,0x11,0x0e}},
        {'6',{0x06,0x08,0x10,0x1e,0x11,0x11,0x0e}}, {'7',{0x1f,0x01,0x02,0x04,0x08,0x08,0x08}},
        {'8',{0x0e,0x11,0x11,0x0e,0x11,0x11,0x0e}}, {'9',{0x0e,0x11,0x11,0x0f,0x01,0x02,0x0c}},
        {'.',{0x00,0x00,0x00,0x00,0x00,0x0c,0x0c}}, {':',{0x00,0x0c,0x0c,0x00,0x0c,0x0c,0x00}},
        {'-',{0x00,0x00,0x00,0x1f,0x00,0x00,0x00}}, {'+',{0x00,0x04,0x04,0x1f,0x04,0x04,0x00}},
        {'(',{0x02,0x04,0x08,0x08,0x08,0x04,0x02}}, {')',{0x08,0x04,0x02,0x02,0x02,0x04,0x08}},
        {' ',{0x00,0x00,0x00,0x00,0x00,0x00,0x00}},
    };
    if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
    for (size_t i = 0; i < sizeof(tbl) / sizeof(tbl[0]); i++) {
        if (tbl[i].ch == c) return tbl[i].rows;
    }
    return tbl[sizeof(tbl) / sizeof(tbl[0]) - 1].rows;
}

static void show_osd_pill(const struct og_im *im, int fd_im_ro, const char *text, uint16_t border_px, int ms) {
    uint64_t grm = 0, scr = 0, sl0 = 0, sl1 = 0, p0 = 0, p1 = 0;
    if (!im->libobj_base ||
        im_read_u64(fd_im_ro, im->libobj_base + OG_LIBOBJ_GRM_PTR_OFF, &grm) != 0 || grm < 0x10000ULL ||
        im_read_u64(fd_im_ro, grm + 0x08ULL, &scr) != 0 || scr < 0x10000ULL) return;
    if (im_read_u64(fd_im_ro, scr + OG_GRM_SL0_OFF, &sl0) == 0 && sl0 >= 0x10000ULL)
        (void)im_read_u64(fd_im_ro, sl0 + 0x18ULL, &p0);
    if (im_read_u64(fd_im_ro, scr + OG_GRM_SL1_OFF, &sl1) == 0 && sl1 >= 0x10000ULL)
        (void)im_read_u64(fd_im_ro, sl1 + 0x18ULL, &p1);

    int mfd = open("/dev/mem", O_RDWR);
    if (mfd < 0) return;
    uint16_t *fb0 = NULL, *fb1 = NULL;
    size_t len0 = 0, len1 = 0;
    void *m0 = map_osd_phys(mfd, p0, &fb0, &len0);
    void *m1 = (p1 != p0) ? map_osd_phys(mfd, p1, &fb1, &len1) : NULL;
    if (!fb0 && !fb1) { close(mfd); return; }

    const uint32_t band_y = 208u, band_h = 64u;
    const uint32_t pill_x = 60u, pill_w = 520u;
    const size_t band_bytes = (size_t)band_h * OG_OSD_W * 2u;
    uint16_t *saved0 = (uint16_t *)malloc(band_bytes);
    uint16_t *saved1 = (uint16_t *)malloc(band_bytes);
    uint16_t *band   = (uint16_t *)malloc(band_bytes);
    if (!saved0 || !saved1 || !band) {
        free(saved0); free(saved1); free(band);
        if (m0) munmap(m0, len0);
        if (m1) munmap(m1, len1);
        close(mfd);
        return;
    }

    if (fb0) memcpy(saved0, fb0 + band_y * OG_OSD_W, band_bytes);
    if (fb1) memcpy(saved1, fb1 + band_y * OG_OSD_W, band_bytes);
    memcpy(band, fb0 ? saved0 : saved1, band_bytes);

    for (uint32_t y = 0; y < band_h; y++) {
        for (uint32_t x = pill_x; x < pill_x + pill_w; x++) {
            int is_bdr = (y < 3u || y >= band_h - 3u || x < pill_x + 3u || x >= pill_x + pill_w - 3u);
            band[y * OG_OSD_W + x] = is_bdr ? border_px : 0x111eu;
        }
    }

    uint32_t tlen = (uint32_t)strlen(text);
    const uint32_t scale = 3u;
    const uint32_t adv = 6u * scale;
    uint32_t total_w = (tlen > 0u) ? (tlen * adv - scale) : 0u;
    uint32_t tx0 = (total_w < pill_w) ? (pill_x + (pill_w - total_w) / 2u) : (pill_x + 8u);
    uint32_t ty0 = (band_h - 7u * scale) / 2u;
    for (uint32_t i = 0; i < tlen; i++) {
        const uint8_t *g = font5x7_glyph(text[i]);
        uint32_t cx = tx0 + i * adv;
        if (cx + 5u * scale >= pill_x + pill_w - 4u) break;
        for (uint32_t ry = 0; ry < 7u; ry++) {
            for (uint32_t rx = 0; rx < 5u; rx++) {
                if (g[ry] & (0x10u >> rx)) {
                    for (uint32_t sy = 0; sy < scale; sy++)
                        for (uint32_t sx = 0; sx < scale; sx++)
                            band[(ty0 + ry * scale + sy) * OG_OSD_W + (cx + rx * scale + sx)] = 0xffffu;
                }
            }
        }
    }

    int iters = ms / 5;
    if (iters < 20) iters = 20;
    for (int t = 0; t < iters; t++) {
        if ((t & 7) == 0) {
            uint32_t sm = 0;
            if (im_read_u32(fd_im_ro, im->appfw_base + OG_APPFW_SYSMODE_OFF, &sm) == 0 &&
                sm == OG_SYSMODE_MOVIE) break;
        }
        if (fb0) { memcpy(fb0 + band_y * OG_OSD_W, band, band_bytes); dcache_clean_range(fb0 + band_y * OG_OSD_W, band_bytes); }
        if (fb1) { memcpy(fb1 + band_y * OG_OSD_W, band, band_bytes); dcache_clean_range(fb1 + band_y * OG_OSD_W, band_bytes); }
        usleep(5000u);
    }

    if (fb0) { memcpy(fb0 + band_y * OG_OSD_W, saved0, band_bytes); dcache_clean_range(fb0 + band_y * OG_OSD_W, band_bytes); }
    if (fb1) { memcpy(fb1 + band_y * OG_OSD_W, saved1, band_bytes); dcache_clean_range(fb1 + band_y * OG_OSD_W, band_bytes); }

    free(saved0); free(saved1); free(band);
    if (m0) munmap(m0, len0);
    if (m1) munmap(m1, len1);
    close(mfd);
}

static void write_status_file(const struct og_im *im, uint32_t sysmode, int key_val, const char *note) {
    char tmp[128];
    snprintf(tmp, sizeof(tmp), "%s.tmp", OG_STATUS_PATH);
    FILE *fp = fopen(tmp, "w");
    if (!fp) return;
    fprintf(fp,
        "body=%s pid=%d im_pid=%d applied=%d cur_mode=%u want_mode=%u last_rc=%d\n"
        "sysmode=%u key=0x%x key_count=%d key_addr0=0x%llx key_val=%d toggles=%u applies=%u\n"
        "libmpr=0x%llx appfw=0x%llx libobj=0x%llx\n"
        "splash=%s\n"
        "note=%s\n",
        OG_BODY_NAME, (int)getpid(), im->pid, g_applied_once, g_cur_mode, g_want_mode, g_last_rc,
        sysmode, OG_KEY_TOGGLE, im->key_count,
        (unsigned long long)(im->key_count > 0 ? im->key_addrs[0] : 0ULL),
        key_val, g_toggle_count, g_apply_count,
        (unsigned long long)im->libmpr_base, (unsigned long long)im->appfw_base,
        (unsigned long long)im->libobj_base, g_splash_diag, note ? note : "");
    fclose(fp);
    (void)rename(tmp, OG_STATUS_PATH);
}

static void boot_mark(const char *stage) {
    int fd = open(OG_BOOT_PATH, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0) return;
    (void)write(fd, stage, strlen(stage));
    (void)write(fd, "\n", 1);
    close(fd);
}

static void boot_mark_reset(void) {
    int fd = open(OG_BOOT_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) close(fd);
}

static int ram_dir_writable(const char *dir) {
    char p[256];
    snprintf(p, sizeof(p), "%s/.og_probe", dir);
    int fd = open(p, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 0;
    close(fd);
    (void)unlink(p);
    return 1;
}

/* Read-only live verification of all hardware subsystems (0 flash/camera writes). */
static int run_self_check(void) {
    FILE *fp = fopen(OG_SELFCHECK_PATH, "w");
    if (!fp) return 10;
    fprintf(fp, "%s opengated self-check start pid=%d euid=%u\n",
            OG_BODY_NAME, (int)getpid(), (unsigned)geteuid());

    struct og_libs libs;
    int rc = load_sony_libs(&libs);
    fprintf(fp, "1_libs: rc=%d osal_valloc=%p osal_snd_sync=%p osal_dyn_id=%p\n",
            rc, (void *)libs.osal_valloc, (void *)libs.osal_snd_sync, (void *)libs.osal_dyn_id);
    if (rc != OG_OK) { fclose(fp); return 11; }

    struct og_im im;
    memset(&im, 0, sizeof(im));
    im.pid = find_im_pid();
    fprintf(fp, "2_im_pid: %d\n", im.pid);
    if (im.pid <= 0) { fclose(fp); return 12; }

    rc = find_im_maps(&im);
    fprintf(fp, "3_im_maps: rc=%d libmpr=0x%llx appfw=0x%llx libobj=0x%llx\n",
            rc, (unsigned long long)im.libmpr_base,
            (unsigned long long)im.appfw_base, (unsigned long long)im.libobj_base);
    if (rc != OG_OK) { fclose(fp); return 13; }

    struct og_ctx ctx;
    rc = ctx_open(&ctx, &libs, &im);
    fprintf(fp, "4_ctx_open: rc=%d dmm_phys=0x%llx\n", rc, (unsigned long long)ctx.dmm_phys);
    if (rc != OG_OK) { ctx_close(&ctx); fclose(fp); return 14; }

    uint32_t sysmode = 0xdeadbeefu;
    int sm_ok = (im_read_u32(ctx.fd_im_mem, im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) == 0);
    int key_n = find_key_addrs(ctx.fd_im_mem, &im);
    uint32_t key_v0 = 0xdeadbeefu;
    if (key_n > 0) (void)im_read_u32(ctx.fd_im_mem, im.key_addrs[0], &key_v0);
    fprintf(fp, "5_im_state: sm_ok=%d sysmode=%u key=0x%x count=%d addr0=0x%llx val0=%u\n",
            sm_ok, sysmode, OG_KEY_TOGGLE, key_n,
            (unsigned long long)(key_n > 0 ? im.key_addrs[0] : 0ULL), key_v0);

    uint8_t cur[64];
    int g_ok = 0, g_fail = 0;
    for (uint32_t i = 0; i < OG_GUARD_COUNT; i++) {
        const struct og_guard *g = &OG_GUARDS[i];
        int r = dom_read(&ctx, g->dom, g->addr, cur, g->len);
        if (r == OG_OK && memcmp(cur, OG_POOL + g->off, g->len) == 0) g_ok++;
        else g_fail++;
    }
    fprintf(fp, "6_guards: ok=%d/%u fail=%d\n", g_ok, (unsigned)OG_GUARD_COUNT, g_fail);

    struct l5_rec_loc l5loc;
    memset(&l5loc, 0, sizeof(l5loc));
    int l5_rc = l5_resolve_records(&ctx, &l5loc);
    fprintf(fp, "7_l5_records: rc=%d variant=%s 0x820=0x%08x 0x8c0=0x%08x\n",
            l5_rc, (l5_rc == 0) ? rec_variant_name[l5loc.variant] : "UNRESOLVED",
            l5loc.addr[0], l5loc.addr[1]);

    int dmm_ok = 1;
#if OG_HAS_DMMWB
    int dmm_st = -1;
    int dmm_rc = dmm_check_records(&ctx, &dmm_st);
    int dmm_busy = dmm_is_busy(&ctx);
    fprintf(fp, "8_dmmwb: rc=%d state=%d busy=%d\n", dmm_rc, dmm_st, dmm_busy);
    dmm_ok = (dmm_rc == OG_OK);
#endif

    static const uint32_t leds[4] = OG_TALLY_LEDS;
    int led_rc = indctr_set_led(&libs, leds[0], 1);
    usleep(120000);
    (void)indctr_set_led(&libs, leds[0], 0);
    fprintf(fp, "9_tally_uipc: rc=%d\n", led_rc);

    ctx_close(&ctx);
    int pass = (sm_ok && key_n > 0 && g_fail == 0 && g_ok == (int)OG_GUARD_COUNT &&
                l5_rc == 0 && dmm_ok && led_rc == 0);
    fprintf(fp, "SELF_CHECK_PASS=%d\n", pass);
    fclose(fp);
    return pass ? 0 : 15;
}

#ifndef OG_LEAN
static int run_compat_check(void) {
    FILE *fp = fopen(OG_COMPAT_PATH, "w");
    if (!fp) return 10;
    fprintf(fp, "== %s Open-Gate COMPATIBILITY CHECK (read-only, 0 writes) ==\n", OG_BODY_NAME);
    fprintf(fp, "euid=%u\n", (unsigned)geteuid());

    struct og_libs libs;
    int rc = load_sony_libs(&libs);
    fprintf(fp, "sony_libs: rc=%d\n", rc);
    if (rc != OG_OK) {
        fprintf(fp, "COMPAT=NO reason=sony_libs_unresolved\nCOMPAT_CHECK_DONE\n");
        fclose(fp);
        return 11;
    }

    struct og_im im;
    memset(&im, 0, sizeof(im));
    im.pid = find_im_pid();
    if (im.pid <= 0) { fprintf(fp, "COMPAT=NO reason=im.elf_not_found\nCOMPAT_CHECK_DONE\n"); fclose(fp); return 12; }
    rc = find_im_maps(&im);
    if (rc != OG_OK) { fprintf(fp, "COMPAT=NO reason=im.elf_maps_unresolved\nCOMPAT_CHECK_DONE\n"); fclose(fp); return 13; }

    struct og_ctx ctx;
    rc = ctx_open(&ctx, &libs, &im);
    fprintf(fp, "coprocessor ctx_open: rc=%d dmm_phys=0x%llx\n", rc, (unsigned long long)ctx.dmm_phys);
    if (rc != OG_OK) {
        fprintf(fp, "COMPAT=NO reason=coprocessor_unreachable\nCOMPAT_CHECK_DONE\n");
        ctx_close(&ctx);
        fclose(fp);
        return 14;
    }

    uint32_t sysmode = 0xffffffffu;
    int sm_ok = (im_read_u32(ctx.fd_im_mem, im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) == 0);
    int key_n = find_key_addrs(ctx.fd_im_mem, &im);
    fprintf(fp, "sysmode_readable=%d sysmode=%u (3=MOVIE)  toggle_key=0x%x key_found=%d\n",
            sm_ok, sysmode, OG_KEY_TOGGLE, key_n);

    uint8_t cur[64];
    int g_ok = 0, g_fail = 0;
    for (uint32_t i = 0; i < OG_GUARD_COUNT; i++) {
        const struct og_guard *g = &OG_GUARDS[i];
        int r = dom_read(&ctx, g->dom, g->addr, cur, g->len);
        if (r == OG_OK && memcmp(cur, OG_POOL + g->off, g->len) == 0) g_ok++;
        else {
            g_fail++;
            if (g_fail <= 6)
                fprintf(fp, "   GUARD MISMATCH dom=%u addr=0x%08x len=%u rc=%d\n", g->dom, g->addr, g->len, r);
        }
    }
    fprintf(fp, "guards (firmware fingerprint): ok=%d/%u fail=%d\n", g_ok, (unsigned)OG_GUARD_COUNT, g_fail);

    int st[3] = {0,0,0}, ap[3] = {0,0,0}, fo[3] = {0,0,0}, er[3] = {0,0,0};
    for (uint32_t i = 0; i < OG_SITE_COUNT; i++) {
        const struct og_site *s = &OG_SITES[i];
        uint8_t grp = (s->grp <= 2) ? s->grp : 0u;
        int r = dom_read(&ctx, s->dom, s->addr, cur, s->len);
        if (r != OG_OK) { er[grp]++; continue; }
        if (memcmp(cur, OG_POOL + s->old_off, s->len) == 0) st[grp]++;
        else if (memcmp(cur, OG_POOL + s->new_off, s->len) == 0) ap[grp]++;
        else fo[grp]++;
    }
    int max_grp = OG_HAS_PLAYBACK ? 2 : 1;
    static const char *const gname[3] = {"?", "OPEN_GATE(REC)", "PLAYBACK(PB)"};
    int grp_ready[3] = {1,1,1};
    for (int g = 1; g <= max_grp; g++) {
        grp_ready[g] = (fo[g] == 0 && er[g] == 0);
        fprintf(fp, "group %-15s: stock=%d applied=%d foreign=%d read_err=%d -> %s\n",
                gname[g], st[g], ap[g], fo[g], er[g], grp_ready[g] ? "READY" : "NOT-READY");
    }

    struct l5_rec_loc l5loc;
    memset(&l5loc, 0, sizeof(l5loc));
    int l5_rc = l5_resolve_records(&ctx, &l5loc);
    fprintf(fp, "l5_records: rc=%d variant=%s 0x820=0x%08x 0x8c0=0x%08x\n",
            l5_rc, (l5_rc == 0) ? rec_variant_name[l5loc.variant] : "UNRESOLVED",
            l5loc.addr[0], l5loc.addr[1]);

    int dmm_ok = 1;
#if OG_HAS_DMMWB
    int dmm_st = -1;
    int dmm_rc = dmm_check_records(&ctx, &dmm_st);
    int dmm_busy = dmm_is_busy(&ctx);
    fprintf(fp, "dmmwb_records: rc=%d state=%s busy=%d\n",
            dmm_rc, (dmm_st == 1) ? "enlarged(26MB)" : (dmm_st == 0) ? "stock(10MB)" : "unknown", dmm_busy);
    dmm_ok = (dmm_rc == OG_OK);
#endif

    ctx_close(&ctx);
    int compat = (sm_ok && key_n > 0 && g_fail == 0 && grp_ready[1] && grp_ready[2] && l5_rc == 0 && dmm_ok);
    fprintf(fp, "COMPAT=%s\n", compat ? "YES" : "NO");
    if (!compat)
        fprintf(fp, "reason=mismatch above (firmware differs or camera in unsupported state)\n");
    fprintf(fp, "COMPAT_CHECK_DONE\n");
    fclose(fp);
    return compat ? 0 : 20;
}

static int run_probe(void) {
    FILE *fp = fopen(OG_PROBE_PATH, "w");
    if (!fp) return 20;
    fprintf(fp, "%s READ-ONLY probe (0 writes). pid=%d euid=%u\n",
            OG_BODY_NAME, (int)getpid(), (unsigned)geteuid());

    struct og_libs libs;
    int rc = load_sony_libs(&libs);
    fprintf(fp, "1_libs: rc=%d\n", rc);
    if (rc != OG_OK) { fprintf(fp, "PROBE_DONE\n"); fclose(fp); return 21; }

    struct og_im im;
    memset(&im, 0, sizeof(im));
    im.pid = find_im_pid();
    if (im.pid <= 0) { fprintf(fp, "2_im: no im.elf\nPROBE_DONE\n"); fclose(fp); return 22; }
    rc = find_im_maps(&im);
    fprintf(fp, "2_im: pid=%d maps_rc=%d libmpr=0x%llx appfw=0x%llx libobj=0x%llx\n",
            im.pid, rc, (unsigned long long)im.libmpr_base,
            (unsigned long long)im.appfw_base, (unsigned long long)im.libobj_base);
    if (rc != OG_OK) { fprintf(fp, "PROBE_DONE\n"); fclose(fp); return 23; }

    struct og_ctx ctx;
    rc = ctx_open(&ctx, &libs, &im);
    fprintf(fp, "3_ctx_open(DMM/coproc): rc=%d dmm_phys=0x%llx\n",
            rc, (unsigned long long)ctx.dmm_phys);
    if (rc != OG_OK) {
        fprintf(fp, "PROBE_DONE\n");
        ctx_close(&ctx);
        fclose(fp);
        return 24;
    }

    uint32_t sysmode = 0xdeadbeefu;
    int sm_ok = (im_read_u32(ctx.fd_im_mem, im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) == 0);
    fprintf(fp, "4_sysmode: ok=%d value=%u (3==MOVIE)\n", sm_ok, sysmode);

    uint8_t cur[64];
    int g_ok = 0, g_fail = 0;
    for (uint32_t i = 0; i < OG_GUARD_COUNT; i++) {
        const struct og_guard *g = &OG_GUARDS[i];
        int r = dom_read(&ctx, g->dom, g->addr, cur, g->len);
        if (r == OG_OK && memcmp(cur, OG_POOL + g->off, g->len) == 0) g_ok++;
        else g_fail++;
    }
    fprintf(fp, "5_guards: ok=%d/%u fail=%d\n", g_ok, (unsigned)OG_GUARD_COUNT, g_fail);

    struct l5_rec_loc l5loc;
    memset(&l5loc, 0, sizeof(l5loc));
    int l5_rc = l5_resolve_records(&ctx, &l5loc);
    fprintf(fp, "6_l5_records: rc=%d variant=%s 0x820=0x%08x 0x8c0=0x%08x\n",
            l5_rc, (l5_rc == 0) ? rec_variant_name[l5loc.variant] : "UNRESOLVED",
            l5loc.addr[0], l5loc.addr[1]);

#if OG_HAS_DMMWB
    int dmm_st = -1;
    int dmm_rc = dmm_check_records(&ctx, &dmm_st);
    int dmm_busy = dmm_is_busy(&ctx);
    fprintf(fp, "6b_dmmwb: rc=%d state=%d busy=%d\n", dmm_rc, dmm_st, dmm_busy);
#endif

    uint64_t grm = 0, scr = 0, sl0 = 0, sl1 = 0, p0 = 0, p1 = 0;
    if (im.libobj_base &&
        im_read_u64(ctx.fd_im_mem, im.libobj_base + OG_LIBOBJ_GRM_PTR_OFF, &grm) == 0 && grm >= 0x10000ULL &&
        im_read_u64(ctx.fd_im_mem, grm + 0x08ULL, &scr) == 0 && scr >= 0x10000ULL) {
        if (im_read_u64(ctx.fd_im_mem, scr + OG_GRM_SL0_OFF, &sl0) == 0 && sl0 >= 0x10000ULL)
            (void)im_read_u64(ctx.fd_im_mem, sl0 + 0x18ULL, &p0);
        if (im_read_u64(ctx.fd_im_mem, scr + OG_GRM_SL1_OFF, &sl1) == 0 && sl1 >= 0x10000ULL)
            (void)im_read_u64(ctx.fd_im_mem, sl1 + 0x18ULL, &p1);
    }
    fprintf(fp, "7_grm_osd: grm=0x%llx scr=0x%llx p0=0x%llx p1=0x%llx\n",
            (unsigned long long)grm, (unsigned long long)scr,
            (unsigned long long)p0, (unsigned long long)p1);

    int key_n = find_key_addrs(ctx.fd_im_mem, &im);
    uint32_t key_v0 = 0xffffffffu;
    if (key_n > 0) (void)im_read_u32(ctx.fd_im_mem, im.key_addrs[0], &key_v0);
    fprintf(fp, "8_toggle_key: key=0x%x count=%d addr0=0x%llx val0=%u\n",
            OG_KEY_TOGGLE, key_n, (unsigned long long)(key_n > 0 ? im.key_addrs[0] : 0ULL), key_v0);

    {
        static uint64_t vaddr[1024];
        static uint32_t vkey[1024];
        static uint32_t vbase[1024];
        int nv = 0;
        uint32_t keys[96];
        int nk = 0;
        uint64_t infra = 0, node = 0;
        if (im_read_u64(ctx.fd_im_mem, im.libobj_base + OG_LIBOBJ_INFRA_PTR_OFF, &infra) == 0 &&
            infra >= 0x10000ULL && im_read_u64(ctx.fd_im_mem, infra + 0xf0ULL, &node) == 0) {
            for (int hop = 0; hop < 64 && node >= 0x10000ULL; hop++) {
                uint32_t cnt = 0;
                uint64_t arr = 0, next = 0;
                if (im_read_u64(ctx.fd_im_mem, node + 0x00ULL, &next) != 0) break;
                if (im_read_u32(ctx.fd_im_mem, node + 0x40ULL, &cnt) != 0) break;
                if (im_read_u64(ctx.fd_im_mem, node + 0x48ULL, &arr) != 0) break;
                if (cnt > 0 && cnt <= 4096 && arr >= 0x10000ULL) {
                    for (uint32_t j = 0; j < cnt; j++) {
                        uint64_t ka = arr + (uint64_t)j * 0x50ULL;
                        uint32_t kc = 0, val = 0;
                        if (im_read_u32(ctx.fd_im_mem, ka + 0x04ULL, &kc) != 0) break;
                        (void)im_read_u32(ctx.fd_im_mem, ka + 0x14ULL, &val);
                        int seen = 0;
                        for (int t = 0; t < nk; t++) if (keys[t] == kc) { seen = 1; break; }
                        if (!seen && nk < 96) keys[nk++] = kc;
                        if (nv < 1024) { vaddr[nv] = ka + 0x14ULL; vkey[nv] = kc; vbase[nv] = val; nv++; }
                    }
                }
                node = next;
            }
        }
        fprintf(fp, "9_infra_keys(%d distinct):", nk);
        for (int t = 0; t < nk; t++) fprintf(fp, " 0x%x", keys[t]);
        fprintf(fp, "\n");

        fprintf(fp, "10_press_capture: watching %d key slots for 4.0 s...\n", nv);
        fflush(fp);
        int changed = 0;
        for (int t = 0; t < 80 && changed < 32; t++) { /* 4.0 s @ 50 ms */
            for (int k = 0; k < nv; k++) {
                uint32_t v = 0;
                if (im_read_u32(ctx.fd_im_mem, vaddr[k], &v) == 0 && v != vbase[k]) {
                    fprintf(fp, "   CHANGED key=0x%x  %u -> %u%s\n", vkey[k], vbase[k], v,
                            (vkey[k] == OG_KEY_TOGGLE) ? "  <== OG_KEY_TOGGLE" : "  <== candidate key");
                    vbase[k] = v;
                    changed++;
                    fflush(fp);
                }
            }
            usleep(50000u);
        }
        if (changed == 0)
            fprintf(fp, "   (no key changed during 4s window)\n");
    }

    ctx_close(&ctx);
    fprintf(fp, "PROBE_DONE\n");
    fclose(fp);
    return 0;
}
#endif /* !OG_LEAN */

static void daemonize(void) {
    pid_t p = fork();
    if (p < 0) _exit(1);
    if (p > 0) _exit(0);
    (void)setsid();
    p = fork();
    if (p < 0) _exit(1);
    if (p > 0) _exit(0);
    (void)chdir("/");
    int devnull = open("/dev/null", O_RDWR);
    if (devnull >= 0) {
        (void)dup2(devnull, 0);
        (void)dup2(devnull, 1);
        (void)dup2(devnull, 2);
        if (devnull > 2) close(devnull);
    }
}

static const struct og_safety_cfg OG_CFG = { "/setting", "/tmp_wbshd", "/setting/opengated" };

static int card_dev_readable(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    unsigned char sec[512];
    int64_t n = read(fd, sec, sizeof(sec));
    close(fd);
    return (n > 0) ? 1 : 0;
}

static int name_is_card(const char *n) {
    if (n[0] == 'm' && n[1] == 'm' && n[2] == 'c') return 1;
    for (int i = 0; n[i] && n[i+1] && n[i+2] && n[i+3]; i++)
        if (n[i]=='n' && n[i+1]=='v' && n[i+2]=='m' && n[i+3]=='e') return 1;
    return 0;
}

static int card_in_partitions(void) {
    FILE *pf = fopen("/proc/partitions", "r");
    if (!pf) return 0;
    char line[256];
    int found = 0;
    while (fgets(line, sizeof(line), pf)) {
        unsigned long major = 0, minor = 0, blocks = 0;
        char name[64] = {0};
        if (sscanf(line, "%lu %lu %lu %63s", &major, &minor, &blocks, name) == 4) {
            if (blocks > 1024UL && name_is_card(name)) { found = 1; break; }
        }
    }
    fclose(pf);
    return found;
}

static char g_card_diag[192] = {0};

static int card_present(void) {
    if (card_in_partitions()) { snprintf(g_card_diag, sizeof(g_card_diag), "partitions=1"); return 1; }

    int nv1 = card_dev_readable("/dev/nvme0n1p1"), nv0 = card_dev_readable("/dev/nvme0n1");
    int mb1 = card_dev_readable("/dev/mmcb1"),      ma1 = card_dev_readable("/dev/mmca1");
    if (nv1 || nv0 || mb1 || ma1) {
        snprintf(g_card_diag, sizeof(g_card_diag),
                 "partitions=0 dev:nvme0n1p1=%d nvme0n1=%d mmcb1=%d mmca1=%d", nv1, nv0, mb1, ma1);
        return 1;
    }

    int mnt_hit = 0;
    FILE *mf = fopen("/proc/mounts", "r");
    if (mf) {
        char line[512];
        while (fgets(line, sizeof(line), mf)) {
            char dev[128], mnt[192], fstype[64];
            if (sscanf(line, "%127s %191s %63s", dev, mnt, fstype) == 3) {
                if (strncmp(dev, "/dev/mmc", 8) == 0 || strncmp(dev, "/dev/nvme", 9) == 0 ||
                    strncmp(mnt, "/image_ms", 9) == 0 || strncmp(mnt, "/mnt/sd", 7) == 0) { mnt_hit = 1; break; }
            }
        }
        fclose(mf);
    }
    snprintf(g_card_diag, sizeof(g_card_diag),
             "partitions=0 dev:nvme0n1p1=%d nvme0n1=%d mmcb1=%d mmca1=%d mount=%d", nv1, nv0, mb1, ma1, mnt_hit);
    return mnt_hit;
}

static void dump_card_probe(int present) {
    FILE *fp = fopen("/tmp_wbshd/card_probe.log", "w");
    if (!fp) return;
    fprintf(fp, "card_present=%d (%s)\n", present, g_card_diag);
    FILE *pf = fopen("/proc/partitions", "r");
    if (pf) {
        char line[256];
        fprintf(fp, "--- /proc/partitions ---\n");
        while (fgets(line, sizeof(line), pf)) fputs(line, fp);
        fclose(pf);
    }
    fclose(fp);
}

static int ae_pre_write(void) {
    if (g_ram_test) return 0;
    if (g_ae_noted) return 0;
    if (og_note_attempt(&OG_CFG) < 0) return -1;
    g_ae_noted = 1;
    return 0;
}

static long long read_boot_time(void) {
    int fd = open("/proc/snsc_boot_time", O_RDONLY);
    if (fd < 0) return -1;
    char buf[64];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) return -1;
    buf[n] = 0;
    long long v = 0;
    int seen = 0;
    for (ssize_t i = 0; i < n; i++) {
        char c = buf[i];
        if (c >= '0' && c <= '9') { v = v * 10 + (c - '0'); seen = 1; }
        else if (seen) break;
        else if (c == ' ' || c == '\t' || c == '\n' || c == '\r') continue;
        else break;
    }
    return seen ? v : -1;
}

int main(int argc, char **argv) {
    if (argc >= 3 && strcmp(argv[1], "--exec-probe") == 0) {
        int fd = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (fd >= 0) {
            char line[80];
            int L = snprintf(line, sizeof(line), "EXEC_OK euid=%u pid=%d\n",
                             (unsigned)geteuid(), (int)getpid());
            if (L > 0) (void)write(fd, line, (size_t)L);
            close(fd);
        }
        return 0;
    }

    if (argc >= 2 && strcmp(argv[1], "--self-check") == 0) {
        return run_self_check();
    }

#ifndef OG_LEAN
    if (argc >= 2 && strcmp(argv[1], "--compat-check") == 0) {
        return run_compat_check();
    }
    if (argc >= 2 && strcmp(argv[1], "--probe") == 0) {
        return run_probe();
    }
#endif

    g_ram_test = (argc >= 2 && strcmp(argv[1], "--ram-test") == 0);
    int from_fserr = (argc >= 2 && strcmp(argv[1], "--from-fserr") == 0);

    if (from_fserr) {
        int lock_fd = open("/setting/opengated.lock", O_WRONLY | O_CREAT, 0600);
        if (lock_fd >= 0 && flock(lock_fd, LOCK_EX | LOCK_NB) != 0) {
            _exit(0);
        }
    }

    if (!g_ram_test) { boot_mark_reset(); boot_mark("exec"); }

    if (from_fserr) {
        boot_mark("pre_daemonize");
        daemonize();
        boot_mark("post_daemonize");
    }

    if (!g_ram_test) {
        for (int t = 0; t < 300 && !ram_dir_writable(OG_CFG.ram_dir); t++) usleep(200000);
    }
    boot_mark("launch");

    if (!g_ram_test && og_claim_boot(&OG_CFG) != OG_CLAIM_WON) {
        boot_mark("claim_lost");
        return 0;
    }
    boot_mark("claimed");

    signal(SIGPIPE, SIG_IGN);
    signal(SIGHUP, SIG_IGN);
    if (g_ram_test) {
        signal(SIGINT, ram_test_signal);
        signal(SIGTERM, ram_test_signal);
    }

    if (from_fserr) usleep(1000000);

    {
        int dcfd = open("/proc/sys/vm/drop_caches", O_WRONLY);
        if (dcfd >= 0) { (void)write(dcfd, "3\n", 2); close(dcfd); }
    }

    struct og_libs libs;
    for (int tries = 0; tries < 300; tries++) {
        if (load_sony_libs(&libs) == OG_OK) break;
        usleep(200000);
    }
    if (!libs.osal_valloc || !libs.osal_dyn_id) { boot_mark("giveup_libs"); return 2; }
    boot_mark("libs_ok");

    struct og_im im;
    memset(&im, 0, sizeof(im));
    for (int tries = 0; tries < 900; tries++) {
        im.pid = find_im_pid();
        if (im.pid > 0 && find_im_maps(&im) == OG_OK) break;
        usleep(200000);
    }
    if (im.pid <= 0 || !im.libmpr_base) { boot_mark("giveup_im"); return 3; }
    boot_mark("im_ok");

    char mem_path[64];
    snprintf(mem_path, sizeof(mem_path), "/proc/%d/mem", im.pid);
    int fd_im_ro = open(mem_path, O_RDONLY);
    if (fd_im_ro < 0) return 4;

    uint32_t boot_mode = OG_MODE_OFF;
    int has_override = check_override(&boot_mode);
    boot_mark(has_override ? "override=1" : "override=0");
    g_want_mode = boot_mode;
    write_status_file(&im, 99, 0, "boot_ready_normal");

    if (!g_ram_test) {
        int card = card_present();
        dump_card_probe(card);
        boot_mark(card ? "card=yes" : "card=no");
        int ae = og_safety_gate(&OG_CFG, card);
        if (ae == OG_ACT_REMOVE) {
            og_remove_self(&OG_CFG);
            write_status_file(&im, 99, 0, "ae_self_remove");
            return 0;
        }
        if (ae == OG_ACT_RUN_STOCK) {
            g_ae_inert = 1;
            g_want_mode = OG_MODE_OFF;
            boot_mark("inert_nocard_C1_disabled");
            write_status_file(&im, 99, 0, "ae_run_stock_nocard");
        }
    }

    uint32_t hold_ticks = 0;
    int toggled_while_held = 0;
    uint32_t tick = 0;

    boot_mark("armed");
    for (;;) {
        if (g_ram_test && g_stop) {
            if (g_applied_once && g_cur_mode != OG_MODE_OFF) {
                int rc = reconcile(&libs, &im, OG_MODE_OFF);
                write_status_file(&im, 0, 0, (rc == OG_OK) ? "ramtest_restored_stock"
                                                           : "ramtest_restore_err_coldboot_clears");
            } else {
                write_status_file(&im, 0, 0, "ramtest_exit_nothing_applied");
            }
            break;
        }

        if (!g_ram_test) {
            long long bt = read_boot_time();
            if (bt >= 0) {
                if (g_last_boot_time >= 0 && bt + 2 < g_last_boot_time && !has_override) {
                    if (g_cur_mode != OG_MODE_OFF) {
                        (void)reconcile(&libs, &im, OG_MODE_OFF);
                    }
                    g_want_mode = OG_MODE_OFF;
                    g_cur_mode  = OG_MODE_OFF;
                    g_applied_once = 0;
                    hold_ticks = 0;
                    toggled_while_held = 0;
                    write_status_file(&im, 99, 0, "resume_reset_to_normal");
                }
                g_last_boot_time = bt;
            }
        }

        uint32_t sysmode = OG_SYSMODE_MOVIE;
        if (im_read_u32(fd_im_ro, im.appfw_base + OG_APPFW_SYSMODE_OFF, &sysmode) != 0) {
            int old_pid = im.pid;
            close(fd_im_ro);
            usleep(500000);
            im.pid = find_im_pid();
            if (im.pid > 0 && find_im_maps(&im) == OG_OK) {
                im.key_count = 0;
                snprintf(mem_path, sizeof(mem_path), "/proc/%d/mem", im.pid);
                fd_im_ro = open(mem_path, O_RDONLY);
            }
            if (fd_im_ro < 0) { usleep(500000); continue; }
            if (im.pid != old_pid && !has_override) {
                g_want_mode = OG_MODE_OFF;
                g_cur_mode  = OG_MODE_OFF;
                g_applied_once = 0;
                hold_ticks = 0;
                toggled_while_held = 0;
                write_status_file(&im, 99, 0, "restart_reset_to_normal");
            }
            continue;
        }

        if ((tick % 20u) == 0u) {
            uint32_t ov = 0;
            if (check_override(&ov)) {
                has_override = 1;
                if (ov != g_want_mode) {
                    g_want_mode = ov;
                    g_applied_once = 0;
                }
            }
        }

        if (sysmode != OG_SYSMODE_MOVIE && hold_ticks == 0 && (tick % 20u) == 0u) {
            find_key_addrs(fd_im_ro, &im);
        }

        if (!g_applied_once && sysmode != OG_SYSMODE_MOVIE && !g_ae_inert && g_want_mode == OG_MODE_OFF) {
            g_cur_mode = OG_MODE_OFF;
            g_applied_once = 1;
            g_last_apply_tick = tick;
            find_key_addrs(fd_im_ro, &im);
            write_status_file(&im, sysmode, 0, "boot_stock_normal_c1_armed");
        } else if (!g_applied_once && sysmode != OG_SYSMODE_MOVIE && !g_ae_inert) {
            if (ae_pre_write() != 0) {
                og_remove_self(&OG_CFG);
                write_status_file(&im, sysmode, 0, "ae_note_fail_remove");
                return 0;
            }
            int rc = reconcile(&libs, &im, g_want_mode);
            g_last_rc = rc;
            if (rc == OG_OK) {
                g_last_apply_tick = tick;
                g_cur_mode = g_want_mode;
                g_applied_once = 1;
                g_apply_count++;
                find_key_addrs(fd_im_ro, &im);
                write_status_file(&im, sysmode, 0, "applied_boot");
                tally_blink(&libs, 2, 120, 120);
                if (!g_splash_shown) {
                    g_splash_shown = 1;
                    show_osd_pill(&im, fd_im_ro, "OPEN GATE 3:2", 0x3f6fu, 1100);
                }
            } else {
                write_status_file(&im, sysmode, 0, "apply_retry");
                usleep(500000);
            }
        }

        int key_down = 0;
        if (!has_override && sysmode != OG_SYSMODE_MOVIE && !g_ae_inert) {
            key_down = read_toggle_pressed(fd_im_ro, &im);
            if (key_down) {
                if (!toggled_while_held) {
                    hold_ticks++;
                    if (hold_ticks >= OG_HOLD_TICKS) {
                        uint32_t next_mode = (g_cur_mode == OG_MODE_OPEN_GATE) ? OG_MODE_OFF : OG_MODE_OPEN_GATE;
                        if (next_mode != OG_MODE_OFF && ae_pre_write() != 0) {
                            og_remove_self(&OG_CFG);
                            write_status_file(&im, sysmode, 1, "ae_note_fail_remove");
                            return 0;
                        }
                        int rc = reconcile(&libs, &im, next_mode);
                        g_last_rc = rc;
                        if (rc == OG_OK) {
                            g_last_apply_tick = tick;
                            g_cur_mode = next_mode;
                            g_want_mode = next_mode;
                            g_applied_once = 1;
                            g_toggle_count++;
                            g_apply_count++;
                            if (next_mode == OG_MODE_OPEN_GATE) {
                                tally_blink(&libs, 2, 120, 120);
                                show_osd_pill(&im, fd_im_ro, "OPEN GATE 3:2", 0x3f6fu, 1100);
                            } else {
                                tally_blink(&libs, 1, 450, 0);
                                show_osd_pill(&im, fd_im_ro, "NORMAL 16:9", 0x49ffu, 1100);
                            }
                            write_status_file(&im, sysmode, 1, "c1_toggled");
                        } else {
                            write_status_file(&im, sysmode, 1, "c1_toggle_err");
                        }
                        toggled_while_held = 1;
                        hold_ticks = 0;
                    }
                }
            } else {
                hold_ticks = 0;
                toggled_while_held = 0;
            }
        } else {
            hold_ticks = 0;
            toggled_while_held = 0;
        }

        if (g_ae_noted && g_applied_once && (uint32_t)(tick - g_last_apply_tick) >= 600u) {
            og_clear_attempts(&OG_CFG);
            g_ae_noted = 0;
        }

        if ((tick % 50u) == 0u) {
            write_status_file(&im, sysmode, key_down, "running");
        }
        tick++;
        usleep(OG_POLL_US);
    }
    return 0;
}
