"""The other streams' layers, in one place. SPDX-License-Identifier: GPL-3.0-or-later

real() is the app: first-run setup, settings, providers and jobs, all real. `python -m studio` starts it.
local() binds the real job, settings and provider APIs to a specified development installation.
default() is the preview, using only simulated services. All three expose the same room interface.

It also holds the few things that reach outside the window (pick a file, open a video, show a file), so a test
can stand in for them and no test ever opens anything on the person's screen.
"""
import os
import subprocess
import sys

from PySide6.QtCore import QObject, Signal

from studio.core import paths
from studio.project.store import list_projects
from studio.setup import packs


def _signals(layer):
    """`signals()` in the real api modules; the stand-in objects carry it as a plain attribute."""
    s = layer.signals
    return s() if callable(s) else s


class RoomJob(QObject):
    """Forward only this job's events to the room, then detach from the session."""
    step = Signal(int, int, str)
    sub = Signal(int, int, str)
    eta = Signal(int)
    note = Signal(str, str)
    ask = Signal(str, object)
    artifact = Signal(str, str)
    not_answering = Signal(bool)
    finished = Signal(str, str, object)

    def __init__(self, services, job_id):
        super().__init__()
        self.id, self.jobs = job_id, services.jobs
        events = services.job_signals
        self.connections = []
        for name in ("step", "sub", "eta", "note", "ask", "artifact", "not_answering"):
            def forward(jid, *args, key=name):
                if jid == self.id:
                    getattr(self, key).emit(*args)
            self.connections.append(getattr(events, name).connect(forward))
        self.connections.append(events.finished.connect(self._finish))

    def _finish(self, jid, state, reason):
        if jid != self.id: return
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()
        self.finished.emit(state, reason, self.jobs.info(jid).result)

    def cancel(self):
        self.jobs.cancel(self.id)

    def answer(self, ask_id, value):
        return self.jobs.answer(self.id, ask_id, value)


