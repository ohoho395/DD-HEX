"""Animated home sample picker using the native combobox popup and input model."""
from PySide6.QtCore import Property, QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QLabel, QStyledItemDelegate


class BandRows(QStyledItemDelegate):
    def __init__(self, picker):
        super().__init__(picker)
        self.picker = picker

    def sizeHint(self, option, index):
        base = super().sizeHint(option, index)
        return QSize(base.width() + 36, max(32, base.height() + 8))

    def paint(self, painter, option, index):
        box = self.picker
        row = index.row()
        rect = QRectF(option.rect)
        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        painter.setRenderHint(QPainter.Antialiasing)
        pill = rect.translated(0, (box.hotRow - row) * rect.height()).adjusted(2, 1, -2, -1)
        painter.setBrush(QColor("#4d3c39"))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(pill, 7, 7)

        progress = box.openFraction
        painter.setOpacity(.72 + .28 * progress)
        painter.translate(0, -3 * (1 - progress))
        font = box.font()
        font.setWeight(QFont.DemiBold if row == box.currentIndex() else QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor("#f0eae5"))
        painter.drawText(rect.adjusted(11, 0, -25, 0), Qt.AlignLeft | Qt.AlignVCenter,
                         str(index.data(Qt.DisplayRole)))
        if row == box.currentIndex():
            x, y = rect.right() - 14, rect.center().y()
            check = QPainterPath(QPointF(x - 4, y))
            check.lineTo(x - 1, y + 3)
            check.lineTo(x + 5, y - 3)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#efb49e"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(check)
        painter.restore()


class BandPicker(QComboBox):
    def __init__(self):
        super().__init__()
        self._open = 0.
        self._hot = 0.
        self._reduced = False
        self._popup_rect = None
        self._default_delegate = None
        self._closing_label = None
        self._rows = BandRows(self)
        self._opening = QPropertyAnimation(self, b"openFraction", self)
        self._opening.setDuration(175)
        self._glide = QPropertyAnimation(self, b"hotRow", self)
        self._glide.setDuration(150)
        for animation in (self._opening, self._glide):
            animation.setEasingCurve(QEasingCurve.OutCubic)
        self.view().window().installEventFilter(self)
        self.highlighted.connect(self._highlight)

    @Property(float)
    def openFraction(self):
        return self._open

    @openFraction.setter
    def openFraction(self, value):
        self._open = value
        if self._popup_rect is not None:
            bounds = self._popup_rect
            rect = bounds.adjusted(0, 0, 0, -round((1 - value) * min(32, bounds.height() * .25)))
            if self._opens_up:
                rect.moveBottom(bounds.bottom())
            self.view().window().setGeometry(rect)
            self.view().viewport().update()
        elif self._closing_label is not None:
            if value <= .001:
                self._clear_closing()
            else:
                height = max(1, round(self._closing_bounds.height() * value))
                rect = self._closing_bounds.adjusted(0, 0, 0, height - self._closing_bounds.height())
                if self._opens_up:
                    rect.moveBottom(self._closing_bounds.bottom())
                self._closing_label.setGeometry(rect)
        self.update()

    @Property(float)
    def hotRow(self):
        return self._hot

    @hotRow.setter
    def hotRow(self, value):
        self._hot = value
        self.view().viewport().update()

    def _move(self, animation, target):
        animation.stop()
        prop = bytes(animation.propertyName()).decode()
        start = self.property(prop)
        if self._reduced or start == target:
            self.setProperty(prop, target)
            return
        animation.setStartValue(start)
        animation.setEndValue(target)
        animation.start()

    def set_reduced_motion(self, reduced):
        self._reduced = reduced
        if reduced:
            self._opening.stop()
            self._glide.stop()
            self.openFraction = float(self._popup_rect is not None)
            self.hotRow = float(self.view().currentIndex().row())

    def _highlight(self, row):
        if self._popup_rect is not None and row >= 0:
            self._move(self._glide, float(row))

    def showPopup(self):
        if self.objectName() != "homeBand" or self.count() == 0:
            super().showPopup()
            return
        view = self.view()
        if view.isVisible():
            return
        self._clear_closing()
        self._default_delegate = view.itemDelegate()
        view.setItemDelegate(self._rows)
        self.hotRow = float(self.currentIndex())
        super().showPopup()
        if view.isVisible():
            # Escape may leave the native view cursor on the last previewed row.
            # Reopen at the committed option so the first arrow starts there.
            selected = self.model().index(self.currentIndex(), self.modelColumn(), self.rootModelIndex())
            view.setCurrentIndex(selected)
            self.hotRow = float(selected.row())
            self._popup_rect = view.window().geometry()
            self._opens_up = self._popup_rect.bottom() <= self.mapToGlobal(self.rect().center()).y()
            self._move(self._opening, 1.)
        else:
            view.setItemDelegate(self._default_delegate)
            self._default_delegate = None

    def _clear_closing(self):
        if self._closing_label is not None:
            self._closing_label.hide()
            self._closing_label.deleteLater()
            self._closing_label = None

    def hidePopup(self):
        popup = self.view().window()
        if self._popup_rect is not None and popup.isVisible() and not self._reduced:
            # Let Qt commit the choice and release mouse/keyboard grabs immediately.
            # Only a non-interactive copy of the menu remains for the closing frames.
            self._clear_closing()
            parent = self.window()
            local = parent.mapFromGlobal(popup.mapToGlobal(QPoint(0, 0)))
            self._closing_bounds = popup.rect().translated(local)
            self._closing_label = label = QLabel(parent)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            label.setFocusPolicy(Qt.NoFocus)
            label.setStyleSheet("background:transparent; border:0; padding:0;")
            label.setAlignment(Qt.AlignLeft | (Qt.AlignBottom if self._opens_up else Qt.AlignTop))
            label.setPixmap(popup.grab())
            label.setGeometry(self._closing_bounds)
            label.show()
            label.raise_()
        super().hidePopup()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Hide and self._popup_rect is not None and watched is self.view().window():
            self._popup_rect = None
            self._glide.stop()
            self.view().setItemDelegate(self._default_delegate)
            self._default_delegate = None
            self._move(self._opening, 0.)
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.objectName() != "homeBand":
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#c9c4c4"), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.translate(self.width() - 18, self.height() / 2)
            p.rotate(-180 * self.openFraction)
            path = QPainterPath(QPointF(-3.5, -1.5))
            path.lineTo(0, 2)
            path.lineTo(3.5, -1.5)
            p.drawPath(path)
