from dataclasses import replace

from PySide6.QtWidgets import QMessageBox

from conftest import make_dataset
from test_public import _publish, server
from test_ddhex_ui import window

from lolhex.config import Settings
from lolhex.data import public
from lolhex.engine import Engine
from lolhex.ui import mainwindow
from lolhex.vision.detector import Offer


def test_one_time_refresh_is_queued_and_does_not_enable_auto(tmp_path, server, monkeypatch):
    remote, base = server
    bundled = tmp_path / "bundled"
    make_dataset(bundled, snapshot_at="2026-11-01T12:00:00+08:00")
    _publish(remote, "2026-11-02T12:00:00+08:00")
    monkeypatch.setattr(public, "DATA_RAW_URL", base)
    store = public.PublicStore(tmp_path / "data", bundled=bundled, check_updates=False, managed_official=True)
    eng = Engine(Settings(), home=tmp_path, store=store)
    eng._set(phase="client", champ_select={"mine": "17"})
    eng.request_data_refresh()
    eng.request_data_refresh()
    eng._refresh_data()
    assert eng.snapshot()["data"]["data_check_state"] == "queued"
    assert store.last_successful_check_at is None
    eng._data_wake.clear()
    eng._set(phase=None, champ_select=None)
    assert eng._data_wake.is_set()
    eng._refresh_data()
    assert eng.snapshot()["data"]["data_check_state"] == "updated"
    assert store.last_successful_check_at > 0
    assert not eng.settings.check_data_updates and not store.check_updates
    assert store.dataset.snapshot_at.startswith("2026-11-02")
    checked = store.last_successful_check_at
    def offline(*a, **kw):
        raise public.requests.ConnectionError("offline")
    monkeypatch.setattr(public.requests, "get", offline)
    eng._refresh_data()
    assert store.sync_state == "updated" and store.last_successful_check_at == checked
    eng.request_data_refresh()
    eng._refresh_data()
    assert store.sync_state == "failed" and store.last_successful_check_at == checked
    assert store.dataset.snapshot_at.startswith("2026-11-02")


def test_one_time_refresh_can_activate_after_match_without_second_request(tmp_path, server, monkeypatch):
    remote, base = server
    bundled = tmp_path / "bundled"
    make_dataset(bundled, snapshot_at="2026-11-01T12:00:00+08:00")
    _publish(remote, "2026-11-02T12:00:00+08:00")
    monkeypatch.setattr(public, "DATA_RAW_URL", base)
    store = public.PublicStore(tmp_path / "data", bundled=bundled, check_updates=False, managed_official=True)
    eng = Engine(Settings(), home=tmp_path, store=store)
    original = public.download
    def enter_match(*a, **kw):
        original(*a, **kw)
        eng._set(phase="ingame")
    monkeypatch.setattr(public, "download", enter_match)
    eng.request_data_refresh()
    eng._refresh_data()
    assert store.sync_state == "staged" and store.dataset.snapshot_at.startswith("2026-11-01")
    requests = []
    monkeypatch.setattr(public.requests, "get", lambda *a, **kw: requests.append(a))
    eng._set(phase=None)
    eng._refresh_data()
    assert store.sync_state == "updated" and store.dataset.snapshot_at.startswith("2026-11-02")
    assert not requests and not store.check_updates


def test_home_button_requires_only_one_time_consent_and_stays_separate(window, monkeypatch):
    w, eng, _ = window
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    w.btn_refresh_data.click()
    assert not eng._data_refresh_requested
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    w.btn_refresh_data.click()
    assert eng._data_refresh_requested and not eng.settings.check_data_updates
    assert "最后成功检查" in w.statistics_status.text() and "已排队" in w.statistics_status.text()
    assert not w.btn_refresh_data.isEnabled()
    assert w.btn_check.text() == "检查软件更新"


def _offer(slots, pending=()):
    return Offer(slots, [""] * len(slots), [100] * len(slots), [None] * len(slots),
                 pending_columns=pending)


