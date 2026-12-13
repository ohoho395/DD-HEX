"""重新校准可以打断 OCR，旧画面不能再写回内存或磁盘。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import numpy as np

from lolhex.vision.detector import AugmentDetector
from lolhex.vision.matcher import NameMatcher
from lolhex.vision.ocr import TextLine
from lolhex.vision.window import Rect

SIZE = (640, 360)
WIN = Rect(0, 0, *SIZE)
NAMES = {"1": "甲甲", "2": "乙乙", "3": "丙丙"}


def test_repeated_reset_while_checking_and_scanning():
    det = AugmentDetector(NameMatcher(NAMES), ocr=SimpleNamespace(detect=lambda image: []))
    frame = np.zeros((WIN.height, WIN.width, 3), np.uint8)
    start = Barrier(2, timeout=5)

    def reset():
        for _ in range(100):
            start.wait()
            det.reset_calibration()

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(reset)
        for _ in range(100):
            det.ensure_calibration(*SIZE)
            start.wait()
            det.calibrated_for(*SIZE)
            det.confirmed_for(*SIZE)
            det.column_of(320, 150, WIN)
            assert det.scan_full(frame) is None
        worker.result()
    det.ensure_calibration(*SIZE)
    assert det.calibrated_for(*SIZE) and not det.confirmed_for(*SIZE)


def test_reset_during_full_ocr_discards_old_calibration(tmp_path):
    path = tmp_path / "calibration.json"
    frame = np.zeros((WIN.height, WIN.width, 3), np.uint8)
    lines = [TextLine(name, 1, (cx - 25, 105, cx + 25, 117))
             for cx, name in zip((124, 244, 364), NAMES.values())]

    def detect(image):
        pool.submit(det.reset_calibration).result(timeout=5)
        return lines

    det = AugmentDetector(NameMatcher(NAMES), path, ocr=SimpleNamespace(detect=detect))
    det.ensure_calibration(*SIZE)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert det.scan_full(frame) is None
    assert not det.calibrated_for(*SIZE) and not path.exists()

    # 同一帧能正常定位，但提交之前重置又补了默认位置，不能把默认位置当成已确认的写盘。
    det.ocr.detect = lambda image: lines
    with det.defer_calibration_writes() as commit:
        assert det.scan_full(frame).matched() == 3
        det.reset_calibration()
        det.ensure_calibration(*SIZE)
        commit()
    assert not det.confirmed_for(*SIZE) and not path.exists()


def test_reset_after_strip_geometry_discards_old_cells(monkeypatch):
    det = AugmentDetector(NameMatcher(NAMES), ocr=SimpleNamespace(recognize=lambda crop: ("甲甲", 1)))
    det.ensure_calibration(*SIZE)
    region = det.strip_rect(WIN)
    strip = np.zeros((region.height, region.width, 3), np.uint8)

    def reset_after_geometry(win, cal):
        # 读条带已经取得旧校准；此时清空，不能将旧坐标和重置后的列缓存混用。
        pool.submit(det.reset_calibration).result(timeout=5)
        return region

    monkeypatch.setattr(det, "strip_rect", reset_after_geometry)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert det.check_strip(strip, WIN) is None
    assert det._cells == [None] * 3 and det._stable is None
