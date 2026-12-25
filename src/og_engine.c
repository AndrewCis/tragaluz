/* SPDX-License-Identifier: GPL-3.0-or-later
 * og_engine.c - see og_engine.h. The memory model, the record chain and the memory manager's tables are
 * OpenGate Studio's and ArcaneLantern's work (GPL v3); the apply and put-back logic is written anew. */
#include "og_engine.h"
#include "og_sites.h"
#include "og_l5_records.h"
#include "og_dmmwb.h"

#include <string.h>

#define PLANE_KEY        0x3f1u
#define PLANE_STOCK_SIZE 13271040u
#define PLANE_BIG_SIZE   14942208u
#define RESTORE_TRIES    3

/* The stored records this program changes: one (0x8c0, 23.98p), or several that follow one another in the camera's list, in its order. */
#ifndef REC_COUNT
#define REC_COUNT    1u
#define REC_ID(n)    REC_MODE
#define REC_STOCK(n) rec_stock
#define REC_NEW(n)   rec_new
#else
#define REC_ID(n)    rec_modes[n]
#define REC_STOCK(n) rec_stock[n]
#define REC_NEW(n)   rec_new[n]
#endif

#define NEW_OFF(s)   (s)->new_off
/* Three forms of a place: the factory's, and one or two of ours. Which one it has to be in goes by its group. */
static int g_region, g_fast, g_file;                   /* og_engine.h */
static uint32_t form_of(const struct og_site *s, int fast, int file) {
    if (s->grp == GRP_BASE) return s->a_off;
    if (s->grp == GRP_FILE) return file == OG_FILE_4224 ? s->a_off : file == OG_FILE_2560 ? s->b_off : s->old_off;
    return fast > 0 && (s->grp == GRP_FAST || g_region == OG_NTSC) ? s->a_off : s->old_off;
}
#undef NEW_OFF
#define NEW_OFF(s)   form_of(s, g_fast, g_file)
#undef REC_STOCK
#undef REC_NEW
#define REC_NONE(n)  (!(rec_used[g_region] >> (n) & 1u))          /* this system has no use for it: it is not even read */
#define REC_STOCK(n) rec_stock[g_region][n]
#define REC_OURS(n)  rec_new[g_region][n]
#define REC_NEW(n)   ((n) >= REC_FAST && g_fast <= 0 ? REC_STOCK(n) : REC_OURS(n))
/* What is already at the factory's bytes in the form asked for: not looked at, written or counted. */
#define SITE_IDLE(s) (memcmp(OG_POOL + (s)->old_off, OG_POOL + NEW_OFF(s), (s)->len) == 0)
#define REC_IDLE(n)  (memcmp(REC_STOCK(n), REC_NEW(n), REC_BYTES) == 0)

/* Operations, in apply order: the raw buffer, the sites of steps 1 and 2, the stored records, the other sites. */
#define N_OPS   (OG_SITE_COUNT + 1u + REC_COUNT)
#define OP_RAW  0u
_Static_assert(STEP_COUNT == OG_STEPS && STEP_CAVE == OG_STEP_KEPT, "steps");

static uint32_t g_split;                   /* number of sites in steps 1 and 2 */
static uint8_t  g_touched[N_OPS];

static uint32_t le32(const uint8_t *b) {
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}
static int cp(const struct og_io *io, uint32_t addr, uint8_t *out, uint32_t len) {
    return io->read(io->ctx, DOM_CP, addr, out, len) == OG_OK ? OG_OK : OG_ERR_IO;
}
static int bad_ptr(uint32_t v) { return (v & 3u) || v < L5_CP_LO || v >= L5_CP_HI; }

static uint32_t op_record(void) { return 1u + g_split; }              /* the first of them */
#if REC_COUNT == 1u
static int is_record(uint32_t k) { return k == op_record(); }
#define REC_OF(k) 0u
#else
static int is_record(uint32_t k) { return k - op_record() < REC_COUNT; }
#define REC_OF(k) ((k) - op_record())
#endif
static const struct og_site *op_site(uint32_t k) {
    return (k <= g_split) ? &OG_SITES[k - 1u] : &OG_SITES[k - 1u - REC_COUNT];
}
static int op_step(uint32_t k) {
    return (k == OP_RAW) ? STEP_RAW : is_record(k) ? STEP_SENSOR : op_site(k)->step;
}

static int op_idle(uint32_t k) { return k != OP_RAW && (is_record(k) ? REC_IDLE(REC_OF(k)) : SITE_IDLE(op_site(k))); }
static int op_kept(uint32_t k) { return op_step(k) == STEP_CAVE; }     /* see og_engine.h: a put back does not remove it */

/* ------------------------------------------------------------------ the stored drive records */

/* Follow the camera's own pointers to the record of mode 0x8c0, or to the first of several: the others must come right after it, in our
 * order. An address passed around as `rec` is that one's; record n is n times L5_REC further on. */
