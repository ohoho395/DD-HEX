"""Concurrency, thread-safety, update security, and boundary regression tests."""
from __future__ import annotations

import gzip
import hashlib
import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from lolhex import patch, recommend, update
from lolhex.config import Settings
from lolhex.data import http
from lolhex.engine import Engine, rank_grade
from lolhex.vision import window as win
from lolhex.vision.detector import AugmentDetector, Calibration
from lolhex.vision.matcher import NameMatcher
from lolhex.vision.window import Rect


def test_engine_vision_state_and_snapshot_are_thread_safe(store):
    engine = Engine(Settings(), store=store)
    errors = []

    def writer():
        try:
            for i in range(400):
                engine._set_vision(status="scanning" if i % 2 else "idle",
                                   calibrated=bool(i % 3), last_scan=float(i), blank=False)
        except Exception as e:
            errors.append(e)

    def reader():
        try:
            for _ in range(400):
                snap = engine.snapshot()
                assert "vision" in snap
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader),
               threading.Thread(target=reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors


def test_detector_handles_concurrent_reset_calibration_without_attribute_error(tmp_path):
    matcher = NameMatcher({"1": "虚幻武器"})
    det = AugmentDetector(matcher, tmp_path / "cal.json")
    rect = Rect(0, 0, 1920, 1080)
    det.calibration = Calibration(
        width=1920, height=1080,
        boxes=((0.10, 0.40, 0.28, 0.45), (0.40, 0.40, 0.58, 0.45), (0.70, 0.40, 0.88, 0.45)),
        confirmed=True,
    )
    det.reset_calibration()
    assert det.strip_rect(rect) is None
    assert det._read_strip(np.zeros((60, 1600, 3), dtype=np.uint8), rect) is None
    det.invalidate_cache()
    assert det._last_fp is None


def test_window_companion_tracking_is_thread_safe():
    errors = []

    def mutate():
        try:
            for i in range(1, 300):
                win.add_companion(i)
                win._on_foreground(i + 1000)
                win.remove_companion(i)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=mutate) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors


def test_update_download_rejects_path_traversal_http_and_bad_redirect(tmp_path, monkeypatch):
    good_sha = hashlib.sha256(b"payload").hexdigest()
    # Path traversal / invalid installer filename
    for bad_name in ("../evil.exe", "sub/DDHEX-Setup-1.0.0.exe", "evil.exe", "..\\evil.exe"):
        with pytest.raises(ValueError):
            update.download(
                {"file": bad_name, "url": "https://example.com/DDHEX-Setup-1.0.0.exe", "sha256": good_sha},
                folder=tmp_path,
            )

    # Non-HTTPS remote URL rejected
    with pytest.raises(ValueError):
        update.download(
            {"file": "DDHEX-Setup-1.0.0.exe", "url": "http://example.com/DDHEX-Setup-1.0.0.exe", "sha256": good_sha},
            folder=tmp_path,
        )

    # Invalid SHA-256 format rejected
    with pytest.raises(ValueError):
        update.download(
            {"file": "DDHEX-Setup-1.0.0.exe", "url": "https://example.com/DDHEX-Setup-1.0.0.exe", "sha256": "not-a-sha"},
            folder=tmp_path,
        )

    # Redirect to upstream repo rejected and leaves no temp file
    class FakeResp:
        url = "https://github.com/czgreat/aramhex/releases/download/v1.0.0/DDHEX-Setup-1.0.0.exe"
        headers = {"Content-Length": "7"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, _):
            yield b"payload"

    monkeypatch.setattr(update.requests, "get", lambda *a, **k: FakeResp())
    with pytest.raises(ValueError):
        update.download(
            {"file": "DDHEX-Setup-1.0.0.exe", "url": "https://example.com/DDHEX-Setup-1.0.0.exe", "sha256": good_sha},
            folder=tmp_path,
        )
    assert list(tmp_path.iterdir()) == []


def test_patch_decompress_limited_blocks_oversized_gzip_and_sanitizes_script_name(monkeypatch, tmp_path):
    small = b"hello ddhex" * 20
    gz_small = gzip.compress(small)
    assert patch._decompress_limited(gz_small, len(small)) == small

    bomb = gzip.compress(b"A" * 512_000)
    with pytest.raises(ValueError):
        patch._decompress_limited(bomb, 1024)

    monkeypatch.setattr(patch.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(patch.subprocess, "Popen", lambda *a, **k: None)
    script = patch.launch_apply(tmp_path, ["a.exe"], [], "../bad/ver:1.0", pid=1)
    assert script.parent == tmp_path
    assert ".." not in script.name and "/" not in script.name


def test_http_fetch_enforces_max_bytes(monkeypatch):
    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, _):
            yield b"a" * 60
            yield b"b" * 60

    monkeypatch.setattr(http.requests, "get", lambda *a, **k: FakeResp())
    assert len(http.fetch("https://example.com/file", max_bytes=120)) == 120
    with pytest.raises(ValueError):
        http.fetch("https://example.com/file", max_bytes=100)


def test_settings_load_sanitizes_malformed_types_and_ranges(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "scan_interval_ms": "300",
        "idle_scan_ms": -100,
        "refresh_hours": 0.001,
        "match_threshold": 999,
        "overlay": "yes",
        "overlay_corner": "bottom-center",
        "badge_position": "middle",
        "vision_priority": "realtime",
        "color_check": "always",
        "my_rank": "broken",
        "theme": "neon-rainbow",
    }), encoding="utf-8")
    s = Settings.load(cfg)
    assert s.scan_interval_ms == 300
    assert s.idle_scan_ms == 50
    assert s.refresh_hours == 0.25
    assert s.match_threshold == 100.0
    assert s.overlay is True
    assert s.overlay_corner == "top-right"
    assert s.badge_position == "top"
    assert s.vision_priority == "below_normal"
    assert s.color_check == "log"
    assert s.my_rank == {}
    assert s.theme == "dark"


def test_rank_grade_and_recommend_handle_out_of_range_and_null_win(store):
    assert rank_grade(200, 170) == "D"
    fake_store = SimpleNamespace(
        heroes=store.heroes,
        augments=store.augments,
        ranks={"heroes": {"17": {"win": 0.52}},
               "augments": {"1029": {"games": 500, "win": None}, "2128": {"games": 500, "win": 0.55}}},
        hero=lambda hid: None,
        hero_augments=lambda hid: None,
        hero_detail=lambda hid: None,
    )
    ev = recommend.evaluate(fake_store, "17", ["1029", "2128", None])
    assert ev["hero_id"] == "17" and len(ev["slots"]) == 3
