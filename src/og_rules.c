/* SPDX-License-Identifier: GPL-3.0-or-later
 * og_rules.c - see og_rules.h. */
#include "og_rules.h"
#include "og_engine.h"
#include <string.h>

void og_rules_init(struct og_rules *r, const struct og_safety_cfg *cfg, int inert) {
    memset(r, 0, sizeof(*r));
    r->cfg = cfg;
    r->inert = inert;
    r->last_mode = 0xffffffffu;
}

static void unsettle(struct og_rules *r) {
    r->settle = 0;
    r->hold = 0;
    r->released = 0;
}

/* Before any write: a note that survives a crash. Two notes left over at power-on remove the program. An attempt that only looks
 * and writes nothing leaves none. */
int og_rules_begin(struct og_rules *r, int on) {
    /* Not for the raw buffer alone: four bytes, at most 50 s after a put back that had its own note. With a note for each of these
     * one would be on the flash for over a minute, and a battery change in that time would count as a crash.
     * Not before stopping either: the USB tools may have taken the program away already, and nothing would remove that note. */
    if (!r->cfg || r->noted || r->raw_only || r->stopping) return 0;
    if (og_note_attempt(r->cfg) != 0) {
        /* A put back goes ahead even without a note: it leaves less in memory, not more. The next apply is refused. */
        r->refused = on;
        return on ? -1 : 0;
    }
    r->noted = 1;
    r->healthy = 0;
    return 0;
}

static enum og_do ask(struct og_rules *r, enum og_do what, int by_button) {
    r->by_button = by_button;
    r->raw_only = 0;
    return what;
}

/* The coprocessor is at factory, or may be: what the other memories still hold has to go. */
static void left_over(struct og_rules *r) {
    if (r->on || r->raw_pending) r->clean_pending = 1;
    r->on = 0;
    r->fails = r->told = 0;
    unsettle(r);
}

void og_rules_app_restarted(struct og_rules *r) {
    /* The camera application started again by itself. Its own memory is factory, the rest may not be.
     * The note stays on the settings partition: this was a crash. */
    r->noted = 0;
    left_over(r);
}

enum og_do og_rules_tick(struct og_rules *r, const struct og_tick *in) {
    const int photo = (in->mode == OG_MODE_PHOTO), movie = (in->mode == OG_MODE_MOVIE), usb = (in->mode == OG_MODE_USB);
    const int up = photo || movie || usb;    /* anything else: being switched off, not up again yet, or unknown. Nothing is done */

    if (r->refused) return OG_DO_REMOVE;     /* nothing of it is in memory */
    r->stopping = in->stop;

    if (in->woke) {
        left_over(r);
        r->healthy = OG_HEALTHY_TICKS;       /* it went to sleep and woke up: that was no crash */
        r->wait = OG_WAKE_TICKS;
    }
    if (in->gone) { left_over(r); r->wait = r->healthy = 0; }      /* why is not known: the crash note stays for 20 s more from here */
    if (in->mode != r->last_mode) {
        unsettle(r);
        if (movie && !in->woke) r->wait = 0;                       /* a warning is due at once, however short the visit */
    }
    r->last_mode = in->mode;
    if (movie || !up) unsettle(r);
    else if (r->settle < OG_SETTLE_TICKS) r->settle++;
    if (r->wait) r->wait--;

    if (r->noted && up && !in->blind && ++r->healthy >= OG_HEALTHY_TICKS) {
        og_clear_attempts(r->cfg);
        r->noted = 0;
    }
    if (in->stop && !r->on && !r->clean_pending) return OG_DO_EXIT;

    if (!up) return OG_DO_NOTHING;
    if (r->owed && !usb) {                             /* also if it is in photo mode again by now */
        r->owed = 0;
        r->told = 1;
        r->wait = OG_WARN_TICKS;
        return OG_DO_WARN;
    }
    if (movie) {
        if (r->clean_pending && !r->wait) { r->wait = OG_WARN_TICKS; return OG_DO_WARN; }
        return OG_DO_NOTHING;
    }
    if (photo) {
        if (in->late) r->hold = 0;           /* a press counts only if all of it was seen */
        if (in->key <= 0) { r->hold = 0; if (!in->key) r->released = 1; }  /* not read: neither let go nor held, so the count starts again */
        else if (r->released && r->hold < OG_HOLD_TICKS) r->hold++;
    } else if (!in->stop) return OG_DO_NOTHING;        /* over USB it only puts back, and only to stop */
    if (r->settle < OG_SETTLE_TICKS) return OG_DO_NOTHING;

    /* what has to go goes first: left-overs, a stop request, or the card's OPENGATE.OFF */
    if (r->clean_pending || (r->on && (in->stop || in->card_off))) {
        if (r->wait) return OG_DO_NOTHING;
        if (r->fails >= OG_FAILS_WARN && !r->told) {
            r->told = 1;
            r->wait = OG_WARN_TICKS;
            return OG_DO_WARN;
        }
        r->wait = OG_RETRY_TICKS;
        return ask(r, OG_DO_RESTORE, 0);
    }
    if (r->inert || !photo) return OG_DO_NOTHING;

    if (r->hold >= OG_HOLD_TICKS) {
        r->hold = 0;
        r->released = 0;                     /* one change per press */
        if (r->on) return ask(r, OG_DO_RESTORE, 1);
        return in->card_off ? OG_DO_NOTHING : ask(r, OG_DO_APPLY, 1);
    }
    if (r->raw_pending && r->raw_tries > 0 && !r->on && !r->wait && !r->hold) {
        r->raw_tries--;
        r->wait = OG_RAW_TICKS;
        r->by_button = 0;
        r->raw_only = 1;
        return OG_DO_RESTORE;
    }
    return OG_DO_NOTHING;
}

void og_rules_result(struct og_rules *r, int on, int rc, int raw_pending) {
    const int raw_only = r->raw_only;
    r->raw_only = 0;
    if (!raw_only && rc != OG_ERR_IN_MOVIE) r->healthy = 0;        /* that one wrote nothing */
    if (rc == OG_OK) {
        r->on = on;
        r->clean_pending = r->fails = r->told = 0;
        if (!on && raw_pending && !r->raw_pending) { r->raw_tries = OG_RAW_TRIES; r->wait = OG_RAW_TICKS; }
        r->raw_pending = on ? 0 : raw_pending;
        return;
    }
    if (rc == OG_ERR_NOTE) return;
    if (rc == OG_ERR_IN_MOVIE) unsettle(r);
    /* Also if it was only not the moment: what has to go has to go sooner or later, and the owner has to know. Not if it was the
     * button: then nothing has to go, and the owner has had the answer. */
    if (!on && !raw_only && rc != OG_ERR_LEFT_HALF && !(rc == OG_ERR_IN_MOVIE && r->by_button)) { if (r->fails < OG_FAILS_WARN) r->fails++; r->told = 0; }
    /* A failed apply put everything back by itself and leaves the state before it. If it could not,
     * the put back is tried again and again until it works. */
    if (rc == OG_ERR_ROLLBACK_FAILED) { r->on = 0; r->clean_pending = 1; }
    /* The mode changed in the middle: what is there stays as it is until photo mode, and then it goes. */
    if (rc == OG_ERR_LEFT_HALF) { r->on = 0; r->clean_pending = 1; unsettle(r); }
    /* It takes seconds, and nobody looks at the mode meanwhile. With the button the owner gets an answer; by itself it has to say so. */
    if (r->clean_pending && !r->by_button && (rc == OG_ERR_IN_MOVIE || rc == OG_ERR_LEFT_HALF)) r->owed = 1;
}
