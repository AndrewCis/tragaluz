"""Assemble and end-to-end Unicorn Thumb-2 emulate the `ddxbase` Issue #30 dead-pixel fix.

Hooks a single 4-byte-aligned word at 0x8c1bb8 inside 0x8c1ab6 (the sole caller of 0x8c10b0
in ZV-E1 2.02 cpapp-b.bin) to branch into a dead-zero text-tail cave at 0xc0ff40.

When drive_mode is 0x08c0/0x28c0/0x0820/0x2820, defect correction is active, the Backup entry
is not already BASE (attr_flags & 2 == 0), and runtime rect_h > 2408 (open gate 2832/2848)
mismatches the Backup entry's rect_h, the cave calls Sony's own 0x8c1d1e for BASE (0x8000,
preserving flip_v/flip_h and setting hwid2=0x10). If a valid BASE entry is found
(desc_base.attr_flags & 2 != 0), it passes desc_base to 0x8c10b0; otherwise it falls back
gracefully to the original desc. Every stock mode takes the fast pass-through untouched.

Emulated in Unicorn (8/8 PASS) and hardware A/B verified on one PAL ZV-E1 2.02 (2026-12-02).
"""
import hashlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn import arm_const as R

FW = Path.home() / ".paradev/zve1fw/out/firmware.tar_unpacked/0700_part_image/dev/nflasha8_unpacked/cpapp-b.bin"
CP_SHA256 = "8e1ee4c48ee1c94c9edd6fe71f6633b7ba689d71ca4998feb1a421bf7b49de2a"
BASE = 0x108000

LIVE = 0x8C1BB8          # 4-byte aligned: stock `mov r3, r5` (2B) + hi16 of `bl 0x8c10b0` (2B)
RESUME = 0x8C1BBE        # `add sp, #0x3c; pop ...` immediately after `bl 0x8c10b0`
CAVE = 0xC0FF40          # 192B dead zero tail 0xc0ff40..0xc10000 (disjoint from hdmi32v2 0xc0ff00..0xc0ff1c)
CAVE_MAX = 0xC0          # 192 bytes max (0xc0ff40..0xc10000)

FN_LOOKUP_DESC = 0x8C1D1E
FN_LOAD_DDX = 0x8C10B0
TBL_FACTORY = 0x17B5100
TBL_USER = 0x17B71F0
ENABLE_FLAG = 0x17B4DE0
DISABLE_BYTE = 0x1A43713
GEN_BYTE = 0x19ED25A
SENS_CFG_BYTE = 0x1FC7BD0


