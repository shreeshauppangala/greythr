#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_EXEC="$SCRIPT_DIR/.venv/bin/python3"

if [ ! -f "$PYTHON_EXEC" ]; then
    echo "Virtual environment not found. Please set up the environment first."
    exit 1
fi

case "$1" in
    in|out|status|login)
        "$PYTHON_EXEC" "$SCRIPT_DIR/swipe.py" "$@"
        ;;
    schedule)
        shift
        "$PYTHON_EXEC" "$SCRIPT_DIR/schedule.py" "$@"
        ;;
    test-email|test-mobile)
        shift
        "$PYTHON_EXEC" "$SCRIPT_DIR/notifier.py" "$@"
        ;;
    *)
        echo "Usage: ./run.sh {in|out|status|login|schedule} [options]"
        echo ""
        echo "Commands:"
        echo "  ./run.sh in             Record Sign In (Swipe In)"
        echo "  ./run.sh out            Record Sign Out (Swipe Out)"
        echo "  ./run.sh status         Check current attendance status"
        echo "  ./run.sh login          Test credentials & cache session"
        echo "  ./run.sh schedule [cmd] Manage macOS automatic scheduler"
        echo ""
        echo "Options:"
        echo "  --no-delay              Skip random jitter delay"
        echo "  --force                 Bypass already-signed-in/out check"
        echo "  --visible               Run browser in visible window"
        exit 1
        ;;
esac
