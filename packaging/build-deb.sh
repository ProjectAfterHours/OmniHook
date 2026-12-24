#!/usr/bin/env bash
# Build omnihook_<version>_amd64.deb from this git checkout.
#
# What goes in (nothing is compiled):
#   /usr/lib/omnihook/         OmniHook's Python source, as committed to git
#   /usr/lib/omnihook/vendor/  Vosk (offline voice dialing; not in Ubuntu):
#                              the official PyPI wheel, checked against its
#                              published SHA-256, unpacked
#   /usr/bin/omnihook          a short Python launcher script
#   /etc/apt/sources.list.d/omnihook.sources, /usr/share/keyrings/
#                              omnihook-archive-keyring.gpg: updates through
#                              apt (when the key exists; packaging/apt/)
#   /etc/apparmor.d/omnihook   AppArmor profile: lets the Messages page's web
#                              engine sandbox pages (packaging/apparmor/)
#   /usr/share/applications/   the app grid entry
#   /usr/share/icons/hicolor/  the icons
#   /usr/share/doc/omnihook/   licences
# One install script, packaging/debian/postinst: it only loads that AppArmor
# profile (otherwise it would apply after the next restart).
# Dependencies come from packaging/ubuntu-depends.txt.
#
# Usage: packaging/build-deb.sh [output-dir]      (default: dist/)
# Needs: git, python3, dpkg-deb, and network access for the Vosk wheel
# (or put the wheel in packaging/cache/ first).
# Maintainer field: set DEB_MAINTAINER="Name <email>" to override.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(realpath -m "${1:-$ROOT/dist}")"
VERSION="$(cat "$ROOT/VERSION")"
PKG=omnihook
ARCH=amd64
MAINTAINER="${DEB_MAINTAINER:-ProjectAfterHours <ProjectAfterHours@users.noreply.github.com>}"

VOSK_WHEEL="vosk-0.3.45-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.whl"
VOSK_SHA256="25e025093c4399d7278f543568ed8cc5460ac3a4bf48c23673ace1e25d26619f"
VOSK_URL="https://files.pythonhosted.org/packages/py3/v/vosk/$VOSK_WHEEL"

# The app's own files: tracked in git, minus what users don't need.
APP_PATHS=(main.py VERSION LICENSE THIRD_PARTY_LICENSES.md README.md
           audio bluetooth contacts core intelligence platform_impl
           resources telephony ui voip scripts/setup.sh)

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
D="$STAGE/${PKG}_${VERSION}_${ARCH}"
LIB="$D/usr/lib/$PKG"

echo "Building $PKG $VERSION"

# 1. App source, exactly as committed (no __pycache__, no local files).
mkdir -p "$LIB"
git -C "$ROOT" archive --format=tar HEAD -- "${APP_PATHS[@]}" | tar -x -C "$LIB"
if [ -n "$(git -C "$ROOT" status --porcelain -- "${APP_PATHS[@]}")" ]; then
    echo "warning: uncommitted changes are NOT in the package (it uses HEAD)"
fi
touch "$LIB/PACKAGED"          # core/services/desktop.py: use the system launcher

# 2. Vosk, verified against the checksum PyPI publishes.
CACHE="$ROOT/packaging/cache"
mkdir -p "$CACHE"
if [ ! -f "$CACHE/$VOSK_WHEEL" ]; then
    curl -fsSL -o "$CACHE/$VOSK_WHEEL.part" "$VOSK_URL"
    mv "$CACHE/$VOSK_WHEEL.part" "$CACHE/$VOSK_WHEEL"
fi
echo "$VOSK_SHA256  $CACHE/$VOSK_WHEEL" | sha256sum --check --quiet
mkdir -p "$LIB/vendor"
python3 - "$CACHE/$VOSK_WHEEL" "$LIB/vendor" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY
chmod 0644 "$LIB/vendor/vosk/libvosk.so"

# 3. Launcher: a Python script, not a shell script that starts Python, so
# AppArmor's profile can attach to /usr/bin/omnihook itself.
mkdir -p "$D/usr/bin"
cat > "$D/usr/bin/$PKG" <<LAUNCHER
#!/usr/bin/python3 -I
# OmniHook launcher: runs /usr/lib/$PKG/main.py with the system Python,
# plus Vosk from /usr/lib/$PKG/vendor.
import runpy
import sys

sys.path[:0] = ["/usr/lib/$PKG", "/usr/lib/$PKG/vendor"]
sys.argv[0] = "/usr/lib/$PKG/main.py"
runpy.run_path("/usr/lib/$PKG/main.py", run_name="__main__")
LAUNCHER
chmod 0755 "$D/usr/bin/$PKG"

# "Go back one version" helper, run as root through pkexec (Settings › About).
install -Dm0755 "$ROOT/packaging/omnihook-rollback" "$LIB/omnihook-rollback"

# AppArmor profile (an /etc file: dpkg keeps local edits on upgrade).
install -Dm0644 "$ROOT/packaging/apparmor/$PKG" "$D/etc/apparmor.d/$PKG"

