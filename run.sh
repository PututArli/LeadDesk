#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$(pwd)/src:${PYTHONPATH:-}"

if [ -x ".venv/bin/python" ]; then
  if ! .venv/bin/python -c "import fastapi, uvicorn, sqlmodel, httpx, openpyxl, bs4, dns" >/dev/null 2>&1; then
    echo "[LeadDesk] Memperbaiki environment .venv untuk perangkat ini..."
    rm -rf .venv
  fi
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[LeadDesk] Menyiapkan virtual environment Python pertama kali..."
  if ! command -v python3 >/dev/null 2>&1; then
    echo "[LeadDesk] Python 3.11+ belum terpasang. Pasang lewat https://www.python.org/downloads/ lalu jalankan ./run.sh lagi."
    exit 1
  fi
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e .
fi

echo "[LeadDesk] Menjalankan server lokal (tekan Ctrl+C untuk berhenti)..."
exec .venv/bin/python -m leaddesk "$@"
