# Tragaluz

**Full 3:2 open gate, 4224 × 2816, on the Sony ZV-E1. Switched on and off with a button. Change the frame rate, the format or go to S&Q without switching it off.**

It runs from the camera's RAM: take the battery out and the camera is stock again. *Tragaluz* is Spanish for skylight.

> **Experimental.** Tested on one camera: a ZV-E1 with firmware 2.02, NTSC. Unofficial, not related to Sony. It may void your warranty. Use it at your own risk.

## What it does

You load it over USB once. After that, no cable and no computer:

1. In **photo** mode, wait 3 seconds, then hold **C1** for about two seconds.
2. About 10 seconds later the red lamp blinks twice and the screen says `OPEN GATE 4224`.
3. Turn to **movie** and record.
4. To go back: photo mode, hold C1 again. The screen says `NORMAL 16:9`.

The screen also shows two temperatures, in photo and in movie: `S`, the image sensor, and `C`, the hottest point of the body. They are read once a second and never go into the clips. White is cool, then yellow, then orange. In **movie** mode, hold C1 for a second and a half to hide them, and again to bring them back.

With open gate on:

| In the camera's menu | What you get |
|---|---|
| 4K at 23.98p, 29.97p or 59.94p; XAVC S, XAVC HS or XAVC S-I | 4224 × 2816 |
| S&Q, capture at 60, file at 24p, 30p or 60p | 4224 × 2816 slow motion |
| 4K 120p, Full HD, S&Q with capture at 120 | the program steps aside by itself. The camera goes to photo mode and back for about two seconds, then one long blink and `NORMAL 16:9`: a normal 16:9 recording. When you come back it does the same, with two blinks and `OPEN GATE 4224`. **Wait for that text before you record** |
| **S&Q with capture at 30** | **do not use it:** the file comes out purple and cut |
| S&Q with capture at 100 | not tested |

It also gives a half press of the shutter button by itself when you go from photo to movie, and from S&Q to movie. Without it the live view may come out with washed-out colours and a black strip at the bottom. If you still see that, half-press the shutter.

| | |
|---|---|
| Bit rate | With the menu at 100M, 23.98p and 29.97p record at about 300 Mbps, so use a V90 card. 59.94p keeps Sony's 200 Mbps in XAVC S. XAVC S-I keeps the menu's figure |
| Gyro data | complete, 2,000 samples per second; Gyroflow opens the clips |
| Shutter at 59.94p | 1/60 or faster. With 1/50 the camera gives each picture twice |
| Hot pixels | Maximapple's `ddxbase` fix is included: 0 fixed hot pixels in the 8 clips checked at ISO 640. At ISO 12800 some remain, as in stock 16:9 |
| Switching the camera off | open gate goes off and the program stays loaded: hold C1 again |
| Taking the battery out | everything is gone. Load it again over USB |

## What has been tested, and what has not

**Everything runs from RAM, and everything in this table was done that way on a real ZV-E1, from 18 to 22 December 2026.** Only the last change has not been on a camera yet: see below the table. One owner, one camera. The program grew during those days, so not every row was repeated with the latest version. The clips were decoded from start to end: no errors, no bands, no repeated frames.

| On a real camera | |
|---|---|
| Movie at 4224 × 2816, 23.98p | XAVC S and XAVC HS, 4:2:2 and 4:2:0 |
| Movie at 4224 × 2816, 29.97p | XAVC S |
| Movie at 4224 × 2816, 59.94p | XAVC S, XAVC HS and XAVC S-I. Longest take 5 min 16 s, no frame lost, sensor at 56 °C at the end |
| S&Q at 4224 × 2816, capture at 60 | XAVC S, XAVC HS and XAVC S-I, with files at 24p, 30p and 60p |
| Changing rate, format and S&Q without switching open gate off | Yes, one after the other |
| Stepping aside by itself, and coming back | 4K at 119.88p, Full HD at 23.98p, and S&Q with capture at 120 |
| The half press by itself | From photo to movie, and from S&Q to movie |
| Hot pixels | 0 fixed ones in the 8 clips checked at ISO 640 |
| Switching the camera off with open gate on | It comes back in stock 16:9, and C1 works again |
| Camera switched off with the program loaded | Two times: 5 hours, and a night of about 11 hours |
| The two temperatures on the screen | Yes, as a separate program next to this one, with open gate on. In 36 minutes of readings, up to 61.5 °C in the sensor and 65.7 °C in the body, and the camera did not shut down |

