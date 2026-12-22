/* SPDX-License-Identifier: GPL-3.0-or-later
 * og_rules.h - when the resident program may touch the camera. No system call in here except through
 * og_safety's marker files, so that the PC tests run the same code as the camera.
 *
 * The program looks at the camera ten times a second and asks og_rules_tick() what to do. */
#ifndef OG_RULES_H
#define OG_RULES_H
#include <stdint.h>
#include "og_safety.h"

#define OG_HOLD_TICKS     15u    /* 1.5 s of holding the button */
#define OG_SETTLE_TICKS   30u    /* 3 s with the same mode value before anything is written */
#define OG_HEALTHY_TICKS  200u   /* 20 s after the last write attempt with the camera alive: the crash note goes. Upstream
                                  * waits 60 s, but its first versions applied by themselves at power-on. Here only the
                                  * button applies, so a crash cannot repeat by itself, and a long wait would take two short
                                  * takes with a battery change after each for two crashes. */
#define OG_RETRY_TICKS    10u    /* 1 s between automatic attempts to put the factory state back */
#define OG_RAW_TICKS      100u   /* 10 s between attempts to give the raw buffer its factory size ... */
#define OG_RAW_TRIES      5      /* ... and how many */
#define OG_WARN_TICKS     30u    /* 3 s between warnings while a mixed state is on and cannot be cleared */
#define OG_WAKE_TICKS     10u    /* after the power switch: one second for the camera to settle, and then the first warning */
#define OG_FAILS_WARN     3      /* put backs that failed in a row in photo mode before the owner is told */

/* The camera's mode value (ZV-E1 2.02), as its own log showed it on 18-Dec-2026. Any other value is one nobody has seen. */
enum og_mode {
    OG_MODE_OFF      = 0,        /* from switching off until it is nearly up again */
    OG_MODE_STARTING = 1,        /* 0.2 s after that */
    OG_MODE_PHOTO    = 2,
    OG_MODE_MOVIE    = 3,        /* and S&Q */
    OG_MODE_USB      = 4,        /* the cable is in. ArcaneLantern's steps, which are sent over USB, write in this one */
};

enum og_do {
    OG_DO_NOTHING = 0,
    OG_DO_APPLY   = 1,   /* apply open gate, then call og_rules_result() */
    OG_DO_RESTORE = 2,   /* put the factory state back, then call og_rules_result() */
    OG_DO_WARN    = 3,   /* something is left over and cannot be cleared now: blink */
    OG_DO_REMOVE  = 4,   /* the crash note cannot be written: remove this program and stop */
    OG_DO_EXIT    = 5,   /* asked to stop and nothing is left applied */
};

struct og_tick {
    uint32_t mode;      /* the mode value now. Open gate goes on in photo mode only. It is also put back over USB, if asked to stop */
    int key;            /* the button: 1 down, 0 up, -1 it could not be read (photo mode only) */
    int late;           /* for a while nobody looked at the button: what it did meanwhile is not known */
    int woke;           /* the camera came back from the power switch since the tick before: the coprocessor is at factory */
    int gone;           /* without the switch: the coprocessor is at factory, or cannot be read */
    int blind;          /* the last look at the coprocessor got no answer, and it is going to look again */
    int card_off;       /* OPENGATE.OFF is on the card */
    int stop;           /* asked to stop */
};

struct og_rules {
    const struct og_safety_cfg *cfg;   /* NULL in a RAM test: no marker file is written */
    int      inert;                    /* this power-on applies nothing */
    int      on;                       /* open gate is applied */
    int      clean_pending;            /* something of it may be left in memory: put it back */
    int      raw_pending;              /* only the raw buffer is left at its larger size */
    int      raw_tries;                /* how often it may still be tried; a larger buffer does no harm */
    int      raw_only;                 /* the RESTORE in hand is only about the raw buffer */
    int      stopping;                 /* asked to stop: what is left to do is to put back */
    int      by_button;                /* the last APPLY or RESTORE was asked with the button */
    int      noted;                    /* a crash note of this run is on the settings partition */
    int      released;                 /* the button has been seen up since photo mode began and since the last change */
    int      fails;                    /* put backs that failed in a row */
    int      told;                     /* the owner was told since the last of them */
    int      refused;                  /* an apply was stopped because its crash note could not be written */
    int      owed;                     /* the camera may have filmed with a part of it in memory, and nothing has told the owner yet */
    uint32_t last_mode, settle, hold, healthy, wait;
};

void og_rules_init(struct og_rules *r, const struct og_safety_cfg *cfg, int inert);
enum og_do og_rules_tick(struct og_rules *r, const struct og_tick *in);
int og_rules_begin(struct og_rules *r, int on);   /* right before the first write of a change. 0, or -1: do not write */
void og_rules_result(struct og_rules *r, int on, int rc, int raw_pending);
void og_rules_app_restarted(struct og_rules *r);

#endif