static int record_find(const struct og_io *io, uint32_t *addr) {
    uint8_t b[0x18], ids[64 * 4];
    if (cp(io, L5_IMAGER, b, 4) != OG_OK) return OG_ERR_IO;
    uint32_t ctrl = le32(b);
    if (bad_ptr(ctrl)) return OG_ERR_FOREIGN;
    if (cp(io, ctrl + L5_CTRL_DRVPARAM, b, 4) != OG_OK) return OG_ERR_IO;
    uint32_t obj = le32(b);
    if (bad_ptr(obj)) return OG_ERR_FOREIGN;
    if (cp(io, obj, b, sizeof(b)) != OG_OK) return OG_ERR_IO;
    uint32_t count = le32(b + 4), idp = le32(b + 8), base = le32(b + 0x10);
    if (count == 0 || count > 64u || bad_ptr(idp) || bad_ptr(base)) return OG_ERR_FOREIGN;
    if (cp(io, idp, ids, count * 4u) != OG_OK) return OG_ERR_IO;
    for (uint32_t i = 0; i < count; i++) {
        if (le32(ids + 4u * i) != REC_ID(0)) continue;
#if REC_COUNT > 1u
        if (i + REC_COUNT > count) return OG_ERR_FOREIGN;
        for (uint32_t n = 1; n < REC_COUNT; n++)
            if (le32(ids + 4u * (i + n)) != REC_ID(n)) return OG_ERR_FOREIGN;
#endif
        uint64_t a = (uint64_t)base + (uint64_t)i * L5_REC;
        if (a + (uint64_t)REC_COUNT * L5_REC > L5_CP_HI) return OG_ERR_FOREIGN;
        *addr = (uint32_t)a;
        return OG_OK;
    }
    return OG_ERR_FOREIGN;
}
#define REC_AT(rec0, n) ((rec0) + (n) * L5_REC)
static int record_state(const struct og_io *io, uint32_t rec0, uint32_t n, int *state) {
    uint8_t rec[L5_REC];
    if (REC_NONE(n)) { *state = 0; return OG_OK; }
    if (cp(io, REC_AT(rec0, n), rec, L5_REC) != OG_OK) return OG_ERR_IO;
    (void)n;
    int is_stock = 1, is_new = 1;
    for (uint32_t k = 0; k < REC_BYTES; k++) {
        if (rec[rec_offs[k]] != REC_STOCK(n)[k]) is_stock = 0;
        if (rec[rec_offs[k]] != REC_NEW(n)[k])   is_new = 0;
    }
    if (!is_stock && !is_new) return OG_ERR_FOREIGN;
    *state = !is_stock;                                /* one that is not to change now is at the factory's, not ours */
    return OG_OK;
}
/* Neither state, but every byte is the factory's or ours: one of our own writes, of more than one line, that was cut short. */
static int record_half(const struct og_io *io, uint32_t rec0, uint32_t n) {
    uint8_t rec[L5_REC];
    if (cp(io, REC_AT(rec0, n), rec, L5_REC) != OG_OK) return 0;
    for (uint32_t k = 0; k < REC_BYTES; k++)
        if (rec[rec_offs[k]] != REC_STOCK(n)[k] && rec[rec_offs[k]] != REC_OURS(n)[k]) return 0;
    return 1;
}
/* Only the listed bytes change; the others go back as they are at this moment. */
static int record_write(const struct og_io *io, uint32_t rec0, uint32_t n, int on) {
    uint8_t rec[L5_REC];
    const uint8_t *want = on ? REC_NEW(n) : REC_STOCK(n);
    if (cp(io, REC_AT(rec0, n), rec, L5_REC) != OG_OK) return OG_ERR_IO;
    for (uint32_t k = 0; k < REC_BYTES; k++) rec[rec_offs[k]] = want[k];
    if (io->write(io->ctx, DOM_CP, REC_AT(rec0, n), rec, L5_REC) != OG_OK) return OG_ERR_IO;
    int st = -1;
    int rc = record_state(io, rec0, n, &st);
    if (REC_IDLE(n)) on = 0;
    return (rc == OG_OK && st == on) ? OG_OK : OG_ERR_IO;
}
/* The first of the stored records, of a mode that both systems use, tells them apart: no byte of either form of one is in the other everywhere. */
static int region_find(const struct og_io *io, uint32_t rec0) {
    for (g_region = OG_REGIONS - 1; g_region > 0 && !record_half(io, rec0, 0); g_region--) { }
    return record_half(io, rec0, 0) ? OG_OK : OG_ERR_FOREIGN;
}
int og_engine_region(const struct og_io *io) {
    uint32_t rec = 0;
    return record_find(io, &rec) == OG_OK && region_find(io, rec) == OG_OK ? g_region : -1;
}
void og_engine_want(int fast, int file) { g_fast = fast; g_file = file; }
int og_engine_fast(void) { return g_fast; }
int og_engine_file(void) { return g_file; }

/* ------------------------------------------------------------------ the memory manager */

static int raw_state(const struct og_io *io, int *state) {
    uint8_t b[20];
    const struct dmm_rec *d = &dmm_recs[0];
    if (cp(io, d->address, b, 20u) != OG_OK) return OG_ERR_IO;
    for (uint32_t k = 0; k < 20u; k++)
        if ((k < d->site_off || k >= d->site_off + 4u) && b[k] != d->file[k]) return OG_ERR_FOREIGN;
    if (memcmp(b + d->site_off, dmm_sites[0].stock, 4u) == 0) *state = 0;
    else if (memcmp(b + d->site_off, dmm_sites[0].changed, 4u) == 0) *state = 1;
    else return OG_ERR_FOREIGN;
    for (uint32_t p = 0; p < sizeof(dmm_parents) / sizeof(dmm_parents[0]); p++) {
        if (cp(io, dmm_parents[p].address, b, 20u) != OG_OK) return OG_ERR_IO;
        if (memcmp(b, dmm_parents[p].file, 20u) != 0) return OG_ERR_FOREIGN;
    }
    return OG_OK;
}

