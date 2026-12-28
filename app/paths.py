"""Filesystem locations, valid both from source and inside a PyInstaller bundle."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_DIR_NAME = "ISupposeChapinator"
PHRASE_FILE = "i_suppose_chap.wav"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Folder holding bundled read-only data (assets/, models/)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def bundled_phrase() -> Path | None:
    p = resource_dir() / "assets" / PHRASE_FILE
    return p if p.is_file() else None


def bundled_voices() -> list[dict]:
    """Pre-rendered neural voices from the build (assets/voices/voices.json)."""
    folder = resource_dir() / "assets" / "voices"
    try:
        data = json.loads((folder / "voices.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    voices = []
    for v in data.get("voices", []):
        path = folder / str(v.get("file", ""))
        if path.is_file() and v.get("id") and v.get("label"):
            lines = {}
            for line_id, rel in (v.get("lines") or {}).items():
                lp = folder / str(rel)
                if lp.is_file():
                    lines[str(line_id)] = str(lp)
            voices.append({**v, "path": str(path), "lines": lines, "default": v.get("id") == data.get("default")})
    return voices


def bundled_models_dir() -> Path:
    return resource_dir() / "models"


def local_data_dir() -> Path:
    """Per-user, non-roaming data (downloaded models, logs)."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    d = Path(base) / APP_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def user_models_dir() -> Path:
    d = local_data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_dir() -> Path:
    d = local_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def relaunch_command() -> str:
    """Command line that starts this app again (used after a reboot)."""
    if is_frozen():
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve().parent / "app.py"}"'
