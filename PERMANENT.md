# The permanent installer

> ## It has been installed on one real camera, and only just
>
> The author's ZV-E1, on 26 December 2026. Every step went well, the program started by itself after the battery had been out, and open gate went on and off with C1. **That is one camera, one start and less than half an hour.** Nobody knows yet how it does over weeks of use, or on another ZV-E1.
>
> If a write goes wrong, your ZV-E1 may not switch on again. There are ways back ([RECOVERY.md](RECOVERY.md)), and none of them has yet brought back a ZV-E1 that did not switch on. Nobody here can repair your camera. It may void your warranty.
>
> The version in RAM (`2-load.cmd`, see the [README](README.md)) does exactly the same and goes away with the battery. **If you can live with loading it again after the battery has been out, use that one.**

This page is for people who want to review the installer, and for whoever decides to try it knowing all of the above.

## What it changes

Two things in the camera's permanent memory:

1. **A new file, `/setting/opengated`.** The same program as the RAM version, byte for byte: the installer does not carry it, it takes the one that `2-load` left in the camera's RAM and checks its SHA-256.
2. **One line in `/usr/bin/startBTCore.sh`**, Sony's 1,475-byte script that starts Bluetooth. It keeps its length. The line starts the program only if the program's file is whole (its MD5). Only the first 512-byte sector of the script changes; the write is 1 KB, straight on the disk `/dev/nflasha15`.

**Why the first sector.** The script takes two blocks of 1 KB. The second one is in the same 4 KB of memory as the beginning of the camera's own main program, and without that program the camera does not start. The first one has beside it, in its 4 KB and in its 8 KB, only the end of a file with data for programmers that is never loaded. So if the power goes during the write and the memory loses that whole piece:

| The piece lost is of | What is damaged, by the layout of firmware 2.02 |
|---|---|
| 4 or 8 KB | the script, so Bluetooth does not start, and data that nothing loads. The camera should still switch on |
| 16 KB or more | also the camera's main program. **It would not switch on**, and only the belt brings it back |

We do not know which of the two is this camera's chip. The first installer published here (commit b937224, 25 December 2026) wrote in the second block. This one writes in the first. If you had already used the other one: bring its `reports` folder here, run `uninstall`, which recognises the older line and takes it off, and then every step again from `look`. The steps below look at the neighbours before and after each write.

What you get: the program is there after every battery change, without a cable. Every start is still normal 16:9. **Open gate still has to be switched on with C1**, every time.

## Once it is installed

- After a battery change, wait about half a minute, until the two temperatures show. The program is there from then on.
- **The program takes itself out** when it has reason to think that it harms the camera. After that the camera is stock at every start, except for a line that starts nothing. Two things that you may do without knowing look like a crash to it:
  - taking the battery out in the first minute after switching on, or within 20 seconds of holding C1. Once does nothing. Two starts in a row like that, and the next one takes the program out;
  - switching on without a card after a battery change. The first time C1 does nothing until the next battery change. The second in a row takes the program out.
- To put it back, do steps 13 to 15 again.

## What is known, and what is not

