"""助手常驻托盘时也要能查到更新：再次打开、定时都会查，正在查或下载时不重复；
设置页「检查更新」按钮独立报告软件版本和统计同步结果。"""

import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from lolhex.ui import mainwindow  # noqa: E402
from lolhex.ui.mainwindow import MainWindow  # noqa: E402


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)

    def emit(self, *a):
        for fn in self.slots:
            fn(*a)


class FakeWorker:
    started = []

    def __init__(self, mode, info=None, parent=None, strict=False, data_sync=None):
        self.mode, self.strict, self.running, self.data_sync = mode, strict, False, data_sync
        self.found, self.uptodate, self.failed, self.finished, self.data_done, self.cloud = (FakeSignal() for _ in range(6))

    def start(self):
        FakeWorker.started.append(self)
        self.running = True

    def isRunning(self):
        return self.running

    def wait(self, ms):
        return True

    def deleteLater(self):
        self.deleted = True


class FakeButton:
    def __init__(self):
        self.enabled, self.text = True, ""

    def setEnabled(self, v):
        self.enabled = v

    def setText(self, t):
        self.text = t


@pytest.fixture(autouse=True)
def qt_application():
    app = mainwindow.QApplication.instance() or mainwindow.QApplication([])
    yield app


def _win():
    shown = []
    data_messages = []
    win = SimpleNamespace(
        engine=SimpleNamespace(settings=SimpleNamespace(install_id="abc"), store=SimpleNamespace()),
        _worker=None, _data_worker=None, _update_info=None, btn_check=FakeButton(), btn_update=FakeButton(),
        data_messages=data_messages, isVisible=lambda: True, isMinimized=lambda: False,
        statusBar=lambda: SimpleNamespace(showMessage=lambda msg, *args: data_messages.append(msg)),
        update_text=SimpleNamespace(setText=lambda t: None),
        update_bar=SimpleNamespace(show=lambda: None),
        tray=SimpleNamespace(showMessage=lambda *a: shown.append(a[1])),
    )
    win.check_update = lambda manual=False: MainWindow.check_update(win, manual)
    win._retire_when_done = lambda attr, worker: MainWindow._retire_when_done(win, attr, worker)
    win._sync_data_now = lambda: "统计数据已是最新。"
    win._on_data_synced = lambda msg: MainWindow._on_data_synced(win, msg)
    win._apply_cloud = lambda cfg: None
    win._in_game = lambda: False
    win._toast = lambda t: MainWindow._toast(win, t)
    win._update_found = lambda info, manual=False: MainWindow._update_found(win, info, manual)
    win._check_failed = lambda msg: shown.append("失败：" + msg)
    win._start_update = lambda: shown.append("开始下载")
    return win, shown


@pytest.fixture
def boxes(monkeypatch):
    said = []
    monkeypatch.setattr(mainwindow, "UpdateWorker", FakeWorker)
    # These cases exercise the retained updater after configuring our own source.
    monkeypatch.setattr(mainwindow.update, "enabled", lambda: True)
    FakeWorker.started = []
    monkeypatch.setattr(mainwindow.QMessageBox, "information", lambda parent, title, text: said.append(text))
    return said


def test_check_skips_while_previous_still_running(boxes):
    win, _ = _win()
    win.check_update()
    win.check_update()  # 上一次还没查完
    assert len(FakeWorker.started) == 1 and not boxes  # 自动检查不打扰用户
    win._worker.running = False
    win.check_update()  # 再次打开助手 / 定时器：再查一次
    assert len(FakeWorker.started) == 2


def test_busy_software_check_does_not_block_manual_statistics_or_its_retry(boxes):
    win, shown = _win()
    win.engine.cloud_changed = lambda: shown.append("wake")
    win.check_update()
    version = win._worker
    win.check_update(manual=True)
    assert version is win._worker and win._data_worker.isRunning()
    win.engine.store.sync_state = "failed"
    win._data_worker.data_done.emit("统计检查失败")
    assert shown == ["wake"] and win.data_messages[-1] == "统计检查失败"


def test_tray_notice_once_per_version():
    win, shown = _win()
    info = {"version": "0.3.31", "file": "DDHEX-Setup-0.3.31.exe", "sha256": "0" * 64, "url": "http://x/a.exe"}
    win._update_found(info)
    win._update_found(dict(info))  # 半小时后又查到同一个版本：只更新横条，不再弹通知
    win._update_found({**info, "version": "0.3.32"})
    assert len(shown) == 2 and "0.3.32" in shown[1]


