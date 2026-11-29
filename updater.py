"""Mise à jour depuis les releases GitHub.

- Vérifie la dernière release du dépôt.
- Télécharge le zip Windows, l'extrait dans un dossier temporaire.
- Sur Windows, un script détaché attend la fermeture de l'app, recopie la nouvelle version
  par-dessus l'ancienne (config.json et profiles/ sont préservés), puis relance.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = "ClawFabriceH92/socialwall"
ASSET_NAME = "SocialWall-Windows.zip"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"


def _get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "SocialWall-Updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def latest_release() -> dict:
    return json.loads(_get(API_LATEST).decode("utf-8"))


def _version_tuple(v: str) -> tuple[int, int, int]:
    v = (v or "").strip().lstrip("vV")
    parts: list[int] = []
    for p in v.split(".")[:3]:
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)  # type: ignore[return-value]


def is_newer(current: str, tag: str) -> bool:
    return _version_tuple(tag) > _version_tuple(current)


def asset_url(release: dict, name: str = ASSET_NAME) -> str | None:
    for a in release.get("assets") or []:
        if a.get("name") == name:
            return a.get("browser_download_url")
    return None


def pick_asset_url(release: dict, base: Path) -> str | None:
    """Version portable (Python embarqué) ou exécutable PyInstaller."""
    name = "SocialWall-portable.zip" if (base / "portable.marker").exists() else ASSET_NAME
    return asset_url(release, name)


def download(url: str, dest: Path, progress=None) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": "SocialWall-Updater"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return dest


def _source_root(staging: Path) -> Path:
    """Le zip contient soit SocialWall/*, soit directement les fichiers."""
    nested = staging / "SocialWall"
    if (nested / "SocialWall.exe").exists():
        return nested
    return staging


def _launcher(install_dir: Path) -> Path:
    vbs = install_dir / "SocialWall.vbs"
    if vbs.exists():
        return vbs
    return install_dir / "SocialWall.exe"


def stage(zip_path: Path) -> Path:
    """Extrait le zip et retourne le dossier contenant la nouvelle version."""
    staging = Path(tempfile.mkdtemp(prefix="socialwall-update-"))
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(staging)
    root = _source_root(staging)
    if not (root / "SocialWall.exe").exists() and not (root / "socialwall.py").exists():
        raise RuntimeError("Archive inattendue : ni SocialWall.exe ni socialwall.py.")
    return root


WINDOWS_SCRIPT = """@echo off
timeout /t 2 /nobreak >nul
taskkill /PID {pid} /F >nul 2>&1
timeout /t 2 /nobreak >nul
xcopy "{src}\\*" "{dst}\\" /E /Y /I /Q >nul
start "" "{launcher}"
del "%~f0"
"""


def apply_windows(new_root: Path, install_dir: Path, pid: int) -> None:
    script = Path(tempfile.gettempdir()) / "socialwall-update.cmd"
    script.write_text(
        WINDOWS_SCRIPT.format(
            pid=pid, src=new_root, dst=install_dir, launcher=_launcher(install_dir)
        ),
        encoding="cp1252",
        errors="replace",
    )
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(["cmd", "/c", str(script)], creationflags=flags, close_fds=True)


def apply_linux(new_root: Path, install_dir: Path) -> None:
    script = Path(tempfile.gettempdir()) / "socialwall-update.sh"
    script.write_text(
        "#!/bin/sh\n"
        "sleep 2\n"
        f"cp -a '{new_root}/.' '{install_dir}/'\n"
        f"nohup '{install_dir}/run.sh' >/dev/null 2>&1 &\n"
        'rm -f "$0"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    subprocess.Popen(["/bin/sh", str(script)], start_new_session=True, close_fds=True)


def apply(new_root: Path, install_dir: Path, pid: int | None = None) -> None:
    if sys.platform.startswith("win"):
        apply_windows(new_root, install_dir, pid or os.getpid())
    else:
        apply_linux(new_root, install_dir)


def cleanup(paths: list[Path]) -> None:
    for p in paths:
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        except OSError:
            pass
