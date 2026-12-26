# Tragaluz

**3:2 open gate on the Sony ZV-E1, at every 4K rate from 24p to 100p. 4224 × 2816 up to 60p, 3840 × 2560 at 100p and in S&Q at 120. NTSC and PAL. Switched on and off with a button, and it stays on while you change the frame rate, the format or go to S&Q.**

Unofficial, and not related to Sony. *Tragaluz* is Spanish for skylight.

![The window of Tragaluz: temporary open gate, permanent open gate, or remove it](images/window.png)

## Get it

1. **[Download Tragaluz-Setup.exe](https://github.com/AndrewCis/tragaluz/releases/latest/download/Tragaluz-Setup.exe)** and open it. It is for Windows 11, 64 bits. Everything is inside: there is nothing else to download.
2. Windows may say that it protected your PC, because the program is not signed. Press **More info** and **Run anyway**.
3. The window opens by itself, and leaves a shortcut on your desktop. Your language is on the bottom line.
4. Set the camera's USB to **Mass Storage (MSC)**, put a card in, plug it in, and choose one of the two:

| | **Temporary open gate** | **Permanent open gate** |
|---|---|---|
| Where it goes | the camera's RAM | the camera's permanent memory |
| How long it lasts | until the battery comes out | until you remove it, also after battery changes |
| To put it in | a few minutes | about an hour: 27 small steps, and a rescue card |
| If it goes wrong | take the battery out for 10 seconds, and the camera is stock again | **the camera might not switch on again** |
| Tried on | the author's camera, since 18 December 2026, and [another owner's](https://github.com/AndrewCis/tragaluz/issues/1) | **one camera, once**, on 26 December 2026 |
| For whom | **everybody starts here** | whoever has used the other one, and has read [PERMANENT.md](PERMANENT.md) |

With both, the camera always starts in normal 16:9, and you switch open gate on with a button.

> **Experimental.** Made for the ZV-E1 with firmware **2.02**. The tests below are from one camera. On anything else it refuses to write. It may void your warranty. Use it at your own risk.

**Windows will ask for permission.** To talk to the camera, the window puts on it the USB driver that Windows already has. It asks each time you open the window, and it says Python, from an unknown publisher, because Tragaluz runs on it. It changes the camera's two USB devices, `054C 0E72` and `054C 0336`, and nothing else in your PC. While the window is open, the camera is not seen as a disk. When you close it, it is a disk again.

## Use it

![Blue: all is well. Orange: do not touch the camera. Red: leave it switched on, and read](images/lights.png)

The window asks for one thing at a time, sees when the camera is plugged in, and goes on by itself. **Blue: all is well. Orange: do not touch the camera. Red: leave it switched on, and read.** Whatever writes in the camera's permanent memory waits until you hold its button down.

After that, no cable and no computer:

1. In **photo** mode, wait 3 seconds, then hold **C1** for about two seconds.
2. About 4 seconds after you began to press, the red lamp blinks twice and the screen says `OPEN GATE 4224`.
3. Turn to **movie** and record.
4. To go back: photo mode, hold C1 again. The screen says `NORMAL 16:9`.

## Questions

**What if I switch the camera on in movie or in S&Q?** Nothing special: it starts in normal 16:9. In those two modes C1 does not switch open gate on, it only hides or shows the temperatures. Go to photo and hold C1 there.

**And if open gate was on when I switched the camera off?** In photo mode it cleans itself up in about 3 seconds, and you hold C1 again. If you switch it on in movie or S&Q, the lamp blinks and the screen says `NO REC - FOTO MODE`: do not record. Turn to photo, wait 5 seconds, and hold C1.

**What if the camera restarts because of some error?** It comes back in normal 16:9, and the clip that was being recorded may be lost. With the temporary one, load it again. With the permanent one, wait half a minute until the two temperatures show, and hold C1 again. If the camera restarts within the first minute after it starts, or within 20 seconds of holding C1, twice in a row, the program takes itself out of the camera. On a real camera that has not happened: it is tested in the simulated one.

**How do I take it out?** The temporary one: unplug the cable, and take the battery out for 10 seconds. The permanent one: "Remove open gate" in the window.

**Where is it in my PC?** In the folder `Tragaluz`, inside your user folder. A newer Tragaluz-Setup.exe goes on top. To take it off the PC, delete the folder and the shortcut, **but not while the permanent one is in your camera**: what is in `reports` is needed to remove it. Do not share that folder: it has things of your own camera.

**Has it been tried?** The method has, on a real ZV-E1, and it worked: open gate was loaded in RAM, and later installed for good, with these same programs and these same steps. It is installed and running on that camera now. **What is new is the window**: it runs those steps for you, so that you do not have to type commands. With the real camera, the window has done the check, with the USB driver of Windows, and that worked too. Loading and installing from the window have been done with the simulated camera. Removing: the uninstaller has run on the real camera before the program went in; taking out an installed one has only been done with the simulated camera. All of this is one camera and one PC. An earlier version, loaded in RAM without the window, has also recorded on [another owner's ZV-E1](https://github.com/AndrewCis/tragaluz/issues/1). [The tables are below](#what-has-been-tested-and-what-has-not).

**Who wrote the translations?** An AI model, and no native speaker has reviewed them. Corrections are welcome, in `window/texts/`.

## What it does

The screen also shows two temperatures, in photo and in movie: `S`, the image sensor, and `C`, the hottest point of the body. They are read once a second and never go into the clips. White is cool, then yellow, then orange. In **movie** mode, hold C1 for a second and a half to hide them, and again to bring them back.

The program sees by itself whether the camera is set to NTSC or to PAL. With open gate on:

| | In the camera's menu | What you get |
|---|---|---|
| NTSC | 4K at 23.98p, 29.97p or 59.94p; XAVC S, XAVC HS or XAVC S-I | 4224 × 2816 |
| NTSC | S&Q, capture at 60 | 4224 × 2816 slow motion |
| NTSC | S&Q, capture at 120 | **3840 × 2560 at 95.904 frames a second**: four times slower in a 24p file, not five |
| NTSC | 4K 120p movie, Full HD | normal 16:9 |
| PAL | 4K at 25p or 50p | 4224 × 2816 |
| PAL | S&Q, capture at 50 | 4224 × 2816 slow motion |
| PAL | 4K at 100p | **3840 × 2560** |
| PAL | S&Q, capture at 100 | **3840 × 2560** slow motion |
| PAL | Full HD | normal 16:9 |
| Both | **S&Q, capture at 24, 25 or 30** | **do not use it:** at 30 the file comes out purple and cut, and the other two were not tried. The screen says `NO GRABES: PON SQ 60` (or `PON SQ 50`): "do not record, set S&Q to 60" |

When you go from one size to another, the camera goes to photo mode and back by itself, for about two seconds, and then the screen says which size it is. **Wait for that text before you record.**

Why 4K 120p movie stays in 16:9: the sensor cannot read 2560 rows 120 times a second. At 95.904 it can, but a movie file would say 120 and the sound would drift. S&Q has no sound.

It also gives a half press of the shutter button by itself after each of those changes, when you go from photo to movie, and from S&Q to movie. Without it the live view may come out with washed-out colours and a black strip at the bottom. If you still see that, half-press the shutter.

| | |
|---|---|
| Bit rate | up to about 300 Mbps at 23.98p, 25p and 29.97p, and the menu's own everywhere else: see [Bit rate](#bit-rate) |
| Gyro data | complete, 2,000 samples per second; Gyroflow opens the clips |
| Shutter at 59.94p | 1/60 or faster. With 1/50 the camera gives each picture twice |
| Hot pixels | Maximapple's `ddxbase` fix is included, in one form for each size: 0 fixed hot pixels in the 8 clips checked at 4224 × 2816 and ISO 640. At ISO 12800 some remain, as in stock 16:9 |
| Switching the camera off | open gate goes off and the program stays loaded: hold C1 again |
| Taking the battery out | everything is gone. Load it again over USB |
| Pixel Mapping, in the camera's menu | it restarts the camera, so everything is gone too: load it again. Worth doing when a new hot pixel shows up, because the fix uses the camera's own list. On the author's camera it added 7, and one that had been showing in the clips, in 3:2 and in 16:9, was no longer there |

### Bit rate

Only movie at 23.98p, 25p and 29.97p gets more than the menu says. Everything else records at the menu's own bit rate.

| In the camera's menu | Open gate records at about |
|---|---|
| 23.98p, 25p or 29.97p, XAVC S or XAVC HS, any setting of 100M or more | **300 Mbps** |
| The same, settings below 100M | the menu's: 50M gives 50 |
| 50p or 59.94p, XAVC S 200M | 200 |
| 59.94p, XAVC HS 100M | 100 |
| 59.94p, XAVC S-I | 600 (571 measured). At 23.98p and 29.97p it should be the menu's 240 and 300: not tested |
| 100p, XAVC S | 280 |
| S&Q, XAVC S 60M | 60 |

- 4224 × 2816 has 43 % more pixels than 4K, so at the same bit rate each pixel gets 30 % fewer bits. At 23.98p, 25p and 29.97p, use a setting of 100M or more.
- At 300 Mbps and above, use a V90 card. The camera's menu and its remaining time still go by the menu's setting: at 300 Mbps the card fills up to three times faster than the camera says.
- In XAVC S and XAVC HS, S&Q has only been recorded with the menu at 50M or 60M.

## What has been tested, and what has not

Everything runs from RAM, and everything in these two tables was done that way on a real ZV-E1. One owner, one camera. The clips were decoded from start to end and looked at frame by frame.

**This version, 25 December 2026: 15 clips, all clean. No restart and no failure in its log.**

| | |
|---|---|
| NTSC, 4224 × 2816 | movie at 23.98p and 59.94p; S&Q at 60 in a 24p file |
| NTSC, 3840 × 2560 | S&Q at 120 (95.904) in a 24p file |
| NTSC, stepping aside | movie at 4K 119.88p, normal 16:9 |
| PAL, 4224 × 2816 | movie at 25p and 50p; S&Q at 50 in a 25p file |
| PAL, 3840 × 2560 | movie at 100p; S&Q at 100 in a 25p file |
| From one size to another by itself | 11 of 11 times, 2.1 to 2.4 seconds each |
| Switching on with C1 | 1.7 s in NTSC and 2.1 s in PAL, once the button has been held |
| Longest clip | 28 seconds, at 100p |
| `1-check`, `2-load` and `3-status`, from a fresh download of this repository | all three worked, one after the other, with the camera set to NTSC, and open gate came on. Copies older than commit 99fab62, of 25 December 2026, lack two files and stop before they reach the camera: download it again |

**The versions before it, 18 to 25 December 2026.** At 24, 30 and 60p this one writes the same values as they did, but these tests have not been repeated with it.

| | |
|---|---|
| Movie at 4224 × 2816, 29.97p | XAVC S |
| XAVC HS and XAVC S-I | XAVC HS at 23.98p and 59.94p, and XAVC S-I at 59.94p; S&Q at 60 in both |
| S&Q at 60 in files of 30p and 60p | yes |
| Longest takes | 59.94p: 5 min 16 s, no frame lost, sensor at 56 °C. 100p: 5 min 2 s, no frame lost. **At 100p the sensor reached 66.5 °C and the body 73.8 °C, and both were still going up** |
| Stepping aside for Full HD | at 23.98p |
| Hot pixels | 0 fixed ones in the 8 clips checked at ISO 640 |
| Camera switched off with the program loaded | 5 hours, and a night of about 11 hours |

**Another owner's ZV-E1, 25 December 2026.** [LK-Filmmaker reports](https://github.com/AndrewCis/tragaluz/issues/1) that an earlier version, loaded in RAM, passed the check and recorded in XAVC S and XAVC HS at 30p and 60p, and in XAVC S-I at 60p. Those files have not been looked at here.

| Not tested, or not working | |
|---|---|
| Camera held upright (portrait) | The temperatures on the screen come out broken. Seen on both cameras, and not fixed yet. They are never in the clips: in movie mode, hold C1 for a second and a half to hide them |
| S&Q with capture at 24, 25 or 30 | **Do not use it.** At 30 the file is purple and cut |
| Days of use; takes longer than 5 minutes; the temperature at which the camera shuts down | Not known. The colours of the temperatures are not a warning |
| PAL in XAVC HS and XAVC S-I; Full HD in PAL; S&Q at 120 in files of 30p and 60p | Not tested |
| Movie in XAVC S-I at 23.98p and 29.97p | Not tested |
| S&Q in XAVC S or XAVC HS with the menu at 100M or more | Not tested. Use 50M or 60M |
| HDMI monitor with open gate on | Not tested |

On the computer, the real ARM64 files run instruction by instruction against a simulated camera, with failed reads and writes at every step, card changes, power cuts and random use.

The simulated camera was written by the same people who wrote the program. If we misunderstood the real camera, the tests share the mistake.

## Without the installer

The camera needs the same: firmware **2.02**, NTSC or PAL, battery at 50 % or more, a card inside, and USB set to **Mass Storage (MSC)**.

- `Tragaluz.zip`, in the [same place](https://github.com/AndrewCis/tragaluz/releases/latest), has the very same files: unpack it and open `Tragaluz.cmd`.
- With a copy of this repository, you need Python 3.12 and these two lines. Then open `Tragaluz.cmd`, or go on by hand.
- By hand, open `0-usb.cmd` first and leave it open: it puts the USB driver on the camera, and takes it off when you finish. If you already had the `libusb-win32` driver from [Zadig](https://zadig.akeo.ie), it still works, and you do not need this.

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### By hand

If another version is loaded, or you have used another open gate tool, take the battery out for 10 seconds first, **with the USB cable unplugged**: with it in, the camera may stay powered and keep everything. Unplug the cable and plug it back in between steps.

1. **Check** (reads only): `1-check.cmd` must say `COMPAT=YES` and `DONE`. If it does not, stop there and open an issue. If open gate is already running, this stops it until the battery has been out for 10 seconds, also when it is installed.
2. **Load into RAM**: `2-load.cmd` must say `DONE`.
3. Unplug, go to photo mode, wait 5 seconds and hold C1.
4. **Status** (reads only, optional): `3-status.cmd` saves a report of what the program did.

To remove it: unplug the USB cable and take the battery out for 10 seconds.

### Before you shoot

- Wait for the message on the screen before you press record. After a change from one size to another it takes up to 10 seconds: the program waits until you leave the menu alone, and the camera goes to photo mode and back by itself.
- After you change the camera from NTSC to PAL, or back, take the battery out and load the program again: going on without that has only been tried in the simulated camera.
- At 100p and in S&Q at 100 or 120, keep an eye on the temperatures.
- SteadyShot **Off** or **Standard**, never Active. For Gyroflow, Off.
- Off: proxy recording, Super 35, Auto Framing, Clear Image Zoom and the power-save timer.
- Leave C1 without a function in the camera's menu, for photo and for movie.
- Look at the clips on a computer. Opening playback in the camera with open gate on was tried a few times and did no harm.

### What the camera tells you

| | |
|---|---|
| two blinks, `OPEN GATE 4224` | open gate is on, 4224 × 2816 |
| two blinks, `OPEN GATE 2560 96` or `OPEN GATE 2560 100` | open gate is on, 3840 × 2560 |
| one long blink, `NORMAL 16:9` | the picture is Sony's |
| a blink every 3 seconds in movie | the picture is only half changed: go to photo mode, wait until it cleans itself up, then hold C1 again |
| five quick blinks, `NO REC - FOTO MODE` | it could not change over: do not record, go to photo mode |
| three quick blinks, `FOTO MODE` or `SAL DE FOTO + REGRESA` | turn the dial yourself, to photo and back or out of photo and back, before you record |
| `NO GRABES: PON SQ 60` or `PON SQ 50` | do not record at this S&Q rate: set the capture to 60, or to 50 in PAL |
| `BATERIA OUT 10 S` | take the battery out for 10 seconds |

## How it stays safe

- It never turns open gate on by itself after a start. Only the button does.
- Before every change it checks all the memory it is going to touch. If one byte is not what it expects, it writes nothing.
- If something fails half way, it puts back everything it wrote.
- What belongs to the sensor, the clock and the memory is changed in photo mode only. The encoder's side, which has one form for each size, is changed as soon as the sensor changes rate, which it does before a recording and not during it. If you press record in that very moment, the program finishes the change at once or leaves everything as it was; that moment has only been tried in the simulated camera. After a change of size the camera has to build its picture again, so the program sends the mode dial's own message, photo and then movie. If the camera does not follow, the screen says `FOTO MODE`: turn the dial to photo and back yourself.
- The clock of 95.904 is put in only for S&Q, in photo mode, while the camera is not using it, and taken out the same way.
- The temperatures are a second process of the same program. It only reads them, paints only its own letters, and ends when the program ends. If it fails, open gate works the same.
- `1-check`, `2-load` and `3-status` leave nothing in the camera's permanent memory. The USB loader puts one temporary file in the camera's service folder and deletes it at once.
- Those three first run the whole exchange against a simulated camera, and they can only send the three files in `dist/t300/`, checked by SHA-256.

## The permanent version

The window, or `permanent.cmd` by hand, can put this same program in the camera's permanent memory, so that it is there after every battery change. **It has been installed on one real camera, the author's, on 26 December 2026.** It went well there, and there is no more use behind it than that. If it goes wrong on yours, it might not switch on again. Everything above works without it.

It goes in small steps, each one checked, and the first ones only read. It needs a rescue card, and it uses Sony's own updater as the way back if the power goes. Read [PERMANENT.md](PERMANENT.md) and [RECOVERY.md](RECOVERY.md) first. Reviews are very welcome.

## Build it yourself

```
.venv\Scripts\python -X utf8 tools\build.py --check
```

builds everything from source and says whether the result is byte for byte what is in `dist/`. `tests\all.py` runs the tests. With your own camera's script (`.\permanent.cmd look`, which only reads), `tools\build.py --script reports\installer\startBTCore.sh` also builds the completed files of the installer.

| | |
|---|---|
| `src/daemon_parts.c` | the program that stays in memory: button, screen, lamp, following the sensor, temperatures |
| `src/og_engine.c` | applies and undoes the changes, all or nothing |
| `src/og_rules.c`, `src/og_safety.c` | when it may write, and when it has to stop |
| `src/ramhelper.c`, `src/status_ram.c` | what is sent over USB |
| `src/installer.c`, `src/status.c`, `src/belt.c`, `src/mend.c`, `src/rescue_copy.c`, `tools/permanent.py` | the permanent installer and its ways back ([PERMANENT.md](PERMANENT.md)) |
| `rescue/` | the signal and the program for a camera that does not switch on ([RECOVERY.md](RECOVERY.md)) |
| `window/driver.py`, `0-usb.cmd` | puts Windows' own USB driver on the camera, and takes it off |
| `setup/` | `make.py` makes `Tragaluz-Setup.exe` and `Tragaluz.zip`, with `Setup.cs`. `tests/test_setup.py` tries them |
| `window/`, `Tragaluz.cmd` | the window: `plan.py` says what comes next, `flow.py` what is seen, `tragaluz.py` draws it. `tests/pretend.py` opens it with a camera that is not there |
| `tools/gen_4224.py` | makes the tables of changes, and refuses unless the published designs, their headers and the compiled helpers all agree |
| `tools/gen_all.py` | puts together the tables of the three sets, and says of each place when it changes |
| `designs/` | our own designs for the sensor: 3840 × 2560 at 100p and at 95.904, and the stored records of PAL. Only the bytes that are changed; no other reading of the camera |
| `upstream/` | the published designs it starts from |

## Help wanted

- Someone who speaks one of the languages of the window, to read its texts.
- Another ZV-E1 on 2.02 to run step 1 and send the report, in NTSC or in PAL.
- Long takes at 100p, and in S&Q at 100 and 120.
- Reading the installer with a critical eye, before anyone runs it.
- Why S&Q with capture at 30 comes out purple.
- At which temperature the camera shuts down: if yours does, tell us the last `S` and `C` you saw.

In an issue, include the report that each step saves in `reports/`. Read it before you post it: it lists memory addresses, times and the buttons you pressed, and it should not hold anything personal.

## Credits

This is a derived work. It would not exist without:

| | What comes from there |
|---|---|
| [OpenGate Studio](https://github.com/jeromykovatana/opengate-studio) (jeromykovatana) | the resident program it starts from, its hardware layer and safety rules, the XAVC S-I design, and how the a6700 keeps its temperatures, which led to the table in this camera |
| [ImweBa/fx3a-open-gate](https://github.com/ImweBa/fx3a-open-gate) | the original idea of a resident program switched with C1 |
| [ArcaneLantern](https://github.com/ArcaneLantern/zve1-open-gate-test) and contributors | the 4224 × 2816 design, in NTSC and in PAL at 25p, the memory model and the USB transport |
| Maximapple | the hot pixel fix ([PR 49](https://github.com/ArcaneLantern/zve1-open-gate-test/pull/49)) and the 30p and 60p designs |
| Mininoob | the seven large planes idea, through ArcaneLantern |
| [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) (ma1co) | the USB service protocol |
| [ILCE-7M4-RE](https://github.com/DavidBuchanan314/ILCE-7M4-RE) (DavidBuchanan314), [zv-e10-toolkit](https://github.com/dino2048/zv-e10-toolkit) (dino2048), [sony-a7m4-custom-firmware](https://github.com/Erlla/sony-a7m4-custom-firmware) (Erlla) and [sony-a6700-powerful](https://github.com/xyzhangxin/sony-a6700-powerful) (xyzhangxin) | how this chip starts over the cable, the format of Sony's update package, and what is known about recovering these cameras |

Written by Juan Cisneros with the help of AI models, which also reviewed the code. No human expert has reviewed it yet.

## License

GPL v3. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
