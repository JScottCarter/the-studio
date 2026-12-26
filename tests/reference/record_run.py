"""Run one engine command and record everything about it. SPDX-License-Identifier: GPL-3.0-or-later

    python record_run.py --record <folder> [--cwd <folder>] [--set NAME=VALUE ...] [--unset NAME ...]
        [--path-first <folder> ...] [--list <folder> ...] [--refuse-if-running <program name> ...] -- <command ...>

Stream F's recorder for golden runs (WORKSTREAMS.md stream F, CONTRACT_jobs.md section 10). It starts nothing but
the command it is given. Standard library only. Into <folder> it writes:

    command.txt      the exact command line, one argument per line, then as one line
    environment.json what was set, removed and put first on PATH, and the whole environment the command got
                     (values of variables whose name holds KEY, TOKEN, SECRET or PASSWORD are not written)
    stdout.txt       standard output, one line per line, each with a time stamp
    stderr.txt       the error stream, the same way. The two are never mixed
    both.txt         both, in the order they arrived, each line marked OUT or ERR (arrival order between the two
                     streams is as the pipes delivered it, not exact)
    files.json       every file under each --list folder afterwards: path, bytes, SHA-256, modified time
    run.json         start, end, seconds, exit code, the steps with their seconds (from make_edit.py's own lines)

A time stamp is `HH:MM:SS.mmm +SSSS.sss | `: the clock, then seconds since the command started.

--refuse-if-running blender   ends with exit code 3 and runs nothing when a program of that name is already
                              running (the owner is using it). Nothing is ever stopped by this tool.
"""
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

HIDE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.I)
STAMP = re.compile(r"^(\d\d:\d\d:\d\d\.\d\d\d) \+ *(\d+\.\d\d\d) \| ?(.*)$")
# make_edit.py's own lines that start a step (CONTRACT_jobs.md section 9.1)
STEPS = (("LOOK fitting", "look_fit"), ("EVALUATE looking", "evaluate"), ("PLAN ", "plan"), ("DEPTH ", "depth"),
         ("GRADE ", "grade"), ("EDIT 16x9...", "render_16x9"), ("EDIT 9x16...", "render_9x16"), ("QA checking", "check"),
         ("DONE ", "done"))


def running(name):
    """-> the process ids of programs named <name> that are running now (a list; empty when none or unknown)."""
    try:
        if os.name == "nt":
            exe = name if name.lower().endswith(".exe") else name + ".exe"
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq " + exe], capture_output=True, text=True).stdout
            return [int(m.group(1)) for m in re.finditer(r'^"[^"]*","(\d+)"', out, re.M)]
        out = subprocess.run(["pgrep", "-i", "-x", name], capture_output=True, text=True).stdout
        return [int(x) for x in out.split()]
    except (OSError, ValueError):
        return []


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()


def listing(folders):
    out = []
    for top in folders:
        for folder, dirs, files in os.walk(top):
            dirs.sort()
            for name in sorted(files):
                p = os.path.join(folder, name)
                try: out.append({"path": p, "bytes": os.path.getsize(p), "sha256": sha256(p),
                                 "modified": datetime.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="seconds")})
                except OSError as e: out.append({"path": p, "error": str(e)})
    return out


