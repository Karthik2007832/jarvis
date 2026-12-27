#!/bin/sh
set -e

PORT="${PORT:-8000}"
export APP_PORT="$PORT"

# Start AgentRing AI daemon in the background (reconnects automatically)
(
  while true; do
    echo "[cloud] Starting agentring serve --ai..."
    agentring serve --ai || true
    echo "[cloud] agentring serve exited; restarting in 3s..."
    sleep 3
  done
) &

# Start JARVIS FastAPI + APScheduler in the foreground
exec uvicorn backend.app:app --host 0.0.0.0 --port "$PORT"
