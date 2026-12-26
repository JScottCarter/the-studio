"""The job host waits for the window's lines while its job works. SPDX-License-Identifier: GPL-3.0-or-later"""
from pathlib import Path
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = """
import sys, threading, time
sys.path.insert(0, sys.argv[1])
from studio.jobs import procs
got = []
def read():
    while chunk := procs.read_input(0): got.append(chunk)
    got.append(None)
threading.Thread(target=read, daemon=True).start()
time.sleep(.3)                          # it waits now
import numpy                            # hung for good on Windows while a thread was inside a read of the input
print("loaded", numpy.ones(3).sum(), flush=True)
while None not in got: time.sleep(.01)
print(b"".join(got[:-1]).decode(), flush=True)
"""


def test_a_library_loads_while_the_input_is_waited_for():
    with subprocess.Popen([sys.executable, "-c", PROGRAM, str(ROOT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
        try:
            first = []
            reader = threading.Thread(target=lambda: first.append(p.stdout.readline()), daemon=True)
            reader.start(); reader.join(30)
            assert first and first[0].startswith("loaded 3"), "it hangs while numpy is loaded"
            p.stdin.write("CANCEL\n"); p.stdin.flush()
            out, err = p.communicate(timeout=30)
            assert out.strip() == "CANCEL" and not err and p.returncode == 0
        finally:
            p.kill()