static int planes_read(const struct og_io *io, struct og_planes *pl, int watch) {
    uint8_t b4[4];
    memset(pl, 0, sizeof(*pl));
    if (cp(io, DMM_GLOBALS + DMM_G_WORKSPACE, b4, 4u) != OG_OK) return OG_ERR_IO;
    uint32_t ws = le32(b4);
    if (cp(io, DMM_GLOBALS + DMM_G_UNITS, b4, 4u) != OG_OK) return OG_ERR_IO;
    uint32_t units = le32(b4);
    if (bad_ptr(ws) || bad_ptr(units) || units != ws + DMM_WS_UNITS_AT) return OG_ERR_FOREIGN;
    const uint64_t end = (uint64_t)units + (uint64_t)DMM_N_OBJ * DMM_OBJ;
    if (end > (uint64_t)L5_CP_HI) return OG_ERR_FOREIGN;

    /* The table first, all of it, a page at a time: 28 or 29 copies in place of 1,760, a tenth of a second or two in place of 2.4 s. Three of these looks
     * were most of the time that open gate took to go on (25-Dec-2026). What says whether a block is in use is still read one by one, after it. */
    static uint8_t table[DMM_N_OBJ * DMM_OBJ];
    for (uint32_t at = units, n; at < (uint32_t)end; at += n) {
        n = 0x1000u - (at & 0xfffu);
        if (n > (uint32_t)end - at) n = (uint32_t)end - at;
        if (watch && io->in_movie(io->ctx)) return OG_ERR_IN_MOVIE;
        if (cp(io, at, table + (at - units), n) != OG_OK) return OG_ERR_IO;
    }
    for (uint32_t i = 0; i < DMM_N_OBJ; i += 8u) {
        uint32_t take = (DMM_N_OBJ - i < 8u) ? DMM_N_OBJ - i : 8u;
        if (watch && io->in_movie(io->ctx)) return OG_ERR_IN_MOVIE;        /* this takes seconds */
        const uint8_t *chunk = table + i * DMM_OBJ;
        for (uint32_t j = 0; j < take; j++) {
            const uint8_t *o = chunk + j * DMM_OBJ;
            uint32_t size = le32(o + 0x14u), parent = le32(o + 0x20u), key = le32(o + 0x24u);
            if (key != DMM_BUSY_KEY && key != PLANE_KEY) continue;
            int live = 1;                              /* a parent that cannot be followed counts as in use */
            if ((uint64_t)parent >= units && (uint64_t)parent < end && (parent - units) % DMM_OBJ == 0u) {
                uint8_t flag = 1u;
                if (cp(io, parent + 2u, &flag, 1u) != OG_OK) return OG_ERR_IO;
                live = flag & 1u;
            }
            if (key == DMM_BUSY_KEY) { if (live) pl->raw_live = 1; }
            else if (size == PLANE_STOCK_SIZE) { if (live) pl->live_stock++; else pl->idle_stock++; }
            else if (size == PLANE_BIG_SIZE)   { if (live) pl->live_big++;   else pl->idle_big++; }
            else if (live) pl->live_other++;
        }
    }
    return OG_OK;
}
int og_engine_planes(const struct og_io *io, struct og_planes *pl) { return planes_read(io, pl, 0); }

/* ------------------------------------------------------------------ one operation */

static int site_state(const struct og_io *io, const struct og_site *s, int *state) {
    uint8_t cur[OG_MAX_RUN];
    if (io->read(io->ctx, s->dom, s->addr, cur, s->len) != OG_OK) return OG_ERR_IO;
    if (memcmp(cur, OG_POOL + s->old_off, s->len) == 0) *state = 0;
    else if (memcmp(cur, OG_POOL + NEW_OFF(s), s->len) == 0) *state = 1;
    else return OG_ERR_FOREIGN;
    return OG_OK;
}
static int op_state(const struct og_io *io, uint32_t k, uint32_t rec, int *state) {
    if (k == OP_RAW) return raw_state(io, state);
    if (is_record(k)) return record_state(io, rec, REC_OF(k), state);
    return site_state(io, op_site(k), state);
}
static int op_half(const struct og_io *io, uint32_t k, uint32_t rec) {
    if (k == OP_RAW) return 0;                         /* four bytes of one line: all or nothing */
    if (is_record(k)) return record_half(io, rec, REC_OF(k));
    const struct og_site *s = op_site(k);
    uint8_t cur[OG_MAX_RUN];
    if (io->read(io->ctx, s->dom, s->addr, cur, s->len) != OG_OK) return 0;
    for (uint32_t i = 0; i < s->len; i++)
        if (cur[i] != OG_POOL[s->old_off + i] && cur[i] != OG_POOL[s->a_off + i] && cur[i] != OG_POOL[s->b_off + i]) return 0;
    return 1;
}
/* Is every place of this step in this state? 1 yes, 0 no, -1 not read. */
static int step_is(const struct og_io *io, int step, int want) {
    int all = 1;
    for (uint32_t i = 0; i < OG_SITE_COUNT; i++) {
        int st = -1, rc;
        if (OG_SITES[i].step != step) continue;
        rc = site_state(io, &OG_SITES[i], &st);
        if (rc == OG_OK ? st != want : rc == OG_ERR_FOREIGN) return 0;
        if (rc != OG_OK) all = -1;
    }
    return all;
}
/* Every write goes through here, and with it the rule of the hot pixel fix: the jump goes in only while all the code it goes to is
 * there, and that code is taken away only while the jump is not. Looked at right before, because the coprocessor may start again. */
