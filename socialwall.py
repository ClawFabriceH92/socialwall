#!/usr/bin/env python3
"""SocialWall : un mur de réseaux sociaux en colonnes.

Ouvre chaque réseau dans un vrai moteur Chromium (QtWebEngine), en vue mobile,
avec une session persistante par réseau. Les colonnes se cumulent horizontalement.

Lancer :        python3 socialwall.py
Auto-test :     python3 socialwall.py --selftest --out capture.png
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

import updater

VERSION = "1.1.3"

BASE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):  # exécutable PyInstaller : à côté du .exe, pas dans _internal
    BASE = Path(sys.executable).resolve().parent
CONFIG = BASE / "config.json"
PROFILES = BASE / "profiles"
LOG = BASE / "socialwall.log"


def _fatal_box(msg: str) -> None:
    """Affiche une erreur même quand l'exe est en mode fenêtré (aucune console)."""
    try:
        if sys.platform.startswith("win"):
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, msg[-1500:], "SocialWall — erreur", 0x10)
    except Exception:
        pass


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
    "load_delay_ms": 900,
    "services": [
        {"name": "LinkedIn", "url": "https://www.linkedin.com/messaging/", "ua": "mobile", "on": True},
        {"name": "Instagram", "url": "https://www.instagram.com/direct/inbox/", "ua": "mobile", "on": True},
        {"name": "X", "url": "https://x.com/messages", "ua": "mobile", "on": True},
        {"name": "Facebook", "url": "https://www.facebook.com/messages/", "ua": "mobile", "on": True},
        {"name": "Slack", "url": "https://app.slack.com/client", "ua": "desktop", "on": True},
        {"name": "WhatsApp", "url": "https://web.whatsapp.com/", "ua": "desktop", "on": False},
        {"name": "Gmail", "url": "https://mail.google.com/", "ua": "mobile", "on": False},
    ],
}


