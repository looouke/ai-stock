#!/bin/bash
# Start the API Bridge server with watchdog auto-restart
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Keep the daemon independent of an interactive shell PATH. Deployments can
# override either value before invoking this script.
if [ -z "${HERMES_AGENT_CMD:-}" ]; then
  HERMES_AGENT_CMD="$(command -v hermes 2>/dev/null || true)"
  HERMES_AGENT_CMD="${HERMES_AGENT_CMD:-$HOME/.local/bin/hermes}"
  export HERMES_AGENT_CMD
fi
# Older daemon shells may still export MARKET_REPORT_TIMEOUT_SECONDS=330.
# Use a dedicated override name so a restart reliably picks up the new budget.
export MARKET_REPORT_TIMEOUT_SECONDS="${API_BRIDGE_MARKET_REPORT_TIMEOUT_SECONDS:-600}"
export CALENDAR_COLLECT_TIMEOUT_SECONDS="${CALENDAR_COLLECT_TIMEOUT_SECONDS:-180}"

echo "Starting Hermes/PicoClaw API Bridge (with auto-restart watchdog)"
echo "   - Health: GET  http://localhost:${API_BRIDGE_PORT:-8765}/health"
echo "   - Tasks:  GET  http://localhost:${API_BRIDGE_PORT:-8765}/tasks"
echo "   - Run:    POST http://localhost:${API_BRIDGE_PORT:-8765}/task"
echo "   - Hermes: ${HERMES_AGENT_CMD}"
echo ""

exec bash daemon.sh
