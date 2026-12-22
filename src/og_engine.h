/* SPDX-License-Identifier: GPL-3.0-or-later
 * og_engine.h - applies the 4224 x 2816 state to the camera's memory, or puts it back.
 *
 * The engine makes no system call: it reads and writes through `struct og_io`. The daemon gives it the
 * camera's memory, the PC tests give it a simulated memory with faults.
 *
 * Order of an apply, as the camera accepted it in the owner's sessions (ArcaneLantern's apply4224):
 *     raw write buffer (L13), output planes (N16), sensor side and stored record (H5),
 *     output size (K16), encoder side and MP4 headers (K19 or R19), rear screen (S16).
 *     hot pixel fix (ddxbase): its code, and last the one word that makes the coprocessor go through it.
 * The single program (c300) has no output size and only part of the rear screen: og_by_mode.s answers for them, and its code and its two
 * words go with those of the hot pixel fix.
 * A put back runs the same list from the end (putback4224). The code then stays where it is: nothing
 * reaches it once those words are factory again, and a coprocessor that still remembered the old word would otherwise land on
 * zeros. It goes when the coprocessor starts again.
 */
#ifndef OG_ENGINE_H
#define OG_ENGINE_H
#include <stdint.h>

enum {
    OG_OK                  = 0,
    OG_ERR_IN_MOVIE        = -2,
    OG_ERR_DLSYM           = -3,
    OG_ERR_MAPS            = -4,
    OG_ERR_DMM_ALLOC       = -5,
    OG_ERR_OPEN            = -6,
    OG_ERR_MMAP            = -7,
    OG_ERR_FOREIGN         = -8,   /* memory holds neither the factory bytes nor ours: nothing is written */
    OG_ERR_IO              = -9,
    OG_ERR_ROLLBACK_FAILED = -10,  /* something could not be put back: battery out for 10 seconds */
    OG_ERR_NO_IM           = -13,
    OG_ERR_DMM_BUSY        = -14,  /* the raw write buffer is in use right now */
    OG_ERR_NOTE            = -16,  /* begin() said no: nothing is written */
    OG_ERR_LEFT_HALF       = -15,  /* the camera left photo mode during the change: stopped there, to be put back in photo mode */
};

struct og_io {
    void *ctx;
    int (*read)(void *ctx, uint8_t dom, uint32_t addr, uint8_t *out, uint32_t len);          /* OG_OK or an error */
    int (*write)(void *ctx, uint8_t dom, uint32_t addr, const uint8_t *data, uint32_t len);  /* the engine reads back */
    int (*in_movie)(void *ctx);                                                              /* 1: any other mode than the one the change began in, or not known */
    int (*begin)(void *ctx);                                                                 /* or NULL: once, right before the first write. Not OG_OK: no write */
};

/* The memory manager's output planes (key 0x3f1), counted by size. "live" planes belong to a division in force. */
struct og_planes { uint32_t live_stock, live_big, live_other, idle_stock, idle_big; int raw_live; };

struct og_report {
    int      rc;
    int      cause;          /* after a failed put back: what started it */
    int      fail_step;      /* STEP_*, -1 if none */
    uint32_t fail_addr;
    uint32_t written;        /* operations written in this run */
    uint32_t restored;       /* operations put back after a failure */
    uint32_t lost;           /* operations that could not be put back */
    int      raw_pending;    /* put back, but the raw buffer was in use and keeps its larger size for now */
};

#define OG_STEPS     8
#define OG_STEP_KEPT 6       /* a put back leaves this step in place: the code of the hot pixel fix */

struct og_check {
    uint32_t guards_ok, guards_bad, first_bad_guard;
    uint32_t stock[OG_STEPS], applied[OG_STEPS], foreign[OG_STEPS], unread[OG_STEPS];    /* sites per STEP_* (0: the raw write buffer) */
    int      raw_rc, raw_state, record_rc, record_state;     /* state: 0 factory, 1 ours, -1 unknown */
    uint32_t record_addr;
    int      planes_rc;
    struct og_planes planes;
};

/* Reads everything, writes nothing. Returns OG_OK if every guard and every site is as expected (either state). */
int og_engine_check(const struct og_io *io, struct og_check *c);

/* on = 1: apply; on = 0: put back. Nothing is written unless every guard and site holds expected bytes, and only
 * outside movie mode and with no output plane in use; the mode is looked at again before every single write, those of
 * an undo included. A put back also takes a place that one of our own writes left half done. After a failure every operation this run touched, the failed one included, is put back and read back.
 * If the mode changes instead, nothing more is written: OG_ERR_LEFT_HALF, and a later put back in photo mode clears it. */
int og_engine_run(const struct og_io *io, int on, struct og_report *r);

/* 1: a part of open gate in the coprocessor's memory is factory again. 0: it is all there. -1: not known. Reads a few places of every step. */
int og_engine_gone(const struct og_io *io);

/* What every rate shares and is changed as data: the encoder and MP4 side, and the focus frames of the rear screen. The sensor side is not in
 * it: each of its places belongs to one mode of the sensor. Nor are the size of the 4K picture and the screen's fit: the coprocessor asks for
 * them while it changes mode, too early for this, and code of ours answers by the mode there (og_by_mode.s). With open gate on, the encoder
 * side is wrong for a sensor in a mode of its own (4K at 119.88p, HD). on = 0 sets it aside, at the factory's bytes; on = 1 puts it there again. Unlike
 * og_engine_run it is meant for movie mode, before anything is recorded: io->in_movie has to answer 1 if the mode it began in is left.
 * After a failure every place that this run touched goes back to what it was. */
int og_engine_aside(const struct og_io *io, int on, struct og_report *r);
int og_engine_is_aside(void);        /* 1: they are at factory while the rest of open gate is on */

/* Counts the memory manager's planes. Reads only. */
int og_engine_planes(const struct og_io *io, struct og_planes *p);

#endif
