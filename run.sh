#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=".venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"

# Chromium refuse sa sandbox quand il tourne en root. La désactiver est acceptable
# pour un auto-test local sans affichage, pas pour un usage normal : l'app affiche
# des pages distantes arbitraires et une faille du moteur s'exécuterait alors avec
# les droits de root (revue v1.1.3). On refuse donc de démarrer en root.
if [ "$(id -u)" = "0" ]; then
  case " $* " in
    *" --selftest "*)
      export QTWEBENGINE_CHROMIUM_FLAGS="${QTWEBENGINE_CHROMIUM_FLAGS:-} --no-sandbox"
      ;;
    *)
      echo "SocialWall refuse de tourner en root : Chromium serait lancé sans sandbox" >&2
      echo "sur des pages distantes. Lance-le avec un compte utilisateur normal, ou" >&2
      echo "utilise --selftest pour un test sans affichage (CI)." >&2
      exit 1
      ;;
  esac
fi

exec "$PY" socialwall.py "$@"
