"""Turn a recorded run (record_run.py) into a transcript for stream B. SPDX-License-Identifier: GPL-3.0-or-later

    python make_transcript.py <run folder> <tests/transcripts/<kind>/<case>.txt> --what "<one line>"
        --commit <engine commit> --replace "<absolute folder>=<PLACEHOLDER>" [--replace ...]

Writes <case>.txt in the form of amendment 9 (the `#@ ` notes, the engine's standard output exactly as printed,
`EXIT <n>`) and <case>.meta.json beside it (the command, the environment that was set, the exit code, the source
commit, the date, the seconds of each step, and the error stream's lines, which are kept apart from the output).
Each --replace swaps an absolute folder for a placeholder such as <BUILD>, <ENGINES>, <PROJECT> or <USER>, the
longest folder first, whichever way its slashes lean. Nothing else in a line is changed.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import record_run  # noqa: E402


def replacer(pairs):
    """-> (function(text) -> text, counter). Folders are matched with either slash, doubled or not, any case."""
    pairs = sorted(pairs, key=lambda p: -len(p[0]))
    rx = [(re.compile(r"[\\/]+".join(re.escape(part) for part in re.split(r"[\\/]+", folder.rstrip("\\/"))), re.I), name) for folder, name in pairs]
    count = [0]

    def fix(text):
        for r, name in rx:
            text, n = r.subn(lambda m: name, text)
            count[0] += n
        return text
    return fix, count


def main(argv):
    def many(name): return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == name]
    plain = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] not in ("--what", "--commit", "--replace"))]
    if len(plain) != 2 or not many("--what") or not many("--commit"): sys.exit(__doc__)
    run_dir, out = plain
    kind, case = os.path.basename(os.path.dirname(os.path.abspath(out))), os.path.splitext(os.path.basename(out))[0]
    with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as f: run = json.load(f)
    with open(os.path.join(run_dir, "environment.json"), encoding="utf-8") as f: env = json.load(f)
    fix, count = replacer([tuple(r.split("=", 1)) for r in many("--replace")])
    out_lines = [fix(t) for _, _, t in record_run.read_stamped(os.path.join(run_dir, "stdout.txt"))]
    in_output = count[0]
    err_lines = [fix(t) for _, _, t in record_run.read_stamped(os.path.join(run_dir, "stderr.txt"))]
    date = run["started"][:10]
    notes = ["transcript 1", "kind: " + kind, "what: " + many("--what")[0],
             "source: a golden run recorded by tests/reference/record_run.py on %s; the whole record is in the reference media folder under golden/ (not in git)" % date,
             "engine: the engines as copied into this repository, Take Editor commit %s" % many("--commit")[0],
             "streams: standard output only, exactly as printed. The error stream was recorded apart: %d line(s), kept in %s.meta.json" % (len(err_lines), case),
             "changed: %d absolute path(s) replaced by <BUILD>, <ENGINES>, <PROJECT> or <USER>; line ends made LF. Nothing else" % in_output,
             "command: " + " ".join('"%s"' % c if " " in c else c for c in (fix(c) for c in run["command"])),
             "exit: %d" % run["exit_code"]]
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join("#@ %s\n" % n for n in notes) + "".join(l + "\n" for l in out_lines) + "EXIT %d\n" % run["exit_code"])
    meta = {"kind": kind, "case": case, "command": [fix(c) for c in run["command"]], "working_folder": fix(run["cwd"]),
            "exit_code": run["exit_code"], "engine_commit": many("--commit")[0], "date": date, "started": run["started"],
            "seconds": run["seconds"], "steps": run["steps"], "system": run["system"],
            "streams": "the .txt holds standard output only; the error stream is in stderr_lines here",
            "stdout_lines": len(out_lines), "stderr_lines": err_lines,
            "environment": {"set": {k: fix(v) for k, v in env["set"].items()}, "removed_if_present": env["asked_to_remove"],
                            "first_on_path": [fix(p) for p in env["path_first"]]},
            "placeholders": {name: "an absolute folder on the recording computer" for _, name in (r.split("=", 1) for r in many("--replace"))},
            "recorded_by": "tests/reference/record_run.py", "full_record": "<BUILD>/golden/%s/run" % os.path.basename(os.path.dirname(os.path.abspath(run_dir)))}
    with open(os.path.splitext(out)[0] + ".meta.json", "w", encoding="utf-8", newline="\n") as f: json.dump(meta, f, indent=1)
    print("wrote %s (%d lines, %d path(s) replaced) and its .meta.json" % (out, len(out_lines), in_output))


if __name__ == "__main__":
    main(sys.argv[1:])
