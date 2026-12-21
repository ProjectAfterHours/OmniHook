#!/usr/bin/env python3
"""
OmniHook — Bluetooth Hands-Free application for Linux/Windows.

Makes your computer act like a car hands-free kit:
  - Phone connects via Bluetooth HFP
  - Incoming/outgoing call handling with pop-up notifications
  - Contact sync from phone (PBAP)
  - VoIP app detection (Teams, Zoom, Meet, Slack, Discord…)python3 main.py --debug
  - Local contact storage with rename support

Usage:
    python main.py [--debug]

Requirements (Linux):
    sudo apt install bluez bluez-obexd python3-dbus python3-gi
    pip install PyQt6 vobject psutil 

If the phone can't connect, OmniHook's set-up check (core/services/setup_check.py)
finds out why and offers the fix.
"""
import argparse
import logging
import platform
import sys
import os

# Ensure project root is on the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def parse_args():
    parser = argparse.ArgumentParser(description="OmniHook — Bluetooth Hands-Free")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument("--minimised", "--minimized", action="store_true",
                        help="Start in the background (tray) without showing the window")
    parser.add_argument("--ui", choices=["classic", "next"], default=None,
                        help="Interface to use (default: [ui] shell in config.toml)")
    parser.add_argument("link", nargs="?", default="",
                        help="A phone link (tel:…) to open in the Dialer")
    parser.add_argument(
        "--log-file",
        default=None,
        help="Log to file in addition to stderr",
    )
    return parser.parse_args()


def setup_logging(debug: bool, log_file: str | None):
    level = logging.DEBUG if debug else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]

    if log_file is None:
        from core.config import LOG_FILE
        from core.config import CONFIG_DIR
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = str(LOG_FILE)

    try:
        fh = logging.FileHandler(log_file)
        fh.setLevel(level)
        handlers.append(fh)
    except OSError as e:
        print(f"Warning: cannot open log file {log_file}: {e}", file=sys.stderr)

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )
    # Quiet noisy libraries
    logging.getLogger("dbus").setLevel(logging.WARNING)
    logging.getLogger("gi").setLevel(logging.WARNING)


def check_dependencies():
    """Warn about missing optional/required packages."""
    missing = []

    try:
        import PyQt6  # noqa: F401
    except ImportError:
        missing.append("PyQt6  (pip install PyQt6)")

    if platform.system() == "Linux":
        try:
            import dbus  # noqa: F401
        except ImportError:
            missing.append("dbus-python  (sudo apt install python3-dbus)")
        try:
            from gi.repository import GLib  # noqa: F401
        except ImportError:
            missing.append("PyGObject  (sudo apt install python3-gi)")

    try:
        import vobject  # noqa: F401
    except ImportError:
        missing.append("vobject  (pip install vobject)  — needed for PBAP contact sync")

    try:
        import psutil  # noqa: F401
    except ImportError:
        missing.append("psutil  (pip install psutil)  — used for VoIP detection on Windows")

    if missing:
        print("\nOmniHook — Missing dependencies:", file=sys.stderr)
        for pkg in missing:
            print(f"  • {pkg}", file=sys.stderr)
        print(file=sys.stderr)

    # Fatal if PyQt6 is missing
    if any("PyQt6" in m for m in missing):
        print("ERROR: PyQt6 is required. Run: pip install PyQt6", file=sys.stderr)
        sys.exit(1)


def _enable_crash_traces():
    """On a hard crash (segfault in Qt, the speech engine, …) write every
    thread's Python stack to ~/.config/omnihook/crash.log and the terminal."""
    import faulthandler
    import time
    try:
        d = os.path.expanduser("~/.config/omnihook")
        os.makedirs(d, exist_ok=True)
        f = open(os.path.join(d, "crash.log"), "a", buffering=1)
        f.write(f"--- OmniHook started {time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()}\n")
        faulthandler.enable(file=f, all_threads=True)
        # `kill -USR1 <pid>` writes every thread's stack here without stopping
        # OmniHook: shows where it is stuck if it ever hangs.
        import signal
        if hasattr(signal, "SIGUSR1"):
            faulthandler.register(signal.SIGUSR1, file=f, all_threads=True, chain=False)
        _enable_crash_traces.file = f          # keep it open for the life of the app
    except OSError:
        faulthandler.enable(all_threads=True)


