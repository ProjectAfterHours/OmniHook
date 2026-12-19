# OmniHook

A Bluetooth hands-free utility for Linux — adds hands-free calling to your computer, like a car speakerphone kit.  
Your phone connects via HFP (Hands-Free Profile) and OmniHook handles calls, contacts, and audio routing.

> **Fork notice.** OmniHook (formerly this fork of HandsFree) is based on [HandsFree for Linux](https://github.com/PavelTarlev1/handsfree-linux)
> by Pavel Tarlev (MIT License). It adds reliable wideband (mSBC) call audio with echo cancellation,
> region-aware dialing (no hard-coded country), an in-call keypad, and a redesigned desktop
> interface. Try the new interface with `python main.py --ui next`
> ([design](docs/design/ui-modernization.md), [third-party licenses](THIRD_PARTY_LICENSES.md)).

---

## Screenshots

| Contacts | Dial | Settings | Tray |
|---|---|---|---|
| ![Contacts](docs/screenshots/contacts.png) | ![Dial](docs/screenshots/dial.png) | ![Settings](docs/screenshots/settings.png) | ![Tray](docs/screenshots/tray.png) |

---

## Features

- **Incoming & outgoing calls** — answer, decline, or dial from your computer
- **Contact sync** — pulls your phone's contact book via PBAP (including profile photos)
- **Contact profiles** — photo, name, full call history, one-click call
- **In-call screen** — shows contact name/photo, live duration timer, volume slider, Mute and End Call buttons
- **Floating call overlay** — always-on-top mini window visible even when the app is minimised; shows avatar, timer, Mute, End Call; flashes red "Call Ended" when the call ends
- **Ringtone** — plays system ringtone on incoming calls; plays ringback tone while waiting for the other person to pick up
- **Call log** — incoming / outgoing / missed calls with contact names, duration, timestamps; right-click to open profile or redial
- **Audio device selection** — choose speaker and microphone directly from the in-call screen
- **System tray icon** — grey (disconnected) · green (connected) · red (in call)
- **VoIP detection** — suppresses Bluetooth calls when Teams / Zoom / Meet / Slack / Discord is active

---

## Supported devices

Any phone that supports **Bluetooth HFP (Hands-Free Profile)** works — that's essentially every smartphone made in the last 15 years. If your phone can connect to a car hands-free kit, it works with HandsFree.

| Platform | Calls | Contact sync |
|---|---|---|
| **iPhone** (iPhone 3G+) | ✅ | ✅ Reliable on all models |
| **Android** (all manufacturers) | ✅ | ⚠️ Requires permission on Android 12+; varies by manufacturer |
| **Older Nokia / feature phones** | ✅ | ❌ No PBAP |
| **Any Bluetooth HFP device** | ✅ | Depends on device |

> **Android note:** Samsung, Pixel, Xiaomi, OnePlus, Sony and all other Android phones work for calls. Contact sync depends on the manufacturer and Android version — you will see a permission prompt on the phone when syncing.

### Host computer requirements

Any Linux computer or laptop with Bluetooth 2.1 or newer. This covers virtually all hardware made after 2008.

| Hardware | Support |
|---|---|
| **Built-in Bluetooth** (laptops, modern desktops) | ✅ Works out of the box |
| **USB Bluetooth dongle** | ✅ Any dongle supported by the Linux kernel |
| **Desktop PC without Bluetooth** | ✅ Add a USB dongle (~€5) |

> **Bluetooth version:** HFP requires Bluetooth 2.1+. For wideband audio (HD voice via mSBC codec) your adapter needs Bluetooth 4.0+. Older adapters fall back to CVSD (narrowband) automatically.

> **Important:** Your computer's Bluetooth adapter must be set to **Hands-Free** role in BlueZ for this app to work. This is what HandsFree registers on startup — do **not** let WirePlumber or PulseAudio claim the HFP role first, or the connection will fail. See the [WirePlumber conflict](#wireplumber-conflict) section below.

---

## Install (Ubuntu 26.04)

There are two ways in. Both install the same Ubuntu packages, listed in
[`packaging/ubuntu-depends.txt`](packaging/ubuntu-depends.txt); nothing is
compiled.

### From a release (.deb)

Download `omnihook_<version>_amd64.deb` and its `.sha256` from the
[Releases page](https://github.com/ProjectAfterHours/OmniHook/releases). Each one is built by GitHub Actions from the tagged source
([workflow](.github/workflows/release.yml)), not on anyone's computer. Before
installing you can check it:

```bash
sha256sum -c omnihook_*.deb.sha256      # the download is complete and unchanged
dpkg-deb --contents omnihook_*.deb      # what it installs, and where
```

To check it was built by this repository's workflow, from the release's tag,
verify its signed build record (attestation). That needs GitHub's `gh` 2.49 or
newer; Ubuntu's own `gh` package is older, so install `gh` from
[GitHub's apt repository](https://github.com/cli/cli/blob/trunk/docs/install_linux.md)
first:

```bash
gh attestation verify omnihook_*.deb --repo ProjectAfterHours/OmniHook
```

Or rebuild it yourself and compare: from 2.0.1 on, building the release's tag
gives the identical file on any Ubuntu, so the SHA-256 matches the release's.

```bash
git checkout v<version> && packaging/build-deb.sh && cat dist/*.sha256
```

The package holds OmniHook's Python source as committed, plus Vosk (offline
voice dialing, not in Ubuntu) unpacked from its official PyPI wheel, and a
small AppArmor profile ([`packaging/apparmor/omnihook`](packaging/apparmor/omnihook))
that lets the Messages page's web engine sandbox web pages, as Ubuntu requires
since 24.04. It restricts nothing else and applies only to the `omnihook`
command. The one install script, [`packaging/debian/postinst`](packaging/debian/postinst),
only loads that profile so it works without a restart. Install it with
`sudo apt install ./omnihook_<version>_amd64.deb` (or double-click it) and
open OmniHook from the app grid.

### From source

```bash
git clone https://github.com/ProjectAfterHours/OmniHook.git
cd <its folder>
less scripts/install.sh      # read it first
bash scripts/install.sh
```

The script asks before each step: install the Ubuntu packages (apt), make a
Python environment in `.venv` with Vosk, and add OmniHook to your app grid.
`scripts/uninstall.sh` removes the app grid entry and, if you ask, your data.

### Bluetooth set-up

Some computers also need WirePlumber told to leave phone calls to OmniHook;
see [WirePlumber conflict](#wireplumber-conflict) and `scripts/setup.sh`.
OmniHook uses PipeWire for audio (the default on Ubuntu).

---

## Pairing your phone

1. Pair your phone with your computer via system Bluetooth settings (just once).
2. Open OmniHook → right-click tray icon → **Connect**.
3. On Android: accept the contacts permission popup on your phone.  
   On iPhone: go to **Settings → Bluetooth → tap ⓘ next to your computer → enable "Sync Contacts"**.

---

## WirePlumber conflict

On systems running WirePlumber, it also tries to register the HFP Hands-Free role, causing:

```
org.bluez.Error.AlreadyExists
```

Fix: disable WirePlumber's HFP node. See **[docs/wireplumber-setup.md](docs/wireplumber-setup.md)** for step-by-step instructions.

---

## Project structure

```
main.py                  Entry point
scripts/
  install.sh             Install dependencies, icons, desktop entry
  uninstall.sh           Remove the app
  release.sh             Bump version, tag, and build release tarball
core/
  app.py                 Main coordinator — wires all subsystems together
  version.py             Reads VERSION file
  updater.py             GitHub release checker and in-place updater
bluetooth/
  hfp_profile.py         Registers HFP HF profile with BlueZ via D-Bus
  slc.py                 SLC state machine — AT command handshake
  at_handler.py          AT command parser/builder
  pbap_client.py         Pulls contacts + photos from phone via PBAP/obexd
  agent.py               BlueZ pairing agent (auto-accepts)
audio/
  manager.py             Routes PipeWire SCO sink/source on call start/end
  sco_bridge.py          Low-level SCO socket ↔ pacat audio bridge
  ringer.py              Looping ringtone / ringback tone player
  recorder.py            Records calls to stereo WAV (RX + TX channels)
contacts/
  models.py              Contact and CallLog dataclasses
  store.py               SQLite CRUD — contacts, call log, photos
voip/
  detector.py            Detects active VoIP apps via /proc, pactl, pw-dump
ui/
  main_window.py         Main window — contacts, dial pad, call log, settings
  contacts_widget.py     Contact list with search, rename, delete
  contact_profile.py     Contact profile dialog — photo, history, call button
  call_popup.py          Incoming call popup — Answer / Decline / Silence
  call_overlay.py        Floating always-on-top in-call overlay
  tray.py                System tray icon and menu
resources/
  icon.svg               Source icon
  icon_*.png             App icon at 16/32/48/64/128/256/512px
```

---

## Configuration

Config file: `~/.config/omnihook/config.toml` (created with defaults on first run)  
Database: `~/.config/omnihook/contacts.db`  
Logs: `~/.config/omnihook/omnihook.log`

---

## License

MIT