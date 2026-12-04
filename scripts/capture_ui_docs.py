"""Render real 0.2.0 PySide6 screenshots for README documentation on Windows."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lolhex.config import Settings
from lolhex.data.public import PublicStore
from lolhex.engine import Engine
from lolhex.ui import desktop_style, mainwindow, overlay


def _settle(app: QApplication, ms: int = 350) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


def _compose_side_by_side(left: QPixmap, right: QPixmap, bg: QColor, pad: int = 24, gap: int = 20) -> QPixmap:
    w = left.width() + right.width() + pad * 2 + gap
    h = max(left.height(), right.height()) + pad * 2
    canvas = QPixmap(w, h)
    canvas.fill(bg)
    with QPainter(canvas) as p:
        p.drawPixmap(pad, pad, left)
        p.drawPixmap(pad + left.width() + gap, pad, right)
    return canvas


def _grab_settled(win, app: QApplication, path: Path) -> None:
    win.refresh()
    _settle(app, 650)
    if getattr(win, "web_host", None) is not None:
        from PySide6.QtCore import QEventLoop
        loop = QEventLoop()
        js = (
            "(function(){"
            "if(!document.getElementById('ddhex-no-trans')){"
            "var s=document.createElement('style');s.id='ddhex-no-trans';"
            "s.textContent='*,*::before,*::after{transition:none!important;animation:none!important;}';"
            "document.head.appendChild(s);}"
            "return document.body.className + ':' + (window.state ? window.state.tab : '');"
            "})()"
        )
        win.web_host.view.page().runJavaScript(js, lambda _res: loop.quit())
        loop.exec()
        _settle(app, 600)
    win.grab().save(str(path))


def main() -> None:
    out_dir = ROOT / "docs" / "liquid-glass"
    out_dir.mkdir(parents=True, exist_ok=True)

    app = QApplication.instance() or QApplication([])
    settings = Settings()
    settings.theme = "dark"
    desktop_style.apply_app_palette(app, "dark")

    home = ROOT / "build" / "doc-shots-home"
    home.mkdir(parents=True, exist_ok=True)
    store = PublicStore(home / "data", check_updates=False, managed_official=False)
    engine = Engine(settings, home=home, store=store)
    engine.state.update(
        hero_id="17",
        hero_source="manual",
        phase="ingame",
        offer={"slots": ["1029", "2128", "1373"]},
    )
    engine._reevaluate()

    ov = overlay.Overlay(engine)
    ov.timer.stop()
    win = mainwindow.MainWindow(engine, ov)
    win.timer.stop()
    win._update_timer.stop()
    win._notify_timer.stop()
    win.resize(760, 940)
    win.show()
    win.refresh()
    _settle(app, 1800)

    # 1. Hero (Night mode)
    win.tabs.setCurrentIndex(0)
    _grab_settled(win, app, out_dir / "Hero-Dark.png")

    # 2. Choice (Night mode)
    win.tabs.setCurrentIndex(1)
    _grab_settled(win, app, out_dir / "Choice-Dark.png")

    # 3. Settings (Night mode)
    win.tabs.setCurrentIndex(2)
    _grab_settled(win, app, out_dir / "Settings-Dark.png")

    # 4. Overlay side-by-side (Night mode: Loadout + Augments)
    panel = ov.panel
    panel.expanded = True
    snap = engine.snapshot()
    panel.pages.button(0).setChecked(True)
    panel._switch_page(0)
    panel.update_from(snap)
    panel.body.show()
    panel.body.resize(364, 540)
    _settle(app)
    pm_build = panel.body.grab()

    panel.pages.button(1).setChecked(True)
    panel._switch_page(1)
    panel.update_from(snap)
    panel.body.resize(364, 540)
    _settle(app)
    pm_aug = panel.body.grab()
    _compose_side_by_side(pm_build, pm_aug, QColor("#080A11")).save(str(out_dir / "Overlay-Dark.png"))

    # 5. Hero (Day mode)
    win.apply_theme("light", save=False)
    win.tabs.setCurrentIndex(0)
    _grab_settled(win, app, out_dir / "Hero-Light.png")

    # 6. Settings (Day mode)
    win.tabs.setCurrentIndex(2)
    _grab_settled(win, app, out_dir / "Settings-Light.png")

    engine.stop()
    win.close()
    ov.set_visible(False)
    print("Captured screenshots in", out_dir)


if __name__ == "__main__":
    main()
