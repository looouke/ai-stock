#!/bin/bash
# API Bridge Daemon — start server with watchdog auto-restart
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${API_BRIDGE_PORT:-8765}"
PID_FILE="$SCRIPT_DIR/.daemon.pid"
LOCK_FILE="$SCRIPT_DIR/.daemon.lock"
LOG_FILE="$SCRIPT_DIR/.daemon.log"
MAX_FAILS=3
CHECK_INTERVAL=5

# ── Prevent double-start ──────────────────────────────────
if [ -f "$LOCK_FILE" ]; then
    LOCK_PID=$(cat "$LOCK_FILE" 2>/dev/null)
    if kill -0 "$LOCK_PID" 2>/dev/null; then
        echo "⚠️  Daemon already running (PID $LOCK_PID)"
        exit 1
    else
        echo "🧹 Removing stale lock file"
        rm -f "$LOCK_FILE" "$PID_FILE"
    fi
fi

echo $$ > "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE" "$PID_FILE"; echo "🛑 Daemon stopped"; exit 0' INT TERM

# Also kill server process on daemon exit
cleanup_server() {
    SVR_PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
    [ -n "$SVR_PID" ] && kill "$SVR_PID" 2>/dev/null || true
    # Kill any leftover on the port
    fuser -k $PORT/tcp 2>/dev/null || true
}
trap 'cleanup_server; rm -f "$LOCK_FILE" "$PID_FILE"; echo "🛑 Daemon stopped (cleaned up)"; exit 0' EXIT

# ── Start server ──────────────────────────────────────────
start_server() {
    # Kill any leftover server on this port
    OLD_PID=$(fuser $PORT/tcp 2>/dev/null | tr -d ' ' | head -1 || true)
    if [ -n "$OLD_PID" ] && [ "$OLD_PID" != "$$" ]; then
        kill "$OLD_PID" 2>/dev/null || true
        sleep 1
    fi

    echo "[$(date '+%H:%M:%S')] 🚀 Starting server on :$PORT" | tee -a "$LOG_FILE"
    cd "$SCRIPT_DIR"
    python3 server.py >> "$LOG_FILE" 2>&1 &
    SVR_PID=$!
    echo "$SVR_PID" > "$PID_FILE"
    sleep 2
}

# ── Health check ──────────────────────────────────────────
health_check() {
    curl -sf --connect-timeout 3 --max-time 5 "http://127.0.0.1:$PORT/health" > /dev/null 2>&1
}

# ── Watchdog loop ─────────────────────────────────────────
start_server

fail_count=0
while true; do
    sleep "$CHECK_INTERVAL"

    if health_check; then
        fail_count=0
    else
        fail_count=$((fail_count + 1))
        echo "[$(date '+%H:%M:%S')] ⚠️  Health check failed ($fail_count/$MAX_FAILS)" | tee -a "$LOG_FILE"
    fi

    if [ "$fail_count" -ge "$MAX_FAILS" ]; then
        echo "[$(date '+%H:%M:%S')] 🔄 Restarting server after $MAX_FAILS consecutive failures" | tee -a "$LOG_FILE"
        SVR_PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
        [ -n "$SVR_PID" ] && kill "$SVR_PID" 2>/dev/null || true
        sleep 1
        start_server
        fail_count=0
    fi

    # Also check if server process still exists
    SVR_PID=$(cat "$PID_FILE" 2>/dev/null || echo "")
    if [ -z "$SVR_PID" ] || ! kill -0 "$SVR_PID" 2>/dev/null; then
        echo "[$(date '+%H:%M:%S')] ⚠️  Server process gone, restarting" | tee -a "$LOG_FILE"
        start_server
        fail_count=0
    fi
done
