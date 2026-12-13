"""自动截图：每次三选一、每次选英雄各截一张；存的是不涂掉浮窗的原样截图。"""
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")

from lolhex.ui import autoshot  # noqa: E402
from lolhex.vision import capture, window  # noqa: E402


@pytest.fixture
def engine(monkeypatch):
    e = SimpleNamespace(settings=SimpleNamespace(debug_mode=True), state={}, _scan_epoch=0,
                        game=11, client=22, foreground=11, rect=window.Rect(0, 0, 60, 40))
    e.snapshot = lambda: e.state
    monkeypatch.setattr(window, "find_game_window", lambda: e.game)
    monkeypatch.setattr(window, "find_client_window", lambda: e.client)
    monkeypatch.setattr(window, "foreground_window", lambda: e.foreground)
    monkeypatch.setattr(window, "client_rect", lambda hwnd: e.rect)
    return e


def tick(shot, snap):
    e = shot.engine
    e.state = snap
    shot.tick(snap, e.game, 0 if e.game else e.client)


def offer_snap(slots=("1", "2", "3")):
    return {"phase": "ingame", "evaluation": {"x": 1}, "offer": {"slots": list(slots)}}


@pytest.fixture
def env(tmp_path, monkeypatch, engine):
    monkeypatch.setenv("DDHEX_HOME", str(tmp_path))
    later = []
    monkeypatch.setattr(autoshot.QTimer, "singleShot", lambda ms, fn: later.append(fn))
    class InlineThread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(autoshot, "Thread", InlineThread)
    shots = []

    def grab(rect, mask=True):
        shots.append(mask)  # 自动截图要看浮窗摆得对不对：不涂
        return np.full((40, 60, 3), 128, np.uint8) + np.arange(60, dtype=np.uint8)[None, :, None]
    monkeypatch.setattr(capture, "grab", grab)
    return autoshot.AutoShot(engine), later, shots, engine


def run(later):
    while later:
        later.pop(0)()


def test_one_shot_per_offer_unmasked(env):
    shot, later, shots, _ = env
    snap = offer_snap()
    tick(shot, snap)
    run(later)
    assert shots == [False]
    tick(shot, snap)  # 同一次三选一不重复截
    run(later)
    assert len(shots) == 1
    tick(shot, offer_snap(["4", "5", "6"]))  # 刷新后换了三张：再截
    run(later)
    assert len(shots) == 2
    files = sorted(p.name for p in autoshot.shots_dir().glob("*.png"))
    assert len(files) == 2 and all(n.endswith("-三选一.png") for n in files)


def test_champ_select_waits_until_labels_settle(env, monkeypatch):
    shot, later, shots, engine = env
    engine.game, engine.foreground = 0, engine.client
    clock = [100.0]
    monkeypatch.setattr(autoshot.time, "monotonic", lambda: clock[0])
    def cs(n):
        return {"phase": "client", "champ_select": {"team": [{"hero_id": str(i), "grade": "A"} for i in range(n)], "bench": []}}
    tick(shot, cs(2)); run(later)
    clock[0] += 2; tick(shot, cs(4)); run(later)   # 还在陆续识别：不截
    assert not shots
    clock[0] += 4; tick(shot, cs(4)); run(later)   # 4 个稳定 4 秒：截
    assert len(shots) == 1
    clock[0] += 5; tick(shot, cs(4)); run(later)   # 没变化：不重复截
    assert len(shots) == 1
    tick(shot, cs(5)); clock[0] += 5; tick(shot, cs(5)); run(later)  # 又多标一个：再截
    assert len(shots) == 2
    tick(shot, {"phase": "client", "champ_select": None})                  # 离开选人界面：下一局重新算
    tick(shot, cs(3)); clock[0] += 5; tick(shot, cs(3)); run(later)
    assert len(shots) == 3


