"""Colours, type and the style sheet, light and dark. SPDX-License-Identifier: GPL-3.0-or-later

The numbers are the design system of design/DESIGN.md (section f) and design/mockup.html: type 28, 20, 16, 14,
13; space 4, 8, 12, 16, 24, 32; corners 10; buttons 44 high; one coral primary per screen.
"""
import os

DARK = {
    "bg": "#121416", "surface": "#1b1e21", "raised": "#24282c", "line": "#33383d", "text": "#eceae6", "dim": "#a3a8ad",
    "accent": "#FF8066", "on_accent": "#1a1210", "accent_soft": (255, 128, 102, .14),
    "ok": "#5fc08a", "ok_soft": (95, 192, 138, .14), "warn": "#e8b65a", "warn_soft": (232, 182, 90, .14),
    "bad": "#e5706b", "bad_soft": (229, 112, 107, .14), "ph": "#2b3035", "ph2": "#22262a",
}
LIGHT = {
    "bg": "#f6f4ef", "surface": "#ffffff", "raised": "#efece5", "line": "#d9d5cb", "text": "#1d2124", "dim": "#5c6368",
    "accent": "#c84a2a", "on_accent": "#ffffff", "accent_soft": (200, 74, 42, .10),
    "ok": "#23794a", "ok_soft": (35, 121, 74, .10), "warn": "#8a5d06", "warn_soft": (138, 93, 6, .10),
    "bad": "#b53a34", "bad_soft": (181, 58, 52, .10), "ph": "#dedad0", "ph2": "#e9e6dd",
}
THEMES = {"dark": DARK, "light": LIGHT}
FONT = '"Segoe UI", "Helvetica Neue", Arial, sans-serif'
ARROW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arrow.png").replace("\\", "/")      # a list without one looks like plain text
RAIL_WIDTH = 208


def tokens(name):
    """The colours of a theme as text a style sheet takes (soft colours become rgba)."""
    out = {}
    for key, value in THEMES.get(name, DARK).items():
        out[key] = "rgba(%d,%d,%d,%d)" % (value[0], value[1], value[2], round(value[3] * 255)) if isinstance(value, tuple) else value
    return out


