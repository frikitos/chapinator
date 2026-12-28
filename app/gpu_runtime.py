"""NVIDIA GPU support for Whisper (faster-whisper / CTranslate2).

CTranslate2's Windows build already speaks CUDA and ships the cuDNN loader (cudnn64_9.dll,
version 9.10.2). What it needs on top are NVIDIA's own libraries: cuBLAS and the cuDNN
sub-libraries (plus NVRTC, which some cuDNN engines compile with). They are large (~1.3 GB),
so they are not in the installer: when the user opts in, they are downloaded once from
NVIDIA's official Python packages on PyPI, checked against pinned SHA-256 hashes, and only the
DLLs are kept in %LOCALAPPDATA%\\ISupposeChapinator\\gpu-cuda12. Nothing else is installed and
no administrator rights are needed. The graphics driver itself (nvcuda.dll) comes from the
user's normal NVIDIA driver.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from paths import local_data_dir

log = logging.getLogger("chapinator.gpu")

Progress = Callable[[int, int], None]

# (package, version, wheel file, sha256, bytes, DLLs to keep)
# cuDNN must match the cudnn64_9.dll bundled with CTranslate2 (9.10.2.21).
PACKAGES = [
    ("nvidia-cuda-nvrtc-cu12", "12.9.86", "nvidia_cuda_nvrtc_cu12-12.9.86-py3-none-win_amd64.whl",
     "72972ebdcf504d69462d3bcd67e7b81edd25d0fb85a2c46d3ea3517666636349", 76_000_000,
     ("nvrtc64_120_0.dll", "nvrtc-builtins64_129.dll")),
    ("nvidia-cublas-cu12", "12.9.1.4", "nvidia_cublas_cu12-12.9.1.4-py3-none-win_amd64.whl",
     "1e5fee10662e6e52bd71dec533fbbd4971bb70a5f24f3bc3793e5c2e9dc640bf", 553_000_000,
     ("cublas64_12.dll", "cublasLt64_12.dll")),
    ("nvidia-cudnn-cu12", "9.10.2.21", "nvidia_cudnn_cu12-9.10.2.21-py3-none-win_amd64.whl",
     "c6288de7d63e6cf62988f0923f96dc339cea362decb1bf5b3141883392a7d65e", 693_000_000,
     ("cudnn_graph64_9.dll", "cudnn_ops64_9.dll", "cudnn_heuristic64_9.dll", "cudnn_engines_precompiled64_9.dll",
      "cudnn_engines_runtime_compiled64_9.dll", "cudnn_cnn64_9.dll", "cudnn_adv64_9.dll")),
]
REQUIRED = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll",
            "cudnn_graph64_9.dll")
DOWNLOAD_BYTES = sum(p[4] for p in PACKAGES)
PYPI_JSON = "https://pypi.org/pypi/{name}/{version}/json"
USER_AGENT = "ISupposeChapinator (+https://github.com/frikitos/chapinator)"

_activated = False
_lock = threading.Lock()


def runtime_dir() -> Path:
    return local_data_dir() / "gpu-cuda12"


def runtime_ready() -> bool:
    d = runtime_dir()
    return all((d / name).is_file() for name in REQUIRED)


def cuda_device_count() -> int:
    """Number of NVIDIA GPUs the driver reports (0 if none, no driver, or not Windows/Linux CUDA)."""
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count())
    except Exception as exc:  # no driver, broken install, ...
        log.debug("CUDA probe failed: %s", exc)
        return 0


def gpu_name() -> str:
    """Friendly GPU name from nvidia-smi when available, else a generic label."""
    exe = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    try:
        import subprocess
        flags = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW
        out = subprocess.run([exe, "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True,
                             timeout=4, creationflags=flags)
        name = out.stdout.strip().splitlines()[0].strip() if out.returncode == 0 and out.stdout.strip() else ""
        return name or "NVIDIA graphics card"
    except Exception:
        return "NVIDIA graphics card"


def _wheel_url(name: str, version: str, filename: str) -> str:
    req = urllib.request.Request(PYPI_JSON.format(name=name, version=version), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    for f in data.get("urls", []):
        if f.get("filename") == filename:
            return f["url"]
    raise IOError(f"{filename} is no longer listed on PyPI")


def _download(url: str, dest: Path, expect_sha: str, done_before: int, total: int,
              progress: Progress | None) -> None:
    sha = hashlib.sha256()
    got = 0
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            sha.update(chunk)
            got += len(chunk)
            if progress:
                progress(min(done_before + got, total - 1), total)
    if sha.hexdigest() != expect_sha:
        raise IOError(f"{dest.name} failed its integrity check (download corrupted); please try again")


def ensure_runtime(progress: Progress | None = None) -> Path:
    """Download the NVIDIA libraries once. Safe to call again; finished packages are skipped."""
    target = runtime_dir()
    if runtime_ready():
        return target
    target.mkdir(parents=True, exist_ok=True)
    done = 0
    for name, version, filename, sha, size, dlls in PACKAGES:
        if all((target / d).is_file() for d in dlls):
            done += size
            continue
        log.info("Downloading %s %s for GPU Whisper", name, version)
        url = _wheel_url(name, version, filename)
        with tempfile.TemporaryDirectory(prefix="chap-gpu-") as tmp:
            wheel = Path(tmp) / filename
            _download(url, wheel, sha, done, DOWNLOAD_BYTES, progress)
            with zipfile.ZipFile(wheel) as zf:
                members = {Path(m).name: m for m in zf.namelist() if m.lower().endswith(".dll")}
                for dll in dlls:
                    member = members.get(dll)
                    if member is None:
                        if dll in REQUIRED:
                            raise IOError(f"{dll} is missing from {filename}")
                        continue
                    part = target / (dll + ".part")
                    with zf.open(member) as src, open(part, "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
                    part.replace(target / dll)
        done += size
    if progress:
        progress(DOWNLOAD_BYTES, DOWNLOAD_BYTES)
    if not runtime_ready():
        raise IOError("GPU libraries are incomplete after download")
    return target


def remove_runtime() -> None:
    global _activated
    shutil.rmtree(runtime_dir(), ignore_errors=True)
    _activated = False


def activate() -> bool:
    """Make the downloaded DLLs findable by CTranslate2. True if they are in place."""
    global _activated
    with _lock:
        if _activated:
            return True
        if not runtime_ready():
            return False
        d = str(runtime_dir())
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        if sys.platform == "win32":
            try:
                os.add_dll_directory(d)
            except (OSError, AttributeError):
                pass
            import ctypes
            # Load by full path, dependencies first, so later loads by name find them.
            order = ["cublasLt64_12.dll", "cublas64_12.dll", "nvrtc64_120_0.dll", "cudnn_graph64_9.dll",
                     "cudnn_ops64_9.dll", "cudnn_heuristic64_9.dll", "cudnn_engines_precompiled64_9.dll",
                     "cudnn_engines_runtime_compiled64_9.dll", "cudnn_cnn64_9.dll", "cudnn_adv64_9.dll"]
            for name in order:
                p = runtime_dir() / name
                if p.is_file():
                    try:
                        ctypes.WinDLL(str(p))
                    except OSError as exc:
                        log.warning("Could not preload %s: %s", name, exc)
        _activated = True
        return True