def test_off_by_default_does_nothing(env):
    shot, later, shots, engine = env
    engine.settings.debug_mode = False  # 只在调试模式（debug.txt）下截
    tick(shot, offer_snap())
    assert not later and not shots


def test_pending_offer_does_not_consume_the_stable_screenshot(env):
    shot, later, shots, _ = env
    offer = {"slots": ["1", "2", "3"], "pending_columns": (False, True, False)}
    tick(shot, {**offer_snap(), "offer": offer})
    assert not later and not shots
    offer["pending_columns"] = (False, False, False)
    tick(shot, {**offer_snap(), "offer": offer})
    run(later)
    assert shots == [False]


def test_filename_uses_capture_completion_before_png_encoding(env, monkeypatch):
    from datetime import datetime, timedelta

    import cv2

    shot, later, shots, _ = env
    clock = [datetime(2026, 10, 30, 12, 0, 0)]
    class Clock:
        @staticmethod
        def now():
            return clock[0]
    original = cv2.imencode
    def encode(*args):
        clock[0] += timedelta(seconds=2)
        return original(*args)
    monkeypatch.setattr(autoshot, 'datetime', Clock)
    monkeypatch.setattr(cv2, 'imencode', encode)
    tick(shot, offer_snap())
    run(later)
    assert shots == [False]
    assert [p.name for p in autoshot.shots_dir().glob('*.png')] == ['20261030-120000-000-三选一.png']


def test_png_failure_releases_busy_without_incomplete_file(env, monkeypatch):
    import cv2
    shot, later, _, _ = env
    monkeypatch.setattr(cv2, 'imencode', lambda *args: (False, None))
    tick(shot, offer_snap())
    run(later)
    assert not shot._busy and not list(autoshot.shots_dir().glob('*.png'))


def test_screenshot_thread_closes_its_capture_instance(tmp_path, monkeypatch, engine):
    """每张截图一个新线程，线程里开的 mss 要关掉；不关的话每张都留一块 GDI 位图（4K 约 33MB）。"""
    import threading

    import mss

    opened = []

    class FakeMSS:
        def __init__(self):
            self.closed = False
            opened.append(self)

        def grab(self, mon):
            img = np.full((mon["height"], mon["width"], 4), 128, np.uint8)
            img[:, :, 0] += np.arange(mon["width"], dtype=np.uint8)[None, :]
            return img

        def close(self):
            self.closed = True
    monkeypatch.setattr(mss, "MSS", FakeMSS)
    monkeypatch.setenv("DDHEX_HOME", str(tmp_path))
    monkeypatch.setattr(autoshot.QTimer, "singleShot", lambda ms, fn: fn())
    shot = autoshot.AutoShot(engine)
    for slots in (['1', '2', '3'], ['4', '5', '6']):
        tick(shot, offer_snap(slots))
        for t in threading.enumerate():
            if t.name == "debug-screenshot":
                t.join(5)
        assert not shot._busy
    assert len(opened) == 2 and all(m.closed for m in opened)
    assert len(list(autoshot.shots_dir().glob('*.png'))) == 2


@pytest.mark.parametrize("phase,delay", [("ingame", 900), ("client", 300)])
def test_foreground_required_at_schedule_and_timeout(env, monkeypatch, phase, delay):
    shot, later, shots, e = env
    delays = []

    def schedule(ms, callback):
        delays.append(ms)
        later.append(callback)

    monkeypatch.setattr(autoshot.QTimer, "singleShot", schedule)
    snap = offer_snap()
    if phase == "client":
        e.game = 0
        snap = {"phase": "client", "champ_select": {"team": [{"hero_id": "1", "grade": "A"}]}}
        monkeypatch.setattr(autoshot, "CS_STABLE_S", 0)
    e.foreground = 99
    tick(shot, snap)
    assert not later and not shot._busy
    e.foreground = e.game or e.client
    tick(shot, snap)
    assert delays == [delay] and shot._busy
    e.foreground = 99
    run(later)
    assert not shots and not shot._busy
    e.foreground = e.game or e.client
    tick(shot, snap)
    run(later)
    assert shots == [False]  # 切回来时同一轮可以重试。


