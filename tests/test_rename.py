"""The HandsFree → OmniHook rename moves a user's folders and launcher once."""
import os
from pathlib import Path

import pytest

import core.migrate as mig
from core.services import desktop


@pytest.fixture
def home(tmp_path, monkeypatch):
    for var, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                     ("XDG_CACHE_HOME", "cache")):
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.setattr(mig, "other_copy_running", lambda root, me=None: False)
    return tmp_path


def test_moves_folders_and_renames_log(home):
    old = home / "config" / "handsfree"
    (old / "messages").mkdir(parents=True)
    (old / "contacts.db").write_text("db")
    (old / "handsfree.log").write_text("log")
    (old / "handsfree.log.1").write_text("old log")
    (home / "data" / "handsfree" / "models").mkdir(parents=True)
    (home / "config" / "HandsFree").mkdir(parents=True)
    (home / "config" / "HandsFree" / "HandsFree.conf").write_text("geo")
    done = mig.migrate(Path("/nowhere"))
    new = home / "config" / "omnihook"
    assert (new / "contacts.db").read_text() == "db"
    assert (new / "messages").is_dir()
    assert (new / "omnihook.log").read_text() == "log"
    assert (new / "omnihook.log.1").exists()
    assert (home / "data" / "omnihook" / "models").is_dir()
    assert (home / "config" / "OmniHook" / "OmniHook.conf").read_text() == "geo"
    assert not old.exists() and len(done) == 3


def test_never_overwrites_and_runs_once(home):
    (home / "config" / "handsfree").mkdir(parents=True)
    (home / "config" / "handsfree" / "contacts.db").write_text("old")
    (home / "config" / "omnihook").mkdir(parents=True)
    (home / "config" / "omnihook" / "contacts.db").write_text("new")
    assert mig.migrate(Path("/nowhere")) == []
    assert (home / "config" / "omnihook" / "contacts.db").read_text() == "new"
    assert (home / "config" / "handsfree" / "contacts.db").read_text() == "old"


def test_skipped_while_old_copy_runs(home, monkeypatch):
    (home / "config" / "handsfree").mkdir(parents=True)
    monkeypatch.setattr(mig, "other_copy_running", lambda root, me=None: True)
    assert mig.migrate(Path("/nowhere"))[0].startswith("skipped")
    assert (home / "config" / "handsfree").is_dir()


def test_launcher_and_autostart_swapped(home):
    apps = home / "data" / "applications"
    auto = home / "config" / "autostart"
    icon = home / "data" / "icons" / "hicolor" / "256x256" / "apps"
    for d in (apps, auto, icon):
        d.mkdir(parents=True)
    (apps / "handsfree.desktop").write_text("old")
    (auto / "handsfree.desktop").write_text("old")
    (icon / "handsfree.png").write_bytes(b"old")
    assert desktop.migrate_launcher()
    assert (apps / "omnihook.desktop").exists() and not (apps / "handsfree.desktop").exists()
    assert (auto / "omnihook.desktop").exists() and not (auto / "handsfree.desktop").exists()
    assert (icon / "omnihook.png").exists() and not (icon / "handsfree.png").exists()
    assert not desktop.migrate_launcher()            # nothing left to do


def test_no_launcher_is_left_alone(home):
    assert not desktop.migrate_launcher()
    assert not (home / "data" / "applications").exists()


def test_launcher_rebuilds_an_existing_icon_index(home, monkeypatch):
    import subprocess
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: calls.append(cmd))
    icons = home / "data" / "icons" / "hicolor"
    desktop.install_launcher()
    assert calls == []                                   # no index: nothing to do
    (icons / "icon-theme.cache").write_bytes(b"x")
    desktop.install_launcher()
    assert calls and calls[0][0] == "gtk-update-icon-cache"


def test_new_launcher_keeps_the_interface(home, monkeypatch):
    monkeypatch.setenv("HANDSFREE_UI", "next")
    (home / "data" / "applications").mkdir(parents=True)
    (home / "data" / "applications" / "handsfree.desktop").write_text("old")
    desktop.migrate_launcher()
    assert "--ui next" in (home / "data" / "applications" / "omnihook.desktop").read_text()


def test_old_updater_is_off():
    """It pulled from the original HandsFree project; OmniHook must not."""
    import core.updater as up
    assert up.UPDATES_ENABLED is False
    failed = []
    t = up.UpdateApplier()
    t.failed.connect(failed.append)
    t.run()                                   # synchronously: no git pull
    assert failed == [up.UPDATES_OFF_MESSAGE]
    assert up.apply_update_linux() is None


def test_omnihook_interface_is_the_default():
    from core.config import UIConfig
    assert UIConfig().shell == "next"


def test_installed_copy_uses_the_omnihook_command(home, monkeypatch):
    monkeypatch.setattr(desktop, "PACKAGED", True)
    monkeypatch.delenv("HANDSFREE_UI", raising=False)
    assert desktop.exec_command("--minimised") == "omnihook --minimised"
    (home / "data" / "applications").mkdir(parents=True)
    (home / "data" / "applications" / "handsfree.desktop").write_text("old")
    assert desktop.migrate_launcher()
    assert list((home / "data" / "applications").iterdir()) == []   # system launcher is used


def test_second_launch_hands_over_gnomes_activation_token():
    from core.single_instance import show_message, take_show, TOKEN_VAR
    assert show_message({}) == "show"
    msg = show_message({TOKEN_VAR: "gnome-shell/OmniHook/1234-5-host_TIME1"})
    assert msg == "show gnome-shell/OmniHook/1234-5-host_TIME1"
    env = {}
    assert take_show(msg, env) and env[TOKEN_VAR] == "gnome-shell/OmniHook/1234-5-host_TIME1"
    env = {}
    assert take_show("show", env) and env == {}
    assert not take_show("hello", env)
