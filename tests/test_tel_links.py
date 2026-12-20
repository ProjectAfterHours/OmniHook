"""Phone links (tel:) open in the Dialer."""
import types

import pytest
from PyQt6.QtWidgets import QApplication

from core.services import tel


def test_number_from_links():
    assert tel.number_from("tel:+1-330-555-0100") == "+13305550100"
    assert tel.number_from("tel:(330)%20555-0100") == "3305550100"
    assert tel.number_from("TEL:330.555.0100;ext=12") == "3305550100"
    assert tel.number_from("callto://+13305550100") == "+13305550100"
    assert tel.number_from("tel:*86") == "*86"
    assert tel.number_from("tel:") == "" and tel.number_from("tel:abc") == ""
    assert tel.number_from("https://example.com") == "" and tel.number_from("") == ""
    assert len(tel.number_from("tel:" + "1" * 80)) == 32


def test_default_handler(monkeypatch):
    calls = []
    state = {"default": "org.gnome.Calls.desktop"}

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "default":
            state["default"] = cmd[2]
        return types.SimpleNamespace(stdout=state["default"] + "\n")
    monkeypatch.setattr(tel.shutil, "which", lambda n: "/usr/bin/xdg-mime")
    assert not tel.is_default(run)
    assert tel.make_default(run)
    assert ["xdg-mime", "default", "omnihook.desktop", "x-scheme-handler/tel"] in calls
    monkeypatch.setattr(tel.shutil, "which", lambda n: None)
    assert tel.default_handler(run) == "" and not tel.make_default(run)
