"""Real Qt controls exercise persisted preferences and rendered recommendations."""
import json
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from lolhex.config import Settings
from lolhex.engine import Engine
from lolhex.ui import mainwindow, overlay, web_ui


@pytest.fixture
def window(store, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, 'information', lambda *a, **k: None)
    settings = Settings()
    engine = Engine(settings, store=store)
    engine.state.update(hero_id='17', hero_source='manual', phase='ingame',
                        offer={'slots': ['1029', '2128', '1373']})
    engine._reevaluate()
    ov = overlay.Overlay(engine)
    ov.timer.stop()
    w = mainwindow.MainWindow(engine, ov)
    w.show()
    w.refresh()
    yield w, engine, app
    w.timer.stop()
    w._update_timer.stop()
    w._notify_timer.stop()
    engine.stop()
    w.hide()
    ov.set_visible(False)
    for widget in (w, ov.panel, ov.badges, ov.champ):
        widget.deleteLater()
    app.processEvents()


def test_smoothing_control_updates_html_offer_and_saved_config(window):
    w, engine, _ = window
    before_html = w.tab_hero.text()
    before_score = engine.state['evaluation']['slots'][0]['score']
    w.set_smoothing.setValue(10000)
    assert w.tab_hero.text() != before_html
    assert engine.state['evaluation']['slots'][0]['score'] < before_score
    assert Settings.load().smoothing_games == 10000
    w.set_reliable.setValue(2500)
    assert Settings.load().reliable_games == 2500
    w.set_winrate.setChecked(False)
    assert Settings.load().show_winrate is False


def test_hidden_winrate_covers_pbe_and_pentakill(window):
    w, _, _ = window
    row = {'index': 0, 'augment_id': '3170', 'verdict': 'best', 'name': '重型',
           'basis': 'pbe', 'pbe_games': 5000, 'pbe_win': .56, 'score': 2.0,
           'games': 40, 'win': .6, 'reasons': ['测试服胜率56.0%']}
    ev = {'hero_id': '17', 'advice': '首选重型', 'slots': [row],
          'pentakill': {'hero': True, 'pbe': True, 'rows': [{'key': 'Q', 'win': .56, 'games': 5000}]}}
    w._render_offer(ev, False)
    assert '%' not in w.offer_cards[0].text() + w.offer_advice.text() + w.offer_cards[0].toolTip()
    assert '5000' in w.offer_cards[0].text()
    layer = overlay.BadgeLayer()
    try:
        snap = {'evaluation': ev, 'offer': {'boxes': [(200, 300, 500, 350)]},
                'settings': {'show_winrate': False}}
        assert '%' not in ' '.join(line for item in layer._badge_layout(snap) for line in item[3])
        snap['settings']['show_winrate'] = True
        assert '56.0%' in ' '.join(line for item in layer._badge_layout(snap) for line in item[3])
    finally:
        layer.close()


def test_manual_update_opens_independent_release_page(monkeypatch):
    calls = []
    monkeypatch.setattr(mainwindow.patch, 'install_root', lambda: None)
    monkeypatch.setattr(mainwindow.webbrowser, 'open', calls.append)
    fake = SimpleNamespace(_worker=None, _update_info={'version': '0.2.0', 'page': 'https://github.com/example/ddhex/releases'})
    mainwindow.MainWindow._start_update(fake)
    assert calls == ['https://github.com/example/ddhex/releases']


def test_source_autostart_runs_from_another_directory(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from lolhex.ui import autostart
    captured = []
    real_list2cmdline = subprocess.list2cmdline
    monkeypatch.setattr(autostart.subprocess, 'list2cmdline', lambda args: captured.append(args) or real_list2cmdline(args))
    autostart._command()
    args = captured[0]
    env = {**os.environ, 'DDHEX_HOME': str(tmp_path / 'home')}
    done = subprocess.run([sys.executable, '-c', args[2], '--demo'], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)['app'] == 'DD HEX'


def test_clear_button_only_removes_own_screenshots_after_confirmation(window, monkeypatch):
    w, engine, _ = window
    photos = engine.home / "screenshots"
    offers = engine.home / "shots"
    photos.mkdir()
    offers.mkdir()
    owned = [photos / "20261119-120000-002-1-选英雄.png",
             photos / "20261119-120001-003-三选一.png", offers / "offer_20261119_120000.jpg"]
    nested = offers / 'other'
    nested.mkdir()
    keep = [photos / "family.png", offers / "offer_manual.jpg", nested / owned[-1].name,
            engine.home / "ddhex.log"]
    for path in owned + keep:
        path.write_bytes(b"data")
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda parent, title, text: messages.append(text))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    w.clear_shots.click()
    assert all(p.exists() for p in owned)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    w.clear_shots.click()
    assert messages[-1] == "已删除 3 张截图。"
    assert all(not p.exists() for p in owned)
    assert all(p.read_bytes() == b"data" for p in keep)
    w.clear_shots.click()
    assert messages[-1] == "没有需要清理的截图。"