def test_four_card_search_correction_is_labelled_and_never_reused(window, monkeypatch):
    w, eng, _ = window
    w.tabs.setCurrentIndex(1)
    old = _offer(["2128", "1029", "1373", None])
    eng._on_offer(old)
    w.refresh()
    assert "未识别" in w.offer_cards[3].text()
    target = f"{eng.store.augments['1238']['name']}（1238）"
    monkeypatch.setattr(mainwindow.QInputDialog, "getItem", lambda *a: (target, True))
    w.offer_corrections[3].click()
    assert eng.snapshot()["offer"]["slots"][3] == "1238"
    assert "手动纠正" in w.offer_cards[3].text()
    eng._on_offer(old)
    assert eng.snapshot()["offer"]["slots"][3] == "1238"
    eng._on_offer(replace(old, pending_columns=(True, False, False, False)))
    assert eng.snapshot()["offer"]["slots"][3] is None
    eng._on_offer(_offer(["1238", "1029", "1373", None]))
    assert eng.snapshot()["offer"]["slots"][3] is None
    eng.rescan()
    assert eng.snapshot()["offer"] is None and eng.snapshot()["evaluation"] is None


def test_open_picker_cannot_apply_to_a_replacement_offer(window, monkeypatch):
    w, eng, _ = window
    w.tabs.setCurrentIndex(1)
    old = _offer(["2128", "1029", None])
    eng._on_offer(old)
    w.refresh()
    def choose(*a):
        eng._on_offer(None)
        eng._on_offer(old)  # visually identical, but a different offer generation
        return f"{eng.store.augments['1238']['name']}（1238）", True
    monkeypatch.setattr(mainwindow.QInputDialog, "getItem", choose)
    w.offer_corrections[2].click()
    assert eng.snapshot()["offer"]["slots"][2] is None


def test_correction_cannot_unmask_reroll_between_validation_and_evaluation(window, monkeypatch):
    w, eng, _ = window
    eng._on_offer(_offer(["2128", "1029", None]))
    current = eng.snapshot()["offer"]
    expected = current["offer_id"], tuple(current["ocr_slots"])
    evaluate = eng._reevaluate

    def reroll_then_evaluate(*args, **kwargs):
        eng._mask_offer_columns((False, False, True))
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(eng, "_reevaluate", reroll_then_evaluate)
    assert not eng.correct_slot(2, "1238", expected)
    snap = eng.snapshot()
    assert snap["offer"]["slots"][2] is None
    assert snap["offer"]["pending_columns"][2]
    w.refresh()
    assert "识别中" in w.offer_cards[2].text()


def test_one_time_request_requeues_if_select_starts_before_sync(tmp_path, server, monkeypatch):
    remote, base = server
    bundled = tmp_path / "bundled"
    day = "2026-11-01T12:00:00+08:00"
    make_dataset(bundled, snapshot_at=day)
    _publish(remote, day)
    monkeypatch.setattr(public, "DATA_RAW_URL", base)
    store = public.PublicStore(tmp_path / "data", bundled=bundled, check_updates=False, managed_official=True)
    eng = Engine(Settings(), home=tmp_path, store=store)
    original = store.sync_data

    def enter_select(*args, **kwargs):
        eng._set(phase="client", champ_select={"mine": "17"})
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "sync_data", enter_select)
    eng.request_data_refresh()
    eng._refresh_data()
    assert eng._data_refresh_requested and not eng._data_refresh_running
    assert store.last_successful_check_at is None
    monkeypatch.setattr(store, "sync_data", original)
    eng._set(phase=None, champ_select=None)
    eng._refresh_data()
    assert store.sync_state == "unchanged" and store.last_successful_check_at > 0
    assert not eng._data_refresh_requested and not store.check_updates