class Services:
    def __init__(self, jobs, providers, setup, settings=None, keys=None, fake=False, projects_dir=None, check=None, title="The Studio"):
        self.jobs, self.providers, self.setup, self.fake = jobs, providers, setup, fake
        self.settings = settings if settings is not None else providers.settings
        self.keys = keys if keys is not None else providers.keys
        self.job_signals, self.setup_signals = _signals(jobs), _signals(setup)
        self.provider_signals, self.settings_signals = _signals(providers), _signals(self.settings)
        self._projects_dir = projects_dir
        self.check, self.title = check, title  # check: setup/load_check.py, or None when there is nothing to check
        self.opened = []                       # what was asked to be opened or shown (kept for tests)
        self.pick_file = self._pick_file       # () -> path or ""
        self.pick_folder = self._pick_folder   # (title) -> path or ""
        self.open_file = self._open_file       # play a video in the system's player
        self.show_file = self._show_file       # show one file in the file manager, selected
        self.open_link = self._open_link       # open a web page in the person's browser

    # ---- folders
    def projects_dir(self):
        return self._projects_dir or paths.projects_dir(self.settings.get("folders.projects") or "")

    def recent(self):
        return list(self.settings.get("projects.recent") or [])

    def remember(self, folder):
        """A project opened from somewhere else stays in My videos."""
        folder = os.path.abspath(folder)
        if os.path.normcase(os.path.dirname(folder)) == os.path.normcase(os.path.abspath(self.projects_dir())): return
        rec = [f for f in self.recent() if os.path.normcase(f) != os.path.normcase(folder)]
        self.settings.set("projects.recent", [folder] + rec[:199])

    def moved_from(self, old):
        """New videos go to another folder. The ones in the old folder stay where they are, and in My videos."""
        for item in reversed(list_projects(old, [])): self.remember(item["folder"])

    # ---- the Studio's parts
    def job_busy(self):
        return self.jobs.current() is not None

    def start_job(self, kind, params, project):
        if self.check is not None and not self.parts_ready(): raise RuntimeError(self.parts_sentence())
        problem = self.style_problem(params.get("look"))
        if problem: raise RuntimeError(problem)
        return RoomJob(self, self.jobs.start(project, kind, params))

    def parts_here(self):
        """Every part a video needs has been fetched. Whether they work is parts_ready()."""
        return packs.ready(self.setup.status())

    def extras_missing(self, names=packs.VOICE_CLEANER):
        """The parts a video can do without that are not here: for the rooms that offer what they do. A room that asks
        without names means the voice cleaner; packs.MATTE is blur behind the person; Settings offers all of packs.OPTIONAL."""
        return packs.extras(self.setup.status(), names)

    def extras_place(self):
        """Where such a part comes from: Settings offers it only when the main parts are here, and until then one button gets all."""
        return "You can get it in Settings, under The Studio's parts." if self.parts_here() else 'It comes with "Get the parts" at the top.'

    def parts_ready(self):
        return self.parts_here() and (self.check is None or self.check.state == "passed")

    def parts_sentence(self):
        """Why a video cannot be made yet, or "" when it can."""
        if self.parts_ready(): return ""
        if self.setup.busy() and not self.parts_here(): return "The Studio is still fetching its parts. This button wakes when they are here. Your recording is safe."
        if not self.parts_here(): return 'The Studio needs its parts first. Press "Get the parts" at the top. Your recording is safe.'
        return self.check.problem or "The Studio is checking that its parts work on this computer. This button wakes when they do."

    def media_problem(self):
        """Why the ffmpeg that is here cannot be used now, or ""."""
        if self.check is None: return ""
        if self.check.media_trying:
            return ("The Studio is checking that FFmpeg works on this computer. The first time can take a few minutes. "
                    "Try again in a moment.")
        return self.check.media_problem

    def style_problem(self, look):
        """Picture styles read the recording's frame times with ffmpeg. It is one of the parts, but a Mac has none of ours."""
        if self.check is None or look in (None, "none"): return ""
        if self.media_problem(): return self.media_problem()
        from studio.rooms.take_files import media_tools
        try: media_tools(self.setup.tools(), self.settings.get("folders.ffmpeg"))
        except ValueError:
            return ("Picture styles need ffmpeg and ffprobe. Choose no picture style, or check the ffmpeg folder in "
                    "Settings, under Advanced.")
        return ""

    # ---- outside the window
    def _start_folder(self):
        """Where a folder or file window opens: the person's videos, or the nearest folder above that exists."""
        folder = os.path.abspath(self.projects_dir())
        while not os.path.isdir(folder) and os.path.dirname(folder) != folder: folder = os.path.dirname(folder)
        return folder

    def _videos_folder(self):
        """The computer's own Videos folder, where a recording most likely is."""
        from PySide6.QtCore import QStandardPaths
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        return folder if folder and os.path.isdir(folder) else self._start_folder()

    def _pick_file(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(None, "Bring in a video", self._videos_folder(), "Videos (*.mp4 *.mov *.mkv *.m4v *.webm)")
        return path

    def _pick_folder(self, title="Choose a folder"):
        from PySide6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(None, title, self._start_folder())
        if folder and paths.in_the_program(folder):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(None, self.title, "The Studio's own program is in that folder, and an update replaces everything there. "
                                                  "Choose another folder.")
            return ""
        return folder

    def _open_file(self, path):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        self.opened.append(("open", path))
        return QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_link(self, address):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if not address.startswith("https://"): return False
        self.opened.append(("link", address))
        return QDesktopServices.openUrl(QUrl(address))

    def _show_file(self, path):
        self.opened.append(("show", path))
        try:
            if sys.platform == "win32": subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif sys.platform == "darwin": subprocess.Popen(["open", "-R", path])
            else: subprocess.Popen(["xdg-open", os.path.dirname(path)])
            return True
        except OSError:
            return False


def real():
    """The app itself: the parts the Studio fetched, checked once on this computer, then real jobs."""
    from studio.jobs import api as jobs
    from studio.providers import api as providers
    from studio.settings import api as settings
    from studio.setup import api as setup
    from studio.setup.load_check import LoadCheck

    jobs.configure_tools(setup.tools)
    check = LoadCheck(setup, remember=os.path.join(paths.data_dir(), "packs", "load_check.json"))
    return Services(jobs, providers, setup, settings=settings, keys=settings.keys, check=check)


def local(root, blender):
    """Real Windows editor using the owner's installed tools. No setup downloads."""
    from studio.jobs import api as jobs
    from studio.providers import api as providers
    from studio.settings import api as settings
    from .local_tools import LocalTools

    setup = LocalTools(root, blender)
    jobs.configure_tools(setup.tools)
    return Services(jobs, providers, setup, settings=settings, keys=settings.keys, title="Studio Local")


def default(speed=1.0):
    """The preview (`--preview`) and the self-test: stand-ins only; every screen that shows their work says so.
    A QApplication must exist."""
    from studio.core.fakes import fake_providers, fake_runner, fake_setup
    providers = fake_providers.FakeProviders(delay_ms=600 if speed else 0)
    # Simulate a missing Codex installation in preview mode.
    providers.set_app("codex", False)
    setup = fake_setup.FakeSetup(missing=fake_setup.PACK_NAMES, speed=speed)
    jobs = fake_runner.FakeRunner(speed=speed)
    return Services(jobs, providers, setup, fake=True)