def test_manual_check_reports_every_outcome(boxes, monkeypatch):
    win, shown = _win()
    win.check_update(manual=True)
    w, data = win._worker, win._data_worker
    assert w.strict and not win.btn_check.enabled and data.data_sync
    assert w.mode == "check" and data.mode == "data"
    assert len(FakeWorker.started) == 2
    w.uptodate.emit()
    w.finished.emit()
    assert "最新版本" in boxes[-1] and win.btn_check.enabled
    assert win._worker is None and w.deleted  # 查完就删线程对象，不留在主窗口下

    win.check_update(manual=True)
    assert win._data_worker is data and len(FakeWorker.started) == 3  # 正在同步，不能重复启动
    win._worker.failed.emit("连接超时")
    assert shown[-1] == "失败：连接超时"
    data.data_done.emit(data.data_sync())
    data.finished.emit()
    assert win.data_messages[-1] == "统计数据已是最新。"
    assert win._data_worker is None and data.deleted

    win._worker.running = False
    monkeypatch.setattr(mainwindow.QMessageBox, "question", lambda *a: mainwindow.QMessageBox.Yes)
    win.check_update(manual=True)
    win._worker.found.emit({"version": "9.9.9", "file": "DDHEX-Setup-9.9.9.exe", "sha256": "0" * 64})
    assert shown[-1] == "开始下载"  # 用户点"是"直接下载，不再弹托盘通知


@pytest.mark.parametrize("slow", ["data", "version"])
def test_manual_checks_report_independently(slow, monkeypatch, qt_application, store, tmp_path):
    from PySide6.QtCore import QEvent

    from lolhex.config import Settings
    from lolhex.engine import Engine

    waiting, release = threading.Event(), threading.Event()
    messages = []

    def check(which):
        if which == slow:
            waiting.set()
            release.wait(5)
            raise RuntimeError("模拟超时")
        return "统计检查完成" if which == "data" else None

    monkeypatch.setattr(mainwindow.update, "check", lambda *a, **kw: check("version"))
    monkeypatch.setattr(mainwindow.update, "enabled", lambda: True)
    monkeypatch.setattr(mainwindow.QMessageBox, "information", lambda parent, title, text: messages.append(text))
    monkeypatch.setattr(mainwindow.web_ui, "webengine_available", lambda: False)
    engine = Engine(Settings(), home=tmp_path, store=store)
    win = MainWindow(engine, SimpleNamespace(set_visible=lambda *a: None))
    win._sync_data_now = lambda: check("data")
    win._check_failed = messages.append
    win.check_update(manual=True)
    fast, blocked = ((win._worker, win._data_worker) if slow == "data" else (win._data_worker, win._worker))
    try:
        assert waiting.wait(3) and fast.wait(3000)
        qt_application.processEvents()
        assert blocked.isRunning()
        if slow == "data":
            assert "最新版本" in messages[0]
        else:
            assert win.statusBar().currentMessage() == "统计检查完成"
    finally:
        release.set()
        assert blocked.wait(3000)
        qt_application.processEvents()
        qt_application.sendPostedEvents(None, QEvent.DeferredDelete)
        win.deleteLater()
    assert win._worker is None and win._data_worker is None
    assert not win.findChildren(mainwindow.UpdateWorker)
    if slow == "data":
        assert "统计检查失败" in win.statusBar().currentMessage()
    else:
        assert messages == ["模拟超时"]


def test_mirror_result_offers_download_page():
    """GitHub 连不上、从镜像查到的新版本：没有安装包地址，按钮变成「去下载」。"""
    win, _ = _win()
    win._update_found({"version": "9.9.9", "file": None, "sha256": None, "url": None, "page": "p", "mirror": True})
    assert win.btn_update.text == "去下载"
    win._update_found({"version": "9.9.10", "file": "DDHEX-Setup-9.9.10.exe", "sha256": "0" * 64, "url": "u"})
    assert win.btn_update.text in ("立即更新", "去下载")  # 便携版跑测试时也是「去下载」


