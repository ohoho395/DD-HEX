"""Liquid Glass dual-theme surfaces (夜间模式 / 日间模式) shared across desktop and game panels."""
import base64
import json
from functools import lru_cache
from importlib import resources

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QCheckBox, QFrame, QStyle, QStyleOptionButton

THEME_CHOICES = [("dark", "夜间模式"), ("light", "日间模式")]

_TOKENS = {
    "dark": {
        "bg": "#080A10",
        "bg_alt": "#0D111A",
        "sheet": "#121620",
        "sheet_alt": "#171C28",
        "card": "#141925",
        "card_hover": "#1C2333",
        "card_best": "#122625",
        "card_best_border": "#4FD1B8",
        "border": "#262E40",
        "border_top": "#3C4760",
        "rule": "#202736",
        "rule_header": "#2D364B",
        "ink": "#F3F6FA",
        "muted": "#9AA5B8",
        "subtle": "#6E7A90",
        "accent": "#5EEAD4",
        "accent_text": "#071312",
        "accent_soft": "rgba(94, 234, 212, 34)",
        "nav_active_bg": "#F1F5F9",
        "nav_active_fg": "#0B0E14",
        "nav_hover_bg": "rgba(255, 255, 255, 26)",
        "input_bg": "#0D1119",
        "input_border": "#2B3448",
        "input_focus": "#5EEAD4",
        "btn_bg": "#1A202E",
        "btn_hover": "#232B3D",
        "btn_pressed": "#111622",
        "btn_border": "#303A50",
        "link": "#A7F3D0",
        "warn": "#FCA5A5",
        "rarity_prismatic": "#C084FC",
        "rarity_gold": "#F5B942",
        "rarity_silver": "#94A3B8",
        "overlay_bg": "rgba(11, 15, 23, 238)",
        "overlay_border": "rgba(255, 255, 255, 48)",
        "overlay_detail_bg": "rgba(19, 24, 36, 215)",
        "overlay_detail_border": "rgba(255, 255, 255, 28)",
        "overlay_tab_checked": "rgba(241, 245, 249, 236)",
        "overlay_tab_checked_fg": "#0B0E14",
        "glass_stops": ("#31394A", "#1C2230", "#131722", "#242C3D"),
        "glass_sheen": (255, 255, 255, 26),
        "glass_reflect": (255, 255, 255, 22),
        "glass_edge_top": (255, 255, 255, 130),
        "glass_edge_mid": (255, 255, 255, 32),
        "glass_edge_bot": (180, 200, 235, 58),
        "glass_shadow": (0, 0, 0, 96),
    },
    "light": {
        "bg": "#E7EEF8",
        "bg_alt": "#EFF4FB",
        "sheet": "#F6F9FE",
        "sheet_alt": "#ECF2FB",
        "card": "#F8FBFF",
        "card_hover": "#FFFFFF",
        "card_best": "#E6F8F3",
        "card_best_border": "#10B981",
        "border": "#CBD6E6",
        "border_top": "#FFFFFF",
        "rule": "#DDE5F2",
        "rule_header": "#C7D4E8",
        "ink": "#0F172A",
        "muted": "#526077",
        "subtle": "#7C8AA2",
        "accent": "#059669",
        "accent_text": "#FFFFFF",
        "accent_soft": "rgba(16, 185, 129, 34)",
        "nav_active_bg": "#0F172A",
        "nav_active_fg": "#FFFFFF",
        "nav_hover_bg": "rgba(15, 23, 42, 16)",
        "input_bg": "#FFFFFF",
        "input_border": "#C5D2E4",
        "input_focus": "#059669",
        "btn_bg": "#FFFFFF",
        "btn_hover": "#F1F5FC",
        "btn_pressed": "#E2EAF6",
        "btn_border": "#C5D2E4",
        "link": "#047857",
        "warn": "#DC2626",
        "rarity_prismatic": "#9333EA",
        "rarity_gold": "#D97706",
        "rarity_silver": "#64748B",
        "overlay_bg": "rgba(244, 248, 255, 236)",
        "overlay_border": "rgba(255, 255, 255, 225)",
        "overlay_detail_bg": "rgba(255, 255, 255, 205)",
        "overlay_detail_border": "rgba(15, 23, 42, 24)",
        "overlay_tab_checked": "rgba(15, 23, 42, 232)",
        "overlay_tab_checked_fg": "#FFFFFF",
        "glass_stops": ("#FFFFFF", "#F1F6FD", "#E6EFFB", "#F8FBFF"),
        "glass_sheen": (255, 255, 255, 150),
        "glass_reflect": (255, 255, 255, 115),
        "glass_edge_top": (255, 255, 255, 245),
        "glass_edge_mid": (255, 255, 255, 165),
        "glass_edge_bot": (148, 163, 184, 110),
        "glass_shadow": (15, 23, 42, 34),
    },
}


