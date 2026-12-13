"""选人结果在 OCR 完成后才发布，等待期间玩家仍可手动选英雄。"""

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from lolhex import engine
from lolhex.config import Settings
from lolhex.vision import capture, window
from lolhex.vision.ocr import OCR


@pytest.fixture
def game(store, tmp_path, monkeypatch):
    game = engine.Engine(Settings(), home=tmp_path, store=store)
    monkeypatch.setattr(game, "_prefetch_hero", lambda hid: None)
    return game


def test_manual_hero_wins_between_ocr_check_and_publish(game, monkeypatch):
    ready, resume = threading.Event(), threading.Event()
    publish = game._set_hero_auto

    def delayed(hid, source):
        ready.set()
        assert resume.wait(5)
        publish(hid, source)

    monkeypatch.setattr(game, "_set_hero_auto", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        scan = pool.submit(game._apply_champ_select, {"mine": "1"})
        try:
            assert ready.wait(5)
            game.set_hero("17")
        finally:
            resume.set()
        scan.result(timeout=5)

    state = game.snapshot()
    assert game._manual_hero and (state["hero_id"], state["hero_source"]) == ("17", "manual")
    game._clear_selection()
    publish("1", "ocr")
    state = game.snapshot()
    assert not game._manual_hero and (state["hero_id"], state["hero_source"]) == ("1", "ocr")


def test_new_lobby_keeps_manual_pick_made_during_scan(game, monkeypatch):
    game.set_hero("17")
    game._cs_last_seen = engine.time.monotonic() - game.CS_NEW_GAP - 1
    monkeypatch.setattr(window, "client_rect", lambda hwnd: window.Rect(0, 0, 10, 10))
    monkeypatch.setattr(capture, "grab", lambda rect: np.zeros((10, 10, 3), np.uint8))
    monkeypatch.setattr(capture, "is_blank", lambda image: False)

    def analyze(image, origin):
        game.set_hero("17")  # 新局恰好再次手选同一英雄
        return {"mine": "1"}

    monkeypatch.setattr(game, "analyze_champ_select", analyze)
    game._champ_select_scan(1)
    game._apply_champ_select({"mine": "1"})
    state = game.snapshot()
    assert game._manual_hero and (state["hero_id"], state["hero_source"]) == ("17", "manual")


@pytest.mark.parametrize("mine", [None, "1"])
def test_late_full_screen_ocr_cannot_restore_candidates(game, monkeypatch, mine):
    def detect(image):
        game.set_hero("17")
        return []

    monkeypatch.setattr(OCR, "get", lambda: SimpleNamespace(detect=detect))
    monkeypatch.setattr(engine, "pick_my_hero", lambda found: (mine, ["1", "2"]))
    game._apply_champ_select(None, np.zeros((10, 10, 3), np.uint8))
    state = game.snapshot()
    assert (state["hero_id"], state["hero_source"], state["hero_candidates"]) == ("17", "manual", [])