def test_popups_wait_until_game_ends(monkeypatch):
    # 对局中：公告不弹、新版本提示不出，攒到回到游戏外再出
    monkeypatch.setattr(mainwindow.QMessageBox, "exec", lambda self: pytest.fail("对局中不该弹窗"))
    shown = []
    win = SimpleNamespace(engine=SimpleNamespace(settings=SimpleNamespace(seen_notice="")), _deferred_cloud=None,
                          _deferred_toast=None, _update_info=None, btn_update=FakeButton(),
                          update_text=SimpleNamespace(setText=lambda t: None), update_bar=SimpleNamespace(show=lambda: None),
                          tray=SimpleNamespace(showMessage=lambda *a: shown.append(a[1])))
    win._in_game = lambda: True
    win._busy = lambda: True
    win._popup_open = False
    cfg = {"notice": {"id": "n1", "text": "公告"}}
    MainWindow._apply_cloud(win, cfg)
    assert win._deferred_cloud == cfg
    MainWindow._update_found(win, {"version": "9.9.9"})
    assert not shown and "9.9.9" in win._deferred_toast


def test_rollout_holds_back_timed_prompt_only(monkeypatch):
    # 分批推送：没轮到的电脑定时检查不提示；手动检查、低于最低版本照常提示
    from lolhex import cloud
    win, shown = _win()
    info = {"version": "9.9.9", "file": "DDHEX-Setup-9.9.9.exe", "sha256": "0" * 64, "url": "http://x/a.exe"}
    cfg = cloud._merge({"update": {"rollout_version": "9.9.9", "rollout_percent": 0}})
    monkeypatch.setattr(cloud, "get", lambda: cfg)
    win._update_found(info)
    assert shown == [] and win._update_info is None and win._held_update == info  # 先不提示；「最低版本」弹窗还能直接更新
    cfg["min_version"] = "9.9.9"
    win._update_found(dict(info))
    assert len(shown) == 1                                     # 版本太旧：照常提示


def test_no_popups_in_champ_select_or_stacked(monkeypatch):
    # 选英雄时云控弹窗也要等；已经有弹窗开着时不再叠一个
    monkeypatch.setattr(mainwindow.QMessageBox, "exec", lambda self: pytest.fail("不该弹窗"))
    monkeypatch.setattr(mainwindow.QMessageBox, "question", lambda *a: pytest.fail("不该弹窗"))
    phase = {"phase": "client", "champ_select": {"bench": []}, "data": {"data_offer": {"id": "d1", "text": "x"}}}
    win = SimpleNamespace(engine=SimpleNamespace(settings=SimpleNamespace(seen_notice=""), snapshot=lambda: phase),
                          _deferred_cloud=None, _deferred_toast=None, _shown_note=None, _asked_offers=set(),
                          _popup_open=False)
    win._in_game = lambda: MainWindow._in_game(win)
    win._busy = lambda: MainWindow._busy(win)
    win._modal_open = lambda: MainWindow._modal_open(win)
    win._apply_cloud = lambda cfg: MainWindow._apply_cloud(win, cfg)
    cfg = {"notice": {"id": "n1", "text": "公告"}}
    MainWindow._apply_cloud(win, cfg)
    assert win._deferred_cloud == cfg                   # 选英雄中：攒着
    MainWindow._notify_tick(win)
    assert win._deferred_cloud == cfg and not win._asked_offers   # 还在选英雄：公告、「要不要更新数据」都不弹
    phase["champ_select"] = None
    win._popup_open = True
    MainWindow._notify_tick(win)
    assert win._deferred_cloud == cfg and not win._asked_offers   # 已有弹窗开着：不叠
    win._popup_open = False
    monkeypatch.setattr(mainwindow.QApplication, "activeModalWidget", staticmethod(lambda: object()))
    MainWindow._notify_tick(win)
    assert win._deferred_cloud == cfg and not win._asked_offers   # 别的对话框（设置已保存、检查更新…）开着：也不叠
    monkeypatch.setattr(mainwindow.QApplication, "activeModalWidget", staticmethod(lambda: None))
    win._popup_open = True


@pytest.mark.parametrize("snap", [{"phase": "ingame"}, {"phase": "client", "champ_select": {"bench": []}}])
def test_update_waits_while_in_game_or_champ_select(boxes, monkeypatch, snap):
    """选英雄时点「立即更新」：重启那几十秒错过选英雄界面，这局就认不出英雄（1.1.4）。"""
    monkeypatch.setattr(mainwindow.patch, "install_root", lambda: "C:/DD HEX")
    win, _ = _win()
    win._update_info = {"version": "9.9.9", "url": "x"}
    win.engine.snapshot = lambda: snap
    win._busy = lambda: MainWindow._busy(win)
    MainWindow._start_update(win)
    assert boxes == ["正在选英雄或对局中，打完这局再更新。"] and not FakeWorker.started