def normalize_theme(theme: str | None) -> str:
    return "light" if theme == "light" else "dark"


def tokens(theme: str = "dark") -> dict:
    return _TOKENS[normalize_theme(theme)]


@lru_cache(maxsize=1)
def _portraits():
    try:
        return json.loads(resources.files("lolhex.data").joinpath("hero_icons.json").read_bytes())["icons"]
    except (OSError, ValueError, KeyError):
        return {}


@lru_cache(maxsize=24)
def portrait(alias):
    image = QPixmap()
    data = _portraits().get(alias)
    if data:
        image.loadFromData(base64.b64decode(data))
    return image


def portrait_tile(source, size: int = 56, radius: int = 14):
    """Render a crisp rounded hero avatar for the minimalist Liquid Glass header."""
    if source.isNull():
        return QPixmap()
    px = size * 2
    result = QPixmap(px, px)
    result.fill(Qt.transparent)
    with QPainter(result) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1, 1, px - 2, px - 2), radius * 2, radius * 2)
        painter.setClipPath(clip)
        enlarged = source.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        painter.drawPixmap((px - enlarged.width()) // 2, (px - enlarged.height()) // 2, enlarged)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 95), 2))
        painter.drawPath(clip)
    result.setDevicePixelRatio(2)
    return result


def portrait_strip(source):
    """Blend a bundled portrait into the identity band; render only on hero changes."""
    return portrait_tile(source, size=58, radius=15)


class GlassToolbar(QFrame):
    """A floating Liquid Glass capsule surface for desktop navigation and overlay headers."""
    def __init__(self, parent=None, theme: str = "dark", radius: float = 20.0):
        super().__init__(parent)
        self._theme = normalize_theme(theme)
        self._radius = radius
        self.setMinimumHeight(52)

    def set_theme(self, theme: str) -> None:
        resolved = normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def paintEvent(self, event):
        t = tokens(self._theme)
        face = QRectF(self.rect()).adjusted(2.5, 1.5, -2.5, -3.5)
        r = min(self._radius, face.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(face, r, r)

        s0, s1, s2, s3 = t["glass_stops"]
        tint = QLinearGradient(face.topLeft(), face.bottomRight())
        tint.setColorAt(0.0, QColor(s0))
        tint.setColorAt(0.38, QColor(s1))
        tint.setColorAt(0.70, QColor(s2))
        tint.setColorAt(1.0, QColor(s3))

        sr, sg, sb, sa = t["glass_sheen"]
        sheen = QLinearGradient(0, face.top(), 0, face.bottom())
        sheen.setColorAt(0.0, QColor(sr, sg, sb, sa))
        sheen.setColorAt(0.48, QColor(sr, sg, sb, max(4, sa // 4)))
        sheen.setColorAt(1.0, QColor(sr, sg, sb, 0))

        w, h = face.width(), face.height()
        reflection = QPainterPath()
        reflection.moveTo(face.left(), -h)
        reflection.lineTo(face.left(), h * 0.88)
        reflection.cubicTo(w * 0.24, h * 0.80, w * 0.54, -h * 0.10, w * 0.86, -h * 0.04)
        reflection.lineTo(face.right(), -h)
        reflection.closeSubpath()

        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.fillPath(path.translated(0, 2.0), QColor(*t["glass_shadow"]))
            painter.fillPath(path, tint)
            painter.save()
            painter.setClipPath(path)
            painter.fillPath(reflection, QColor(*t["glass_reflect"]))
            painter.fillRect(face, sheen)
            painter.restore()
            edge = QLinearGradient(0, face.top(), 0, face.bottom())
            edge.setColorAt(0.0, QColor(*t["glass_edge_top"]))
            edge.setColorAt(0.55, QColor(*t["glass_edge_mid"]))
            edge.setColorAt(1.0, QColor(*t["glass_edge_bot"]))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(edge, 1.1))
            painter.drawPath(path)


class CheckBox(QCheckBox):
    """Keep native QCheckBox semantics while rendering a sleek Liquid Glass pill switch."""
    def __init__(self, text: str = "", parent=None, theme: str = "dark"):
        super().__init__(text, parent)
        self._theme = normalize_theme(theme)

    def set_theme(self, theme: str) -> None:
        resolved = normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def sizeHint(self):
        base = super().sizeHint()
        return QSize(base.width() + 26, max(base.height(), 26))

    def paintEvent(self, event):
        t = tokens(self._theme)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            track_w, track_h = 38.0, 21.0
            y = (self.height() - track_h) / 2.0
            track = QRectF(1.0, y, track_w, track_h)
            checked = self.isChecked()
            enabled = self.isEnabled()

            if checked:
                fill = QColor(t["accent"])
                if not enabled:
                    fill.setAlpha(110)
                border = QColor(fill)
            else:
                fill = QColor(t["btn_bg"] if self._theme == "dark" else "#DCE5F2")
                border = QColor(t["btn_border"])

            painter.setBrush(fill)
            painter.setPen(QPen(border, 1.0))
            painter.drawRoundedRect(track, track_h / 2.0, track_h / 2.0)

            knob_d = 15.0
            knob_x = track.right() - knob_d - 3.0 if checked else track.left() + 3.0
            knob = QRectF(knob_x, track.top() + 3.0, knob_d, knob_d)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 48))
            painter.drawEllipse(knob.translated(0, 0.8))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(knob)

            text_rect = QRectF(track.right() + 10.0, 0, max(0.0, self.width() - track.right() - 10.0), self.height())
            text_color = QColor(t["ink"] if enabled else t["subtle"])
            painter.setPen(text_color)
            painter.setFont(self.font())
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, self.text())


def palette(theme: str = "dark"):
    """Also theme the native glyphs and popup controls not covered by QSS."""
    t = tokens(theme)
    pal = QPalette()
    colors = {
        QPalette.Window: t["bg"], QPalette.WindowText: t["ink"],
        QPalette.Base: t["input_bg"], QPalette.AlternateBase: t["sheet_alt"],
        QPalette.Text: t["ink"], QPalette.Button: t["btn_bg"],
        QPalette.ButtonText: t["ink"], QPalette.PlaceholderText: t["subtle"],
        QPalette.Highlight: t["accent"], QPalette.HighlightedText: t["accent_text"],
        QPalette.Accent: t["accent"], QPalette.ToolTipBase: t["card"],
        QPalette.ToolTipText: t["ink"], QPalette.Link: t["link"],
        QPalette.LinkVisited: t["muted"], QPalette.Light: t["border_top"],
        QPalette.Midlight: t["border"], QPalette.Mid: t["rule"],
        QPalette.Dark: t["bg_alt"], QPalette.Shadow: "#05070B",
    }
    for role, value in colors.items():
        pal.setColor(role, QColor(value))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(t["subtle"]))
    return pal


