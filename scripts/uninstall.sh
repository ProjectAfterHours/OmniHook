#!/usr/bin/env bash
# OmniHook: remove what scripts/install.sh added for your user.
# Leaves the Ubuntu packages (other apps may use them) and this folder.
set -euo pipefail

echo "=== OmniHook uninstaller ==="
for f in ~/.local/share/applications/omnihook.desktop ~/.config/autostart/omnihook.desktop; do
    [ -e "$f" ] && rm -f "$f" && echo "Removed $f"
done
for size in 16 32 48 64 128 256 512; do
    rm -f "$HOME/.local/share/icons/hicolor/${size}x${size}/apps/omnihook.png"
done
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/omnihook.svg"
[ -f "$HOME/.local/share/icons/hicolor/icon-theme.cache" ] && \
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
echo "Removed the app grid entry and icons."
echo
read -r -p "Also delete your OmniHook settings, contacts and Messages sign-in (~/.config/omnihook)? [y/N] " answer
if [[ "$answer" =~ ^[Yy]$ ]]; then
    rm -rf ~/.config/omnihook ~/.config/OmniHook ~/.cache/omnihook
    echo "Deleted."
else
    echo "Kept ~/.config/omnihook."
fi
read -r -p "Also delete downloaded voice models (~/.local/share/omnihook)? [y/N] " answer
if [[ "$answer" =~ ^[Yy]$ ]]; then
    rm -rf ~/.local/share/omnihook
    echo "Deleted."
fi
echo
echo "Done. You can delete this folder (and its .venv) yourself."
