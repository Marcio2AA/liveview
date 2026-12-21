#!/usr/bin/env bash
# Inicia o LiveView usando o ambiente virtual do projeto.
# Uso: ./run.sh [canal] [--channel canal] [--version]
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -x "$HERE/.venv/bin/python" ]]; then
    PY="$HERE/.venv/bin/python"
else
    PY="${PYTHON:-python3}"
fi

if ! command -v mpv >/dev/null 2>&1; then
    echo "[LiveView] mpv não encontrado no PATH. Instale o mpv (ex.: sudo apt install mpv)." >&2
    exit 1
fi

exec "$PY" -m liveview "$@"
