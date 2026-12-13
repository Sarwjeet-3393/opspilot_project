#!/usr/bin/env bash
# One-time setup: Python 3.11+ virtualenv, dependencies, Playwright's Chromium, and a .env file.
# Usage: ./scripts/setup.sh          (set SKIP_BROWSER=1 to skip the Chromium download)
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
fail() { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

PYTHON_BIN="${PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  done
fi
[ -n "$PYTHON_BIN" ] || fail "Python 3.11 or newer is required (macOS: brew install python@3.11). Or set PYTHON=/path/to/python3.11."
command -v git >/dev/null 2>&1 || fail "git is required: OpsPilot patches the sandbox in isolated git worktrees."

say "Using $("$PYTHON_BIN" --version) at $(command -v "$PYTHON_BIN")"
if [ ! -x .venv/bin/python ]; then
  say "Creating virtualenv in .venv"
  "$PYTHON_BIN" -m venv .venv
fi
say "Installing dependencies"
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements-dev.txt

if [ "${SKIP_BROWSER:-0}" != "1" ]; then
  say "Installing Chromium for the browser tests (about 100 MB, cached after the first run)"
  .venv/bin/python -m playwright install chromium || echo "Warning: Chromium install failed; browser tests will be skipped."
fi

if [ ! -f .env ]; then
  cp .env.example .env
  say "Created .env from .env.example (add ANTHROPIC_API_KEY there to use Claude)"
fi

say "Done. Next steps:"
echo "   make run      # start the app at http://127.0.0.1:8000"
echo "   make test     # unit, API and browser tests"
echo "   make evals    # 24-case eval suite"
