"""Hero search, quick choices and local statistics for the desktop landing page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QFrame, QHBoxLayout, QLabel,
                               QVBoxLayout, QWidget)

from .. import DATA_REPO, __version__
from ..data.public import BANDS
from .dashboard_motion import Reveal, prefer_less_motion
from .data_status import _bjt, _checked_at, statistics_check_message


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    widget.setTextFormat(Qt.PlainText)
    return widget


def panel(name):
    frame = QFrame()
    frame.setObjectName(name)
    return frame


def divider():
    rule = QFrame()
    rule.setObjectName("homeRule")
    rule.setFixedHeight(1)
    return rule


def search_icon():
    pixmap = QPixmap(36, 36)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#b5b2b3"), 1.6, Qt.SolidLine, Qt.RoundCap))
        painter.drawEllipse(QPointF(7.3, 7.3), 4.3, 4.3)
        painter.drawLine(QPointF(10.5, 10.5), QPointF(15, 15))
    return QIcon(pixmap)


def hero_icon(source):
    if source.isNull():
        return QIcon()
    tile = QPixmap(60, 60)
    tile.fill(Qt.transparent)
    with QPainter(tile) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(tile.rect()), 9, 9)
        painter.setClipPath(clip)
        painter.drawPixmap(tile.rect(), source)
    tile.setDevicePixelRatio(2)
    return QIcon(tile)


class Mark(QWidget):
    """Small geometric hex mark, also legible without the wordmark."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setAccessibleName("DD HEX")

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#383034"))
            p.drawRoundedRect(QRectF(0, 0, 34, 34), 11, 11)
            path = QPainterPath(QPointF(17, 6))
            for x, y in ((26, 11), (26, 22), (17, 28), (8, 23), (8, 12)):
                path.lineTo(x, y)
            path.closeSubpath()
            p.setPen(QPen(QColor("#e8b6a7"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.drawLine(QPointF(17, 11), QPointF(17, 22))
            p.drawLine(QPointF(12, 17), QPointF(22, 17))


class SnapshotSummary(QWidget):
    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        total = QVBoxLayout()
        total.setSpacing(2)
        total.addWidget(label("有效对局（场）", "homeCaption"))
        self.count = label("", "homeValue")
        self.count.setWordWrap(False)
        total.addWidget(self.count)
        row.addLayout(total, 1)
        self.origin = label("", "homeHint")
        self.origin_value = ("", "")
        self.stacked_origin = False
        row.addWidget(self.origin, 1)

    def set_origin(self, patch, origin):
        self.origin_value = patch, origin
        separator = "\n" if self.stacked_origin else "  ·  "
        self.origin.setText(f"游戏版本 {patch}{separator}{origin}" if patch else "尚无可用统计数据")


class Dashboard(QWidget):
    def __init__(self, choices):
        super().__init__()
        self.setObjectName("dashboard")
        self._compact = None
        self.reduced = prefer_less_motion()
        self._shown_state = None
        self.choices = choices
        shell = QVBoxLayout(self)
        shell.setAlignment(Qt.AlignTop)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(12)

        header = QBoxLayout(QBoxLayout.LeftToRight)
        self.header = header
        self.brand_row = QHBoxLayout()
        self.brand_row.addWidget(Mark())
        self.brand_row.addWidget(label("DD HEX", "homeBrand"))
        self.brand_row.addStretch()
        header.addLayout(self.brand_row, 1)
        self.navigation = QHBoxLayout()
        self.navigation.setSpacing(4)
        header.addLayout(self.navigation)
        shell.addLayout(header)

        self.actions = panel("homeActions")
        self.workspace = QVBoxLayout(self.actions)
        self.workspace.setSpacing(13)
        self.title = label("查找英雄", "homeTitle")
        self.workspace.addWidget(self.title)
        self.tools = QHBoxLayout()
        self.tools.setSpacing(10)
        self.workspace.addLayout(self.tools)
        self.choices_slot = QVBoxLayout()
        self.workspace.addLayout(self.choices_slot)
        self.place_choices()
        self.workspace.addWidget(divider())
        self.filter_row = QHBoxLayout()
        self.filter_row.setSpacing(8)
        self.filter_row.addWidget(label("参考分段", "homeCaption"))
        self.filter_row.addStretch()
        self.band_note = label("", "homeHint")
        self.filter_line = QBoxLayout(QBoxLayout.LeftToRight)
        self.filter_line.setSpacing(6)
        self.filter_line.addLayout(self.filter_row)
        self.filter_line.addWidget(self.band_note, 1)
        self.workspace.addLayout(self.filter_line)
        shell.addWidget(self.actions)

        self.sheet = panel("homeSheet")
        self.details = QVBoxLayout(self.sheet)
        self.details.setSpacing(7)
        self.action_row = QHBoxLayout()
        self.action_row.addWidget(label("国服统计", "homeSection"))
        self.action_row.addStretch()
        self.details.addLayout(self.action_row)
        self.art = SnapshotSummary()
        self.metrics = QBoxLayout(QBoxLayout.LeftToRight)
        self.metrics.setSpacing(8)
        self.sample = self._metric("样本截止 · 北京时间")
        self.checked = self._metric("上次成功检查 · 北京时间")
        self.info_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.info_row.setSpacing(8)
        self.info_row.addWidget(self.art, 2)
        self.info_row.addLayout(self.metrics, 3)
        self.details.addLayout(self.info_row)
        self.details.addWidget(divider())
        self.progress_box = QVBoxLayout()
        self.message = label("", "homeMessage")
        self.progress_box.addWidget(self.message)
        self.details.addLayout(self.progress_box)
        shell.addWidget(self.sheet)

        self.source = label("统计来源  ·  " + DATA_REPO, "homeSession")
        self.revision = label("", "homeSession")
        self.session = label("", "homeSession")
        self.version = label("软件版本  " + __version__, "homeSession")
        self.foot = QBoxLayout(QBoxLayout.LeftToRight)
        provenance = QVBoxLayout()
        provenance.setSpacing(2)
        provenance.addWidget(self.source)
        provenance.addWidget(self.revision)
        self.foot.addLayout(provenance, 1)
        self.runtime = QBoxLayout(QBoxLayout.TopToBottom)
        self.runtime.setSpacing(2)
        self.runtime.addWidget(self.session)
        self.runtime.addWidget(self.version)
        self.foot.addLayout(self.runtime)
        shell.addLayout(self.foot)
        shell.addStretch(1)
        self.status_fade = Reveal(self.message)
        self.band_fade = Reveal(self.band_note)

    def _metric(self, caption):
        metric = QVBoxLayout()
        metric.setSpacing(2)
        metric.addWidget(label(caption, "homeCaption"))
        value = label("", "homeValue")
        value.setWordWrap(False)
        metric.addWidget(value)
        self.metrics.addLayout(metric, 1)
        return value

    def fit(self, width):
        required = self.brand_row.minimumSize().width() + self.navigation.minimumSize().width() + self.header.spacing()
        self.header.setDirection(QBoxLayout.TopToBottom if width - 50 < required else QBoxLayout.LeftToRight)
        self.art.stacked_origin = width < 400
        # Dates stay intact rather than forcing the whole page wider.
        self.metrics.setDirection(QBoxLayout.TopToBottom if width < 400 else QBoxLayout.LeftToRight)
        self.art.set_origin(*self.art.origin_value)
        compact = width < 660
        gutter = max(0, (width - 996) // 2)
        self.layout().setContentsMargins(gutter, 0, gutter, 0)
        if self._compact == compact:
            return
        self._compact = compact
        pad = 13 if compact else 22
        self.workspace.setContentsMargins(pad, pad, pad, pad)
        self.workspace.setSpacing(9 if compact else 14)
        self.details.setContentsMargins(pad, 10, pad, 13)
        self.info_row.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self.info_row.setStretch(0, 0 if compact else 2)
        self.info_row.setStretch(1, 0 if compact else 3)
        self.filter_line.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self.filter_row.setStretch(self.filter_row.count() - 1, 1 if compact else 0)
        self.foot.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self.foot.setSpacing(2 if compact else 12)
        self.foot.setStretch(0, 0 if compact else 1)
        self.foot.setAlignment(Qt.AlignTop if compact else Qt.Alignment())
        for widget in (self.session, self.version):
            widget.setAlignment((Qt.AlignLeft if compact else Qt.AlignRight) | Qt.AlignVCenter)

    def place_choices(self):
        self.choices_slot.addWidget(self.choices)
        self.choices.show()

    def choice_columns(self, width):
        return 2 if width < 600 else 3

    def display(self, data, enabled, session_text):
        count = data.get("dataset_matches")
        self.art.count.setText(f"{count:,}" if isinstance(count, int) else "暂无样本")
        origin = {"bundled": "内置快照", "downloaded": "已下载快照"}.get(data.get("dataset_origin"), "本地快照")
        patch = data.get("dataset_patch")
        self.art.set_origin(patch, origin)
        revision = data.get("dataset_revision")
        self.revision.setText(f"数据版本  ·  {revision}" if revision else "数据版本  ·  暂无快照")
        self.revision.setToolTip("当前快照的内容标识；即使游戏版本相同，统计数据也可能更新。")
        self.sample.setText(_bjt(data.get("dataset_snapshot"), "%Y-%m-%d %H:%M") or "暂无记录")
        self.checked.setText(_checked_at(data, "%Y-%m-%d %H:%M") if data.get("data_last_checked_at") else "暂无成功记录")
        selected, effective = data.get("band"), data.get("band_effective")
        if not data.get("dataset"):
            note = "暂无可用样本"
        elif selected and not effective:
            note = "本期未分段，实际使用全部样本"
        elif effective:
            note = f"当前使用“{BANDS.get(effective, effective)}”分段"
        else:
            note = "包含本期各分段样本" if data.get("bands_available") else "本期仅提供汇总样本"
        self.band_note.setText(note)
        state = data.get("data_check_state")
        if state == "disabled":
            message = "可手动检查统计更新。"
        elif not data.get("dataset") and state == "failed":
            message = "检查失败，当前没有可用统计数据。"
        else:
            message = statistics_check_message({"data_check_state": state})
        self.message.setText(("自动刷新已开启" if enabled else "自动刷新已关闭") + "  ·  " + message)
        current = (state, enabled, selected, effective)
        if self._shown_state is not None:
            if current[:2] != self._shown_state[:2]:
                self.status_fade.reveal(self.reduced)
            if current[2:] != self._shown_state[2:]:
                self.band_fade.reveal(self.reduced)
        self._shown_state = current
        self.session.setText(session_text)


def stylesheet():
    families = set(QFontDatabase.families())
    for family in ("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC"):
        if family in families:
            # These shared controls move between the home and the desktop toolbar.
            # A scoped font rule follows the control only while it is on the home page.
            return STYLE + f'QWidget#dashboard QWidget {{font-family:"{family}";}}'
    return STYLE


STYLE = """
QWidget#homeDesktop, QWidget#homePage, QScrollArea#homeScroll, QWidget#dashboard {
    background: #18191c; color: #f1efeb;
}
QTabWidget#homeTabs::pane {background:#18191c; border:0;}
QFrame#homeActions {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #30292d,stop:.55 #28272b,stop:1 #232428); border:1px solid #41393c; border-radius:12px;}
QFrame#homeSheet {background:rgba(35,36,40,242); border:0; border-radius:12px;}
QFrame#homeRule {background:#38393d; border:0;}
QWidget#dashboard QLabel {color:#f1efeb; background:transparent;}

QWidget#dashboard QLabel#homeBrand {font-size:20px; font-weight:750; color:#f1efeb;}
QWidget#dashboard QLabel#homeTitle {font-size:27px; font-weight:650; color:#f1efeb;}
QWidget#dashboard QLabel#homeCaption, QWidget#dashboard QLabel#homeVersion,
QWidget#dashboard QLabel#homeHint, QWidget#dashboard QLabel#homeSession {color:#b0aeb0; font-size:12px;}
QWidget#dashboard QLabel#sectionName, QWidget#dashboard QLabel#homeSection {
    font-size:15px; font-weight:600; color:#e8e5e2; padding:0;
}
QWidget#dashboard QLabel#homeValue {font-size:14px; font-weight:550; color:#e0dcda;}
QWidget#dashboard QLabel#homeMessage {font-size:13px; color:#c8c4c5;}
QWidget#dashboard QPushButton {border:2px solid transparent; border-radius:8px; padding:5px 8px;
    background:transparent; color:#dad6d4; font-size:13px; font-weight:600;}
QWidget#dashboard QPushButton:hover {background:#303136; color:#f8f5f0;}
QWidget#dashboard QPushButton#toolbarNav {border-radius:8px; background:transparent; padding:5px 11px;}
QWidget#dashboard QPushButton#toolbarNav:hover {background:#303136;}
QWidget#dashboard QPushButton#toolbarNav:checked {background:#36363b; border-color:transparent; color:#f4f1ec;}
QWidget#dashboard QPushButton#heroChoice {text-align:left; font-size:14px; font-weight:550; background:rgba(62,61,65,145); padding:6px 8px;}
QWidget#dashboard QPushButton#homeOffer {background:#dfb09f; color:#261e1d; padding:8px 15px; min-height:25px;}
QWidget#dashboard QPushButton#homeOffer:hover {background:#edc2b2;}
QWidget#dashboard QPushButton#heroChoice:hover {background:#51464a;}
QWidget#dashboard QPushButton#homeRefresh {background:#353438; color:#e6dfda; border-radius:8px; padding:5px 12px;}
QWidget#dashboard QPushButton#homeRefresh:hover {background:#464448;}
QWidget#dashboard QPushButton#homeRefresh:disabled {background:#37363a; color:#b7b3b1;}
QWidget#dashboard QLineEdit#toolbarSearch, QWidget#dashboard QComboBox {
    background:#27282c; color:#eeeae6; border:1px solid #56565c; border-radius:8px; padding:6px 10px; min-height:21px;
    font-size:13px; placeholder-text-color:#b1aeb2; selection-background-color:#795950; selection-color:white;
}
QWidget#dashboard QLineEdit#toolbarSearch {min-height:29px; font-size:15px; background:#202024;}
QComboBox#homeBand {combobox-popup:0; padding-right:29px; font-weight:600; min-width:72px;}
QComboBox#homeBand::drop-down {subcontrol-origin:border; subcontrol-position:right center; width:27px; border:0; background:transparent;}
QComboBox#homeBand::down-arrow {width:0px; height:0px; image:none;}
QWidget#dashboard QComboBox:hover, QWidget#dashboard QLineEdit#toolbarSearch:hover {border-color:#838288;}
QWidget#dashboard QPushButton:focus, QWidget#dashboard QPushButton#homeRefresh:focus,
QWidget#dashboard QPushButton#homeOffer:focus, QWidget#dashboard QPushButton#heroChoice:focus, QWidget#dashboard QPushButton#toolbarNav:focus,
QWidget#dashboard QComboBox:focus, QWidget#dashboard QLineEdit#toolbarSearch:focus {
    border:2px solid #efb49e;
}
QWidget#dashboard QProgressBar {background:#2e2f33; color:#f8f2ef; border:1px solid #515157; border-radius:5px;}
QWidget#dashboard QProgressBar::chunk {background:#74574f;}
QScrollBar#homeScrollBar:vertical {background:#18191c; width:10px; margin:0;}
QScrollBar#homeScrollBar::handle:vertical {background:#65666c; border:2px solid #18191c; border-radius:4px; min-height:25px;}
QScrollBar#homeScrollBar::add-page:vertical, QScrollBar#homeScrollBar::sub-page:vertical {background:transparent;}
QMenu#homeMore {background:#28292d; color:#ede9e5; border:1px solid #505056; padding:4px;}
QMenu#homeMore::item {padding:5px 14px 5px 25px; border-radius:6px;}
QMenu#homeMore::item:selected {background:#4d3c39; color:#fff4ee;}
"""

POPUP_STYLE = """
QFrame#homeGroupPopup {background:#28292d; border:1px solid #505056; border-radius:8px;}
QFrame#homeGroupPopup QAbstractItemView {background:transparent; border:0; padding:4px;}
QAbstractItemView {background:#28292d; color:#ede9e5; padding:4px; border:1px solid #505056;
    selection-background-color:#4d3c39; selection-color:#fff4ee; outline:0;}
QAbstractItemView::item {min-height:28px; padding:1px 7px; border-radius:6px;}
QAbstractItemView::item:selected {background:#4d3c39; color:#fff4ee;}
"""
