"""SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import shutil
import sys
import tempfile
import threading

from studio.core import log


def _folder():
    return tempfile.mkdtemp(prefix="log_", dir=os.environ.get("STUDIO_TEST_TMP"))


def test_lines_reach_app_log_in_utf8():
    d = _folder()
    try:
        file = log.setup(d)
        assert file == os.path.join(d, "app.log")
        log.get("jobs").info("started %s", "20261219-153100-make_video")
        log.get().warning("Señora Åse opened a project")
        log.close()
        text = open(file, encoding="utf-8").read()
        assert "studio.jobs: started 20261219-153100-make_video" in text
        assert "WARNING" in text and "Señora Åse" in text
    finally:
        log.close(); shutil.rmtree(d, ignore_errors=True)


def test_nothing_is_written_before_setup_and_after_close():
    d = _folder()
    try:
        log.close()
        log.get("x").error("into the void")
        assert os.listdir(d) == []
        file = log.setup(d); log.close()
        log.get("x").error("after close")
        assert "after close" not in open(file, encoding="utf-8").read()
    finally:
        log.close(); shutil.rmtree(d, ignore_errors=True)


def test_setup_twice_writes_each_line_once():
    d = _folder()
    try:
        log.setup(d); file = log.setup(d)
        log.get().info("only once")
        log.close()
        assert open(file, encoding="utf-8").read().count("only once") == 1
    finally:
        log.close(); shutil.rmtree(d, ignore_errors=True)


def test_a_key_never_reaches_the_log():
    made_up = "sk-" + "TESTKEYtestkey0123456789abcd"
    d = _folder()
    try:
        file = log.setup(d)
        log.get("providers").info("asking with key %s", made_up)
        log.get("relay").info("Authorization: Bearer %s", "wordgoodforonejob123")
        log.get("relay").info('job.json {"relay_token": "hunter2hunter2"}')
        try:
            raise RuntimeError("failed with api_key=" + made_up)
        except RuntimeError:
            log.get().exception("a fault")
        log.close()
        text = open(file, encoding="utf-8").read()
        assert made_up not in text and "wordgoodforonejob123" not in text and "hunter2hunter2" not in text
        assert text.count(log.HIDDEN) >= 4
        assert "asking with key" in text and "a fault" in text
    finally:
        log.close(); shutil.rmtree(d, ignore_errors=True)


def test_scrub_leaves_ordinary_lines_alone():
    for line in ("most_tokens 41000, about 31 cents", "STEP 2/5 Planning the cuts", "tokens in: 22783, out: 1435",
                 r"C:\Users\ann\Documents\Studio\My video\edit_v001"):
        assert log.scrub(line) == line


def test_uncaught_faults_are_logged():
    d = _folder()
    old, old_thread = sys.excepthook, threading.excepthook
    seen = []
    try:
        sys.excepthook = lambda *a: seen.append(a)             # stands in for Python's own, so nothing is printed
        file = log.setup(d); log.catch_everything()
        try:
            raise ValueError("the made-up fault")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        log.close()
        text = open(file, encoding="utf-8").read()
        assert "CRITICAL" in text and "the made-up fault" in text and len(seen) == 1
    finally:
        sys.excepthook, threading.excepthook = old, old_thread
        log.close(); shutil.rmtree(d, ignore_errors=True)


def test_a_key_in_a_traceback_another_handler_formatted_first_is_still_hidden():
    """What pytest's own log capture does: a handler ahead of ours formats the traceback and leaves it on the
    record. Ours must still write it scrubbed."""
    import logging
    made_up = "sk-" + "TESTKEYtestkey0123456789abcd"
    d = _folder()
    first = logging.StreamHandler(open(os.devnull, "w"))
    first.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger(log.ROOT)
    try:
        root.addHandler(first)                                     # ahead of the file handler setup() adds
        file = log.setup(d)
        try:
            raise RuntimeError("failed with api_key=" + made_up)
        except RuntimeError:
            log.get().exception("a fault")
        log.close()
        text = open(file, encoding="utf-8").read()
        assert "RuntimeError" in text and made_up not in text and log.HIDDEN in text
    finally:
        root.removeHandler(first); first.stream.close()
        log.close(); shutil.rmtree(d, ignore_errors=True)
