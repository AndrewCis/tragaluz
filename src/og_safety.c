/* SPDX-License-Identifier: GPL-3.0-or-later
 * og_safety.c — implementation of the FX3A loader anti-brick boot-safety gate (SAFETY.md Rules A–E).
 * From OpenGate Studio / ImweBa/fx3a-open-gate V8. Changed here: every marker is flushed to the flash, its
 * directory entry included, before the caller goes on; a note that is only in memory is lost in the crash it is for.
 * POSIX-only (open/O_CREAT/O_EXCL, unlink, stat): compiles for the camera (zig aarch64) and for the
 * host test harness unchanged. No dynamic allocation, no card reads, no /usr access, no mounts. */
#include "og_safety.h"

#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
#include <sys/stat.h>

/* Counter file leaf names. Empty files, created and deleted — never rewritten (SAFETY.md §3). */
#define OG_ATTEMPT_1 "og_attempt.1"   /* Rule B: crash-counter notes */
#define OG_ATTEMPT_2 "og_attempt.2"
#define OG_ATTEMPT_3 "og_attempt.3"   /* must never exist; its presence is a doubt -> Rule C */
#define OG_NOCARD_1  "og_nocard.1"    /* Rule A: "previous boot had no card" marker */
#define OG_NOCARD_2  "og_nocard.2"    /* must never exist; presence is a doubt -> Rule C */
#define OG_START_1   "og_start.1"     /* a start that has not been up long enough yet */
#define OG_START_2   "og_start.2"
#define OG_CLAIM     "opengated.boot.claim"  /* Rule D: one-helper-per-boot claim, on RAM disk */
/* Persistent data files the loader may create on /setting. Removal must delete these too, so an
 * auto-removal (2 crashes) leaves ZERO stale state behind -- the manual uninstaller already does. */
#define OG_DATA_MODE "open_gate.dat"
#define OG_DATA_DSQ  "open_gate_dsq.dat"
#define OG_DATA_RLE  "opengate_boot.rle"
#define OG_DATA_BOOT "opengated_boot.txt"   /* DIAG boot trace */

static int join(char *out, int cap, const char *dir, const char *leaf) {
    int n = snprintf(out, (size_t)cap, "%s/%s", dir, leaf);
    return (n > 0 && n < cap) ? 0 : -1;
}

/* Does `leaf` exist under `dir`?  1 = yes, 0 = no, -1 = cannot tell (a doubt). */
static int exists(const char *dir, const char *leaf) {
    char p[256];
    if (join(p, sizeof(p), dir, leaf) != 0) return -1;
    struct stat st;
    if (stat(p, &st) == 0) return 1;
    if (errno == ENOENT) return 0;
    return -1;
}

/* Flush the directory, so that a file made or deleted in it stays so after a sudden power loss. */
static void sync_dir(const char *dir) {
    int fd = open(dir, O_RDONLY);
    if (fd < 0) return;
    (void)fsync(fd);
    close(fd);
}

/* Create an empty marker. 0 = created or already present, -1 = cannot write (a doubt). */
static int mark(const char *dir, const char *leaf) {
    char p[256];
    if (join(p, sizeof(p), dir, leaf) != 0) return -1;
    int fd = open(p, O_WRONLY | O_CREAT, 0600);
    if (fd < 0) return (errno == EEXIST) ? 0 : -1;
    int rc = fsync(fd);
    close(fd);
    sync_dir(dir);
    return rc == 0 ? 0 : -1;
}

static void unmark(const char *dir, const char *leaf) {
    char p[256];
    if (join(p, sizeof(p), dir, leaf) == 0) (void)unlink(p);  /* ENOENT is fine */
}

int og_claim_boot(const struct og_safety_cfg *cfg) {
    char p[256];
    if (join(p, sizeof(p), cfg->ram_dir, OG_CLAIM) != 0) return OG_CLAIM_DOUBT;
    int fd = open(p, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd >= 0) { close(fd); return OG_CLAIM_WON; }
    return errno == EEXIST ? OG_CLAIM_LOST : OG_CLAIM_DOUBT;
}

/* Rule C helper: any doubt about the counters removes. */
static int attempts_or_doubt(const struct og_safety_cfg *cfg, int *out_remove) {
    int e3 = exists(cfg->setting_dir, OG_ATTEMPT_3);
    int e1 = exists(cfg->setting_dir, OG_ATTEMPT_1);
    int e2 = exists(cfg->setting_dir, OG_ATTEMPT_2);
    if (e1 < 0 || e2 < 0 || e3 < 0 || e3 == 1 || (e2 && !e1)) { *out_remove = 1; return -1; } /* unreadable, >2, or out of order */
    *out_remove = 0;
    return (e1 ? 1 : 0) + (e2 ? 1 : 0);
}

