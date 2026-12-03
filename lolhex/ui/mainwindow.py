"""主界面与系统托盘。

- 主窗口：数据状态、当前英雄（识别结果/候选/搜索手动选）、英雄评级与出装加点、当前三选一推荐、设置。
- 关闭主窗口只是隐藏到托盘；退出要在托盘菜单里点「退出」。
- 托盘：双击打开主界面；右键菜单。
"""

from __future__ import annotations

import logging
import os
import random
import threading
import webbrowser
from html import escape
from importlib import resources

from PySide6.QtCore import QEvent, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QInputDialog, QKeySequenceEdit, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QProgressBar, QScrollArea,
                               QPushButton, QSizePolicy, QSpinBox, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, DATA_HOMEPAGE, __version__, cloud, cloudsettings, i18n, logupload, patch, rank, recommend, update
from ..config import is_portable, program_dir
from ..vision import window as win
from ..data.public import BANDS, norm_band
from . import autostart
from .badgepos import POSITIONS as BADGE_POSITIONS, BadgePosPreview
from . import desktop_style, dashboard
from .dashboard_motion import ControlRing, Reveal
from .bandpicker import BandPicker
from .data_status import data_status_html, statistics_overview, statistics_settings_text
from .herosearch import hero_completer

# 云控强制设置时提示用的名字
SETTING_NAMES = {"idle_ocr_guard": "空闲时减少识别开销", "overlay_on_demand": "对局中按需显示浮窗按钮", "show_winrate": "显示胜率数字", "overlay": "显示游戏内浮窗", "overlay_corner": "浮窗位置",
                 "badge_position": "三选一标签", "speed": "识别频率",
                 "check_data_updates": "自动获取最新海克斯数据", "game_lang": "游戏语言", "data_band": "参考分数段"}
PHASE_CN = {None: "未检测到英雄联盟", "client": "客户端（选英雄界面会自动识别英雄）", "ingame": "对局中"}
VISION_CN = {"idle": "待机", "paused": "游戏不在前台，暂停", "scanning": "扫描中"}


def app_icon() -> QIcon:
    data = resources.files("lolhex.ui").joinpath("icon.png").read_bytes()
    pm = QPixmap()
    pm.loadFromData(data)
    return QIcon(pm)


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def _progress_bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setTextVisible(True)
    bar.setMaximumHeight(18)
    bar.hide()
    return bar


def show_progress(bar: QProgressBar, label: str, done: int | None = None, total: int | None = None) -> None:
    """进度条上写"<在做什么> 已下载 / 总共 MB"；不知道总量时只写文字。"""
    if total:
        bar.setRange(0, 1000)
        bar.setValue(int(1000 * min(done or 0, total) / total))
        bar.setFormat(f"{label} {(done or 0) / 1e6:.1f} / {total / 1e6:.1f} MB")
    else:
        bar.setRange(0, 1)
        bar.setValue(0)
        bar.setFormat(label)
    bar.show()


def _card() -> QFrame:
    f = QFrame()
    f.setObjectName("card")
    return f


def hard_exit_later(seconds: float = 5.0, reason: str = "退出超时，强制结束以便更新") -> None:
    """更新要替换文件：正常退出卡住（后台线程、网络请求没结束）时，几秒后强制结束本进程。
    1.0.9 之前出现过：旧助手没退出，文件被占用，更新被还原。"""
    import threading

    def go():
        logging.getLogger(__name__).warning(reason)
        logging.shutdown()
        os._exit(0)
    t = threading.Timer(seconds, go)
    t.daemon = True
    t.start()


QUIT_TIMEOUT_S = 3.0


def quit_app(engine) -> None:
    """托盘「退出」和浮窗「退出」：停后台线程、结束事件循环；几秒内没退干净就强制结束进程。
    1.0.91 出现过：点了退出，后台线程都停了，界面事件循环却没结束，进程一直留着、文件删不掉。"""
    logging.getLogger(__name__).info("退出")
    app = QApplication.instance()
    if app is not None:
        app.setProperty("quitting", True)  # 主窗口的关闭不再改成缩到托盘
    engine.stop()
    hard_exit_later(QUIT_TIMEOUT_S, "退出超时，强制结束")
    QApplication.exit(0)


class RankWorker(QThread):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, riot_id: str, parent=None):
        super().__init__(parent)
        self.riot_id = riot_id

    def run(self):
        try:
            self.done.emit(rank.lookup(self.riot_id))
        except rank.RankError as e:
            self.failed.emit(str(e))
        except Exception as e:
            logging.getLogger(__name__).warning("查分出错：%s", e)
            self.failed.emit("查询出错，请稍后再试")


class UpdateWorker(QThread):
    """后台线程：mode=check 仅检查软件版本；
    mode=download 先试增量更新（只下变了的文件，官网优先），不行再从 GitHub 下完整安装包；
    增量失败、安装包下不了或太慢、便携版要整包，都发 manual（原因, 网盘链接）让用户去网盘下载。
    strict=True（手动检查）时连不上会发 failed，没有新版本发 uptodate。"""
    found = Signal(dict)
    uptodate = Signal()
    progress = Signal(int, int)
    ready = Signal(str)
    patched = Signal(list, list)
    phase = Signal(str)  # 当前在做什么（检查更新文件 / 比对本机文件 / 下载更新 / 下载安装包）
    failed = Signal(str)
    manual = Signal(str, dict)
    cloud = Signal(dict)

    def __init__(self, mode: str, info: dict | None = None, parent=None, strict: bool = False):
        super().__init__(parent)
        self.mode, self.info, self.strict = mode, info, strict

    def run(self):
        try:
            if self.mode == "check":
                self.cloud.emit(cloud.refresh())
                info = update.check(__version__, strict=self.strict)
                if info:
                    self.found.emit(info)
                else:
                    self.uptodate.emit()
            else:
                log = logging.getLogger(__name__)
                try:
                    changed, stale = patch.prepare(self.info["version"], self.progress.emit, phase=self.phase.emit)
                    self.patched.emit(changed, stale)
                    return
                except patch.NotWritable as e:
                    log.info("软件所在的文件夹不能写入：%s", e)
                    self.manual.emit("软件所在的文件夹不能写入（比如装在 Program Files），这次需要手动下载安装。",
                                     update.pan_links())
                    return
                except patch.NeedFullInstall as e:
                    log.info("要整包更新：%s", e)
                    reason = str(e) if isinstance(e, patch.IncompleteRollback) else "这次更新需要重新下载安装包。"
                except Exception as e:
                    log.warning("增量更新失败：%s", e)
                    self.manual.emit("更新文件下载失败。", update.pan_links())
                    return
                if not self.info.get("url") or is_portable():
                    self.manual.emit(reason, update.pan_links())
                    return
                self.phase.emit("从 GitHub 下载安装包…")
                try:
                    self.ready.emit(str(update.download(self.info, self.progress.emit)))
                except update.SlowDownload as e:
                    log.info("GitHub %s", e)
                    self.manual.emit("从 GitHub 下载太慢。", update.pan_links())
                except Exception as e:
                    log.warning("从 GitHub 下载安装包失败：%s", e)
                    self.manual.emit("从 GitHub 下载安装包失败。", update.pan_links())
        except Exception as e:  # 更新失败不能影响助手本身
            self.failed.emit(str(e))


BAND_CHOICES = [("", "全体")] + [(c, BANDS[c]) for c in BANDS]


def about_html() -> str:
    links = ["<a style='color:#dedede' href='https://github.com/czgreat/aramhex'>原项目</a>",
             f"<a style='color:#dedede' href='{DATA_HOMEPAGE}'>统计来源</a>（非商业使用）"]
    for entry in cloud.community():
        label = escape(entry["name"] + (" " + entry["text"] if entry.get("text") else ""))
        links.append(f"<a href='{escape(entry['url'])}'>{label}</a>" if entry.get("url") else label)
    return f"<b>DD HEX {__version__}</b> · " + " · ".join(links)



