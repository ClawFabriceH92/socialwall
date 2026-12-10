"""Chargement et validation de `config.json`.

Ce module ne dépend pas de Qt : il est testable sans moteur Chromium.
`config.json` est un fichier que le README invite à éditer à la main : toute
entrée invalide est ignorée avec un message plutôt que de faire planter
l'application au démarrage.
"""
from __future__ import annotations

import json
import math
import os
from copy import deepcopy
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

COLUMN_WIDTH_MIN, COLUMN_WIDTH_MAX = 220, 900
ZOOM_MIN, ZOOM_MAX = 0.5, 1.5
LOAD_DELAY_MIN, LOAD_DELAY_MAX = 0, 5000
WINDOW_MIN = (600, 400)
WINDOW_MAX = (10000, 10000)
UA_VALUES = ("mobile", "desktop")

DEFAULT_CONFIG = {
    "column_width": 400,
    "zoom": 0.9,
    "load_delay_ms": 900,
    # Taille par défaut de la fenêtre ; ensuite remplacée par la taille réelle.
    "window": [1400, 980],
    "services": [
        {"name": "LinkedIn", "url": "https://www.linkedin.com/messaging/", "ua": "mobile", "on": True},
        {"name": "Instagram", "url": "https://www.instagram.com/direct/inbox/", "ua": "mobile", "on": True,
         "allowed_hosts": ["facebook.com"]},
        {"name": "X", "url": "https://x.com/messages", "ua": "mobile", "on": True,
         "allowed_hosts": ["twitter.com"]},
        {"name": "Facebook", "url": "https://www.facebook.com/messages/", "ua": "mobile", "on": True},
        {"name": "Slack", "url": "https://app.slack.com/client", "ua": "desktop", "on": True,
         "allowed_hosts": ["slack.com"]},
        {"name": "WhatsApp", "url": "https://web.whatsapp.com/", "ua": "desktop", "on": False,
         "allowed_hosts": ["whatsapp.com"]},
        {"name": "Gmail", "url": "https://mail.google.com/", "ua": "mobile", "on": False,
         "allowed_hosts": ["google.com"]},
    ],
}

Logger = Callable[[str], None]


def _no_log(_msg: str) -> None:
    pass


def profile_slug(name: str) -> str:
    """Nom du dossier de session : doit rester unique pour deux colonnes."""
    return name.strip().lower().replace(" ", "-")


