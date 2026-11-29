#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=".venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"

# Chromium refuse sa sandbox quand il tourne en root (cas d'un serveur).
if [ "$(id -u)" = "0" ]; then
  export QTWEBENGINE_CHROMIUM_FLAGS="${QTWEBENGINE_CHROMIUM_FLAGS:-} --no-sandbox"
fi

exec "$PY" socialwall.py "$@"
