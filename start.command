#!/bin/sh
cd "$(dirname "$0")" || exit 1
echo "Starting LaTeX CompaReTool..."
python3 server.py
