#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "======================================"
echo "  Rydex Demo"
echo "======================================"

# Create venv if it doesn't exist
if [ ! -d ".venv" ]; then
  echo "→ Creating virtual environment…"
  python3 -m venv .venv
fi

# Activate
source .venv/bin/activate

# Install dependencies
echo "→ Installing dependencies…"
pip install -q -r requirements.txt

echo ""
echo "✅ Starting server at http://localhost:8000"
echo "   Press Ctrl+C to stop."
echo ""

python main.py
