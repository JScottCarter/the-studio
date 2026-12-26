"""The one window: side bar, top line, the rooms. SPDX-License-Identifier: GPL-3.0-or-later

DESIGN.md section a. A left rail, always visible: My videos on top, the five numbered rooms of the open video
in the middle and the podcast after them (not a step on the way to the video, so without a number), Your AI and Settings at the bottom. Rooms can be entered in any order. First run hides the rail.
"""
import os

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QMainWindow, QPushButton,
                               QSlider, QStackedWidget, QVBoxLayout, QWidget)

from studio.core import log, version
from studio.project import versions
from studio.project.store import Project, ProjectError
from studio.rooms.edit import EditRoom
from studio.rooms.podcast import PodcastRoom
from studio.rooms.podcast_fields import calm
from studio.rooms.publish import PublishRoom
from studio.rooms.record import RecordRoom
from studio.rooms.review import ReviewRoom
from studio.rooms.script import ScriptRoom

from . import ai_page, sample, theme, widgets as w
from .download import Downloader
from .first_run import DownloadBar, FirstRun
from .library import Library
from .settings_page import SettingsPage

ROOMS = [("script", "Script"), ("record", "Record"), ("edit", "Edit"), ("review", "Review"), ("publish", "Publish")]
TITLES = dict(ROOMS, podcast="Podcast", library="My videos", ai="Your AI", settings="Settings")


FRAME = QSize(16, 40)              # about what Windows adds around the window


def fit(screen):
    """(size, smallest size, start maximized) for the room a screen has, without its taskbar."""
    room, wanted = screen - FRAME, QSize(1280, 820)
    size = wanted.boundedTo(room)
    return size, QSize(900, 600).boundedTo(size), size != wanted


