#!/bin/sh
PORT=8765
PIDS="$(/usr/sbin/lsof -iTCP:$PORT -sTCP:LISTEN -t 2>/dev/null || true)"
if [ -n "$PIDS" ]; then
  kill $PIDS
  echo "Stopped LaTeX CompaReTool server on port $PORT (PID: $PIDS)."
else
  echo "No LaTeX CompaReTool server is currently running on port $PORT."
fi
