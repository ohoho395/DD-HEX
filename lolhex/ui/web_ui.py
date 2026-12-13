"""Chromium QWebEngineView + QWebChannel bridge for the 1:1 Liquid Glass desktop UI."""
from __future__ import annotations

import base64
import json
import logging
import os
from functools import lru_cache
from importlib import resources
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .. import __version__, i18n, recommend, update
from ..data.public import BANDS
from ..data.tencent import RARITY_CN
from ..panel import split_augment_samples
from . import autostart
from .data_status import data_status_html, statistics_settings_text

log = logging.getLogger(__name__)


def webengine_available() -> bool:
    """Use bundled Chromium QWebEngineView in real GUI sessions; keep offscreen tests fast."""
    if os.environ.get("DDHEX_DISABLE_WEBENGINE") == "1":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
        return False
    try:
        from PySide6.QtWebChannel import QWebChannel  # noqa: F401
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return True
    except Exception:
        return False


def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _short_name(name: str) -> str:
    n = str(name or "").strip()
    if "的" in n and len(n) > 4:
        tail = n.split("的")[-1]
        if len(tail) >= 2:
            return tail[:4]
    return n[:5]


@lru_cache(maxsize=1)
def _bundled_portraits() -> dict[str, str]:
    try:
        return json.loads(resources.files("lolhex.data").joinpath("hero_icons.json").read_bytes()).get("icons") or {}
    except Exception:
        return {}


@lru_cache(maxsize=1)
def _bundled_items() -> dict[str, str]:
    try:
        return (json.loads(resources.files("lolhex.data").joinpath("item_icons.json").read_bytes())
                .get("icons") or {}).get("item") or {}
    except Exception:
        return {}


@lru_cache(maxsize=64)
def _portrait_uri(alias: str) -> str:
    raw = _bundled_portraits().get(alias)
    return f"data:image/jpeg;base64,{raw}" if raw else ""


@lru_cache(maxsize=256)
def _file_data_uri(path: str) -> str:
    try:
        data = Path(path).read_bytes()
        mime = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    except OSError:
        return ""


def _item_uri(icons, item: dict) -> str:
    iid = str(item.get("id") or "")
    if iid:
        raw = _bundled_items().get(iid)
        if raw:
            return f"data:image/png;base64,{raw}"
    path = icons.local("item", item.get("id"), item.get("icon")) if icons and item.get("id") else None
    return _file_data_uri(str(path)) if path else ""


def _update_state(win) -> dict:
    info = win._update_info or {}
    bar = win.update_progress
    # Web 页显示时原生页整体不可见，isHidden() 才能区分进度条自身的显示状态。
    active = not bar.isHidden()
    return {
        "available": bool(info),
        "version": info.get("version") or "",
        "notes": info.get("notes") or "",
        "stage": bar.format() if active else "",
        "progress": bar.value() * 100 // bar.maximum() if active and bar.maximum() > 1 else None,
        "can_start": bool(info) and win.btn_update.isEnabled() and not (win._worker and win._worker.isRunning()),
    }


