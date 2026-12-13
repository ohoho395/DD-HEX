"""Liquid Glass dual-theme surfaces (夜间模式 / 日间模式) with ambient refraction glow."""
import base64
import json
from functools import lru_cache
from importlib import resources

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QCheckBox, QFrame, QStyleOptionButton, QWidget

THEME_CHOICES = [("dark", "夜间模式"), ("light", "日间模式")]

_TOKENS = {
    "dark": {
        "bg": "#07090F",
        "bg_alt": "#0D111A",
        "sheet": "rgba(18, 22, 34, 178)",
        "sheet_alt": "rgba(255, 255, 255, 12)",
        "card": "rgba(255, 255, 255, 14)",
        "card_hover": "rgba(255, 255, 255, 24)",
        "card_best": "rgba(94, 234, 212, 32)",
        "card_best_hex": "#163033",
        "card_best_border": "rgba(94, 234, 212, 145)",
        "border": "rgba(255, 255, 255, 42)",
        "border_top": "rgba(255, 255, 255, 92)",
        "rule": "rgba(255, 255, 255, 22)",
        "rule_hex": "#252B3B",
        "rule_header": "#31394E",
        "ink": "#F4F7FB",
        "muted": "#9AA5BA",
        "subtle": "#6E7B94",
        "accent": "#5EEAD4",
        "accent_text": "#071312",
        "accent_soft": "rgba(94, 234, 212, 34)",
        "nav_active_bg": "rgba(248, 250, 252, 238)",
        "nav_active_fg": "#0B0E14",
        "nav_hover_bg": "rgba(255, 255, 255, 24)",
        "input_bg": "rgba(12, 16, 26, 155)",
        "input_border": "rgba(255, 255, 255, 40)",
        "input_focus": "#5EEAD4",
        "btn_bg": "rgba(255, 255, 255, 18)",
        "btn_hover": "rgba(255, 255, 255, 32)",
        "btn_pressed": "rgba(255, 255, 255, 10)",
        "btn_border": "rgba(255, 255, 255, 38)",
        "link": "#A7F3D0",
        "warn": "#FCA5A5",
        "rarity_prismatic": "#C084FC",
        "rarity_gold": "#F5B942",
        "rarity_silver": "#94A3B8",
        "overlay_bg": "rgba(13, 17, 27, 226)",
        "overlay_border": "rgba(255, 255, 255, 58)",
        "overlay_detail_bg": "rgba(255, 255, 255, 12)",
        "overlay_detail_border": "rgba(255, 255, 255, 26)",
        "overlay_tab_checked": "rgba(248, 250, 252, 238)",
        "overlay_tab_checked_fg": "#0B0E14",
        "glass_top": QColor(255, 255, 255, 28),
        "glass_mid": QColor(22, 27, 42, 165),
        "glass_bot": QColor(14, 18, 30, 190),
        "glass_rim_top": QColor(255, 255, 255, 118),
        "glass_rim_mid": QColor(255, 255, 255, 36),
        "glass_rim_bot": QColor(180, 200, 240, 48),
        "glass_shadow": QColor(0, 0, 0, 110),
        "inset_hex": "#161B29",
    },
    "light": {
        "bg": "#E7EEF8",
        "bg_alt": "#EFF4FB",
        "sheet": "rgba(255, 255, 255, 168)",
        "sheet_alt": "rgba(255, 255, 255, 120)",
        "card": "rgba(255, 255, 255, 145)",
        "card_hover": "rgba(255, 255, 255, 210)",
        "card_best": "rgba(16, 185, 129, 32)",
        "card_best_hex": "#DCF5EC",
        "card_best_border": "rgba(16, 185, 129, 130)",
        "border": "rgba(255, 255, 255, 210)",
        "border_top": "rgba(255, 255, 255, 250)",
        "rule": "rgba(15, 23, 42, 20)",
        "rule_hex": "#D7E1F0",
        "rule_header": "#C4D2E6",
        "ink": "#0F172A",
        "muted": "#526077",
        "subtle": "#7C8AA2",
        "accent": "#059669",
        "accent_text": "#FFFFFF",
        "accent_soft": "rgba(16, 185, 129, 34)",
        "nav_active_bg": "rgba(15, 23, 42, 228)",
        "nav_active_fg": "#FFFFFF",
        "nav_hover_bg": "rgba(255, 255, 255, 130)",
        "input_bg": "rgba(255, 255, 255, 165)",
        "input_border": "rgba(255, 255, 255, 220)",
        "input_focus": "#059669",
        "btn_bg": "rgba(255, 255, 255, 155)",
        "btn_hover": "rgba(255, 255, 255, 220)",
        "btn_pressed": "rgba(226, 234, 246, 200)",
        "btn_border": "rgba(255, 255, 255, 215)",
        "link": "#047857",
        "warn": "#DC2626",
        "rarity_prismatic": "#9333EA",
        "rarity_gold": "#D97706",
        "rarity_silver": "#64748B",
        "overlay_bg": "rgba(246, 250, 255, 228)",
        "overlay_border": "rgba(255, 255, 255, 235)",
        "overlay_detail_bg": "rgba(255, 255, 255, 165)",
        "overlay_detail_border": "rgba(15, 23, 42, 22)",
        "overlay_tab_checked": "rgba(15, 23, 42, 232)",
        "overlay_tab_checked_fg": "#FFFFFF",
        "glass_top": QColor(255, 255, 255, 205),
        "glass_mid": QColor(255, 255, 255, 148),
        "glass_bot": QColor(246, 250, 255, 175),
        "glass_rim_top": QColor(255, 255, 255, 248),
        "glass_rim_mid": QColor(255, 255, 255, 175),
        "glass_rim_bot": QColor(148, 163, 184, 95),
        "glass_shadow": QColor(15, 23, 42, 28),
        "inset_hex": "#EEF4FC",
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
        painter.setPen(QPen(QColor(255, 255, 255, 110), 2))
        painter.drawPath(clip)
    result.setDevicePixelRatio(2)
    return result


def portrait_strip(source):
    return portrait_tile(source, size=56, radius=14)


def _paint_liquid_glass(painter: QPainter, rect: QRectF, radius: float, theme: str) -> None:
    t = tokens(theme)
    r = min(radius, rect.height() / 2.0, rect.width() / 2.0)
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)

    # Soft ambient drop shadow
    painter.fillPath(path.translated(0, 3.0), t["glass_shadow"])

    # Translucent multi-stop glass body
    body = QLinearGradient(rect.topLeft(), rect.bottomRight())
    body.setColorAt(0.0, t["glass_top"])
    body.setColorAt(0.42, t["glass_mid"])
    body.setColorAt(1.0, t["glass_bot"])
    painter.fillPath(path, body)

    # Top-left liquid specular sheen
    painter.save()
    painter.setClipPath(path)
    sheen = QRadialGradient(QPointF(rect.left() + rect.width() * 0.22, rect.top() - rect.height() * 0.12),
                            max(rect.width() * 0.72, 180.0))
    sheen.setColorAt(0.0, QColor(255, 255, 255, 42 if normalize_theme(theme) == "dark" else 135))
    sheen.setColorAt(0.55, QColor(255, 255, 255, 8 if normalize_theme(theme) == "dark" else 30))
    sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, sheen)
    painter.restore()

    # Specular refracted rim
    edge = QLinearGradient(0, rect.top(), 0, rect.bottom())
    edge.setColorAt(0.0, t["glass_rim_top"])
    edge.setColorAt(0.48, t["glass_rim_mid"])
    edge.setColorAt(1.0, t["glass_rim_bot"])
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(edge, 1.15))
    painter.drawPath(path)