def test_one_time_corrupt_download_keeps_previous_snapshot(tmp_path, server, monkeypatch):
    remote, base = server
    bundled = tmp_path / "bundled"
    make_dataset(bundled, snapshot_at="2026-11-01T12:00:00+08:00")
    _publish(remote, "2026-11-02T12:00:00+08:00")
    (remote / "patches" / "16.20" / "heroes.json").write_text("{}")
    monkeypatch.setattr(public, "DATA_RAW_URL", base)
    store = public.PublicStore(tmp_path / "data", bundled=bundled, check_updates=False, managed_official=True)
    eng = Engine(Settings(), home=tmp_path, store=store)
    eng.request_data_refresh()
    eng._refresh_data()
    assert store.sync_state == "failed" and store.last_successful_check_at is None
    assert store.dataset.snapshot_at.startswith("2026-11-01")
    assert not eng._data_refresh_requested and not store.check_updates


def _unread_manual_scene(window, monkeypatch):
    from lolhex.vision.matcher import NameMatcher
    from test_offer_group_transition import group_detector

    w, eng, _ = window
    det, ocr, clock, rect, strip = group_detector(monkeypatch)
    det.clear_tracking()
    det.set_matcher(NameMatcher({"2128": "甲甲", "1029": "乙乙"}))
    eng._detector = det
    ocr.values = ["甲甲", "乙乙", ""]
    first = det.check_strip(strip, rect)
    assert first.slots == ["2128", "1029", None]
    eng._on_offer(first)
    assert eng.correct_slot(2, "1238")
    return w, eng, det, ocr, clock, rect, strip, first


def test_unread_column_visual_reroll_drops_manual_value_without_ocr_id_change(window, monkeypatch):
    from test_reroll_continuity import change_columns
    w, eng, det, ocr, clock, rect, strip, first = _unread_manual_scene(window, monkeypatch)
    # Identical pixels/cache and ordinary OCR maintenance keep the correction.
    eng._on_offer(det.check_strip(strip, rect))
    assert eng.snapshot()["offer"]["slots"][2] == "1238"
    clock[0] += det.recheck_seconds + .1
    for text in ["甲甲", "乙乙", ""]:
        ocr.values = [text]
        eng._on_offer(det.check_strip(strip, rect))
        assert eng.snapshot()["offer"]["slots"][2] == "1238"
        clock[0] += .31
    # Reroll the unread column into another unread title: raw IDs stay identical.
    change_columns(det, rect, strip, 2, value=210)
    ocr.values = [""]
    clock[0] += .31
    next_offer = det.check_strip(strip, rect)
    assert next_offer.slots == first.slots
    eng._on_offer(next_offer)
    assert eng.snapshot()["offer"]["slots"][2] is None
    assert not eng.snapshot()["offer"]["manual_slots"]
    w.refresh()
    assert "手动纠正" not in w.offer_cards[2].text()


def test_low_match_visual_change_masks_manual_card_before_offer_recovery(window, monkeypatch):
    from lolhex.vision import capture
    from test_reroll_continuity import change_columns
    w, eng, det, ocr, clock, rect, strip, _ = _unread_manual_scene(window, monkeypatch)
    change_columns(det, rect, strip, 0, 1, 2, value=210)
    ocr.values = [""] * 3
    clock[0] += .31
    monkeypatch.setattr(capture, "grab", lambda *a: strip)
    assert eng._observed_scan(det, rect, full=False, reason="test") is None
    assert eng.snapshot()["offer"]["pending_columns"][2]
    w.refresh()
    assert "手动纠正" not in w.offer_cards[2].text()
    assert "识别中" in w.offer_cards[2].text()


def test_correction_picker_rejects_changed_visual_before_next_offer_published(window, monkeypatch):
    from test_reroll_continuity import change_columns
    _, eng, det, ocr, clock, rect, strip, _ = _unread_manual_scene(window, monkeypatch)
    current = eng.snapshot()["offer"]
    expected = current["offer_id"], tuple(current["ocr_slots"])
    change_columns(det, rect, strip, 2, value=210)
    ocr.values = [""]
    clock[0] += .31
    det.check_strip(strip, rect)  # OCR is done; the engine hasn't published the new offer yet.
    assert not eng.correct_slot(2, "1373", expected)
