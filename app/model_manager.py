"""Finds the Vosk speech model, or downloads it once with progress reporting.

Search order: explicit folder from settings -> model bundled by the installer
-> previously downloaded copy -> Vosk's own cache folders. Only if none exist
is the model downloaded from alphacephei.com (the official Vosk host).
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from paths import bundled_models_dir, user_models_dir

log = logging.getLogger("chapinator.models")

MODEL_URL = "https://alphacephei.com/vosk/models/{name}.zip"
SPEECH_MODELS = {
    "accurate": ("vosk-model-en-us-0.22-lgraph", "Accurate - en-us 0.22 lgraph (128 MB)"),
    "fast": ("vosk-model-small-en-us-0.15", "Fast - small en-us 0.15 (40 MB)"),
}
_KNOWN = {name for name, _ in SPEECH_MODELS.values()}


def model_name_for(settings) -> str:
    """Model folder name for the chosen quality; a hand-edited custom vosk_model wins."""
    if settings.vosk_model and settings.vosk_model not in _KNOWN:
        return settings.vosk_model
    return SPEECH_MODELS.get(settings.speech_model, SPEECH_MODELS["accurate"])[0]


USER_AGENT = "ISupposeChapinator/1.0"

Progress = Callable[[int, int], None]   # (bytes_done, bytes_total or 0)


class DownloadCancelled(Exception):
    pass


def is_valid_model(path: Path) -> bool:
    return path.is_dir() and ((path / "am").is_dir() or (path / "conf").is_dir())


def find_model(name: str, explicit_path: str = "") -> Path | None:
    if explicit_path:
        p = Path(explicit_path)
        return p if is_valid_model(p) else None
    candidates = [
        bundled_models_dir() / name,
        user_models_dir() / name,
        Path.home() / "AppData" / "Local" / "vosk" / name,
        Path.home() / ".cache" / "vosk" / name,
    ]
    for c in candidates:
        if is_valid_model(c):
            return c
    return None


def download_file(url: str, dest: Path, progress: Progress | None = None,
                  cancel: threading.Event | None = None, timeout: float = 30.0) -> Path:
    """Stream `url` to `dest` (via a .part file). Raises DownloadCancelled."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(part, "wb") as fh:
            while True:
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if total and done != total:
        part.unlink(missing_ok=True)
        raise IOError(f"Download incomplete ({done} of {total} bytes)")
    part.replace(dest)
    return dest


def extract_model(zip_path: Path, name: str, target_root: Path) -> Path:
    target = target_root / name
    with tempfile.TemporaryDirectory(dir=target_root) as tmp:
        with zipfile.ZipFile(zip_path) as zf:
            root = Path(tmp).resolve()
            for member in zf.namelist():  # refuse paths that escape the folder
                if not (root / member).resolve().is_relative_to(root):
                    raise IOError(f"Unsafe path in model archive: {member}")
            zf.extractall(tmp)
        found = next((p for p in [Path(tmp) / name, *Path(tmp).iterdir()] if is_valid_model(p)), None)
        if found is None:
            raise IOError("Downloaded archive does not contain a Vosk model")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(found), str(target))
    return target


def ensure_model(name: str, explicit_path: str = "", progress: Progress | None = None,
                 cancel: threading.Event | None = None) -> Path:
    found = find_model(name, explicit_path)
    if found:
        log.info("Using speech model at %s", found)
        return found
    if explicit_path:
        raise FileNotFoundError(f"No Vosk model in {explicit_path}")
    root = user_models_dir()
    zip_path = root / f"{name}.zip"
    log.info("Downloading speech model %s", name)
    try:
        download_file(MODEL_URL.format(name=name), zip_path, progress, cancel, timeout=60)
        return extract_model(zip_path, name, root)
    finally:
        zip_path.unlink(missing_ok=True)
