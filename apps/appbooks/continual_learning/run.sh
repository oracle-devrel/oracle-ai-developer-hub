#!/usr/bin/env bash
# Start the appbook: three agents, one desk.
#   Python: $PYTHON if set, else .venv/bin/python in this folder if it exists, else python3.
#   HOST and PORT override the address (default 127.0.0.1:8745).
# It starts Oracle AI Database Free in Docker itself when the database is not answering.
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-}"
if [ -z "${PY}" ]; then
  if [ -x .venv/bin/python ]; then PY=".venv/bin/python"; else PY="python3"; fi
fi
if ! "$PY" -c 'import fastapi, uvicorn, sse_starlette, oracledb, openai, oracleagentmemory' 2>/dev/null; then
  echo "Some packages are missing for ${PY}. Install them, then run this again:"
  echo "  ${PY} -m pip install -r $(pwd)/requirements.txt"
  exit 1
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8745}"
echo "Continual learning in token space: appbook on http://${HOST}:${PORT}  (python: ${PY})"
exec "$PY" -m uvicorn main:app --app-dir backend --host "${HOST}" --port "${PORT}" "$@"
