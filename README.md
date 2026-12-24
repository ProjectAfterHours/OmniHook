# OmniHook

Your phone's calls and texts on your Linux desktop.

OmniHook connects to your phone over Bluetooth the way a car does. Calls ring
on your computer and you talk through its speakers and microphone, in HD voice
when the phone offers it. Your contacts and recent calls come across from the
phone, you can dial by typing a name or by saying it, and your texts are a
click away in the same window.

Built for Ubuntu and GNOME, and developed with a Google Pixel.
A [ProjectAfterHours](https://github.com/ProjectAfterHours) production.

![OmniHook's Contacts page: search, favorites and a contact's recent calls](docs/screenshots/contacts.png)

| Compact dialer | Tray menu | Favorites |
|:---:|:---:|:---:|
| <img src="docs/screenshots/compact.png" width="260" alt="Compact dialer with suggestions and keypad"> | <img src="docs/screenshots/tray.png" width="230" alt="Tray menu"> | <img src="docs/screenshots/favorites.png" width="360" alt="Favorites page"> |

---

## Features

### Calls
- **HD voice.** Wideband (mSBC, 16 kHz) call audio, with standard voice
  (CVSD) when the phone chooses it. The call screen shows which one you have.
- **Echo cancellation**, so the other person doesn't hear themselves when you
  use speakers instead of a headset.
- **Call waiting and conference calls:** answer a second call, swap between
  them, or merge them into one.
- **In-call keypad** for phone menus ("press 1 for…"), in the call screen and
  the compact window.
- **Reliable connection:** reconnects on its own when the phone drops, and
  retries when the phone drops part-way through connecting.
- **GNOME Do Not Disturb:** calls still show but don't ring, and the tray icon
  shows a red dot while it's on.
- **Apple Studio Display:** Set up offers a one-click fix for the static its
  speaker makes at the start and end of calls on Linux.
- **VoIP aware:** keeps out of the way while Teams, Zoom, Meet, Slack or
  Discord is in a call.

### Dialing
- **Dial by name:** type part of a name, a company or a few digits and pick
  from suggestions ranked by your favorites and call history.
- **Dial by voice** (Ctrl+Shift+V), offline, in English (US): "call Bob Chen on mobile",
  "dial five five five one two one two". The speech model runs on your
  computer; nothing is sent anywhere. If more than one contact matches, you
  choose; voice never dials on its own.
- **Your own country:** set your region and numbers typed without a `+` code
  are dialed correctly. No hard-coded country code.
- **Vanity numbers:** 1-800-FLOWERS works; letters become digits.
- **Click to dial:** click a phone number on a web page or in another app
  (`tel:` links) and it opens in the Dialer, ready to call. Your browser may
  ask once which app to use. If another app takes over phone links, Settings ›
  Calling offers to hand them back to OmniHook.
- **Click to dial in any app** (GNOME): highlight a phone number anywhere, even
  plain text on a web page, and press Super+Shift+P to open it in the Dialer.
  Turn it on in Settings › Calling; it adds a small GNOME extension, so log out
  and back in once afterwards.

### Contacts
- **Synced from your phone** over Bluetooth (PBAP), with pictures that follow
  the phone on every sync.
- **Every number** a contact has, not just the first, with a default number
  per contact.
- **Favorites** for one-click calling, and **Recents** for your call history.
  Star any number in Recents, even one that isn't a contact, and add it as a
  contact from there or from its Favorites card.
- **Export** your contacts as a Google Contacts CSV file.

### Messages
- **Google Messages for Web** inside OmniHook: your texts and RCS chats,
  alongside your calls.
- **Desktop notifications** for new messages; click one to open that
  conversation. They clear themselves once everything is read.
- **Call from a conversation:** the Call button finds the contact.
- **Easier to read:** conversations and the conversation list use the same
  font as the names, a little bigger. Settings › Messages text changes the
  font and size, with a sample, and Messages updates straight away.
- Runs in Chromium's sandbox (the package includes the AppArmor profile Ubuntu
  needs for that).