def _bounded_int(value, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < low or number > high:
        return max(low, min(high, number))
    return number


def _bounded_float(value, default: float, low: float, high: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


def _valid_url(value) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if any(c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def _clean_hosts(value) -> list[str]:
    if not isinstance(value, list):
        return []
    hosts: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            host = item.strip().lower().strip(".")
            if host and "/" not in host:
                hosts.append(host)
    return sorted(set(hosts))


def _clean_service(raw, index: int, log: Logger) -> dict | None:
    if not isinstance(raw, dict):
        log(f"config : service #{index + 1} ignoré (objet attendu, reçu {type(raw).__name__})")
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        log(f"config : service #{index + 1} ignoré (nom manquant)")
        return None
    name = name.strip()
    if len(name) > 40:
        log(f"config : nom de service tronqué à 40 caractères ({name[:40]!r})")
        name = name[:40]
    url = raw.get("url")
    if not _valid_url(url):
        log(f"config : service {name!r} ignoré (URL http(s) invalide : {url!r})")
        return None
    ua = raw.get("ua", "mobile")
    if ua not in UA_VALUES:
        log(f"config : service {name!r}, ua {ua!r} inconnu, « mobile » utilisé")
        ua = "mobile"
    on = raw.get("on", True)
    if not isinstance(on, bool):
        log(f"config : service {name!r}, « on » non booléen ({on!r}), colonne activée")
        on = True
    service = {"name": name, "url": url.strip(), "ua": ua, "on": on}
    hosts = _clean_hosts(raw.get("allowed_hosts"))
    if hosts:
        service["allowed_hosts"] = hosts
    return service


def _clean_window(value, default: list[int], log: Logger) -> list[int]:
    if isinstance(value, (list, tuple)) and len(value) == 2 and not any(
        isinstance(v, bool) for v in value
    ):
        try:
            width = int(value[0])
            height = int(value[1])
        except (TypeError, ValueError):
            pass
        else:
            return [
                max(WINDOW_MIN[0], min(WINDOW_MAX[0], width)),
                max(WINDOW_MIN[1], min(WINDOW_MAX[1], height)),
            ]
    log(f"config : « window » invalide ({value!r}), {default} utilisé")
    return list(default)


def normalize(raw, defaults: dict | None = None, log: Logger = _no_log) -> dict:
    """Valide un contenu de config et retourne une config utilisable."""
    defaults = deepcopy(DEFAULT_CONFIG if defaults is None else defaults)
    if not isinstance(raw, dict):
        log(f"config : objet JSON attendu, reçu {type(raw).__name__} — valeurs par défaut")
        raw = {}

    cfg: dict = {
        "column_width": _bounded_int(
            raw.get("column_width"),
            defaults["column_width"],
            COLUMN_WIDTH_MIN,
            COLUMN_WIDTH_MAX,
        ),
        "zoom": round(
            _bounded_float(raw.get("zoom"), defaults["zoom"], ZOOM_MIN, ZOOM_MAX), 2
        ),
        "load_delay_ms": _bounded_int(
            raw.get("load_delay_ms"),
            defaults["load_delay_ms"],
            LOAD_DELAY_MIN,
            LOAD_DELAY_MAX,
        ),
        "window": _clean_window(raw.get("window"), defaults.get("window", [1400, 980]), log),
    }
    if "column_width" in raw and cfg["column_width"] != raw["column_width"]:
        log(f"config : column_width {raw['column_width']!r} ramené à {cfg['column_width']}")
    if "zoom" in raw and cfg["zoom"] != raw["zoom"]:
        log(f"config : zoom {raw['zoom']!r} ramené à {cfg['zoom']}")

    raw_services = raw.get("services")
    if raw_services is None:
        log("config : « services » absent ou null — services par défaut utilisés")
        raw_services = defaults["services"]
    if not isinstance(raw_services, list):
        log(f"config : « services » doit être une liste, reçu {type(raw_services).__name__}")
        raw_services = defaults["services"]

    services: list[dict] = []
    seen: dict[str, str] = {}
    defaults_by_slug = {profile_slug(s["name"]): s for s in defaults["services"]}
    for index, raw_service in enumerate(raw_services):
        service = _clean_service(raw_service, index, log)
        if service is None:
            continue
        slug = profile_slug(service["name"])
        if slug in seen:
            log(
                f"config : service {service['name']!r} ignoré (déjà défini plus haut, "
                "deux colonnes partageraient la même session)"
            )
            continue
        seen[slug] = service["name"]
        # Un service connu hérite des domaines d'authentification par défaut
        # (sinon une redirection de connexion serait bloquée) sauf s'il les définit.
        if "allowed_hosts" not in service and slug in defaults_by_slug:
            inherited = defaults_by_slug[slug].get("allowed_hosts")
            if inherited:
                service["allowed_hosts"] = list(inherited)
        services.append(service)

    # Les réseaux ajoutés par une nouvelle version arrivent désactivés : réactiver
    # par défaut ressusciterait une colonne que l'utilisateur a supprimée.
    for default_service in defaults["services"]:
        if profile_slug(default_service["name"]) not in seen:
            service = dict(default_service)
            service["on"] = False
            log(f"config : nouveau service {service['name']!r} ajouté (désactivé)")
            services.append(service)

    cfg["services"] = services
    return cfg


def load_config(path: Path, log: Logger = _no_log) -> dict:
    """Lit `path`, le valide, et retombe sur les défauts si nécessaire."""
    defaults = deepcopy(DEFAULT_CONFIG)
    if not Path(path).exists():
        save_config(path, defaults, log)
        return defaults
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log(f"config : {path} illisible ({exc}) — valeurs par défaut utilisées")
        return defaults
    return normalize(raw, defaults, log)


def save_config(path: Path, cfg: dict, log: Logger = _no_log) -> bool:
    """Écrit la config de façon atomique ; retourne False en cas d'échec."""
    target = Path(path)
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except OSError as exc:
        log(f"config : écriture de {target} impossible ({exc})")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
