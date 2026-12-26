"""A voice finished in another program, back into the video. SPDX-License-Identifier: GPL-3.0-or-later

The file is copied into the project. The engine compares it with the version's own voice and refuses one that does not fit.
"""
import os
import re

from studio.core import atomic, paths
from studio.jobs import timeline
from studio.shell import widgets as w

SOUND = (".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg")
FOLDER = "voice"


def bring_in(project, source):
    """Copy a sound file into <project>/voice/ under a name of its own. The person's file is not moved."""
    if not source.lower().endswith(SOUND): raise ValueError("Choose a sound file: " + ", ".join(SOUND) + ".")
    if not os.path.isfile(source): raise ValueError("That file is not there any more.")
    if os.path.getsize(source) <= 44: raise ValueError("That sound file is empty.")
    folder = paths.ensure(os.path.join(project.folder, FOLDER))
    base, ext = os.path.splitext(os.path.basename(source))
    base = re.sub(r"[^A-Za-z0-9 _-]+", "_", base).strip(" _")[:30] or "voice"
    name, n = base + ext.lower(), 1
    while os.path.exists(os.path.join(folder, name)):
        n += 1; name = "%s_%d%s" % (base, n, ext.lower())
    atomic.copy_file(source, os.path.join(folder, name))
    return FOLDER + "/" + name


def own_voice(project, edit, shape):
    """The voice of a version as it was cut, before any clean-up: what to work on in another program. None when it is gone."""
    video = project.path(edit["videos"][shape]["file"])
    account = os.path.join(os.path.dirname(video), "_build", os.path.splitext(os.path.basename(video))[0] + "_segs.json")
    try: file = timeline.load(account).data.get("voice_raw")
    except (timeline.Unreadable, OSError, KeyError): return None
    if not isinstance(file, str): return None
    # The project may have been moved since: then the file is beside the account.
    return next((f for f in (file, os.path.join(os.path.dirname(account), re.split(r"[\\/]", file)[-1])) if os.path.isfile(f)), None)


class VoicePanel(w.Box):
    def __init__(self, page):
        super().__init__("page_part", pad=0, spacing=12)
        self.page, self.project, self.worker, self.source = page, None, None, None
        self.show_own = w.button("Show the voice file", on=self.show_voice, name="show_voice")
        self.choose = w.button("Choose the file", on=self.choose_file, name="choose_voice")
        self.msg = w.label("", tone="dim", size="small"); self.msg.hide()
        self.add(w.card(w.label("1. Take the voice out", h=3),
                        w.label("This is the voice of this version as it was cut. Open it in your sound program.", tone="dim", size="small"),
                        w.row(self.show_own, "stretch")),
                 w.card(w.label("2. Work on it", h=3),
                        w.label("Clean it, change its tone or its level. Do not cut anything out and do not make it longer, or the lips "
                                "will not match.", tone="dim", size="small")),
                 w.card(w.label("3. Bring it back", h=3),
                        w.label("The Studio compares it with the voice in the video. If it was only moved a little, it is lined up. If it "
                                "does not fit, the Studio says why and uses nothing.", tone="dim", size="small"),
                        w.row(self.choose, "stretch"), self.msg))
        self.lay.addStretch(1)

    def open(self, project, edit, shape):
        self.project, self.source = project, None
        try: self.source = own_voice(project, edit, shape)
        except (KeyError, TypeError): pass
        self.show_own.setEnabled(self.source is not None)
        self.tell("" if self.source else "This version has no voice file to take out. Make the video again first.")

    def tell(self, text):
        self.msg.setText(text); self.msg.setVisible(bool(text))

    def show_voice(self):
        if self.source: self.page.room.services.show_file(self.source)

    def choose_file(self):
        if self.worker is not None: return
        path = pick_sound(self.page.room.services)
        if not path: return
        self.tell("Copying the sound file in…"); self.choose.setEnabled(False)
        project = self.project
        self.worker = w.Work(lambda: bring_in(project, path), self)

        def done(rel, problem):
            if self.project is not project: return
            self.tell(problem or "“%s” is in. It is used when you make the new version." % os.path.basename(rel))
            if rel: self.page.add_voice(rel)

        def gone():
            self.worker.deleteLater(); self.worker = None
            self.choose.setEnabled(True)
        self.worker.done.connect(done); self.worker.finished.connect(gone)
        self.worker.start()


def pick_sound(services):
    """Tests put their own `pick_sound` on the services, as they do for pick_file."""
    own = getattr(services, "pick_sound", None)
    if own: return own()
    from PySide6.QtWidgets import QFileDialog
    path, _ = QFileDialog.getOpenFileName(None, "Choose the finished voice", services._start_folder(),
                                          "Sound (%s)" % " ".join("*" + e for e in SOUND))
    return path