def build_state_payload(win, snap: dict, d: dict | None) -> dict:
    """Build pure JSON-serializable state snapshot for the Liquid Glass web UI."""
    s = win.engine.settings
    dd = snap.get("data") or {}
    v = snap.get("vision") or {}
    h = snap.get("hero")
    hid = snap.get("hero_id")
    show_win = snap.get("settings", {}).get("show_winrate", True)

    hero_obj = None
    if h:
        r = (d or {}).get("rank") or {}
        b = win.engine.hero_brief(hid) if hid else {}
        parts = []
        if b.get("rank"):
            parts.append(f"第 {b['rank']} / {b.get('total') or '?'} 名")
        if r.get("pick") is not None:
            parts.append(f"出场 {_pct(r['pick'])}")
        if r.get("games"):
            g = r["games"]
            parts.append(f"{g / 10000:.1f} 万场" if g >= 10000 else f"{g:,} 场")
        hero_obj = {
            "id": str(hid or ""),
            "name": str(h.get("name") or ""),
            "nick": str(h.get("nick") or ""),
            "grade": str(b.get("grade") or ""),
            "subtitle": " · ".join(parts),
            "portrait": _portrait_uri(str(h.get("alias") or "")),
            "win_num": f"{r['win'] * 100:.1f}" if show_win and r.get("win") is not None else "",
        }

    panel_obj = None
    if d:
        builds = d.get("builds") or {}
        core_rows = []
        for b in (builds.get("core") or [])[:3]:
            entries = (b.get("items") or [])[:3]
            core_rows.append({
                "ordered": b.get("ordered") is True,
                "items": [{"name": str(it.get("name") or it.get("id") or ""),
                           "icon": _item_uri(win.engine.icons, it)} for it in entries],
                "names": " · ".join(_short_name(it.get("name") or it.get("id") or "") for it in entries),
                "rate": _pct(b.get("win")) if show_win else _pct(b.get("pick")),
            })

        spells = d.get("summoners") or []
        sp_name, sp_rate = "—", ""
        if spells:
            pair = spells[0].get("spells") or []
            sp_name = " + ".join(_short_name(x.get("name") or "") for x in pair[:2]) or "—"
            sp_rate = _pct(spells[0].get("win")) if show_win else _pct(spells[0].get("pick"))

        skills = d.get("skills") or []
        sk_name, sk_rate = "—", ""
        if skills:
            keys = [k for k in (skills[0].get("max") or []) if k in ("Q", "W", "E")]
            if keys:
                sk_name = " ".join(f"{role} {k}" for role, k in zip(("主", "副"), keys))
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

        reliable = s.reliable_games
        qualified, low = split_augment_samples(d.get("augments") or [], reliable)

        def _fmt_aug(a, is_main):
            n = a.get("evidence_games") or a.get("games") or 0
            return {
                "name": str(a["name"]),
                "rarity": str(a.get("rarity") or ""),
                "games": f"{n / 10000:.1f}万" if n >= 10000 else f"{n:,}",
                "delta": f"{a['delta']:+.1f}",
                "strong": bool(is_main and (a.get("delta") or 0) > 0),
            }

        panel_obj = {
            "core": core_rows,
            "quick": {
                "spell_name": sp_name, "spell_rate": sp_rate,
                "skill_name": sk_name, "skill_rate": sk_rate,
                "gear_name": " · ".join(p for p in gear_parts if p) or "—",
                "gear_rate": gear_rate,
            },
            "augments": [_fmt_aug(a, True) for a in qualified[:8]],
            "low_augments": [_fmt_aug(a, False) for a in low[:3]],
            "reliable_text": f"{reliable:,} 局",
        }

    # Offer evaluation
    ev = snap.get("evaluation") or {}
    pending = (snap.get("offer") or {}).get("pending_columns") or ()
    waiting = any(pending)
    offer_slots = []
    for i, row in enumerate(ev.get("slots") or []):
        index = row.get("index", i)
        if 0 <= index < len(pending) and pending[index]:
            offer_slots.append({
                "pending": True, "name": "识别中…", "best": False, "verdict_label": "",
                "rarity": "", "tier": "", "win": "", "delta": "", "games": "", "note": "",
            })
            continue
        verdict = row.get("verdict")
        best = verdict == "best" and not row.get("sample_warning") and not waiting
        label = {"best": "首选", "ok": "可选", "reroll": "可考虑刷新", "nodata": "无数据"}.get(verdict, "未识别")
        if verdict == "best" and row.get("sample_warning"):
            label = "仅供参考"
        if waiting and verdict == "best":
            label = ""
        tier = " · ".join(x for x in (RARITY_CN.get(row.get("rarity")), row.get("tier")) if x)
        win_txt = ""
        if show_win:
            win_txt = recommend.win_text(row).removeprefix("胜率")
        note = ""
        if verdict == "nodata":
            note = {"excluded": recommend.NODATA_NOTE, "new": recommend.NEW_NOTE,
                    "rare": "本英雄暂无可靠样本", "tier_only": "仅有官方评级，暂无胜率样本"}.get(
                        row.get("basis"), "暂无可靠样本")
        offer_slots.append({
            "pending": False,
            "name": str(row.get("name") or "未识别"),
            "rarity": str(row.get("rarity") or ""),
            "tier": tier,
            "verdict_label": label,
            "best": best,
            "win": win_txt,
            "delta": f"较基准 {row['score']:+.1f}" if row.get("basis") == "hero_win" and row.get("score") is not None else "",
            "games": f"{row['games']:,} 局" if row.get("games") is not None else "",
            "note": note,
        })

    heroes_list = [
        {"id": str(k), "name": str(v2.get("name") or ""), "nick": str(v2.get("nick") or ""),
         "search": f"{v2.get('name', '')} {v2.get('nick', '')} {v2.get('alias', '')}".lower()}
        for k, v2 in (win.engine.store.heroes or {}).items()
    ]
    quick_heroes = heroes_list[:12]

    phase_cn = {None: "待机中 · 等待游戏窗口", "client": "客户端 · 选英雄识别中", "ingame": "对局中 · 识别运行中"}
    band_name = BANDS.get(dd.get("band_effective"), "全体")

    return {
        "version": __version__,
        "update": _update_state(win),
        "theme": getattr(win, "_theme", "dark"),
        "tab": win.tabs.currentIndex(),
        "band": s.data_band or "",
        "bands": [{"code": "", "label": "全体分段"}] + [{"code": c, "label": BANDS[c]} for c in BANDS],
        "langs": [{"code": c, "name": n} for c, n in i18n.LANGS],
        "hero": hero_obj,
        "hero_panel": panel_obj,
        "quick_heroes": quick_heroes,
        "heroes": heroes_list,
        "offer": {
            "advice": ("卡片更新中，等待识别确认" if waiting else ev.get("advice")) or "未在选海克斯",
            "pentakill": recommend.pentakill_text(ev.get("pentakill"), show_win=show_win) if ev and not waiting else "",
            "slots": offer_slots,
        },
        "settings": {
            "game_lang": s.game_lang,
            "show_winrate": s.show_winrate,
            "overlay_corner": s.overlay_corner,
            "overlay_hotkey": s.overlay_hotkey,
            "hotkey_status": win.hotkey_status.text(),
            "hotkey_error": bool(win.hotkey_status.property("error")),
            "badge_position": s.badge_position,
            "smoothing_games": s.smoothing_games,
            "reliable_games": s.reliable_games,
            "check_data_updates": s.check_data_updates,
            "autostart": autostart.is_enabled(),
        },
        "about_data": statistics_settings_text(
            dd, enabled=s.check_data_updates, update_source=update.download_page()
        ).replace("\n", " · "),
        "status_left": phase_cn.get(snap.get("phase"), "待机中") + (
            " · 识别" + {"idle": "待机", "paused": "暂停", "scanning": "扫描中"}.get(v.get("status"), "")
            if snap.get("phase") else ""
        ),
        "status_right": f"{band_name} · {data_status_html(dd)}",
    }


