"""GNOME Do Not Disturb: incoming calls arrive quietly."""
import subprocess
import types

import pytest

from core.services import dnd


@pytest.mark.parametrize("out,code,want", [("false\n", 0, True), ("true\n", 0, False),
                                           ("", 1, False)])
def test_reads_gnome_setting(monkeypatch, out, code, want):
    monkeypatch.setattr(dnd.shutil, "which", lambda n: "/usr/bin/gsettings")
    seen = []

    def run(args, **kw):
        seen.append(args)
        return types.SimpleNamespace(returncode=code, stdout=out)
    monkeypatch.setattr(dnd.subprocess, "run", run)
    assert dnd.do_not_disturb() is want
    assert seen[0][1:] == ["get", "org.gnome.desktop.notifications", "show-banners"]


def test_off_without_gsettings(monkeypatch):
    monkeypatch.setattr(dnd.shutil, "which", lambda n: None)
    assert dnd.do_not_disturb() is False


def test_off_when_gsettings_hangs(monkeypatch):
    monkeypatch.setattr(dnd.shutil, "which", lambda n: "/usr/bin/gsettings")

    def run(*a, **k):
        raise subprocess.TimeoutExpired("gsettings", 1.5)
    monkeypatch.setattr(dnd.subprocess, "run", run)
    assert dnd.do_not_disturb() is False
