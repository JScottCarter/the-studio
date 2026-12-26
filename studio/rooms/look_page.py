"""The Look page: a style picked while the picture plays, and every slider behind "Fine-tune".
SPDX-License-Identifier: GPL-3.0-or-later

Opened from Edit with a recording (open_take), or with a camera (open_camera, then page.view.show_frame for each picture).
What was chosen comes back through `used`: {"look": name, "look_settings": every slider or None, "look_light": the light on the face or None, "beauty": 0 to 100,
"look_changed": the person moved a slider}. The sliders win over the name; the name says where they started. Without sliders
the name alone counts: "none", or a style that is still to be fitted.
"""
import os
import re
from threading import Event
from time import monotonic

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QInputDialog, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QStyle, QGridLayout, QWidget, QFrame)

from studio.look import spec
from studio.shell import theme, widgets as w

from .base import picture_styles
from .look_view import LookView
from .pages import Pages

SIDE, SIDE_LEAST = 330, 264                 # width of the right side, and on a small screen
GROUPS = [
    ("White balance", ("Temperature", "Tint")),
    ("Tone", ("Exposure", "Contrast", "Highlights", "Shadows", "Whites", "Blacks")),
    ("Presence", ("Clarity", "Vibrance", "Saturation")),
    ("Split toning", ("Shadow Hue", "Shadow Saturation", "Highlight Hue", "Highlight Saturation", "Balance")),
    ("Detail", ("Sharpening", "Sharpen Radius", "Noise Reduction")),
    ("Effects", ("Vignette", "Vignette Feather")),
    ("Background blur", ("Background Blur", "Focus Depth", "Focus Falloff")),
]
UNITS = {"Temperature": "K", "Exposure": "EV", "Shadow Hue": "°", "Highlight Hue": "°", "Sharpen Radius": "px", "Beauty strength": "%"}
STEPS = {"Temperature": 50, "Exposure": .05, "Sharpen Radius": .1}
BEAUTY = "Beauty strength"
# the finished video can darken its corners, not lighten them
LIMITS = dict(spec.CONTROLS, **{BEAUTY: (0, 0, 100), "Vignette": (0, -100, 0)})
ABOUT = {
    BEAUTY: "Softens skin and takes down shine.",
    "Temperature": "Lower is cooler and bluer. Higher is warmer.",
    "Tint": "Takes out a green or a pink cast.",
    "Exposure": "Makes the whole picture darker or lighter.",
    "Contrast": "The difference between dark and light.",
    "Highlights": "The light parts, such as a bright forehead.",
    "Shadows": "The dark parts, such as hair and dark clothes.",
    "Whites": "How bright the brightest points are.",
    "Blacks": "How dark the darkest points are.",
    "Clarity": "Makes edges and texture stand out. Below zero is softer.",
    "Vibrance": "Strengthens the pale colors and leaves the strong ones.",
    "Saturation": "Strengthens every color. All the way down is black and white.",
    "Shadow Hue": "The color laid over the dark parts.",
    "Shadow Saturation": "How much of that color.",
    "Highlight Hue": "The color laid over the light parts.",
    "Highlight Saturation": "How much of that color.",
    "Balance": "Which of the two colors reaches further.",
    "Sharpening": "Makes fine lines crisper.",
    "Sharpen Radius": "How wide the crisper lines are.",
    "Noise Reduction": "Takes out grain from a dark room.",
    "Vignette": "Darkens the corners.",
    "Vignette Feather": "How softly the corners fade.",
    "Background Blur": "How soft the room behind you is.",
    "Focus Depth": "How near something has to be to stay sharp.",
    "Focus Falloff": "How slowly it gets softer behind that.",
}
STYLE_WORDS = {
    "none": "The original picture.", "natural": "Like the room looked, a little cleaner.", "documentary": "Warm and calm, with a soft background.",
    "dramatic": "Dark corners and strong contrast.", "executive": "Cool and tidy.", "beauty": "Bright, soft and warm.",
    "glamour": "A soft glow on the face and a very soft background.", "podcast": "Warm, like a lamp-lit studio.",
    "broadcast": "Crisp and colorful, like television.", "educational": "Light and clear.", "monochrome": "Black and white.",
    "custom": "Your own exposure, contrast and blur.", "cinematic": "Cool shadows and warm skin, like a film.", "even": "Light spread evenly.",
}


