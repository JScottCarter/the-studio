"""Run an adapter on recorded engine output, with no process at all. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md section 10. This is the `io` of base.py for tests: each call of io.engine() is handed the next
recording, line by line, and gives back its exit code. Questions are answered from a list.

    lines = replay.run(job, [(engine_lines, exit_code), ...], answers=["yes"], replies=["{...}"])
    # -> every protocol line the adapter emits, HELLO first; no ALIVE and no ETA (the host adds those by the clock)

The command lines the adapter built are kept in `ReplayIO.commands`, so a test can read the flags.
"""
from .. import protocol
from . import make
from .base import Cancelled, RelayError


class ReplayIO:
    def __init__(self, passes, answers=(), replies=()):
        self.passes, self.answers, self.replies = list(passes), list(answers), list(replies)
        self.out, self.commands, self.questions, self.written, self.chats = [], [], [], [], []
        self.cancelled, self.env = False, {}

    def emit(self, line): self.out.append(line)

    def engine(self, argv, on_line, stdin=False, limit=None, after_stop=False):
        self.commands.append(list(argv))
        if not self.passes: raise AssertionError("the adapter started the engine more often than there are recordings")
        lines, code = self.passes.pop(0)
        for entry in lines:
            text, stream = entry if isinstance(entry, tuple) else (entry, "out")
            on_line(text, stream)
        if code == "stopped": raise Cancelled()               # the person pressed Stop here
        return code

    def engine_write(self, text): self.written.append(text)

    def ask(self, question):
        self.questions.append(question)
        n = len(self.questions)
        self.emit(protocol.ask("q%d" % n, question))
        if not self.answers: raise Cancelled()
        return self.answers.pop(0)

    def chat(self, text):
        self.chats.append(text)
        if not self.replies: raise RelayError("your AI did not answer")
        return self.replies.pop(0)

    def step_started(self, key, later): pass
    def length(self, seconds): pass
    def frame_progress(self, done, total): pass


def run(job, passes, answers=(), replies=()):
    """-> (the protocol lines, the ReplayIO)."""
    io = ReplayIO(passes, answers, replies)
    io.emit(protocol.hello(job.get("id", "job")))
    adapter = make(job, io)
    try:
        adapter.run()
    except Cancelled:
        io.emit(protocol.cancelled())
    else:
        if adapter.outcome is None: io.emit(protocol.failed(protocol.NO_RESULT))
    return io.out, io
