"""Click to dial in any app: installing OmniHook's GNOME Shell extension."""
import json
import types

from core.services import gnome_dial as g

ENV = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}


class FakeGnome:
    """gsettings and gnome-extensions, as far as gnome_dial uses them."""
    def __init__(self):
        self.enabled = ["other@x"]
        self.disabled = [g.UUID]
        self.blocked = False
        self.loaded = False          # GNOME loads new extensions at login
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out, rc = "", 0
        if cmd[:2] == ["gsettings", "get"]:
            key = cmd[3]
            out = {"enabled-extensions": str(self.enabled), "disabled-extensions": str(self.disabled),
                   "disable-user-extensions": "true" if self.blocked else "false"}[key]
        elif cmd[:2] == ["gsettings", "set"]:
            value = eval(cmd[4])
            setattr(self, "enabled" if cmd[3] == "enabled-extensions" else "disabled", value)
        elif cmd[:2] == ["gnome-extensions", "info"]:
            rc = 0 if self.loaded else 2
            out = "  Enabled: Yes\n  State: ACTIVE\n" if self.loaded else ""
        return types.SimpleNamespace(returncode=rc, stdout=out)


def test_extension_files():
    meta = json.loads((g.SOURCE / "metadata.json").read_text())
    assert meta["uuid"] == g.UUID and "50" in meta["shell-version"]
    assert (g.SOURCE / "schemas" / "gschemas.compiled").is_file()
    assert "<Super><Shift>p" in (g.SOURCE / "schemas" /
                                 "org.gnome.shell.extensions.omnihook-dial.gschema.xml").read_text()
    js = (g.SOURCE / "extension.js").read_text()
    assert "St.ClipboardType.PRIMARY" in js and "tel:" in js


def test_install_needs_login_then_on_then_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(g.shutil, "which", lambda n: f"/usr/bin/{n}")
    gn = FakeGnome()
    assert g.status(gn, ENV) == g.OFF
    assert g.install(gn, ENV) == g.NEEDS_LOGIN
    dest = tmp_path / "gnome-shell" / "extensions" / g.UUID
    assert (dest / "extension.js").is_file()
    assert gn.enabled == ["other@x", g.UUID] and gn.disabled == []
    gn.loaded = True                                   # after logging back in
    assert g.status(gn, ENV) == g.ON
    gn.blocked = True
    assert g.status(gn, ENV) == g.BLOCKED
    gn.blocked = False
    gn.enabled = ["other@x"]                           # switched off in GNOME Extensions
    gn.disabled = [g.UUID]
    assert g.status(gn, ENV) == g.DISABLED
    assert g.enable(gn, ENV) == g.ON and gn.disabled == []
    assert g.remove(gn, ENV) == g.OFF
    assert not dest.exists() and gn.enabled == ["other@x"]


def test_unavailable_outside_gnome(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    gn = FakeGnome()
    assert g.status(gn, {"XDG_CURRENT_DESKTOP": "KDE"}) == g.UNAVAILABLE
    assert g.install(gn, {"XDG_CURRENT_DESKTOP": "KDE"}) == g.UNAVAILABLE
    assert not (tmp_path / "gnome-shell").exists()


def test_refresh_after_update(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert not g.refresh_if_installed()                # not installed: nothing to do
    g._copy()
    assert not g.refresh_if_installed()                # same files
    (tmp_path / "gnome-shell" / "extensions" / g.UUID / "extension.js").write_text("old")
    assert g.refresh_if_installed()
    assert (tmp_path / "gnome-shell" / "extensions" / g.UUID / "extension.js").read_text() == \
        (g.SOURCE / "extension.js").read_text()


def test_placeholder_extensions_launcher_is_skipped(tmp_path):
    stub = tmp_path / "stub.desktop"
    stub.write_text("[Desktop Entry]\nName=Extensions\nExec=false\nNoDisplay=true\n")
    real = tmp_path / "real.desktop"
    real.write_text("[Desktop Entry]\nName=Extension Manager\nExec=extension-manager %U\n")
    assert not g._runnable(str(stub)) and g._runnable(str(real))
    assert not g._runnable(str(tmp_path / "missing.desktop"))
