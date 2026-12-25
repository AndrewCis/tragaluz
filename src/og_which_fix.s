@ SPDX-License-Identifier: GPL-3.0-or-later
@ The hot pixel fix is two pieces of code that differ in the modes they look at and in where they count the rows from: the one of 24, 30 and 60p
@ at 4224 x 2816, and the one of 4K at 100 and 120 (tools/cave_pixels.py). There is one word that goes to them. In the single program that has both
@ sizes it comes here first, and this picks by the mode, as the two do themselves: 0x7e0 and 0x7e2 to one, any other to the other, which leaves alone
@ the modes that are not its own. With the factory's rows, as in 4K at 120p, the first does nothing either.
@ Only ip and the flags change, and both pieces set them before they use them. tools/cave_which.py assembles it.
    .syntax unified
    .thumb
    .text
    .global which_fix
which_fix:
    ldr.w   ip, [r6]                    @ the mode being set up
    bic     ip, ip, #2
    cmp.w   ip, #0x7e0
    bne     1f
    .global _p_at_100
_p_at_100:
    nop.w                               @ b.w 0xc0fe00
1:
    .global _p_at_4224
_p_at_4224:
    nop.w                               @ b.w 0xc0ff40
    .balign 4
