# SPDX-License-Identifier: GPL-3.0-or-later
"""Build, and run every test. Nothing here talks to a camera.    .venv/Scripts/python.exe -X utf8 tests/all.py"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-X", "utf8"]


def main():
    t = time.time()
    os.environ.setdefault("OG_TEST_WORKERS", str(max(2, min(12, (os.cpu_count() or 8) // 2))))
    b = subprocess.run([*PY, "tools/build.py", "--check"], cwd=ROOT, capture_output=True, text=True, encoding="utf8")
    print(b.stdout + b.stderr, end="")
    if b.returncode:
        return 1
    run = {n: subprocess.Popen([*PY, f"tests/{n}.py"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf8")
           for n in ("test_opengate", "test_unpack", "test_pixels", "test_by_mode", "test_rules", "test_engine", "test_camera")}
    bad = []
    for n, p in run.items():
        out = p.communicate()[0]
        print(f"---- {n}\n{out}", end="")
        if p.returncode:
            bad.append(n)
    print(f"==== {'FAILED: ' + ', '.join(bad) if bad else 'ALL PASS'} ({time.time() - t:.0f} s)")
    return len(bad)


if __name__ == "__main__":
    sys.exit(main())
