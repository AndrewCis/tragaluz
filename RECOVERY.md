# If a ZV-E1 is left in a bad state: the ways back

This is what we found out while looking for a way to recover a ZV-E1, in December 2026. It may help even if you never use open gate.

> **None of this has brought back a ZV-E1 that did not switch on.** Way 2 was done on a real camera with a healthy system. Ways 1, 3 and 4 have run only on a computer. The Raspberry Pi program has never run on a real Pi.

## The short answer

| What happened | Way | What it needs | State |
|---|---|---|---|
| A write went wrong and **the camera is still on** | **1. Mend it over USB** | the cable, and the copy made before | computer only |
| **The power went, or it hung, while installing** | **2. The belt:** it starts in Sony's own updater, which reinstalls everything | the card with `BODYDATA.DAT`, and a battery | **done on a real camera, healthy, on 25 Dec 2026.** In a virtual camera the same updater rebuilt a destroyed system |
| **It does not switch on**, and the belt was not on | **3. The short tape**, from a Raspberry Pi: puts that same mark from outside | the Pi, a small circuit, and the card | computer only |
| The same, and the updater does not start either | **4. The long tape**, from a Raspberry Pi: puts back the exact bytes | the Pi and the circuit | computer only |

**Everything needs something made while the camera was well**: the card for way 2, and the reports of `copy` and `belt-trial` for the others. `copy` only reads; `belt-trial` writes a mark and takes it off. Make them before you need them, and keep them outside your PC.

## Way 2: Sony already left a way back

When Sony updates the firmware it erases the system and writes it again. If the power goes half way, the camera has to be able to finish. For that it leaves two empty files, `mode` and `mode5`, in `/setting/updater`. While they are there, the camera starts in its **updater**, which lives in a partition of its own that neither open gate nor an update touches. That program reads the card and writes the whole system.

The belt puts that mark **before** writing and takes it off **after** checking. If something is cut in between, the camera does not try to start half made: it goes to the updater.

### How we know that this camera obeys it

| | |
|---|---|
| The boot loader inside Sony's 2.02 package | looks for that file at every start |
| Sony's own script in the camera, `/usr/bin/up.sh ms` | does the same thing: it creates those two files |
| **On a real ZV-E1, without a card** (25 Dec, 07:43) | with our mark, it started in the updater, showed error 77 ("no card") with the lamp, took the mark off, and the next start was normal |
| **On a real ZV-E1, with the card** (25 Dec, 08:07) | it reinstalled 2.02, took the mark off, and started normally. The owner's settings seemed to be all there |

**Not seen on a real one:** that it rebuilds a *damaged* system, or that it goes on after a power cut in the middle of writing. It did both in the virtual camera, with the updater of that same camera, unmodified.

### How the updater behaves

Read in the camera's own updater and seen running in the virtual camera:

1. **If a file called `comp` is there, it takes the mark off before anything else.** It normally is. So if it does not get to write (no card, or a card it does not take), the next start is normal.
2. **It only takes a version newer than the one written down in `dat4`.** With `0202` it refuses the 2.02 card (error 86). That is why the belt writes `0000` there.
3. **It checks the model, the region and Sony's signature** before it touches anything.
4. **Right before writing, it puts the mark back and deletes `comp`.** From then on, a power cut makes it start again at the next start.
5. **When it ends**, it writes the version down, takes the mark off, leaves `comp` and restarts.

| In the virtual camera, with the five system partitions destroyed | Result |
|---|---|
| the mark as the belt leaves it, and the 2.02 card | **the five equal to Sony's, in 78 seconds** |
| power cut in the middle of writing | at the next start it begins again by itself, and leaves the five equal (2 of 2) |
| a card with one byte changed | refused by its signature; nothing written |
| no card, with `comp` | error 77, nothing written, and the next start is normal |
| no card and no `comp` | error 77, and back in the updater at every start |
| `dat4` still at `0202` | refuses the 2.02 card; nothing written |

Two things follow from this:

- **One mark is good for one attempt.** If the system is damaged and the first start fails because of the card, the mark is gone. **The card goes in, already checked, before you switch on.**
- **There is no combination of buttons for it.** We looked for one, and read the pin that the loader calls `UPDATE_MIRA` 18,386 times in 20 seconds while pressing: it is always high.

### The rescue card

1. Download from Sony's support page the firmware **2.02** of the ZV-E1: the file `BODYDATA.DAT`.
2. Copy it to the **root** of an SD card, outside every folder. Better a card only for this.
3. With the card in a reader, in a terminal in this folder: `.\permanent.cmd card D:` (its letter). It checks every byte.

### Using the belt

