/* SPDX-License-Identifier: GPL-3.0-or-later
 * The chip jumps here from its start over the cable, without virtual memory. Everything runs in the internal RAM: switching off erases it.
 *
 * If a noise covers the notice of one record, the chip does not know and jumps all the same, with the program incomplete. So the first thing, before touching
 * anything, is to check the whole program; if it is not all here, control goes back to the chip, which tells it with its own light: one long flash and five short. */
    .arch armv8-a
    .section .text.inicio, "ax"
    .global _start
_start:
    b       1f
    .balign 8
    .global g_plan
g_plan:                                 /* what tape.py fills in before the program is sent: see rescue.c, struct plan */
    .ascii  "OGRESCAT"
    .space  PLAN_BYTES - 8
    .balign 8
    .quad   __fin                       /* where it ends: tape.py puts the 4 KB that are written back right there */
1:  adr     x0, g_plan
    ldp     w1, w2, [x0, #8]            /* how many bytes follow these two numbers, and their CRC-32 */
    add     x0, x0, #16
    cmp     w1, #0xc000
    b.hi    9f
    mov     w3, #-1
    movz    w6, #0x8320
    movk    w6, #0xedb8, lsl #16
2:  cbz     w1, 4f
    ldrb    w4, [x0], #1
    eor     w3, w3, w4
    mov     w5, #8
3:  lsr     w7, w3, #1
    tst     w3, #1
    eor     w8, w7, w6
    csel    w3, w8, w7, ne
    subs    w5, w5, #1
    b.ne    3b
    sub     w1, w1, #1
    b       2b
4:  mvn     w3, w3
    cmp     w3, w2
    b.eq    5f
9:  ret
5:  msr     daifset, #0xf               /* complete: from here on nobody interrupts */
    ldr     x0, =__pila
    mov     sp, x0
    ldr     x0, =__cero
    ldr     x1, =__cero_fin
6:  cmp     x0, x1
    b.hs    7f
    str     xzr, [x0], #8
    b       6b
7:  bl      rescue
8:  b       8b
    .ltorg