def main():
    args = parse_args()
    # Before logging opens its file: move a OmniHook user's folders over once.
    from pathlib import Path
    from core.migrate import migrate
    moved = migrate(Path(__file__).resolve().parent)
    setup_logging(args.debug, args.log_file)
    for line in moved:
        logging.getLogger("main").info("Rename to OmniHook: %s", line)
    _enable_crash_traces()
    check_dependencies()

    from core.version import __version__
    log = logging.getLogger("main")
    log.info("Starting OmniHook v%s on %s Python %s", __version__, platform.system(), sys.version.split()[0])

    # Qt requires QApplication before any QWidget
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QIcon
    # Fractional display scaling (e.g. 150%, 175%) without rounding: crisp text and icons.
    from PyQt6.QtCore import Qt as _Qt
    from PyQt6.QtGui import QGuiApplication as _QGA
    _QGA.setHighDpiScaleFactorRoundingPolicy(_Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    try:                       # Qt's web view (Messages) must load before the app starts
        from PyQt6 import QtWebEngineWidgets  # noqa: F401
        # (The main window draws with the GPU from the start when Messages is
        # set up, so it doesn't blink: see MainWindow._gpu_from_start.)
    except Exception:
        pass
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("OmniHook")
    qt_app.setApplicationDisplayName("OmniHook")
    qt_app.setApplicationVersion(__version__)
    qt_app.setQuitOnLastWindowClosed(False)  # Stay alive in tray

    _icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "icon_256.png")
    if os.path.exists(_icon_path):
        qt_app.setWindowIcon(QIcon(_icon_path))

    # Log unhandled exceptions instead of silently crashing
    _log = logging.getLogger("main")
    def _excepthook(exc_type, exc_value, exc_tb):
        _log.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
    sys.excepthook = _excepthook

    import traceback
    def _qt_excepthook(exc_type, exc_value, exc_tb):
        _log.critical("Unhandled exception in Qt slot:\n%s",
                      "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    from PyQt6.QtCore import pyqtSignal
    try:
        from PyQt6.QtWidgets import QApplication as _QApp
        _QApp.instance()  # already created above
        import PyQt6.QtCore as _QtCore
        _QtCore.qInstallMessageHandler(
            lambda msg_type, context, msg: _log.debug("Qt: %s", msg)
        )
    except Exception:
        pass

    # Single instance: a second launch just brings the running app forward.
    from core.single_instance import SingleInstance
    instance = SingleInstance()
    if not instance.acquire():
        log.info("OmniHook is already running — asking it to show its window")
        from core.single_instance import show_message
        instance.send(show_message())
        from core.services.tel import number_from
        if number_from(args.link):
            instance.send("tel " + number_from(args.link))
        sys.exit(0)

    if args.ui:
        os.environ["HANDSFREE_UI"] = args.ui

    # After --ui is known, so the new launcher keeps it: a HandsFree
    # launcher/login entry becomes OmniHook's.
    try:                       # a HandsFree launcher/autostart entry becomes OmniHook's
        from core.services import desktop as _desktop
        if _desktop.migrate_launcher():
            log.info("Rename to OmniHook: launcher and login entries updated")
    except Exception:
        log.exception("Could not update the launcher after the rename")
    try:                       # click-to-dial extension: new files after an update
        from core.services import gnome_dial
        if gnome_dial.refresh_if_installed():
            log.info("Click to dial: extension updated (GNOME loads it at the next login)")
    except Exception:
        log.exception("Could not update the click-to-dial extension")

    from core.app import HandsFreeApp
    app = HandsFreeApp(qt_app)
    from core.single_instance import take_show
    instance.message.connect(lambda msg: take_show(msg) and app.show_window())
    # A phone link clicked while OmniHook is running: the number, into the Dialer.
    instance.message.connect(lambda msg: msg.startswith("tel ") and app.open_number(msg[4:].strip()))
    # The new interface opens its window when launched from the app grid;
    # --minimised (used by "Launch at login") always starts in the background.
    app.start(show_window=False if args.minimised else (True if app.uses_next_ui else None))
    from core.services.tel import number_from
    if number_from(args.link):                    # started by a phone link
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(300, lambda: app.open_number(number_from(args.link)))

    sys.exit(qt_app.exec())


if __name__ == "__main__":
    main()