def load_config() -> dict:
    if not CONFIG.exists():
        try:
            CONFIG.write_text(
                json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass  # dossier en lecture seule : on tourne avec les valeurs par défaut
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg.setdefault("column_width", 400)
    cfg.setdefault("zoom", 0.9)
    cfg.setdefault("load_delay_ms", 900)
    cfg.setdefault("services", [])
    # Ajoute les réseaux apparus dans une nouvelle version, sans toucher aux préférences existantes.
    known = {s.get("name") for s in cfg["services"]}
    for svc in DEFAULT_CONFIG["services"]:
        if svc["name"] not in known:
            cfg["services"].append(dict(svc))
    return cfg


class Column(QWidget):
    """Une colonne : en-tête + vue web avec sa session persistante."""

    def __init__(self, service: dict, width: int, zoom: float, parent=None):
        super().__init__(parent)
        self.service = service
        self.name = service["name"]
        self.setFixedWidth(width)

        profile_dir = PROFILES / self.name.lower().replace(" ", "-")
        try:
            profile_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            # dossier en lecture seule : session volatile, l'app reste utilisable
            profile_dir = Path(tempfile.mkdtemp(prefix="socialwall-profile-"))

        profile = QWebEngineProfile(self.name, self)
        profile.setPersistentStoragePath(str(profile_dir / "storage"))
        profile.setCachePath(str(profile_dir / "cache"))
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setHttpCacheMaximumSize(512 * 1024 * 1024)
        profile.setHttpUserAgent(UA_MOBILE if service.get("ua", "mobile") == "mobile" else UA_DESKTOP)

        self.view = QWebEngineView(self)
        from PySide6.QtWebEngineCore import QWebEnginePage

        page = QWebEnginePage(profile, self.view)
        self.view.setPage(page)
        self.view.setZoomFactor(zoom)
        self.url = service["url"]
        self._started = False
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

    def start(self) -> None:
        """Chargement différé : évite cinq moteurs Chromium qui démarrent en même temps."""
        if self._started:
            return
        self._started = True
        self.view.load(QUrl(self.url))


class UpdateChecker(QObject):
    """Vérifie la dernière release GitHub hors du thread de l'interface."""

    available = Signal(str, str)  # tag, url de téléchargement
    up_to_date = Signal()
    failed = Signal(str)

    def run(self) -> None:
        try:
            rel = updater.latest_release()
            tag = rel.get("tag_name") or ""
            url = updater.pick_asset_url(rel, BASE)
            if tag and url and updater.is_newer(VERSION, tag):
                self.available.emit(tag, url)
            else:
                self.up_to_date.emit()
        except Exception as exc:  # réseau coupé, API limitée...
            self.failed.emit(str(exc))


class UpdateDownloader(QObject):
    """Télécharge et prépare la nouvelle version."""

    progress = Signal(int, int)
    ready = Signal(str)  # dossier contenant le nouvel exe
    failed = Signal(str)

    def __init__(self, url: str):
        super().__init__()
        self.url = url

    def run(self) -> None:
        try:
            tmp = Path(tempfile.mkdtemp(prefix="socialwall-dl-"))
            archive = tmp / "update.zip"
            updater.download(self.url, archive, lambda d, t: self.progress.emit(d, t))
            root = updater.stage(archive)
            self.ready.emit(str(root))
        except Exception as exc:
            self.failed.emit(str(exc))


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
            "QWidget#banner{background:#132a44;border-bottom:1px solid rgba(6,182,212,.35);}"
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

        self.update_action = QAction(f"Mises à jour (v{VERSION})", self)
        self.update_action.triggered.connect(lambda: self.check_updates(silent=False))
        bar.addAction(self.update_action)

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

        bar.addSeparator()
        bar.addWidget(QLabel("Largeur", self))
        self.width_spin = QSpinBox(self)
        self.width_spin.setRange(220, 900)
        self.width_spin.setSingleStep(20)
        self.width_spin.setValue(int(cfg.get("column_width", 400)))
        self.width_spin.setFixedWidth(90)
        self.width_spin.setToolTip("Largeur d'une colonne, en pixels")
        self.width_spin.valueChanged.connect(self.set_column_width)
        bar.addWidget(self.width_spin)

        fit = QAction("Ajuster à la fenêtre", self)
        fit.setShortcut(QKeySequence("Ctrl+0"))
        fit.triggered.connect(self.fit_columns)
        bar.addAction(fit)

        host = QWidget(self)
        self.row = QHBoxLayout(host)
        self.row.setContentsMargins(6, 6, 6, 6)
        self.row.setSpacing(6)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll = scroll

        # Bandeau de mise à jour, masqué tant qu'aucune version n'est disponible
        self.banner = QWidget(self)
        self.banner.setObjectName("banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 8, 10, 8)
        self.banner_label = QLabel("", self.banner)
        self.banner_label.setStyleSheet("color:#e2e8f0;font-size:13px;font-weight:600;")
        self.banner_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.banner_btn = QPushButton("Mettre à jour", self.banner)
        self.banner_btn.clicked.connect(self.start_update)
        self.banner_later = QPushButton("Plus tard", self.banner)
        self.banner_later.clicked.connect(lambda: self.banner.setVisible(False))
        bl.addWidget(self.banner_label)
        bl.addWidget(self.banner_btn)
        bl.addWidget(self.banner_later)
        self.banner.setVisible(False)

        container = QWidget(self)
        cl = QVBoxLayout(container)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.banner)
        cl.addWidget(scroll, 1)
        self.setCentralWidget(container)

        for svc in cfg["services"]:
            if svc.get("on"):
                self.add_column(svc)

        self.hint.setText(f"{len(self.columns)} colonnes · v{VERSION} · Ctrl+R pour recharger")
        self._new_root: str | None = None
        self._pending_version: str = ""
        QTimer.singleShot(4000, lambda: self.check_updates(silent=True))

    # ---------------------------------------------------------------- mises à jour

    def check_updates(self, silent: bool = True) -> None:
        self._checker = UpdateChecker()
        self._checker.available.connect(self._on_update_available)
        self._checker.up_to_date.connect(
            lambda: None if silent else QMessageBox.information(
                self, "Mises à jour", f"Vous êtes à jour (v{VERSION})."
            )
        )
        self._checker.failed.connect(
            lambda m: None if silent else QMessageBox.warning(
                self, "Mises à jour", f"Vérification impossible :\n{m}"
            )
        )
        threading.Thread(target=self._checker.run, daemon=True).start()

    def _on_update_available(self, tag: str, url: str) -> None:
        self._pending_version = tag
        self._update_url = url
        self.banner_label.setText(f"Version {tag} disponible (vous avez la v{VERSION}).")
        self.banner_btn.setEnabled(True)
        self.banner_btn.setText("Mettre à jour")
        self.banner.setVisible(True)

    def start_update(self) -> None:
        url = getattr(self, "_update_url", "")
        if not url:
            return
        self.banner_btn.setEnabled(False)
        self.banner_btn.setText("Téléchargement…")
        self._downloader = UpdateDownloader(url)
        self._downloader.progress.connect(self._on_update_progress)
        self._downloader.ready.connect(self._on_update_ready)
        self._downloader.failed.connect(self._on_update_failed)
        threading.Thread(target=self._downloader.run, daemon=True).start()

    def _on_update_progress(self, done: int, total: int) -> None:
        if total:
            self.banner_btn.setText(f"Téléchargement… {int(done * 100 / total)} %")
        else:
            self.banner_btn.setText(f"Téléchargement… {done // (1024 * 1024)} Mo")

    def _on_update_failed(self, msg: str) -> None:
        self.banner_btn.setEnabled(True)
        self.banner_btn.setText("Réessayer")
        QMessageBox.warning(self, "Mise à jour", f"Échec du téléchargement :\n{msg}")

    def _on_update_ready(self, new_root: str) -> None:
        self._new_root = new_root
        self.banner_btn.setText("Redémarrer")
        self.banner_btn.setEnabled(True)
        try:
            self.banner_btn.clicked.disconnect()
        except RuntimeError:
            pass
        self.banner_btn.clicked.connect(self.restart_with_update)
        self.banner_label.setText(
            f"Version {self._pending_version} prête. Redémarrage nécessaire pour l'installer."
        )
        self.save_config()
        QMessageBox.information(
            self,
            "Mise à jour",
            "Téléchargement terminé.\n\n"
            "Cliquez sur « Redémarrer » : l'application va se fermer, remplacer ses fichiers "
            "puis se relancer. Vos colonnes, vos sessions et config.json sont conservés.",
        )

    def restart_with_update(self) -> None:
        if not self._new_root:
            return
        try:
            updater.apply(Path(self._new_root), BASE, os.getpid())
        except Exception as exc:
            QMessageBox.critical(self, "Mise à jour", f"Installation impossible :\n{exc}")
            return
        QApplication.quit()

    def add_column(self, service: dict):
        col = Column(service, self.cfg["column_width"], self.cfg["zoom"], self)
        self.columns.append(col)
        self.row.addWidget(col)
        index = len(self.columns) - 1
        delay = int(self.cfg.get("load_delay_ms", 900))
        QTimer.singleShot(index * delay, col.start)

    def reload_all(self):
        for c in self.columns:
            c.view.reload()

    def change_zoom(self, delta: float):
        self.cfg["zoom"] = max(0.5, min(1.5, round(self.cfg["zoom"] + delta, 2)))
        for c in self.columns:
            c.view.setZoomFactor(self.cfg["zoom"])
        self.hint.setText(f"zoom {int(self.cfg['zoom'] * 100)} %")
        self.save_config()

    def set_column_width(self, value: int) -> None:
        value = int(value)
        self.cfg["column_width"] = value
        for c in self.columns:
            c.setFixedWidth(value)
        self.save_config()

    def fit_columns(self) -> None:
        """Calcule la largeur pour que toutes les colonnes tiennent dans la fenêtre."""
        if not self.columns:
            return
        n = len(self.columns)
        avail = self.scroll.viewport().width() - 12 - 6 * (n - 1)
        w = max(220, min(900, avail // n))
        self.width_spin.blockSignals(True)
        self.width_spin.setValue(w)
        self.width_spin.blockSignals(False)
        self.set_column_width(w)
        self.hint.setText(f"{n} colonnes · {w} px · v{VERSION}")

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
        tb = "CRASH\n" + traceback.format_exc()
        _log(tb)
        _fatal_box(tb)
        raise
