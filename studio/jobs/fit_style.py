"""Write the sliders of a picture style for one take (look version 2). SPDX-License-Identifier: GPL-3.0-or-later

    python fit_style.py <take> <look> <out.json> [--matte rvm.onnx] [--custom '{"Contrast": 15}'] [--faces face.json]

<look>: "style:natural", or the name of a saved look. A style that cannot be fitted to this take is used as it is, with a
note, because a video must still come out. A program of its own, because the job host does not load OpenCV.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import traceback

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from studio.core.atomic import write_json
from studio.jobs import styles

PLAIN = {"Temperature": 6500, "Tint": 0, "Exposure": 0.0}


def sliders(take, look, matte=None, custom=None, faces=None, say=print):
    """Raises LookupError, with a sentence, when there is no look of this name."""
    try:
        from studio.look import looks
        settings, lines = looks.resolve(look, take, custom=custom, faces=faces, model=matte)
    except Exception as problem:
        if not look.startswith("style:"):
            if isinstance(problem, (LookupError, ValueError)): raise LookupError(str(problem)) from problem
            raise
        traceback.print_exc()
        say("LOOK note: The style could not be fitted to this recording, so it is used as it is.")
        return styles.recipe(PLAIN, look[6:].capitalize(), custom, look_version=2)
    for line in lines: say("LOOK %s" % line)
    return settings


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ("take", "look", "out"): ap.add_argument(name)
    for name in ("--matte", "--custom", "--faces"): ap.add_argument(name)
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr): stream.reconfigure(encoding="utf-8", errors="replace")
    say = lambda text: print(text, flush=True)
    faces = None
    if a.faces:
        try: faces = json.loads(Path(a.faces).read_text(encoding="utf-8-sig")) or None
        except (OSError, ValueError): pass
    try: settings = sliders(a.take, a.look, a.matte, json.loads(a.custom) if a.custom else None, faces, say)
    except LookupError as problem:
        say("LOOK failed: %s" % problem.args[0])
        return 1
    write_json(a.out, settings, keep_bak=False)
    return 0


def file_name(look):
    """A look's name as part of a file's name."""
    name = look[6:].capitalize() if look.startswith("style:") else look.removeprefix("saved:")
    name = re.sub(r"[^\w .-]", "_", name)[:40].strip(" .") or "Look"
    # names Windows keeps for itself
    return name + "_" if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name) else name


if __name__ == "__main__":
    sys.exit(main())
