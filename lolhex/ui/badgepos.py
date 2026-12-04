"""设置里「三选一标签位置」旁边的示意图：一张海克斯卡，标签画在选中的位置（支持夜间/日间双主题）。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import desktop_style

POSITIONS = [("top", "卡片上方（默认，压在图标下半）"), ("bottom", "卡片下方（描述下面的空白处）")]


class BadgePosPreview(QWidget):
    def __init__(self, position: str = "top", parent=None, theme: str = "dark"):
        super().__init__(parent)
        self.position = position
        self._theme = desktop_style.normalize_theme(theme)
        self.setFixedSize(116, 152)

    def set_position(self, position: str) -> None:
        self.position = position
        self.update()

    def set_theme(self, theme: str) -> None:
        resolved = desktop_style.normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def paintEvent(self, _):
        t = desktop_style.tokens(self._theme)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        card = QRectF(6, 4, 104, 144)
        p.setPen(QPen(QColor(t["border"]), 1.4))
        p.setBrush(QColor(t["card"]))
        p.drawRoundedRect(card, 14, 14)

        p.setPen(QPen(QColor(t["border_top"] if self._theme == "dark" else t["border"]), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(38, 18, 40, 40))           # 海克斯图标

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t["ink"]))
        p.drawRoundedRect(QRectF(32, 66, 52, 6), 3, 3)   # 名字
        p.setBrush(QColor(t["subtle"]))
        for i, w in enumerate((74, 66, 50)):             # 描述
            p.drawRoundedRect(QRectF(58 - w / 2, 80 + 8 * i, w, 3), 1.5, 1.5)

        box = QRectF(18, 40, 80, 22) if self.position != "bottom" else QRectF(18, 112, 80, 22)
        p.setBrush(QColor(t["card_best"]))
        p.setPen(QPen(QColor(t["card_best_border"]), 1.1))
        p.drawRoundedRect(box, 11, 11)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t["accent"]))
        p.drawEllipse(QRectF(box.left() + 7, box.center().y() - 2.5, 5, 5))

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(t["accent"] if self._theme == "dark" else t["ink"]))
        p.drawText(box.adjusted(10, 0, -4, 0), Qt.AlignCenter, "首选 58%")
        p.end()