int og_crash_gate(const struct og_safety_cfg *cfg) {
    int remove_flag = 0;
    return (attempts_or_doubt(cfg, &remove_flag) >= 2 || remove_flag) ? OG_ACT_REMOVE : OG_ACT_PROCEED;
}

int og_safety_gate(const struct og_safety_cfg *cfg, int card_present) {
    /* Rule B/C: two uncleared crash notes (or any counter doubt) -> remove, before anything else. */
    if (og_crash_gate(cfg) != OG_ACT_PROCEED) return OG_ACT_REMOVE;

    /* Rule A: card presence drives the no-card removal streak. */
    if (!card_present) {
        int nc2 = exists(cfg->setting_dir, OG_NOCARD_2);
        int nc1 = exists(cfg->setting_dir, OG_NOCARD_1);
        if (nc1 < 0 || nc2 < 0 || nc2 == 1) return OG_ACT_REMOVE;   /* Rule C */
        if (nc1 == 1) return OG_ACT_REMOVE;                          /* second no-card boot in a row */
        if (mark(cfg->setting_dir, OG_NOCARD_1) != 0) return OG_ACT_REMOVE; /* can't write -> doubt */
        return OG_ACT_RUN_STOCK;    /* first no-card boot: apply nothing, stay installed */
    }
    /* Any card-present power-on clears the no-card streak (with or without a settings file). */
    unmark(cfg->setting_dir, OG_NOCARD_1);
    unmark(cfg->setting_dir, OG_NOCARD_2);
    sync_dir(cfg->setting_dir);
    return OG_ACT_PROCEED;
}

int og_note_attempt(const struct og_safety_cfg *cfg) {
    int e1 = exists(cfg->setting_dir, OG_ATTEMPT_1);
    int e2 = exists(cfg->setting_dir, OG_ATTEMPT_2);
    if (e1 < 0 || e2 < 0) return -1;                 /* doubt */
    if (!e1) return mark(cfg->setting_dir, OG_ATTEMPT_1) == 0 ? 0 : -1;
    if (!e2) return mark(cfg->setting_dir, OG_ATTEMPT_2) == 0 ? 0 : -1;
    return -1; /* both already present: the gate should have removed; never note a third */
}

/* The last one first: if the battery goes in between, what stays is a lower count and not a doubt. */
void og_clear_attempts(const struct og_safety_cfg *cfg) {
    unmark(cfg->setting_dir, OG_ATTEMPT_3);
    unmark(cfg->setting_dir, OG_ATTEMPT_2);
    unmark(cfg->setting_dir, OG_ATTEMPT_1);
    sync_dir(cfg->setting_dir);
}

int og_note_start(const struct og_safety_cfg *cfg) {
    int e1 = exists(cfg->setting_dir, OG_START_1);
    int e2 = exists(cfg->setting_dir, OG_START_2);
    if (e1 < 0 || e2 < 0 || e2) return 1;              /* unreadable, two already, or out of order */
    return mark(cfg->setting_dir, e1 ? OG_START_2 : OG_START_1) == 0 ? 0 : 1;
}

void og_clear_starts(const struct og_safety_cfg *cfg) {
    unmark(cfg->setting_dir, OG_START_2);
    unmark(cfg->setting_dir, OG_START_1);
    sync_dir(cfg->setting_dir);
}

int og_remove_self(const struct og_safety_cfg *cfg) {
    /* 1) Make the next boot stock: unlink the daemon binary. The /usr hook line is guarded, so a
     *    missing binary means a 100% stock boot with zero writes to /usr. This is the single safe
     *    operation that SAFETY.md §3 requires first. */
    (void)unlink(cfg->daemon_path);
    sync_dir(cfg->setting_dir);
    struct stat st;
    if (stat(cfg->daemon_path, &st) == 0 || errno != ENOENT) {
        /* It is still there, or may be. The marks stay, and this one makes every start try again, with a card or without. */
        (void)mark(cfg->setting_dir, OG_ATTEMPT_3);
        return -1;
    }
    /* 2) Delete this module's own counter/state files (persistent partition only). */
    unmark(cfg->setting_dir, OG_ATTEMPT_1);
    unmark(cfg->setting_dir, OG_ATTEMPT_2);
    unmark(cfg->setting_dir, OG_ATTEMPT_3);
    unmark(cfg->setting_dir, OG_NOCARD_1);
    unmark(cfg->setting_dir, OG_NOCARD_2);
    unmark(cfg->setting_dir, OG_START_1);
    unmark(cfg->setting_dir, OG_START_2);
    /* Also delete the persistent data files, so a crash-removal can't leave a stale mode or
     * de-squeeze ratio that a later install would re-read and re-apply. */
    unmark(cfg->setting_dir, OG_DATA_MODE);
    unmark(cfg->setting_dir, OG_DATA_DSQ);
    unmark(cfg->setting_dir, OG_DATA_RLE);
    unmark(cfg->setting_dir, OG_DATA_BOOT);
    sync_dir(cfg->setting_dir);
    return 0;
}