**The last change, not on a camera yet:** those temperatures are now inside the program. Two things have only been seen on the computer: that they start by themselves, and that C1 hides them in movie mode. Open gate itself did not change. If you want the version from before, the one that was on the camera, it is [here](https://github.com/AndrewCis/tragaluz/tree/7e44efb231cb).

| Not tested, or not working | |
|---|---|
| S&Q with capture at 30 | **Does not work:** purple and cut |
| Movie in XAVC S-I at 23.98p and 29.97p; S&Q with capture at 100 | Not tested |
| Takes longer than 5 minutes; the temperature at which the camera shuts down | Not known. The colours of the temperatures are not a warning |
| HDMI monitor with open gate on | Not tested |
| PAL (25p, 50p) | **Not supported:** set the camera to NTSC |

On the computer, the real ARM64 files run instruction by instruction against a simulated camera, with failed reads and writes at every step, card changes, power cuts and random use.

The simulated camera was written by the same people who wrote the program. If we misunderstood the real camera, the tests share the mistake.

## Requirements

- A ZV-E1 with firmware **2.02**, set to NTSC, battery at 50 % or more, and a card inside. On anything else it refuses to write.
- Windows 11 with Python 3.12 (the only system tested), and the `libusb-win32` driver for the camera's two USB modes (`054C:0E72` and `054C:0336`), installed with [Zadig](https://zadig.akeo.ie).
- USB connection set to **Mass Storage (MSC)**.

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Use

Unplug the cable and plug it back in between steps.

1. **Check** (reads only): `1-check.cmd` must say `COMPAT=YES` and `DONE`. If it does not, stop there and open an issue.
2. **Load into RAM**: `2-load.cmd` must say `DONE`.
3. Unplug, go to photo mode, wait 5 seconds and hold C1.
4. **Status** (reads only, optional): `3-status.cmd` saves a report of what the program did.

To remove it: take the battery out for 10 seconds.

### Before you shoot

- Wait for the message on the screen before you press record. After a change between open gate's rates and the others it takes up to 10 seconds: the program waits until you leave the menu alone, and the camera goes to photo mode and back by itself.
- SteadyShot **Off** or **Standard**, never Active. For Gyroflow, Off.
- Off: proxy recording, Super 35, Auto Framing, Clear Image Zoom and the power-save timer.
- Leave C1 without a function in the camera's menu, for photo and for movie.
- Do not play the open gate clips back in the camera. Use a computer.

### What the camera tells you

| | |
|---|---|
| two blinks, `OPEN GATE 4224` | open gate is on |
| one long blink, `NORMAL 16:9` | the picture is Sony's |
| a blink every 3 seconds in movie | the picture is only half changed: go to photo mode, wait until it cleans itself up, then hold C1 again |
| five quick blinks, `NO REC - FOTO MODE` | it could not change over: do not record, go to photo mode |
| three quick blinks, `FOTO MODE` | turn the dial to photo and back yourself before you record |
| `BATERIA OUT 10 S` | take the battery out for 10 seconds |

## How it stays safe

- It never turns open gate on by itself after a start. Only the button does.
- Before every change it checks all the memory it is going to touch. If one byte is not what it expects, it writes nothing.
- If something fails half way, it puts back everything it wrote.
- The picture is changed in photo mode only. The one exception is stepping aside for 120p and Full HD: 634 values of the encoder's side and the focus frames, and none of them while you are recording. The picture size is not one of them: a small piece of code answers with the right one at the moment the camera asks. The camera asks again when it comes from photo mode, so the program sends the mode dial's own message, photo and then movie. If the camera does not follow, the screen says `FOTO MODE`: turn the dial to photo and back yourself.
- The temperatures are a second process of the same program. It only reads them, paints only its own letters, and ends when the program ends. If it fails, open gate works the same.
- It leaves nothing in the camera's permanent memory. The USB loader puts one temporary file in the camera's service folder and deletes it at once.
- The loader first runs the whole exchange against a simulated camera, and it can only send the three files in `dist/`, checked by SHA-256.

There is no permanent version here. One exists and passes the same tests on the computer, but it has never been installed on a real camera, and there is no confirmed way to recover a ZV-E1 that does not start.

## Build it yourself

```
.venv\Scripts\python -X utf8 tools\build.py --check
```

builds everything from source and says whether the result is byte for byte what is in `dist/`. `tests\all.py` runs the tests.

| | |
|---|---|
| `src/daemon_parts.c` | the program that stays in memory: button, screen, lamp, following the sensor, temperatures |
| `src/og_engine.c` | applies and undoes the changes, all or nothing |
| `src/og_rules.c`, `src/og_safety.c` | when it may write, and when it has to stop |
| `src/ramhelper.c`, `src/status_ram.c` | what is sent over USB |
| `tools/gen_4224.py` | makes the tables of changes, and refuses unless the published designs, their headers and the compiled helpers all agree |
| `upstream/` | the published designs it starts from |

## Help wanted

- Another NTSC ZV-E1 on 2.02 to run step 1 and send the report.
- PAL.
- Why S&Q with capture at 30 comes out purple.
- At which temperature the camera shuts down: if yours does, tell us the last `S` and `C` you saw.

In an issue, include the report that each step saves in `reports/`. Read it before you post it: it lists memory addresses, times and the buttons you pressed, and it should not hold anything personal.

## Credits

This is a derived work. It would not exist without:

| | What comes from there |
|---|---|
| [OpenGate Studio](https://github.com/jeromykovatana/opengate-studio) (jeromykovatana) | the resident program it starts from, its hardware layer and safety rules, the XAVC S-I design, and how the a6700 keeps its temperatures, which led to the table in this camera |
| [ImweBa/fx3a-open-gate](https://github.com/ImweBa/fx3a-open-gate) | the original idea of a resident program switched with C1 |
| [ArcaneLantern](https://github.com/ArcaneLantern/zve1-open-gate-test) and contributors | the 4224 × 2816 design, the memory model and the USB transport |
| Maximapple | the hot pixel fix ([PR 49](https://github.com/ArcaneLantern/zve1-open-gate-test/pull/49)) and the 30p and 60p designs |
| Mininoob | the seven large planes idea, through ArcaneLantern |
| [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) (ma1co) | the USB service protocol |

Written by Juan Cisneros with the help of AI models, which also reviewed the code. No human expert has reviewed it yet.

## License

GPL v3. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