static int op_write(const struct og_io *io, uint32_t k, uint32_t rec, int on) {
    if (is_record(k)) return record_write(io, rec, REC_OF(k), on);
    int rc, st = -1;
    if (on && op_step(k) == STEP_PIXELS && step_is(io, STEP_CAVE, 1) != 1) return OG_ERR_IO;
    if (!on && op_kept(k) && step_is(io, STEP_PIXELS, 0) != 1) return OG_ERR_IO;
    if (k == OP_RAW) {
        rc = io->write(io->ctx, DOM_CP, dmm_sites[0].address, on ? dmm_sites[0].changed : dmm_sites[0].stock, 4u);
    } else {
        const struct og_site *s = op_site(k);
        rc = io->write(io->ctx, s->dom, s->addr, OG_POOL + (on ? NEW_OFF(s) : s->old_off), s->len);
    }
    if (rc != OG_OK) return OG_ERR_IO;
    rc = op_state(io, k, rec, &st);
    /* The coprocessor may have started again in that very write: its code is gone and the jump just went in. Out it comes at once. */
    if (on && op_step(k) == STEP_PIXELS && !op_idle(k) && step_is(io, STEP_CAVE, 1) == 0) {
        for (int t = 0; t < RESTORE_TRIES && io->write(io->ctx, op_site(k)->dom, op_site(k)->addr, OG_POOL + op_site(k)->old_off, op_site(k)->len) != OG_OK; t++) { }
        return OG_ERR_IO;
    }
    if (op_idle(k)) on = 0;
    return (rc == OG_OK && st == on) ? OG_OK : OG_ERR_IO;
}
/* The bytes of a place are in some form of ours, or the factory's, one by one: `cur` is what there is. */
static int any_form(const struct og_site *s, const uint8_t *cur) {
    for (uint32_t i = 0; i < s->len; i++)
        if (cur[i] != OG_POOL[s->old_off + i] && cur[i] != OG_POOL[s->a_off + i] && cur[i] != OG_POOL[s->b_off + i]) return 0;
    return 1;
}
#define SET_LINE  64u                                  /* what a copy to or from the coprocessor takes, at an address that is a multiple of it */
/* Places of the sensor's side, which are most of them: more than a thousand in PAL, in some 220 lines. Those that this run would write one after the other
 * in the same line go in one copy, and are read back in one: it takes as long for one byte as for 64. The other bytes of the line go back as they are at
 * this moment, as in the write of a single place. `i`: the turn of the first, as in og_engine_run. All it takes are marked as touched, whatever happens. */
static int op_in_line(uint32_t k) { return k != OP_RAW && !is_record(k) && op_step(k) == STEP_SENSOR && op_site(k)->dom == DOM_CP; }
static int line_write(const struct og_io *io, uint32_t i, int on, uint32_t *n) {
    uint8_t b[SET_LINE], back[SET_LINE];
    const uint32_t first = i, start = op_site(on ? i : N_OPS - 1u - i)->addr & ~(SET_LINE - 1u);
    int rc = io->read(io->ctx, DOM_CP, start, b, SET_LINE) == OG_OK ? OG_OK : OG_ERR_IO;
    *n = 0;
    for (; i < N_OPS; i++) {
        const uint32_t k = on ? i : N_OPS - 1u - i;
        if (!op_in_line(k) || op_site(k)->addr < start || op_site(k)->addr + op_site(k)->len > start + SET_LINE) break;
        if (g_touched[k] != 2) continue;
        const struct og_site *s = op_site(k);
        g_touched[k] = 1;
        ++*n;
        if (rc == OG_OK && !any_form(s, b + (s->addr - start))) rc = OG_ERR_IO;
        memcpy(b + (s->addr - start), OG_POOL + (on ? NEW_OFF(s) : s->old_off), s->len);
    }
    if (rc != OG_OK) return rc;
    if (io->write(io->ctx, DOM_CP, start, b, SET_LINE) != OG_OK || io->read(io->ctx, DOM_CP, start, back, SET_LINE) != OG_OK) return OG_ERR_IO;
    for (uint32_t j = first; j < i; j++) {
        const uint32_t k = on ? j : N_OPS - 1u - j;
        const uint32_t at = op_site(k)->addr - start;
        if (g_touched[k] == 1 && memcmp(back + at, b + at, op_site(k)->len) != 0) return OG_ERR_IO;
    }
    return OG_OK;
}
static uint32_t op_addr(uint32_t k, uint32_t rec) {
    return (k == OP_RAW) ? dmm_sites[0].address : is_record(k) ? REC_AT(rec, REC_OF(k)) : op_site(k)->addr;
}

