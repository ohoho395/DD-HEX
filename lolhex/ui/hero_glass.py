"""Native PySide6 Liquid Glass Hero view matching the approved single-column minimalist layout."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .. import recommend
from ..panel import split_augment_samples
from . import desktop_style


def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _short_name(name: str) -> str:
    n = str(name or "").strip()
    if "的" in n and len(n) > 4:
        tail = n.split("的")[-1]
        if len(tail) >= 2:
            return tail[:4]
    return n[:5]


@lru_cache(maxsize=128)
def _rounded_icon(path: str, size: int = 28, radius: int = 8) -> QPixmap:
    src = QPixmap(path)
    if src.isNull():
        return QPixmap()
    px = size * 2
    out = QPixmap(px, px)
    out.fill(Qt.transparent)
    with QPainter(out) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1, 1, px - 2, px - 2), radius * 2, radius * 2)
        p.setClipPath(clip)
        scaled = src.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap((px - scaled.width()) // 2, (px - scaled.height()) // 2, scaled)
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 85), 1.8))
        p.drawPath(clip)
    out.setDevicePixelRatio(2)
    return out


class _Dot(QWidget):
    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(10, 10)

    def paintEvent(self, _):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            glow = QColor(self._color)
            glow.setAlpha(70)
            p.setBrush(glow)
            p.drawEllipse(QRectF(0.5, 0.5, 9, 9))
            p.setBrush(self._color)
            p.drawEllipse(QRectF(2.0, 2.0, 6, 6))


class HeroGlassView(QWidget):
    """Single-column Liquid Glass Hero page with real rounded pill cards and rarity filter."""

    def __init__(self, parent=None, theme: str = "dark"):
        super().__init__(parent)
        self._theme = desktop_style.normalize_theme(theme)
        self._rarity_filter = "all"
        self._last_args = None
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(2, 6, 2, 4)
        self._root.setSpacing(18)

    def set_theme(self, theme: str) -> None:
        resolved = desktop_style.normalize_theme(theme)
        if self._theme != resolved:
            self._theme = resolved
            if self._last_args is not None:
                self.render_data(*self._last_args)

    def _clear(self) -> None:
        while self._root.count():
            item = self._root.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def _set_filter(self, code: str) -> None:
        if self._rarity_filter != code:
            self._rarity_filter = code
            if self._last_args is not None:
                self.render_data(*self._last_args)

    def render_data(self, d: dict | None, icons, show_win: bool,
                    reliable_games: int = recommend.RELIABLE_GAMES) -> None:
        self._last_args = (d, icons, show_win, reliable_games)
        self._clear()
        t = desktop_style.tokens(self._theme)
        if not d:
            empty = QLabel("还没有选英雄。点击头像或搜索名字查看出装与加点。")
            empty.setStyleSheet(f"color:{t['muted']};font-size:13px;")
            self._root.addWidget(empty)
            self._root.addStretch(1)
            return

        # ---- 1. 核心三件（整行圆角玻璃胶囊） ----
        builds = d.get("builds") or {}
        core = (builds.get("core") or [])[:3]
        if core:
            sec = QVBoxLayout()
            sec.setSpacing(8)
            hdr = QHBoxLayout()
            hdr.setContentsMargins(6, 0, 6, 2)
            l_title = QLabel("核心三件")
            l_title.setStyleSheet(f"color:{t['muted']};font-size:12px;font-weight:500;")
            r_title = QLabel("胜率" if show_win else "出场率")
            r_title.setStyleSheet(f"color:{t['subtle']};font-size:11px;")
            hdr.addWidget(l_title)
            hdr.addStretch(1)
            hdr.addWidget(r_title)
            sec.addLayout(hdr)

            for idx, b in enumerate(core):
                row_frame = QFrame()
                if idx == 0:
                    row_frame.setObjectName("leadRow")
                    row_frame.setStyleSheet(
                        f"QFrame#leadRow{{background:{t['accent_soft']};border-radius:16px;border:none;}}"
                        "QFrame#leadRow QLabel{background:transparent;}"
                    )
                else:
                    row_frame.setStyleSheet(
                        "QFrame{background:transparent;border-radius:16px;border:none;}"
                    )
                rl = QHBoxLayout(row_frame)
                rl.setContentsMargins(14, 10, 14, 10)
                rl.setSpacing(8)

                entries = (b.get("items") or [])[:3]
                ordered = b.get("ordered") is True
                for j, it in enumerate(entries):
                    if j > 0 and ordered:
                        arr = QLabel("→")
                        arr.setStyleSheet(f"color:{t['subtle']};font-size:11px;")
                        rl.addWidget(arr)
                    path = icons.local("item", it.get("id"), it.get("icon")) if icons and it.get("id") else None
                    if path:
                        pm = _rounded_icon(str(path), 28, 8)
                        if not pm.isNull():
                            ic = QLabel()
                            ic.setPixmap(pm)
                            ic.setToolTip(str(it.get("name") or ""))
                            rl.addWidget(ic)

                names = " · ".join(_short_name(it.get("name") or it.get("id") or "") for it in entries)
                n_lbl = QLabel(names)
                n_lbl.setStyleSheet(
                    f"color:{t['ink']};font-size:13px;font-weight:{600 if idx == 0 else 400};padding-left:6px;"
                )
                rl.addWidget(n_lbl, 1)

                val = _pct(b.get("win")) if show_win else _pct(b.get("pick"))
                v_lbl = QLabel(val)
                v_lbl.setStyleSheet(
                    f"color:{t['accent'] if idx == 0 else t['muted']};font-size:14px;font-weight:{650 if idx == 0 else 500};"
                )
                rl.addWidget(v_lbl)
                sec.addWidget(row_frame)
            self._root.addLayout(sec)

        # ---- 2. 三列圆角玻璃内嵌速查卡（召唤师 | 加点顺序 | 出门/鞋子） ----
        inset = QFrame()
        inset.setStyleSheet(
            f"QFrame#quickInset{{background:{t['card']};border:1px solid {t['rule']};border-radius:18px;}}"
        )
        inset.setObjectName("quickInset")
        il = QHBoxLayout(inset)
        il.setContentsMargins(16, 13, 16, 13)
        il.setSpacing(14)

        spells = d.get("summoners") or []
        sp_name, sp_rate = "—", ""
        if spells:
            pair = spells[0].get("spells") or []
            sp_name = " + ".join(_short_name(s.get("name") or "") for s in pair[:2]) or "—"
            sp_rate = _pct(spells[0].get("win")) if show_win else _pct(spells[0].get("pick"))

        skills = d.get("skills") or []
        sk_text, sk_rate = "—", ""
        if skills:
            keys = [k for k in (skills[0].get("max") or []) if k in ("Q", "W", "E")]
            if keys:
                sk_text = " ".join(f"{role} {k}" for role, k in zip(("主", "副"), keys))
            if show_win and skills[0].get("win") is not None:
                sk_rate = _pct(skills[0].get("win"))

        starts = builds.get("start") or []
        shoes = builds.get("shoes") or []
        gear_parts, gear_rate = [], ""
        if starts:
            its = starts[0].get("items") or ([starts[0]["item"]] if starts[0].get("item") else [])
            if its:
                gear_parts.append(_short_name(its[0].get("name") or ""))
        if shoes:
            its = shoes[0].get("items") or ([shoes[0]["item"]] if shoes[0].get("item") else [])
            if its:
                gear_parts.append(_short_name(its[0].get("name") or ""))
            if show_win and shoes[0].get("win") is not None:
                gear_rate = _pct(shoes[0].get("win"))
        gear_text = " · ".join(p for p in gear_parts if p) or "—"

        cols = (
            ("召唤师", sp_name, sp_rate, True),
            ("加点顺序", sk_text, sk_rate, False),
            ("出门 / 鞋子", gear_text, gear_rate, False),
        )
        for ci, (cap, main_txt, sub_txt, accent) in enumerate(cols):
            if ci > 0:
                sep = QFrame()
                sep.setFixedWidth(1)
                sep.setStyleSheet(f"background:{t['rule']};border:none;")
                il.addWidget(sep)
            col = QVBoxLayout()
            col.setSpacing(3)
            c1 = QLabel(cap)
            c1.setStyleSheet(f"color:{t['subtle']};font-size:11px;")
            c2 = QLabel(main_txt)
            c2.setStyleSheet(f"color:{t['ink']};font-size:13px;font-weight:600;")
            c3 = QLabel(sub_txt or " ")
            c3.setStyleSheet(f"color:{t['accent'] if accent else t['muted']};font-size:12px;font-weight:{600 if accent else 400};")
            col.addWidget(c1)
            col.addWidget(c2)
            col.addWidget(c3)
            il.addLayout(col, 1)
        self._root.addWidget(inset)

        # ---- 3. 推荐海克斯（无网格线 + 可交互稀有度筛选胶囊） ----
        qualified, low = split_augment_samples(d.get("augments", []), reliable_games)
        aug_sec = QVBoxLayout()
        aug_sec.setSpacing(4)
        ah = QHBoxLayout()
        ah.setContentsMargins(6, 2, 4, 6)
        atitle = QLabel("推荐海克斯")
        atitle.setStyleSheet(f"color:{t['muted']};font-size:12px;font-weight:500;")
        ah.addWidget(atitle)
        ah.addStretch(1)

        grp = QButtonGroup(self)
        for code, text in (("all", "全部"), ("prismatic", "棱彩"), ("gold", "黄金"), ("silver", "白银")):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setChecked(self._rarity_filter == code)
            btn.setCursor(Qt.PointingHandCursor)
            active = self._rarity_filter == code
            btn.setStyleSheet(
                f"QPushButton{{background:{t['btn_bg'] if active else 'transparent'};"
                f"color:{t['ink'] if active else t['subtle']};border:none;"
                f"border-radius:11px;min-height:22px;max-height:22px;padding:0px 10px;font-size:11px;}}"
                f"QPushButton:hover{{color:{t['ink']};}}"
            )
            btn.clicked.connect(lambda _c=False, c=code: self._set_filter(c))
            grp.addButton(btn)
            ah.addWidget(btn)
        aug_sec.addLayout(ah)

        def _rarity_col(r):
            return {
                "prismatic": t["rarity_prismatic"],
                "gold": t["rarity_gold"],
                "silver": t["rarity_silver"],
            }.get(r or "", t["muted"])

        rows = qualified if self._rarity_filter == "all" else [
            a for a in qualified if a.get("rarity") == self._rarity_filter
        ]
        for a in rows[:8]:
            r = QHBoxLayout()
            r.setContentsMargins(8, 5, 8, 5)
            r.setSpacing(10)
            r.addWidget(_Dot(_rarity_col(a.get("rarity"))))
            nm = QLabel(str(a["name"]))
            nm.setStyleSheet(f"color:{t['ink']};font-size:13px;")
            r.addWidget(nm, 1)
            games = a.get("evidence_games") or a.get("games") or 0
            gtxt = f"{games / 10000:.1f}万" if games >= 10000 else f"{games:,}"
            gl = QLabel(gtxt)
            gl.setStyleSheet(f"color:{t['subtle']};font-size:11px;")
            r.addWidget(gl)
            r.addSpacing(10)
            strong = (a.get("delta") or 0) > 0
            dl = QLabel(f"{a['delta']:+.1f}")
            dl.setFixedWidth(44)
            dl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            dl.setStyleSheet(f"color:{t['accent'] if strong else t['muted']};font-size:13px;font-weight:{650 if strong else 500};")
            r.addWidget(dl)
            aug_sec.addLayout(r)

        if low and self._rarity_filter == "all":
            sh = QLabel(f"小样本参考 · 不足 {reliable_games:,} 局")
            sh.setStyleSheet(f"color:{t['subtle']};font-size:11px;padding:10px 8px 2px;")
            aug_sec.addWidget(sh)
            for a in low[:3]:
                r = QHBoxLayout()
                r.setContentsMargins(8, 4, 8, 4)
                r.setSpacing(10)
                r.addWidget(_Dot(_rarity_col(a.get("rarity"))))
                nm = QLabel(str(a["name"]))
                nm.setStyleSheet(f"color:{t['muted']};font-size:12px;")
                r.addWidget(nm, 1)
                games = a.get("evidence_games") or a.get("games") or 0
                gl = QLabel(f"{games:,}")
                gl.setStyleSheet(f"color:{t['subtle']};font-size:11px;")
                r.addWidget(gl)
                r.addSpacing(10)
                dl = QLabel(f"{a['delta']:+.1f}")
                dl.setFixedWidth(44)
                dl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                dl.setStyleSheet(f"color:{t['muted']};font-size:12px;")
                r.addWidget(dl)
                aug_sec.addLayout(r)

        self._root.addLayout(aug_sec)
        self._root.addStretch(1)