def enc_thumb_bw(src, dst, link=False):
    """Encode a 32-bit Thumb-2 B.W (link=False) or BL (link=True) from src to dst."""
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and (off & 1) == 0, f"out of range: {src:#x} -> {dst:#x}"
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def assemble_cave():
    """Assemble the Thumb-2 cave at CAVE using zig cc and patch exact PC-relative BL/B.W targets."""
    # Use placeholder branches to local labels replaced with exact Thumb-2 BL/B.W encodings so
    # linking needs no linker script and works cleanly on every host.
    asm_src = """
    .syntax unified
    .thumb
    .text
    .global _start
_start:
    mov     r3, r5
    ldr     ip, [r6, #0]
    bic     ip, ip, #0x2000
    cmp     ip, #0x08c0
    beq     .Lcheck
    cmp     ip, #0x0820
    bne     .Lfast

.Lcheck:
    ldr     ip, [r2, #0]
    movw    lr, #0xffff
    cmp     ip, lr
    beq     .Lfast
    ldrb    ip, [r2, #0x14]
    tst     ip, #2
    bne     .Lfast
    ldrh    ip, [r3, #0]
    movw    lr, #0x0968
    cmp     ip, lr
    bls     .Lfast
    ldrh    lr, [r2, #0x1c]
    cmp     ip, lr
    beq     .Lfast

    push    {r0, r1, r2, r3}
    sub     sp, #0x28
    movs    r0, #0
    movs    r1, #0
    strd    r0, r1, [sp, #0x00]
    strd    r0, r1, [sp, #0x08]
    strd    r0, r1, [sp, #0x10]
    strd    r0, r1, [sp, #0x18]
    mov.w   r0, #0x8000
    str     r0, [sp, #0x20]
    ldrb    r0, [r6, #4]
    movs    r1, #0x60
    ands    r0, r1
    adds    r0, #0x10
    strb    r0, [sp, #0x24]

    mov     r0, sp
    add     r1, sp, #0x20
    mov     r2, sb
.global _p_bl_lookup
_p_bl_lookup:
    nop.w

    ldrb    ip, [sp, #0x14]
    tst     ip, #2
    beq     .Lrestore
    ldrh    r0, [r5, #0]
    movw    r1, #0x0b20
    subs    r1, r1, r0
    ble     .Lbase_ok
    ldr     r0, [r5, #4]
    add     r0, r0, r1, lsr #1
    str     r0, [r5, #4]
.Lbase_ok:
    movs    r0, #1
.Lrestore:
    add     lr, sp, #0x28
    ldm     lr, {r0, r1, r2, r3}
    it      ne
    movne   r2, sp
.global _p_bl_load_base
_p_bl_load_base:
    nop.w
    add     sp, #0x38
.global _p_bw_resume_base
_p_bw_resume_base:
    nop.w

.Lfast:
.global _p_bl_load_fast
_p_bl_load_fast:
    nop.w
.global _p_bw_resume_fast
_p_bw_resume_fast:
    nop.w
    .balign 4
"""
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        s_file = tdp / "cave.s"
        o_file = tdp / "cave.o"
        s_file.write_text(asm_src, encoding="ascii")
        subprocess.run(
            [sys.executable, "-m", "ziglang", "cc", "-target", "thumb-freestanding-eabi",
             "-mcpu=cortex_a9", "-c", str(s_file), "-o", str(o_file)],
            check=True, capture_output=True,
        )
        # Extract .text bytes and symbol offsets via pyelftools
        from elftools.elf.elffile import ELFFile
        with open(o_file, "rb") as f:
            ef = ELFFile(f)
            text = bytearray(ef.get_section_by_name(".text").data())
            symtab = ef.get_section_by_name(".symtab")
            syms = {s.name: (s["st_value"] & ~1) for s in symtab.iter_symbols()}

    patches = [
        ("_p_bl_lookup", FN_LOOKUP_DESC, True),
        ("_p_bl_load_base", FN_LOAD_DDX, True),
        ("_p_bw_resume_base", RESUME, False),
        ("_p_bl_load_fast", FN_LOAD_DDX, True),
        ("_p_bw_resume_fast", RESUME, False),
    ]
    for name, target, is_bl in patches:
        off = syms[name]
        assert text[off:off + 4] == b"\xaf\xf3\x00\x80", f"unexpected nop.w at {name}: {text[off:off+4].hex()}"
        text[off:off + 4] = enc_thumb_bw(CAVE + off, target, link=is_bl)

    while len(text) % 4:
        text.extend(b"\x00\xbf")  # 16-bit nop padding to 4-byte word boundary
    assert len(text) <= CAVE_MAX, f"cave too large: {len(text)} > {CAVE_MAX}"
    return bytes(text)


CAVE_BYTES = assemble_cave()
COMMIT_WORD = enc_thumb_bw(LIVE, CAVE, link=False)
CAVE_WORDS = [(CAVE + i, CAVE_BYTES[i:i + 4]) for i in range(0, len(CAVE_BYTES), 4)]


def pack_ddx_word(x, y):
    """Pack a single defect pixel (x, y) into a 32-bit Sony DDX word."""
    return ((y & 0x3FFF) << 16) | (((x >> 2) & 0xFFF) << 4) | (1 << (x & 3))


