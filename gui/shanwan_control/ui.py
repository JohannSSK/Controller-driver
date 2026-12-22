"""Small layout helpers shared by the pages."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)


def label(text="", name=None, wrap=False):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def button(text, slot):
    w = QPushButton(text)
    w.clicked.connect(lambda _checked=False: slot())
    return w


def row(*widgets, stretch=True):
    layout = QHBoxLayout()
    for w in widgets:
        layout.addWidget(w)
    if stretch:
        layout.addStretch()
    return layout


def card(title):
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 16)
    layout.setSpacing(10)
    if title:
        layout.addWidget(label(title, "heading"))
    return frame, layout


def slider(low, high, value, name):
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(low, high)
    s.setValue(value)
    s.setAccessibleName(name)
    number = QLabel(str(value))
    number.setMinimumWidth(34)
    s.valueChanged.connect(lambda v: number.setText(str(v)))
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(s, 1)
    layout.addWidget(number)
    return s, box
