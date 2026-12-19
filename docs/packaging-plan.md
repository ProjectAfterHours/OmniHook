# Packaging plan (agreed 2026-12-19)

**Status (2026-12-19):** built. `packaging/build-deb.sh` makes
`omnihook_<version>_amd64.deb` (reproducible; one install script, which
only loads the AppArmor profile that lets the Messages web view sandbox
pages);
`.github/workflows/release.yml` builds and attests it on a version tag;
`scripts/install.sh` installs from source on Ubuntu. Still open: the
first-run set-up screen, a 24.04 test, a PPA, and the public repository.

## Decision

Start with **Ubuntu only** (26.04 and 24.04 LTS), as a **.deb**. If people
download it, add Fedora (.rpm) later. Flatpak, Snap and AppImage were
considered and set aside for now (Flatpak's sandbox breaks VoIP/Webex
detection and needs extra permissions for Bluetooth; Snap is Ubuntu-only
anyway; AppImage has no store or automatic updates).

## Why a .deb works without "dependency hell"

Ubuntu packages almost everything HandsFree needs, prebuilt; the .deb lists
them as dependencies and apt installs them. Nothing is compiled.

| Need | Ubuntu package |
|---|---|
| Qt interface | python3-pyqt6, python3-pyqt6.qtsvg |
| D-Bus (BlueZ) | python3-dbus |
| Other Python | python3-psutil, python3-vobject, python3-phonenumbers |
| Bluetooth | bluez, bluez-obexd |
| Audio | pipewire-pulse, pulseaudio-utils (pactl, parec, pacat, paplay) |
| Messages page | python3-pyqt6.qtwebengine (Qt's web view, ~150 MB) |
| Voice dialing | **vosk is not in Ubuntu**: ship its prebuilt wheel inside the .deb |

(The development copy runs in a venv with `--system-site-packages`:
dbus-python and psutil come from apt, PyQt6 6.12 and vosk from pip.
Nothing was compiled there either.)

## What the user does

1. Download `handsfree_<version>_amd64.deb` from GitHub Releases.
2. Double-click → App Center, or `sudo apt install ./handsfree_<version>_amd64.deb`.
3. Open HandsFree; a **first-run setup screen in the app** does the per-user
   parts (a .deb installs system-wide, these belong to each user):
   - Calls: with consent, write `~/.config/wireplumber/wireplumber.conf.d/99-handsfree.conf`
     (`bluez5.roles` without `hfp_hf`) and restart WirePlumber.
   - Phone: open GNOME Settings › Bluetooth to pair, wait for the connection.
   - Voice (optional): pick a language, download its Vosk model.

## Work list

1. First-run setup screen (above).
2. .deb build script: app in /usr/lib/handsfree, launcher /usr/bin/handsfree,
   .desktop + hicolor icons system-wide, vosk wheel vendored.
3. Install the .deb on the development machine in place of the venv copy.
4. Test on a clean Ubuntu 24.04 VM (older Python, BlueZ; Ubuntu's PyQt6
   6.10 instead of pip's 6.12).
5. Later: Launchpad PPA for automatic updates via Software Updater.

## Before publishing

- A public GitHub repository for the releases (only with the owner's
  approval of name and visibility), crediting the upstream author
  (PavelTarlev1/handsfree-linux, MIT).
- A final app name (check for clashes).

## Voice languages

Vosk has small models for ~20 languages; downloading one is easy (Settings
already downloads the English model). The work per language is translating
the voice-command words in `intelligence/intents.py` and `numbers.py`
("call", "dial", "mobile", spoken numbers) and testing them.
