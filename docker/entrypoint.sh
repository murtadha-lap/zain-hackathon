#!/usr/bin/env bash
# Starts the two processes of the image and stops the container when either of them exits,
# so the restart policy brings both back together.
set -euo pipefail

log() { echo "[entrypoint] $*"; }

if [ -z "${DATABASE_URL:-}" ] && [ -z "${POSTGRES_HOST:-}" ]; then
  export DATABASE_URL="sqlite:////data/zsp.db"
  log "no DATABASE_URL or POSTGRES_HOST: using SQLite in /data (fine for a quick look, use PostgreSQL in production)"
fi

api_pid=""
web_pid=""
stopping=0

stop() {
  stopping=1
  [ -n "$api_pid" ] && kill -TERM "$api_pid" 2>/dev/null || true
  [ -n "$web_pid" ] && kill -TERM "$web_pid" 2>/dev/null || true
}
trap stop TERM INT

# ---- backend: waits for the database, creates the tables and seeds, then serves on localhost only
cd /app/backend
uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-server-header \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 &
api_pid=$!

# The UI is useless without the API: start it once the API answers.
ready=0
for _ in $(seq 1 150); do
  if ! kill -0 "$api_pid" 2>/dev/null; then
    set +e
    wait "$api_pid"
    code=$?
    log "the backend stopped during startup (exit $code)"
    exit "$code"
  fi
  if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)" 2>/dev/null; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" != 1 ]; then
  log "the backend did not answer in time"
  stop
  exit 1
fi

# ---- frontend
cd /app/web
HOSTNAME=0.0.0.0 PORT="${PORT:-3000}" node server.js &
web_pid=$!
log "backend on 127.0.0.1:8000, UI on 0.0.0.0:${PORT:-3000}"

set +e
wait -n "$api_pid" "$web_pid"
code=$?
if [ "$stopping" = 1 ]; then
  code=0
else
  log "a process exited (code $code): stopping the container"
fi
stop
wait
exit "$code"