_QSS = """
QWidget { color: @text; font-family: @font; font-size: 16px; }
QMainWindow, QDialog, QWidget#page { background: @bg; }
QMenu { background: @surface; border: 1px solid @line; }
QMenu::item { padding: 6px 24px; }
QMenu::item:selected { background: @raised; }
QMenu::item:disabled { color: @dim; }
QLabel[h="1"] { font-size: 28px; font-weight: 600; }
QLabel[h="2"] { font-size: 20px; font-weight: 600; }
QLabel[h="3"] { font-size: 16px; font-weight: 600; }
QLabel[tone="dim"] { color: @dim; }
QLabel[tone="ok"] { color: @ok; }
QLabel[tone="bad"] { color: @bad; }
QLabel[tone="warn"] { color: @warn; }
QLabel[size="small"] { font-size: 14px; }
QLabel[size="tiny"] { font-size: 13px; }
QLabel[step="done"] { color: @ok; font-size: 14px; }
QLabel[step="now"] { color: @text; font-size: 14px; font-weight: 600; }
QLabel[step="todo"] { color: @dim; font-size: 14px; }

QFrame#rail { background: @surface; border: none; border-right: 1px solid @line; }
QFrame#rail QLabel { background: transparent; }
QLabel#brand { font-size: 18px; font-weight: 600; padding: 4px 12px 12px 12px; }
QLabel#raillbl { font-size: 13px; color: @dim; padding: 12px 12px 4px 12px; }
QPushButton[rail="true"] { background: transparent; border: none; border-radius: 10px; padding: 10px 12px;
    color: @dim; text-align: left; font-size: 16px; min-height: 24px; }
QPushButton[rail="true"]:hover { background: @raised; color: @text; }
QPushButton[rail="true"]:checked { background: @accent_soft; color: @text; font-weight: 600; }
QFrame#top { background: @bg; border: none; border-bottom: 1px solid @line; }
QLabel#toptitle { font-weight: 600; }

QPushButton { background: @raised; color: @text; border: 1px solid @line; border-radius: 10px;
    padding: 8px 16px; min-height: 26px; }
QPushButton:hover { border-color: @dim; }
QPushButton:focus { border-color: @accent; }
QPushButton:disabled { color: @dim; }
QPushButton[kind="primary"] { background: @accent; border-color: @accent; color: @on_accent; font-weight: 600; padding: 8px 24px; }
QPushButton[kind="primary"]:disabled { background: @raised; border-color: @line; color: @dim; }
QPushButton[kind="quiet"] { background: transparent; border-color: transparent; color: @dim; text-decoration: underline; }
QPushButton[kind="ok"] { background: @ok_soft; border-color: @ok; color: @ok; }
QPushButton[small="true"] { font-size: 14px; padding: 4px 12px; min-height: 26px; }
QPushButton[pillbtn="plain"], QPushButton[pillbtn="ok"] { font-size: 13px; padding: 3px 10px; min-height: 16px; border-radius: 12px; background: transparent; }
QPushButton[pillbtn="ok"] { color: @ok; border-color: @ok; background: @ok_soft; }
QPushButton[seg="true"] { background: transparent; border: 1px solid @line; border-radius: 0px; padding: 8px 14px;
    font-size: 14px; color: @dim; min-height: 18px; margin: 0px; }
QPushButton[seg="true"]:checked { background: @accent_soft; color: @text; font-weight: 600; }
QPushButton[seg="true"]:focus { border-color: @accent; }
QPushButton[tab="true"] { font-size: 16px; padding: 10px 18px; }
QPushButton[choice="true"] { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 12px; text-align: left; }
QPushButton[choice="true"]:checked { border: 1px solid @accent; background: @accent_soft; }

QFrame[card="true"] { background: @surface; border: 1px solid @line; border-radius: 10px; }
QFrame[banner="plain"] { background: @bg; border: 1px solid @line; border-radius: 10px; }
QFrame[banner="ok"] { background: @ok_soft; border: 1px solid @ok; border-radius: 10px; }
QFrame[banner="warn"] { background: @warn_soft; border: 1px solid @warn; border-radius: 10px; }
QFrame[banner="work"] { background: @accent_soft; border: 1px solid @accent; border-radius: 10px; }
QFrame[banner="bad"] { background: @bad_soft; border: 1px solid @bad; border-radius: 10px; }
QFrame[yesbox="true"] { background: @surface; border: 2px solid @accent; border-radius: 10px; }
QFrame[ph="true"] { background: @ph2; border: 1px dashed @ph; border-radius: 10px; }
QFrame[ph="true"] QLabel { color: @dim; font-size: 14px; }
QFrame[rule="true"] { background: @line; border: none; max-height: 1px; min-height: 1px; }

QLabel[pill="plain"], QLabel[pill="ok"], QLabel[pill="warn"], QLabel[pill="work"], QLabel[pill="bad"] {
    font-size: 13px; padding: 3px 10px; border-radius: 12px; border: 1px solid @line; }
QLabel[pill="ok"] { color: @ok; border-color: @ok; background: @ok_soft; }
QLabel[pill="warn"] { color: @warn; border-color: @warn; background: @warn_soft; }
QLabel[pill="work"] { color: @accent; border-color: @accent; background: @accent_soft; }
QLabel[pill="bad"] { color: @bad; border-color: @bad; background: @bad_soft; }

QProgressBar { background: @raised; border: 1px solid @line; border-radius: 6px; min-height: 12px; max-height: 12px; }
QProgressBar::chunk { background: @accent; border-radius: 5px; }
QProgressBar[thin="true"] { min-height: 6px; max-height: 6px; border-radius: 3px; }
QProgressBar[thin="true"]::chunk { border-radius: 2px; }

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: @bg; color: @text; border: 1px solid @line;
    border-radius: 10px; padding: 8px 12px; selection-background-color: @accent; selection-color: @on_accent; }
QFrame[card="true"] QLineEdit, QFrame[card="true"] QPlainTextEdit, QFrame[card="true"] QComboBox, QFrame[card="true"] QSpinBox, QFrame[card="true"] QDoubleSpinBox { background: @bg; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: @accent; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url("@arrow"); width: 12px; height: 12px; }
QComboBox:disabled { color: @dim; background: @raised; }
QComboBox QAbstractItemView { background: @surface; color: @text; border: 1px solid @line; selection-background-color: @accent_soft; selection-color: @text; }
QSlider::groove:horizontal { height: 6px; background: @line; border-radius: 3px; }
QSlider::sub-page:horizontal { background: @accent; border-radius: 3px; }
QSlider::handle:horizontal { width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; background: @accent; border: 1px solid @accent; }
QSlider::handle:horizontal:focus { border: 2px solid @text; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 20px; height: 20px; border: 1px solid @dim; border-radius: 5px; background: @bg; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; }
QCheckBox:disabled { color: @dim; }
QCheckBox::indicator:disabled { background: @raised; border-color: @line; }
QCheckBox::indicator:checked:disabled { background: @line; border-color: @line; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: @bg; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: @line; border-radius: 6px; min-height: 32px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: @bg; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: @line; border-radius: 6px; min-width: 32px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QToolTip { background: @surface; color: @text; border: 1px solid @line; }
"""


def qss(name):
    out = _QSS.replace("@font", FONT)
    for key, value in sorted(tokens(name).items(), key=lambda kv: -len(kv[0])):
        out = out.replace("@" + key, value)
    return out.replace("@arrow", ARROW)            # last: a folder's name may hold an @