class AmbientSurface(QWidget):
    """Luminous ambient backdrop so translucent Liquid Glass panels refract real light."""
    def __init__(self, parent=None, theme: str = "dark"):
        super().__init__(parent)
        self._theme = normalize_theme(theme)

    def set_theme(self, theme: str) -> None:
        resolved = normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def paintEvent(self, event):
        w, h = float(self.width()), float(self.height())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            if self._theme == "dark":
                base = QLinearGradient(0, 0, w, h)
                base.setColorAt(0.0, QColor("#07090F"))
                base.setColorAt(0.52, QColor("#0D111C"))
                base.setColorAt(1.0, QColor("#080A11"))
                p.fillRect(self.rect(), base)
                orbs = (
                    (0.14 * w, 0.12 * h, max(w, h) * 0.56, QColor(96, 165, 250, 62)),
                    (0.86 * w, 0.22 * h, max(w, h) * 0.50, QColor(192, 132, 252, 54)),
                    (0.50 * w, 0.92 * h, max(w, h) * 0.52, QColor(52, 211, 153, 38)),
                )
            else:
                base = QLinearGradient(0, 0, w, h)
                base.setColorAt(0.0, QColor("#E5EDF8"))
                base.setColorAt(0.52, QColor("#EEF3FB"))
                base.setColorAt(1.0, QColor("#E3EAF5"))
                p.fillRect(self.rect(), base)
                orbs = (
                    (0.14 * w, 0.12 * h, max(w, h) * 0.58, QColor(125, 211, 252, 145)),
                    (0.86 * w, 0.20 * h, max(w, h) * 0.52, QColor(216, 180, 254, 120)),
                    (0.50 * w, 0.92 * h, max(w, h) * 0.54, QColor(167, 243, 208, 125)),
                )
            for cx, cy, rad, col in orbs:
                g = QRadialGradient(QPointF(cx, cy), rad)
                g.setColorAt(0.0, col)
                g.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
                p.fillRect(self.rect(), g)


