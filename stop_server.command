#!/bin/sh
PORT_FILE="/tmp/latex_compare.port"
PIDS="$(/usr/sbin/lsof -iTCP:8765-8785 -sTCP:LISTEN -t 2>/dev/null | sort -u || true)"
rm -f "$PORT_FILE"
if [ -n "$PIDS" ]; then
  kill $PIDS 2>/dev/null || true
  echo "Stopped LaTeX CompaReTool server process(es): $PIDS"
else
  echo "No LaTeX CompaReTool server is currently running on ports 8765-8785."
fi
