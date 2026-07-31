#!/bin/bash
# Start the API Bridge server with watchdog auto-restart
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Keep the daemon independent of an interactive shell PATH. Deployments can
# override either value before invoking this script.
export HERMES_AGENT_CMD="${HERMES_AGENT_CMD:-$HOME/.local/bin/hermes}"
export MARKET_REPORT_TIMEOUT_SECONDS="${MARKET_REPORT_TIMEOUT_SECONDS:-240}"

echo "Starting Hermes/PicoClaw API Bridge (with auto-restart watchdog)"
echo "   - Health: GET  http://localhost:${API_BRIDGE_PORT:-8765}/health"
echo "   - Tasks:  GET  http://localhost:${API_BRIDGE_PORT:-8765}/tasks"
echo "   - Run:    POST http://localhost:${API_BRIDGE_PORT:-8765}/task"
echo ""

exec bash daemon.sh
