"""Speech engine and model status, install and removal.

The model is a published Vosk archive, downloaded over HTTPS into a fresh
directory and checked before it is unpacked (no absolute paths, no "..", no
links, size limits). Nothing is installed system-wide.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

from core.brand import APP_ID
DATA_DIR = Path.home() / ".local" / "share" / APP_ID
MODELS_DIR = DATA_DIR / "models"
MAX_UNPACKED = 400 * 1024 * 1024


@dataclass(frozen=True)
class ModelSpec:
    key: str
    title: str
    url: str
    folder: str
    approx_mb: int
    language: str = "en-US"


SMALL_EN_US = ModelSpec(
    key="vosk-small-en-us",
    title="English (US), small",
    url="https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
    folder="vosk-model-small-en-us-0.15",
    approx_mb=40,
)
DEFAULT = SMALL_EN_US


def engine_version() -> Optional[str]:
    """Vosk version if the Python package is importable, else None."""
    try:
        from importlib.metadata import version
        import vosk  # noqa: F401
        return version("vosk")
    except Exception:
        return None


def model_path(spec: ModelSpec = DEFAULT, root: Path = None) -> Path:
    return (root or MODELS_DIR) / spec.folder


def model_installed(spec: ModelSpec = DEFAULT, root: Path = None) -> bool:
    p = model_path(spec, root)
    # A Vosk model directory has am/ and conf/ (graph/ too for most models).
    return (p / "am").is_dir() and (p / "conf").is_dir()


def model_size_mb(spec: ModelSpec = DEFAULT, root: Path = None) -> int:
    p = model_path(spec, root)
    if not p.exists():
        return 0
    return round(sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e6)


@dataclass(frozen=True)
class Status:
    engine: Optional[str]
    model: bool
    model_mb: int

    @property
    def ready(self) -> bool:
        return bool(self.engine) and self.model

    @property
    def summary(self) -> str:
        if self.ready:
            return "Ready"
        if not self.engine:
            return "Speech engine not installed"
        return "Speech model not installed"


def status(spec: ModelSpec = DEFAULT, root: Path = None) -> Status:
    return Status(engine_version(), model_installed(spec, root), model_size_mb(spec, root))


class InstallError(Exception):
    pass


def _safe_members(z: zipfile.ZipFile, folder: str):
    total = 0
    for info in z.infolist():
        name = info.filename
        p = Path(name)
        if p.is_absolute() or ".." in p.parts or not p.parts or p.parts[0] != folder:
            raise InstallError(f"Unexpected file in model archive: {name!r}")
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise InstallError(f"Link in model archive: {name!r}")
        total += info.file_size
        if total > MAX_UNPACKED:
            raise InstallError("Model archive is larger than expected")
    return z.infolist()


def install(spec: ModelSpec = DEFAULT, root: Path = None,
            progress: Optional[Callable[[int, int], None]] = None,
            cancel: Optional[threading.Event] = None, opener=urllib.request.urlopen) -> Path:
    """Download and unpack the model. progress(done_bytes, total_bytes)."""
    root = root or MODELS_DIR
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="model-", dir=root))
    try:
        archive = work / "model.zip"
        logger.info("Downloading speech model %s", spec.url)
        with opener(spec.url, timeout=30) as r, open(archive, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise InstallError("Cancelled")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if done > MAX_UNPACKED:
                    raise InstallError("Download is larger than expected")
                if progress:
                    progress(done, total)
        unpack = work / "unpacked"
        unpack.mkdir()
        try:
            with zipfile.ZipFile(archive) as z:
                members = _safe_members(z, spec.folder)
                z.extractall(unpack, members)
        except zipfile.BadZipFile as e:
            raise InstallError("Downloaded file is not a valid model archive") from e
        src = unpack / spec.folder
        if not ((src / "am").is_dir() and (src / "conf").is_dir()):
            raise InstallError("Downloaded archive doesn't contain a speech model")
        dest = model_path(spec, root)
        if dest.exists():
            shutil.rmtree(dest)
        src.rename(dest)
        logger.info("Speech model installed at %s (%d MB)", dest, model_size_mb(spec, root))
        return dest
    finally:
        shutil.rmtree(work, ignore_errors=True)


def remove(spec: ModelSpec = DEFAULT, root: Path = None) -> bool:
    p = model_path(spec, root)
    if not p.exists():
        return False
    shutil.rmtree(p)
    logger.info("Speech model removed (%s)", p)
    return True
