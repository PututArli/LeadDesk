#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$(pwd)/src:${PYTHONPATH:-}"

if [ ! -x ".venv/bin/python" ]; then
  echo "[LeadDesk] Menyiapkan virtual environment Python pertama kali..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e ".[dev]"
fi

echo "[LeadDesk] Menjalankan server lokal di http://127.0.0.1:8000 ..."
exec .venv/bin/python -m leaddesk "$@"
