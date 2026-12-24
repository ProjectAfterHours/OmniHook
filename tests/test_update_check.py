"""Update check: GitHub's latest release compared with this version; never installs."""
from core.services import update_check as uc


def test_versions_compare_as_numbers():
    assert uc.is_newer("v2.0.10", "2.0.9")
    assert uc.is_newer("2.1.0", "2.0.9")
    assert not uc.is_newer("v2.0.9", "2.0.9")
    assert not uc.is_newer("v2.0.8", "2.0.9")
    assert not uc.is_newer("", "2.0.9")


def test_release_read_from_github_reply():
    r = uc.from_api({"tag_name": "v2.1.0", "html_url": "https://github.com/x/releases/tag/v2.1.0",
                     "assets": [{"name": "a.sha256", "browser_download_url": "s"},
                                {"name": "omnihook_2.1.0_amd64.deb", "browser_download_url": "d"}]})
    assert r == uc.Release("2.1.0", "https://github.com/x/releases/tag/v2.1.0", "d")
    assert uc.from_api({"tag_name": "v3.0.0", "prerelease": True}) is None
    assert uc.from_api({"tag_name": "nightly"}) is None


def test_newer_version_announced_once(qapp_or_none=None):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    rel = uc.Release("99.0.0", "u", "")
    u = uc.UpdateCheck(fetch=lambda: rel)
    seen = []
    u.available.connect(seen.append)
    u.check()
    u.check()
    assert u.newer == rel and seen == [rel]                 # one notification per version
    assert app is not None


def test_up_to_date_and_offline():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    u = uc.UpdateCheck(fetch=lambda: uc.Release("0.0.1", "u", ""))
    u.check()
    assert u.newer is None and not u.error and u.checked_at
    def fail():
        raise OSError("offline")
    u2 = uc.UpdateCheck(fetch=fail)
    u2.check()
    assert u2.error == "offline" and u2.newer is None
    assert app is not None


