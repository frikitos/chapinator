"""In-app updates from the project's GitHub Releases.

check() asks GitHub's public API for the latest release. If it is newer than this build,
download() fetches Chapinator-Setup.exe to the temp folder (verifying its size and, when GitHub
provides one, its SHA-256 digest), and install() runs it silently and starts the new version
when it finishes. The installer is per-user, so no administrator prompt appears.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger("chapinator.update")

REPO = os.environ.get("CHAPINATOR_UPDATE_REPO", "frikitos/chapinator")
API = "https://api.github.com/repos/{repo}/releases/latest"
ASSET = "Chapinator-Setup.exe"
USER_AGENT = "ISupposeChapinator-updater"


@dataclass
class Release:
    version: str          # "1.8.0"
    url: str              # installer download
    size: int
    sha256: str           # "" if GitHub gave no digest
    notes: str
    page: str


def parse_version(text: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def check(current: str, timeout: float = 10.0) -> Release | None:
    """The latest release if it is newer than `current`, else None. Raises on network errors."""
    req = urllib.request.Request(API.format(repo=REPO), headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    if data.get("draft") or data.get("prerelease"):
        return None
    version = str(data.get("tag_name", "")).lstrip("vV")
    if not version or not is_newer(version, current):
        return None
    asset = next((a for a in data.get("assets", []) if a.get("name") == ASSET), None)
    if asset is None:
        log.info("Release %s has no %s yet", version, ASSET)
        return None
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
    notes = str(data.get("body") or "").strip()
    return Release(version, str(asset["browser_download_url"]), int(asset.get("size") or 0), sha, notes,
                   str(data.get("html_url") or ""))


def download(rel: Release, progress: Callable[[int, int], None] | None = None,
             folder: Path | None = None) -> Path:
    folder = folder or Path(tempfile.gettempdir())
    dest = folder / f"Chapinator-Setup-{rel.version}.exe"
    part = dest.with_suffix(".part")
    sha = hashlib.sha256()
    got = 0
    req = urllib.request.Request(rel.url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or rel.size or 0)
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            sha.update(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    try:
        if rel.size and got != rel.size:
            raise IOError(f"download was incomplete ({got} of {rel.size} bytes)")
        if rel.sha256 and sha.hexdigest() != rel.sha256:
            raise IOError("the download failed its integrity check")
        with open(part, "rb") as fh:
            if fh.read(2) != b"MZ":
                raise IOError("the download is not a Windows program")
    except Exception:
        part.unlink(missing_ok=True)
        raise
    part.replace(dest)
    return dest


def install(installer: Path, relaunch: str | None = None) -> None:
    """Run the installer silently in the background, then start the app again. Caller then exits."""
    if os.name != "nt":
        raise RuntimeError("Updating needs Windows")
    exe = relaunch or (sys.executable if getattr(sys, "frozen", False) else "")
    args = f'"{installer}" /SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS'
    # Wait a moment so this process has exited, install, then relaunch the (new) app.
    script = f'ping -n 3 127.0.0.1 >nul & start "" /wait {args}'
    if exe:
        script += f' & start "" "{exe}"'
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd.exe", "/c", script], creationflags=flags, close_fds=True)
    log.info("Update installer started: %s", installer)
