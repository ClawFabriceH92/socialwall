#!/usr/bin/env python3
"""SocialWall : un mur de réseaux sociaux en colonnes.

Ouvre chaque réseau dans un vrai moteur Chromium (QtWebEngine), en vue mobile,
avec une session persistante par réseau. Les colonnes se cumulent horizontalement.

Lancer :        python3 socialwall.py
Auto-test :     python3 socialwall.py --selftest --out capture.png
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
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
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

import updater
from config import (
    COLUMN_WIDTH_MAX,
    COLUMN_WIDTH_MIN,
    load_config,
    profile_slug,
)
from config import save_config as write_config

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
        else:
            # Sans console Windows, le journal est le seul témoin : on écrit aussi
            # sur la sortie d'erreur pour un lancement depuis un terminal.
            print(msg[-1500:], file=sys.stderr)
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


def _clean_tag(tag: str) -> str:
    """Le tag vient de l'API GitHub : on ne l'affiche jamais comme du balisage."""
    return re.sub(r"[^0-9A-Za-z._+-]", "", tag or "")[:32]


def _message(parent, icon, title: str, text: str) -> None:
    """QMessageBox en texte brut : aucune donnée distante n'est interprétée en HTML."""
    box = QMessageBox(icon, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()


def _secure_dir(path: Path) -> None:
    """Répertoire de sessions lisible par son seul propriétaire (0700)."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, 0o700)
    except OSError as exc:
        _log(f"chmod 0700 impossible sur {path} ({exc})")


def _engine_user_agent() -> str:
    """UA réel du moteur : annoncer un Chrome plus récent casse la détection de capacités."""
    try:
        ua = QWebEngineProfile.defaultProfile().httpUserAgent()
    except Exception:
        return ""
    if "Chrome/" not in ua:
        return ""
    return re.sub(r"\s*QtWebEngine/\S+", "", ua)


def user_agent(kind: str) -> str:
    engine = _engine_user_agent()
    if not engine:
        return UA_MOBILE if kind == "mobile" else UA_DESKTOP
    if kind != "mobile":
        return engine
    ua = re.sub(r"\([^)]*\)", "(Linux; Android 14; Pixel 8)", engine, count=1)
    return ua.replace("Safari/537.36", "Mobile Safari/537.36")


def _allowed_hosts(service: dict) -> list[str]:
    """Domaines vers lesquels la colonne a le droit de naviguer."""
    hosts: set[str] = set()
    try:
        hostname = urlsplit(service.get("url", "")).hostname or ""
    except ValueError:
        hostname = ""
    hostname = hostname.lower().strip(".")
    if hostname.startswith("www."):
        hostname = hostname[4:]
    if hostname:
        hosts.add(hostname)
    for extra in service.get("allowed_hosts") or []:
        if isinstance(extra, str) and extra.strip():
            hosts.add(extra.strip().lower().strip("."))
    return sorted(hosts)


def _host_allowed(host: str, allowed: list[str]) -> bool:
    host = (host or "").lower().strip(".")
    return any(host == base or host.endswith("." + base) for base in allowed)


class ColumnPage(QWebEnginePage):
    """Page d'une colonne : navigation restreinte au réseau, permissions refusées.

    Une page distante (message privé, publicité, lien raccourci) ne doit pas pouvoir
    transformer la colonne en page de connexion imitée : seule la navigation
    principale vers les domaines du service est acceptée, le reste part vers le
    navigateur système de l'utilisateur.
    """

    def __init__(self, profile: QWebEngineProfile, parent: QWidget, service: dict):
        super().__init__(profile, parent)
        self.service_name = service.get("name", "")
        self.allowed_hosts = _allowed_hosts(service)
        self._install_permission_handler()

    def _install_permission_handler(self) -> None:
        # Qt >= 6.8 : permissionRequested(QPermission) ; avant : featurePermissionRequested.
        modern = getattr(self, "permissionRequested", None)
        if modern is not None:
            modern.connect(self._deny_permission)
            return
        legacy = getattr(self, "featurePermissionRequested", None)
        if legacy is not None:
            legacy.connect(self._deny_feature)

    def _deny_permission(self, permission) -> None:
        try:
            permission.deny()
        except Exception:
            pass
        _log(f"permission refusee ({self.service_name})")

    def _deny_feature(self, origin: QUrl, feature) -> None:
        try:
            self.setFeaturePermission(
                origin,
                feature,
                QWebEnginePage.PermissionPolicy.PermissionDeniedByUser,
            )
        except Exception:
            _log("permission refusee (echec du refus explicite)\n" + traceback.format_exc())
        _log(f"permission refusee ({self.service_name}) : {origin.toString()[:120]}")

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        try:
            if not is_main_frame:
                return True  # sous-ressources, iframes de connexion tierce
            if url.scheme() in ("about", ""):
                return True
            if _host_allowed(url.host(), self.allowed_hosts):
                return True
            target = url.toString()[:200]
            _log(f"navigation bloquee ({self.service_name}) : {target}")
            if url.scheme() in ("http", "https"):
                QDesktopServices.openUrl(url)
            return False
        except Exception:
            _log("acceptNavigationRequest en erreur\n" + traceback.format_exc())
            return False

    def createWindow(self, window_type):  # noqa: N802
        """Liens target=_blank et popups (SSO) : chargés dans la colonne.

        Sans handler, Qt n'ouvre rien et la connexion SSO reste muette ; en
        renvoyant cette page, la navigation repasse par la liste blanche.
        """
        return self



class Column(QWidget):
    """Une colonne : en-tête + vue web avec sa session persistante."""

    def __init__(self, service: dict, width: int, zoom: float, parent=None):
        super().__init__(parent)
        self.service = service
        self.name = service["name"]
        self.setFixedWidth(width)

        try:
            _secure_dir(PROFILES)
            profile_dir = PROFILES / profile_slug(self.name)
            _secure_dir(profile_dir)
        except OSError as exc:
            # dossier en lecture seule : session volatile, l'app reste utilisable
            _log(f"profil persistant impossible dans {PROFILES} ({exc}) : session volatile")
            profile_dir = Path(tempfile.mkdtemp(prefix="socialwall-profile-"))
            os.chmod(profile_dir, 0o700)

        profile = QWebEngineProfile(self.name, self)
        profile.setPersistentStoragePath(str(profile_dir / "storage"))
        profile.setCachePath(str(profile_dir / "cache"))
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setHttpCacheMaximumSize(512 * 1024 * 1024)
        profile.setHttpUserAgent(user_agent(service.get("ua", "mobile")))

        self.view = QWebEngineView(self)
        page = ColumnPage(profile, self.view, service)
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

    available = Signal(str, str, str, str)  # tag, nom de l'archive, url, url des sommes
    up_to_date = Signal()
    unavailable = Signal(str, str)  # tag, raison
    failed = Signal(str)

    def run(self) -> None:
        try:
            rel = updater.latest_release()
            tag = _clean_tag(str(rel.get("tag_name") or ""))
            if not tag:
                self.failed.emit("Réponse GitHub sans tag de version.")
                return
            if not updater.is_newer(VERSION, tag):
                self.up_to_date.emit()
                return
            asset = updater.pick_asset(rel, BASE)
            if asset is None:
                if not updater.self_update_supported():
                    reason = (
                        "Mise à jour automatique disponible sous Windows uniquement : "
                        "mettre à jour le dépôt puis relancer run.sh."
                    )
                else:
                    reason = f"Aucune archive installable dans la release {tag}."
                _log(f"maj: {tag} disponible mais rien à installer ({reason})")
                self.unavailable.emit(tag, reason)
                return
            name, url = asset
            sums_url = updater.asset_url(rel, updater.SUMS_NAME)
            if not sums_url:
                # Sans empreinte publiée, on refuse : installer un asset non vérifié
                # revient à exécuter ce que le réseau a bien voulu servir.
                reason = f"{updater.SUMS_NAME} absent de la release {tag} : mise à jour refusée."
                _log(f"maj: {tag} disponible mais {reason}")
                self.unavailable.emit(tag, reason)
                return
            self.available.emit(tag, name, url, sums_url)
        except Exception as exc:  # réseau coupé, API limitée...
            self.failed.emit(str(exc))


class UpdateDownloader(QObject):
    """Télécharge, vérifie et prépare la nouvelle version."""

    progress = Signal(int, int)
    ready = Signal(str)  # dossier contenant le nouvel exe
    failed = Signal(str)

    def __init__(self, url: str, sums_url: str, asset_name: str):
        super().__init__()
        self.url = url
        self.sums_url = sums_url
        self.asset_name = Path(asset_name).name  # jamais de chemin dans un nom distant

    def run(self) -> None:
        tmp: Path | None = None
        try:
            tmp = Path(tempfile.mkdtemp(prefix="socialwall-dl-"))
            archive = tmp / self.asset_name
            expected = updater.fetch_sha256(self.sums_url, self.asset_name)
            updater.download(self.url, archive, lambda d, t: self.progress.emit(d, t))
            root = updater.stage(archive, expected)
            # L'archive téléchargée n'est plus utile une fois extraite et vérifiée.
            updater.cleanup([tmp])
            self.ready.emit(str(root))
        except Exception as exc:
            if tmp is not None:
                updater.cleanup([tmp])
            self.failed.emit(str(exc))


class Wall(QMainWindow):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.columns: list[Column] = []
        self.setWindowTitle("SocialWall")
        size = cfg["window"]  # validé et borné par config.normalize()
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
        self.width_spin.setRange(COLUMN_WIDTH_MIN, COLUMN_WIDTH_MAX)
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
        self.banner_label.setTextFormat(Qt.TextFormat.PlainText)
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

        self.hint.setText("")
        self._new_root: str | None = None
        self._pending_version: str = ""
        self._config_warning = False
        self._refresh_hint()
        QTimer.singleShot(4000, lambda: self.check_updates(silent=True))

    def _refresh_hint(self) -> None:
        """Une seule étiquette, toujours composée des mêmes informations."""
        self.hint.setText(
            f"{len(self.columns)} colonnes · {self.cfg['column_width']} px · "
            f"zoom {int(self.cfg['zoom'] * 100)} % · v{VERSION} · Ctrl+R pour recharger"
        )

    # ---------------------------------------------------------------- mises à jour

    def check_updates(self, silent: bool = True) -> None:
        self._checker = UpdateChecker()
        self._checker.available.connect(self._on_update_available)
        self._checker.up_to_date.connect(
            lambda: None
            if silent
            else _message(
                self,
                QMessageBox.Icon.Information,
                "Mises à jour",
                f"Vous êtes à jour (v{VERSION}).",
            )
        )
        self._checker.unavailable.connect(
            lambda tag, reason: self._on_update_unavailable(tag, reason, silent)
        )
        self._checker.failed.connect(
            lambda m: self._on_update_failed_check(m, silent)
        )
        threading.Thread(target=self._checker.run, daemon=True).start()

    def _on_update_failed_check(self, msg: str, silent: bool) -> None:
        _log(f"maj: verification impossible ({msg})")
        if not silent:
            _message(
                self,
                QMessageBox.Icon.Warning,
                "Mises à jour",
                f"Vérification impossible :\n{msg}",
            )

    def _on_update_available(self, tag: str, asset_name: str, url: str, sums_url: str) -> None:
        self._pending_version = _clean_tag(tag)
        self._update_url = url
        self._update_sums_url = sums_url
        self._update_asset_name = asset_name
        self.banner_label.setText(
            f"Version {self._pending_version} disponible (vous avez la v{VERSION})."
        )
        self.banner_btn.setEnabled(True)
        self.banner_btn.setText("Mettre à jour")
        try:
            self.banner_btn.clicked.disconnect()
        except RuntimeError:
            pass
        self.banner_btn.clicked.connect(self.start_update)
        self.banner.setVisible(True)

    def _on_update_unavailable(self, tag: str, reason: str, silent: bool) -> None:
        """Une version existe mais rien d'installable : on le dit, on ne ment pas."""
        tag = _clean_tag(tag)
        self._pending_version = tag
        self.banner_label.setText(f"Version {tag} disponible. {reason}")
        self.banner_btn.setText("Voir la release")
        self.banner_btn.setEnabled(True)
        try:
            self.banner_btn.clicked.disconnect()
        except RuntimeError:
            pass
        self.banner_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(updater.RELEASES_PAGE))
        )
        self.banner.setVisible(True)
        if not silent:
            _message(self, QMessageBox.Icon.Information, "Mises à jour", f"Version {tag} : {reason}")

    def start_update(self) -> None:
        url = getattr(self, "_update_url", "")
        sums_url = getattr(self, "_update_sums_url", "")
        asset_name = getattr(self, "_update_asset_name", "")
        if not url or not sums_url or not asset_name:
            return
        self.banner_btn.setEnabled(False)
        self.banner_btn.setText("Téléchargement…")
        self._downloader = UpdateDownloader(url, sums_url, asset_name)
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
        _log(f"maj: echec du telechargement ({msg})")
        _message(self, QMessageBox.Icon.Warning, "Mise à jour", f"Échec du téléchargement :\n{msg}")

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
        _message(
            self,
            QMessageBox.Icon.Information,
            "Mise à jour",
            "Téléchargement terminé et archive vérifiée (SHA256).\n\n"
            "Cliquez sur « Redémarrer » : l'application va se fermer, remplacer ses fichiers "
            "puis se relancer. Vos colonnes, vos sessions et config.json sont conservés.",
        )

    def restart_with_update(self) -> None:
        if not self._new_root:
            return
        if not updater.self_update_supported():
            # Ceinture et bretelles : sur Linux, apply() écraserait l'installation
            # Python avec un build Windows (constat de la revue v1.1.3).
            _message(
                self,
                QMessageBox.Icon.Information,
                "Mise à jour",
                "La mise à jour automatique n'est disponible que sous Windows.\n"
                "Ici, mettez à jour le dépôt puis relancez run.sh.",
            )
            return
        try:
            updater.apply(Path(self._new_root), BASE, os.getpid())
        except Exception as exc:
            _log(f"maj: installation impossible ({exc})")
            _message(self, QMessageBox.Icon.Critical, "Mise à jour", f"Installation impossible :\n{exc}")
            self.banner_btn.setText("Réessayer")
            try:
                self.banner_btn.clicked.disconnect()
            except RuntimeError:
                pass
            self.banner_btn.clicked.connect(self.start_update)
            return
        QApplication.quit()

    def add_column(self, service: dict):
        width = max(COLUMN_WIDTH_MIN, min(COLUMN_WIDTH_MAX, int(self.cfg["column_width"])))
        col = Column(service, width, self.cfg["zoom"], self)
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
        self._refresh_hint()
        self.save_config()

    def set_column_width(self, value: int) -> None:
        value = int(value)
        self.cfg["column_width"] = value
        for c in self.columns:
            c.setFixedWidth(value)
        self._refresh_hint()
        self.save_config()

    def fit_columns(self) -> None:
        """Calcule la largeur pour que toutes les colonnes tiennent dans la fenêtre."""
        if not self.columns:
            return
        n = len(self.columns)
        avail = self.scroll.viewport().width() - 12 - 6 * (n - 1)
        w = max(COLUMN_WIDTH_MIN, min(COLUMN_WIDTH_MAX, avail // n))
        self.width_spin.blockSignals(True)
        self.width_spin.setValue(w)
        self.width_spin.blockSignals(False)
        self.set_column_width(w)

    def save_config(self):
        self.cfg["window"] = [self.width(), self.height()]
        if not write_config(CONFIG, self.cfg, _log) and not self._config_warning:
            # L'utilisateur doit apprendre qu'il perd ses préférences, une fois.
            self._config_warning = True
            self.hint.setText(f"⚠ {CONFIG.name} non enregistrée (dossier en lecture seule ?)")

    def closeEvent(self, event):  # noqa: N802
        self.save_config()
        for c in self.columns:
            try:
                c.view.stop()
                c.view.setPage(None)
            except (RuntimeError, TypeError):
                pass  # moteur déjà détruit : rien à libérer
        super().closeEvent(event)


def selftest(seconds: int, out: Path) -> int:
    _log("selftest: demarrage")
    app = QApplication(sys.argv)
    _log("selftest: QApplication cree")
    win = Wall(load_config(CONFIG, _log))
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
    # Une capture vide (rendu GPU noir) ne vaut pas un succès.
    return 0 if out.exists() and out.stat().st_size > 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Mur de réseaux sociaux en colonnes.")
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="ouvre la fenêtre, prend une capture puis quitte",
    )
    parser.add_argument(
        "--seconds", type=int, default=12, help="durée du selftest avant capture (défaut : 12)"
    )
    parser.add_argument(
        "--out", type=Path, default=BASE / "capture-socialwall.png", help="fichier de capture"
    )
    args = parser.parse_args()
    if args.selftest:
        return selftest(args.seconds, args.out)

    _log("demarrage")
    app = QApplication(sys.argv)
    win = Wall(load_config(CONFIG, _log))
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
