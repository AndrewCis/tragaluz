# Origin and licences

This project is a derived work, distributed under the **GPL v3** (see [LICENSE](LICENSE)).

| From | What is used here | Version |
|---|---|---|
| [OpenGate Studio](https://github.com/jeromykovatana/opengate-studio), jeromykovatana. GPL v3 | the hardware layer of the resident program (copied by `tools/join_daemon.py`), the rules in `og_safety.c`, the base of the USB helpers | commit `ae40d824982fb847ad89943a8c10a04cb55e99b5` |
| ImweBa, *fx3a-open-gate* V8 | the original resident program that Studio's comes from | through OpenGate Studio |
| ArcaneLantern and contributors. GPL v3 | the 4224 × 2816 designs (sensor, planes, size, encoder, screen), the memory model and the USB transport | ZV-E1 kit, revision e52241a |
| Maximapple, for ArcaneLantern. GPL v3 | the hot pixel fix `ddxbase` (PR 49) and the 29.97p and 59.94p designs | copies in `upstream/` |
| OpenGate Studio (`hfr_fallback_zv_202`) and Maximapple (PR 62). GPL v3 | the idea of answering by the sensor's mode, the two places and the free room for it | the code, `src/og_by_mode.s`, is written anew |
| This project | 3840 × 2560 at 100p and at 95.904, the stored records of PAL (`designs/`), and the code that picks the hot pixel fix (`src/og_which_fix.s`) | made on top of the designs above |
| Mininoob (fx6-open-gate-test) | the idea of the seven large planes, as ArcaneLantern's design says | through ArcaneLantern |
| [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE), ma1co. MIT | the USB service protocol, in `transport/third_party/` | commit `a82f5baaa8e9c3d9f28f94699e860fb2e48cc8e0` |
| OpenGate Studio (`persistent/`). GPL v3 | the base of `installer.c` and `status.c`, and the idea of starting from `startBTCore.sh`; the start line and the order of the writes are new | same commit as above |
| [ILCE-7M4-RE](https://github.com/DavidBuchanan314/ILCE-7M4-RE), DavidBuchanan314, and [zv-e10-toolkit](https://github.com/dino2048/zv-e10-toolkit), dino2048 | facts: the times and the format of the signal, and the addresses of the chip, in `rescue/`. The code is written anew | as published in December 2026 |
| [sony-a7m4-custom-firmware](https://github.com/Erlla/sony-a7m4-custom-firmware), Erlla. GPL v3 | facts: the format of Sony's update package, with which we read the 2.02 one | as published in December 2026 |
| [sony-a6700-powerful](https://github.com/xyzhangxin/sony-a6700-powerful), xyzhangxin. GPL v3 | facts: that this same chip was recovered over USB-C, and with which pins | as published in December 2026 |

`Tragaluz-Setup.exe` and `Tragaluz.zip` also carry, unchanged and each with its licence: Python 3.12 (PSF licence, in `python/LICENSE.txt`), pyusb (BSD), libusb-package with libusb (Apache 2.0 and LGPL 2.1), importlib_resources (Apache 2.0), pycryptodomex (BSD and public domain) and [Zadig 2.9](https://github.com/pbatard/libwdi/releases/tag/v1.5.1), by Pete Batard (GPL v3).

It includes no Sony program or file. The installer needs one script of Sony's, and it is read from each owner's own camera: here there is a hole in its place. The tables hold the few factory values at the addresses that are changed, to recognise the firmware and to put them back.

Not related to Sony. `Sony`, `XAVC` and `ZV-E1` are names of their owners, used only to say what this works with.