| Step (`.\permanent.cmd …`) | What it does |
|---|---|
| `belt-look` | only reads: is the updater whole, by the sums that Sony left beside it? Do the settings say where the card is? |
| `belt-place` | **WRITES, and only if `belt-look` asks for it:** notes in the camera's settings where the card is (`/nondev/rm2`), with Sony's own function, as the camera's update menu does. **Never run on a camera:** ours had it already |
| `belt-trial` | **WRITES:** puts the mark, reads how it is left, and takes it off. The short tapes come out of this report |
| `belt-on`, `belt-off` | **WRITE:** put it and leave it; take it off |

It refuses, without writing, if the updater is damaged, if there is another mark, if the version is not 2.02, or if the settings do not say where the card is.

`belt-on`, the card in, the battery out and in, and switching on: that alone reinstalls Sony's 2.02 on a camera that still works. It is as large a write as any firmware update, with the same risk: that the battery goes half way. Charge it.

With the power cut at each write of the belt itself, in the virtual camera, there were 450 different ways of being left. In all of them the camera starts normally, or starts in the updater with everything it needs.

### What you see: a black screen, and the lamp

**The screen stays black until the end.** It is frightening and it is normal. The one that speaks is the red lamp on the left side, next to the screen.

| Lamp | Meaning |
|---|---|
| **Long flashes, a pause, short flashes**, again and again | an **error**. The long ones (half a second) are the tens, the short ones (a quarter) the units |
| Groups of **1** flash, later of **3**, later of **5**, one every 2 seconds | it is **working**. It goes from one to the next by the clock, every 70 seconds, and not by how much is done |
| The lamp goes off, and a second later the screen comes on: **"Body update complete."** and `OK` | it is done. Press `OK` |

| Error | Flashes | Meaning | What to do |
|---|---|---|---|
| **77** | 7 long, 7 short | it does not find the card (**seen on the real camera**) | battery out for 10 seconds. It wrote nothing |
| **56** | 5 and 6 | the card is damaged or changed (virtual camera) | make the card again and check it |
| **86** | 8 and 6 | the version is not newer than the one written down (virtual camera) | the belt was not on |
| **75** | 7 and 5 | it could not let go of a folder at the end (virtual camera, once) | it had already written everything: battery out, and switch on |

**While it flashes 1, 3 or 5, touch nothing and leave the battery in.** On the real camera it took 3 minutes and 20 seconds.

After a try without a card, run `belt-off`: it puts the version back from `0000` to `0202`.

## Way 1: mend it over USB, with the camera still on

`copy` (only reads) brings the 64 KB around the script. If a write goes wrong, the camera goes on working from its RAM as long as it is not switched off:

| Step | |
|---|---|
| `compare` | only reads: which of the 16 pieces of 4 KB are not as in the copy? It ran on a real, healthy camera |
| `mend` | **WRITES:** puts those pieces back. Never run on a camera |

## Ways 3 and 4: a Raspberry Pi and the USB-C pins

The camera's main chip (CXD90057) has a start over the cable of its own, before everything that is recorded in its memory. If it hears a certain signal on a pin when it gets power, it loads a small program into its internal RAM. This was found and published for the α7 IV by [DavidBuchanan314](https://github.com/DavidBuchanan314/ILCE-7M4-RE). On the a6700, with the same chip and also USB-C, [its owner reports](https://github.com/xyzhangxin/sony-a6700-powerful/issues/43) that it brought back a camera that restarted in a loop.

**Nobody we know of has tried it on a ZV-E1.** We read our camera's first boot program, and it is byte for byte the one published for the α7 IV, so the same signal should do. Whether it reaches this camera's USB-C, and which way round the connector goes, is not known.

A "tape" is that signal, made on your PC and played by the Pi. The camera answers by blinking its lamp.

| Tape | |
|---|---|
| `0-question` | a signal without meaning: is the chip listening? It loads nothing |
| `1-look` | only reads: are the 64 KB around the script the original ones? |
| `4-look-mark` | only reads: is the updater's mark there? |
| `5-put-mark`, `6-take-mark-off`, `7-force-mark` | **WRITE** 2 to 4 sectors of 512 bytes: way 3 |
| `2-rehearsal-NN`, `3-restore-NN` | **WRITE** one piece of 4 KB: way 4 |

The memory is ciphered, and no key is needed: during `belt-trial` the camera itself ciphers the mark and we read how it was left. The tape compares and puts those same bytes. If what it finds is not what it knew, it writes nothing. The compiled program of the tapes that only read has no order to write in it.

```
.venv\Scripts\python rescue\tape.py <folder of the report of copy>
.venv\Scripts\python rescue\updater_mark.py <folder of the report of belt-trial>
```