def test_empty_page_hero_shortcut_loads_the_selected_hero(window):
    from PySide6.QtWidgets import QPushButton
    w, engine, _ = window
    engine.set_hero(None)
    w.refresh()
    choices = w.hero_choices.findChildren(QPushButton)
    assert choices
    choices[0].click()
    w.refresh()
    assert choices[0].text() in w.hero_label.text() and w.hero_choices.isHidden()


def test_reliable_threshold_repaints_hero_page_without_switching_hero(window):
    w, engine, _ = window
    before = w.tab_hero.text()
    w.set_reliable.setValue(100000)
    after = w.tab_hero.text()
    assert engine.state["hero_id"] == "17" and after != before
    assert "小样本参考" in after and "100,000 局" in after


def test_toolbar_navigation_and_programmatic_tab_changes_stay_in_sync(window):
    w, _, _ = window
    for page in (2, 1, 0):
        w.navigation.button(page).click()
        assert w.tabs.currentIndex() == w.navigation.checkedId() == page
    w.tabs.setCurrentIndex(1)
    assert w.navigation.checkedId() == 1
    assert not w.tabs.tabBar().isVisible()


def test_theme_toggle_switches_between_night_and_day_modes_and_persists(window):
    w, engine, _ = window
    assert engine.settings.theme == "dark"
    assert w.btn_theme.text() == "夜间模式"
    w.btn_theme.click()
    assert engine.settings.theme == "light"
    assert w.btn_theme.text() == "日间模式"
    assert w.set_theme.currentData() == "light"
    assert Settings.load().theme == "light"
    w.set_theme.setCurrentIndex(w.set_theme.findData("dark"))
    assert engine.settings.theme == "dark"
    assert w.btn_theme.text() == "夜间模式"
    assert Settings.load().theme == "dark"


def test_web_ui_state_payload_contains_hero_offer_and_settings(window):
    w, engine, _ = window
    snap = engine.snapshot()
    d = engine.hero_panel(snap["hero_id"])
    payload = web_ui.build_state_payload(w, snap, d)
    assert payload["theme"] == "dark"
    assert payload["hero"]["name"]
    assert payload["hero_panel"]["core"]
    assert payload["offer"]["slots"]
    assert payload["settings"]["smoothing_games"] == engine.settings.smoothing_games


def test_web_pending_offer_hides_old_card_by_column_and_suspends_best(window):
    w, engine, _ = window
    snap = engine.snapshot()
    rows = snap["evaluation"]["slots"]
    # 列号与列表顺序不同，且刷新的是第四列。
    old = dict(rows[0], index=3, name="过期卡片", score=123.4)
    snap["evaluation"] = {"slots": [old, *rows], "advice": "选过期卡片"}
    snap["offer"] = {"pending_columns": (False, False, False, True)}
    offer = web_ui.build_state_payload(w, snap, None)["offer"]
    pending, other = offer["slots"][:2]
    assert pending["pending"] and pending["name"] == "识别中…"
    assert not any(pending[k] for k in ("best", "verdict_label", "tier", "rarity", "win", "delta", "games", "note"))
    assert "过期卡片" not in str(offer) and "首选" not in str(offer)
    assert not other["best"] and other["name"] == rows[0]["name"] and other["win"]
    assert not offer["pentakill"] and "等待" in offer["advice"]
    snap["offer"]["pending_columns"] = (False,) * 4
    restored = web_ui.build_state_payload(w, snap, None)["offer"]["slots"][0]
    assert restored["best"] and not restored["pending"] and restored["delta"]