| Tested | Where | Result |
|---|---|---|
| This same program, from RAM | the author's ZV-E1, 25 Dec 2026 | see the [README](README.md) |
| `look`, `copy`, `belt-look`, `trial-1`, `belt-on`, `trial-2`, `trial-3`, `belt-off`, `status`, with the installer of commit 223d10e, in this order | the author's ZV-E1, 26 Dec 2026 | they worked. After each write on the script, it was read back from the chip as it had to be, and the 64 KB around it had not changed |
| **Starting with our line in the script**, without the program: battery out, switch on, `status` | the author's ZV-E1, 26 Dec 2026, one start | it started as always. The script with the line was the one that ran, and Sony's Bluetooth program was running |
| `belt-on`, `uninstall`, `belt-off`, battery out, switch on, `look` | the author's ZV-E1, 26 Dec 2026 | it took the line off, and there was no program to take off. The camera started, and the script and the 64 KB around it were, byte for byte, as in the first `look` |
| **`belt-on`, `install`, `belt-off`** | the author's ZV-E1, 26 Dec 2026 | they worked. The program and its line were read back from the chip as they had to be |
| **Starting with the program installed**: battery out, switch on, C1 on, movie, photo, C1 off, `status` | the author's ZV-E1, 26 Dec 2026, one start | the program started by itself, 25 seconds after the camera did. Open gate went on and off with no failure, Sony's Bluetooth program was running, and the crash note was taken away as it should. A second `status`, 11 minutes later, found it well |
| `belt-trial`, `compare` | the author's ZV-E1, 25 Dec 2026 | they worked. The second only reads |
| Sony's updater, asked for by our mark (the "belt") | the author's ZV-E1, 25 Dec 2026, **with a healthy system** | it started, and with the card in it reinstalled 2.02 whole, in 3 min 20 s |
| The image that the camera wakes from. A ZV-E1 does not start from zero: it wakes from a copy of its memory kept in the flash, and a program could be left inside a new copy | the author's ZV-E1, read on 21 and 26 Dec 2026 | both times it was the one of Sony's firmware 2.02, by its SHA-256: this camera had not made one of its own, and nothing of ours was inside. It does not prove that a camera never makes one |
| Installing, updating, uninstalling, starting | a simulated camera, with a failure at each read and write | 88 scenes and every single failure: none left a script that is neither Sony's nor ours without saying so |
| The power going at any moment | a virtual camera with Sony's own published 2.02 kernel and the disk layout of a real ZV-E1 | 5,233 different ways of being left, writes in order and out of order: none left a damaged disk or script. Also 236 failed writes, and 30 repairs |
| The whole bad day: belt on, install, the power goes and the 4 MB around the script are lost | the same virtual camera, with Sony's real system disks and the updater of the author's camera | the updater put back the five system disks, each one byte for byte Sony's, and `uninstall` cleaned what was left |
| The installer without Sony's script, filled in on your PC | on the computer | byte for byte the files that were tested |

| **Not known** | |
|---|---|
| `belt-place`, `mend`, and `uninstall` with the program installed | **never run on any camera**. `uninstall` has only taken the line off, before there was a program |
| How it does over days: many battery changes, long takes, heat, cold | not seen yet. The same program has been used from RAM since 25 December 2026 |
| The program taking itself out after bad starts | only in the simulated camera |
| Whether another ZV-E1 answers the same | all of this is from one camera, in one night |
| What the memory chip does if the power goes in the middle of a sector | on the computer a sector is written or not. Losing the wrong sector would damage the whole `/usr` disk and not only the script |
| Whether the updater rebuilds a real camera with a damaged system | it did in the virtual camera |
| Reviews | AI models found problems in every round, and the last fixes have not been reviewed by a person |

## Before you begin

- A ZV-E1 with firmware **2.02**, everything in the [README](README.md) installed, and the RAM version already used for some days without trouble.
- **The rescue card.** An SD card with Sony's own firmware 2.02: the file `BODYDATA.DAT` that Sony offers for the ZV-E1 on its support page, in the root of the card, outside every folder. Without it there is no belt. If Sony's page only has a later version by then, do not go on.
- The original battery, charged. Bluetooth **on** in the camera's menu. Dial in photo mode. A card inside.
- Time without hurry, and [RECOVERY.md](RECOVERY.md) read **before**, not after.

## The steps

**With the window.** `Tragaluz.cmd`, "Install open gate", goes through all of this in the same order, and tells you when to unplug, when to take the battery out and when to wait. It runs the very same commands, one for each time you plug the cable in, and it types the phrase only after you have held the button down. It leaves the rescue copy where you tell it, looks at the card in the reader by itself, and reads the camera once more after the battery has been out. **It has only installed and uninstalled in the simulated camera.**

**By hand.** Open `permanent.cmd` in this folder. It shows what is done and what comes next, and you type the step. Or, in a terminal in this folder, give it the step: `.\permanent.cmd look`.

- **Unplug the cable and plug it back in between steps.** Do not switch the camera off unless the step says so.
- Every step first runs against a simulated camera, reads the camera's memory back from the chip after writing, and saves its report in `reports/`.
- A step refuses to go if the ones before it are not in `reports/`, done and right. One that goes wrong takes back the ones after it.
- **If it says STOP: do what it says and nothing else.** With the camera still on, nearly everything can still be put right. After switching it off, it may not.