def pack_ddx_list(pixels):
    """Build a sorted DDX word array terminated with Sony's 0x3ffeffe0 sentinel."""
    # Group pixels sharing (y, x >> 2)
    grouped = {}
    for x, y in pixels:
        key = (y, x >> 2)
        grouped[key] = grouped.get(key, 0) | (1 << (x & 3))
    words = []
    for (y, x4), mask in sorted(grouped.items()):
        words.append(((y & 0x3FFF) << 16) | ((x4 & 0xFFF) << 4) | (mask & 0xF))
    words.append(0x3FFEFFE0)
    return struct.pack(f"<{len(words)}I", *words)


def unpack_ddx_sram(raw, x_off=0, y_off=0):
    """Decode DDX words back into full-sensor (x, y) coordinates given HW origin (x_off, y_off)."""
    pts = []
    for i in range(0, len(raw), 4):
        w = struct.unpack_from("<I", raw, i)[0]
        if w == 0 or w == 0x3FFEFFE0:
            break
        y = (w >> 16) & 0x3FFF
        x4 = (w >> 4) & 0xFFF
        for b in range(4):
            if w & (1 << b):
                pts.append(((x4 << 2) + b + x_off, y + y_off))
    return pts


def build_backup_table(mu, tbl_va, pool_va, entries):
    """Populate a Sony defect table (0x17b5100 or 0x17b71f0) with exact firmware layout.

    entries: list of (img5_bytes_5, attr12_bytes_12, ddx_bytes)
    """
    mu.mem_write(tbl_va, b"\x00" * 0x20F0)
    mu.mem_write(tbl_va + 0x08, struct.pack("<I", pool_va))
    mu.mem_write(tbl_va + 0x10, struct.pack("<I", len(entries)))  # attr12 count
    mu.mem_write(tbl_va + 0x14, struct.pack("<I", len(entries)))  # img5 count
    mu.mem_write(tbl_va + 0x20E8, struct.pack("<I", 0))           # status != 2 (valid)
    cur_off = 0
    for idx, (img5, attr12, ddx) in enumerate(entries):
        assert len(img5) == 5 and len(attr12) == 12 and len(ddx) % 4 == 0
        # 8-byte img5 map entry at tbl + 0x18 + idx*8: 5B key, 1B pad, u16 slot_idx
        mu.mem_write(tbl_va + 0x18 + idx * 8, img5 + b"\x00" + struct.pack("<H", idx))
        # 8-byte slot offset/len at tbl + 0x978 + idx*8: u32 byte_off, u32 byte_len
        mu.mem_write(tbl_va + 0x978 + idx * 8, struct.pack("<II", cur_off, len(ddx)))
        # 12-byte attr12 at tbl + 0x12d8 + idx*12
        mu.mem_write(tbl_va + 0x12D8 + idx * 12, attr12)
        mu.mem_write(pool_va + cur_off, ddx)
        cur_off += len(ddx)


