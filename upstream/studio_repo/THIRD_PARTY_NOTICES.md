# Third-Party Notices, Licensing & Legal Disclaimers

## 1. OpenGate Studio License & Source Code Availability

**OpenGate Studio** (including the macOS SwiftUI application, Python CLI tools, Android USB-OTG companion runtime, build scripts, and all compiled helper binaries in `kits/*/*.so`) is licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**.

See [`LICENSE`](LICENSE) for the complete license text.

- **Corresponding Source Code:** The complete corresponding source code (including `src/`, `designs/`, `cli/`, `macos/`, `android/`, and `scripts/`) is available at:
  `https://github.com/jeromykovatana/opengate-studio`
- **Clean-Room & Volatile RAM Policy:** Zero proprietary Sony firmware binaries, `.DAT` updaters, `.bin` firmware images, `.elf` dumps, decrypted Sony shared objects, or firmware decryption keys are included in or distributed with this software. All runtime helpers execute strictly in volatile camera RAM (`/tmp/jiritsu/`).

---

## 2. Trademark & Non-Affiliation Notice

OpenGate Studio is an independent open-source project and is **not affiliated with, endorsed by, sponsored by, or authorized by Sony Group Corporation**.

`Sony`, `Alpha`, `Cinema Line`, `ILCE`, `ILME`, `FX3`, `FX3A`, `a7S`, `a7C`, `a7 IV`, `ZV-E1`, `ZV-E10`, `BIONZ XR`, `XAVC`, and `Catalyst Browse` are trademarks or registered trademarks of Sony Group Corporation, used strictly for nominative compatibility identification.

---

## 3. No Warranty & Assumption of Hardware Risk

THIS SOFTWARE IS PROVIDED **"AS IS"**, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, AND NON-INFRINGEMENT.

- Entering USB service mode and modifying volatile camera RAM is **not authorized by Sony** and is performed **strictly at the camera owner's sole risk**.
- Using third-party service-mode software **may affect Sony's manufacturer warranty coverage**.
- The authors and contributors assume **no liability** for camera crashes, overheating, battery depletion, memory card errors, corrupted recordings, or lost production footage. Always validate on non-critical shoots first and verify frame-rate constraints (`24p` / `25p` / `30p` only on supported 12.1MP bodies).

---

## 4. Third-Party Open-Source Components

### A. Sony-PMCA-RE (MIT License)

Files vendored under `transport/third_party/sony-pmca-re/` (SHA-256 pinned in `transport/third_party/sony-pmca-re/PINNED.json`) are derived from [`ma1co/Sony-PMCA-RE`](https://github.com/ma1co/Sony-PMCA-RE):

```text
The MIT License (MIT)

Copyright (c) 2015 ma1co

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### B. python-sha1 (MIT License)

`transport/third_party/sony-pmca-re/pmca/usb/crypto.py` incorporates a pure-Python SHA-1 implementation from [`ajalt/python-sha1`](https://github.com/ajalt/python-sha1) (MIT License).

### C. Himpq/Pilot (GNU GPL v3)

`src/pilot/` contains derived source from [`Himpq/Pilot`](https://github.com/Himpq/Pilot), upstream revision `f12b37742c3efa5a908d95ca34b64f5e5dcebe15`, licensed under **GNU GPL v3**. The upstream license is preserved at `src/pilot/modules/pilot_canvas/LICENSE`.

The Studio prototype keeps only the runtime canvas/module code and adds ZV-E1-specific relocation mappings, fail-closed DISP guards, and read-only OPD discovery. Pilot's persistent AP/CP installers, firmware flashing commands, bootstrap image patches, and `nflasha5`/WBI write paths are **not included or used**. All prototype camera changes remain volatile-RAM-only.

### D. Opt-In Persistent V8 Architecture (`persistent/`)

Files under `persistent/` (opt-in `cli/studio_cli.py persistent`, licensed under **GNU GPL v3**) adapt:

- [`ImweBa/fx3a-open-gate`](https://github.com/ImweBa/fx3a-open-gate) (GNU GPL v3): persistent userspace daemon pattern, exact-length in-place `/usr/bin/startBTCore.sh` boot hook, `C1` long-press toggle, installer/uninstaller structure, and Rules A–E anti-brick spine (`og_safety.c`).
- [`ArcaneLantern/fx3-open-gate-test`](https://github.com/ArcaneLantern/fx3-open-gate-test) and [`ArcaneLantern/zve1-open-gate-test`](https://github.com/ArcaneLantern/zve1-open-gate-test) (GNU GPL v3): FX3 `7.02` & ZV-E1 `2.02` offset tables, DMM raw write buffer resizing logic, L5 stored-record handling, and CT6 transport helpers.
- **Factory recovery bytes notice:** `persistent/*/build/og_bt_stock.h` (and `libJit_*_uninstall.so`) embed Sony's unmodified stock `/usr/bin/startBTCore.sh` script (`503 B` for FX3 `7.02`, `1,475 B` for ZV-E1 `2.02`) solely so `uninstall` can restore exact factory files in-place even after a camera Settings Reset wipes `/setting`. Those original factory script bytes remain Sony's property.

### D. Maximapple — `ddxbase` Open-Gate Dead/Hot-Pixel Fix (GNU GPL v3)

The `ddxbase` modular pack (`designs/ddxbase_*.json`, `src/ddxbase/`, and `libJit_*_{U16,U17,W16,W17}.so`) integrates the root-cause analysis, atomic 2-step Thumb-2 BASE (`0x8000`) defect-table redirect design (including the FX30 sub-quad `-(x_off & 3)` shifter and IMX510 `4224x2816` `+8`-row `rect.y_off` fix), and hardware A/B proofs on ZV-E1 `2.02` (`zve1#34`, `zve1#49`) and FX30 `6.01` (`fx30#35`, `fx30#46`) contributed by **Maximapple** (`jeromykovatana/opengate-studio#10`; upstream PRs `zve1#34`/`#49`, `fx3#24`, `a7siii#14`, `a7iv#20`, `fx30#35`) under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. All changes execute strictly in volatile coprocessor RAM.
