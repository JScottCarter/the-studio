"""The app's own log: `<data>/logs/app.log`. SPDX-License-Identifier: GPL-3.0-or-later

ARCHITECTURE.md, "Crash": the app's own faults are written to logs\\app.log and the next start offers the log
folder. Nothing is sent anywhere.

    from studio.core import log
    log.setup()                       # once, at start (stream A's __main__). Nothing is written before this
    log.get("jobs").info("started %s", job_id)

A key must never reach a log (CONTRACT_settings_providers.md section 1). Code must not log one. As a second
lock, every line passes through scrub(), which blanks text that has the shape of a key or a bearer word.

A job's own files (events.log, engine.log) are not this log: stream B writes those in the project.
"""
import logging
import logging.handlers
import os
import re
import sys
import threading

from . import paths

ROOT = "studio"
MAX_BYTES = 2_000_000          # app.log, then app.log.1 ... app.log.3
KEEP = 3
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

_SECRETS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)((?:api[_-]?key|x-api-key|x-goog-api-key|authorization|relay_token|token|password)\"?\s*[:=]\s*\"?)[^\s\"',;&]{6,}"),
    re.compile(r"()\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"()\bAIza[A-Za-z0-9_-]{20,}"),
]
HIDDEN = "[hidden]"
logging.getLogger(ROOT).addHandler(logging.NullHandler())     # before setup(): say nothing, anywhere


def scrub(text):
    """Blank anything shaped like a key. A safety net, not a licence to log keys."""
    for rx in _SECRETS:
        text = rx.sub(lambda m: m.group(1) + HIDDEN, text)
    return text


class _ScrubFormatter(logging.Formatter):
    """Scrubs the finished line, message and traceback together, and leaves the record alone.

    It must be the finished text that is scrubbed: another handler on the same logger (pytest's log capture is
    one) may already have formatted the traceback and left it on the record as `exc_text`, which every later
    formatter reuses. Scrubbing only the message, or only a traceback we format ourselves, would let that
    cached text through."""

    def format(self, record):
        return scrub(super().format(record))


def get(name=""):
    """A logger under "studio". get("jobs") is "studio.jobs"."""
    return logging.getLogger(ROOT + "." + name if name else ROOT)


def setup(folder=None, level=logging.INFO, to_console=False):
    """Start writing `<folder>/app.log` (default: the data folder's logs). Safe to call again: the old file
    handler is replaced. Returns the path of the log file."""
    folder = paths.ensure(folder or paths.logs_dir())
    file = os.path.join(folder, "app.log")
    root = logging.getLogger(ROOT)
    close()
    handler = logging.handlers.RotatingFileHandler(file, maxBytes=MAX_BYTES, backupCount=KEEP, encoding="utf-8")
    handler.setFormatter(_ScrubFormatter(FORMAT))
    handler._studio = True
    root.addHandler(handler)
    if to_console and sys.stderr is not None:
        con = logging.StreamHandler(sys.stderr)
        con.setFormatter(_ScrubFormatter(FORMAT)); con._studio = True
        root.addHandler(con)
    root.setLevel(level)
    root.propagate = False
    return file


def close():
    """Stop writing and let go of the file (tests, and before the data folder is removed)."""
    root = logging.getLogger(ROOT)
    for h in list(root.handlers):
        if getattr(h, "_studio", False):
            root.removeHandler(h)
            try: h.close()
            except Exception: pass


def catch_everything():
    """Write any fault nobody caught to the log, in the main thread and in worker threads, then carry on as
    Python would. Call once after setup()."""
    old_hook = sys.excepthook

    def hook(kind, value, trace):
        if not issubclass(kind, KeyboardInterrupt):
            get().critical("the app stopped on a fault nobody caught", exc_info=(kind, value, trace))
        old_hook(kind, value, trace)

    def thread_hook(args):
        if args.exc_type is not SystemExit:
            get().critical("a worker thread stopped on a fault (%s)", getattr(args.thread, "name", "?"),
                           exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = hook
    threading.excepthook = thread_hook
