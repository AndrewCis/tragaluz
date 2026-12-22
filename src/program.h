/* SPDX-License-Identifier: GPL-3.0-or-later
 * program.h - the program that a helper carries, as it is or compressed. Included after helper.h and the payload. */
#ifndef OG_PROGRAM_H
#define OG_PROGRAM_H
#include "unpack.h"
static uint8_t g_program[OG_DAEMON_LEN];
#define OG_DAEMON g_program
/* 1: the program is in memory, whole, and it is the one that was built. To be asked before anything else is done with it. */
static int program_ready(void) {
    uint8_t got[32];
    if (!unpack(OG_DAEMON_PACKED, OG_DAEMON_PACKED_LEN, g_program, OG_DAEMON_LEN)) return 0;
    sha256(g_program, OG_DAEMON_LEN, got);
    return same(got, OG_DAEMON_SHA256, 32);
}
#endif
