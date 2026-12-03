"""Dashboard keyboard traversal and responsive geometry use real Qt controls."""
from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QPushButton

from test_ddhex_ui import window


def show_dashboard(w, engine, app, width):
    engine.set_hero(None)
    engine._set(phase=None)
    w.resize(width, 720)
    w.refresh()
    app.processEvents()
    assert w.dashboard.isVisible()


def test_dashboard_tab_cycle_and_arrow_navigation(window):
    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    w.search.setFocus()
    visited = set()
    for _ in range(24):
        focused = app.focusWidget()
        visited.add(focused)
        QTest.keyClick(focused, Qt.Key_Tab)
    assert {w.search, w.band_box, w._more_button, w.navigation.button(0), w.navigation.button(1),
            w.btn_refresh_data, *w._choice_buttons} <= visited
    w._more_button.setFocus()
    QTest.keyClick(w._more_button, Qt.Key_Backtab)
    assert w.btn_refresh_data.hasFocus()
    w.navigation.button(0).setFocus()
    QTest.keyClick(w.navigation.button(0), Qt.Key_Right)
    assert w.tabs.currentIndex() == 1 and w.navigation.checkedId() == 1


def test_home_primary_controls_visible_and_open_existing_pages(window):
    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    offer = w.navigation.button(1)
    assert w.findChildren(QLineEdit, "toolbarSearch") == [w.search]
    assert [b for b in w.findChildren(QPushButton) if b.text() == "海克斯选择"] == [offer]
    for width, height in ((1100, 720), (420, 780), (360, 600)):
        w.resize(width, height)
        app.processEvents()
        viewport = w.tabs.widget(0).viewport()
        stats_top = w.dashboard.sheet.mapTo(viewport, QPoint()).y()
        assert w._choice_buttons
        for widget in (w.search, offer, *w._choice_buttons):
            bounds = QRect(widget.mapTo(viewport, QPoint()), widget.size())
            assert widget.isVisible() and viewport.rect().contains(bounds)
            assert bounds.bottom() < stats_top
    w.search.setFocus()
    QTest.keyClick(w.search, Qt.Key_Tab)
    assert offer.hasFocus()
    QTest.keyClick(offer, Qt.Key_Space)
    assert w.tabs.currentIndex() == 1
    w.navigation.button(0).click()
    app.processEvents()
    assert w.dashboard.isVisible() and w.search.isVisible()
    choice = w._choice_buttons[0]
    assert choice.isVisible() and not choice.rect().isEmpty(), (choice.text(), choice.rect())
    QTest.mouseClick(choice, Qt.LeftButton, pos=choice.rect().center())
    w.refresh()
    hero_id = engine.snapshot()["hero_id"]
    assert engine.store.heroes[str(hero_id)]["name"] == choice.text()
    assert not w.dashboard.isVisible()


def test_narrow_home_fits_with_vertical_scrollbar(window):
    w, engine, app = window
    show_dashboard(w, engine, app, 420)
    scroll = w.tabs.widget(0)
    w.resize(360, 480)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    app.processEvents()
    viewport = scroll.viewport()
    assert scroll.verticalScrollBar().isVisible()
    assert scroll.horizontalScrollBar().maximum() == 0
    assert w.centralWidget().horizontalScrollBar().maximum() == 0
    for widget in (w.search, w.navigation.button(1), *w._choice_buttons,
                   w.dashboard.sample, w.dashboard.checked):
        left = widget.mapTo(viewport, QPoint()).x()
        assert 0 <= left and left + widget.width() <= viewport.width()


@pytest.mark.parametrize("accept_with", ["mouse", "keyboard"])
def test_home_search_submits_once_and_clears_completion_key(window, accept_with):
    w, engine, app = window
    show_dashboard(w, engine, app, 420)
    w.search.setFocus()
    QTest.keyClicks(w.search, "tm")
    app.processEvents()
    popup = w.search.completer().popup()
    assert popup.isVisible()
    matches = popup.model()
    teemo = next(matches.index(i, 0) for i in range(matches.rowCount())
                 if "提莫" in matches.index(i, 0).data())
    with patch.object(engine, "set_hero", wraps=engine.set_hero) as select:
        if accept_with == "mouse":
            QTest.mouseClick(popup.viewport(), Qt.LeftButton, pos=popup.visualRect(teemo).center())
        else:
            for _ in range(matches.rowCount() + 1):
                if popup.currentIndex() == teemo:
                    break
                QTest.keyClick(popup, Qt.Key_Down)
            assert popup.currentIndex() == teemo
            QTest.keyClick(popup, Qt.Key_Return)
        app.processEvents()
        select.assert_called_once_with("17")
    w.refresh()
    assert engine.snapshot()["hero_id"] == "17" and not w.dashboard.isVisible()
    engine.set_hero(None)
    w.refresh()
    assert w.dashboard.isVisible() and w.search.text() == ""


