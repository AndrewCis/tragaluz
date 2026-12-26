# SPDX-License-Identifier: GPL-3.0-or-later
"""Does this card serve for Sony's updater to reinstall firmware 2.02 on a ZV-E1? Only reads.

    rescue_card.py D:            the card, in a card reader
    rescue_card.py <file>        a BODYDATA.DAT, before it is copied

The file is the one that Sony offers for the ZV-E1 on its support page. Here it is checked, byte for byte, that it is that one."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

LENGTH = 1_060_230_584
SHA = "a8775ce13a66881b93374f06d5f66331c0179c4c71a165dc894641bfdc4d2f05"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit(__doc__)
    p = Path(f"{argv[0][0]}:\\" if len(argv[0].rstrip(":\\/")) == 1 else argv[0])
    f = p / "BODYDATA.DAT" if p.is_dir() else p
    if not f.is_file():
        print(f"IT DOES NOT SERVE: there is no BODYDATA.DAT in {p}. It goes in the root of the card, outside every folder.")
        return 1
    if (n := f.stat().st_size) != LENGTH:
        print(f"IT DOES NOT SERVE: it has {n:,} bytes and has to have {LENGTH:,}. Either it is not whole, or it is of another version or another camera.")
        return 1
    h = hashlib.sha256()
    with f.open("rb") as g:
        while b := g.read(1 << 22):
            h.update(b)
    if h.hexdigest() != SHA:
        print("IT DOES NOT SERVE: the size is right, but the contents are not those of Sony's file. Copy it again.")
        return 1
    print("IT SERVES. It is Sony's firmware 2.02 for the ZV-E1, whole." + (" It is in the root of the card, where the updater looks for it." if p.is_dir() else " Copy it to the root of the card, outside every folder."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
