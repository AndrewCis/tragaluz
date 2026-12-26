# SPDX-License-Identifier: GPL-3.0-or-later
"""Gets this folder ready to talk to the camera: .venv, with the four components of requirements.txt that are for the camera. The window runs it when they are missing."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def wanted() -> list[str]:
    """The first part of requirements.txt. The rest is to build and to run the tests."""
    out = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf8").splitlines():
        if line.startswith("# to build"):
            break
        if line.strip() and not line.startswith("#"):
            out.append(line.strip())
    return out


def main() -> int:
    python = ROOT / ".venv/Scripts/python.exe"
    todo = [] if python.is_file() else [[sys.executable, "-I", "-m", "venv", str(ROOT / ".venv")]]
    if not todo and not (ROOT / ".venv/Lib/site-packages/pip").is_dir():              # an environment that was made without pip
        todo.append([str(python), "-I", "-m", "ensurepip"])
    todo.append([str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check", *wanted()])
    for line in todo:
        print(">", *line, flush=True)
        if code := subprocess.run(line, cwd=ROOT, stdin=subprocess.DEVNULL, creationflags=0x08000000).returncode:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
