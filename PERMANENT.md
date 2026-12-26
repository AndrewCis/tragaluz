# The permanent installer

> ## It has never been run on a real camera
>
> Not on ours, not on anyone's. If you run it, **yours would be the first.** It has run only on a computer.
>
> If a write goes wrong, your ZV-E1 may not switch on again. There are ways back ([RECOVERY.md](RECOVERY.md)), and none of them has yet brought back a ZV-E1 that did not switch on. Nobody here can repair your camera. It may void your warranty.
>
> The version in RAM (`2-load.cmd`, see the [README](README.md)) does exactly the same and goes away with the battery. **If you can live with loading it again after the battery has been out, use that one.**

This page is for people who want to review the installer, and for whoever decides to try it knowing all of the above.

## What it changes

Two things in the camera's permanent memory:

1. **A new file, `/setting/opengated`.** The same program as the RAM version, byte for byte: the installer does not carry it, it takes the one that `2-load` left in the camera's RAM and checks its SHA-256.
2. **One line in `/usr/bin/startBTCore.sh`**, Sony's 1,475-byte script that starts Bluetooth. It keeps its length. The line starts the program only if the program's file is whole (its MD5). Only the last 512-byte sector of the script changes; the write is 1 KB, straight on the disk `/dev/nflasha15`.

**The camera's own main program begins in the same 4 KB of memory as that script.** That is why the steps below look at the neighbours before and after each write.

What you get: the program is there after every battery change, without a cable. Every start is still normal 16:9. **Open gate still has to be switched on with C1**, every time.

## What is known, and what is not

| Tested | Where | Result |
|---|---|---|
| This same program, from RAM | the author's ZV-E1, 25 Dec 2026 | see the [README](README.md) |
| `look` (of the version before), `copy`, `belt-look`, `belt-trial`, `belt-on`, `belt-off`, `compare` | the author's ZV-E1, 23 to 25 Dec 2026 | they worked. The first, the second, the third and the last only read |
| Sony's updater, asked for by our mark (the "belt") | the author's ZV-E1, 25 Dec 2026, **with a healthy system** | it started, and with the card in it reinstalled 2.02 whole, in 3 min 20 s |
| Installing, updating, uninstalling, starting | a simulated camera, with a failure at each read and write | 88 scenes and every single failure: none left a script that is neither Sony's nor ours without saying so |
| The power going at any moment | a virtual camera with Sony's own published 2.02 kernel and the disk layout of a real ZV-E1 | 5,233 different ways of being left, writes in order and out of order: none left a damaged disk or script. Also 236 failed writes, and 30 repairs |
| The installer without Sony's script, filled in on your PC | on the computer | byte for byte the files that were tested |

| **Not known** | |
|---|---|
| `trial-1`, `trial-2`, `trial-3`, `install`, `uninstall`, `belt-place`, `mend` | **never run on any camera** |
| Whether a real camera starts well with the line in place | nobody has seen it with ours. OpenGate Studio reports that its own start line, which is another one, started its program on a ZV-E1 2.02 |
| What the memory chip does if the power goes in the middle of a sector | on the computer a sector is written or not. Losing the wrong sector would damage the whole `/usr` disk and not only the script |
| Whether the updater rebuilds a real camera with a damaged system | it did in the virtual camera |
| Reviews | AI models found problems in every round, and the last fixes have not been reviewed by a person |

## Before you begin

- A ZV-E1 with firmware **2.02**, everything in the [README](README.md) installed, and the RAM version already used for some days without trouble.
- **The rescue card.** An SD card with Sony's own firmware 2.02: the file `BODYDATA.DAT` that Sony offers for the ZV-E1 on its support page, in the root of the card, outside every folder. Without it there is no belt. If Sony's page only has a later version by then, do not go on.
- The original battery, charged. Bluetooth **on** in the camera's menu. Dial in photo mode. A card inside.
- Time without hurry, and [RECOVERY.md](RECOVERY.md) read **before**, not after.

## The steps

Open `permanent.cmd` in this folder. It shows what is done and what comes next, and you type the step. Or, in a terminal in this folder, give it the step: `.\permanent.cmd look`.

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
| 9 | `trial-2` | **yes** | the same bytes the script already has, written again in their place |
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

## What to review

1. `src/installer.c`: the order of the writes, and what is put back when one fails.
2. `src/belt.c`, `src/mend.c`: the way back through Sony's updater, and putting back what is beside the script.
3. `src/og_safety.c`: when the program takes itself out.
4. `src/daemon_parts.c`: the first 30 seconds after the start.
5. `tools/start_script.py`: the start line.
6. `tools/permanent.py`: the order of the steps, and what it says when something fails.

`tests/test_permanent.py` runs without anything of Sony's. `tests/test_installer.py`, the 100 runs of the installer's real files, needs your own camera's script: run `look` first, which only reads.

**If you try it, tell us how it went, above all if it went wrong.** Open an issue with the `readcheck_result.txt` of each step, **except those of `look`, `copy` and `belt-trial`**: they hold pieces of Sony's files and of your camera. A `status` holds the camera's log: read it before you post it.