# ---------------------------------------------------------------- numbers
def step_of(name):
    return STEPS.get(name, 1)


def words_of(name, value):
    """A slider's value as its box shows it."""
    default, least, _ = LIMITS[name]
    text = "%.2f" % value if name == "Exposure" else "%.1f" % value if step_of(name) < 1 else "%d" % round(value)
    if least < 0 and value > 0 and float(text): text = "+" + text
    unit = UNITS.get(name, "")
    return text + (unit if unit in ("°", "%") else " " + unit if unit else "")


def number_from(name, text):
    """What was typed, with or without its unit, "0,5" as well as "0.5", inside the slider's range. None: not a number."""
    text = text.strip().lower().replace("\u2212", "-")
    unit = UNITS.get(name, "").lower()
    if unit and text.endswith(unit): text = text[:-len(unit)].strip()
    _, least, most = LIMITS[name]
    if most >= 1000 and re.fullmatch(r"\+?\d{1,3}[ ,.]\d{3}", text): text = re.sub("[ ,.]", "", text)      # 6,500 K
    if not re.fullmatch(r"[+-]?(\d+([.,]\d*)?|[.,]\d+)", text): return None
    return min(most, max(least, float(text.replace(",", "."))))


# ---------------------------------------------------------------- where the sliders of a style come from
def own_looks():
    """studio/look/looks.py, the person's own looks, or None when this copy has none."""
    try: from studio.look import looks
    except ImportError: return None
    return looks


def plain(look, custom=None):
    """The sliders of a look before it is fitted to a recording. ValueError when it is not there."""
    if look == "none": return spec.clean({})
    looks = own_looks()
    if look.startswith("style:"):
        from studio.jobs import styles
        return spec.clean((looks or styles).recipe(spec.clean({}), look[6:].capitalize(), custom))
    try:
        if looks is None: raise LookupError
        return spec.clean(looks.load(look))
    except (OSError, ValueError, LookupError, TypeError): raise ValueError("This look could not be opened.") from None


def light_of(look):
    """"glamour", "dramatic" or "": what this look does to the light on the face."""
    looks = own_looks()
    return looks.light(look) if looks else look.removeprefix("style:")


def fitted(look, take, images, custom, model, stop):
    """(sliders, lines): a style fitted to the face and the light in a recording, or in pictures of the camera."""
    try: from studio.look import fit
    except ImportError: return None                 # nothing to fit with: the video's own maker does it
    settings, log = (fit.fit(take, look[6:], model=model, stop=stop, custom=custom) if take
                     else fit.fit_picture(images, look[6:], custom=custom))
    return spec.clean(settings), log


# ---------------------------------------------------------------- one slider
class _Slider(QSlider):
    """The wheel scrolls the page: a slider must not change because it was passed on the way down."""
    reset = Signal()

    def wheelEvent(self, event): event.ignore()

    def mouseDoubleClickEvent(self, event): self.reset.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace): self.reset.emit()
        else: super().keyPressEvent(event)


