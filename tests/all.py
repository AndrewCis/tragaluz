# SPDX-License-Identifier: GPL-3.0-or-later
"""Build, and run every test. Nothing here talks to a camera.    .venv/Scripts/python.exe -X utf8 tests/all.py"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-X", "utf8"]
# in two turns: the ones of the second start many processes each, and every process holds the memory of a simulated camera
TURNS = (("test_opengate", "test_permanent", "test_unpack", "test_pixels", "test_by_mode", "test_rules", "test_engine", "test_tables", "test_driver"), ("test_camera", "test_one_program"), ("test_installer", "test_window"))


def main():
    t = time.time()
    os.environ.setdefault("OG_TEST_WORKERS", str(max(2, min(9, (os.cpu_count() or 8) * 3 // 8))))
    b = subprocess.run([*PY, "tools/build.py", "--check"], cwd=ROOT, capture_output=True, text=True, encoding="utf8")
    print(b.stdout + b.stderr, end="")
    if b.returncode:
        return 1
    bad = []
    for turn in TURNS:
        run = {n: subprocess.Popen([*PY, f"tests/{n}.py"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf8") for n in turn}
        for n, p in run.items():
            out = p.communicate()[0]
            print(f"---- {n}\n{out}", end="", flush=True)
            if p.returncode:
                bad.append(n)
    print(f"==== {'FAILED: ' + ', '.join(bad) if bad else 'ALL PASS'} ({time.time() - t:.0f} s)")
    return len(bad)


if __name__ == "__main__":
    sys.exit(main())