### Phone screen (optional)
- **See and use your phone's screen** in a window on your computer, with your
  mouse and keyboard, over a USB cable. Uses
  [scrcpy](https://github.com/Genymobile/scrcpy); nothing is installed on the
  phone. The Phone screen page walks you through the one-time set-up, and
**Switch to Wi-Fi** lets you unplug and keep going.

### Desktop
- **A new interface:** Contacts, Favorites, Recents, Dialer and Messages
  a keystroke apart (Ctrl+1 to Ctrl+5), plus Settings and Diagnostics; light,
  dark, or following GNOME.
- **Compact window** (Ctrl+Shift+M): a small dialer that can stay on top, and
  can switch in automatically when a call starts.
- **Tray menu:** answer, decline, mute or end a call, redial, dial by voice,
  open Messages. Closing the window keeps OmniHook connected in the tray.
- **Starts at login** if you like, in the background, ready for calls.
- **Diagnostics page:** the real negotiated audio link, the phone's status and
  a live log.

---

## Phones

Any phone that works with a car's hands-free kit (Bluetooth HFP) can make and
take calls with OmniHook. Contact sync needs the phone to share contacts over
Bluetooth (PBAP); Android asks your permission the first time. Messages needs
Google Messages, so it's for Android phones.

OmniHook is developed and tested with a Google Pixel 10 Pro on Ubuntu 26.04
with GNOME. Other phones and set-ups should work, but haven't been tested.

Your computer needs Bluetooth 4.0 or newer for HD voice (older adapters fall
back to standard voice), and PipeWire for audio, which Ubuntu uses by default.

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
cd OmniHook
less scripts/install.sh      # read it first
bash scripts/install.sh
```

The script asks before each step: install the Ubuntu packages (apt), make a
Python environment in `.venv` with Vosk, and add OmniHook to your app grid.
`scripts/uninstall.sh` removes the app grid entry and, if you ask, your data.

### First start

OmniHook checks this computer when it starts and opens its **Set up** page if
something needs doing: Bluetooth off, no phone paired, or Ubuntu's audio
service holding the phone-call role (see below). Each item has its fix next
to it. It also recommends the extras: downloading the offline speech model for
voice dialing (40 MB), and fixes it knows for your hardware, such as the
Apple Studio Display's call static. On the first run it shows these once. You can run the check again any time from Diagnostics › Set-up check.

---

## Pairing your phone

1. Pair your phone with your computer in GNOME Settings › Bluetooth (just once).
2. Open OmniHook. It connects to the phone on its own; if it doesn't, use
   **Reconnect phone** in the tray menu.
3. On Android, allow contact sharing when the phone asks.
4. For Messages, open the Messages page and scan the QR code with Google
   Messages on your phone (Device pairing).

---

## The phone-call role

Out of the box, WirePlumber (Ubuntu's audio service) claims Bluetooth's
hands-free role itself, so a phone can't connect to OmniHook for calls.
OmniHook detects this, and **Set up › Fix it** adds one setting to your own
WirePlumber folder, `~/.config/wireplumber/wireplumber.conf.d/99-omnihook.conf`,
that leaves that one role to OmniHook, then restarts WirePlumber (sound stops
for a second). Every other Bluetooth audio role, such as headphones, is
unchanged. No password is needed. To undo it, delete the file and run
`systemctl --user restart wireplumber`.

---

## Phone screen

Optional, and separate from calls. OmniHook opens
[scrcpy](https://github.com/Genymobile/scrcpy) to show the phone's screen in a
window. The **Phone screen** page lists each step and turns it green as it's
done:

1. scrcpy and adb come with OmniHook (apt installs recommended packages). If
   they were skipped, install them once: `sudo apt install scrcpy adb`
2. Plug the phone into the computer with a USB cable that carries data.
3. On the phone, turn on USB debugging: Settings › About phone › tap
   **Build number** 7 times, then Settings › System › Developer options ›
   **USB debugging**.
4. When the phone asks **Allow USB debugging?**, tick "Always allow from this
   computer" and tap **Allow**.

Then click **Open phone screen**.

**No cable:** while the phone is plugged in, click **Switch to Wi-Fi**, then
unplug it and carry on over Wi-Fi. There's nothing to pair or type: OmniHook
tells the phone to accept connections over Wi-Fi (`adb tcpip`) and remembers
its address, reconnecting by itself. It lasts until the phone restarts; then
plug in once and switch again. Plugging the cable back in turns Wi-Fi
debugging off again to save battery, as does **Back to USB only**.

Sound stays on the phone, so it never gets in the way of calls. USB debugging lets a computer you've allowed control the
phone: only allow computers you trust, and turn it off in Developer options
when you no longer want it.

---

## Updates

Install OmniHook once from the latest release's `.deb`. After that, new
versions show up in Ubuntu's **Software Updater** with your other updates,
signed by ProjectAfterHours so apt rejects anything else. OmniHook also tells
you when one is out, and its button opens Software Updater. (How it works:
[packaging/apt/README.md](packaging/apt/README.md).)

If an update causes a problem, **Settings › About › Go back to …** installs
the version before it again (Ubuntu asks for your password) and restarts
OmniHook. Software Updater then skips the version you went back from, and
offers the next release as usual.

## Volume of other apps

OmniHook sets the speaker to your call volume during a call and puts it back
afterwards. Each app also has its own volume, which Ubuntu remembers: if one
app (Chrome, say) is quiet while others are fine, raise its slider while it's
playing, in GNOME Settings › Sound › Volume Levels, or in **Volume Control**
(pavucontrol, installed with OmniHook as a recommended package) under
**Playback**.

## Configuration

Settings are in the app (Settings page). Files:

- `~/.config/omnihook/config.toml`: settings (created on first run)
- `~/.config/omnihook/contacts.db`: synced contacts and call history
- `~/.config/omnihook/omnihook.log`: log
- `~/.local/share/omnihook/`: the offline speech model for voice dialing

---

## Project layout

```
main.py              Entry point
bluetooth/           HFP connection to the phone, AT commands, contact sync (PBAP)
audio/               Call audio: SCO link, codecs, echo cancellation, ringtones
telephony/           Calls: waiting, swap, merge, phone capabilities
intelligence/        Offline voice dialing (Vosk)
contacts/            Contacts and call history (SQLite)
core/                App coordinator, settings, dialing rules, desktop services
ui/shell/            The interface: pages, call view, compact window, tray
voip/                Detects calls in Teams, Zoom, Meet, Slack, Discord
packaging/           Ubuntu .deb build, AppArmor profile
scripts/             Source install and uninstall
tests/               Test suite (pytest)
```

---

## Credits

OmniHook is designed and built by
[ProjectAfterHours](https://github.com/ProjectAfterHours).

It started as a fork of
[HandsFree for Linux](https://github.com/PavelTarlev1/handsfree-linux) by
Pavel Tarlev (MIT License), whose Bluetooth hands-free connection, contact sync
and call log were its starting point. Since then OmniHook has been largely
rewritten and has grown well beyond it: a new interface, HD voice, automatic
reconnection, Messages, dictation, voice dialing, packaging and much more. The
original project isn't involved in OmniHook, so please report issues
[here](https://github.com/ProjectAfterHours/OmniHook/issues).

Other third-party notices: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## License

MIT. See [LICENSE](LICENSE).
