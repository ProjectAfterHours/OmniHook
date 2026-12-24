"""Tells you when a newer OmniHook is published.

Asks GitHub for ProjectAfterHours/OmniHook's latest release (nothing about
you or your phone is sent: only the app name and version, as the User-Agent),
each time OmniHook starts and once a day while it runs, and when you click
"Check now". OmniHook never installs
anything itself: a newer version is shown in Settings › About, with a link
to its release page and the .deb.
"""
from __future__ import annotations

import json
import os
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from core.config import load_pref, save_pref
from core.version import __version__

logger = logging.getLogger(__name__)

RELEASES = "https://github.com/ProjectAfterHours/OmniHook/releases"
API = "https://api.github.com/repos/ProjectAfterHours/OmniHook/releases/latest"
TIMEOUT_S = 10
DAY_S = 24 * 3600


APT_SOURCE = "/etc/apt/sources.list.d/omnihook.sources"   # installed by the .deb
APT_PACKAGES = "https://projectafterhours.github.io/OmniHook/apt/Packages"


@dataclass(frozen=True)
class Release:
    version: str        # "2.1.0"
    url: str            # its release page
    deb_url: str        # the .deb, or "" if it has none
    apt: bool = False   # in OmniHook's apt repository: Software Updater installs it


def apt_source_installed() -> bool:
    return os.path.exists(APT_SOURCE)


def from_packages(text: str, skip=()) -> Optional[Release]:
    """The newest omnihook in an apt Packages list, leaving out skipped ones."""
    best = None
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if (fields.get("Package") == "omnihook" and parse(fields.get("Version", ""))
                and fields["Version"] not in skip):
            if best is None or parse(fields["Version"]) > parse(best):
                best = fields["Version"]
    if best is None:
        return None
    return Release(best, f"{RELEASES}/tag/v{best}",
                   f"{RELEASES}/download/v{best}/omnihook_{best}_amd64.deb", apt=True)


def current() -> str:
    """This copy's version. OMNIHOOK_PRETEND_VERSION=2.0.1 makes only the update
    check think it's older, to see what an available update looks like."""
    return os.environ.get("OMNIHOOK_PRETEND_VERSION", "").strip() or __version__


def parse(v: str) -> tuple[int, ...]:
    """"2.0.12" → (2, 0, 12, 0); "2.0.12.1" (a fix for 2.0.12) → (2, 0, 12, 1).
    Compared as numbers: 2.0.12 < 2.0.12.1 < 2.0.13, and 2.1.99 < 2.1.100."""
    parts = [int(p) for p in re.findall(r"\d+", (v or "").lstrip("v"))[:4]]
    return tuple(parts + [0] * (4 - len(parts))) if parts else ()


def fix_of(v: str) -> str:
    """"2.0.12.1" → "2.0.12" (the version it fixes); "" for an ordinary release."""
    p = parse(v)
    return ".".join(str(n) for n in p[:3]) if p and p[3] else ""


def kind_note(v: str) -> str:
    """"A fix for 2.0.12. " for a fix release, "" otherwise: said first."""
    base = fix_of(v)
    return f"A fix for {base}. " if base else ""


def describe(v: str) -> str:
    """"OmniHook 2.0.13", or "OmniHook 2.0.12.1, a fix for 2.0.12"."""
    base = fix_of(v)
    return f"OmniHook {v}, a fix for {base}" if base else f"OmniHook {v}"


def is_newer(remote: str, local: str = "") -> bool:
    r = parse(remote)
    return bool(r) and r > parse(local or current())


def from_api(data: dict) -> Optional[Release]:
    tag = data.get("tag_name") or ""
    if not parse(tag) or data.get("draft") or data.get("prerelease"):
        return None
    deb = next((a.get("browser_download_url", "") for a in data.get("assets") or []
                if str(a.get("name", "")).endswith(".deb")), "")
    return Release(tag.lstrip("v"), data.get("html_url") or RELEASES, deb)


def from_page_url(url: str) -> Optional[Release]:
    """…/releases/tag/v2.1.0 (where …/releases/latest leads) → that release."""
    m = re.search(r"/releases/tag/(v?[\d.]+)$", url or "")
    if not m:
        return None
    tag = m.group(1)
    v = tag.lstrip("v")
    return Release(v, url, f"{RELEASES}/download/{tag}/omnihook_{v}_amd64.deb")


