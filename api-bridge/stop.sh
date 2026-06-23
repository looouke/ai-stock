#!/bin/bash
# Stop API Bridge daemon and server
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOCK_FILE="$SCRIPT_DIR/.daemon.lock"
PID_FILE="$SCRIPT_DIR/.daemon.pid"
PORT="${API_BRIDGE_PORT:-8765}"
LOG_FILE="$SCRIPT_DIR/.daemon.log"

STOPPED=0

# ── Kill watchdog daemon ──────────────────────────────────
if [ -f "$LOCK_FILE" ]; then
    LOCK_PID=$(cat "$LOCK_FILE" 2>/dev/null)
    if [ -n "$LOCK_PID" ] && kill -0 "$LOCK_PID" 2>/dev/null; then
        echo "🛑 Stopping daemon (PID $LOCK_PID)..."
        kill "$LOCK_PID" 2>/dev/null
        sleep 1
        # Force kill if still alive
        kill -9 "$LOCK_PID" 2>/dev/null || true
        STOPPED=1
    fi
    rm -f "$LOCK_FILE"
fi

# ── Kill server process ──────────────────────────────────
if [ -f "$PID_FILE" ]; then
    SVR_PID=$(cat "$PID_FILE" 2>/dev/null)
    if [ -n "$SVR_PID" ] && kill -0 "$SVR_PID" 2>/dev/null; then
        echo "🛑 Stopping server (PID $SVR_PID)..."
        kill "$SVR_PID" 2>/dev/null
        sleep 1
        kill -9 "$SVR_PID" 2>/dev/null || true
        STOPPED=1
    fi
    rm -f "$PID_FILE"
fi

# ── Kill any remaining server on the port ─────────────────
REMAIN=$(fuser $PORT/tcp 2>/dev/null | tr -d ' ' | head -1 || true)
if [ -n "$REMAIN" ] && [ "$REMAIN" != "$$" ]; then
    echo "🧹 Cleaning up leftover process on port $PORT (PID $REMAIN)"
    kill -9 $REMAIN 2>/dev/null || true
    STOPPED=1
fi

if [ "$STOPPED" -eq 1 ]; then
    echo "[$(date '+%H:%M:%S')] ✅ API Bridge stopped" | tee -a "$LOG_FILE"
else
    echo "ℹ️  API Bridge was not running"
fi
