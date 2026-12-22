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
