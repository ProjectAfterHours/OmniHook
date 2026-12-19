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