class GlassPanel(QFrame):
    """Unified translucent Liquid Glass surface for main content sheets."""
    def __init__(self, parent=None, theme: str = "dark", radius: float = 24.0):
        super().__init__(parent)
        self._theme = normalize_theme(theme)
        self._radius = radius

    def set_theme(self, theme: str) -> None:
        resolved = normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def paintEvent(self, event):
        face = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -4.0)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            _paint_liquid_glass(painter, face, self._radius, self._theme)


class GlassToolbar(QFrame):
    """A floating Liquid Glass pill capsule for desktop navigation and overlay headers."""
    def __init__(self, parent=None, theme: str = "dark", radius: float = 24.0):
        super().__init__(parent)
        self._theme = normalize_theme(theme)
        self._radius = radius
        self.setMinimumHeight(46)

    def set_theme(self, theme: str) -> None:
        resolved = normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            self.update()

    def paintEvent(self, event):
        face = QRectF(self.rect()).adjusted(2.0, 1.5, -2.0, -3.5)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            _paint_liquid_glass(painter, face, self._radius, self._theme)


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
                fill = QColor(255, 255, 255, 28) if self._theme == "dark" else QColor(15, 23, 42, 26)
                border = QColor(255, 255, 255, 48) if self._theme == "dark" else QColor(15, 23, 42, 34)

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
            painter.setPen(QColor(t["ink"] if enabled else t["subtle"]))
            painter.setFont(self.font())
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, self.text())