@pytest.mark.parametrize("change", ["window", "minimized", "phase", "end", "reroll", "pending", "rescan", "debug"])
def test_stale_delayed_offer_does_not_start_worker(env, monkeypatch, change):
    shot, later, shots, e = env
    snap = offer_snap()
    snap["offer"]["_scan_context"] = (0, e.game, e.rect)
    tick(shot, snap)
    assert shot._busy and len(later) == 1
    if change == "window":
        e.game = e.foreground = 12
    elif change == "minimized":
        e.rect = None
    elif change == "phase":
        e.state["phase"] = "client"
    elif change == "end":
        e.state["offer"] = None
    elif change == "reroll":
        e.state["offer"]["slots"][0] = "4"
    elif change == "pending":
        e.state["offer"]["pending_columns"] = (True, False, False)
    elif change == "rescan":
        e._scan_epoch += 1
    else:
        e.settings.debug_mode = False
    monkeypatch.setattr(autoshot, "Thread", lambda **kw: pytest.fail("过期请求不应启动截图线程"))
    run(later)
    assert not shots and not shot._busy


@pytest.mark.parametrize("change", ["end", "cards"])
def test_client_selection_must_still_match_at_timeout(env, monkeypatch, change):
    shot, later, shots, e = env
    e.game, e.foreground = 0, e.client
    monkeypatch.setattr(autoshot, "CS_STABLE_S", 0)
    tick(shot, {"phase": "client", "champ_select": {"cards": [{"hero_id": "1", "grade": "A"}]}})
    assert shot._busy
    e.state["champ_select"] = None if change == "end" else {"cards": [{"hero_id": "2", "grade": "A"}]}
    run(later)
    assert not shots and not shot._busy


def test_stale_timer_cannot_capture_or_cancel_identical_new_offer(env):
    shot, later, shots, _ = env
    tick(shot, offer_snap())
    tick(shot, {"phase": "ingame"})
    assert not shot._busy
    tick(shot, offer_snap())
    assert len(later) == 2
    later.pop(0)()
    assert not shots and shot._busy
    run(later)
    assert shots == [False] and not shot._busy


def test_identical_cards_in_new_evaluation_cannot_reuse_old_timer(env):
    shot, later, shots, e = env
    e._evaluation_revision = 1
    tick(shot, offer_snap())
    # 两帧浮窗刷新之间旧卡组消失，新卡组又出现，窗口和三个 ID 恰好没变。
    e._evaluation_revision += 2
    run(later)
    assert not shots and not shot._busy
    tick(shot, offer_snap())
    run(later)
    assert shots == [False]


@pytest.mark.parametrize("change", ["move", "alt_tab", "end", "during_grab"])
def test_worker_checks_latest_session_and_rect(env, monkeypatch, change):
    shot, later, shots, e = env
    workers = []

    class DeferredThread:
        def __init__(self, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            workers.append(self.run)

    monkeypatch.setattr(autoshot, "Thread", DeferredThread)
    original = capture.grab
    rects = []

    def grab(rect, mask):
        rects.append(rect)
        if change == "during_grab":
            e.foreground = 99
        return original(rect, mask)

    monkeypatch.setattr(capture, "grab", grab)
    tick(shot, offer_snap())
    run(later)
    assert len(workers) == 1
    if change == "move":
        e.rect = window.Rect(-1920, 200, 1920, 1080)
    elif change == "alt_tab":
        e.foreground = 99
    elif change == "end":
        e.state["offer"] = None
    run(workers)
    assert not shot._busy
    if change == "move":
        assert rects == [e.rect] and shots == [False]
        assert len(list(autoshot.shots_dir().glob("*.png"))) == 1
    else:
        assert shots == ([False] if change == "during_grab" else [])
        assert not list(autoshot.shots_dir().glob("*.png"))