class _TimeSlider(QSlider):
    """A press goes straight to that moment."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), round(event.position().x()) - 8, max(1, self.width() - 16)))
        super().mousePressEvent(event)


class _Name(w.QLabel):
    reset = Signal()

    def mouseDoubleClickEvent(self, _event): self.reset.emit()


class Row(QWidget):
    changed = Signal(str, float)
    let_go = Signal()

    def __init__(self, name):
        super().__init__()
        self.name, self.value = name, None
        default, least, most = LIMITS[name]
        self.label, self.slider, self.box = _Name(name), _Slider(Qt.Horizontal), QLineEdit()
        self.label.setProperty("size", "small")
        self.slider.setRange(0, round((most - least) / step_of(name)))
        self.slider.setPageStep(10)
        tip = "%s\nDouble-click for the default, %s." % (ABOUT[name], words_of(name, default))
        for thing in (self.label, self.slider): thing.setToolTip(tip)
        self.slider.setAccessibleName(name)
        self.slider.setAccessibleDescription(ABOUT[name] + " Press Delete for the default, %s." % words_of(name, default))
        self.box.setAccessibleName(name + ", number")
        self.box.setToolTip("%s to %s" % (words_of(name, least), words_of(name, most)))
        self.box.setFixedWidth(86); self.box.setAlignment(Qt.AlignRight)
        self.label.setBuddy(self.slider)
        lay = QGridLayout(self); lay.setContentsMargins(0, 2, 0, 2); lay.setHorizontalSpacing(8); lay.setVerticalSpacing(0)
        lay.addWidget(self.label, 0, 0); lay.addWidget(self.slider, 1, 0); lay.addWidget(self.box, 0, 1, 2, 1, Qt.AlignVCenter)
        self.slider.valueChanged.connect(lambda n: self._set(least + n * step_of(name)))
        self.slider.sliderReleased.connect(self.let_go)
        self.box.editingFinished.connect(self._typed)
        for thing in (self.label, self.slider): thing.reset.connect(lambda: self._set(default))

    def _set(self, value):
        value = round(float(value), 3)
        if value != self.value:
            self.show_value(value); self.changed.emit(self.name, value)

    def _typed(self):
        value = number_from(self.name, self.box.text())
        # the box shows a rounded number: leaving it alone must not round the value too
        if value is not None and self.box.text() != words_of(self.name, self.value): self._set(value)
        self.box.setText(words_of(self.name, self.value))

    def show_value(self, value):
        self.value = value
        _, least, _ = LIMITS[self.name]
        self.slider.blockSignals(True); self.slider.setValue(round((value - least) / step_of(self.name))); self.slider.blockSignals(False)
        self.box.setText(words_of(self.name, value))


# ---------------------------------------------------------------- the page
class LookPage(w.Box):
    used = Signal(object)
    left = Signal()

    def __init__(self, services, parent=None):
        super().__init__("page_part", pad=0, spacing=12)
        if parent is not None: self.setParent(parent)
        self.services, self.take, self.custom, self.calibrated = services, None, None, None
        self.history, self.at, self.opened_with = [], -1, None
        self.last_key, self.last_time = None, 0.0
        self.fits, self.job, self.job_stop, self.job_look = {}, None, None, None          # look -> its fitted sliders, for this recording
        self.refused = False                 # the person pressed Cancel: no fit again on its own until a style is picked

        self.title = w.label("Preview look", h=1, wrap=False)
        self.undo_button = w.button("Undo", small=True, on=self.undo, name="look_undo")
        self.redo_button = w.button("Redo", small=True, on=self.redo, name="look_redo")
        self.add(w.row(self.title, "stretch", self.undo_button, self.redo_button))

        # ---- left: the picture
        self.view = LookView()
        self.view.opened.connect(self._opened); self.view.moved.connect(self._moved)
        self.view.played.connect(lambda on: self.play.setText("Pause" if on else "Play"))
        self.play = w.button("Play", small=True, on=self._play, name="look_play"); self.play.setFixedWidth(76)
        self.time = _TimeSlider(Qt.Horizontal); self.time.setObjectName("look_time"); self.time.setAccessibleName("Place in the recording")
        self.time.valueChanged.connect(self._seek)
        self.clock = w.label("0:00", tone="dim", size="small", wrap=False)
        self.fps = 30.0
        self.times = w.row(self.play, (self.time, 1), self.clock)
        self.before = w.button("Hold for before", small=True, name="look_before")
        self.before.setToolTip("Shows the original while you hold it down. The B key does the same.")
        self.before.pressed.connect(lambda: self.view.hold_before(True)); self.before.released.connect(lambda: self.view.hold_before(False))
        self.compare = w.button("Compare", small=True, name="look_compare"); self.compare.setCheckable(True)
        self.compare.setToolTip("The original on the left, the look on the right. Drag the line in the picture.")
        self.compare.toggled.connect(self.view.compare)
        self.note = w.label("", tone="warn", size="small"); self.note.hide()
        self.view.note.connect(self._noted)
        left = w.col(self.view, self.times, w.flow(self.before, self.compare), self.note, spacing=8)
        left.layout().setStretch(0, 1)
        left.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # ---- right: styles, or the sliders
        self.tabs = w.Seg([("styles", "Styles"), ("tune", "Fine-tune")])
        self.tabs.changed.connect(self.show_tab)
        self.side = Pages()
        self._build_styles(); self._build_sliders()
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = w.col(self.side, "stretch", margins=(0, 0, 8, 0)); inner.setObjectName("page")
        self.scroll.setWidget(inner)
        right = w.col(self.tabs, self.scroll, spacing=8); right.setMinimumWidth(SIDE_LEAST); right.setMaximumWidth(SIDE)
        right.layout().setStretch(1, 1)
        self.middle = w.row((left, 1), right, spacing=16)
        self.add(self.middle)

        self.msg = w.label("Your recording stays as it is. The look goes on your next video.", tone="dim", size="small")
        self.use = w.button("Use this look", "primary", on=self._use, name="use_look")
        self.add(w.row(w.button("Back", on=self._back, name="look_back"), (self.msg, 1), self.use))
        for keys, do in ((QKeySequence.Undo, self.undo), (QKeySequence.Redo, self.redo)):
            QShortcut(QKeySequence(keys), self, do, context=Qt.WidgetWithChildrenShortcut)
        QApplication.instance().aboutToQuit.connect(lambda: self.leave(wait=True))
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo, context=Qt.WidgetWithChildrenShortcut)

    # ---- building
    def _build_styles(self):
        self.pick_group = QButtonGroup(self); self.pick_group.setExclusive(True)
        self.picks = {}
        self.style_note = w.label("", tone="dim", size="small")
        self.auto = w.button("Auto", small=True, on=self.fit_again, name="look_auto")
        self.auto.setToolTip("Measures your face and the light in the room and fits the style to them")
        self.stop_fit = w.button("Cancel", small=True, on=self.refuse_fit, name="look_cancel_fit"); self.stop_fit.hide()
        self.auto_note = w.label("", tone="dim", size="small")
        self.styles_grid, self.shipped_grid, self.own_grid = w.CardGrid(2, 8), w.CardGrid(2, 8), w.CardGrid(2, 8)
        self.shipped_title = w.label("More looks", h=3)
        self.own_none = w.label("None yet. Change a slider under Fine-tune, then save it here with a name.", tone="dim", size="small")
        self.save_as = w.button("Save as…", small=True, on=self.save_look, name="look_save")
        self.rename = w.button("Rename", small=True, on=self.rename_look, name="look_rename")
        self.delete = w.button("Delete", small=True, on=self.delete_look, name="look_delete")
        self.own_part = w.col(w.rule(), w.label("Your looks", h=3), self.own_grid, self.own_none, w.flow(self.save_as, self.rename, self.delete),
                              spacing=10)
        self.styles_page = w.col(self.styles_grid, self.style_note, w.row(self.auto, self.stop_fit, (self.auto_note, 1)),
                                 self.own_part, w.rule(), self.shipped_title, self.shipped_grid, spacing=10)
        self.side.addWidget(self.styles_page)

    def _build_sliders(self):
        self.rows = {}
        parts = [w.label("Double-click a slider, or press Delete on it, for its default.", tone="dim", size="small")]
        for group, names in [("Skin", (BEAUTY,))] + GROUPS:
            heading = w.label(group, h=3); heading.setContentsMargins(0, 10, 0, 0); parts.append(heading)
            for name in names:
                row = self.rows[name] = Row(name)
                row.changed.connect(self._moved_slider); row.let_go.connect(self._let_go)
                parts.append(row)
        self.sliders_page = w.col(*parts, spacing=4)
        self.side.addWidget(self.sliders_page)

    def set_theme(self, name):
        self.setStyleSheet(
            "QPushButton#pick { background: %(surface)s; border: 1px solid %(line)s; padding: 6px 10px; font-size: 14px; text-align: left; }"
            "QPushButton#pick:hover { border-color: %(dim)s; }"
            "QPushButton#pick:focus { border: 2px solid %(accent)s; padding: 5px 9px; }"
            "QPushButton#pick:checked { background: %(accent_soft)s; border-color: %(accent)s; font-weight: 600; }"
            "QPushButton#look_compare:checked { background: %(accent_soft)s; border-color: %(accent)s; }"
            "QLineEdit { padding: 4px 8px; font-size: 14px; }"
            "QSlider { min-height: 22px; background: transparent; }"
            "QSlider::groove:horizontal { height: 4px; background: %(line)s; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 14px; height: 14px; margin: -6px 0; background: %(dim)s; border: 1px solid %(bg)s; border-radius: 8px; }"
            "QSlider::handle:horizontal:hover { background: %(text)s; }"
            "QSlider::handle:horizontal:focus { background: %(accent)s; }"
            "QSlider::handle:horizontal:disabled { background: %(line)s; }" % theme.tokens(name))

    def show_tab(self, tab):
        self.tabs.set(tab)
        self.side.setCurrentWidget(self.sliders_page if tab == "tune" else self.styles_page)
        self.scroll.verticalScrollBar().setValue(0)

    def fit(self, height):
        """The picture takes the height the window has, so the buttons below it stay in sight."""
        self.middle.setFixedHeight(max(400, height))

    # ---- opening
    def open_take(self, path, choice, fix=None):
        """choice: what `used` gives, and "custom", the three numbers of the style Custom. fix: see look_view.TakeFrames."""
        self.times.show()
        self._start(str(path), choice)
        ffmpeg = self.services.setup.tools().get("ffmpeg")
        probe = os.path.join(os.path.dirname(ffmpeg), "ffprobe" + os.path.splitext(ffmpeg)[1]) if ffmpeg else ""
        self.view.show_take(path, probe if os.path.isfile(probe) else None, fix=fix)

    def open_camera(self, choice):
        self.times.hide()
        self.view.empty = "Waiting for the camera…"
        self._start(None, choice)

    def _start(self, take, choice):
        self.cancel_fit()
        if take != self.take: self.fits = {}
        elif choice.get("custom") != self.custom: self.fits.pop("style:custom", None)      # fitted with the numbers from before
        self.view.set_tools(self.services.setup.tools())
        # Coming back to the same recording with nothing else picked meanwhile: what was tried is still here
        same = self.opened_with == (take, choice) and self.history
        self.take, self.custom, self.opened_with = take, choice.get("custom"), (take, dict(choice))
        self.fill_picks()
        self.show_tab("styles")
        if same:
            self._show()
            if not self.refused: self._fit_if_new()
            return
        self.refused = False
        look, settings = choice.get("look") or "none", choice.get("look_settings")
        problem = ""
        if settings is None or look == "none":
            settings = self.fits.get(look)
            try: settings = settings or plain(look, self.custom)
            except ValueError as e: problem, look, settings = str(e), "none", plain("none")
        elif not choice.get("look_changed"): self.fits[look] = spec.clean(settings)
        touched = bool(choice.get("look_changed")) and look != "none"
        light = choice.get("look_light") if choice.get("look_settings") and look != "none" else None
        self.history, self.at = [dict(look=look, light=light_of(look) if light is None else light, settings=spec.clean(settings), beauty=int(choice.get("beauty") or 0), touched=touched)], 0
        self._show()
        if problem: self.auto_note.setText(problem)
        elif not touched: self._fit_if_new()

    def state(self):
        return self.history[self.at]

    def leave(self, wait=False):
        """Let go of the recording and stop the work. wait: until it has stopped, when the app closes."""
        self.cancel_fit()
        self.view.close_view(wait)
        if wait and self.job is not None: self.job.wait(10000)

    # ---- the list of looks
    def fill_picks(self):
        for button in self.picks.values(): self.pick_group.removeButton(button)
        self.picks = {}
        parts = {"styles": [], "shipped": [], "own": []}
        for look, words in picture_styles():
            b = QPushButton(words.replace("&", "&&")); b.setObjectName("pick"); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setAccessibleName("Look: " + words)
            about = STYLE_WORDS.get(look.removeprefix("style:"), "")
            b.setToolTip(w.plain_tip(about or words)); b.setAccessibleDescription(about)
            b.clicked.connect(lambda _=False, v=look: self.pick(v))
            b.setMinimumWidth(116)
            # a long name of one's own must not make the page wider
            if len(words) > 16: b.setText(words[:15].rstrip().replace("&", "&&") + "…"); b.setToolTip(w.plain_tip(words))
            self.pick_group.addButton(b); self.picks[look] = b
            parts["own" if look.startswith("saved:") else "styles" if look == "none" or look.startswith("style:") else "shipped"].append(b)
        self.styles_grid.fill(parts["styles"]); self.shipped_grid.fill(parts["shipped"]); self.own_grid.fill(parts["own"])
        self.own_none.setVisible(not parts["own"]); self.own_grid.setVisible(bool(parts["own"]))
        self.own_part.setVisible(own_looks() is not None)
        self.shipped_title.setVisible(bool(parts["shipped"]))

    def pick(self, look):
        """A style, at once as it is and a moment later fitted to this face and light."""
        self.cancel_fit(); self.refused = False
        try: settings = self.fits.get(look) or plain(look, self.custom)
        except ValueError as e: self.auto_note.setText(str(e)); self._show(); return
        self._change(dict(look=look, light=light_of(look), settings=settings, beauty=self.state()["beauty"], touched=False))
        if look == "style:custom": self.show_tab("tune")
        self._fit_if_new()

    # ---- Auto
    def _fit_if_new(self):
        s = self.state()
        if s["look"].startswith("style:") and s["look"] not in self.fits and not s["touched"]: self.start_fit()

    def fit_again(self):
        self.fits.pop(self.state()["look"], None)
        self.start_fit()

    def start_fit(self):
        look = self.state()["look"]
        if self.job is not None or not look.startswith("style:"): return
        images = []
        if self.take is None:
            raw = getattr(self.view.painter, "raw", None)
            if raw is None: self.auto_note.setText("Wait for the camera picture, then press Auto."); return
            images = [raw]
        stop, take, custom, model = Event(), self.take, self.custom, self.services.setup.tools().get("matte")
        self.job_stop, self.job_look, self.refused = stop, look, False
        self.job = w.Work(lambda: fitted(look, take, images, custom, model, stop), self)
        self.job.done.connect(lambda result, problem: self._fitted(look, take, stop, result, problem))
        self.job.finished.connect(self._fit_ended)
        self.auto_note.setText("Fitting to your face and light…")
        self.auto.hide(); self.stop_fit.show()
        self.job.start()

    def refuse_fit(self):
        self.refused = True; self.cancel_fit()

    def cancel_fit(self):
        if self.job is None: return
        self.job_stop.set()
        self.auto_note.setText("")
        self.stop_fit.hide(); self.auto.show(); self.auto.setEnabled(False)

    def _fitted(self, look, take, stop, result, problem):
        if stop.is_set() or take != self.take: return
        if result is None and not problem: self.auto_note.setText(""); return
        if problem:
            self.auto_note.setText("Could not fit it here. The plain style is used."); return
        settings, log = result
        self.auto_note.setText("Fitted to this picture." if take is None else "Fitted to this recording.")
        self.auto_note.setToolTip("\n".join(log))
        self.fits[look] = spec.clean(settings)
        now = self.state()
        if now["look"] == look:
            # the pick and its fit are one step for Undo
            key = "fit" if now["touched"] else "pick"
            self._change(dict(now, settings=self.fits[look], touched=False), key, join=key == "pick")

    def _fit_ended(self):
        job, stopped, self.job, self.job_stop = self.job, self.job_stop.is_set(), None, None
        job.deleteLater()
        self.stop_fit.hide(); self.auto.show(); self._show_buttons()
        # a style was picked, or the page opened again, while the last fit was still stopping. One that failed is not tried again
        if self.isVisible() and (self.state()["look"] != self.job_look or stopped and not self.refused): self._fit_if_new()

    # ---- changing and taking back
    def _change(self, state, key=None, join=False):
        if state == self.state(): self._show(); return
        now = monotonic()
        join = join or (key is not None and key == self.last_key and self.at and (now - self.last_time < .8 or key in self.rows and self.rows[key].slider.isSliderDown()))
        self.history = self.history[:self.at] + [state] if join else self.history[:self.at + 1] + [state]
        self.history = self.history[-200:]
        self.at = len(self.history) - 1
        self.last_key, self.last_time = key, now
        self._show()

    def _moved_slider(self, name, value):
        if self.job is not None: self.cancel_fit()                           # the person's own hand goes first
        now = self.state()
        look = "style:custom" if now["look"] == "none" and name != BEAUTY else now["look"]
        if name == BEAUTY: self._change(dict(now, beauty=int(value)), name)
        else: self._change(dict(now, look=look, settings=dict(now["settings"], **{name: value}), touched=True), name)

    def _let_go(self):
        self.last_key = None

    def undo(self):
        if self.at: self._step(-1)

    def redo(self):
        if self.at < len(self.history) - 1: self._step(1)

    def _step(self, by):
        self.cancel_fit(); self.at += by; self.last_key = None; self._show()

    def _show(self):
        """Buttons, sliders and picture as the state says."""
        s = self.state()
        for name, row in self.rows.items():
            value = s["beauty"] if name == BEAUTY else s["settings"][name]
            if row.value != value: row.show_value(value)
        self.pick_group.setExclusive(False)
        for look, b in self.picks.items(): b.setChecked(look == s["look"])
        self.pick_group.setExclusive(True)
        words = STYLE_WORDS.get(s["look"].removeprefix("style:"), "")
        if s["touched"] and s["look"] != "style:custom": words = (words + " Changed by you.").strip()
        self.style_note.setText(words); self.style_note.setVisible(bool(words))
        self.view.set_look(s["settings"], s["beauty"] if s["look"] != "none" else 0, s["light"])
        self._show_buttons()

    def _show_buttons(self):
        look = self.state()["look"]
        self.undo_button.setEnabled(self.at > 0); self.redo_button.setEnabled(self.at < len(self.history) - 1)
        self.auto.setEnabled(look.startswith("style:") and self.job is None)
        self.rows[BEAUTY].setEnabled(look != "none")
        own = look.startswith("saved:")
        self.rename.setVisible(own); self.delete.setVisible(own)
        self.save_as.setEnabled(look != "none")

    # ---- the picture's own buttons
    def _opened(self, frames, fps):
        self.fps = fps
        self.time.blockSignals(True); self.time.setRange(0, max(0, frames - 1)); self.time.blockSignals(False)
        self.time.setSingleStep(max(1, round(fps))); self.time.setPageStep(max(1, round(fps * 10)))

    def _moved(self, k):
        if not self.time.isSliderDown() and getattr(self.view.painter, "goto", None) is None:
            self.time.blockSignals(True); self.time.setValue(k); self.time.blockSignals(False)
        self.clock.setText("%s of %s" % (w.clock(self.time.value() / self.fps), w.clock((self.time.maximum() + 1) / self.fps)))

    def _seek(self, k):
        self.view.seek(k)

    def _play(self):
        self.view.pause() if self.view.playing() else self.view.play()

    def _noted(self, text):
        self.note.setText(text); self.note.setVisible(bool(text))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_B and not event.isAutoRepeat(): self.view.hold_before(True)
        elif event.key() == Qt.Key_Escape: self._back()
        else: super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_B and not event.isAutoRepeat(): self.view.hold_before(False)
        else: super().keyReleaseEvent(event)

    # ---- the person's own looks
    def ask_name(self, title, start=""):
        name, ok = QInputDialog.getText(self, title, "Name of this look:", QLineEdit.Normal, start)
        return name.strip() if ok else ""

    def ask_yes(self, title, text):
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _names(self):
        return {n.casefold(): n for n in own_looks().own()}

    def save_look(self):
        name = own_looks().tidy(self.ask_name("Save as"))
        if not name: return
        was = self._names().get(name.casefold())
        if was and not self.ask_yes("Save as", "You already have a look called “%s”. Replace it?" % was): return
        s = self.state()
        self._keep(lambda looks: looks.save(was or name, s["settings"], s["light"]), "Saved as “%s”.")

    def rename_look(self):
        old = self.state()["look"][6:]
        name = own_looks().tidy(self.ask_name("Rename", old))
        if not name or name == old: return
        was = self._names().get(name.casefold())
        if was and was != old: self.auto_note.setText("You already have a look called “%s”." % was); return

        def do(looks):
            kept = looks.save(name, looks.load("saved:" + old), light_of("saved:" + old))
            # On Windows "Office" and "office" are one file: deleting the old name would take the new one with it
            if name.casefold() != old.casefold(): looks.delete("saved:" + old)
            return kept
        self._keep(do, "Renamed to “%s”.", old)

    def _keep(self, do, said, old=None):
        """do: saves it and gives the name as it is kept."""
        try: look = "saved:" + do(own_looks())
        except (ValueError, LookupError, OSError) as e: self.auto_note.setText((e.args[0] if e.args and isinstance(e.args[0], str) else "") or "This look could not be saved."); return
        for i, s in enumerate(self.history):
            if old is not None and s["look"] == "saved:" + old: self.history[i] = dict(s, look=look)
        self.fill_picks()
        # after "Save as" these sliders are the look itself, no longer a changed style
        self._change(self.state() if old is not None else dict(self.state(), look=look, touched=False))
        self.auto_note.setText(said % look[6:])

    def delete_look(self):
        name = self.state()["look"][6:]
        if not self.ask_yes("Delete this look?", "“%s” will be gone from your looks. Videos you made with it stay as they are." % name): return
        try: own_looks().delete("saved:" + name)
        except (ValueError, LookupError, OSError) as e: self.auto_note.setText((e.args[0] if e.args and isinstance(e.args[0], str) else "") or "This look could not be deleted."); return
        # its sliders stay on the picture, now without a name
        for i, s in enumerate(self.history):
            if s["look"] == "saved:" + name: self.history[i] = dict(s, look="style:custom", touched=True)
        self.fill_picks(); self._show()
        self.auto_note.setText("“%s” is deleted. The picture still shows its sliders." % name)

    # ---- ending
    def choice(self):
        s = self.state()
        # A style that was not fitted yet goes by its name, and is fitted when the video is made
        waiting = s["look"] == "none" or s["look"].startswith("style:") and not s["touched"] and s["look"] not in self.fits
        return {"look": s["look"], "look_settings": None if waiting else dict(s["settings"]), "beauty": s["beauty"],
                "look_changed": s["touched"], "look_light": None if waiting else s["light"]}

    def _use(self):
        choice = self.choice()
        self.opened_with = None
        self.leave(); self.used.emit(choice)

    def _back(self):
        self.leave(); self.left.emit()
