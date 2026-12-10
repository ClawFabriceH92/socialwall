"""Mise à jour depuis les releases GitHub.

- Vérifie la dernière release du dépôt.
- Sur Windows : télécharge l'archive, vérifie son SHA256 contre le
  `SHA256SUMS.txt` publié, l'extrait dans un dossier temporaire.
- Un script détaché attend la fermeture de l'app, recopie la nouvelle version
  par-dessus l'ancienne (config.json et profiles/ sont préservés), puis relance.

Hors Windows, aucune installation n'est tentée : l'archive publiée est un build
Windows, la copier sur une installation Python ne peut que la casser (voir
`self_update_supported`).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

REPO = "ClawFabriceH92/socialwall"
ASSET_NAME = "SocialWall-Windows.zip"
PORTABLE_ASSET_NAME = "SocialWall-portable.zip"
SUMS_NAME = "SHA256SUMS.txt"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"

# Bornes de sécurité : une archive piégée ne doit pas remplir le disque.
MAX_DOWNLOAD_BYTES = 700 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 20000
SUMS_MAX_BYTES = 64 * 1024

# Les URL d'assets viennent de l'API GitHub : on n'accepte pas un autre hôte,
# même si la réponse était altérée.
ALLOWED_DOWNLOAD_HOSTS = (
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
)


def self_update_supported() -> bool:
    """Seul le build Windows peut s'installer lui-même."""
    return sys.platform.startswith("win")


def _get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "SocialWall-Updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _host_allowed(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_DOWNLOAD_HOSTS)


def _check_download_url(url: str) -> str:
    parts = urlsplit(url or "")
    if parts.scheme != "https" or not parts.hostname or not _host_allowed(parts.hostname):
        raise RuntimeError(f"URL de téléchargement refusée : {url!r}")
    return url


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


def asset_url(release: dict, name: str) -> str | None:
    for a in release.get("assets") or []:
        if a.get("name") == name:
            return a.get("browser_download_url")
    return None


def pick_asset(release: dict, base: Path) -> tuple[str, str] | None:
    """(nom, url) de l'archive installable sur cette plateforme, ou None.

    Hors Windows il n'existe pas d'archive : mieux vaut ne rien proposer que
    télécharger 258 Mo de binaires Windows pour les copier dans une installation
    Python (comportement de la v1.1.3).
    """
    if not self_update_supported():
        return None
    name = PORTABLE_ASSET_NAME if (base / "portable.marker").exists() else ASSET_NAME
    url = asset_url(release, name)
    if not url:
        return None
    return name, url


def parse_sums(text: str, name: str) -> str | None:
    """Extrait l'empreinte de `name` depuis un SHA256SUMS.txt (`sha  nom`)."""
    wanted = name.strip()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not match:
            continue
        if match.group(2).strip() == wanted:
            return match.group(1).lower()
    return None