def test_web_update_state_and_button_use_native_worker(webengine, window, monkeypatch):
    w, engine, _ = window
    bridge = w.web_host.bridge
    w.web_host.view.loadFinished.emit(True)

    def state():
        return web_ui.build_state_payload(w, engine.snapshot(), None)["update"]

    assert not state()["available"] and not state()["can_start"]
    monkeypatch.setattr(mainwindow.patch, "install_root", lambda: engine.home)
    monkeypatch.setattr(w, "_busy", lambda: False)
    started = []
    monkeypatch.setattr(mainwindow.UpdateWorker, "start", lambda worker: started.append(worker))
    w._update_found({"version": "9.8.7", "notes": "修复 <识别> & 显示"})
    assert state()["available"] and state()["can_start"]
    assert state()["version"] == "9.8.7" and state()["notes"] == "修复 <识别> & 显示"
    w._worker = SimpleNamespace(isRunning=lambda: True)
    assert not state()["can_start"]
    bridge.startUpdate()
    assert not started
    w._worker = None
    bridge.startUpdate()
    worker, = started
    assert worker.mode == "download" and not state()["can_start"]
    worker.phase.emit("下载文件…")
    assert "下载文件" in state()["stage"] and state()["progress"] is None
    worker.progress.emit(3, 8)
    w.refresh()
    assert not w.update_progress.isVisible()  # 进度条位于被隐藏的原生页面
    assert '"progress": 37' in w.web_host.view.script
    assert state()["progress"] == 37 and "下载文件" in state()["stage"]
    bridge.startUpdate()
    assert len(started) == 1
    worker.finished.emit()
    monkeypatch.setattr(QMessageBox, "exec", lambda self: None)
    w._offer_manual("网络异常")
    assert state()["can_start"] and state()["progress"] is None and not state()["stage"]


def test_web_hotkey_uses_native_validation_and_preserves_last_good_binding(window, monkeypatch):
    w, engine, _ = window
    bridge = web_ui.WebBridge(w)

    def settings():
        return web_ui.build_state_payload(w, engine.snapshot(), None)["settings"]

    bridge.setHotkey("Ctrl+Shift+F8")
    assert settings()["overlay_hotkey"] == Settings.load().overlay_hotkey == "Ctrl+Shift+F8"
    assert w.set_hotkey.keySequence().toString() == "Ctrl+Shift+F8"
    bridge.setHotkey("F8")
    assert "Ctrl 或 Alt" in settings()["hotkey_status"]
    bridge.setHotkey("Ctrl+Unidentified")
    assert settings()["overlay_hotkey"] == "Ctrl+Shift+F8"
    service = w.overlay.hotkey
    monkeypatch.setattr(service, "validate", lambda key: "快捷键已被占用" if key else "")
    bridge.setHotkey("Alt+H")
    assert settings()["hotkey_error"] and settings()["hotkey_status"] == "快捷键已被占用"
    assert settings()["overlay_hotkey"] == Settings.load().overlay_hotkey == "Ctrl+Shift+F8"
    bridge.clearHotkey()
    assert settings()["overlay_hotkey"] == Settings.load().overlay_hotkey == ""
    assert w.set_hotkey.keySequence().isEmpty() and "禁用" in settings()["hotkey_status"]
    assert not settings()["hotkey_error"]


@pytest.fixture
def webengine(monkeypatch):
    """只替换 Chromium，让真实 Qt 信号、主窗口堆栈与桥接照常工作。"""
    class View(QWidget):
        loadFinished = Signal(bool)
        renderProcessTerminated = Signal(object, int)

        def page(self):
            return self

        def setUrl(self, url):
            self.url = url

        def setBackgroundColor(self, color):
            pass

        def setWebChannel(self, channel):
            pass

        def runJavaScript(self, source):
            self.script = source

    channel = SimpleNamespace(registerObject=lambda name, bridge: None)
    monkeypatch.setitem(sys.modules, "PySide6.QtWebChannel", SimpleNamespace(QWebChannel=lambda page: channel))
    monkeypatch.setitem(sys.modules, "PySide6.QtWebEngineWidgets", SimpleNamespace(QWebEngineView=View))
    monkeypatch.setattr(web_ui, "webengine_available", lambda: True)


@pytest.mark.parametrize("crash", [False, True])
def test_web_failure_returns_to_functional_native_page(webengine, window, crash, caplog):
    w, _, _ = window
    host = w.web_host
    assert w.centralWidget().currentWidget() is host
    assert host.view.url.toLocalFile().endswith("index.html")
    host.bridge.setTab(2)
    if crash:
        host.view.loadFinished.emit(True)
        assert "renderState" in host.view.script
        host.view.renderProcessTerminated.emit("CrashedTerminationStatus", 9)
    else:
        host.view.loadFinished.emit(False)
    assert w.web_host is None and host.isHidden()
    assert w.tabs.currentIndex() == 2 and w.btn_check.isVisible()
    assert "原生" in w.statusBar().currentMessage() and "原生" in caplog.text
    assert ("渲染" if crash else "加载") in caplog.text
    if crash:
        assert "CrashedTerminationStatus" in caplog.text
        assert "CrashedTerminationStatus" not in w.statusBar().currentMessage()
    for theme in ("dark", "light"):
        w.apply_theme(theme, save=False)
        assert w.statusBar().palette().windowText().color().name() == mainwindow.desktop_style.tokens(theme)["ink"].lower()
    w.navigation.button(1).click()
    w.refresh()
    assert w.tabs.currentIndex() == 1 and w.offer_cards[0].isVisible()