static int guards_hold(const struct og_io *io, struct og_check *c) {
    uint8_t cur[16];
    int rc = OG_OK;
    for (uint32_t i = 0; i < OG_GUARD_COUNT; i++) {
        const struct og_guard *g = &OG_GUARDS[i];
        int r = io->read(io->ctx, g->dom, g->addr, cur, g->len);
        int ok = (r == OG_OK && memcmp(cur, OG_POOL + g->off, g->len) == 0);
        if (c) {
            if (ok) c->guards_ok++;
            else if (c->guards_bad++ == 0) c->first_bad_guard = g->addr;
        }
        if (!ok && rc == OG_OK) rc = (r == OG_OK) ? OG_ERR_FOREIGN : OG_ERR_IO;
        if (!ok && !c) return rc;
    }
    return rc;
}
static void split_sites(void) {
    g_split = 0;
    while (g_split < OG_SITE_COUNT && OG_SITES[g_split].step <= STEP_SENSOR) g_split++;
}

/* ------------------------------------------------------------------ read everything */

int og_engine_check(const struct og_io *io, struct og_check *c) {
    memset(c, 0, sizeof(*c));
    c->raw_state = c->record_state = -1;
    split_sites();
    int rc = guards_hold(io, c);
    for (uint32_t i = 0; i < OG_SITE_COUNT; i++) {
        int st = -1, r = site_state(io, &OG_SITES[i], &st), n = OG_SITES[i].step;
        if (r == OG_ERR_FOREIGN && op_half(io, i < g_split ? i + 1u : i + 1u + REC_COUNT, 0)) { r = OG_OK; st = 1; }
        if (r == OG_OK) { if (st) c->applied[n]++; else c->stock[n]++; }
        else if (r == OG_ERR_FOREIGN) c->foreign[n]++;
        else c->unread[n]++;
        if (r != OG_OK && rc == OG_OK) rc = r;
    }
    c->raw_rc = raw_state(io, &c->raw_state);
    if (c->raw_rc == OG_OK) { if (c->raw_state) c->applied[STEP_RAW]++; else c->stock[STEP_RAW]++; }
    else c->foreign[STEP_RAW]++;
    c->record_rc = record_find(io, &c->record_addr);
    if (c->record_rc == OG_OK) c->record_rc = region_find(io, c->record_addr);
    if (c->record_rc == OG_OK) {
#if REC_COUNT > 1u                                      /* the first is told apart, as when there is only one; the others count with the sensor's places */
        for (uint32_t n = 1; n < REC_COUNT; n++) {
            int st = -1, r = record_state(io, c->record_addr, n, &st);
            if (r == OG_ERR_FOREIGN && record_half(io, c->record_addr, n)) { r = OG_OK; st = 1; }
            if (r == OG_OK) { if (st) c->applied[STEP_SENSOR]++; else c->stock[STEP_SENSOR]++; }
            else if (r == OG_ERR_FOREIGN) c->foreign[STEP_SENSOR]++;
            else c->unread[STEP_SENSOR]++;
            if (r != OG_OK && rc == OG_OK) rc = r;
        }
#endif
        c->record_rc = record_state(io, c->record_addr, 0, &c->record_state);
    }
    c->planes_rc = og_engine_planes(io, &c->planes);
    if (rc == OG_OK) rc = c->raw_rc;
    if (rc == OG_OK) rc = c->record_rc;
    if (rc == OG_OK) rc = c->planes_rc;
    return rc;
}

int og_engine_gone(const struct og_io *io) {
    uint32_t n = 0, ours = 0, unread = 0;
    int step = -1;
    for (uint32_t k = 0; k < OG_SITE_COUNT; k++) {     /* the first place of every step, and one in 24 of the others */
        const struct og_site *s = &OG_SITES[k];
        if (s->dom != DOM_CP || s->step == OG_STEP_KEPT || SITE_IDLE(s)) continue;
        int st = -1, first = (s->step != step), rc;
        step = s->step;
        if (!first && ++n % 24u) continue;
        rc = site_state(io, s, &st);
        if (rc == OG_OK && st == 0) return 1;
        if (rc == OG_OK) ours++;
        else if (rc != OG_ERR_FOREIGN) unread++;
        if (rc == OG_OK && s->step == STEP_PIXELS) {       /* and the code that it jumps to */
            int code = step_is(io, STEP_CAVE, 1);
            if (code == 0) return 1;
            if (code < 0) unread++;
        }
    }
    /* Bytes of neither kind say nothing while the others are ours. If none is ours, what was read is no answer. */
    return (unread || !ours) ? -1 : 0;
}

/* ------------------------------------------------------------------ apply and put back */

static int fail(struct og_report *r, int rc, uint32_t k, uint32_t rec) {
    r->fail_step = op_step(k);
    r->fail_addr = op_addr(k, rec);
    return rc;
}