def fetch_sha256(sums_url: str, asset_name: str, timeout: int = 20) -> str:
    """Télécharge SHA256SUMS.txt et retourne l'empreinte attendue de l'archive."""
    _check_download_url(sums_url)
    req = urllib.request.Request(sums_url, headers={"User-Agent": "SocialWall-Updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(SUMS_MAX_BYTES + 1)
    if len(raw) > SUMS_MAX_BYTES:
        raise RuntimeError("SHA256SUMS.txt anormalement volumineux")
    expected = parse_sums(raw.decode("utf-8", "replace"), asset_name)
    if not expected:
        raise RuntimeError(
            f"Empreinte SHA256 absente de SHA256SUMS.txt pour {asset_name} : "
            "mise à jour refusée."
        )
    return expected


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str) -> None:
    """Refuse l'archive si son empreinte ne correspond pas à celle publiée."""
    actual = sha256_file(path)
    if not hmac.compare_digest(actual.lower(), (expected or "").lower()):
        raise RuntimeError(
            f"SHA256 de l'archive incorrect (attendu {expected[:12]}…, obtenu {actual[:12]}…) : "
            "mise à jour refusée."
        )


def download(url: str, dest: Path, progress=None, max_bytes: int = MAX_DOWNLOAD_BYTES) -> Path:
    _check_download_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "SocialWall-Updater"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        if total > max_bytes:
            raise RuntimeError(f"Archive annoncée trop volumineuse ({total} octets)")
        done = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            done += len(chunk)
            if done > max_bytes:
                raise RuntimeError(f"Archive dépassant la taille maximale ({max_bytes} octets)")
            f.write(chunk)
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
    launcher = install_dir / "SocialWall.exe"
    if not launcher.exists():
        raise RuntimeError(f"Lanceur introuvable dans {install_dir} : installation annulée.")
    return launcher


def _check_archive(z: zipfile.ZipFile, max_uncompressed: int) -> None:
    infos = z.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise RuntimeError(f"Archive refusée : {len(infos)} entrées")
    total = 0
    for info in infos:
        name = info.filename
        if name.startswith("/") or ".." in Path(name).parts:
            raise RuntimeError(f"Archive refusée : chemin suspect {name!r}")
        total += max(0, info.file_size)
        if total > max_uncompressed:
            raise RuntimeError(
                f"Archive refusée : contenu décompressé supérieur à {max_uncompressed} octets"
            )


def stage(
    zip_path: Path,
    expected_sha256: str,
    max_uncompressed: int = MAX_UNCOMPRESSED_BYTES,
) -> Path:
    """Vérifie le SHA256, extrait le zip, retourne le dossier de la nouvelle version.

    L'empreinte est obligatoire : sans elle, aucun octet n'est extrait.
    """
    verify_sha256(zip_path, expected_sha256)
    staging = Path(tempfile.mkdtemp(prefix="socialwall-update-"))
    try:
        with zipfile.ZipFile(zip_path) as z:
            _check_archive(z, max_uncompressed)
            z.extractall(staging)
        root = _source_root(staging)
        # Même condition que le lanceur : sans SocialWall.exe, l'installation
        # remplacerait l'app par une archive qui ne redémarre pas.
        if not (root / "SocialWall.exe").exists():
            raise RuntimeError("Archive inattendue : SocialWall.exe absent.")
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return root


# Le script reçoit ses chemins en arguments (%~1..%~4) : aucune interpolation de
# chemin dans du code batch, donc pas d'injection par un « & » ou un « % ».
WINDOWS_SCRIPT = """@echo off
timeout /t 2 /nobreak >nul
taskkill /PID %~1 /F >nul 2>&1
timeout /t 2 /nobreak >nul
xcopy "%~2\\*" "%~3\\" /E /Y /I /Q >nul
if errorlevel 1 exit /b 1
if not exist "%~4" exit /b 1
start "" "%~4"
rmdir /S /Q "%~2" >nul 2>&1
del "%~f0"
exit /b 0
"""


def _write_private_script(suffix: str, text: str, encoding: str = "utf-8") -> Path:
    """Écrit le script dans un dossier 0700 avec un nom imprévisible (CWE-377)."""
    directory = Path(tempfile.mkdtemp(prefix="socialwall-update-"))
    try:
        os.chmod(directory, 0o700)
        fd, raw_path = tempfile.mkstemp(dir=directory, prefix="run-", suffix=suffix)
        with os.fdopen(fd, "w", encoding=encoding, errors="replace") as f:
            f.write(text)
        return Path(raw_path)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def apply_windows(new_root: Path, install_dir: Path, pid: int) -> None:
    launcher = _launcher(install_dir)
    script = _write_private_script(".cmd", WINDOWS_SCRIPT, encoding="cp1252")
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        ["cmd", "/c", "call", str(script), str(pid), str(new_root), str(install_dir), str(launcher)],
        creationflags=flags,
        close_fds=True,
    )


def apply(new_root: Path, install_dir: Path, pid: int | None = None) -> None:
    if not self_update_supported():
        raise RuntimeError(
            "La mise à jour automatique n'est disponible que sous Windows ; "
            "sur cette plateforme, mettez à jour le dépôt puis relancez run.sh."
        )
    apply_windows(new_root, install_dir, pid or os.getpid())


def cleanup(paths: list[Path]) -> None:
    for p in paths:
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        except OSError:
            pass
