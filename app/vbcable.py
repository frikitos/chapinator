"""VB-CABLE detection and guided installation.

VB-CABLE is made by VB-Audio Software. Chapinator does not ship the driver: on
request it downloads the official package from vb-audio.com and launches the
official setup, which asks Windows for administrator approval.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
import zipfile
from pathlib import Path

from model_manager import Progress, download_file
from paths import relaunch_command

log = logging.getLogger("chapinator.vbcable")

OFFICIAL_PAGE = "https://vb-audio.com/Cable/"
DRIVER_ZIP_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip"
ATTRIBUTION = ("VB-CABLE is made by VB-Audio Software (vb-audio.com). "
               "VB-CABLE is a donationware, all participations are welcome.")
RUNONCE_KEY = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"
RUNONCE_VALUE = "ISupposeChapinator"


def find_cable(output_names: list[str], input_names: list[str]) -> tuple[str | None, str | None]:
    """Return (playback side 'CABLE Input', recording side 'CABLE Output') of the main cable."""
    def pick(names: list[str], prefix: str) -> str | None:
        exact = [n for n in names if n.lower().startswith(prefix) and "vb-audio" in n.lower()]
        loose = [n for n in names if n.lower().startswith(prefix)]
        return (exact or loose or [None])[0]
    return pick(output_names, "cable input"), pick(input_names, "cable output")


def is_cable(name: str) -> bool:
    lowered = name.lower()
    return "vb-audio" in lowered or lowered.startswith("cable ")


def download_driver(workdir: Path, progress: Progress | None = None,
                    cancel: threading.Event | None = None) -> Path:
    zip_path = workdir / "VBCABLE_Driver_Pack45.zip"
    download_file(DRIVER_ZIP_URL, zip_path, progress, cancel, timeout=60)
    return zip_path


def extract_setup(zip_path: Path, workdir: Path) -> Path:
    out = workdir / "VBCABLE"
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        root = out.resolve()
        for member in zf.namelist():
            if not (root / member).resolve().is_relative_to(root):
                raise IOError(f"Unsafe path in archive: {member}")
        zf.extractall(out)
    exes = sorted(out.rglob("*.exe"))
    machine = platform.machine().lower()
    want = "arm64" if "arm" in machine else "x64"
    for exe in exes:
        if "setup" in exe.name.lower() and want in exe.name.lower():
            return exe
    for exe in exes:
        if "setup" in exe.name.lower():
            return exe
    raise FileNotFoundError("The VB-CABLE package did not contain a setup program")


def launch_elevated(exe: Path) -> tuple[bool, str]:
    """Start the official setup with a UAC prompt. Returns (started, message)."""
    if os.name != "nt":
        return False, "Windows only"
    import ctypes
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), None, str(exe.parent), 1)
    if rc > 32:
        return True, "VB-CABLE setup started"
    if rc == 5:
        return False, "Administrator approval was declined"
    return False, f"Could not start setup (code {rc})"


def schedule_relaunch_after_reboot() -> bool:
    """Reopen Chapinator once after the next sign-in (HKCU RunOnce, removed by Windows after use)."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUNONCE_KEY) as key:
            winreg.SetValueEx(key, RUNONCE_VALUE, 0, winreg.REG_SZ, relaunch_command())
        return True
    except OSError as exc:
        log.warning("Could not schedule relaunch: %s", exc)
        return False


def reboot_now(delay_s: int = 15) -> None:
    subprocess.run(["shutdown", "/r", "/t", str(delay_s), "/c",
                    "Restarting to finish installing VB-CABLE. I Suppose Chapinator will reopen."],
                   check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def default_playback_name(pa) -> str:
    try:
        return str(pa.get_default_wasapi_device(d_out=True)["name"])
    except Exception:
        return ""
