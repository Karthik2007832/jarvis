#!/bin/sh
set -e

PORT="${PORT:-8000}"
export APP_PORT="$PORT"
export AGENTRING_VOICE_NAME="${AGENTRING_VOICE_NAME:-Aoede}"

# Start JARVIS FastAPI + APScheduler in the background first so /mcp is ready
uvicorn backend.app:app --host 0.0.0.0 --port "$PORT" &
UVICORN_PID=$!

# Wait briefly for /health before starting agentring serve --ai with /mcp tools
i=0
while [ "$i" -lt 20 ]; do
  if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT}/health', timeout=2)" >/dev/null 2>&1; then
    break
  fi
  i=$((i + 1))
  sleep 1
done

# Start AgentRing AI daemon in the background (reconnects automatically)
(
  while true; do
    echo "[cloud] Starting agentring serve --ai (voice=${AGENTRING_VOICE_NAME})..."
    agentring serve --ai \
      --voice "${AGENTRING_VOICE_NAME}" \
      --mcp "http://127.0.0.1:${PORT}/mcp" \
      --tools "create_task,get_tasks,reschedule_task,complete_task,delete_task,cancel_task" \
      --instructions "@/app/deploy/jarvis_persona.txt" || true
    echo "[cloud] agentring serve exited; restarting in 3s..."
    sleep 3
  done
) &

wait "$UVICORN_PID"
