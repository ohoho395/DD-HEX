"""自动截图：海克斯三选一和选英雄时，自动保存一张整屏截图（含助手画的浮窗和标注）。

1.1.1 起浮窗本来就能被截到；识别用的截图会把浮窗涂掉，这里存的是不涂的原样（看浮窗摆得对不对）。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Thread

from PySide6.QtCore import QTimer

from ..config import app_home
from ..vision import window as win

log = logging.getLogger(__name__)
KEEP = 300                # 最多留这么多张，多了删最早的
SETTLE_MS = {"三选一": 900, "选英雄": 300}  # 推荐和标注画出来以后再截
CS_STABLE_S = 4.0         # 选英雄：标出来的英雄数这么久没再增加才截（队友陆续选好、识别完）


def shots_dir() -> Path:
    d = app_home() / "screenshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass(frozen=True)
class _Shot:
    hwnd: int
    kind: str
    epoch: int
    key: tuple
    revision: int = 0


class AutoShot:
    def __init__(self, engine):
        self.engine = engine
        self._offer_key = None   # 已经截过的三选一（三张海克斯）
        self._cs_shot = 0        # 这次选英雄截图时标了几个英雄
        self._cs_seen = (0, 0.0)  # (标出来的英雄数, 这个数第一次出现的时间)
        self._request: _Shot | None = None
        self._running = False

    @property
    def _busy(self) -> bool:
        return self._request is not None or self._running

    def cancel(self) -> None:
        # 已排队的 singleShot 不能撤回。按对象身份区分先后两次内容相同的选卡。
        self._request = None

    def _target(self, snap: dict, game: int, client: int) -> _Shot | None:
        if not getattr(self.engine.settings, "debug_mode", False):
            return None
        epoch = getattr(self.engine, "_scan_epoch", 0)
        offer = snap.get("offer")
        if game and snap.get("phase") == "ingame" and snap.get("evaluation") and offer:
            key = tuple(offer.get("slots") or ())
            context = offer.get("_scan_context")
            if context and context[:2] != (epoch, game):
                return None
            if any(key) and not any(offer.get("pending_columns") or ()):
                return _Shot(game, "三选一", epoch, key, getattr(self.engine, "_evaluation_revision", 0))
        cs = snap.get("champ_select")
        if client and snap.get("phase") == "client" and cs:
            heroes = tuple((k, s.get("hero_id")) for k in ("team", "bench", "cards")
                           for s in cs.get(k) or () if s.get("grade"))
            if heroes:
                return _Shot(client, "选英雄", epoch, heroes)
        return None

    def tick(self, snap: dict, game: int, client: int) -> None:
        """只接收前台窗口的 HWND；不把这一帧的矩形留给延迟截图。"""
        if not snap.get("offer"):
            self._offer_key = None
        if not snap.get("champ_select"):
            self._cs_shot, self._cs_seen = 0, (0, 0.0)
        target = self._target(snap, game, client)
        if self._request and self._request != target:
            self.cancel()
        if not target or self._busy:
            return
        if target.kind == "三选一":
            if target.key == self._offer_key:
                return
        else:
            n, now = len(target.key), time.monotonic()
            if n != self._cs_seen[0]:
                self._cs_seen = (n, now)
            if n <= self._cs_shot or now - self._cs_seen[1] < CS_STABLE_S:
                return
        if not self._current_rect(target):
            return
        self._request = target
        QTimer.singleShot(SETTLE_MS[target.kind], lambda: self._open(target))

    def _current_rect(self, target: _Shot) -> win.Rect | None:
        snap = self.engine.snapshot()
        game = win.find_game_window()
        client = win.find_client_window() if not game else 0
        if self._target(snap, game, client) != target:
            return None
        rect = win.client_rect(target.hwnd)
        # 标注允许用户点自己的浮窗；原样截图更严格，必须是目标 HWND 本身在前台。
        return rect if win.foreground_window() == target.hwnd else None

    def _open(self, target: _Shot) -> None:
        if self._request is not target:
            return
        # mss 使用线程本地实例；截屏、PNG 编码和写盘都不占 Qt 主线程。
        try:
            if not self._current_rect(target):
                self.cancel()
                return
            self._running = True
            Thread(target=self._grab, args=(target,), name="debug-screenshot", daemon=True).start()
        except Exception:
            self.cancel()
            self._running = False
            log.exception("自动截图启动失败")

    def _grab(self, target: _Shot) -> None:
        try:
            import cv2

            from ..vision import capture
            kind = target.kind
            rect = self._current_rect(target)
            if not rect or self._request is not target:
                return
            img = capture.grab(rect, mask=False)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]  # 采集完成时刻，PNG 编码之前
            if self._current_rect(target) != rect or self._request is not target:
                return  # 采集过程中切屏或窗口移动，整帧丢弃。
            if kind == "三选一":
                self._offer_key = target.key
            else:
                self._cs_shot = len(target.key)
            if not capture.is_blank(img):
                ok, buf = cv2.imencode(".png", img)
                if ok:
                    path = shots_dir() / f"{stamp}-{kind}.png"
                    n = 1
                    while path.exists():  # 同一毫秒里截了两张（测试里会遇到）：加序号，不覆盖
                        n += 1
                        path = shots_dir() / f"{stamp}-{n}-{kind}.png"
                    path.write_bytes(buf.tobytes())
                    log.info("自动截图：%s", path.name)
                    self._prune()
        except Exception:
            log.exception("自动截图失败")
        finally:
            try:
                from ..vision import capture
                capture.release()  # 每张截图都是新线程：用完就关，不留 GDI 位图
            except Exception:
                log.exception("释放截屏资源失败")
            self.cancel()
            self._running = False

    @staticmethod
    def _prune() -> None:
        files = sorted(shots_dir().glob("*.png"))
        for old in files[:-KEEP]:
            old.unlink(missing_ok=True)


def clear_saved_screenshots(home: Path) -> tuple[int, int]:
    """Delete only files named by the two screenshot writers. Return deleted and failed counts."""
    import re

    deleted = failed = 0
    for dirname, pattern in (
        ("shots", r"offer_[0-9]{8}_[0-9]{6}\.jpg"),
        ("screenshots", r"[0-9]{8}-[0-9]{6}-[0-9]{3}(?:-[0-9]+)?-(?:三选一|选英雄)\.png"),
    ):
        folder = home / dirname
        try:
            if folder.is_symlink() or folder.is_junction():
                failed += 1
                continue
            for file in folder.iterdir():
                if not re.fullmatch(pattern, file.name):
                    continue
                try:
                    if not file.is_symlink() and file.is_file():
                        file.unlink()
                        deleted += 1
                except FileNotFoundError:
                    pass  # The automatic retention limit may already have removed it.
                except OSError:
                    failed += 1
        except FileNotFoundError:
            pass
        except OSError:
            failed += 1
    return deleted, failed