def fetch_latest() -> Optional[Release]:
    headers = {"User-Agent": f"OmniHook/{__version__}"}
    if apt_source_installed():
        # What Software Updater will see: the signed apt repository's list
        try:
            req = urllib.request.Request(APT_PACKAGES, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                rel = from_packages(r.read().decode("utf-8", "replace"), skipped_versions())
            if rel is not None:
                return rel
        except Exception as e:
            logger.info("Update check: apt repository unavailable (%s); asking GitHub", e)
    try:
        req = urllib.request.Request(API, headers={**headers, "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return from_api(json.loads(r.read().decode()))
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
    # GitHub's API allows 60 requests an hour per internet address, shared by
    # everything on the network; the release page has no such limit.
    req = urllib.request.Request(f"{RELEASES}/latest", headers=headers, method="HEAD")
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return from_page_url(r.geturl())


# ── going back one version ──────────────────────────────────────────────────
ROLLBACK = "/usr/lib/omnihook/omnihook-rollback"      # packaging/omnihook-rollback
SKIP_FILE = "/etc/apt/preferences.d/omnihook-skip"    # it writes this


def skipped_versions() -> list[str]:
    """Every version "Go back" told apt to skip (oldest first)."""
    try:
        with open(SKIP_FILE) as f:
            return re.findall(r"^Pin:\s*version\s+(\S+)", f.read(), re.M)
    except OSError:
        return []


def skipped_version() -> str:
    """The version most recently gone back from, or ""."""
    s = skipped_versions()
    return s[-1] if s else ""


def installed_version() -> str:
    """A different OmniHook installed underneath this running one (Software
    Updater replaced the files), or "". Only for installed copies: a git
    checkout's VERSION changes while developing."""
    from core import version
    from core.services.desktop import PACKAGED
    if not PACKAGED:
        return ""
    try:
        v = version._VERSION_FILE.read_text().strip()
    except OSError:
        return ""                          # mid-upgrade, or removed
    return v if parse(v) and v != __version__ else ""


def went_back_from() -> str:
    """The version "Go back" left, if it's newer than this one and we haven't
    asked about it yet: OmniHook asks once what went wrong."""
    newer = [v for v in skipped_versions() if parse(v) > parse(__version__)]
    if not newer:
        return ""
    v = max(newer, key=parse)
    return "" if load_pref("go_back_asked", "") == v else v


def asked_about(version: str) -> None:
    save_pref("go_back_asked", version)


def available_versions(run=None) -> list[str]:
    """Every OmniHook version apt can install, from its sources."""
    import subprocess
    run = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout)
    try:
        out = run(["apt-cache", "madison", "omnihook"])
    except Exception:
        return []
    found = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 2 and parts[0] == "omnihook" and parse(parts[1]):
            found.append(parts[1])
    return found


def previous_version(installed: str = "", versions: Optional[list] = None) -> str:
    """The version just before the installed one that apt can install, or ""
    (not installed through apt, or nothing older)."""
    installed = installed or __version__              # the real one, never the pretend one
    if versions is None:
        if not (apt_source_installed() and os.path.exists(ROLLBACK)):
            return ""
        versions = available_versions()
    older = [v for v in versions if parse(v) < parse(installed)]
    return max(older, key=parse) if older else ""


def rollback_command(to: str, skip: str = "") -> list[str]:
    """pkexec: GNOME asks for the password, then the helper runs as root."""
    return ["pkexec", ROLLBACK, to, skip or __version__]


def open_software_updater() -> bool:
    """Ubuntu's Software Updater: it checks its sources (OmniHook's included)
    and installs the update. False if it isn't there."""
    import shutil
    import subprocess
    if not shutil.which("update-manager"):
        return False
    subprocess.Popen(["update-manager"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return True


def auto_enabled() -> bool:
    return bool(load_pref("update_check", True))


def set_auto(on: bool) -> None:
    save_pref("update_check", bool(on))


class _Fetch(QThread):
    done = pyqtSignal(object, str)      # Release | None, error

    def run(self):
        try:
            self.done.emit(fetch_latest(), "")
        except Exception as e:
            self.done.emit(None, str(e) or type(e).__name__)


class UpdateCheck(QObject):
    """One per app. result(release_or_None, error) after each check;
    available(release) once per newer version, for a notification."""
    result = pyqtSignal(object, str)
    available = pyqtSignal(object)

    def __init__(self, parent=None, fetch=None):
        super().__init__(parent)
        self._fetch = fetch             # tests: a function returning a Release
        self._thread: Optional[_Fetch] = None
        self.latest: Optional[Release] = None
        self.error = ""
        self.checked_at = 0.0

    @property
    def busy(self) -> bool:
        return self._thread is not None

    @property
    def newer(self) -> Optional[Release]:
        rel = self.latest
        if rel is None or not is_newer(rel.version) or rel.version in skipped_versions():
            return None                    # a version you went back from isn't "available"
        return rel

    def check_on_start(self) -> None:
        """Every start (when switched on): a newer release shows up as soon as
        OmniHook opens."""
        if auto_enabled():
            self.check()

    def check_if_due(self) -> None:
        """At start-up and then daily: only when switched on and a day has passed."""
        if not auto_enabled():
            return
        last = float(load_pref("update_checked_at", 0) or 0)
        pretending = current() != __version__      # a test start: don't wait a day
        if pretending or time.time() - last >= DAY_S:
            self.check()

    def check(self) -> None:
        if self.busy:
            return
        if self._fetch is not None:
            try:
                self._finish(self._fetch(), "")
            except Exception as e:
                self._finish(None, str(e))
            return
        self._thread = _Fetch(self)
        self._thread.done.connect(self._finish)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _finish(self, rel, err: str):
        self._thread = None
        self.checked_at = time.time()
        self.error = err
        if err:
            logger.info("Update check: couldn't reach GitHub (%s)", err)
        else:
            self.latest = rel
            save_pref("update_checked_at", self.checked_at)
            new = self.newer
            logger.info("Update check: %s", f"{new.version} available" if new else "up to date")
            if new and (current() != __version__
                        or load_pref("update_announced", "") != new.version):
                save_pref("update_announced", new.version)
                self.available.emit(new)
        self.result.emit(self.latest, err)