int og_engine_run(const struct og_io *io, int on, struct og_report *r) {
    uint32_t rec = 0, k;
    int rc = OG_OK, begun = 0;
    memset(r, 0, sizeof(*r));
    r->fail_step = -1;
    memset(g_touched, 0, sizeof(g_touched));
    split_sites();

    /* pass 1: read everything; nothing is written unless all of it is as expected */
    if (io->in_movie(io->ctx)) return r->rc = OG_ERR_IN_MOVIE;
    if ((rc = guards_hold(io, 0)) != OG_OK) return r->rc = rc;
    if ((rc = record_find(io, &rec)) != OG_OK) return r->rc = fail(r, rc, op_record(), rec);
    if ((rc = region_find(io, rec)) != OG_OK) return r->rc = fail(r, rc, op_record(), rec);
    uint32_t todo = 0;
    for (k = 0; k < N_OPS; k++) {
        int st = -1;
        if (k % 16u == 0u && io->in_movie(io->ctx)) return r->rc = OG_ERR_IN_MOVIE;
        rc = op_state(io, k, rec, &st);
        if (rc == OG_ERR_FOREIGN && !on && op_half(io, k, rec)) { rc = OG_OK; st = 1; }
        if (rc != OG_OK) return r->rc = fail(r, rc, k, rec);
        if (st == on || (!on && op_kept(k)) || (on && op_idle(k))) continue;       /* a put back takes any form of ours, also of what is not to change now */
        g_touched[k] = 2;                              /* 2: to be written, 1: written by this run */
        todo++;
    }
    if (!todo && !on) g_fast = g_file = 0;
    if (!todo) return r->rc = OG_OK;
    struct og_planes pl;
    if ((rc = planes_read(io, &pl, 1)) != OG_OK) return r->rc = fail(r, rc, OP_RAW, rec);
    /* the camera is filming or ready to, whatever its mode value says (S&Q): in photo mode no plane is in use */
    if (pl.live_stock || pl.live_big || pl.live_other) return r->rc = OG_ERR_IN_MOVIE;
    if (g_touched[OP_RAW] && pl.raw_live) {
        if (on) return r->rc = fail(r, OG_ERR_DMM_BUSY, OP_RAW, rec);
        g_touched[OP_RAW] = 0;                         /* keep the larger buffer until it is free */
        r->raw_pending = 1;
        if (!--todo) return r->rc = OG_OK;
    }

    /* pass 2: write and read back, one operation at a time */
    for (uint32_t i = 0; i < N_OPS && rc == OG_OK; i++) {
        k = on ? i : N_OPS - 1u - i;
        if (g_touched[k] != 2) continue;
        /* A put back comes to this one last, seconds after the look above: it may be in use by now. Then it stays larger.
         * That look takes a while: the mode is asked during it, and after it. */
        int look = (k == OP_RAW && !on) ? planes_read(io, &pl, 1) : OG_OK;
        if (k == OP_RAW && !on && look != OG_ERR_IN_MOVIE && (look != OG_OK || pl.raw_live)) {
            g_touched[k] = 0;
            r->raw_pending = 1;
            continue;
        }
        int filming = look == OG_ERR_IN_MOVIE || io->in_movie(io->ctx);
        if (!filming && !begun) {                      /* the crash note: here, after every look, with the first write next */
            begun = 1;
            if (io->begin) {
                if (io->begin(io->ctx) != OG_OK) return r->rc = OG_ERR_NOTE;
                filming = io->in_movie(io->ctx);       /* it goes to the flash, which takes a moment */
            }
        }
        if (filming) {                                 /* no undo either: the camera is already using this memory */
            r->cause = OG_ERR_IN_MOVIE;
            return r->rc = r->written ? fail(r, OG_ERR_LEFT_HALF, k, rec) : OG_ERR_IN_MOVIE;
        }
        if (op_in_line(k)) {
            uint32_t n;
            if (line_write(io, i, on, &n) != OG_OK) { rc = fail(r, OG_ERR_IO, k, rec); break; }
            r->written += n;
            continue;
        }
        g_touched[k] = 1;                              /* from here on it counts as touched, whatever happens */
        if (op_write(io, k, rec, on) != OG_OK) { rc = fail(r, OG_ERR_IO, k, rec); break; }
        r->written++;
    }
    /* pass 3: read every operation once more */
    for (k = 0; k < N_OPS && rc == OG_OK; k++) {
        int st = -1;
        if ((k == OP_RAW && r->raw_pending) || (!on && op_kept(k)) || (on && op_idle(k))) continue;
        if (op_state(io, k, rec, &st) != OG_OK || st != on) rc = fail(r, OG_ERR_IO, k, rec);
    }
    if (rc == OG_OK && !on) g_fast = g_file = 0;
    if (rc == OG_OK) return r->rc = OG_OK;

    /* undo: every operation this run touched, newest first; one that fails does not stop the others */
    r->cause = rc;
    if (!on) {
        /* This would put the jump back. If the coprocessor started again in between, the code it goes to is gone with everything
         * else there: then nothing is put back, and the next attempt clears what the other memories still hold. */
        uint32_t jump = 0, n = 0;
        for (k = 0; k < N_OPS; k++)
            if (g_touched[k] == 1) { n++; jump |= op_step(k) == STEP_PIXELS; }
        if (jump && step_is(io, STEP_CAVE, 1) != 1) { r->lost = n; return r->rc = OG_ERR_ROLLBACK_FAILED; }
    }
    for (uint32_t i = 0; i < N_OPS; i++) {
        k = on ? N_OPS - 1u - i : i;
        if (g_touched[k] != 1) continue;
        int st = -1, back = OG_ERR_IO;
        if (op_state(io, k, rec, &st) == OG_OK && (st == !on || op_kept(k))) back = OG_OK;     /* the failed write never landed, or may stay */
        for (int t = 0; t < RESTORE_TRIES && back != OG_OK; t++) {
            if (io->in_movie(io->ctx)) return r->rc = OG_ERR_LEFT_HALF;
            back = op_write(io, k, rec, !on);
        }
        if (back == OG_OK) r->restored++;
        else r->lost++;
    }
    return r->rc = r->lost ? OG_ERR_ROLLBACK_FAILED : rc;
}


