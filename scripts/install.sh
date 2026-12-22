#!/usr/bin/env bash
# OmniHook: install from this source folder (Ubuntu 24.04 or newer).
#
# Read this before running it. It does three things, and asks first:
#   1. Installs the Ubuntu packages listed in packaging/ubuntu-depends.txt
#      with apt (sudo asks for your password). Nothing is compiled.
#   2. Makes a Python environment in .venv inside this folder that uses those
#      packages, and adds Vosk (offline voice dialing) to it from PyPI.
#   3. Adds OmniHook to your app grid, for your user only (~/.local/share).
#
# It changes no system settings. For the Bluetooth/WirePlumber set-up some
# computers need, read and run scripts/setup.sh separately.
#
# Options: --yes (don't ask), --no-voice (skip Vosk).
# To remove: scripts/uninstall.sh

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
DEPS="$ROOT/packaging/ubuntu-depends.txt"
ASSUME_YES=0
VOICE=1
for arg in "$@"; do
    case "$arg" in
        --yes|-y) ASSUME_YES=1 ;;
        --no-voice) VOICE=0 ;;
        *) echo "Unknown option: $arg"; exit 2 ;;
    esac
done

ask() {
    [ "$ASSUME_YES" = 1 ] && return 0
    read -r -p "$1 [y/N] " answer
    [[ "$answer" =~ ^[Yy]$ ]]
}

echo "=== OmniHook installer ==="
echo "Folder: $ROOT"
echo

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This installer is for Ubuntu (apt). On other systems, install the"
    echo "equivalents of the packages in packaging/ubuntu-depends.txt, then run:"
    echo "  python3 main.py"
    exit 1
fi

mapfile -t PKGS < <(grep -v '^\s*#' "$DEPS" | grep -v '^\s*$')
PKGS+=(python3-venv)
PKGS+=(pavucontrol)   # Volume Control: each app's own volume (recommended, like the .deb)

echo "[1/3] Ubuntu packages:"
printf '  %s\n' "${PKGS[@]}"
if ask "Install these with apt (needs your password)?"; then
    sudo apt-get update -qq
    sudo apt-get install -y "${PKGS[@]}"
else
    echo "Skipped. OmniHook won't start without them."
fi
echo

echo "[2/3] Python environment: $VENV"
if [ ! -x "$VENV/bin/python" ]; then
    # --system-site-packages: use the Qt, D-Bus and other packages from apt.
    python3 -m venv --system-site-packages "$VENV"
fi
if [ "$VOICE" = 1 ]; then
    if ask "Add Vosk (offline voice dialing, about 7 MB) from PyPI?"; then
        "$VENV/bin/pip" install --quiet "vosk>=0.3.45"
    else
        echo "Skipped voice dialing. Add it later: $VENV/bin/pip install vosk"
    fi
fi
echo

echo "[3/3] App grid entry and icons for $(whoami)"
if ask "Add OmniHook to your app grid?"; then
    (cd "$ROOT" && "$VENV/bin/python" -c \
        "from core.services import desktop; print('  ' + str(desktop.install_launcher()))")
fi
echo
echo "Done. Open OmniHook from the app grid, or run:"
echo "  $VENV/bin/python $ROOT/main.py"
