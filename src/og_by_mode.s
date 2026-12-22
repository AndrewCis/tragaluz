@ SPDX-License-Identifier: GPL-3.0-or-later
@ The coprocessor asks for the size of a 4K picture, and for how it fills the rear screen, while it changes from one mode of the sensor to
@ another. A program that puts those two back afterwards comes too late (22-Dec-2026, 4K at 120p). So these answer by the mode:
@ open gate's answer in the modes that open gate changes, and the factory's in every other.
@
@ The idea, the two places and the free room are OpenGate Studio's (hfr_fallback_zv_202, GPL v3) and Maximapple's (pull request 62 of
@ ArcaneLantern's ZV-E1 kit, GPL v3), who ran it on a ZV-E1 without open gate. This is written anew for 4224 x 2816, and the answers of the
@ factory are read from its own tables, as its own code does. Only r0 and the flags change, as in the code it stands for.
@ tools/cave_modo.py assembles it.
    .syntax unified
    .thumb
    .text

    .global by_mode_size
by_mode_size:                           @ in place of four instructions at 0x4c7b20; [r6]: the mode being set up
    ldr     r0, [r6]
    ubfx    r0, r0, #0, #13             @ 0x2000: the same mode, with active stabilisation
    cmp.w   r0, #0x8c0                  @ 23.98p
    beq     1f
    cmp.w   r0, #0x820                  @ 29.97p, 59.94p, S&Q at 30 and 60
    beq     1f
    movw    r0, #0x64c4                 @ the factory's: the second entry of the table of sizes
    movt    r0, #0x0199
    ldr.w   r0, [r0, #0x98]
    .global _p_factory_size
_p_factory_size:
    nop.w                               @ b.w 0x4c7b9c
1:  movw    r0, #4224
    movt    r0, #2816
    .global _p_open_gate_size
_p_open_gate_size:
    nop.w                               @ b.w 0x4c7b9c

    .balign 4
    .global by_mode_fit
by_mode_fit:                            @ in place of three instructions at 0x1f5c60, a 16:9 picture; r2: the panel. It returns
    cmp     r2, #1                      @ the rear screen
    bne     2f
    movw    r0, #0x2728                 @ the sensor's mode
    movt    r0, #0x017f
    ldrh    r0, [r0]
    ubfx    r0, r0, #0, #13
    cmp.w   r0, #0x8c0
    beq     3f
    cmp.w   r0, #0x820
    beq     3f
2:  movw    r0, #0x5c84                 @ the factory's table
    movt    r0, #0x001f
    ldr.w   r0, [r0, r2, lsl #2]
    bx      lr
3:  movs    r0, #0                      @ the whole panel
    bx      lr
    .balign 4