class MainWindow(QMainWindow):
    def __init__(self, services, show_first_run=None):
        super().__init__()
        self.services, self.project, self.view, self.job_room = services, None, "library", None
        self.log = log.get("shell")
        self._closing = False
        self.setWindowTitle(services.title)
        size, least, full = fit(QApplication.primaryScreen().availableSize())
        self.setMinimumSize(least); self.resize(size)
        if full: self.setWindowState(Qt.WindowState.WindowMaximized)
        self.downloader = Downloader(services, self)

        self.root = QStackedWidget(); self.setCentralWidget(self.root)
        self.first = FirstRun(services, self.downloader)
        self.first.finished.connect(self.end_first_run)
        self.first.theme_toggle.connect(self.toggle_theme)
        self.first.ai.changed.connect(self.ai_changed)
        self.root.addWidget(self.first)
        self.root.addWidget(self._build_app())
        self.set_theme(services.settings.get("app.theme") or "dark")
        self.ai_changed()
        self.downloader.changed.connect(self._parts_changed)

        if show_first_run is None: show_first_run = not services.settings.get("first_run_done")
        if show_first_run: self.start_first_run()
        else:
            self.root.setCurrentIndex(1); self.go("library")
        self._show_parts_bar()
        self.downloader.look()                 # fetches nothing: that waits for the button

    # ---------------------------------------------------------------- building
    def _build_app(self):
        app = QWidget(); app.setObjectName("page")
        lay = QHBoxLayout(app); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)

        rail = QFrame(); rail.setObjectName("rail"); rail.setFixedWidth(theme.RAIL_WIDTH)
        rl = QVBoxLayout(rail); rl.setContentsMargins(12, 16, 12, 16); rl.setSpacing(4)
        brand = w.label("The Studio", wrap=False); brand.setObjectName("brand"); rl.addWidget(brand)
        self.rail_group = QButtonGroup(self); self.rail_group.setExclusive(True)
        self.rail = {}

        def rail_button(view, text):
            b = QPushButton(text); b.setProperty("rail", "true"); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=view: self.go(v))
            self.rail_group.addButton(b); self.rail[view] = b; rl.addWidget(b)

        rail_button("library", "My videos")
        self.rail_label = w.label("This video", wrap=False); self.rail_label.setObjectName("raillbl"); rl.addWidget(self.rail_label)
        for n, (view, text) in enumerate(ROOMS, 1): rail_button(view, "%d   %s" % (n, text))
        rail_button("podcast", "Podcast")
        rl.addStretch(1)
        rail_button("ai", "Your AI")
        rail_button("settings", "Settings")
        lay.addWidget(rail)

        main = QWidget(); ml = QVBoxLayout(main); ml.setContentsMargins(0, 0, 0, 0); ml.setSpacing(0)
        top = QFrame(); top.setObjectName("top"); tl = QHBoxLayout(top); tl.setContentsMargins(24, 12, 24, 12); tl.setSpacing(12)
        self.top_title = w.OneLine("My videos"); self.top_title.setObjectName("toptitle")
        self.ai_chip = QPushButton("No AI"); self.ai_chip.setObjectName("ai_chip"); self.ai_chip.setProperty("pillbtn", "plain")
        self.ai_chip.setCursor(Qt.PointingHandCursor); self.ai_chip.setToolTip("Your AI: press to change")
        self.ai_chip.clicked.connect(lambda _=False: self.go("ai"))
        self.job_chip = w.Pill("", "work"); self.job_chip.hide()
        tl.addWidget(self.top_title); tl.addWidget(self.ai_chip); tl.addWidget(self.job_chip); tl.addStretch(1)
        self.theme_btn = w.button("Light / dark", small=True, on=self.toggle_theme, name="theme"); tl.addWidget(self.theme_btn)
        ml.addWidget(top)
        self.notice = w.Box("banner", "plain", pad=10); self.notice_text = w.label("", size="small")
        self.notice.lay.addWidget(w.row((self.notice_text, 1), w.button("Close", "quiet", small=True, on=lambda: self.say(""))))
        holder = QWidget(); hl = QVBoxLayout(holder); hl.setContentsMargins(24, 12, 24, 0); hl.addWidget(self.notice)
        self.notice_holder = holder; holder.hide()
        ml.addWidget(holder)

        self.parts_bar = DownloadBar(self.downloader, self.services.fake)
        self.parts_holder = QWidget(); pl = QVBoxLayout(self.parts_holder); pl.setContentsMargins(24, 12, 24, 0)
        pl.addWidget(self.parts_bar); self.parts_holder.hide()
        ml.addWidget(self.parts_holder)

        self.views = QStackedWidget(); ml.addWidget(self.views, 1)
        self.library = Library(self.services)
        self.library.open_project.connect(self.open_project)
        self.library.new_project.connect(self.new_project)
        self.library.open_folder.connect(self.open_a_folder)
        self.library.open_sample.connect(self.open_sample)
        self.ai_view = ai_page.AiPage(self.services, to_experts=True); self.ai_view.experts.connect(self.show_experts)
        self.ai_view.changed.connect(self.ai_changed)
        self.ai_view.carry_on.connect(lambda: self.go("library"))
        self.settings_view = SettingsPage(self.services)
        self.settings_view.theme_picked.connect(self.set_theme)
        self.settings_view.show_tour.connect(self.start_first_run)
        self.settings_view.go_ai.connect(lambda: self.go("ai"))
        self.rooms = {"script": ScriptRoom(self), "record": RecordRoom(self), "edit": EditRoom(self),
                      "review": ReviewRoom(self), "publish": PublishRoom(self), "podcast": PodcastRoom(self)}
        self.pages = dict(self.rooms, library=self.library, ai=self.ai_view, settings=self.settings_view)
        for page in self.pages.values(): self.views.addWidget(page)
        for page in self.pages.values():                     # the wheel scrolls the page, and changes nothing it passes over
            for kind in (QComboBox, QAbstractSpinBox, QSlider): calm(*page.findChildren(kind))
        lay.addWidget(main, 1)
        return app

    # ---------------------------------------------------------------- moving about
    def go(self, view):
        if self.view == "script" and not self.rooms["script"].save():
            return
        if view in self.rooms and self.project is None:
            view = "library"
            self.library.say("Open a video first, or press New video to start one.", "warn")
        elif view == "library":
            self.library.say("")
        self.view = view
        page, place = self.pages[view], self.library.place()
        if view == "edit": self.downloader.look()              # another Blender may have been chosen since
        if view in self.rooms: page.set_project(self.project)
        if hasattr(page, "refresh"): page.refresh()
        self.views.setCurrentWidget(page)
        self.rail[view].setChecked(True)
        if view == "script" and not page.words.isReadOnly():
            page.words.setFocus()
        if view == "library": page.set_place(place)
        name = (": " + self.project.name) if self.project is not None and view in self.rooms else ""
        self.top_title.setText(TITLES[view] + name)
        self.rail_label.setText("This video" if self.project is None else self.project.name[:22])
        if view != self.view_with_notice: self.say("")

    view_with_notice = None

    def say(self, text, kind="plain"):
        """One line under the top bar: what just happened, in plain words."""
        self.notice_text.setText(text); self.notice.set_style("banner", kind)
        self.notice_holder.setVisible(bool(text))
        self.view_with_notice = self.view if text else None

    # ---------------------------------------------------------------- projects
    def set_project(self, project, room=None):
        if self.view == "script" and not self.rooms["script"].save():
            return False
        if self.project is not None and self.job_room is not None and project is not self.project:
            self.go(self.job_room_name()); self.say(self._still_working() + " before you open another video.", "warn"); return False
        self.project = project
        interrupted = [] if self.services.fake else self.services.jobs.interrupted(project.folder)
        last = project.data.get("last_job") or {}
        for record in interrupted:
            if record.id == last.get("id"):
                project.record_job(record.id, record.kind, record.state)
            if record.state == "done":                         # its finished video is back in its place
                params, now = record.params, {k: project.data.get(k) for k in ("kept_edit", "reviewed", "last_job")}; kept = now["kept_edit"]
                project.record_edit(params["out"], record.id, "done", params.get("take") or "", {k: v for k, v in params.items() if k not in ("take", "out")})
                if kept and project.edit(kept) and (versions.number(kept) or 0) > (versions.number(params["out"]) or 0): project.data.update(now); project.save()      # a newer one was made since
        self.services.remember(project.folder)
        for r in self.rooms.values():
            r.set_project(project)
        self.rooms["edit"].shown_edit = None
        self.rooms["edit"].stack.setCurrentWidget(self.rooms["edit"].setup)
        self.go(room or "edit")
        if any(r.state == "done" for r in interrupted):
            self.say("An earlier job was stopped while it made a video once more. The finished video is kept, under Other versions in Edit.", "ok")
        elif interrupted:
            self.say("An earlier job was interrupted. Your recording is safe. You can start it again.", "warn")
        elif project.came_from == "bak":
            self.say("This video's index file was damaged, so the copy from just before was used. Your recordings are untouched.", "warn")
        elif project.came_from == "rebuilt":
            self.say("The Studio read this folder and made its index. No file was moved or changed. Select a version under Other versions in Edit.", "ok")
        return True

    def open_project(self, folder, room="edit"):
        if self.project is not None and os.path.normcase(self.project.folder) == os.path.normcase(os.path.abspath(folder)):
            self.go(room); return self.project
        try:
            project = Project.open(folder)
        except (ProjectError, OSError) as e:
            self.library.say(str(e), "bad"); self.go_library_keep_message(); return None
        return project if self.set_project(project, room) else None

    def show_experts(self):
        self.go("settings")
        if self.view == "settings": self.settings_view.show_experts()

    def go_library_keep_message(self):
        text, kind = self.library.msg_text.text(), self.library.msg.property("banner")
        self.go("library"); self.library.say(text, kind)

    def _still_working(self): return "The Studio is still working on \"%s\". Wait for it, or stop it," % self.project.name

    def new_project(self, name):
        if self.project is not None and self.job_room is not None:
            self.library.created(self._still_working() + " before you start another video."); return None
        try:
            project = Project.create(name, w_ensure(self.services.projects_dir()))
        except (ProjectError, OSError) as e:
            self.library.created(str(e)); return None
        s = self.services.settings
        project.data["options"].update({"shapes": list(s.get("edit.shapes") or ["16x9", "9x16"]), "look": s.get("edit.look") or "none"})
        project.save()
        self.library.created()
        self.set_project(project, "script")
        return project

    def open_a_folder(self):
        folder = self.services.pick_folder("Open a folder of recordings")
        if folder: return self.open_project(folder, "edit")

    def open_sample(self):
        try:
            project, stand_in = sample.open_sample(self.services)
        except (ProjectError, OSError) as e:
            self.library.say(str(e), "bad"); self.go_library_keep_message(); return None
        if self.set_project(project, "edit") and stand_in:
            self.say("The sample recording is a stand-in for now: the real one is not in this copy of the Studio yet.", "warn")
        return project

    def project_changed(self):
        """A choice was made in a room: the state may have moved."""
        if self.project is not None: self.project.save()

    # ---------------------------------------------------------------- jobs, seen from outside the room
    def job_room_name(self):
        for name, room in self.rooms.items():
            if room is self.job_room: return name
        return "edit"

    def job_started(self, room, job):
        self.job_room = room
        self.job_chip.set("Working", "work"); self.job_chip.show()
        job.step.connect(lambda n, total, _text: self.job_chip.set("Working, step %d of %d" % (n, total), "work"))
        job.ask.connect(lambda _id, _q: self._job_asks())
        if self.project is not None: self.library.working = (self.project.folder, "Working", self.job_room_name())

    def _job_asks(self):
        self.job_chip.set("Needs you: a question", "warn")
        if self.view != self.job_room_name():
            self.go(self.job_room_name())
            self.say("The Studio has a question for you about the video it is working on.", "warn")
        elif self.job_room is not None: self.job_room.refresh()          # in this room, but perhaps not on the page that asks

    def job_ended(self, room, job, status):
        finished_room = self.job_room_name()
        self.job_room = None
        self.library.working = None
        if self._closing:
            self.job_chip.hide()
            self._resume_close()
            return
        words = {"done": ("Finished", "ok"), "failed": ("Stopped: something went wrong", "bad"), "cancelled": ("Stopped", "plain")}[status]
        self.job_chip.set(*words)
        if status == "done": self.job_chip.hide()
        if self.view != finished_room and status != "cancelled":
            own_words = getattr(room, "ended_words", None)       # a room whose job makes no video says so itself
            if own_words: message = own_words(status)
            elif finished_room == "review":
                title = versions.label(room.reviewed_folder)
                message = (f"Review ended for {title}. No new video was made." if status == "done"
                           else f"Review of {title} failed. Open Review to see why.")
            elif finished_room == "edit" and room.away_words(job, status):
                message = room.away_words(job, status)
            elif status == "done":
                title = versions.label(self.project.data.get("kept_edit"))
                message = f"{title} is ready. Open Edit to watch or export it."
                if (self.project.kept() or {}).get("stand_in"):
                    message = f"{title} is a sample. No playable video was made."
                if self.view in ("review", "publish"):
                    self.rooms[self.view].refresh()
            else:
                message = "Making the video did not work. Open Edit to see why."
            self.say(message, "ok" if status == "done" else "bad")
        if self.view == "library": self.library.refresh()
        if self.view == "edit" and finished_room != "edit": self.rooms["edit"].update_extras()

    # ---------------------------------------------------------------- first run, theme, the AI chip
    def start_first_run(self):
        self.first.show_step(0)
        self.root.setCurrentIndex(0)
        if not self.services.setup.busy(): self.downloader.reset()
        self.first.bar.draw()

    def end_first_run(self, then):
        self.services.settings.set("first_run_done", True)
        self.root.setCurrentIndex(1)
        if then == "sample": self.open_sample()
        else: self.go("library")

    def _show_parts_bar(self):
        self.parts_holder.setVisible(not self.services.parts_ready())

    def _parts_changed(self):
        self._show_parts_bar()
        if self.view in ("edit", "podcast"): self.rooms[self.view].update_make()
        self.rooms["record"].parts_changed()

    def set_theme(self, name):
        name = name if name in theme.THEMES else "dark"
        self.theme = name
        self.services.settings.set("app.theme", name)
        app = QApplication.instance()
        app.setStyleSheet(theme.qss(name))
        app.setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus)      # the system's black ones are lost on dark

    def toggle_theme(self):
        self.set_theme("light" if self.theme == "dark" else "dark")

    def ai_changed(self):
        words, kind = ai_page.chip_words(self.services.providers)
        self.ai_chip.setText("●  " + words)
        self.ai_chip.setProperty("pillbtn", kind); w.restyle(self.ai_chip)
        if self.view == "review": self.rooms["review"].refresh()

    def ai_name(self):
        return ai_page.ai_name(self.services.providers)

    def _resume_close(self):
        self._closing = False
        QTimer.singleShot(0, self.close)

    def closeEvent(self, event):
        """Closing the window: an open question is a no, and a running job is stopped."""
        dialog = self.rooms["record"].dialog
        if dialog is not None:
            event.ignore()
            self.rooms["record"].explain_close()
            return
        copies = [work for room in self.rooms.values() for work in room.copies()]
        if copies:
            event.ignore()
            if not self._closing:
                self._closing = True
                self.say("Finishing the copy before closing.")
                copies[0].finished.connect(self._resume_close)
            return
        if self.job_room is not None:
            event.ignore()
            if not self._closing:
                self._closing = True
                self.job_chip.set("Stopping...", "work")
                self.job_room.leaving_app()
            return
        self.rooms["edit"].cuts.leave()                        # a caption that is typed but not yet put in
        # A running job can still be reading this script. Save after its completion signal.
        if not self.rooms["script"].save(closing=True):
            event.ignore()
            return
        if self.services.setup.busy(): self.services.setup.cancel()
        if self.services.check is not None: self.services.check.stop()
        self.rooms["edit"].music.free_card.stop_all()          # a track on its way is let go
        super().closeEvent(event)


def w_ensure(folder):
    os.makedirs(folder, exist_ok=True)
    return folder