def test_dashboard_reflow_preserves_focused_hero_and_readable_dates(window):
    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    choice = w._choice_buttons[0]
    choice.setFocus()
    for width in (420, 360, 1100):
        w.resize(width, 720)
        app.processEvents()
        assert choice.hasFocus()
        assert w.tabs.widget(0).horizontalScrollBar().maximum() == 0
        assert w.centralWidget().horizontalScrollBar().maximum() == 0
        for label in (w.dashboard.art.count, w.dashboard.sample, w.dashboard.checked, w.dashboard.message):
            assert label.width() >= label.minimumSizeHint().width()
            assert label.height() + 1 >= label.heightForWidth(label.width())


def test_snapshot_total_and_group_fallback(window):
    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    dash = w.dashboard
    assert w.band_box.itemText(0) == "全体"
    assert [w.band_box.itemData(i) for i in range(w.band_box.count())] == ["", "casual", "mid", "high"]
    data = dict(dataset=True, dataset_matches=4145668, dataset_patch="16.22",
                dataset_origin="bundled", dataset_revision="c31f7267aeec",
                dataset_snapshot="2026-11-06T04:02:35+00:00", band="high")
    dash.display(data, False, "")
    assert dash.art.count.text() == "4,145,668" and "使用全部样本" in dash.band_note.text()
    assert "16.22" in dash.art.origin.text() and "c31f7267aeec" in dash.revision.text()
    assert dash.sample.text() == "2026-11-06 12:02" and dash.checked.text() == "暂无成功记录"
    data.update(band_effective="high", bands_available=True)
    dash.display(data, False, "")
    assert "前 5%" in dash.band_note.text() and dash.art.count.text() == "4,145,668"
    dash.display(dict(dataset=False, data_check_state="failed"), False, "")
    assert dash.art.count.text() == "暂无样本" and "暂无" in dash.revision.text()
    assert dash.band_note.text() == "暂无可用样本" and "没有可用统计" in dash.message.text()
    assert dash.sample.text() == "暂无记录" and dash.checked.text() == "暂无成功记录"


def test_empty_hero_rows_clear_previous_choices(window, monkeypatch):
    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    assert w._choice_buttons
    monkeypatch.setattr(engine.store, "ranks", {})
    w.refresh()
    app.processEvents()
    assert not w._choice_buttons and w._choices_heading.text() == "暂无英雄样本"
    assert not any(b.objectName() == "heroChoice" for b in w._home_focus_order)


def test_runtime_less_motion_keeps_focus_and_finishes_running_effects(window, monkeypatch):
    from PySide6.QtCore import QAbstractAnimation
    from lolhex.ui.dashboard_motion import prefer_less_motion

    w, engine, app = window
    show_dashboard(w, engine, app, 1100)
    monkeypatch.setenv("DDHEX_REDUCE_MOTION", "1")
    assert prefer_less_motion()
    w.motion_action.setChecked(False)
    w.search.setFocus()
    effect = w.dashboard.status_fade
    effect.reveal(False)
    assert effect.state() == QAbstractAnimation.Running
    w.motion_action.trigger()
    assert w.dashboard.reduced and w.search.hasFocus()
    assert effect.state() == QAbstractAnimation.Stopped and effect.effect.opacity() == 1
    w.band_box.setFocus()
    app.processEvents()
    assert all(r.timeline.state() == QAbstractAnimation.Stopped for r in w._control_rings)
    assert next(r.level for r in w._control_rings if r.field is w.band_box) == 1.


def test_segment_popup_previews_rows_and_commits_only_on_accept(window):
    from PySide6.QtTest import QSignalSpy

    w, engine, app = window
    show_dashboard(w, engine, app, 420)
    box = w.band_box
    box.set_reduced_motion(True)
    box.setCurrentIndex(0)
    box.setFocus()
    changed = QSignalSpy(box.currentIndexChanged)
    QTest.mouseClick(box, Qt.LeftButton)
    app.processEvents()
    view = box.view()
    assert view.isVisible() and box.openFraction == 1
    QTest.keyClick(view, Qt.Key_Down)
    assert box.hotRow == 1 and box.currentData() == "" and changed.count() == 0
    QTest.keyClick(view, Qt.Key_Escape)
    assert not view.isVisible() and box.openFraction == 0 and box.hasFocus()

    QTest.keyClick(box, Qt.Key_Down, Qt.AltModifier)
    app.processEvents()
    row = box.model().index(3, 0)
    position = view.visualRect(row).center()
    QTest.mouseMove(view.viewport(), position)
    assert box.hotRow == 3 and box.currentData() == ""
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=position)
    assert not view.isVisible() and box.currentData() == "high" and changed.count() == 1
    assert box._closing_label is None