class WebBridge(QObject):
    """JS -> Python bridge exposed via QWebChannel as `window.ddhex`."""

    ready_signal = Signal()

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self._win = win

    @Slot()
    def ready(self) -> None:
        self.ready_signal.emit()

    @Slot(int)
    def setTab(self, page: int) -> None:
        self._win.tabs.setCurrentIndex(max(0, min(2, int(page))))
        self._win.refresh()

    @Slot()
    def toggleTheme(self) -> None:
        self._win._toggle_theme()

    @Slot(str)
    def setTheme(self, theme: str) -> None:
        self._win.apply_theme(theme)

    @Slot(str)
    def setBand(self, band: str) -> None:
        idx = self._win.band_box.findData(band or "")
        if idx >= 0:
            self._win.band_box.setCurrentIndex(idx)
        self._win.engine.set_band(band or None)
        self._win.refresh()

    @Slot(str)
    def selectHero(self, hero_id: str) -> None:
        self._win.engine.set_hero(hero_id or None)
        self._win.refresh()

    @Slot(str)
    def searchHero(self, query: str) -> None:
        self._win.search.setText(query)
        self._win._search_pick()
        self._win.refresh()

    @Slot()
    def rescan(self) -> None:
        self._win.engine.rescan()

    @Slot()
    def recalibrate(self) -> None:
        self._win._recalibrate()

    @Slot(str, "QVariant")
    def setSetting(self, key: str, value) -> None:
        w = self._win
        if key == "show_winrate":
            w.set_winrate.setChecked(bool(value))
        elif key == "check_data_updates":
            w.set_data.setChecked(bool(value))
        elif key == "smoothing_games":
            w.set_smoothing.setValue(int(value))
        elif key == "reliable_games":
            w.set_reliable.setValue(int(value))
        elif key == "overlay_corner":
            w.set_corner.setCurrentIndex(0 if value == "top-right" else 1)
        elif key == "badge_position":
            idx = w.set_badge.findData(value)
            if idx >= 0:
                w.set_badge.setCurrentIndex(idx)
        elif key == "game_lang":
            idx = w.set_lang.findData(value)
            if idx >= 0:
                w.set_lang.setCurrentIndex(idx)

    @Slot(bool)
    def toggleAutostart(self, on: bool) -> None:
        self._win.set_auto.setChecked(bool(on))

    @Slot()
    def clearShots(self) -> None:
        self._win._clear_saved_screenshots()

    @Slot()
    def checkUpdate(self) -> None:
        self._win.check_update(manual=True)

    @Slot()
    def startUpdate(self) -> None:
        if _update_state(self._win)["can_start"]:
            self._win._start_update()
            self._win.refresh()

    @Slot(str)
    def setHotkey(self, text: str) -> None:
        self._win._hotkey_edited(QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText))
        self._win.refresh()

    @Slot()
    def clearHotkey(self) -> None:
        self.setHotkey("")


