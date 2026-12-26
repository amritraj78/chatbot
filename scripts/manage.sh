#!/bin/bash
set -e
cd "$(dirname "$0")/.."

# Honour $PYTHON or active/local virtualenv before falling back to python3
if [ -n "${PYTHON:-}" ]; then
    PY_BIN="$PYTHON"
elif [ -n "${VIRTUAL_ENV:-}" ] && [ -x "${VIRTUAL_ENV}/bin/python3" ]; then
    PY_BIN="${VIRTUAL_ENV}/bin/python3"
elif [ -x ".venv/bin/python3" ]; then
    PY_BIN=".venv/bin/python3"
elif [ -x "venv/bin/python3" ]; then
    PY_BIN="venv/bin/python3"
else
    PY_BIN="python3"
fi

PROC_REGEX='(^|/)python([0-9.]+)?([[:space:]]+-[^[:space:]]+)*[[:space:]]+-m[[:space:]]+nexichat([[:space:]]|$)'

if [ $# -gt 1 ]; then
    echo "❌ Too many arguments ($#). Expected at most 1 action." >&2
    echo "Usage: bash scripts/manage.sh [test|clean|check|start|status]" >&2
    exit 2
fi

ACTION="${1:-help}"

case "$ACTION" in
    test)
        echo "🧪 Running Unit Test Suite via canonical safe_check isolated gate..."
        "$PY_BIN" scripts/safe_check.py
        ;;
    clean)
        if pgrep -f "$PROC_REGEX" >/dev/null 2>&1; then
            echo "❌ Refusing to clean while nexichat is running. Stop the bot first."
            exit 1
        fi
        echo "🧹 Cleaning temporary bytecode and media cache files..."
        find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
        find . -type f -name "*.py[cod]" -delete 2>/dev/null || true
        find cache -maxdepth 1 -type f \( -name "*.tmp" -o -name "*.part" -o -name "*.mp3" -o -name "*.ogg" -o -name "*.wav" -o -name "*.webp" -o -name "*.jpg" -o -name "*.png" \) -delete 2>/dev/null || true
        touch cache/.gitkeep 2>/dev/null || true
        echo "✅ Cleanup complete!"
        ;;
    check)
        echo "🔍 Running Pre-Flight Environment & Diagnostic Validation..."
        "$PY_BIN" -c "import sys, config; from nexichat.healing.diagnostics import validate_environment; ok, err = validate_environment(config); print('✅ Environment and credentials are valid!' if ok else f'❌ Error:\n{err}'); sys.exit(0 if ok else 1)"
        ;;
    start)
        echo "🚀 Starting VIP Reaction Bot via start script..."
        PYTHON="$PY_BIN" bash start
        ;;
    status)
        echo "📊 Checking active VIP Reaction processes..."
        pgrep -fa "$PROC_REGEX" || echo "Bot process is currently not running."
        ;;
    help)
        echo "Usage: bash scripts/manage.sh [test|clean|check|start|status]"
        ;;
    *)
        echo "❌ Unknown action: $ACTION" >&2
        echo "Usage: bash scripts/manage.sh [test|clean|check|start|status]" >&2
        exit 2
        ;;
esac
