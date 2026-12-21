#!/usr/bin/env bash
# Puts Speech Note back to "never installed", to test OmniHook's dictation
# set-up from scratch, and undoes that afterwards. Nothing is deleted:
# Speech Note's data folder (settings, note, speech models) is renamed, not
# removed. No sudo needed (Speech Note is a per-user Flatpak).
#
#   scripts/speech-note-reset.sh            uninstall + set the data folder aside
#   scripts/speech-note-reset.sh --restore  put the set-aside folder back
set -euo pipefail

APP=net.mkiol.SpeechNote
DATA="$HOME/.var/app/$APP"
ASIDE="$HOME/.var/app/$APP.set-aside"

stop_it() {
    flatpak kill "$APP" 2>/dev/null || true
    sleep 1
}

if [[ "${1:-}" == "--restore" ]]; then
    [[ -d "$ASIDE" ]] || { echo "Nothing set aside ($ASIDE doesn't exist)."; exit 1; }
    echo "This puts your earlier Speech Note data back (settings, note, models)."
    if [[ -d "$DATA" ]]; then
        echo "The data made since then is kept as $DATA.from-test"
    fi
    read -r -p "Continue? [y/N] " ok
    [[ "$ok" == [yY]* ]] || { echo "Nothing changed."; exit 0; }
    stop_it
    if [[ -d "$DATA" ]]; then
        rm -rf "$DATA.from-test.old" 2>/dev/null || true
        [[ -d "$DATA.from-test" ]] && mv "$DATA.from-test" "$DATA.from-test.old"
        mv "$DATA" "$DATA.from-test"
    fi
    mv "$ASIDE" "$DATA"
    echo "Restored. Speech Note (if installed) uses your earlier data again."
    exit 0
fi

if [[ -d "$ASIDE" ]]; then
    echo "There's already a set-aside folder: $ASIDE"
    echo "Run with --restore first, or move it yourself."
    exit 1
fi

echo "This will:"
flatpak info "$APP" >/dev/null 2>&1 && echo "  - close and uninstall Speech Note (Flatpak, just for you)"
[[ -d "$DATA" ]] && echo "  - rename its data folder to $ASIDE ($(du -sh "$DATA" | cut -f1); nothing deleted)"
echo "The KDE runtime it uses stays installed."
read -r -p "Continue? [y/N] " ok
[[ "$ok" == [yY]* ]] || { echo "Nothing changed."; exit 0; }

stop_it
if flatpak info "$APP" >/dev/null 2>&1; then
    flatpak uninstall --user -y --noninteractive "$APP"
fi
[[ -d "$DATA" ]] && mv "$DATA" "$ASIDE"

echo
flatpak info "$APP" >/dev/null 2>&1 && echo "Still installed (system-wide?): check flatpak list" || echo "Speech Note: not installed"
[[ -d "$DATA" ]] && echo "Data folder: still there" || echo "Data folder: set aside at $ASIDE"
echo "OmniHook's Settings › Dictation should now say Not installed."
echo "To undo later: scripts/speech-note-reset.sh --restore"