#define SET_LINES 4u
/* The places marked `from` that lie in the same lines as the first of them, or in the lines right after, in one go: each copy takes as long for one
 * byte as for 64, and there are 440 places in some 120 lines. The other bytes of those lines go back as they are at this moment. Returns the place
 * after the last one taken. */
static uint32_t lines_write(const struct og_io *io, uint32_t i, uint8_t from, uint8_t to, int fast, int *rc) {
    uint8_t b[SET_LINE * SET_LINES], back[SET_LINE * SET_LINES];
    const uint32_t start = OG_SITES[i].addr & ~(SET_LINE - 1u);
    uint32_t end = start, j;
    for (j = i; j < g_split; j++) {
        const struct og_site *s = &OG_SITES[j];
        if (g_touched[1u + j] != from) continue;
        const uint32_t upto = (s->addr + s->len + SET_LINE - 1u) & ~(SET_LINE - 1u);
        if (s->dom != DOM_CP || s->addr > end + SET_LINE - 1u || upto - start > sizeof(b)) break;
        if (upto > end) end = upto;
    }
    *rc = io->read(io->ctx, DOM_CP, start, b, end - start) == OG_OK ? OG_OK : OG_ERR_IO;
    for (uint32_t k = i; k < j; k++) {
        const struct og_site *s = &OG_SITES[k];
        if (g_touched[1u + k] != from) continue;
        g_touched[1u + k] = to;
        if (*rc == OG_OK && !any_form(s, b + (s->addr - start))) *rc = OG_ERR_FOREIGN;
        memcpy(b + (s->addr - start), OG_POOL + form_of(s, fast, 0), s->len);
    }
    if (*rc != OG_OK) return j;
    if (io->write(io->ctx, DOM_CP, start, b, end - start) != OG_OK || io->read(io->ctx, DOM_CP, start, back, end - start) != OG_OK) *rc = OG_ERR_IO;
    for (uint32_t k = i; k < j && *rc == OG_OK; k++) {   /* among them there may be places of another turn, in other lines */
        const struct og_site *s = &OG_SITES[k];
        if (s->dom == DOM_CP && s->addr >= start && s->addr + s->len <= end && g_touched[1u + k] == to && memcmp(back + (s->addr - start), b + (s->addr - start), s->len) != 0) *rc = OG_ERR_IO;
    }
    return j;
}
/* One place that is not among those: the encoder side, the focus frames, or the driver's limit. */
static int one_write(const struct og_io *io, const struct og_site *s, int fast, int file) {
    uint8_t back[OG_MAX_RUN];
    const uint8_t *want = OG_POOL + form_of(s, fast, file);
    if (io->write(io->ctx, s->dom, s->addr, want, s->len) != OG_OK || io->read(io->ctx, s->dom, s->addr, back, s->len) != OG_OK) return OG_ERR_IO;
    return memcmp(back, want, s->len) == 0 ? OG_OK : OG_ERR_IO;
}
/* Which of the two that change with open gate on an operation belongs to. 0: neither. */
enum { SET_FAST = 1, SET_FILE = 2 };
static int set_of(uint32_t k) {
    if (k == OP_RAW) return 0;
    if (is_record(k)) return REC_OF(k) >= REC_FAST && !REC_NONE(REC_OF(k)) ? SET_FAST : 0;
    const int g = op_site(k)->grp;
    return g == GRP_FILE ? SET_FILE : g == GRP_BASE || (g == GRP_FAST_NTSC && g_region != OG_NTSC) ? 0 : SET_FAST;
}
/* What is marked `from` goes to the form of these two, and is marked `to`. The sensor side first and, of the encoder side, the last one first on the way
 * to the factory's, as in the other versions. `look`: stop if the mode is left. */