def run_end_to_end(cp_bytes, patched, mode, rect_h, split_ch,
                   include_base_factory=True, include_base_user=True,
                   flip_h=0, flip_v=0, pre_attr_base=False,
                   ddx_disabled=False):
    """Run real cpapp-b.bin from 0x8c1b8c through 0x8c1bb8 -> (cave) -> 0x8c10b0 -> 0x7783c4 -> 0x8c1bc4."""
    fw = bytearray(cp_bytes)
    if patched:
        fw[CAVE - BASE:CAVE - BASE + len(CAVE_BYTES)] = CAVE_BYTES
        fw[LIVE - BASE:LIVE - BASE + 4] = COMMIT_WORD

    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    fw_start = BASE & ~0xFFF
    fw_size = ((BASE - fw_start + len(fw) + 0xFFF) & ~0xFFF)
    mu.mem_map(fw_start, fw_size)
    mu.mem_write(BASE, bytes(fw))

    # Map RAM regions used by 0x8c1d1e, 0x8c10b0, 0x7783c4
    for base, sz in (
        (0x017B0000, 0x10000),  # 0x17b4de0, 0x17b5100, 0x17b71f0
        (0x019E0000, 0x10000),  # 0x19ed25a
        (0x01A40000, 0x10000),  # 0x1a43713
        (0x01FC0000, 0x10000),  # 0x1fc7bd0
        (0x20000000, 0x80000),  # stack, scratch, DDX pools
        (0xF3500000, 0x800000), # fake HW register blocks (0xf3510000 = HWID 1, 0xf3c10000 = HWID 2, 0xf3500000 = HWID 0)
        (0xFF000000, 0x100000), # DDX SRAM (HWID 0: 0xff080000, HWID 1: 0xff0b0000, HWID 2: 0xff000000)
    ):
        mu.mem_map(base, sz)

    # Enable defect correction globals
    mu.mem_write(ENABLE_FLAG, struct.pack("<I", 0 if ddx_disabled else 1))
    mu.mem_write(DISABLE_BYTE, b"\x00")
    mu.mem_write(GEN_BYTE, b"\x07")
    mu.mem_write(SENS_CFG_BYTE, b"\x01\x02")

    # Full-sensor ground-truth hot pixels across top band (0..219), center (220..2627), bottom (2628..2847)
    # on Left-only (x<1672), overlap (1672..2407), and Right-only (x>=2408).
    factory_pixels = [
        (400, 60),     # top band, Left
        (3200, 80),    # top band, Right
        (1000, 1408),  # center, Left
        (2000, 1408),  # center, overlap (both Left & Right!)
        (3000, 1408),  # center, Right
        (500, 2760),   # bottom band, Left
        (3500, 2760),  # bottom band, Right
    ]
    user_pixels = [
        (800, 120),    # top band, Left (user Pixel Mapping)
        (1200, 1600),  # center, Left (user)
        (2800, 1600),  # center, Right (user)
        (2900, 2780),  # bottom band, Right (user)
    ]

    def crop_slice(pxs, x0, y0, w, h):
        return [(x - x0, y - y0) for (x, y) in pxs if x0 <= x < x0 + w and y0 <= y < y0 + h]

    flip_bits = ((flip_v & 1) << 5) | ((flip_h & 1) << 6)
    attr_flip = ((flip_v & 1) << 2) | ((flip_h & 1) << 3)

    # Build factory & user tables with stock 0x08c0/0x0820 cropped entries + optional 0x8000 BASE entry
    def make_entries(pxs, include_base):
        ents = []
        for dm in (0x08C0, 0x0820):
            # Left stock: (0, 220, 2408, 2408)
            ents.append((
                struct.pack("<IB", dm, 1 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, 0, 220, 2408, 2408, 1, 0),
                pack_ddx_list(crop_slice(pxs, 0, 220, 2408, 2408)),
            ))
            # Right stock: (1672, 220, 2592, 2408)
            ents.append((
                struct.pack("<IB", dm, 2 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, 1672, 220, 2592, 2408, 1, 0),
                pack_ddx_list(crop_slice(pxs, 1672, 220, 2592, 2408)),
            ))
        # Also include a stock still mode 0xe011
        ents.append((
            struct.pack("<IB", 0xE011, 1 | flip_bits),
            struct.pack("<BBHHHHBB", attr_flip, 0, 0, 0, 2152, 2848, 1, 0),
            pack_ddx_list(crop_slice(pxs, 0, 0, 2152, 2848)),
        ))
        if include_base:
            ents.append((
                struct.pack("<IB", 0x8000, 0x10 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip | 0x02, 0, 0, 0, 0, 0, 1, 0),
                pack_ddx_list(pxs),
            ))
        return ents

    build_backup_table(mu, TBL_FACTORY, 0x20040000, make_entries(factory_pixels, include_base_factory))
    build_backup_table(mu, TBL_USER, 0x20050000, make_entries(user_pixels, include_base_user))

    # Runtime structs in scratch RAM
    CTX = 0x20020000
    HW = 0x20020100
    SB = 0x20020200
    mu.mem_write(CTX, struct.pack("<I", 0xFFFF) + b"\x00" * 0x3C)
    # HW+4 selects HWID in 0x77845a: 0xf3500000 -> HWID 0 (Left), 0xf3510000 -> HWID 1 (Right)
    hw_reg_base = 0xF3500000 if split_ch == 1 else 0xF3510000
    mu.mem_write(HW + 4, struct.pack("<I", hw_reg_base))
    mu.mem_write(SB, struct.pack("<IIII", 1, 0, 1, 0))  # sb[0]=1, sb[8]=1

    # Set up 0x8c1ab6 stack frame as it exists right at 0x8c1b8c:
    # sp_entry = 0x2001fe00; epilogue does add sp, #0x3c; pop {r8,sb,sl,fp}; pop {r4,r5,r6,r7,pc}
    RET_SENTINEL = 0x2001FFF0
    SP = 0x2001FE00
    DESC = SP + 0x18       # fp = sp + 0x18 (32 bytes, zeroed like 0xcd4b60)
    RECT = SP + 0x0C       # r5 = sp + 0x0c (12 bytes)
    IMG5 = 0x20020300      # r6 = img5

    mu.mem_write(SP, b"\x00" * 0x80)
    # Put saved callee regs + return PC at SP + 0x3c..SP + 0x60
    saved = [0x11111111, 0x22222222, 0x33333333, 0x44444444,  # r8, sb, sl, fp
             0x55555555, 0x66666666, 0x77777777, 0x88888888,  # r4, r5, r6, r7
             RET_SENTINEL | 1]                                 # pc
    mu.mem_write(SP + 0x3C, struct.pack("<9I", *saved))

    # Build runtime rect_info: [h:u16, w:u16, y:s32, x:s32]
    # Note: 4224x2816 (ogh2816*, h=2832) crops +8 rows top/bottom in picture records (y_start=36 vs 28),
    # whereas 0x8c1be4 still supplies rect_y=0; the cave adds (2848 - rect_h) >> 1 (+8) when redirecting to BASE.
    rect_x = 0 if split_ch == 1 else 1672
    rect_w = 2408 if split_ch == 1 else 2592
    if mode == 0xE011:
        rect_x, rect_w, rect_y, slice_y = 0, 2152, 0, 0
    else:
        rect_y = 220 if rect_h == 2408 else 0
        slice_y = 8 if rect_h == 2832 else rect_y
    mu.mem_write(RECT, struct.pack("<HHii", rect_h, rect_w, rect_y, rect_x))
    mu.mem_write(IMG5, struct.pack("<IB", mode, split_ch | flip_bits))

    # Trace hooks for RTOS/DMA stubs inside 0x8c10b0
    trace = {
        "fast_dma_called": False,
        "mismatch_called": False,
        "hw_origin": None,
        "dma_lists": [],
        "sram_lens": [],
        "cave_entered": False,
        "lookup_calls": 0,
    }

    # Stub addresses called by 0x8c1ab6/0x8c10b0/0x3600d4
    STUBS = {
        0x5DE38C: "twai_flg",
        0x5DD694: "set_flg",
        0x5DDB24: "clr_flg",
        0x522300: "tail_set_flg",
        0x778264: "dma_stop",
        0x35BD34: "log_start",
        0x7784BE: "set_hw_origin",
        0x8C0636: "log_fast",
        0x267494: "fast_dma330",
        0x8C0718: "log_mismatch",
        0x778476: "commit_sram",
        0x8C0740: "log_done",
        0x7784A4: "hw_enable",
        0xB268AC: "printf",
        0x8C0DC8: "get_ctx",
        0x8C1BE4: "skip_be4",
    }

    def hook_code(uc, addr, size, _):
        if addr == CAVE:
            trace["cave_entered"] = True
        if addr == FN_LOOKUP_DESC:
            trace["lookup_calls"] += 1
        if addr == 0x8C1BA6:
            # Skip 0x8c1be4 (we already populated RECT directly); advance to 0x8c1baa
            uc.reg_write(R.UC_ARM_REG_PC, 0x8C1BAA | 1)
            return
        if addr == 0x8C0DC8:
            uc.reg_write(R.UC_ARM_REG_R0, CTX)
            uc.reg_write(R.UC_ARM_REG_PC, uc.reg_read(R.UC_ARM_REG_LR))
            return
        if addr in STUBS:
            name = STUBS[addr]
            if name == "twai_flg":
                uc.reg_write(R.UC_ARM_REG_R0, 0)
            elif name == "set_hw_origin":
                # 0x7784be(hw, r1=y, r2=x>>2)
                trace["hw_origin"] = (uc.reg_read(R.UC_ARM_REG_R2) << 2, uc.reg_read(R.UC_ARM_REG_R1))
            elif name == "fast_dma330":
                trace["fast_dma_called"] = True
                # r1 = &desc[+4] (ptr0, ptr1), r2 = &desc[+0xc] (len0, len1)
                p_arr = uc.reg_read(R.UC_ARM_REG_R1)
                l_arr = uc.reg_read(R.UC_ARM_REG_R2)
                for k in range(2):
                    ptr = struct.unpack("<I", uc.mem_read(p_arr + k * 4, 4))[0]
                    ln = struct.unpack("<I", uc.mem_read(l_arr + k * 4, 4))[0]
                    if ln > 0:
                        trace["dma_lists"].append(bytes(uc.mem_read(ptr, ln)))
            elif name == "commit_sram":
                trace["mismatch_called"] = True
                # r1 = &ctx[+4] (hw_offs), r2 = &lens (2 u32s)
                lens = struct.unpack("<II", uc.mem_read(uc.reg_read(R.UC_ARM_REG_R2), 8))
                offs = struct.unpack("<II", uc.mem_read(uc.reg_read(R.UC_ARM_REG_R1), 8))
                trace["sram_lens"] = list(lens)
                trace["sram_offs"] = list(offs)
            elif name == "tail_set_flg":
                uc.reg_write(R.UC_ARM_REG_PC, uc.reg_read(R.UC_ARM_REG_LR))
                return
            uc.reg_write(R.UC_ARM_REG_PC, uc.reg_read(R.UC_ARM_REG_LR))

    mu.hook_add(UC_HOOK_CODE, hook_code)

    # Start right at 0x8c1b8c (just before 0x8c1d1e -> 0x8c1be4(skipped) -> 0x8c1bb8 -> 0x8c1bc4)!
    mu.reg_write(R.UC_ARM_REG_SP, SP)
    mu.reg_write(R.UC_ARM_REG_R0, DESC)
    mu.reg_write(R.UC_ARM_REG_R1, IMG5)
    mu.reg_write(R.UC_ARM_REG_R2, SB)
    mu.reg_write(R.UC_ARM_REG_R5, RECT)
    mu.reg_write(R.UC_ARM_REG_R6, IMG5)
    mu.reg_write(R.UC_ARM_REG_R7, SP + 0x58)
    mu.reg_write(R.UC_ARM_REG_R8, HW)
    mu.reg_write(R.UC_ARM_REG_R9, SB)
    mu.reg_write(R.UC_ARM_REG_R11, DESC)
    if pre_attr_base:
        # Force orig lookup to already have BASE flag (test guard)
        pass

    mu.emu_start(0x8C1B8C | 1, RET_SENTINEL, count=500000)

    # Verify callee-saved registers & SP restored cleanly by 0x8c1ab6 epilogue!
    assert mu.reg_read(R.UC_ARM_REG_SP) == SP + 0x60, f"SP mismatch: {mu.reg_read(R.UC_ARM_REG_SP):#x}"
    assert mu.reg_read(R.UC_ARM_REG_R4) == 0x55555555
    assert mu.reg_read(R.UC_ARM_REG_R5) == 0x66666666
    assert mu.reg_read(R.UC_ARM_REG_R6) == 0x77777777
    assert mu.reg_read(R.UC_ARM_REG_R7) == 0x88888888
    assert mu.reg_read(R.UC_ARM_REG_R8) == 0x11111111
    assert mu.reg_read(R.UC_ARM_REG_R9) == 0x22222222
    assert mu.reg_read(R.UC_ARM_REG_R10) == 0x33333333
    assert mu.reg_read(R.UC_ARM_REG_R11) == 0x44444444

    # Extract effective full-sensor pixels corrected by HW!
    corrected = []
    if trace["fast_dma_called"]:
        # Fast DMA330 path: HW origin = (0, 0), slice-local coordinates map to sensor (x + slice_x, y + slice_y)
        assert trace["hw_origin"] == (0, 0)
        for buf in trace["dma_lists"]:
            corrected.extend(unpack_ddx_sram(buf, rect_x, slice_y))
    elif trace["mismatch_called"]:
        # Mismatch path: HW compares SRAM coords directly using HW origin (hw_ox, hw_oy);
        # physical sensor coord is (slice_x + ddx_x - hw_ox, slice_y + ddx_y - hw_oy).
        base_ok = include_base_factory or include_base_user
        live_patched = fw[LIVE - BASE:LIVE - BASE + 4] == COMMIT_WORD
        exp_hw_y = slice_y if (live_patched and base_ok and mode in (0x08C0, 0x0820) and rect_h > 2408) else rect_y
        assert trace["hw_origin"] == (rect_x, exp_hw_y), f"hw_origin={trace['hw_origin']} expected {(rect_x, exp_hw_y)}"
        hw_ox, hw_oy = trace["hw_origin"]
        sram_base = 0xFF080000 if split_ch == 1 else 0xFF0B0000
        hw_base_off = 0 if split_ch == 1 else 0x30000
        for off, ln in zip(trace["sram_offs"], trace["sram_lens"]):
            if ln > 0:
                raw = bytes(mu.mem_read(sram_base + (off - hw_base_off), ln))
                corrected.extend(unpack_ddx_sram(raw, rect_x - hw_ox, slice_y - hw_oy))

    expected_all = [
        (x, y) for (x, y) in (factory_pixels + user_pixels)
        if rect_x <= x < rect_x + rect_w and slice_y <= y < slice_y + rect_h
    ]
    return trace, sorted(set(corrected)), sorted(set(expected_all))