class LiquidWebHost(QWidget):
    """Hosts the offline Chromium QWebEngineView displaying lolhex/ui/web/index.html."""

    failed = Signal(str)

    def __init__(self, win, parent=None):
        super().__init__(parent)
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self._win = win
        self._loaded = False
        self._pending_json: str | None = None
        self._last_json: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        self.view.page().setBackgroundColor(QColor("#07090E"))
        self.bridge = WebBridge(win, self)
        self.bridge.ready_signal.connect(self._on_ready)
        self.channel = QWebChannel(self.view.page())
        self.channel.registerObject("ddhex", self.bridge)
        self.view.page().setWebChannel(self.channel)
        self.view.loadFinished.connect(self._on_load_finished)
        self.view.renderProcessTerminated.connect(self._on_render_terminated)
        lay.addWidget(self.view)

    def load(self) -> None:
        html_path = Path(__file__).resolve().parent / "web" / "index.html"
        self.view.setUrl(QUrl.fromLocalFile(str(html_path)))

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            self._loaded = False
            self.failed.emit("Web 页面加载失败")
            return
        self._on_ready()

    def _on_render_terminated(self, status, code: int) -> None:
        self._loaded = False
        log.warning("Web 渲染进程已退出（%s，退出码 %d）", status, code)
        self.failed.emit("Web 渲染进程已退出")

    def _on_ready(self) -> None:
        self._loaded = True
        if self._pending_json:
            self._flush(self._pending_json)

    def _flush(self, serialized: str) -> None:
        self.view.page().runJavaScript(f"window.renderState && window.renderState({serialized});")

    def push_state(self, payload: dict) -> None:
        serialized = json.dumps(payload, ensure_ascii=False)
        if serialized == self._last_json:
            return
        self._last_json = serialized
        self._pending_json = serialized
        if self._loaded:
            self._flush(serialized)