static int sets_write(const struct og_io *io, uint32_t rec, uint8_t from, uint8_t to, int fast, int file, int look, struct og_report *r, uint32_t *done) {
    int rc = OG_OK;
    for (uint32_t i = 0; i < N_OPS && rc == OG_OK;) {
        const uint32_t k = i <= op_record() + REC_COUNT - 1u || file != OG_FILE_FACTORY ? i : N_OPS - 1u - (i - op_record() - REC_COUNT);
        if (g_touched[k] != from) { i++; continue; }
        if (look && io->in_movie(io->ctx)) return fail(r, OG_ERR_IN_MOVIE, k, rec);
        if (is_record(k)) {
            g_touched[k] = to;
            const int kept = g_fast;
            g_fast = fast;                             /* record_write() goes by it */
            rc = record_write(io, rec, REC_OF(k), fast > 0);
            g_fast = kept;
            i++;
        } else if (k <= g_split && op_site(k)->dom == DOM_CP) {
            i = 1u + lines_write(io, k - 1u, from, to, fast, &rc);
        } else {
            g_touched[k] = to;
            rc = one_write(io, op_site(k), fast, file);
            i++;
        }
        if (rc != OG_OK) (void)fail(r, rc, k, rec);
        else ++*done;
    }
    return rc;
}
int og_engine_sets(const struct og_io *io, int fast, int file, struct og_report *r) {
    const int was_fast = g_fast, was_file = g_file, which = (fast != g_fast ? SET_FAST : 0) | (file != g_file ? SET_FILE : 0);
    int rc = OG_OK, begun = 0;
    uint32_t rec = 0, k;
    memset(r, 0, sizeof(*r));
    r->fail_step = -1;
    memset(g_touched, 0, sizeof(g_touched));
    split_sites();
    if (!which) return r->rc = OG_OK;
    if (io->in_movie(io->ctx)) return r->rc = OG_ERR_IN_MOVIE;
    if (which & SET_FAST) {                            /* never on its own: without the rest, the sensor would send more than is asked for */
        if (og_engine_gone(io) != 0) return r->rc = OG_ERR_FOREIGN;
        if ((rc = record_find(io, &rec)) != OG_OK || (rc = region_find(io, rec)) != OG_OK) return r->rc = fail(r, rc, op_record(), rec);
    }
    /* read everything first: nothing is written unless every place holds bytes that are known */
    for (k = 0; k < N_OPS; k++) {
        if (!(set_of(k) & which)) continue;
        if (k % 16u == 0u && io->in_movie(io->ctx)) return r->rc = OG_ERR_IN_MOVIE;
        if (is_record(k)) {
            uint8_t b[L5_REC];
            if (!record_half(io, rec, REC_OF(k))) return r->rc = fail(r, OG_ERR_FOREIGN, k, rec);
            if (cp(io, REC_AT(rec, REC_OF(k)), b, L5_REC) != OG_OK) return r->rc = fail(r, OG_ERR_IO, k, rec);
            const uint8_t *want = fast > 0 ? REC_OURS(REC_OF(k)) : REC_STOCK(REC_OF(k));
            for (uint32_t n = 0; n < REC_BYTES; n++)
                if (b[rec_offs[n]] != want[n]) g_touched[k] = 2;
        } else {
            const struct og_site *s = op_site(k);
            uint8_t cur[OG_MAX_RUN];
            if (io->read(io->ctx, s->dom, s->addr, cur, s->len) != OG_OK) return r->rc = fail(r, OG_ERR_IO, k, rec);
            if (!any_form(s, cur)) return r->rc = fail(r, OG_ERR_FOREIGN, k, rec);
            if (memcmp(cur, OG_POOL + form_of(s, fast, file), s->len) != 0) g_touched[k] = 2;
        }
    }
    rc = sets_write(io, rec, 2, 1, fast, file, 1, r, &r->written);
    for (k = 0; k < N_OPS; k++)
        if (g_touched[k] == 1) begun |= set_of(k);
    if (rc == OG_OK) { g_fast = fast; g_file = file; return r->rc = OG_OK; }
    r->cause = rc;
    if (rc == OG_ERR_IN_MOVIE) {                       /* the mode was left: what is done stays, and the next change completes it */
        if (begun & SET_FAST) g_fast = -1;
        if (begun & SET_FILE) g_file = -1;
        return r->rc = begun ? OG_ERR_LEFT_HALF : OG_ERR_IN_MOVIE;
    }
    /* undo: to what there was, or to the factory's if that was a mixture. One that fails does not stop the others */
    struct og_report undo;
    uint32_t left = 0;
    for (int t = 0; t < RESTORE_TRIES; t++) {
        while (sets_write(io, rec, 1, 3, was_fast, was_file, 0, &undo, &r->restored) != OG_OK) { }      /* each turn marks at least one */
        left = 0;
        for (k = 0; k < N_OPS; k++) {
            if (g_touched[k] != 3) continue;
            if (is_record(k)) {
                const int kept = g_fast;
                int st = -1;
                g_fast = was_fast;
                const int same = record_state(io, rec, REC_OF(k), &st) == OG_OK && st == (was_fast > 0);
                g_fast = kept;
                if (same) continue;
            } else {
                const struct og_site *s = op_site(k);
                uint8_t cur[OG_MAX_RUN];
                if (io->read(io->ctx, s->dom, s->addr, cur, s->len) == OG_OK && memcmp(cur, OG_POOL + form_of(s, was_fast, was_file), s->len) == 0) continue;
            }
            g_touched[k] = 1;
            left |= (uint32_t)set_of(k);
            r->lost++;
        }
        if (!left) break;
        if (t + 1 < RESTORE_TRIES) r->lost = 0;
    }
    if (begun & SET_FAST) g_fast = left & SET_FAST ? -1 : was_fast > 0;
    if (begun & SET_FILE) g_file = left & SET_FILE ? -1 : was_file > 0 ? was_file : 0;
    return r->rc = left ? OG_ERR_ROLLBACK_FAILED : rc;
}