They make only the tapes that read. `--writing` adds the others. They hold your camera's key and pieces of Sony's files: never share them. After each use of the belt the sectors change: do `belt-trial` and make the short tapes again.

### Parts

| Besides a Raspberry Pi 3 | |
|---|---|
| Supply for the Pi, 2.5 A | it gives the 5 V to the connector |
| USB-C **male** breakout board, 24 pins | with `VBUS`, `GND`, `A5`, `B5` and `A7` marked. The hardest one to find |
| NPN transistor | 2N2222, 2N3904 or BC547. The order of the legs is not the same: look at the sheet of yours |
| Resistors | 4.7 kΩ, 470 Ω and three of 56 kΩ (the third only for measure 2) |
| Breadboard, wires, **multimeter** | the multimeter is not optional |

The Pi's pin never goes to the camera: it moves a transistor, which can only pull the line to ground and let it go.

```text
Pi pin 2  (5 V) ─────┬──────────────── VBUS of the USB-C board
                     ├── 56 kΩ ─────── A5 (CC1)
                     └── 56 kΩ ─────── B5 (CC2)
Pi pin 6  (GND) ─────┬──────────────── GND
                     └── emitter of the transistor
Pi pin 40 (GPIO21) ──── 4.7 kΩ ─────── base of the transistor
A7 (D− of side A) ───── 470 Ω ──────── collector of the transistor

Only for "listen", WITHOUT the camera:  A7 ──── Pi pin 36 (GPIO16)
```

On the Pi, add `dtoverlay=hifiberry-dac` at the end of `/boot/firmware/config.txt` and restart. Copy `rescue/play.py`, `rescue/wire.py` and the tapes to one folder. `python3 play.py check` says if it is ready.

### Measure, with the connector in the air and the camera far away

First with everything off: no short between `VBUS` and `GND`, and about 112 kΩ between `A5` and `B5`. Then, while `python3 play.py send 0-question.tape` runs:

| # | Measure | Should be | If not |
|---|---|---|---|
| 1 | pin 40 and `GND` | about 1.6 V | there is no signal: check the line in the configuration |
| 2 | with the third 56 kΩ **for a moment** between `A7` and pin 1 (3.3 V): `A7` and `GND` | about 1.6 V | 3.3 V: the transistor's legs are swapped. 0 V: there is a short |
| 3 | **take that resistor off.** `A7` and `GND` | **0 V or nearly. Never 1.6, 3.3 or 5** | **do not connect the camera** |
| 4 | `VBUS`, `A5` and `B5`, each against `GND` | about 5 V | if `VBUS` gives −5, they are crossed |

And the fifth, which the Pi does alone: with the wire from `A7` to pin 36, `python3 play.py listen 1-look.tape` has to say `GOOD`. Take that wire off before the camera comes near.

### The order, stopping if one does not work

1. **Battery out**, and no other cable in the camera. With the signal already coming out, connect the USB-C. If the Pi restarts, its supply is not enough: stop.
2. **`0-question`:** put the battery in and switch on. **13 short flashes, and the camera does not start: it listens.** If it starts normally, switch off, battery out, and again with the connector the other way round.
3. **`1-look`** with `--by-hand`, filming the lamp: `rescue/light.py <video>` reads the answer.
4. **`4-look-mark`**, the same.
5. The ones that write, only in a disaster.

To end, always: first the board out of the camera, then the battery out for some seconds, and `Ctrl+C` last.

| Lamp | Meaning |
|---|---|
| 13 short | it listens, and the signal made no sense: what the question should give |
| 1 long and 2 short | the key is not this camera's |
| 1 long and 3, 4 or 5 short | it arrived badly or cut: repeat |
| one short flash, then a long one and two groups that can be counted | our program answered: `light.py` translates it |

## What none of them repairs

- A physical fault of the memory.
- Damage to the boot loader or to the updater's own partition. Nothing here writes there. Sony's reinstallation does write the other processor's loader, at the very end, as every official update does.

## Where this comes from

[ILCE-7M4-RE](https://github.com/DavidBuchanan314/ILCE-7M4-RE) (the start over the cable, its signal and the chip's addresses), [zv-e10-toolkit](https://github.com/dino2048/zv-e10-toolkit) (the same signal on the chip before this one), [sony-a7m4-custom-firmware](https://github.com/Erlla/sony-a7m4-custom-firmware) (the format of Sony's update package), [sony-a6700-powerful](https://github.com/xyzhangxin/sony-a6700-powerful) (the same chip over USB-C). The rest was read in our own camera and in Sony's 2.02 package. No file of Sony's is here.