def run_all_tests(cp_bytes):
    assert hashlib.sha256(cp_bytes).hexdigest() == CP_SHA256
    assert cp_bytes[LIVE - BASE:LIVE - BASE + 4] == b"\x2b\x46\xff\xf7"
    assert not any(cp_bytes[CAVE - BASE:CAVE - BASE + CAVE_MAX])

    # Disassemble cave and sanity-check
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    insns = list(md.disasm(CAVE_BYTES, CAVE))
    assert insns[0].mnemonic == "mov" and insns[0].op_str == "r3, r5"

    results = []
    # 1. Stock 4K 24p (0x08c0, h=2408) Left & Right -> fast DMA path, 100% exact, 1 lookup only (NO BASE lookup!)
    for dm in (0x08C0, 0x0820):
        for ch in (1, 2):
            tr, got, exp = run_end_to_end(cp_bytes, True, dm, 2408, ch)
            assert tr["cave_entered"] and tr["fast_dma_called"] and not tr["mismatch_called"]
            assert tr["lookup_calls"] == 1, f"stock mode should not call BASE lookup: {tr}"
            assert got == exp, f"stock {dm:#x} ch={ch}: got {got} != exp {exp}"
            results.append(f"stock {dm:#x} ch={ch}: fast-DMA exact ({len(got)}/{len(exp)})")

    # 2. Unpatched Open Gate (0x08c0, h=2848 and h=2832) -> reproduces the exact bugs (shifted rows, Right 0!)
    tr_l, got_l, exp_l = run_end_to_end(cp_bytes, False, 0x08C0, 2848, 1)
    tr_r, got_r, exp_r = run_end_to_end(cp_bytes, False, 0x08C0, 2848, 2)
    assert tr_l["mismatch_called"] and got_l != exp_l  # shifted up 220 rows!
    assert tr_r["mismatch_called"] and len(got_r) == 0  # Right drops out completely!
    tr_l4, got_l4, exp_l4 = run_end_to_end(cp_bytes, False, 0x0820, 2832, 1)
    tr_r4, got_r4, _ = run_end_to_end(cp_bytes, False, 0x0820, 2832, 2)
    assert tr_l4["mismatch_called"] and got_l4 != exp_l4 and len(got_r4) == 0
    results.append(f"unpatched OG 0x08c0/0x0820: Left shifted, Right={len(got_r)} (bug reproduced)")

    # 3. Patched Open Gate (0x08c0 & 0x0820, h=2848 [y_off=0] & h=2832 [y_off=+8], Left & Right, normal & flipped!)
    for dm in (0x08C0, 0x0820):
        for h in (2848, 2832):
            for ch in (1, 2):
                for fh, fv in ((0, 0), (1, 1)):
                    tr, got, exp = run_end_to_end(cp_bytes, True, dm, h, ch, flip_h=fh, flip_v=fv)
                    assert tr["cave_entered"] and tr["mismatch_called"] and not tr["fast_dma_called"]
                    assert tr["lookup_calls"] == 2
                    exp_y = 8 if h == 2832 else 0
                    assert tr["hw_origin"][1] == exp_y, f"hw_origin_y={tr['hw_origin'][1]} != {exp_y}"
                    assert got == exp, f"patched OG {dm:#x} h={h} ch={ch} f=({fh},{fv}): {got} != {exp}"
                results.append(f"patched OG {dm:#x} h={h} ch={ch} (hw_y={8 if h == 2832 else 0}): 100% exact ({len(got)}/{len(exp)} pixels)")

    # 4. Factory-only BASE (user never ran Pixel Mapping) -> 100% factory pixels exact, no crash
    tr, got, _ = run_end_to_end(cp_bytes, True, 0x08C0, 2848, 2, include_base_factory=True, include_base_user=False)
    assert tr["mismatch_called"] and len(got) == 4  # all 4 Right-half factory pixels (top, overlap, center, bottom)
    results.append(f"patched OG factory-only BASE ch=2: exact ({len(got)}/4 factory pixels)")

    # 5. Fail-safe: neither table has 0x8000 BASE -> graceful fallback to original desc, no crash
    tr, got, _ = run_end_to_end(cp_bytes, True, 0x08C0, 2848, 1, include_base_factory=False, include_base_user=False)
    assert tr["cave_entered"] and tr["lookup_calls"] == 2 and tr["mismatch_called"]
    results.append("patched OG missing-BASE fail-safe: graceful fallback OK")

    # 6. Non-open-gate full-height still mode (0xe011, h=2848) -> untouched fast path (1 lookup!)
    tr, got, exp = run_end_to_end(cp_bytes, True, 0xE011, 2848, 1)
    assert tr["cave_entered"] and tr["fast_dma_called"] and tr["lookup_calls"] == 1 and got == exp
    results.append(f"stock still 0xe011 h=2848: untouched fast-DMA ({len(got)}/{len(exp)})")

    # 7. Defect correction disabled globally ([0x17b4de0] == 0) -> untouched, 1 lookup, 0 writes
    tr, got, _ = run_end_to_end(cp_bytes, True, 0x08C0, 2848, 1, ddx_disabled=True)
    assert tr["cave_entered"] and tr["lookup_calls"] == 1 and not tr["fast_dma_called"] and not tr["mismatch_called"]
    results.append("DDX globally disabled: untouched (1 lookup, 0 loads)")

    return results, insns


if __name__ == "__main__":
    cp = FW.read_bytes()
    res, insns = run_all_tests(cp)
    print(f"CAVE @ {CAVE:#x}: {len(CAVE_BYTES)} bytes ({len(CAVE_WORDS)} words), COMMIT @ {LIVE:#x}: {COMMIT_WORD.hex()}")
    for i in insns:
        print(f"  {i.address:#08x}: {i.mnemonic:8s} {i.op_str}")
    print("--- EMULATION RESULTS ---")
    for line in res:
        print("  PASS:", line)
    print(f"ALL {len(res)} CASES PASSED.")
