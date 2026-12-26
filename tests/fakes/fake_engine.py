"""A fake engine: replays a recorded transcript, line by line, with pauses. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md section 10. Stream B's adapters are tested against this instead of a 3 minute render.
Standard library only, so the job host can start it with any Python.

    python fake_engine.py <transcript.txt> [options] [-- anything: the engine's own arguments are ignored]

    --delay S        seconds between lines (default 0.01). --delay 0 is as fast as it goes
    --total S        spread the whole transcript over S seconds instead
    --ask            stop for one line of input at each line that holds "AGENT ASK" (as agent_edit.py does with
                     TAKEEDITOR_WINDOW=1), print "FAKE_ENGINE answer: <what it read>", then carry on.
                     Input closing while it waits ends it with exit code 1
    --die-after N    print N lines, then end at once with exit code 3 and no more output (the engine "died")
    --hang-after N   print N lines, then sleep until killed (for the cancel tests)
    --grandchild     first start a child process that sleeps for an hour, and print "FAKE_ENGINE child <pid>"
                     (for the "nothing is left running" test)
    --silent S       print nothing for S seconds before the first line (for the ALIVE test)
    --err REGEX      send lines matching REGEX to the error stream instead of standard output
    --exit N         end with this exit code instead of the transcript's own

A transcript (tests/transcripts/<kind>/<case>.txt):
    lines starting "#@ " at the top are notes about the recording and are not replayed
    then the engine's lines, exactly as recorded
    the last line is "EXIT <n>": the engine's exit code. It is not replayed

The recordings have both output streams mixed in one file, so by default everything goes to standard output.
"""
import os
import re
import subprocess
import sys
import time

NOTE = "#@ "


def load(path):
    """-> (notes: dict, lines: list of str, exit_code: int)."""
    with open(path, "r", encoding="utf-8", newline="") as f:
        raw = f.read().replace("\r\n", "\n").split("\n")
    while raw and raw[-1] == "": raw.pop()
    notes, i = {}, 0
    while i < len(raw) and raw[i].startswith(NOTE):
        key, _, value = raw[i][len(NOTE):].partition(": ")
        notes[key.strip()] = value.strip(); i += 1
    lines, code = raw[i:], 0
    if lines:
        m = re.fullmatch(r"EXIT (-?\d+)", lines[-1])
        if not m: raise ValueError("%s: the last line must be 'EXIT <n>'" % path)
        code = int(m.group(1)); lines = lines[:-1]
    return notes, lines, code


def main(argv):
    if "--" in argv: argv = argv[:argv.index("--")]
    if not argv or argv[0].startswith("-"): sys.exit(__doc__)
    path, opts = argv[0], argv[1:]

    def opt(name, kind=None, default=None):
        if name not in opts: return default if kind else False
        if not kind: return True
        return kind(opts[opts.index(name) + 1])

    notes, lines, code = load(path)
    delay = opt("--delay", float, 0.01)
    total = opt("--total", float, None)
    if total is not None and lines: delay = total / len(lines)
    die, hang = opt("--die-after", int, None), opt("--hang-after", int, None)
    err = re.compile(opt("--err", str, None)) if opt("--err", str, None) else None
    code = opt("--exit", int, code)
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except Exception: pass

    if opt("--grandchild"):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("FAKE_ENGINE child %d" % child.pid, flush=True)
    silent = opt("--silent", float, 0.0)
    if silent: time.sleep(silent)

    for n, line in enumerate(lines):
        if die is not None and n >= die: os._exit(3)
        if hang is not None and n >= hang:
            while True: time.sleep(3600)
        out = sys.stderr if err and err.search(line) else sys.stdout
        print(line, file=out, flush=True)
        if opt("--ask") and "AGENT ASK" in line:
            got = sys.stdin.readline()
            if not got:
                print("FAKE_ENGINE the input closed while a question was open", file=sys.stderr, flush=True)
                sys.exit(1)
            print("FAKE_ENGINE answer: " + got.strip(), flush=True)
        if delay: time.sleep(delay)
    if die is not None and die >= len(lines): os._exit(3)
    if hang is not None and hang >= len(lines):
        while True: time.sleep(3600)
    sys.exit(code)


if __name__ == "__main__":
    main(sys.argv[1:])
