import pytest


@pytest.fixture(autouse=True)
def _no_desktop_dnd(monkeypatch):
    """Tests run as if GNOME Do Not Disturb is off and never start a real
    `gsettings monitor`, whatever this desktop's setting is."""
    from core.services import dnd
    monkeypatch.setattr(dnd, "_gsettings", lambda: None)


@pytest.fixture(autouse=True)
def _no_messages_web(monkeypatch):
    """Tests never load Google Messages or touch its stored pairing."""
    from ui.shell.pages import messages
    monkeypatch.setattr(messages, "enabled", lambda: False)
    monkeypatch.setattr(messages, "save_pref", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_speech_note(monkeypatch):
    """Tests never start or talk to the real Speech Note."""
    from core.services import dictation
    monkeypatch.setattr(dictation.SpeechNoteBus, "installed", lambda self: False)
    from core.services import speech_note_setup as sn
    monkeypatch.setattr(sn, "status", lambda: sn.UNAVAILABLE)
    monkeypatch.setattr(sn, "flatpak_installed", lambda: False)
    monkeypatch.setattr(sn, "download_size", lambda: "")


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """Tests never ask GitHub for releases."""
    from core.services import update_check
    from ui.shell import main_window as mw
    monkeypatch.setattr(mw.ShellWindow, "CHECK_UPDATES", False)
    def offline():
        raise OSError("no network in tests")
    monkeypatch.setattr(update_check, "fetch_latest", offline)
    monkeypatch.setattr(mw.ShellWindow, "ASK_AFTER_GOING_BACK", False)
    monkeypatch.setattr(mw.ShellWindow, "WATCH_INSTALLED", False)
    monkeypatch.setattr(mw.ShellWindow, "WATCH_CHARGING", False)
    from ui.shell.pages import dialer
    monkeypatch.setattr(dialer.DialerPage, "REFRESH_SCREEN", False)   # no adb in tests
    monkeypatch.setattr(update_check, "installed_version", lambda: "")
    monkeypatch.setattr(update_check, "SKIP_FILE", "/nonexistent/omnihook-skip")   # not this computer's


@pytest.fixture(autouse=True)
def _silent_chimes(monkeypatch):
    """Tests never play sounds; what would have played is recorded."""
    from audio import chime
    played: list[str] = []
    monkeypatch.setattr(chime, "play", played.append)
    return played


@pytest.fixture(autouse=True)
def _private_config(tmp_path, monkeypatch):
    """Tests never read or write the real settings folder (~/.config/omnihook):
    config.toml, prefs.json, known_devices.json and the contacts database all
    point into this test's own temporary folder."""
    import core.config as cfg
    d = tmp_path / "omnihook-config"
    monkeypatch.setattr(cfg, "CONFIG_DIR", d)
    monkeypatch.setattr(cfg, "CONFIG_FILE", d / "config.toml")
    monkeypatch.setattr(cfg, "DB_FILE", d / "contacts.db")
    monkeypatch.setattr(cfg, "LOG_FILE", d / "omnihook.log")
    monkeypatch.setattr(cfg, "_PREFS_FILE", d / "prefs.json")
    from ui.shell.pages import messages
    monkeypatch.setattr(messages, "PROFILE_DIR", d / "messages")