def palette(theme: str = "dark"):
    """Also theme the native glyphs and popup controls not covered by QSS."""
    t = tokens(theme)
    pal = QPalette()
    base_bg = "#080A11" if normalize_theme(theme) == "dark" else "#E7EEF8"
    input_bg = "#121726" if normalize_theme(theme) == "dark" else "#FFFFFF"
    card_bg = "#161B2B" if normalize_theme(theme) == "dark" else "#F6FAFF"
    colors = {
        QPalette.Window: base_bg, QPalette.WindowText: t["ink"],
        QPalette.Base: input_bg, QPalette.AlternateBase: card_bg,
        QPalette.Text: t["ink"], QPalette.Button: card_bg,
        QPalette.ButtonText: t["ink"], QPalette.PlaceholderText: t["subtle"],
        QPalette.Highlight: t["accent"], QPalette.HighlightedText: t["accent_text"],
        QPalette.Accent: t["accent"], QPalette.ToolTipBase: card_bg,
        QPalette.ToolTipText: t["ink"], QPalette.Link: t["link"],
        QPalette.LinkVisited: t["muted"], QPalette.Light: t["muted"],
        QPalette.Midlight: t["subtle"], QPalette.Mid: t["rule_hex"],
        QPalette.Dark: base_bg, QPalette.Shadow: "#05070B",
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
    popup_bg = "#161C2B" if normalize_theme(theme) == "dark" else "#F8FBFF"
    popup_border = "#2D3750" if normalize_theme(theme) == "dark" else "#CBD6E8"
    return f"""
QMainWindow, QMessageBox, QStatusBar {{background:{t['bg']}; color:{t['ink']};}}
QWidget#desktop {{background:transparent; color:{t['ink']};}}
QScrollArea, QScrollArea > QWidget > QWidget {{background:transparent;}}
QWidget#page, QWidget#settingsForm {{background:transparent; color:{t['ink']};}}
QLabel {{color:{t['ink']}; background:transparent;}}
QFrame#heroBand {{
    background:transparent;
    border:none;
    border-bottom:1px solid {t['rule']};
}}
QLabel#heroText, QLabel#heroMetric {{color:{t['ink']};}}
QLabel#heroMetric {{padding-left:16px; padding-right:16px;}}
QFrame#card {{
    background:{t['card']};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:20px;
}}
QFrame#card[recommended="yes"] {{
    background:{t['card_best']};
    border:1.5px solid {t['card_best_border']};
    border-radius:20px;
}}
QFrame#settingGroup {{
    background:{t['card']};
    border:1px solid {t['border']};
    border-top-color:{t['border_top']};
    border-radius:18px;
}}
QLabel#toolbarBrand {{font-size:15px; font-weight:700; color:{t['ink']};}}
QLabel#sectionName {{color:{t['ink']}; font-size:16px; font-weight:650; padding-bottom:4px;}}
QLabel#mutedLabel {{color:{t['muted']};}}
QLabel#mutedLabel[error="true"] {{color:{t['warn']};}}

QPushButton {{
    color:{t['ink']}; background:{t['btn_bg']}; border:1px solid {t['btn_border']};
    border-radius:14px; min-height:28px; padding:2px 14px;
}}
QPushButton:hover {{background:{t['btn_hover']}; border-color:{t['border_top']};}}
QPushButton:pressed {{background:{t['btn_pressed']};}}
QPushButton#toolbarNav {{
    background:transparent; color:{t['muted']}; border:1px solid transparent;
    border-radius:15px; min-height:30px; max-height:30px; padding:0px 16px; font-weight:500;
}}
QPushButton#toolbarNav:hover {{background:{t['nav_hover_bg']}; color:{t['ink']};}}
QPushButton#toolbarNav:checked {{
    background:{t['nav_active_bg']}; color:{t['nav_active_fg']};
    border-color:transparent; font-weight:650;
}}
QPushButton#themeToggle {{
    background:{t['btn_bg']}; color:{t['ink']}; border:1px solid {t['border']};
    border-radius:16px; min-height:32px; max-height:32px; padding:0px 14px; font-size:12px; font-weight:500;
}}
QPushButton#themeToggle:hover {{background:{t['btn_hover']}; border-color:{t['accent']};}}
QPushButton#iconBtn {{
    background:{t['btn_bg']}; color:{t['ink']}; border:1px solid {t['border']};
    border-radius:16px; min-height:32px; max-height:32px; padding:0px; font-size:15px; font-weight:700;
}}
QPushButton#iconBtn:hover {{background:{t['btn_hover']}; border-color:{t['border_top']};}}
QPushButton#primary {{
    background:{t['nav_active_bg']}; color:{t['nav_active_fg']};
    border:1px solid transparent; border-radius:15px; min-height:30px; padding:2px 16px; font-weight:650;
}}
QPushButton#primary:hover {{opacity:0.92;}}
QPushButton:focus, QPushButton#toolbarNav:focus {{border-color:{t['accent']};}}
QPushButton#heroChoice {{text-align:left; padding:8px 12px; font-size:14px; font-weight:600; border-radius:14px;}}
QPushButton:disabled {{background:{t['sheet_alt']}; color:{t['subtle']}; border-color:{t['rule']};}}

QLineEdit, QComboBox, QSpinBox, QKeySequenceEdit {{
    background:{t['input_bg']}; color:{t['ink']}; border:1px solid {t['input_border']};
    border-radius:14px; min-height:28px; padding:2px 12px;
    selection-background-color:{t['accent']}; selection-color:{t['accent_text']};
    placeholder-text-color:{t['subtle']};
}}
QLineEdit#toolbarSearch {{
    background:{t['input_bg']}; border:1px solid {t['border']};
    border-radius:16px; min-height:32px; max-height:32px; padding:0px 14px;
}}
QLineEdit:focus, QLineEdit#toolbarSearch:focus, QComboBox:focus, QSpinBox:focus, QKeySequenceEdit:focus {{
    border:1px solid {t['input_focus']};
}}
QComboBox::drop-down {{border:none; width:22px;}}
QComboBox QAbstractItemView, QAbstractItemView, QMenu {{
    background:{popup_bg}; color:{t['ink']}; border:1px solid {popup_border};
    border-radius:12px; padding:4px;
    selection-background-color:{t['accent']}; selection-color:{t['accent_text']};
}}
QMenu::item {{padding:6px 14px; border-radius:8px;}}
QMenu::item:selected {{background:{t['accent']}; color:{t['accent_text']};}}
QMenu::item:disabled {{color:{t['subtle']};}}
QMenu::separator {{background:{t['rule']}; height:1px; margin:4px 8px;}}
QToolTip {{background:{popup_bg}; color:{t['ink']}; border:1px solid {popup_border}; border-radius:8px; padding:4px 8px;}}
QKeySequenceEdit QLineEdit {{background:transparent; border:none; padding:0;}}
QCheckBox {{color:{t['ink']}; spacing:8px;}}
QCheckBox:disabled {{color:{t['subtle']};}}
QTabWidget::pane {{background:transparent; border:none;}}
QTabBar::tab {{background:transparent; color:{t['muted']}; padding:6px 12px; border-bottom:2px solid transparent;}}
QTabBar::tab:selected {{color:{t['ink']}; border-bottom:2px solid {t['accent']};}}
QProgressBar {{background:{t['input_bg']}; border:1px solid {t['border']}; border-radius:9px; color:{t['ink']}; text-align:center;}}
QProgressBar::chunk {{background:{t['accent']}; border-radius:8px;}}
QScrollBar:vertical {{background:transparent; width:7px; margin:4px 2px;}}
QScrollBar::handle:vertical {{background:{t['border']}; border-radius:3.5px; min-height:28px;}}
QScrollBar::handle:vertical:hover {{background:{t['muted']};}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0;}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{background:transparent;}}
"""


STYLE = style_sheet("dark")
