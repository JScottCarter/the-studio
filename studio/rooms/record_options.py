"""The choices for taking a take, kept for next time. SPDX-License-Identifier: GPL-3.0-or-later"""
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QVBoxLayout

from studio.core import log
from studio.shell import widgets as w

DEFAULTS = {"countdown": 3, "tail": 3, "stop_at_end": True, "warn_seconds": 175, "review": True, "height": 1080,
            "camera": None, "mic": None, "sound_only": False, "mode": 0, "pace": 150}
COUNTDOWNS = ((0, "None"), (2, "2 seconds"), (3, "3 seconds"), (5, "5 seconds"), (8, "8 seconds"))
TAILS = ((0, "Stop at once"), (1, "1 second"), (2, "2 seconds"), (3, "3 seconds"), (5, "5 seconds"), (8, "8 seconds"))
WARNINGS = ((0, "Off"), (60, "1:00"), (90, "1:30"), (175, "2:55, for Shorts"), (300, "5:00"), (600, "10:00"), (900, "15:00"))


class Options:
    """What the settings file holds under `record`. When it can't be written, the choice still counts until the window closes."""

    def __init__(self, settings):
        self.settings, self.mine = settings, {}

    def __getitem__(self, name):
        got = self.mine.get(name, self.settings.get("record." + name))
        usual = DEFAULTS[name]
        if usual is not None and (type(got) is not type(usual) or type(usual) is int and not 0 <= got <= 100000):
            return usual
        return got if usual is not None or isinstance(got, dict) else None

    def __setitem__(self, name, value):
        if self[name] == value:
            return
        self.mine[name] = value
        try:
            self.settings.set("record." + name, value)
        except AttributeError:                  # a plain dict, in tests
            pass
        except Exception as exc:                # a full disk or a newer Studio's settings must not stop a take
            log.get().warning("recording choice not kept: %r", exc)


class OptionsWindow(QDialog):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.setWindowTitle("Recording options")
        self.setObjectName("page")
        self.options = options
        form = QFormLayout()
        form.setVerticalSpacing(10)
        for name, text, choices, tip in (
                ("countdown", "Countdown before the words", COUNTDOWNS, "The camera already records while it counts. Space skips it."),
                ("tail", "Keep recording after the end", TAILS, "Hold still and look at the camera, so the video can end calmly."),
                ("warn_seconds", "Warn when longer than", WARNINGS, "The expected length turns orange when the take gets longer than this.")):
            box = QComboBox()
            box.setObjectName("option_" + name)
            box.setToolTip(tip)
            for value, label in choices:
                box.addItem(label, value)
            if box.findData(options[name]) < 0:
                box.addItem("%d seconds" % options[name], options[name])
            box.setCurrentIndex(box.findData(options[name]))
            box.currentIndexChanged.connect(lambda _, n=name, b=box: options.__setitem__(n, b.currentData()))
            form.addRow(text, box)
        layout = QVBoxLayout(self)
        layout.addWidget(w.label("Recording options", h=2))
        layout.addLayout(form)
        for name, text in (("stop_at_end", "End the take by itself after the last word of the script"),
                           ("review", "Show the take after every recording")):
            tick = QCheckBox(text)
            tick.setObjectName("option_" + name)
            tick.setChecked(options[name])
            tick.toggled.connect(lambda on, n=name: options.__setitem__(n, on))
            layout.addWidget(tick)
        layout.addWidget(w.row("stretch", w.button("Close", "primary", on=self.accept)))