# Updates through apt (Software Updater): the source and the public key it
# must be signed with. Only once the key exists (packaging/apt/README.md).
# Plain files, not conffiles: removing OmniHook removes them too.
KEYRING="$ROOT/packaging/apt/omnihook-archive-keyring.gpg"
if [ -f "$KEYRING" ]; then
    install -Dm0644 "$KEYRING" "$D/usr/share/keyrings/omnihook-archive-keyring.gpg"
    install -Dm0644 "$ROOT/packaging/apt/omnihook.sources" "$D/etc/apt/sources.list.d/omnihook.sources"
    echo "  with the apt source for updates"
else
    echo "  without an apt source (no packaging/apt/omnihook-archive-keyring.gpg yet)"
fi

# 4. App grid entry and icons.
mkdir -p "$D/usr/share/applications"
cat > "$D/usr/share/applications/$PKG.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OmniHook
GenericName=Phone Calls
Comment=Make and take your phone's calls on this computer over Bluetooth
Exec=$PKG %u
Icon=$PKG
MimeType=x-scheme-handler/tel;x-scheme-handler/callto;
Terminal=false
Categories=Network;Telephony;
Keywords=phone;call;bluetooth;handsfree;omnihook;dialer;contacts;messages;
StartupNotify=true
StartupWMClass=$PKG
SingleMainWindow=true
EOF
for size in 16 32 48 64 128 256 512; do
    install -Dm0644 "$ROOT/resources/icon_$size.png" \
        "$D/usr/share/icons/hicolor/${size}x${size}/apps/$PKG.png"
done
install -Dm0644 "$ROOT/resources/icon.svg" "$D/usr/share/icons/hicolor/scalable/apps/$PKG.svg"

# 5. Licences.
DOC="$D/usr/share/doc/$PKG"
mkdir -p "$DOC"
cat > "$DOC/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: OmniHook
Comment: OmniHook is developed by ProjectAfterHours. It began as a fork of
 HandsFree for Linux by Pavel Tarlev
 (https://github.com/PavelTarlev1/handsfree-linux), MIT License.

Files: *
Copyright: 2024 Pavel Tarlev
 2026 ProjectAfterHours
License: MIT
 See /usr/lib/$PKG/LICENSE

Files: usr/lib/$PKG/vendor/vosk/*
Copyright: Alpha Cephei Inc
License: Apache-2.0
 See /usr/share/common-licenses/Apache-2.0

Comment: Other third-party notices: /usr/lib/$PKG/THIRD_PARTY_LICENSES.md
EOF
gzip -9n -c > "$DOC/changelog.gz" <<EOF
$PKG ($VERSION) unstable; urgency=medium

  * Release $VERSION. See the git history for changes.

 -- $MAINTAINER  $(LC_ALL=C TZ=UTC date -R -d "@$(git -C "$ROOT" log -1 --format=%ct)")
EOF

# 6. Control file. Depends: one line per package in ubuntu-depends.txt.
DEPENDS="$(grep -v '^\s*#' "$ROOT/packaging/ubuntu-depends.txt" | grep -v '^\s*$' | paste -sd, - | sed 's/,/, /g')"
# Installed-Size the way dpkg-gencontrol counts it (file sizes rounded up to
# KiB, 1 per directory or link), not du: du depends on the filesystem.
SIZE_KB="$(find "$D" -path "$D/DEBIAN" -prune -o -mindepth 1 -printf '%y %s\n' |
    awk '$1 == "f" { t += int(($2 + 1023) / 1024) } $1 != "f" { t += 1 } END { print t }')"
mkdir -p "$D/DEBIAN"
install -m0755 "$ROOT/packaging/debian/postinst" "$D/DEBIAN/postinst"
echo "/etc/apparmor.d/$PKG" > "$D/DEBIAN/conffiles"
cat > "$D/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: $MAINTAINER
Installed-Size: $SIZE_KB
Depends: $DEPENDS
Recommends: apparmor, scrcpy, adb, pavucontrol
Section: comm
Priority: optional
Homepage: https://github.com/ProjectAfterHours/OmniHook
Description: Phone calls, texts and screen from your Android phone on the desktop
 OmniHook connects to your phone over Bluetooth like a car kit: make and
 answer calls with the computer's speakers and microphone (HD voice when the
 phone offers it), browse and sync contacts, see recent calls, dial by voice
 offline, and use Google Messages for Web for texts, in a font and size you
 can choose.
 .
 It can also mirror the phone's screen in a window and let you use it with
 your mouse and keyboard, over a USB cable or Wi-Fi (with scrcpy).
EOF

# Same timestamps every build for the same commit (reproducible).
STAMP="$(git -C "$ROOT" log -1 --format=%ct)"
find "$D" -exec touch -h -d "@$STAMP" {} +
# Same permissions whatever the builder's umask: 0755 for directories and
# executables, 0644 for the rest.
chmod -R u+rwX,go=rX "$D"

mkdir -p "$OUT"
DEB="$OUT/${PKG}_${VERSION}_${ARCH}.deb"
SOURCE_DATE_EPOCH="$STAMP" dpkg-deb --root-owner-group -Zxz --build "$D" "$DEB" >/dev/null
(cd "$OUT" && sha256sum "$(basename "$DEB")" > "$(basename "$DEB").sha256")
echo "Built $DEB"
cat "$DEB.sha256"
