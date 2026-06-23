#!/bin/bash
# Start the API Bridge server with watchdog auto-restart
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "🚀 Starting Picoclaw API Bridge (with auto-restart watchdog)"
echo "   - Health: GET  http://localhost:${API_BRIDGE_PORT:-8765}/health"
echo "   - Tasks:  GET  http://localhost:${API_BRIDGE_PORT:-8765}/tasks"
echo "   - Run:    POST http://localhost:${API_BRIDGE_PORT:-8765}/task"
echo ""

exec bash daemon.sh
