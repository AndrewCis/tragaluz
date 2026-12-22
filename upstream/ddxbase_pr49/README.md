# `ddxbase_zv_v1` — ZV-E1 2.02 Open-Gate Dead/Hot-Pixel Fix (Issue #30)

RAM-only fix for bright/hot pixels appearing in open-gate movie modes on the Sony ZV-E1 (firmware 2.02).

## Root Cause

In `cpapp-b.bin` (load base `0x108000`), `0x8c1ab6` loads the sensor defect-pixel (DDX) list for the active drive mode via `0x8c10b0`:

1. For stock 4K movie modes (`0x08c0`, `0x28c0`, `0x0820`, `0x2820`), the factory/user Backup DDX entry is stored for the cropped 16:9 readout (`rect_h = 2408`, `attr_flags & 2 == 0`).
2. In open gate, the live sensor readout height increases to `2832` / `2848`. The defect loader detects that `runtime rect_h != Backup entry rect_h` and falls back / rejects the 16:9 map, leaving uncorrected hot pixels across the frame.
3. Sony's own full-sensor BASE defect table (`drive_mode = 0x8000`, `attr_flags & 2 != 0`) already exists in the Backup tables (`0x17b5100` factory / `0x17b71f0` user) and covers the full sensor area with coordinates mapped cleanly to open-gate readout.

## How `ddxbase_zv_v1` Works

Atomic two-step RAM-only patch in `cpapp-b.bin`:

1. **`b15` (`ddxbase-check`)**: read-only verification of all 4 bracketing 16-byte guards, 44 cave words, and 1 commit word. Zero writes.
2. **`a16` (Step 1 — cave)**: writes 44 Thumb-2 words (`176` bytes) into the dead-zero text tail at `0xc0ff40..0xc0fff0` (leaving the 16-byte zero post-guard strictly `< 0xc10000`). Unreachable until Step 2 commits.
3. **`b16` (Step 2 — commit)**: writes a single 4-byte aligned word at `0x8c1bb8` (`b.w 0xc0ff40`) inside `0x8c1ab6`.
   - Fires **only** when `drive_mode` is one of `0x08c0`, `0x28c0`, `0x0820`, `0x2820`, defect correction is active, the Backup entry is not already BASE (`attr_flags & 2 == 0`), and `runtime rect_h > 2408` mismatches the Backup entry's `rect_h`.
   - Calls Sony's own `0x8c1d1e` for BASE (`0x8000`, preserving `flip_v`/`flip_h`, `hwid2 = 0x10`). If a valid BASE entry (`attr_flags & 2 != 0`) is found, adjusts stack-local `rect.y_off += (2848 - rect_h) >> 1` (`0` for `3840x2560` `h=2848`, `+8` for `4224x2816` `h=2832` whose picture-record front crop starts at `y=36` instead of `y=28`) and passes the BASE descriptor to `0x8c10b0`; otherwise falls back cleanly to the original descriptor.
   - All stock movie and still modes take the fast pass-through untouched.
4. **`b17` + `a17` (`ddxbase-putback`)**: restores the single commit word at `0x8c1bb8` **first** (`b17`), then zeroes the cave (`a17`). A cold boot (battery out for 10 seconds) also restores stock.

## Usage

Apply standalone or on top of an open-gate state (in one USB connection, with built-in read-only check):

```bash
python windows/tools/camera_tests/CT6_memory_read_check/zv_apply.py ddxbase-check
python windows/tools/camera_tests/CT6_memory_read_check/zv_apply.py ddxbase
python windows/tools/camera_tests/CT6_memory_read_check/zv_apply.py ddxbase-putback
```

Or use `macos/ddxbase_apply.command` / `macos/ddxbase_putback.command` (macOS) or `windows/ddxbase_apply.cmd` / `windows/ddxbase_putback.cmd` (Windows).

## Verification Status

### Offline Unicorn Emulation (8/8 PASS)
Recorded in `emulation_result_ddxbase.txt` (`build_ddxbase.py` + `emu_ddxbase.py`):
- Stock 16:9 4K pass-through (`0x08c0`, `0x0820`)
- Open-gate redirect (`0x08c0`, `0x28c0`, `0x0820`, `0x2820`) to BASE (`0x8000`)
- Graceful fallback when BASE lookup fails or is absent
- Helper library AArch64 Unicorn emulation (`b15` check, `a16`/`b16` apply, `b17`/`a17` putback, guard refusals)

### Real Camera Hardware A/B Proof (PAL ZV-E1 2.02, 2026-12-02)
Tested on one PAL ZV-E1 (firmware 2.02) in XAVC S 4K 25p `3840x2560` open gate (`L13, P5, L16, M19, S16, C19`), lens cap on, `1/25s`, ISO `12800` (identical median luma `1204` on 16-bit decode):

| Metric | Stock Open Gate (without `ddxbase`) | With `ddxbase` applied | Reduction |
|---|---:|---:|---:|
| Peak pixel value | `64,824` | `22,953` | `-65%` |
| Very bright (`> med + 16,000`) | `92` (`42 L / 50 R`) | `0` | `100%` |
| Bright (`> med + 8,000`) | `301` (`125 L / 176 R`) | `1` | `99.7%` |
| Medium (`> med + 4,000`) | `729` (`304 L / 425 R`) | `7` | `99.0%` |
| Faint (`> med + 2,000`) | `1,352` (`599 L / 753 R`) | `32` | `97.6%` |

Both check -> apply -> putback (`b15`, `a16`, `b16`, `b17`, `a17`, `b15`) and live mid-session putback (`b17`, `a17`) completed cleanly (`DONE`).

### Not Yet Hardware-Tested
- NTSC 24p (`0x08c0` / `0x28c0`) on an NTSC ZV-E1 body (emulated only; identical code path).
- `4224x2816` open gate (`rect_h = 2832`): **updated (`+8`-row `rect_y` offset fix, offline-emulated only)** after Issue #30 showed the initial `ddxbase` left hot pixels uncorrected at `4224x2816` because `ogh2816*` shifts `y_start` from `28 -> 36`. Needs hardware re-test at `4224x2816`.
