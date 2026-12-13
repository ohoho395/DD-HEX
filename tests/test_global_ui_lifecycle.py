"""UI behavior across settings, queued debug captures and background work."""
import threading
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication


def test_winrate_toggle_rebuilds_cached_hero_details(store, tmp_path):
    from lolhex.config import Settings
    from lolhex.engine import Engine
    from lolhex.ui.mainwindow import MainWindow

    QApplication.instance() or QApplication([])
    engine = Engine(Settings(), home=tmp_path, store=store)
    engine._set(hero_id='17')
    window = MainWindow(engine, SimpleNamespace(set_visible=lambda *args: None))
    try:
        window.show()
        window.refresh()
        before = window.tab_hero.text()
        engine.settings.show_winrate = False
        window.refresh()
        assert window.tab_hero.text() == window._hero_html(engine.hero_panel('17'), False)
        assert window.tab_hero.text() != before
        engine.settings.show_winrate = True
        window.refresh()
        assert window.tab_hero.text() == before
    finally:
        window.hide()
        window.deleteLater()


def _debug_shot(monkeypatch, snap):
    from lolhex.ui import autoshot

    game = snap["phase"] == "ingame"
    monkeypatch.setattr(autoshot.win, "find_game_window", lambda: 11 if game else 0)
    monkeypatch.setattr(autoshot.win, "find_client_window", lambda: 22)
    monkeypatch.setattr(autoshot.win, "foreground_window", lambda: 11 if game else 22)
    monkeypatch.setattr(autoshot.win, "client_rect", lambda hwnd: "rect")
    return autoshot.AutoShot(SimpleNamespace(settings=SimpleNamespace(debug_mode=True), snapshot=lambda: snap))


def test_queued_repaint_after_champ_select_ends_clears_drawn_areas(monkeypatch):
    from lolhex.ui import overlay

    cleared = []
    monkeypatch.setattr(overlay.win, "set_drawn", lambda key, rects: cleared.append((key, rects)))
    app = QApplication.instance() or QApplication([])
    layer = overlay.ChampSelectLayer()
    layer.update_from({"champ_select": None}, None)
    layer.paintEvent(None)
    assert ("ChampSelectLayer", []) in cleared
    layer.deleteLater()
    app.processEvents()


def test_autoshot_does_not_mark_busy_skipped_offer_as_saved(monkeypatch):
    from lolhex.ui import autoshot

    scheduled = []
    monkeypatch.setattr(autoshot.QTimer, 'singleShot', lambda ms, fn: scheduled.append(fn))
    snap = {'phase': 'ingame', 'evaluation': {'x': 1}, 'offer': {'slots': ['1', '2', '3']}}
    shot = _debug_shot(monkeypatch, snap)
    shot._running = True
    shot.tick(snap, 11, 0)
    assert not scheduled
    shot._running = False
    shot.tick(snap, 11, 0)
    assert len(scheduled) == 1, 'a skipped offer was marked saved and never retried'


def test_autoshot_encoding_does_not_hold_up_qt_caller(monkeypatch):
    from lolhex.ui import autoshot

    returned, release, finished = threading.Event(), threading.Event(), threading.Event()
    caller = threading.get_ident()
    workers = []
    observed = []
    snap = {'phase': 'ingame', 'evaluation': {'x': 1}, 'offer': {'slots': ['1', '2', '3']}}
    shot = _debug_shot(monkeypatch, snap)
    monkeypatch.setattr(autoshot.QTimer, 'singleShot', lambda ms, fn: fn())

    def encode(*args):
        try:
            workers.append(threading.get_ident())
            assert release.wait(3), 'test did not release the simulated PNG encoder'
        finally:
            shot.cancel()
            shot._running = False
            finished.set()

    def unblock():
        observed.append(returned.wait(.75))
        release.set()

    monkeypatch.setattr(shot, '_grab', encode)
    helper = threading.Thread(target=unblock)
    helper.start()
    try:
        shot.tick(snap, 11, 0)
        returned.set()
        assert finished.wait(3)
    finally:
        release.set()
        helper.join(3)
    assert workers and workers[0] != caller, 'PNG capture/encoding ran on the Qt caller thread'
    assert observed == [True], 'Qt caller could not return while PNG encoding was waiting'


def test_busy_champ_select_capture_is_retried_after_worker_finishes(monkeypatch):
    from lolhex.ui import autoshot

    scheduled = []
    clock = [100.0]
    monkeypatch.setattr(autoshot.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(autoshot.QTimer, 'singleShot', lambda ms, fn: scheduled.append(fn))
    snap = {'phase': 'client', 'champ_select': {'team': [{'grade': 'A'}]}}
    shot = _debug_shot(monkeypatch, snap)
    shot.tick(snap, 0, 22)
    shot._running = True
    clock[0] += 5
    shot.tick(snap, 0, 22)
    assert not scheduled
    shot._running = False
    shot.tick(snap, 0, 22)
    assert len(scheduled) == 1