def apply_app_palette(app, theme: str = "dark"):
    """Match top-level popups and platform controls to the scoped Liquid Glass theme."""
    resolved = normalize_theme(theme)
    scheme = Qt.ColorScheme.Light if resolved == "light" else Qt.ColorScheme.Dark
    app.styleHints().setColorScheme(scheme)
    app.setPalette(palette(resolved))


def style_sheet(theme: str = "dark") -> str:
    t = tokens(theme)
    bg_grad = (
        "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #07090F,stop:.52 #0E131E,stop:1 #090C14)"
        if normalize_theme(theme) == "dark"
        else "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #E3ECF8,stop:.5 #EEF3FB,stop:1 #E4ECF7)"
    )
    hero_grad = (
        "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #181E2B,stop:.55 #121722,stop:1 #161C29)"
        if normalize_theme(theme) == "dark"
        else "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #FFFFFF,stop:.58 #F5F9FF,stop:1 #EDF4FE)"
    )
    return f"""
QMainWindow, QWidget#desktop, QScrollArea, QMessageBox {{background:{bg_grad}; color:{t['ink']};}}
QWidget#page, QWidget#settingsForm {{background:{t['sheet']}; color:{t['ink']}; border-radius:18px;}}
QLabel {{color:{t['ink']}; background:transparent;}}
QFrame#heroBand {{
    background:{hero_grad};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:18px;
}}
QLabel#heroText, QLabel#heroMetric {{color:{t['ink']};}}
QLabel#heroMetric {{padding-left:16px; padding-right:16px; border-left:1px solid {t['rule']};}}
QFrame#card {{
    background:{t['card']};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:18px;
}}
QFrame#card[recommended="yes"] {{
    background:{t['card_best']};
    border:1.5px solid {t['card_best_border']};
    border-radius:18px;
}}
QFrame#settingGroup {{
    background:{t['card']};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:18px;
}}
QLabel#toolbarBrand {{font-size:17px; font-weight:700; color:{t['ink']};}}
QLabel#sectionName {{color:{t['ink']}; font-size:16px; font-weight:650; padding-bottom:4px;}}
QLabel#mutedLabel {{color:{t['muted']};}}

QPushButton {{
    color:{t['ink']}; background:{t['btn_bg']}; border:1px solid {t['btn_border']};
    border-radius:14px; padding:5px 14px;
}}
QPushButton:hover {{background:{t['btn_hover']}; border-color:{t['border_top']};}}
QPushButton:pressed {{background:{t['btn_pressed']};}}
QPushButton#toolbarNav {{
    background:transparent; color:{t['muted']}; border:1px solid transparent;
    border-radius:14px; padding:6px 14px; font-weight:500;
}}
QPushButton#toolbarNav:hover {{background:{t['nav_hover_bg']}; color:{t['ink']};}}
QPushButton#toolbarNav:checked {{
    background:{t['nav_active_bg']}; color:{t['nav_active_fg']};
    border-color:transparent; font-weight:650;
}}
QPushButton#themeToggle {{
    background:{t['nav_hover_bg']}; color:{t['ink']}; border:1px solid {t['border']};
    border-radius:14px; padding:5px 12px; font-size:12px; font-weight:500;
}}
QPushButton#themeToggle:hover {{background:{t['btn_hover']}; border-color:{t['accent']};}}
QPushButton#primary {{
    background:{t['nav_active_bg']}; color:{t['nav_active_fg']};
    border:1px solid transparent; font-weight:650;
}}
QPushButton#primary:hover {{opacity:0.92;}}
QPushButton:focus, QPushButton#toolbarNav:focus {{border-color:{t['accent']};}}
QPushButton#heroChoice {{text-align:left; padding:9px 12px; font-size:14px; font-weight:600; border-radius:14px;}}
QPushButton:disabled {{background:{t['sheet_alt']}; color:{t['subtle']}; border-color:{t['rule']};}}

QLineEdit, QComboBox, QSpinBox, QKeySequenceEdit {{
    background:{t['input_bg']}; color:{t['ink']}; border:1px solid {t['input_border']};
    border-radius:13px; padding:5px 11px;
    selection-background-color:{t['accent']}; selection-color:{t['accent_text']};
    placeholder-text-color:{t['subtle']};
}}
QLineEdit#toolbarSearch {{background:{t['input_bg']}; border-color:{t['input_border']}; border-radius:15px; padding:5px 12px;}}
QLineEdit:focus, QLineEdit#toolbarSearch:focus, QComboBox:focus, QSpinBox:focus, QKeySequenceEdit:focus {{
    border:1px solid {t['input_focus']};
}}
QComboBox::drop-down {{border:none; width:20px;}}
QComboBox QAbstractItemView, QAbstractItemView, QMenu {{
    background:{t['card']}; color:{t['ink']}; border:1px solid {t['border']};
    border-radius:12px; padding:4px;
    selection-background-color:{t['accent']}; selection-color:{t['accent_text']};
}}
QMenu::item {{padding:6px 14px; border-radius:8px;}}
QMenu::item:selected {{background:{t['accent']}; color:{t['accent_text']};}}
QMenu::item:disabled {{color:{t['subtle']};}}
QMenu::separator {{background:{t['rule']}; height:1px; margin:4px 8px;}}
QToolTip {{background:{t['card']}; color:{t['ink']}; border:1px solid {t['border']}; border-radius:8px; padding:4px 8px;}}
QKeySequenceEdit QLineEdit {{background:transparent; border:none; padding:0;}}
QCheckBox {{color:{t['ink']}; spacing:8px;}}
QCheckBox:disabled {{color:{t['subtle']};}}
QTabWidget::pane {{
    background:{t['sheet']};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:20px;
}}
QTabBar::tab {{background:transparent; color:{t['muted']}; padding:6px 12px; border-bottom:2px solid transparent;}}
QTabBar::tab:selected {{color:{t['ink']}; border-bottom:2px solid {t['accent']};}}
QProgressBar {{background:{t['input_bg']}; border:1px solid {t['border']}; border-radius:9px; color:{t['ink']}; text-align:center;}}
QProgressBar::chunk {{background:{t['accent']}; border-radius:8px;}}
QScrollBar:vertical {{background:transparent; width:8px; margin:4px 2px;}}
QScrollBar::handle:vertical {{background:{t['border']}; border-radius:4px; min-height:28px;}}
QScrollBar::handle:vertical:hover {{background:{t['muted']};}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0;}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{background:transparent;}}
"""


STYLE = style_sheet("dark")
