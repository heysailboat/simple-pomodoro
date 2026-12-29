#!/usr/bin/env bash
# Build "Pomodoro Sequence.app" into macos/dist/.
#
#   ./build_app.sh               fast "alias" build: the .app points at the files in this folder and at
#                                .venv's Python. Perfect for daily use on this Mac; don't move/delete
#                                this folder or .venv afterwards.
#   ./build_app.sh --standalone  self-contained, relocatable bundle (slower; needs a Python that py2app
#                                supports, e.g. Homebrew or python.org rather than Apple's built-in one).
#
# Creates .venv and installs what's needed by itself. py2app ad-hoc signs the result on Apple Silicon.
set -euo pipefail
cd "$(dirname "$0")"

case "${1:-}" in
  "")           MODE=(-A) ;;
  --standalone) MODE=() ;;
  *)            echo "usage: ./build_app.sh [--standalone]" >&2; exit 2 ;;
esac

if [[ -n "${VIRTUAL_ENV:-}" ]]; then
  PY="$VIRTUAL_ENV/bin/python3"
else
  [[ -x .venv/bin/python3 ]] || { echo "→ creating .venv…"; python3 -m venv .venv; }
  PY="$PWD/.venv/bin/python3"
fi

echo "→ checking dependencies…"
"$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt -r requirements-build.txt

echo "→ building…"
rm -rf build dist
"$PY" setup.py py2app ${MODE[@]+"${MODE[@]}"}

echo
echo "Built: $PWD/dist/Pomodoro Sequence.app"
echo "Next: drag it into /Applications, open it once, then allow notifications when macOS asks."
