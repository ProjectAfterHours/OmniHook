# Third-party software

HandsFree itself is MIT licensed (see `LICENSE`). It is based on
[HandsFree for Linux](https://github.com/PavelTarlev1/handsfree-linux) by Pavel Tarlev, MIT License.

It uses these libraries at runtime (not bundled in this repository):

| Package | License | Use |
|---|---|---|
| [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) / Qt 6 | GPL v3 (PyQt6), LGPL v3 (Qt) | User interface, D-Bus notifications |
| [phonenumbers](https://github.com/daviddrysdale/python-phonenumbers) (port of Google's libphonenumber) | Apache License 2.0 | Parsing and formatting telephone numbers |
| [dbus-python](https://gitlab.freedesktop.org/dbus/dbus-python) | MIT | BlueZ / Bluetooth control |
| [vobject](https://github.com/py-vobject/vobject) | Apache License 2.0 | Contact (vCard) parsing |
| [psutil](https://github.com/giampaolo/psutil) | BSD 3-Clause | VoIP app detection |
| libsbc (system library, via ctypes) | LGPL v2.1+ | mSBC wideband voice codec |

Because PyQt6 is GPL v3, anyone distributing a combined binary of HandsFree must
meet the GPL v3's terms for that distribution. Using and modifying the source is unaffected.

Icons in `ui/design/icons.py` and `resources/` were made for this project.
