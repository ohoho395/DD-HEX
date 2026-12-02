"""Short, interruptible transitions for small desktop widgets."""
import os
import sys
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QPropertyAnimation, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QStyle, QWidget


def prefer_less_motion():
    if os.environ.get("DDHEX_REDUCE_MOTION") == "1":
        return True
    if QApplication.style().styleHint(QStyle.SH_Widget_Animation_Duration) == 0:
        return True
    if sys.platform == "win32":
        import ctypes
        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION reads the Windows accessibility preference.
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return not enabled.value
    return False


class Reveal(QPropertyAnimation):
    """Cross a small luminance range without moving or delaying the live label."""
    def __init__(self, widget):
        effect = QGraphicsOpacityEffect(widget)
        super().__init__(effect, b"opacity", widget)
        self.effect = effect
        self.effect.setOpacity(1.)
        widget.setGraphicsEffect(effect)
        self.setDuration(175)
        self.setEasingCurve(QEasingCurve.OutCubic)
        self.finished.connect(self.finish)
        self.effect.setEnabled(False)

    def reveal(self, reduced):
        if reduced:
            self.finish()
            return
        start = self.effect.opacity() if self.state() == QAbstractAnimation.Running else .73
        self.stop()
        self.effect.setEnabled(True)
        self.setStartValue(start)
        self.setEndValue(1.)
        self.start()

    def finish(self):
        self.stop()
        self.effect.setOpacity(1.)
        self.effect.setEnabled(False)


class ControlRing(QWidget):
    """A native focus border stays visible; only this small accent is animated."""
    def __init__(self, field, dashboard):
        super().__init__(field)
        self.dashboard = dashboard
        self.field = field
        self.level = 0.
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.timeline = QVariantAnimation(self)
        self.timeline.setDuration(150)
        self.timeline.setEasingCurve(QEasingCurve.OutCubic)
        self.timeline.valueChanged.connect(self.set_level)
        field.installEventFilter(self)
        self.setGeometry(field.rect())
        self.show()

    def set_level(self, value):
        self.level = float(value)
        self.update()

    def sync(self):
        self.timeline.stop()
        if not self.dashboard.isAncestorOf(self.field) or not self.field.isVisible():
            self.set_level(0.)
            return
        target = 1. if self.field.hasFocus() else .38 if self.field.underMouse() else 0.
        if self.dashboard.reduced or self.level == target:
            self.set_level(target)
        else:
            self.timeline.setStartValue(self.level)
            self.timeline.setEndValue(target)
            self.timeline.start()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Resize:
            self.setGeometry(watched.rect())
        elif kind in (QEvent.FocusIn, QEvent.FocusOut, QEvent.Enter, QEvent.Leave, QEvent.Hide, QEvent.Show):
            self.sync()
        return False

    def paintEvent(self, event):
        if not self.level or not self.dashboard.isAncestorOf(self.field):
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(239, 180, 158, int(145 * self.level)), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 9, 9)
