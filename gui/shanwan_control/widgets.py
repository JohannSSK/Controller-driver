"""Painted widgets for live input."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme

BUTTONS = ["a", "b", "x", "y", "lb", "rb", "select", "start", "mode", "l3", "r3"]
LABELS = {"a": "A", "b": "B", "x": "X", "y": "Y", "lb": "LB", "rb": "RB",
          "select": "Select", "start": "Start", "mode": "Home",
          "l3": "Left stick click", "r3": "Right stick click"}


def color(name):
    return QColor(theme.colors[name])


class PadView(QWidget):
    """A schematic gamepad on a 640x300 canvas; pressed controls light up."""

    def __init__(self):
        super().__init__()
        self.buttons, self.hat = 0, (0, 0)
        self.sticks = [(0, 0), (0, 0)]
        self.setMinimumSize(420, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Gamepad buttons")

    def set_state(self, buttons, hat, sticks):
        self.buttons, self.hat, self.sticks = buttons, hat, sticks
        pressed = [LABELS[n] for i, n in enumerate(BUTTONS) if buttons >> i & 1]
        self.setAccessibleDescription("Pressed: " + (", ".join(pressed) or "none"))
        self.update()

    def pressed(self, name):
        return bool(self.buttons >> BUTTONS.index(name) & 1)

    def shape(self, p, rect, text, on, radius):
        p.setPen(QPen(color("accent" if on else "border"), 2))
        p.setBrush(color("accent" if on else "button"))
        p.drawRoundedRect(rect, radius, radius)
        if text:
            p.setPen(QColor("white") if on else color("text"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / 640, self.height() / 300)
        p.translate((self.width() - 640 * scale) / 2, (self.height() - 300 * scale) / 2)
        p.scale(scale, scale)

        body = QPainterPath()
        body.addRoundedRect(QRectF(60, 55, 520, 190), 90, 90)
        p.setPen(QPen(color("border"), 2))
        p.setBrush(color("card"))
        p.drawPath(body)

        for name, x in (("lb", 120), ("rb", 420)):
            self.shape(p, QRectF(x, 18, 100, 30), LABELS[name], self.pressed(name), 10)
        for name, x, y in (("a", 480, 165), ("b", 515, 130), ("x", 445, 130),
                           ("y", 480, 95)):
            self.shape(p, QRectF(x, y, 34, 34), LABELS[name], self.pressed(name), 17)
        for name, x in (("select", 245), ("mode", 297), ("start", 349)):
            self.shape(p, QRectF(x, 85, 46, 24), LABELS[name], self.pressed(name), 12)

        hx, hy = self.hat
        for x, y, on in ((128, 98, hy < 0), (128, 156, hy > 0),
                         (99, 127, hx < 0), (157, 127, hx > 0)):
            self.shape(p, QRectF(x, y, 29, 29), "", on, 6)

        for (sx, sy), name, cx in zip(self.sticks, ("l3", "r3"), (235, 405)):
            self.shape(p, QRectF(cx - 34, 141, 68, 68), "", self.pressed(name), 34)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color("text"))
            p.drawEllipse(QPointF(cx + sx / 32767 * 22, 175 + sy / 32767 * 22), 12, 12)


class StickView(QWidget):
    """Raw position (hollow) against the processed one (filled)."""

    def __init__(self, label):
        super().__init__()
        self.raw = self.out = (0, 0)
        self.inner, self.outer = 0, 100
        self.label = label
        self.setMinimumSize(130, 130)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName(label)

    def sizeHint(self):
        return QSize(170, 170)

    def set_state(self, raw, out):
        self.raw, self.out = raw, out
        self.setAccessibleDescription(f"x {out[0]}, y {out[1]}")
        self.update()

    def set_zones(self, inner, outer):
        self.inner, self.outer = inner, outer
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = min(self.width(), self.height()) / 2 - 8
        c = QPointF(self.width() / 2, self.height() / 2)
        p.setPen(QPen(color("border"), 2))
        p.setBrush(color("window"))
        p.drawRoundedRect(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 8, 8)
        p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color("muted"), 1, Qt.PenStyle.DashLine))
        p.drawEllipse(c, r * self.outer / 100, r * self.outer / 100)
        if self.inner:
            p.drawEllipse(c, r * self.inner / 100, r * self.inner / 100)

        def at(v):
            return QPointF(c.x() + v[0] / 32767 * r, c.y() + v[1] / 32767 * r)

        p.setPen(QPen(color("muted"), 2))
        p.drawEllipse(at(self.raw), 7, 7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color("accent"))
        p.drawEllipse(at(self.out), 5, 5)


class TriggerBar(QWidget):
    def __init__(self, label):
        super().__init__()
        self.raw = self.out = 0
        self.label = label
        self.setMinimumSize(54, 130)
        self.setAccessibleName(label)

    def set_state(self, raw, out):
        self.raw, self.out = raw, out
        self.setAccessibleDescription(f"{out} of 255")
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar = QRectF(self.width() / 2 - 13, 22, 26, self.height() - 44)
        p.setPen(QPen(color("border"), 2))
        p.setBrush(color("window"))
        p.drawRoundedRect(bar, 6, 6)
        height = bar.height() * self.out / 255
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color("accent"))
        p.drawRoundedRect(QRectF(bar.x(), bar.bottom() - height, bar.width(), height), 6, 6)
        p.setPen(QPen(color("text"), 2))
        y = bar.bottom() - bar.height() * self.raw / 255
        p.drawLine(QPointF(bar.x() - 5, y), QPointF(bar.right() + 5, y))
        p.drawText(QRectF(0, 0, self.width(), 20), Qt.AlignmentFlag.AlignCenter, self.label)
        p.drawText(QRectF(0, self.height() - 20, self.width(), 20),
                   Qt.AlignmentFlag.AlignCenter, str(self.out))


class CurveView(QWidget):
    """Stick response: deflection in, output out (same formula as the daemon)."""

    def __init__(self):
        super().__init__()
        self.inner, self.outer, self.expo = 0, 100, 0
        self.setFixedSize(110, 110)
        self.setAccessibleName("Response curve")

    def set_curve(self, inner, outer, expo):
        self.inner, self.outer, self.expo = inner, outer, expo
        self.update()

    def value(self, m):
        span = max(self.outer - self.inner, 1) / 100
        k = min(max((m - self.inner / 100) / span, 0), 1)
        e = self.expo / 100
        return (1 - e) * k + e * k ** 3

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = 100
        p.setPen(QPen(color("border"), 2))
        p.setBrush(color("window"))
        p.drawRoundedRect(QRectF(5, 5, size, size), 6, 6)
        path = QPainterPath(QPointF(5, 5 + size))
        for i in range(1, 51):
            m = i / 50
            path.lineTo(5 + m * size, 5 + size - self.value(m) * size)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color("accent"), 2))
        p.drawPath(path)
