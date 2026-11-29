#!/usr/bin/env python3
"""SocialWall : un mur de réseaux sociaux en colonnes.

Ouvre chaque réseau dans un vrai moteur Chromium (QtWebEngine), en vue mobile,
avec une session persistante par réseau. Les colonnes se cumulent horizontalement.

Lancer :        python3 socialwall.py
Auto-test :     python3 socialwall.py --selftest --out capture.png
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

BASE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):  # exécutable PyInstaller : à côté du .exe, pas dans _internal
    BASE = Path(sys.executable).resolve().parent
CONFIG = BASE / "config.json"
PROFILES = BASE / "profiles"
LOG = BASE / "socialwall.log"


def _log(msg: str) -> None:
    """Journal minimal, utile quand l'exe Windows n'a pas de console."""
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass

UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
UA_DESKTOP = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_CONFIG = {
    "column_width": 400,
    "zoom": 0.9,
    "services": [
        {"name": "LinkedIn", "url": "https://www.linkedin.com/messaging/", "ua": "mobile", "on": True},
        {"name": "Instagram", "url": "https://www.instagram.com/direct/inbox/", "ua": "mobile", "on": True},
        {"name": "X", "url": "https://x.com/messages", "ua": "mobile", "on": True},
        {"name": "Facebook", "url": "https://www.facebook.com/messages/", "ua": "mobile", "on": False},
        {"name": "WhatsApp", "url": "https://web.whatsapp.com/", "ua": "desktop", "on": False},
        {"name": "Gmail", "url": "https://mail.google.com/", "ua": "mobile", "on": False},
    ],
}


def load_config() -> dict:
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
        return dict(DEFAULT_CONFIG)
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    cfg.setdefault("column_width", 400)
    cfg.setdefault("zoom", 0.9)
    cfg.setdefault("services", [])
    return cfg


class Column(QWidget):
    """Une colonne : en-tête + vue web avec sa session persistante."""

    def __init__(self, service: dict, width: int, zoom: float, parent=None):
        super().__init__(parent)
        self.service = service
        self.name = service["name"]
        self.setFixedWidth(width)

        profile_dir = PROFILES / self.name.lower().replace(" ", "-")
        profile_dir.mkdir(parents=True, exist_ok=True)

        profile = QWebEngineProfile(self.name, self)
        profile.setPersistentStoragePath(str(profile_dir / "storage"))
        profile.setCachePath(str(profile_dir / "cache"))
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        profile.setHttpUserAgent(UA_MOBILE if service.get("ua", "mobile") == "mobile" else UA_DESKTOP)

        self.view = QWebEngineView(self)
        from PySide6.QtWebEngineCore import QWebEnginePage

        page = QWebEnginePage(profile, self.view)
        self.view.setPage(page)
        self.view.setZoomFactor(zoom)
        self.view.load(QUrl(service["url"]))
        self.profile = profile

        header = QWidget(self)
        header.setObjectName("colhead")
        h = QHBoxLayout(header)
        h.setContentsMargins(10, 6, 6, 6)
        h.setSpacing(6)

        dot = QLabel("", header)
        dot.setFixedSize(8, 8)
        dot.setStyleSheet("background:#64748b;border-radius:4px;")
        label = QLabel(self.name, header)
        label.setStyleSheet("font-weight:600;font-size:13px;color:#e2e8f0;")
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        btn = QPushButton("⟳", header)
        btn.setFixedSize(26, 22)
        btn.setToolTip(f"Recharger {self.name}")
        btn.clicked.connect(self.view.reload)

        h.addWidget(dot)
        h.addWidget(label)
        h.addWidget(btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(header)
        lay.addWidget(self.view, 1)

        self._dot = dot
        self.view.loadStarted.connect(lambda: self._dot.setStyleSheet("background:#f59e0b;border-radius:4px;"))
        self.view.loadFinished.connect(
            lambda ok: self._dot.setStyleSheet(
                f"background:{'#22c55e' if ok else '#ef4444'};border-radius:4px;"
            )
        )


class Wall(QMainWindow):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.columns: list[Column] = []
        self.setWindowTitle("SocialWall")
        size = cfg.get("window") or [1400, 980]
        self.resize(QSize(int(size[0]), int(size[1])))
        self.setStyleSheet(
            "QMainWindow{background:#0b1220;} QWidget#colhead{background:#111c2e;}"
            "QToolBar{background:#0f172a;border:0;padding:4px;spacing:6px;}"
            "QToolBar QLabel{color:#94a3b8;font-size:12px;} QPushButton{color:#cbd5e1;}"
        )

        bar = QToolBar("Commandes", self)
        bar.setMovable(False)
        self.addToolBar(bar)

        reload_all = QAction("Tout recharger", self)
        reload_all.setShortcut(QKeySequence("Ctrl+R"))
        reload_all.triggered.connect(self.reload_all)
        bar.addAction(reload_all)

        plus = QAction("Zoom +", self)
        plus.setShortcut(QKeySequence("Ctrl++"))
        plus.triggered.connect(lambda: self.change_zoom(+0.05))
        bar.addAction(plus)

        minus = QAction("Zoom −", self)
        minus.setShortcut(QKeySequence("Ctrl+-"))
        minus.triggered.connect(lambda: self.change_zoom(-0.05))
        bar.addAction(minus)

        self.hint = QLabel("", self)
        bar.addWidget(self.hint)

        host = QWidget(self)
        self.row = QHBoxLayout(host)
        self.row.setContentsMargins(6, 6, 6, 6)
        self.row.setSpacing(6)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setCentralWidget(scroll)

        for svc in cfg["services"]:
            if svc.get("on"):
                self.add_column(svc)

        self.hint.setText(f"{len(self.columns)} colonnes · Ctrl+R pour recharger")

    def add_column(self, service: dict):
        col = Column(service, self.cfg["column_width"], self.cfg["zoom"], self)
        self.columns.append(col)
        self.row.addWidget(col)

    def reload_all(self):
        for c in self.columns:
            c.view.reload()

    def change_zoom(self, delta: float):
        self.cfg["zoom"] = max(0.5, min(1.5, round(self.cfg["zoom"] + delta, 2)))
        for c in self.columns:
            c.view.setZoomFactor(self.cfg["zoom"])
        self.hint.setText(f"zoom {int(self.cfg['zoom'] * 100)} %")
        self.save_config()

    def save_config(self):
        try:
            self.cfg["window"] = [self.width(), self.height()]
            CONFIG.write_text(
                json.dumps(self.cfg, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def closeEvent(self, event):  # noqa: N802
        self.save_config()
        for c in self.columns:
            c.view.stop()
            c.view.setPage(None)
        super().closeEvent(event)


def selftest(seconds: int, out: Path) -> int:
    _log("selftest: demarrage")
    app = QApplication(sys.argv)
    _log("selftest: QApplication cree")
    win = Wall(load_config())
    win.show()
    _log("selftest: fenetre affichee")

    def fin():
        try:
            ok = win.grab().save(str(out))
            _log(f"selftest: capture {out} -> {ok}")
        except Exception:
            _log("selftest: capture echouee\n" + traceback.format_exc())
        app.quit()

    QTimer.singleShot(seconds * 1000, fin)
    app.exec()
    _log("selftest: fin")
    return 0 if out.exists() else 1


def main() -> int:
    args = sys.argv[1:]
    if "--selftest" in args:
        seconds = 12
        out = BASE / "capture-socialwall.png"
        if "--seconds" in args:
            seconds = int(args[args.index("--seconds") + 1])
        if "--out" in args:
            out = Path(args[args.index("--out") + 1])
        return selftest(seconds, out)

    _log("demarrage")
    app = QApplication(sys.argv)
    win = Wall(load_config())
    win.show()
    _log("fenetre affichee")
    return app.exec()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        _log("CRASH\n" + traceback.format_exc())
        raise