def read_stamped(path):
    """-> [(clock, seconds since start, text)] from a stdout.txt / stderr.txt this tool wrote."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = STAMP.match(line.rstrip("\n"))
            if m: out.append((m.group(1), float(m.group(2)), m.group(3)))
    return out


def steps(stamped, total):
    """-> [{"step", "at", "seconds"}]: when each step of make_edit.py began and how long it ran."""
    found = []
    for _, at, text in stamped:
        for prefix, name in STEPS:
            if text.startswith(prefix) and (not found or found[-1]["step"] != name):
                if name in ("plan", "grade", "depth") and any(s["step"] == name for s in found): break
                found.append({"step": name, "at": round(at, 1)}); break
    for i, s in enumerate(found):
        s["seconds"] = round((found[i + 1]["at"] if i + 1 < len(found) else total) - s["at"], 1)
    return [s for s in found if s["step"] != "done"]


def record(command, dest, cwd=None, set_=None, unset=(), path_first=(), list_=()):
    os.makedirs(dest, exist_ok=True)
    env = dict(os.environ)
    removed = [k for k in unset if env.pop(k, None) is not None]
    for k, v in (set_ or {}).items(): env[k] = v
    if path_first: env["PATH"] = os.pathsep.join(list(path_first) + [env.get("PATH", "")])
    with open(os.path.join(dest, "command.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(command) + "\n\n" + subprocess.list2cmdline(command) + "\n\nworking folder: %s\n" % (cwd or os.getcwd()))
    with open(os.path.join(dest, "environment.json"), "w", encoding="utf-8") as f:
        json.dump({"set": set_ or {}, "removed": removed, "asked_to_remove": list(unset), "path_first": list(path_first),
                   "whole": {k: ("(not written)" if HIDE.search(k) else v) for k, v in sorted(env.items())}}, f, indent=1)

    t0, started = time.time(), datetime.datetime.now()
    lock = threading.Lock()
    both = open(os.path.join(dest, "both.txt"), "w", encoding="utf-8", newline="\n")
    p = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def pump(pipe, name, tag, echo):
        with open(os.path.join(dest, name), "w", encoding="utf-8", newline="\n") as f:
            for raw in iter(pipe.readline, b""):
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                now = time.time()
                stamp = "%s +%8.3f | " % (datetime.datetime.fromtimestamp(now).strftime("%H:%M:%S.%f")[:-3], now - t0)
                f.write(stamp + text + "\n"); f.flush()
                with lock:
                    both.write("%s %s%s\n" % (tag, stamp, text)); both.flush()
                    try: print("%s %s" % (tag, text), file=echo, flush=True)
                    except (OSError, UnicodeError): pass
    threads = [threading.Thread(target=pump, args=(p.stdout, "stdout.txt", "OUT", sys.stdout)),
               threading.Thread(target=pump, args=(p.stderr, "stderr.txt", "ERR", sys.stderr))]
    for t in threads: t.start()
    code = p.wait()
    for t in threads: t.join()
    both.close()
    seconds = time.time() - t0

    files = listing(list_)
    with open(os.path.join(dest, "files.json"), "w", encoding="utf-8") as f: json.dump(files, f, indent=1)
    run = {"command": command, "cwd": cwd or os.getcwd(), "started": started.isoformat(timespec="seconds"),
           "ended": datetime.datetime.now().isoformat(timespec="seconds"), "seconds": round(seconds, 1), "exit_code": code,
           "stdout_lines": len(read_stamped(os.path.join(dest, "stdout.txt"))),
           "stderr_lines": len(read_stamped(os.path.join(dest, "stderr.txt"))),
           "steps": steps(read_stamped(os.path.join(dest, "stdout.txt")), seconds),
           "files": len(files), "bytes": sum(x.get("bytes", 0) for x in files), "system": sys.platform}
    with open(os.path.join(dest, "run.json"), "w", encoding="utf-8") as f: json.dump(run, f, indent=1)
    return run


def main(argv):
    if "--" not in argv: sys.exit(__doc__)
    opts, command = argv[:argv.index("--")], argv[argv.index("--") + 1:]

    def many(name):
        return [opts[i + 1] for i, o in enumerate(opts[:-1]) if o == name]
    dest = (many("--record") or [None])[0]
    if not dest or not command: sys.exit(__doc__)
    for name in many("--refuse-if-running"):
        pids = running(name)
        if pids:
            print("NOT STARTED: %s is already running (process %s). Nothing was run and nothing was stopped." % (name, ", ".join(map(str, pids))))
            return 3
    run = record(command, dest, cwd=(many("--cwd") or [None])[0], set_=dict(s.split("=", 1) for s in many("--set")),
                 unset=many("--unset"), path_first=many("--path-first"), list_=many("--list"))
    print("RECORDED exit code %d in %.0f s, %d file(s) -> %s" % (run["exit_code"], run["seconds"], run["files"], dest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