def test_daily_check_respects_switch_and_last_check(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    calls = []
    u = uc.UpdateCheck(fetch=lambda: calls.append(1) or None)
    uc.set_auto(False)
    u.check_if_due()
    assert calls == []
    uc.set_auto(True)
    u.check_if_due()
    assert calls == [1]
    u.check_if_due()                                        # checked less than a day ago
    assert calls == [1]
    assert app is not None


def test_falls_back_to_release_page_when_rate_limited(monkeypatch):
    import urllib.error
    import urllib.request
    from core.services import update_check as real
    import importlib
    real = importlib.reload(real)                           # the real fetch, not the test stub
    monkeypatch.setattr(real, "apt_source_installed", lambda: False)
    asked = []

    class Resp:
        def __init__(self, url): self.url = url
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def geturl(self): return self.url

    def urlopen(req, timeout=0):
        asked.append(req.full_url)
        if req.full_url == real.API:
            raise urllib.error.HTTPError(req.full_url, 403, "rate limit exceeded", {}, None)
        return Resp(real.RELEASES + "/tag/v2.1.0")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    rel = real.fetch_latest()
    assert rel.version == "2.1.0" and rel.deb_url.endswith("/v2.1.0/omnihook_2.1.0_amd64.deb")
    assert asked == [real.API, real.RELEASES + "/latest"]


def test_pretend_version_only_for_the_check(monkeypatch):
    from core.version import __version__
    monkeypatch.setenv("OMNIHOOK_PRETEND_VERSION", "2.0.1")
    assert uc.current() == "2.0.1" and uc.is_newer("2.0.9")
    assert __version__ != "2.0.1"                          # the app's own version is untouched
    monkeypatch.delenv("OMNIHOOK_PRETEND_VERSION")
    assert uc.current() == __version__


def test_test_start_checks_and_announces_without_waiting(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    calls, seen = [], []
    u = uc.UpdateCheck(fetch=lambda: calls.append(1) or uc.Release("2.0.9", "u", ""))
    u.available.connect(seen.append)
    monkeypatch.setenv("OMNIHOOK_PRETEND_VERSION", "2.0.1")
    u.check_if_due()
    u.check_if_due()                                       # checked a moment ago: still checks
    assert calls == [1, 1] and len(seen) == 2              # and announces each time
    assert app is not None


def test_checks_every_start_unless_switched_off():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    calls = []
    u = uc.UpdateCheck(fetch=lambda: calls.append(1) or None)
    u.check_on_start()
    u.check_on_start()                                     # no daily wait at start
    assert calls == [1, 1]
    uc.set_auto(False)
    u.check_on_start()
    assert calls == [1, 1]
    assert app is not None


PACKAGES = """Package: omnihook
Version: 2.0.9
Filename: ./omnihook_2.0.9_amd64.deb

Package: omnihook
Version: 2.0.11
Filename: ./omnihook_2.0.11_amd64.deb

Package: omnihook
Version: 2.0.10
Filename: ./omnihook_2.0.10_amd64.deb
"""


def test_newest_version_read_from_apt_list():
    r = uc.from_packages(PACKAGES)
    assert r.version == "2.0.11" and r.apt
    assert r.url.endswith("/tag/v2.0.11")
    assert uc.from_packages("") is None
    assert uc.from_packages("Package: other\nVersion: 9.9.9\n") is None


def test_apt_install_checks_the_apt_repository(monkeypatch):
    """Only says "available" once Software Updater can see it."""
    import importlib
    import urllib.request
    from core.services import update_check as real
    real = importlib.reload(real)
    monkeypatch.setattr(real, "apt_source_installed", lambda: True)
    asked = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return PACKAGES.encode()

    def urlopen(req, timeout=0):
        asked.append(req.full_url)
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    rel = real.fetch_latest()
    assert rel.version == "2.0.11" and rel.apt
    assert asked == [real.APT_PACKAGES]                     # not GitHub's releases


def test_apt_repository_down_falls_back_to_github(monkeypatch):
    import importlib
    import urllib.request
    from core.services import update_check as real
    real = importlib.reload(real)
    monkeypatch.setattr(real, "apt_source_installed", lambda: True)

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return b'{"tag_name": "v2.1.0", "html_url": "h", "assets": []}'

    def urlopen(req, timeout=0):
        if req.full_url == real.APT_PACKAGES:
            raise OSError("offline")
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    rel = real.fetch_latest()
    assert rel.version == "2.1.0" and not rel.apt


def test_software_updater_opened(monkeypatch):
    import shutil
    import subprocess
    started = []
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    assert uc.open_software_updater() and started == [["update-manager"]]
    monkeypatch.setattr(shutil, "which", lambda n: None)
    assert not uc.open_software_updater()


def test_previous_version_is_the_one_just_before():
    assert uc.previous_version("2.0.12", ["2.0.12", "2.0.10", "2.0.11", "2.0.9"]) == "2.0.11"
    assert uc.previous_version("2.0.0", ["2.0.0"]) == ""
    assert uc.previous_version("2.0.12", []) == ""


def test_versions_read_from_apt():
    out = ("  omnihook |     2.0.11 | https://x/apt ./ Packages\n"
           "  omnihook |     2.0.10 | https://x/apt ./ Packages\n"
           "  other |     9.9 | https://y ./ Packages\n")
    assert uc.available_versions(lambda cmd: out) == ["2.0.11", "2.0.10"]
    def boom(cmd): raise OSError("no apt")
    assert uc.available_versions(boom) == []


def test_not_installed_through_apt_means_no_going_back(monkeypatch):
    monkeypatch.setattr(uc, "apt_source_installed", lambda: False)
    assert uc.previous_version("2.0.12") == ""


def test_skipped_version_isnt_announced(monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    skip = tmp_path / "omnihook-skip"
    skip.write_text("Package: omnihook\nPin: version 99.0.0\nPin-Priority: -1\n")
    monkeypatch.setattr(uc, "SKIP_FILE", str(skip))
    assert uc.skipped_version() == "99.0.0"
    u = uc.UpdateCheck(fetch=lambda: uc.Release("99.0.0", "u", "", apt=True))
    seen = []
    u.available.connect(seen.append)
    u.check()
    u._thread.wait(3000) if u._thread else None
    QApplication.processEvents()
    assert u.newer is None and seen == []
    u.latest = uc.Release("99.0.1", "u", "", apt=True)       # the fixed release
    assert u.newer is not None


def test_rollback_runs_the_helper_through_pkexec():
    assert uc.rollback_command("2.0.10", "2.0.11") == ["pkexec", uc.ROLLBACK, "2.0.10", "2.0.11"]


def test_rollback_helper_accepts_only_versions():
    import subprocess
    from pathlib import Path
    helper = Path(__file__).resolve().parents[1] / "packaging" / "omnihook-rollback"
    for bad in (["2.0.10;rm -rf /", "2.0.11"], ["2.0.10", "x"], ["", ""], ["2.0.10", "-o foo"]):
        r = subprocess.run(["sh", str(helper), *bad], capture_output=True, text=True)
        assert r.returncode == 2 and "usage" in r.stderr