class MainWindow(QMainWindow):
    def __init__(self, engine, overlay):
        super().__init__()
        self.engine = engine
        self.overlay = overlay
        self._names: dict[str, str] = {}
        self._cand_ids: list = []
        self._panel_hero = None
        self._hint_shown = False
        self.setWindowTitle(f"{APP_NAME} v{__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1080, 780)
        self.setPalette(desktop_style.palette())
        self.setStyleSheet(desktop_style.STYLE + dashboard.stylesheet())
        self.setMinimumSize(360, 260)

        root = QWidget()
        root.setObjectName("desktop")
        lay = QVBoxLayout(root)
        lay.setContentsMargins(18, 12, 18, 10)
        lay.setSpacing(10)

        self.tabs = QTabWidget()
        toolbar = desktop_style.GlassToolbar()
        head = QHBoxLayout(toolbar)
        head.setContentsMargins(14, 6, 12, 6)
        head.setSpacing(6)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(30, 30))
        head.addWidget(logo)
        brand = QLabel("DD HEX")
        brand.setObjectName("toolbarBrand")
        head.addWidget(brand)
        head.addSpacing(12)
        self.navigation = QButtonGroup(self)
        for page, title in enumerate(("英雄资料", "海克斯选择", "设置")):
            button = QPushButton(title)
            button.setObjectName("toolbarNav")
            button.setCheckable(True)
            self.navigation.addButton(button, page)
            head.addWidget(button)
        self.navigation.idClicked.connect(self.tabs.setCurrentIndex)
        self.navigation.button(0).setChecked(True)
        self.tabs.currentChanged.connect(lambda i: self.navigation.button(i).setChecked(True))
        head.addStretch(1)

        self.search = QLineEdit()
        self.search.setObjectName("toolbarSearch")
        self.search.setPlaceholderText("搜索英雄")
        self.search.setToolTip("搜索英雄名字、拼音或外号（Ctrl+F）")
        self.search.setAccessibleName("搜索英雄")
        self.search.setMinimumWidth(85)
        self.search.setMaximumWidth(218)
        self.search.setClearButtonEnabled(True)
        self.search_action = self.search.addAction(dashboard.search_icon(), QLineEdit.LeadingPosition)
        self.search_action.setText("搜索英雄")
        self.search_action.triggered.connect(lambda: self.search.setFocus(Qt.ShortcutFocusReason))
        # Accepting the highlighted completion with Enter emits both signals.
        # Submit the final edit text once, after Qt has inserted the completion.
        self._submit_search = QTimer(self.search)
        self._submit_search.setSingleShot(True)
        self._submit_search.timeout.connect(self._search_pick)
        self.search.returnPressed.connect(self._submit_search.start)
        head.addWidget(self.search, 2)
        focus_search = QAction(self)
        focus_search.setShortcut(QKeySequence.StandardKey.Find)
        focus_search.triggered.connect(lambda: self.search.setFocus(Qt.ShortcutFocusReason))
        self.addAction(focus_search)

        self.btn_comm = QPushButton()
        self.btn_comm.clicked.connect(self._open_primary)
        head.addWidget(self.btn_comm)
        self._show_primary()
        more = QPushButton("⋯")
        more.setAccessibleName("更多操作")
        more.setToolTip("更多操作")
        more.setFixedWidth(34)
        menu = QMenu(more)
        menu.addAction("清除已选英雄", lambda: self.engine.set_hero(None))
        menu.addAction("使用帮助", self._open_help)
        more.clicked.connect(lambda: menu.exec(more.mapToGlobal(more.rect().bottomLeft())))
        head.addWidget(more)
        lay.addWidget(toolbar)

        # 有新版本时才显示
        self.update_bar = _card()
        self.update_bar.setStyleSheet("QFrame#card{border:1px solid #858585;border-radius:6px;background:#242424}")
        ubv = QVBoxLayout(self.update_bar)
        ub = QHBoxLayout()
        ubv.addLayout(ub)
        self.update_text = QLabel()
        self.update_text.setWordWrap(True)
        self.btn_update = QPushButton("立即更新")
        self.btn_update.clicked.connect(self._start_update)
        ub.addWidget(self.update_text, 1)
        ub.addWidget(self.btn_update)
        self.update_progress = _progress_bar()  # 更新时显示：在做什么、下了多少
        ubv.addWidget(self.update_progress)
        self.update_bar.hide()
        lay.addWidget(self.update_bar)
        self._update_info = None
        self._worker = None
        # 助手常驻托盘，可能好几天不重启：平时也定时查更新
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self.check_update)
        self._update_timer.start(self._check_interval_ms())
        # 提示和弹窗都不在对局中出现（会抢游戏的焦点）：对局中先攒着，回到游戏外再出
        self._deferred_cloud: dict | None = None
        self._popup_open = False  # 有提醒类弹窗开着（不叠第二个）
        self._deferred_toast: str | None = None
        self._shown_note = None
        self._asked_offers: set = set()
        self._notify_timer = QTimer(self)
        self._notify_timer.timeout.connect(self._notify_tick)
        self._notify_timer.start(3000)

        self.status = QLabel()
        self.status.setWordWrap(True)  # 内容自带 <br> 换行；自动换行会让高度算不准被压扁
        self.status.setTextFormat(Qt.RichText)
        sc = QFrame()
        scl = QVBoxLayout(sc)
        scl.setContentsMargins(3, 0, 3, 0)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status, 1)
        self.btn_refresh_data = QPushButton("刷新数据")
        self.btn_refresh_data.setObjectName("homeRefresh")
        self.btn_refresh_data.setToolTip("只检查统计数据，不检查或安装软件")
        self.btn_refresh_data.clicked.connect(self._request_data_refresh)
        status_row.addWidget(self.btn_refresh_data)
        scl.addLayout(status_row)
        self.statistics_status = QLabel()
        self.statistics_status.setWordWrap(True)
        self.statistics_status.setTextFormat(Qt.PlainText)
        scl.addWidget(self.statistics_status)
        self.data_progress = _progress_bar()  # 下载统计数据时显示
        scl.addWidget(self.data_progress)

        # 英雄
        hc = QFrame()
        hc.setObjectName("heroBand")
        hl = QVBoxLayout(hc)
        hl.setContentsMargins(6, 6, 15, 6)
        summary = QHBoxLayout()
        summary.setSpacing(12)
        self.hero_portrait = QLabel()
        self.hero_portrait.setFixedSize(108, 74)
        self.hero_portrait.setAlignment(Qt.AlignCenter)
        self.hero_portrait.setScaledContents(False)
        self._portrait_key = None
        summary.addWidget(self.hero_portrait)
        self.hero_label = QLabel()
        self.hero_label.setObjectName("heroText")
        self.hero_label.setWordWrap(True)
        self.hero_label.setTextFormat(Qt.RichText)
        summary.addWidget(self.hero_label, 1)

        hl.addLayout(summary)
        self.cs_label = QLabel()  # 选人界面：待选栏按胜率排序的汇总
        self.cs_label.setTextFormat(Qt.RichText)
        self.cs_label.setStyleSheet("color:#d6d6d6")
        self.cs_label.setWordWrap(True)
        self.cs_label.hide()
        hl.addWidget(self.cs_label)
        self.cands = QHBoxLayout()
        hl.addLayout(self.cands)
        self.hero_rate = QLabel()
        self.hero_rate.setObjectName("heroMetric")
        self.hero_rate.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.hero_rate.hide()
        summary.addWidget(self.hero_rate)
        summary.addWidget(QLabel("参考分段"))
        self.band_box = BandPicker()
        self.band_box.setAccessibleName("参考分段")
        self.band_box.setToolTip("选择统计使用的参考分段。本期缺少分段数据时，使用全部样本。")
        for code, label in BAND_CHOICES:
            self.band_box.addItem(label, code)
        self.band_box.setCurrentIndex(max(0, self.band_box.findData(engine.settings.data_band or "")))
        self.band_box.currentIndexChanged.connect(lambda i: self.engine.set_band(self.band_box.itemData(i) or None))
        summary.addWidget(self.band_box)
        self.my_rank_label = QLabel()
        hl.addWidget(self.my_rank_label)
        self.my_rank_label.hide()
        lay.addWidget(hc)
        self.tab_hero = QLabel()
        self.tab_hero.setTextFormat(Qt.RichText)
        self.tab_hero.setWordWrap(True)
        self.tab_hero.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.tab_hero.setTextInteractionFlags(Qt.TextSelectableByMouse)
        w1 = QWidget()
        w1.setObjectName("page")
        hero_body = QVBoxLayout(w1)
        hero_body.setContentsMargins(18, 14, 18, 14)
        self.hero_choices = QWidget()
        self.choice_grid = QGridLayout(self.hero_choices)
        self.choice_grid.setContentsMargins(0, 0, 0, 0)
        self._choices_revision = None
        self._choice_buttons = []
        self._choice_columns = 0
        self.dashboard = dashboard.Dashboard(self.hero_choices)
        hero_body.addWidget(self.dashboard)
        hero_body.addWidget(self.tab_hero, 1)
        # 出装、加点很长：放进滚动区，不然标签页按最高的一页定高度，选了英雄后设置页的「检查更新」被挤出窗口
        w1_scroll = QScrollArea()
        w1_scroll.setWidget(w1)
        w1_scroll.setWidgetResizable(True)
        w1_scroll.setFrameShape(QFrame.NoFrame)
        w1_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.tabs.addTab(w1_scroll, "出装与加点")

        w2 = QWidget()
        w2.setObjectName("page")
        l2 = QVBoxLayout(w2)
        l2.setContentsMargins(16, 15, 16, 15)
        l2.setSpacing(12)
        self.offer_advice = QLabel("未在选海克斯")
        self.offer_advice.setWordWrap(True)
        l2.addWidget(self.offer_advice)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.offer_cards, self.offer_frames, self.offer_corrections = [], [], []
        for i in range(4):  # 第 4 格只在四选一时显示
            lab = QLabel()
            lab.setTextFormat(Qt.RichText)
            lab.setWordWrap(True)
            lab.setAlignment(Qt.AlignTop)
            lab.setMinimumWidth(0)
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            fr = _card()
            card_layout = QVBoxLayout(fr)
            card_layout.setContentsMargins(13, 12, 13, 12)
            card_layout.addWidget(lab)
            fix = QPushButton("搜索纠错")
            fix.setAccessibleName(f"手动纠正第 {i + 1} 张卡")
            fix.clicked.connect(lambda _checked=False, index=i: self._correct_offer_card(index))
            card_layout.addWidget(fix)
            self.offer_corrections.append(fix)
            grid.addWidget(fr, 0, i)
            fr.setVisible(i < 3)
            self.offer_cards.append(lab)
            self.offer_frames.append(fr)
        l2.addLayout(grid)
        btns = QHBoxLayout()
        b1 = QPushButton("重新识别")
        b1.setObjectName("primary")
        b1.clicked.connect(self._rescan_offer)
        b2 = QPushButton("重新校准卡片位置")
        b2.clicked.connect(self._recalibrate)
        btns.addWidget(b1)
        btns.addWidget(b2)
        btns.addStretch(1)
        l2.addLayout(btns)
        l2.addStretch(1)
        self.tabs.addTab(w2, "海克斯选择")

        self.tabs.addTab(self._settings_tab(), "设置")
        # 设置页底部已有数据状态，小窗口时让表单保留可操作的高度。
        self.tabs.currentChanged.connect(lambda page: sc.setVisible(page != 2))
        self.tabs.tabBar().hide()
        self.tabs.currentChanged.connect(lambda page: self.hero_portrait.setVisible(page != 2))
        self.tabs.currentChanged.connect(lambda page: self.hero_label.setVisible(page != 2))
        self.tabs.currentChanged.connect(lambda page: self.hero_rate.setVisible(page != 2 and bool(self.hero_rate.text())))
        settings_title = QLabel("设置")
        settings_title.setObjectName("sectionName")
        summary.insertWidget(2, settings_title, 1)
        settings_title.hide()
        self.tabs.currentChanged.connect(lambda page: settings_title.setVisible(page == 2))
        lay.addWidget(self.tabs, 1)
        lay.addWidget(sc)
        # 小屏或高缩放时保留完整内容，允许滚动，不让底部操作落到屏幕外。
        root.setMinimumWidth(640)
        viewport = QScrollArea()
        viewport.setWidgetResizable(True)
        viewport.setFrameShape(QScrollArea.NoFrame)
        viewport.setWidget(root)
        self.setCentralWidget(viewport)

        self._more_menu = menu
        self.motion_action = menu.addAction("减少动态效果（本次运行）")
        self.motion_action.setCheckable(True)
        self.motion_action.setChecked(self.dashboard.reduced)
        self.band_box.set_reduced_motion(self.dashboard.reduced)
        self.motion_action.toggled.connect(self._set_reduced_motion)
        self._view_fades = [Reveal(w) for w in (self.dashboard.title, self.offer_advice, settings_title, self.hero_label)]
        self._control_rings = [ControlRing(w, self.dashboard) for w in
                               (self.search, self.band_box, self.btn_refresh_data, more, *self.navigation.buttons())]
        self._more_button = more
        self._page_body = hero_body
        self._hero_band, self._footer, self._toolbar = hc, sc, toolbar
        self._home_active = None
        self._home_focus_order = []
        self._empty_home = True
        # Keep one instance of each shared control, with its original signals,
        # completer, focus behavior and current value in either layout.
        shared = [(head, self.navigation.button(0), self.dashboard.navigation, 0),
                  (head, self.navigation.button(2), self.dashboard.navigation, 1),
                  (head, self.navigation.button(1), self.dashboard.tools, 1)]
        for button in self.navigation.buttons():
            button.installEventFilter(self)
        shared.extend([
            (head, self.search, self.dashboard.tools, 0),
            (head, more, self.dashboard.brand_row, self.dashboard.brand_row.count()),
            (head, self.btn_comm, self.dashboard.brand_row, self.dashboard.brand_row.count()),
            (summary, self.band_box, self.dashboard.filter_row, 1),
            (status_row, self.btn_refresh_data, self.dashboard.action_row, 2),
            (scl, self.data_progress, self.dashboard.progress_box, 1),
        ])
        self._shared_controls = [(old, old.indexOf(w), old.stretch(old.indexOf(w)), w, dest, index)
                                 for old, w, dest, index in shared]
        self.tabs.currentChanged.connect(self._sync_home_layout)
        self._sync_home_layout()
        self.tabs.currentChanged.connect(self._reveal_page)
        self.band_box.currentIndexChanged.connect(self._band_display_changed)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def _set_reduced_motion(self, reduced):
        self.dashboard.reduced = reduced
        self.band_box.set_reduced_motion(reduced)
        for fade in (*self._view_fades, self.dashboard.status_fade, self.dashboard.band_fade):
            fade.finish()
        for ring in self._control_rings:
            ring.sync()

    def _reveal_page(self, *_):
        index = self.tabs.currentIndex()
        active = 3 if index == 0 and not self._home_active else index
        for i, fade in enumerate(self._view_fades):
            if i == active:
                fade.reveal(self.dashboard.reduced)
            else:
                fade.finish()

    def _band_display_changed(self):
        if self._home_active:
            self.refresh()

    def _sync_home_layout(self, *_):
        home = self.tabs.currentIndex() == 0 and self._empty_home
        if home == self._home_active:
            return
        focus = self.focusWidget()
        self._home_active = home
        root = self.centralWidget().widget()
        page = self.tabs.widget(0).widget()
        scroll = self.tabs.widget(0)
        for w, name in ((root, "homeDesktop" if home else "desktop"),
                        (page, "homePage" if home else "page"),
                        (scroll, "homeScroll" if home else ""),
                        (self.tabs, "homeTabs" if home else ""),
                        (self._more_menu, "homeMore" if home else ""),
                        (scroll.verticalScrollBar(), "homeScrollBar" if home else ""),
                        (self.centralWidget().verticalScrollBar(), "homeScrollBar" if home else "")):
            w.setObjectName(name)
            w.style().unpolish(w)
            w.style().polish(w)
        root.setMinimumWidth(0 if home else 640)
        self.tabs.setSizePolicy(QSizePolicy.Ignored if home else QSizePolicy.Expanding, QSizePolicy.Expanding)
        margins = (0, 0, 0, 0) if home else (18, 14, 18, 14)
        self._page_body.setContentsMargins(*margins)
        self._toolbar.setVisible(not home)
        self._hero_band.setVisible(not home)
        self._footer.setVisible(not home and self.tabs.currentIndex() != 2)
        self.dashboard.setVisible(home)
        self.tab_hero.setVisible(not home)
        # Insert in the previous relative order, including the toolbar's stretches.
        for old, pos, stretch, widget, dest, index in sorted(self._shared_controls, key=lambda row: row[1]):
            if home:
                dest.insertWidget(min(index, dest.count()), widget)
            else:
                old.insertWidget(pos, widget, stretch)
            widget.show()
        self._show_primary()
        offer = self.navigation.button(1)
        offer.setObjectName("homeOffer" if home else "toolbarNav")
        offer.style().unpolish(offer)
        offer.style().polish(offer)
        self.band_box.setObjectName("homeBand" if home else "")
        self.band_box.style().unpolish(self.band_box)
        self.band_box.style().polish(self.band_box)
        popup = self.band_box.view().window()
        popup.setObjectName("homeGroupPopup" if home else "")
        popup.setStyleSheet(dashboard.POPUP_STYLE if home else "")
        if self.search.completer():
            self.search.completer().popup().setStyleSheet(dashboard.POPUP_STYLE if home else desktop_style.STYLE)
        self.search_action.setVisible(home)
        self.search.setMaximumWidth(16777215 if home else 218)
        self.dashboard.tools.setStretch(0, 1)
        self.data_progress.setVisible(bool(getattr(self.engine.store, "sync_progress", None)))
        if home:
            self._fit_home(self.width())
            self.dashboard.place_choices()
            self._home_tab_order()
        else:
            self.search.setPlaceholderText("搜索英雄")
            self._page_body.insertWidget(0, self.hero_choices)
        self.hero_choices.setVisible(self._empty_home)
        self.centralWidget().verticalScrollBar().setValue(0)
        scroll.verticalScrollBar().setValue(0)
        if not home:
            root.layout().setContentsMargins(18, 12, 18, 10)
        if focus and focus.isVisibleTo(self) and focus.isEnabled():
            focus.setFocus(Qt.OtherFocusReason)

    def _fit_home(self, width):
        # Leave room for the Windows scrollbar and wider CJK font metrics.
        gutter = 3 if width < 380 else 8 if width < 400 else 18
        self.centralWidget().widget().layout().setContentsMargins(gutter, 12, gutter, 10)
        self.search.setPlaceholderText("名字或拼音" if width < 400 else "英雄名、拼音或外号")
        self.dashboard.fit(width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_home_active", False):
            focus = self.focusWidget()
            self._fit_home(event.size().width())
            self._arrange_hero_choices(self.dashboard.choice_columns(event.size().width()))
            if focus and self.hero_choices.isAncestorOf(focus) and focus.isVisibleTo(self):
                focus.setFocus(Qt.OtherFocusReason)

    # ---------- 设置 ----------

    def _clear_saved_screenshots(self):
        from .autoshot import clear_saved_screenshots

        answer = QMessageBox.question(
            self, "清理截图", "删除 DD HEX 已保存的选卡截图和调试截图？此操作无法撤销。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        deleted, failed = clear_saved_screenshots(self.engine.home)
        if failed:
            message = f"已删除 {deleted} 张截图。部分文件或文件夹无法清理。"
        elif deleted:
            message = f"已删除 {deleted} 张截图。"
        else:
            message = "没有需要清理的截图。"
        QMessageBox.information(self, "清理截图", message)

    def _open_help(self):
        path = program_dir() / "docs" / "WINDOWS.md"
        if path.is_file():
            webbrowser.open(path.as_uri())
        else:
            QMessageBox.information(self, "使用帮助", "请查看随程序提供的 README.md 和 docs/WINDOWS.md。")

    def _settings_tab(self) -> QWidget:
        """设置页：一屏放下，不用滚动；改了马上生效，没有「保存」按钮。"""
        s = self.engine.settings
        w = QWidget()
        w.setObjectName("settingsForm")
        outer = QVBoxLayout(w)
        outer.setSpacing(10)
        outer.setContentsMargins(12, 12, 12, 6)
        columns = QHBoxLayout()
        columns.setSpacing(12)
        outer.addLayout(columns)
        def settings_group(title):
            frame = _card()
            frame.setObjectName("settingGroup")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(12, 10, 12, 10)
            heading = QLabel(title)
            heading.setObjectName("sectionName")
            layout.addWidget(heading)
            grid = QGridLayout()
            grid.setVerticalSpacing(7)
            grid.setColumnStretch(1, 1)
            layout.addLayout(grid)
            layout.addStretch(1)
            columns.addWidget(frame, 1)
            return grid

        g = settings_group("识别与浮窗")
        prefs = settings_group("推荐与存储")

        def label(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            return lab

        # 外服：游戏客户端的语言
        self.set_lang = QComboBox()
        for code, name in i18n.LANGS:
            self.set_lang.addItem(name, code)
        self.set_lang.setCurrentIndex(max(0, self.set_lang.findData(i18n.normalize_lang(s.game_lang))))
        self.set_lang.setToolTip("国服选简体中文；外服按游戏客户端的语言选")
        self.set_corner = QComboBox()
        self.set_corner.addItems(["右上角", "左上角"])
        self.set_corner.setCurrentIndex(0 if s.overlay_corner == "top-right" else 1)
        self.set_corner.setToolTip("对局中收起详情后按钮隐藏，鼠标移到原位置附近再出现，点击可展开。\n"
                                   "选英雄、三选一推荐标签和未识别英雄的提示照常显示。")
        self.set_hotkey = QKeySequenceEdit(QKeySequence(s.overlay_hotkey))
        self.set_hotkey.setMaximumSequenceLength(1)
        self.set_hotkey.setClearButtonEnabled(True)
        self.set_hotkey.setToolTip("点击后按下组合键，包含 Ctrl 或 Alt，可再加 Shift；支持字母、数字、F1～F11。\n"
                                   "默认不绑定：点击浮窗或把鼠标移到按钮位置也能看详情；海克斯推荐自动出现，选完自动收起。\n"
                                   "只在游戏或选英雄在前台时启用。建议避开 F 键和游戏、聊天、录屏软件已用的键位。")
        hotkey_row = QHBoxLayout()
        hotkey_row.addWidget(self.set_hotkey, 1)
        clear_hotkey = QPushButton("清空")
        clear_hotkey.setToolTip("不绑定快捷键（默认）；仍可点击浮窗查看详情。")
        clear_hotkey.clicked.connect(self.set_hotkey.clear)
        hotkey_row.addWidget(clear_hotkey)
        hotkey_service = getattr(self.overlay, "hotkey", None)
        self.hotkey_status = QLabel(hotkey_service.status if hotkey_service else "游戏或选英雄在前台时启用。")
        self.hotkey_status.setWordWrap(True)
        self.hotkey_status.setStyleSheet("color:#b3b3b3")
        if hotkey_service:
            hotkey_service.status_changed.connect(self.hotkey_status.setText)
        # 三选一标签放卡片上方还是下方，右边的示意图跟着选项变
        self.set_badge = QComboBox()
        for code, name in BADGE_POSITIONS:
            self.set_badge.addItem(name, code)
        self.set_badge.setCurrentIndex(max(0, self.set_badge.findData(s.badge_position)))
        self.badge_preview = BadgePosPreview(s.badge_position)
        self.set_badge.currentIndexChanged.connect(
            lambda i: self.badge_preview.set_position(self.set_badge.itemData(i)))
        self.set_auto = desktop_style.CheckBox("开机自动启动")
        self.set_auto.setChecked(autostart.is_enabled())
        self.set_data = desktop_style.CheckBox("从公开 GitHub 更新统计（仅限非商业使用）")
        self.set_data.setChecked(s.check_data_updates)
        self.set_data.setToolTip("默认离线使用内置快照。勾选后访问 czgreat/aramhex-data，按 SHA-256 校验；不会连接原作者网站或发送匿名编号。")
        self.set_usage = desktop_style.CheckBox("帮助改善软件（匿名）")
        self.set_usage.setChecked(False)
        self.set_usage.setEnabled(False)
        self.set_usage.hide()
        self.set_winrate = desktop_style.CheckBox("显示胜率数字")
        self.set_winrate.setChecked(s.show_winrate)
        self.set_smoothing = QSpinBox()
        self.set_smoothing.setRange(0, 10000)
        self.set_smoothing.setSingleStep(100)
        self.set_smoothing.setValue(s.smoothing_games)
        self.set_smoothing.setSuffix(" 局")
        self.set_smoothing.setToolTip("小样本平滑强度，默认 300。越高越保守；0 表示不平滑。原始胜率和局数不变。")
        self.set_reliable = QSpinBox()
        self.set_reliable.setRange(100, 100000)
        self.set_reliable.setSingleStep(100)
        self.set_reliable.setValue(s.reliable_games)
        self.set_reliable.setSuffix(" 局")
        self.set_reliable.setToolTip("首选候选门槛，默认 1000。保留同屏样本相差十倍的保护；全部不足门槛时仍比较，并明确仅供参考。")

        g.addWidget(label("游戏语言"), 0, 0)
        g.addWidget(self.set_lang, 1, 0, 1, 2)
        g.addWidget(label("浮窗位置"), 2, 0)
        g.addWidget(self.set_corner, 2, 1)
        g.addWidget(label("详情快捷键"), 3, 0, 1, 2)
        g.addLayout(hotkey_row, 4, 0, 1, 2)
        g.addWidget(self.hotkey_status, 5, 0, 1, 2)
        g.addWidget(label("三选一标签"), 6, 0, 1, 2)
        g.addWidget(self.set_badge, 7, 0, 1, 2)
        g.addWidget(self.badge_preview, 8, 0, 1, 2, Qt.AlignHCenter)
        prefs.addWidget(self.set_winrate, 0, 0, 1, 2)
        prefs.addWidget(self.set_auto, 3, 0, 1, 2)
        self.set_data.setText("从 GitHub 更新统计")
        prefs.addWidget(self.set_data, 4, 0, 1, 2)
        # 改了就生效、马上写进设置文件
        for combo in (self.set_lang, self.set_corner, self.set_badge):
            combo.currentIndexChanged.connect(self._settings_edited)
        for box in (self.set_data, self.set_winrate):
            box.toggled.connect(self._settings_edited)
        for spin in (self.set_smoothing, self.set_reliable):
            spin.valueChanged.connect(self._settings_edited)
        self.set_auto.toggled.connect(self._autostart_edited)
        self.set_hotkey.keySequenceChanged.connect(self._hotkey_edited)

        # 我的水平：和上面的设置项排成一样的一行
        self.rank_input = QLineEdit(s.riot_id, w)
        self.rank_input.setEnabled(False)
        self.rank_input.hide()
        self.rank_input.setPlaceholderText("名字#编号")
        self.rank_input.returnPressed.connect(self._query_rank)
        self.btn_rank = QPushButton("查询", w)
        self.btn_rank.setEnabled(False)
        self.btn_rank.hide()
        self.btn_rank.setMinimumWidth(90)
        self.btn_rank.clicked.connect(self._query_rank)
        prefs.addWidget(label("平滑强度"), 1, 0)
        prefs.addWidget(self.set_smoothing, 1, 1)
        prefs.addWidget(label("首选样本门槛"), 2, 0)
        prefs.addWidget(self.set_reliable, 2, 1)
        self.clear_shots = QPushButton("清理截图")
        self.clear_shots.clicked.connect(self._clear_saved_screenshots)
        prefs.addWidget(label("本地截图"), 5, 0)
        prefs.addWidget(self.clear_shots, 5, 1, Qt.AlignLeft)
        self.rank_result = QLabel(w)
        self.rank_result.hide()
        self.rank_result.setWordWrap(True)
        self._show_rank(s.my_rank)
        self._rank_worker = None
        outer.addStretch(1)
        # 版本和检查更新固定在页底，设置项较多时只滚动上面的表单。
        card = _card()
        about_row = QHBoxLayout(card)
        about_row.setContentsMargins(18, 12, 18, 12)
        cv = QVBoxLayout()
        cv.setSpacing(8)
        about_row.addLayout(cv, 1)
        about = QLabel(about_html())
        about.setTextFormat(Qt.RichText)
        about.setWordWrap(True)
        about.setOpenExternalLinks(True)
        self.about_label = about
        cv.addWidget(about)
        self.about_data = QLabel()
        self.about_data.setStyleSheet("color:#b3b3b3")
        self.about_data.setWordWrap(True)
        cv.addWidget(self.about_data)
        self.btn_check = QPushButton("检查软件更新")
        self.btn_check.setObjectName("primary")
        self.btn_check.setMinimumWidth(120)
        self.btn_check.setMinimumHeight(34)
        self.btn_check.clicked.connect(lambda: self.check_update(manual=True))
        about_row.addWidget(self.btn_check, 0, Qt.AlignVCenter)
        # 设置项越来越多：放进可滚动区域，窗口矮的时候不会被压扁
        scroll = QScrollArea()
        scroll.setWidget(w)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # 表单的建议高度不能撑大整页，否则外层滚动区仍会把页底按钮推到屏幕外。
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(scroll, 1)
        tab_layout.addWidget(card)
        return tab

    # ---------- 查我的水平 ----------

    def _show_rank(self, res: dict):
        text = rank.describe(res)
        self.rank_result.setText(text or "<span style='color:#b3b3b3'>填自己的「名字#编号」，查区内排名，自动选对应分段</span>")
        r = (res or {}).get("results") or []
        if hasattr(self, "my_rank_label"):
            self.my_rank_label.setVisible(bool(r))
            self.my_rank_label.setText(f"你：{r[0]['band_name']}（前 {r[0]['top'] * 100:.1f}%）" if r else "")

    def _retire_when_done(self, attr: str, worker) -> None:
        """查询/更新线程跑完就删掉：父对象是主窗口，不删的话每查一次留一个 QThread（助手常驻托盘好几天）。"""
        def done():
            if getattr(self, attr) is worker:
                setattr(self, attr, None)
            worker.deleteLater()
        worker.finished.connect(done)

    def _query_rank(self, silent: bool = False):
        if self._rank_worker and self._rank_worker.isRunning():
            return
        rid = self.rank_input.text().strip()
        if not silent:
            self.btn_rank.setEnabled(False)
            self.btn_rank.setText("查询中…")
        self._rank_worker = RankWorker(rid, self)
        self._rank_worker.done.connect(lambda res: self._rank_done(rid, res, silent))
        self._rank_worker.failed.connect(lambda msg: self._rank_failed(msg, silent))
        self._rank_worker.finished.connect(lambda: (self.btn_rank.setEnabled(True), self.btn_rank.setText("查询")))
        self._retire_when_done("_rank_worker", self._rank_worker)
        self._rank_worker.start()

    def _rank_done(self, rid: str, res: dict, silent: bool):
        import time
        s = self.engine.settings
        old = (s.my_rank or {}).get("results") or []
        old_band = norm_band(old[0]["band"]) if old else ""
        s.riot_id, s.my_rank = rid, {**res, "queried_at": time.time()}
        pending = getattr(self, "_recheck_pending", None)
        if silent and pending:  # 查分库更新后的自动重查成功了：这个日期不再查
            s.extra["rank_rechecked"] = pending
            self._recheck_pending = None
        s.save()
        self._show_rank(s.my_rank)
        band = norm_band(res["results"][0]["band"])
        if silent and old and band != old_band and band in BANDS:
            # 查分库更新后自动重查，分段变了：告诉玩家；参考分段原来跟着查分选的，就跟着换
            self._toast(f"查分数据更新了：你现在是{BANDS[band]}（前 {res['results'][0]['top'] * 100:.1f}%），"
                        f"原来是{BANDS.get(old_band, old_band)}")
            if (s.data_band or "") == old_band:
                silent = False
        if not silent and band in BANDS:
            i = self.band_box.findData(band)
            if i >= 0:
                self.band_box.setCurrentIndex(i)  # 触发 engine.set_band，记住选择

    def _rank_failed(self, msg: str, silent: bool):
        if silent:
            logging.getLogger(__name__).info("自动查分失败：%s", msg)
            return
        self.rank_result.setText(f"<span style='color:#ffb4a6'>{escape(msg)}</span>")

    def refresh_rank_if_stale(self):
        """启动时：上次查分超过 7 天就悄悄再查一次（不改你选的分段）。"""
        import time
        s = self.engine.settings
        if s.riot_id and time.time() - float((s.my_rank or {}).get("queried_at") or 0) > 7 * 86400:
            self._query_rank(silent=True)

    def recheck_rank_if_newer(self, cfg: dict) -> bool:
        """云控 rank.as_of（查分库最新数据日期）比本机上次查到的新：悄悄重查一次。
        同一个 as_of 查成功一次就不再查（查分库还没换完时不反复查）；查失败、对局中、选英雄中，下次刷新云控再试。"""
        s = self.engine.settings
        latest = str(((cfg or {}).get("rank") or {}).get("as_of") or "")
        mine = str((s.my_rank or {}).get("as_of") or "")
        if not (s.riot_id and latest and latest > mine and s.extra.get("rank_rechecked") != latest):
            return False
        if self._busy():  # 分段变了会弹提示：别在对局、选英雄时弹
            return False
        self._recheck_pending = latest
        if self.rank_input.text().strip() != s.riot_id:
            self.rank_input.setText(s.riot_id)
        logging.getLogger(__name__).info("查分库更新到 %s（本机上次 %s），自动重查", latest, mine or "无")
        self._query_rank(silent=True)
        return True

    # ---------- 云控 ----------

    def _show_primary(self):
        p = cloud.primary_link()
        if p:
            self.btn_comm.setText(p["name"])
            self.btn_comm.setToolTip(p.get("text") or "")
        self.btn_comm.setVisible(bool(p))

    def _open_primary(self):
        p = cloud.primary_link()
        if p:
            webbrowser.open(p["url"])

    def _in_game(self) -> bool:
        return self.engine.snapshot().get("phase") == "ingame"

    def _busy(self) -> bool:
        """对局中或正在选英雄：这时不弹窗（会抢游戏或客户端的焦点）。"""
        snap = self.engine.snapshot()
        return snap.get("phase") == "ingame" or bool(snap.get("champ_select"))

    def _modal_open(self) -> bool:
        """有弹窗开着（提醒类，或设置已保存、检查更新这类别的对话框）：不再叠一个。"""
        return self._popup_open or QApplication.activeModalWidget() is not None

    def _toast(self, text: str) -> None:
        tray = getattr(self, "tray", None)
        if tray:
            tray.showMessage("DD HEX 海克斯助手", text, app_icon(), 6000)

    def _notify_tick(self):
        """游戏外才出：攒下的公告/新版本提示、数据已更新的提示、关了自动更新时的「是否更新」。
        弹窗还要避开选英雄；已经有弹窗开着时不再叠一个（计时器在弹窗打开期间也会跑）。"""
        if self._in_game() or self._modal_open():
            return
        if self._deferred_cloud is not None and not self._busy():
            cfg, self._deferred_cloud = self._deferred_cloud, None
            self._apply_cloud(cfg)
        if self._deferred_toast:
            text, self._deferred_toast = self._deferred_toast, None
            self._toast(text)
        dd = self.engine.snapshot().get("data") or {}
        note = dd.get("data_note")
        if note and note.get("id") != self._shown_note:
            self._shown_note = note["id"]
            logging.getLogger(__name__).info("右下角提示：%s", note["text"])
            self._toast(note["text"])
        offer = dd.get("data_offer")
        if offer and offer.get("id") not in self._asked_offers and not self._busy() and not self._modal_open():
            self._asked_offers.add(offer["id"])  # 每份新数据只问一次；点了「稍后」下次启动再问
            self._popup_open = True
            try:
                ask = QMessageBox.question(self, "统计数据", f"检测到新数据（{offer['text']}），现在更新吗？")
            finally:
                self._popup_open = False
            if ask == QMessageBox.Yes:
                self.engine.request_data_refresh()

    @staticmethod
    def _check_interval_ms() -> int:
        """定时检查的间隔：云控 update.check_minutes，每台电脑随机错开 ±10%，免得同一时刻一起请求。"""
        return int(cloud.check_minutes() * 60_000 * random.uniform(0.9, 1.1))

    def _upload_logs(self, cfg: dict) -> None:
        try:
            logupload.maybe_upload(self.engine.settings, cfg)
        except Exception:
            logging.getLogger(__name__).exception("上传日志出错")

    def _apply_cloud_settings(self, cfg: dict) -> None:
        """云控设置（cloudsettings.py）：改了值的马上生效，设置页跟着变；强制的原因每条规则提示一次。"""
        s = self.engine.settings
        res = cloudsettings.apply(s, cfg, __version__)
        changed = set(res["changed"])
        if changed:
            s.save()
            if "data_band" in changed:
                self.engine.set_band(s.data_band or None, by_user=False)
            if "game_lang" in changed:
                self.engine.set_game_lang(s.game_lang)
            if "check_data_updates" in changed and hasattr(self.engine.store, "check_updates"):
                self.engine.store.check_updates = s.check_data_updates
            if changed & {"overlay", "overlay_corner"} and hasattr(self, "overlay"):
                self.overlay.set_visible(s.overlay)
                self.overlay.panel.corner = s.overlay_corner
                act = getattr(getattr(self, "tray", None), "act_overlay", None)
                if act is not None:  # 托盘「显示游戏浮窗」的勾跟着变
                    act.blockSignals(True)
                    act.setChecked(s.overlay)
                    act.blockSignals(False)
            self._sync_settings_form()
        seen = s.extra.get("seen_force") if isinstance(s.extra.get("seen_force"), list) else []
        for rid, reason in res["reasons"]:
            if rid not in seen:
                seen.append(rid)
                s.extra["seen_force"] = seen[-20:]
                s.save()
                if self._busy():  # 1.1.8：对局中、选英雄时先攒着，回到游戏外再提示（1.1.7 会在对局里弹）
                    logging.getLogger(__name__).info("对局中或选英雄中，云控设置提示推迟到打完")
                    self._deferred_toast = reason
                else:
                    self._toast(reason)

    def _sync_settings_form(self) -> None:
        """设置页的控件按当前设置重新显示（云控改了值以后），不触发各自的处理函数。"""
        s = self.engine.settings
        if not hasattr(self, "set_data"):
            return
        pairs = [(self.set_data, lambda w: w.setChecked(s.check_data_updates)),
                 (self.set_winrate, lambda w: w.setChecked(s.show_winrate)),
                 (self.set_smoothing, lambda w: w.setValue(s.smoothing_games)),
                 (self.set_reliable, lambda w: w.setValue(s.reliable_games)),
                 (self.set_corner, lambda w: w.setCurrentIndex(0 if s.overlay_corner == "top-right" else 1)),
                 (self.set_badge, lambda w: w.setCurrentIndex(max(0, w.findData(s.badge_position)))),
                 (self.set_lang, lambda w: w.setCurrentIndex(max(0, w.findData(s.game_lang)))),
                 (self.band_box, lambda w: w.setCurrentIndex(max(0, w.findData(s.data_band or ""))))]
        for w, fn in pairs:
            old = w.blockSignals(True)
            try:
                fn(w)
            finally:
                w.blockSignals(old)
        self.badge_preview.set_position(s.badge_position)

    def _apply_cloud(self, cfg: dict):
        if hasattr(self.engine, "cloud_changed"):
            self.engine.cloud_changed()
        try:
            self._apply_cloud_settings(cfg)
        except Exception:
            logging.getLogger(__name__).exception("云控设置出错")
        try:
            logupload.apply_verbose(self.engine.settings, cfg)
        except Exception:
            logging.getLogger(__name__).exception("远程详细日志出错")
        try:
            self.recheck_rank_if_newer(cfg)
            threading.Thread(target=self._upload_logs, args=(cfg,), daemon=True).start()
        except Exception:
            logging.getLogger(__name__).exception("自动重查、上传日志出错")
        if hasattr(self, "_update_timer"):
            self._update_timer.setInterval(self._check_interval_ms())
        if hasattr(self, "about_label"):
            self.about_label.setText(about_html())
        if hasattr(self, "btn_comm"):
            self._show_primary()
        if self._busy() or self._modal_open():  # 公告、版本太旧都是弹窗：打完这局、选完英雄再弹；已有弹窗时也等一等
            if self._deferred_cloud is None:
                logging.getLogger(__name__).info("对局中或选英雄中，云控公告/版本检查推迟")
            self._deferred_cloud = cfg
            return
        self._popup_open = True
        try:
            self._cloud_popups(cfg)
        finally:
            self._popup_open = False

    def _cloud_popups(self, cfg: dict):
        s = self.engine.settings
        notice = cfg.get("notice") or {}
        if notice.get("id") and notice.get("text") and notice["id"] != s.seen_notice:
            s.seen_notice = notice["id"]
            s.save()
            box = QMessageBox(QMessageBox.Information, "公告", notice["text"], parent=self)
            b_open = box.addButton("查看", QMessageBox.AcceptRole) if notice.get("url") else None
            box.addButton("知道了", QMessageBox.RejectRole)
            box.exec()
            if b_open is not None and box.clickedButton() is b_open:
                webbrowser.open(notice["url"])
        minv = cfg.get("min_version") or ""
        if minv and update.is_newer(minv, __version__) and not getattr(self, "_min_warned", False):
            self._min_warned = True
            box = QMessageBox(QMessageBox.Warning, "需要更新", f"当前版本 {__version__} 太旧，请更新到最新版本。", parent=self)
            b_up = box.addButton("立即更新", QMessageBox.AcceptRole)
            box.addButton("稍后", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_up:
                self._update_info = self._update_info or getattr(self, "_held_update", None)
                if self._update_info:
                    self._start_update()
                else:
                    self._offer_manual("", update.pan_links())

    def _hotkey_edited(self, seq) -> None:
        """录完一个组合键（或点了清空）马上生效。不能用的键（单按、被占用）不改原来的设置，下面一行说明原因。"""
        from .hotkey import parse_shortcut
        s = self.engine.settings
        text = seq.toString(QKeySequence.PortableText)
        try:
            parse_shortcut(text)
        except ValueError as exc:
            self.hotkey_status.setText(f"<span style='color:#ffb4a6'>{escape(str(exc))}</span>")
            return
        hotkey_service = getattr(self.overlay, "hotkey", None)
        error = hotkey_service.validate(text) if hotkey_service else ""
        if error:
            self.hotkey_status.setText(f"<span style='color:#ffb4a6'>{escape(error)}</span>")
            return
        if text == s.overlay_hotkey:
            return
        s.set_by_user("overlay_hotkey", text)
        self._write_settings()

    def _autostart_edited(self, on: bool) -> None:
        try:
            autostart.set_enabled(on)
        except OSError as e:
            old = self.set_auto.blockSignals(True)
            self.set_auto.setChecked(not on)
            self.set_auto.blockSignals(old)
            QMessageBox.warning(self, "开机自启", f"设置失败：{e}")

    def _settings_edited(self, *_):
        """设置页任意一项改了：马上生效并写进设置文件（没有「保存」按钮）。"""
        s = self.engine.settings
        before = {k: getattr(s, k) for k in cloudsettings.SPEC}
        s.check_data_updates = self.set_data.isChecked()
        recommendation_changed = (s.smoothing_games, s.reliable_games) != (self.set_smoothing.value(), self.set_reliable.value())
        s.show_winrate = self.set_winrate.isChecked()
        s.smoothing_games = self.set_smoothing.value()
        s.reliable_games = self.set_reliable.value()
        usage_changed = s.send_usage != self.set_usage.isChecked()
        s.send_usage = False
        cloud.set_install_id(s.install_id if s.send_usage else None)
        try:
            logupload.apply_verbose(s, cloud.get())  # 关了「帮助改善软件」，远程详细日志马上停
        except Exception:
            logging.getLogger(__name__).exception("远程详细日志出错")
        if hasattr(self.engine.store, "check_updates"):
            self.engine.store.check_updates = s.check_data_updates  # 马上生效，不用重开
        if s.check_data_updates != before.get("check_data_updates"):
            self.engine.cloud_changed()
        if recommendation_changed:
            self.engine._reevaluate()
        s.overlay_corner = "top-right" if self.set_corner.currentIndex() == 0 else "top-left"
        s.badge_position = self.set_badge.currentData() or "top"
        lang = self.set_lang.currentData() or "zh_CN"
        if lang != s.game_lang:
            self.engine.set_game_lang(lang)
        mine = [k for k, v in before.items() if getattr(s, k) != v]
        s.mark_user(*mine)  # 玩家自己改的：以后云控改默认值不碰
        held = [k for k in mine if k in s.forced]
        for k in held:  # 云控正在强制的项：记下玩家要的值，云控撤掉后用它
            s.forced[k] = getattr(s, k)
        if held or usage_changed:
            # 改回强制值，并让语言、数据更新等跟着生效；开关使用统计会换掉匿名编号，
            # 按编号挑的规则（ids、percent 分组）要马上重算，关了统计就马上撤掉（1.1.9）
            try:
                self._apply_cloud_settings(cloud.get())
            except Exception:
                logging.getLogger(__name__).exception("云控设置出错")
        if held:
            QMessageBox.information(self, "设置", "这几项现在按官方临时设置，撤掉后会改回你选的："
                                    + "、".join(SETTING_NAMES.get(k, k) for k in held))
        self.overlay.panel.corner = s.overlay_corner
        self._write_settings()
        self.refresh()

    def _write_settings(self) -> None:
        """写设置文件；写不进去只提醒一次，免得每改一项弹一次。"""
        if self.engine.settings.save():
            self._save_warned = False
        elif not getattr(self, "_save_warned", False):
            self._save_warned = True
            QMessageBox.warning(self, "设置", "设置文件写不进去，改动关掉助手后会丢失。")

    def _recalibrate(self):
        self.engine.reset_calibration()
        QMessageBox.information(self, "重新校准", "已清除卡片位置，下次出现海克斯三选一时会重新校准。")

    # ---------- 更新 ----------

    def check_update(self, manual: bool = False):
        """启动、再次打开助手时各查一次，平时按云控 update.check_minutes 查（默认 3 小时）；
        只提示，用户点了「立即更新」才下载安装。正在查或正在下载时跳过。
        manual=True 是设置页「检查更新」按钮：结果（最新 / 有新版本 / 失败）都弹窗告诉用户。"""
        if not manual and not update.enabled():
            return
        if self._worker and self._worker.isRunning():
            if manual:
                QMessageBox.information(self, "检查更新", "正在检查或下载更新，请稍候。")
            return
        self._worker = UpdateWorker("check", parent=self, strict=manual)
        self._worker.found.connect(lambda info: self._update_found(info, manual))
        self._worker.cloud.connect(self._apply_cloud)
        if manual:
            self.btn_check.setEnabled(False)
            self.btn_check.setText("检查中…")
            self._worker.uptodate.connect(lambda: QMessageBox.information(
                self, "检查更新", (f"软件已是最新版本（{__version__}）。" if update.enabled()
                                    else "未配置独立软件更新源，未检查软件版本。")))
            self._worker.failed.connect(self._check_failed)
            self._worker.finished.connect(lambda: (self.btn_check.setEnabled(True),
                                                   self.btn_check.setText("检查软件更新")))
        self._retire_when_done("_worker", self._worker)
        self._worker.start()

    def _request_data_refresh(self):
        if not self.engine.settings.check_data_updates:
            answer = QMessageBox.question(
                self, "仅刷新一次",
                "本次会连接 GitHub 的公开统计仓库，不会开启自动刷新，也不会上传游戏数据。继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.engine.request_data_refresh()
        self.refresh()

    def _rescan_offer(self):
        self.engine.rescan()
        self.refresh()

    def _correct_offer_card(self, index):
        offer = self.engine.snapshot().get("offer") or {}
        slots = offer.get("slots", ())
        if index >= len(slots) or any(offer.get("pending_columns", ())):
            return
        expected = offer.get("offer_id"), tuple(offer.get("ocr_slots", slots))
        names = {f"{row['name']}（{aid}）": aid for aid, row in self.engine.store.augments.items()
                 if row.get("name")}
        text, ok = QInputDialog.getItem(
            self, f"纠正第 {index + 1} 张卡", "输入名称搜索，选择匹配的海克斯：",
            sorted(names), 0, True)
        if not ok:
            return
        if text not in names:
            QMessageBox.information(self, "搜索纠错", "没有匹配的名称，请从列表中选一项。")
        elif not self.engine.correct_slot(index, names[text], expected):
            QMessageBox.information(self, "搜索纠错", "卡片已变化，没有应用旧结果。请重新识别后再试。")
        self.refresh()

    def _check_failed(self, msg: str):
        logging.getLogger(__name__).warning("检查更新失败：%s", msg)
        box = QMessageBox(QMessageBox.Warning, "检查更新", "检查更新失败，请稍后再试。", parent=self)
        page = update.download_page()
        b_site = box.addButton("独立版本发布页", QMessageBox.ActionRole) if page else None
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if b_site is not None and box.clickedButton() is b_site:
            webbrowser.open(page)

    def _update_found(self, info: dict, manual: bool = False):
        known = (self._update_info or {}).get("version")
        minv = cloud.get().get("min_version") or ""
        if not manual and not (minv and update.is_newer(minv, __version__)) \
                and not cloud.offer_update(info["version"], getattr(self.engine.settings, "install_id", None)):
            # 分批推送还没轮到这台电脑（或暂停了）：先不提示；手动「检查更新」和「最低版本」照常
            self._held_update = info
            logging.getLogger(__name__).info("有新版本 %s，分批推送还没轮到本机，先不提示", info["version"])
            return
        self._update_info = info
        notes = f"<br><span style='color:#b3b3b3'>{escape(info['notes'][:200])}</span>" if info.get("notes") else ""
        # 打包后的程序都能先试增量更新；源码运行时只有带安装包地址的才能直接装
        direct = patch.install_root() is not None or (bool(info.get("url")) and not is_portable())
        self.update_text.setText(f"<b>有新版本 {info['version']}</b>（当前 {__version__}）{notes}")
        self.btn_update.setText("立即更新" if direct else "去下载")
        self.update_bar.show()
        tray = getattr(self, "tray", None)
        if manual:
            ask = QMessageBox.question(self, "检查更新", f"有新版本 {info['version']}（当前 {__version__}）。"
                                       + (f"\n\n{info['notes']}" if info.get("notes") else "")
                                       + "\n\n现在更新吗？")
            if ask == QMessageBox.Yes:
                if self._worker:
                    self._worker.wait(3000)  # 检查线程发完信号就结束，等它收尾再开始下载
                self._start_update()
        elif tray and known != info["version"]:  # 同一个版本只弹一次通知；对局中先攒着
            text = f"有新版本 {info['version']}，打开主界面点「立即更新」。"
            if self._in_game():
                logging.getLogger(__name__).info("对局中，新版本提示推迟到打完")
                self._deferred_toast = text
            else:
                self._toast(text)

    def _start_update(self):
        if not self._update_info or (self._worker and self._worker.isRunning()):
            return
        # 源码运行、又没有安装包地址：只能打开下载页
        if patch.install_root() is None and (is_portable() or not self._update_info.get("url")):
            page = self._update_info.get("page") or update.download_page()
            if page:
                webbrowser.open(page)
            return
        if self._busy():
            # 选英雄时也不更新：重启那几十秒正好错过选英雄界面，这局就认不出英雄（10-29 日志：1.1.2→1.1.3 更新后 48 局）
            QMessageBox.information(self, "更新", "正在选英雄或对局中，打完这局再更新。")
            return
        self.btn_update.setEnabled(False)
        self.btn_update.setText("更新中…")
        self._update_stage = "准备更新…"
        show_progress(self.update_progress, self._update_stage)
        self._worker = UpdateWorker("download", info=self._update_info, parent=self)
        self._worker.phase.connect(self._update_phase)
        self._worker.progress.connect(
            lambda done, total: show_progress(self.update_progress, self._update_stage.rstrip("…"), done, total))
        self._worker.ready.connect(self._install)
        self._worker.patched.connect(self._apply_patch)
        self._worker.manual.connect(self._offer_manual)
        self._worker.failed.connect(self._update_failed)
        self._retire_when_done("_worker", self._worker)
        self._worker.start()

    def _update_phase(self, text: str):
        self._update_stage = text
        show_progress(self.update_progress, text)

    def _apply_patch(self, changed: list, stale: list):
        show_progress(self.update_progress, "下载完成，正在重启助手…", 1, 1)
        root = patch.install_root()
        try:
            patch.launch_apply(root, changed, stale, self._update_info["version"], relaunch=str(root / "DD HEX.exe"))
        except OSError as e:
            return self._update_failed(str(e))
        self.tray.quit()  # 退出让出文件；替换完自动重新打开
        hard_exit_later()

    def _offer_manual(self, reason: str, links: dict | None = None):
        """更新没能在软件里完成：提示原因，按钮直接打开网盘下载（链接从官网读，每次发版会换）或官网下载区。"""
        self.update_progress.hide()
        self.btn_update.setEnabled(True)
        self.btn_update.setText("重试更新")
        links = links or {}
        pan = links.get("portable" if is_portable() else "setup")
        instructions = ("请下载便携版，解压到新目录；退出旧助手后，将旧目录的 userdata 文件夹复制到新目录以保留设置。"
                        if is_portable() else "请下载新版本，直接覆盖安装，设置会保留。")
        box = QMessageBox(QMessageBox.Information, "更新", f"{reason}\n{instructions}", parent=self)
        b_pan = box.addButton("网盘下载", QMessageBox.AcceptRole)
        b_site = box.addButton("官网下载", QMessageBox.ActionRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(b_pan)
        box.exec()
        if box.clickedButton() is b_pan:
            webbrowser.open(pan or update.download_page())
        elif box.clickedButton() is b_site:
            webbrowser.open(update.download_page())

    def _install(self, path: str):
        show_progress(self.update_progress, "下载完成，正在启动安装程序…", 1, 1)
        try:
            update.launch_installer(path)
        except OSError as e:
            return self._update_failed(str(e))
        self.tray.quit()  # 退出让安装程序替换文件；装完会自动重新打开
        hard_exit_later()

    def _update_failed(self, msg: str):
        logging.getLogger(__name__).warning("更新失败：%s", msg)
        self._offer_manual("更新失败。")

    def _ensure_completer(self):
        heroes = self.engine.store.heroes
        if self._names or not heroes:
            return
        comp, self._names = hero_completer(self.engine.store, self)
        comp.popup().setPalette(self.palette())
        comp.popup().setStyleSheet(dashboard.POPUP_STYLE if self._home_active else desktop_style.STYLE)
        self.search.setCompleter(comp)
        comp.activated[str].connect(lambda _text: self._submit_search.start())

    def _show_hero_choices(self, data, show):
        self.hero_choices.setVisible(show)
        if not show:
            return
        columns = self.dashboard.choice_columns(self.width()) if self._home_active else 3
        store = self.engine.store
        rows = (store.ranks or {}).get("heroes") or {}
        revision = data.get("dataset_revision"), data.get("band_effective"), bool(rows), bool(store.heroes)
        if self._choices_revision == revision:
            self._arrange_hero_choices(columns)
            return
        self._choices_revision = revision
        while self.choice_grid.count():
            previous = self.choice_grid.takeAt(0).widget()
            previous.hide()
            previous.deleteLater()
        self._choice_columns = 0
        self._choice_buttons.clear()
        choices = sorted((key for key in rows if key in store.heroes),
                         key=lambda key: -(rows[key].get("games") or 0))[:6]
        self._choices_heading = QLabel("常见英雄" if choices else "暂无英雄样本", self.hero_choices)
        self._choices_heading.setObjectName("sectionName")
        self._choices_heading.setToolTip("按当前统计样本中的场次排序")
        if not choices:
            self.choice_grid.addWidget(self._choices_heading, 0, 0, 1, columns)
            if self._home_active:
                self._home_tab_order()
            return
        for key in choices:
            hero = store.heroes[key]
            btn = QPushButton(hero["name"], self.hero_choices)
            btn.setObjectName("heroChoice")
            btn.setIcon(dashboard.hero_icon(desktop_style.portrait(hero.get("alias") or "")))
            btn.setIconSize(QSize(30, 30))
            btn.clicked.connect(lambda checked=False, hid=key: self.engine.set_hero(hid))
            self._choice_buttons.append(btn)
        self._arrange_hero_choices(columns)

    def _arrange_hero_choices(self, columns):
        if not self._choice_buttons or self._choice_columns == columns:
            return
        self._choice_columns = columns
        self.choice_grid.addWidget(self._choices_heading, 0, 0, 1, columns)
        for index, button in enumerate(self._choice_buttons):
            self.choice_grid.addWidget(button, 1 + index // columns, index % columns)
        if self._home_active:
            self._home_tab_order()

    def _home_tab_order(self):
        ordered = [self._more_button, self.btn_comm, self.navigation.button(0), self.navigation.button(2),
                   self.search, self.navigation.button(1), *self._choice_buttons,
                   self.band_box, self.btn_refresh_data]
        self._home_focus_order = ordered
        for first, second in zip(ordered, ordered[1:]):
            QWidget.setTabOrder(first, second)

    def focusNextPrevChild(self, forward):
        if getattr(self, "_home_active", False):
            controls = [w for w in self._home_focus_order if w.isVisibleTo(self) and w.isEnabled()]
            focus = self.focusWidget()
            if focus in controls:
                controls[(controls.index(focus) + (1 if forward else -1)) % len(controls)].setFocus(
                    Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
                return True
        return super().focusNextPrevChild(forward)

    def eventFilter(self, watched, event):
        if (getattr(self, "_home_active", False) and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Left, Qt.Key_Right) and not event.modifiers()
                and watched in self.navigation.buttons()):
            step = 1 if event.key() == Qt.Key_Right else -1
            target = self.navigation.button((self.navigation.id(watched) + step) % 3)
            target.click()
            target.setFocus(Qt.OtherFocusReason)
            return True
        return super().eventFilter(watched, event)

    def _search_pick(self):
        t = self.search.text().strip()
        if t:
            self.engine.set_hero(self._names.get(t, t))
            self.search.clear()

    def _set_candidates(self, cands):
        ids = [c.get("id") for c in cands]
        if ids == self._cand_ids:
            return
        self._cand_ids = ids
        while self.cands.count():
            it = self.cands.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if cands:
            self.cands.addWidget(QLabel("候选："))
        for c in cands[:6]:
            b = QPushButton(c.get("name") or c.get("id"))
            b.clicked.connect(lambda _=False, hid=c.get("id"): self.engine.set_hero(hid))
            self.cands.addWidget(b)
        self.cands.addStretch(1)

    # ---------- 刷新 ----------

    def refresh(self):
        if not self.isVisible():
            return
        snap = self.engine.snapshot()
        self._ensure_completer()
        dd = snap.get("data", {})
        self._empty_home = (snap.get("phase") != "ingame" and
                            not any(snap.get(key) for key in ("hero_id", "champ_select", "candidates")))
        self.navigation.button(0).setText("首页" if self._empty_home else "英雄资料")
        was_home = self._home_active
        self._sync_home_layout()
        if self.tabs.currentIndex() == 0 and was_home != self._home_active:
            self._reveal_page()
        v = snap.get("vision", {})
        if self._home_active:
            session = PHASE_CN.get(snap.get("phase"), "等待游戏启动")
            if snap.get("phase") or v.get("status") not in (None, "idle"):
                session += "  ·  识别" + VISION_CN.get(v.get("status"), "待机")
            if v.get("blank"):
                session += "  ·  游戏可能是全屏模式，请使用无边框或窗口模式。"
            if dd.get("event_fallback") and dd.get("event_label"):
                session += f"  ·  {dd['event_label']}样本暂缺，使用常规样本"
            if dd.get("error"):
                session += "  ·  官方资料获取失败"
            elif dd.get("patch") and dd.get("patch") != dd.get("dataset_patch"):
                session += f"  ·  官方资料版本 {dd['patch']}"
            self.dashboard.display(dd, self.engine.settings.check_data_updates, session)
        self.status.setText(
            f"{PHASE_CN.get(snap.get('phase'), snap.get('phase'))}　·　"
            f"识别{VISION_CN.get(v.get('status'), v.get('status'))}"
            f"{' · <span style=\"color:#ffb4a6\">游戏可能是全屏模式，无法识别。请在游戏内设置-窗口模式中选择无边框/窗口。</span>' if v.get('blank') else ''}　│　"
            f"{BANDS.get(dd.get('band_effective'), '全体')} · {data_status_html(dd)}")
        if hasattr(self, "about_data"):
            self.about_data.setText(statistics_settings_text(
                dd, enabled=self.engine.settings.check_data_updates, update_source=update.download_page()))
        if hasattr(self, "statistics_status"):
            self.statistics_status.setText(statistics_overview(dd, self.engine.settings.check_data_updates))
            checking = dd.get("data_check_state") in ("queued", "checking")
            self.btn_refresh_data.setEnabled(not checking)
            self.btn_refresh_data.setText("等待刷新" if dd.get("data_check_state") == "queued"
                                          else "刷新中…" if checking else "刷新数据")
        dp = dd.get("data_progress")
        if dp:
            show_progress(self.data_progress, "统计数据更新中", dp.get("done"), dp.get("total"))
        else:
            self.data_progress.hide()

        h, hid = snap.get("hero"), snap.get("hero_id")
        show_win = snap.get("settings", {}).get("show_winrate", True)
        d = self.engine.hero_panel(hid) if hid else None
        if h:
            r = (d or {}).get("rank") or {}
            b = self.engine.hero_brief(hid)
            key = h.get("alias") or ""
            if key != self._portrait_key:
                self._portrait_key = key
                portrait = desktop_style.portrait(key)
                pixmap = desktop_style.portrait_strip(portrait) if not portrait.isNull() else app_icon().pixmap(52, 52)
                self.hero_portrait.setPixmap(pixmap)
            name = escape(str(h.get("name") or ""))
            nick = escape(str(h.get("nick") or ""))
            details = []
            rate = (f"<span style='font-size:11px;color:#cecece'>英雄胜率</span><br>"
                    f"<b style='font-size:32px'>{_pct(r['win'])}</b>"
                    if show_win and r.get("win") is not None else "")
            self.hero_rate.setText(rate)
            self.hero_rate.setVisible(bool(rate) and self.tabs.currentIndex() != 2)
            if b.get("rank"):
                details.append(f"排名 {b['rank']} / {b.get('total') or '?'}")
            if r.get("pick") is not None:
                details.append(f"出场率 {_pct(r['pick'])}")
            if r.get("games"):
                details.append(f"{r['games']:,} 场")
            self.hero_label.setText(f"<b style='font-size:24px'>{name}</b>　{nick}"
                                    f"<br><span style='color:#b3b3b3'>{'　·　'.join(details)}</span>")
        else:
            self._portrait_key = None
            self.hero_rate.clear()
            self.hero_rate.hide()
            self.hero_portrait.setPixmap(app_icon().pixmap(52, 52))
            self.hero_label.setText("<b style='font-size:20px'>选择英雄</b><br>"
                                    "<span style='color:#b3b3b3'>未识别到英雄，可搜索名字</span>")
        cs = snap.get("champ_select")
        if cs and (cs.get("bench") or cs.get("cards")):
            from .overlay import champ_select_summary
            self.cs_label.setText(champ_select_summary(cs, show_win))
            self.cs_label.show()
        else:
            self.cs_label.hide()
        self._set_candidates(snap.get("candidates") or [])

        key = (hid, d.get("date"), d.get("data_revision"), d.get("official_revision"),
               d.get("official_origin"), self.engine.icons.version, dd.get("band_effective"), show_win,
               self.engine.settings.smoothing_games, self.engine.settings.reliable_games, self.width() < 900) if d else None
        self._show_hero_choices(dd, not hid)
        if d and self._panel_hero != key:
            self._panel_hero = key
            self.tab_hero.setText(self._hero_html(d, show_win))
        elif not d:
            self._panel_hero = None
            self.tab_hero.setText("<span style='color:#b3b3b3'>还没有选英雄。点击头像或搜索名字查看出装与加点。</span>")
        offer = snap.get("offer") or {}
        self._render_offer(snap.get("evaluation"), show_win, offer.get("pending_columns"),
                           offer.get("manual_slots"))

    def _hero_html(self, d, show_win) -> str:
        from .desktop_content import hero_html
        return hero_html(d, self.engine.icons, show_win, self.engine.settings.reliable_games, compact=self.width() < 900)

    def _render_offer(self, ev, show_win, pending=None, manual=None):
        from .desktop_content import offer_html
        slots = (ev or {}).get("slots") or []
        waiting = any(pending or ())
        frames = getattr(self, "offer_frames", ())
        fixes = getattr(self, "offer_corrections", ())
        for i, lab in enumerate(self.offer_cards):
            if i < len(fixes):
                fixes[i].setEnabled(i < len(slots) and not waiting)
            if i < len(frames):
                frame = frames[i]
                frame.setVisible(i < len(slots))
                best = (i < len(slots) and slots[i]["verdict"] == "best"
                        and not slots[i].get("sample_warning") and not waiting)
                marker = "yes" if best else "no"
                if frame.property("recommended") != marker:
                    frame.setProperty("recommended", marker)
                    frame.style().unpolish(frame)
                    frame.style().polish(frame)
            if i >= len(slots):
                lab.clear()
                lab.setToolTip("")
                continue
            row = slots[i]
            if pending and row["index"] < len(pending) and pending[row["index"]]:
                lab.setText("<span style='color:#b3b3b3'>识别中…</span>")
                lab.setToolTip("")
                continue
            text = offer_html(row, show_win)
            if manual and i in manual:
                text += "<br><span style='color:#b3b3b3'>手动纠正 · 仅当前卡组</span>"
            lab.setText(text)
            lab.setToolTip("\n".join(row.get("reasons") or []) if show_win else "")
        if not ev:
            self.offer_advice.setText("<span style='color:#b3b3b3'>未在选海克斯</span>")
            return
        advice = "卡片更新中，等待识别确认" if waiting else ev["advice"]
        pk = recommend.pentakill_text(ev.get("pentakill"), show_win=show_win) if not waiting else ""
        self.offer_advice.setText(f"<b style='font-size:20px;color:#e7e7e7'>{escape(advice)}</b>"
                                  + (f"<br><span style='color:#b3b3b3'>{escape(pk)}</span>" if pk else ""))

    # ---------- 窗口行为 ----------

    def show_and_raise(self):
        screen = self.screen()
        if screen:
            available = screen.availableGeometry()
            self.resize(min(self.width(), max(360, available.width() - 16)),
                        min(self.height(), max(260, available.height() - 48)))
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self.refresh()

    def closeEvent(self, e):
        if QApplication.instance().property("quitting"):
            e.accept()
            return
        e.ignore()
        self.hide()
        if not self._hint_shown and QSystemTrayIcon.isSystemTrayAvailable():
            self._hint_shown = True
            tray = getattr(self, "tray", None)
            if tray:
                tray.showMessage("DD HEX 海克斯助手", "助手仍在后台运行，右下角托盘图标可以重新打开或退出。",
                                 app_icon(), 4000)


class Tray(QSystemTrayIcon):
    def __init__(self, engine, window: MainWindow, overlay):
        super().__init__(app_icon())
        self.engine, self.window, self.overlay = engine, window, overlay
        self.setToolTip(f"DD HEX 海克斯助手 v{__version__}")
        m = QMenu()
        m.setPalette(desktop_style.palette())
        m.setStyleSheet(desktop_style.STYLE)
        m.addAction("打开主界面", window.show_and_raise)
        self.act_overlay = QAction("显示游戏浮窗", m, checkable=True)
        self.act_overlay.setChecked(engine.settings.overlay)
        self.act_overlay.toggled.connect(self._toggle_overlay)
        m.addAction(self.act_overlay)
        m.addAction("重新识别", engine.rescan)
        m.addAction("刷新数据", lambda: (window.show_and_raise(), window.tabs.setCurrentIndex(0),
                                      window._request_data_refresh()))
        m.addAction("检查软件更新", lambda: (window.show_and_raise(), window.check_update(manual=True)))
        self.messageClicked.connect(window.show_and_raise)
        self.act_auto = QAction("开机自动启动", m, checkable=True)
        self.act_auto.setChecked(autostart.is_enabled())
        self.act_auto.toggled.connect(self._toggle_auto)
        m.addAction(self.act_auto)
        m.addSeparator()
        m.addAction("退出", self.quit)
        self.setContextMenu(m)
        self._menu = m
        self.activated.connect(self._activated)
        self.timer = QTimer()
        self.timer.timeout.connect(self._tooltip)
        self.timer.start(3000)

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self.window.show_and_raise()

    def _toggle_overlay(self, on: bool):
        s = self.engine.settings
        s.set_by_user("overlay", on)  # 云控正在强制时只记下玩家要的值
        s.save()
        self.overlay.set_visible(s.overlay)
        if s.overlay != on:
            self.act_overlay.blockSignals(True)
            self.act_overlay.setChecked(s.overlay)
            self.act_overlay.blockSignals(False)
            self.showMessage("DD HEX 海克斯助手", "浮窗现在按官方临时设置，撤掉后改回你选的", app_icon(), 6000)

    def _toggle_auto(self, on: bool):
        try:
            autostart.set_enabled(on)
        except OSError:
            pass

    def _tooltip(self):
        s = self.engine.snapshot()
        h = s.get("hero")
        self.setToolTip(f"DD HEX 海克斯助手 v{__version__}\n" + PHASE_CN.get(s.get("phase"), "") +
                        (f"\n英雄：{h['name']}" if h else ""))

    def quit(self):
        self.hide()
        quit_app(self.engine)