| # | Step | Writes? | What it is for |
|---|---|---|---|
| 1 | `1-check`, `2-load`, C1 on, movie, photo, C1 off, `3-status` | no | the RAM test, with this very program |
| 2 | `look` | no | where the script is on the disk, and what is beside it. It also brings **your camera's own script**: the installer is completed with it, on your PC |
| 3 | `copy` | no | the 64 KB around the script, and your camera's key: with this it could be mended. **Keep a copy of that folder outside your PC. Never share it** |
| 4 | `card D:` | no | is the rescue card right, byte for byte? In a card reader, with its letter |
| 5 | `belt-look` | no | is Sony's updater whole in your camera? If it says so, `belt-place` comes next |
| 6 | `belt-trial` | **yes** | puts the updater's mark and takes it off. A few seconds |
| 7 | `trial-1` | **yes** | a small file on `/setting`, written and taken away |
| 8 | `belt-on` | **yes** | from here on, a power cut ends in Sony's updater |
| 9 | `trial-2` | **yes** | the same bytes that the script's first block already has, written again in their place |
| 10 | `trial-3` | **yes** | the start line, without the program: it starts nothing |
| 11 | `belt-off` | **yes** | **always before the battery comes out** |
| 12 | cable out, battery out 10 s, switch on, try Bluetooth, `status` | no | did the camera start well with our line in its script? |
| 13 | `belt-on`, `uninstall` | **yes** | the way out is tried before the way in |
| 14 | `2-load`, `install` | **yes** | the program and its line. It takes the program from RAM, so the battery stays in between the two |
| 15 | `belt-off`, cable out, battery out 10 s, switch on, C1 | **yes** | done |

Steps 6 to 15 ask you to type a phrase. `uninstall` asks for nothing: getting out has to be easy.

**To take it off:** `uninstall`, and the battery out for 10 seconds. It works too with a program that is damaged or missing.

`--without-belt` lets steps 9, 10 and 14 go without the belt. It is there for a camera whose updater cannot be used. With it, a power cut at the wrong moment may leave a camera that does not switch on.

## If something goes wrong

| What you see | What to do |
|---|---|
| `STOP`, and the camera still works | **Do not switch it off.** Read the line: it says which step comes next. For the memory beside the script it is `compare` and then `mend` |
| The cable came out, or the PC stopped, in the middle | wait two minutes, plug the cable in again, `status` |
| The camera went off with the belt on | **rescue card in first**, charged battery, switch on: Sony's updater reinstalls. The screen stays black for minutes; the lamp speaks ([RECOVERY.md](RECOVERY.md)) |
| It does not switch on, and the belt was not on | [RECOVERY.md](RECOVERY.md), ways 3 and 4. They need parts, and they have never been tried on a camera |

## About Sony's script

The installer needs `startBTCore.sh`, which is Sony's and is not here. The files in `dist/permanent/` have holes where it goes. `look` reads it from **your** camera, `tools/start_script.py` checks that it is the factory one of 2.02 and fills the holes, and the result has to match the SHA-256 of the files that were tested. The completed files stay in `reports/installer/`: do not share them. Sent with their holes empty, by mistake, they write nothing.

Keep the whole `reports` folder while anything of this is in the camera. With the start line in place, `look` can no longer read the factory script, and `uninstall` takes it from there: from `reports/installer/`, or from the report of an earlier `look` or `copy`.

## What to review

1. `src/installer.c`: the order of the writes, and what is put back when one fails.
2. `src/belt.c`, `src/mend.c`: the way back through Sony's updater, and putting back what is beside the script.
3. `src/og_safety.c`: when the program takes itself out.
4. `src/daemon_parts.c`: the first 30 seconds after the start.
5. `tools/start_script.py`: the start line.
6. `tools/permanent.py`: the order of the steps, and what it says when something fails.
7. `window/plan.py`: what the window asks for next, and what it does after each way of failing.

`tests/test_permanent.py` runs without anything of Sony's. `tests/test_installer.py`, the 100 runs of the installer's real files, needs your own camera's script: run `look` first, which only reads.

**If you try it, tell us how it went, above all if it went wrong.** Open an issue with the `readcheck_result.txt` of each step, **except those of `look`, `copy` and `belt-trial`**: they hold pieces of Sony's files and of your camera. A `status` holds the camera's log: read it before you post it.
