#!/bin/bash
# Builds EasyFit Pricing for macOS: dist/EasyFit Pricing.app plus a zip of it to copy to another Mac.
# The first run creates .venv and installs everything needed (internet required once).
#
#     bash packaging/build_mac.sh                 build
#     bash packaging/build_mac.sh --install       build, then copy the app into Applications
#     bash packaging/build_mac.sh --skip-tests    build without running the tests first

set -euo pipefail
cd "$(dirname "$0")/.."

INSTALL=0
TESTS=1
for arg in "$@"; do
    case "$arg" in
        --install) INSTALL=1 ;;
        --skip-tests) TESTS=0 ;;
        *) echo "Unknown option: $arg"; exit 2 ;;
    esac
done

if [ "$(uname)" != "Darwin" ]; then
    echo "This script builds the Mac app and must run on a Mac. On Windows use packaging\\build.ps1."
    exit 1
fi

# A Python 3.11+ from python.org (or Homebrew). The python3 that ships with Apple's tools is too old.
find_python() {
    for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 &&
           "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
            echo "$candidate"
            return
        fi
    done
}

if [ -d .venv ] && [ ! -x .venv/bin/python ]; then
    echo "The .venv folder here was made on another computer (probably Windows). Delete it and run this again:"
    echo "    rm -rf .venv"
    exit 1
fi

if [ ! -x .venv/bin/python ]; then
    PYTHON=$(find_python)
    if [ -z "$PYTHON" ]; then
        echo "Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/macos/ and run this again."
        exit 1
    fi
    echo "Creating .venv with $("$PYTHON" --version)"
    "$PYTHON" -m venv .venv
fi

echo "Installing requirements"
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt -r requirements-build.txt

if [ "$TESTS" = 1 ]; then
    .venv/bin/python -m pytest -q
fi

if [ ! -f packaging/easyfit.icns ]; then
    .venv/bin/python packaging/make_icon.py
fi

VERSION=$(sed -n 's/^APP_VERSION = "\(.*\)"$/\1/p' main.py)
echo "Building EasyFit Pricing $VERSION for $(uname -m)"
.venv/bin/python -m PyInstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build packaging/easyfit.spec

APP="dist/EasyFit Pricing.app"
ZIP="dist/EasyFit Pricing $VERSION (Mac $(uname -m)).zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
echo
echo "App:  $APP"
echo "Zip:  $ZIP   (for copying to another Mac with the same kind of chip)"

if [ "$INSTALL" = 1 ]; then
    if pgrep -f "EasyFit Pricing.app/Contents/MacOS" >/dev/null; then
        echo "EasyFit Pricing is open. Quit it (Cmd+Q) and run this again with --install."
        exit 1
    fi
    DEST="/Applications"
    [ -w "$DEST" ] || DEST="$HOME/Applications"
    mkdir -p "$DEST"
    rm -rf "$DEST/EasyFit Pricing.app"
    ditto "$APP" "$DEST/EasyFit Pricing.app"
    echo "Installed: $DEST/EasyFit Pricing.app"
fi
