"""Loads and preloads the "I suppose, chap." clip.

Sources:
  * a WAV / MP3 / FLAC / OGG file (decoded with soundfile / libsndfile), or
  * Windows' built-in System.Speech text-to-speech, preferring an en-GB voice.

The clip is kept in memory as mono float32 and resampled once per output
sample rate, so playback starts instantly.
"""
from __future__ import annotations

import base64
import logging
import os
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("chapinator.sound")

MAX_CLIP_SECONDS = 8.0
SILENCE_THRESHOLD = 0.004

_TTS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo })
$pick = $voices | Where-Object { $_.Culture.Name -eq 'en-GB' -and $_.Gender -eq 'Male' } | Select-Object -First 1
if (-not $pick) { $pick = $voices | Where-Object { $_.Culture.Name -eq 'en-GB' } | Select-Object -First 1 }
if (-not $pick) { $pick = $voices | Where-Object { $_.Culture.Name -like 'en-*' -and $_.Gender -eq 'Male' } | Select-Object -First 1 }
if (-not $pick) { $pick = $voices | Where-Object { $_.Culture.Name -like 'en-*' } | Select-Object -First 1 }
if ($pick) { $s.SelectVoice($pick.Name) }
$s.Rate = -2
$s.Volume = 100
$name = $s.Voice.Name
$culture = $s.Voice.Culture.Name
$s.SetOutputToWaveFile($env:CHAP_OUT)
$s.Speak($env:CHAP_TEXT)
$s.SetOutputToNull()
$s.Dispose()
Write-Output ("VOICE=" + $name + "|" + $culture)
"""


def resample(x: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or x.size == 0:
        return x.astype(np.float32, copy=False)
    import soxr
    return soxr.resample(x.astype(np.float32, copy=False), src_rate, dst_rate, quality="HQ").astype(np.float32)


def _trim_and_normalize(mono: np.ndarray) -> np.ndarray:
    loud = np.flatnonzero(np.abs(mono) > SILENCE_THRESHOLD)
    if loud.size:
        mono = mono[max(0, loud[0] - 64): loud[-1] + 256]
    peak = float(np.max(np.abs(mono))) if mono.size else 0.0
    if peak > 1e-6:
        mono = mono * (0.89 / peak)  # about -1 dBFS; volume slider does the rest
    return mono.astype(np.float32)


class ResponseSound:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._orig: np.ndarray | None = None
        self._orig_rate = 0
        self._cache: dict[int, np.ndarray] = {}
        self.label = "nothing loaded"

    @property
    def loaded(self) -> bool:
        return self._orig is not None

    @property
    def duration_s(self) -> float:
        with self._lock:
            return 0.0 if self._orig is None else self._orig.size / self._orig_rate

    def _set(self, mono: np.ndarray, rate: int, label: str) -> None:
        if mono.size == 0:
            raise ValueError("audio is empty")
        max_len = int(MAX_CLIP_SECONDS * rate)
        if mono.size > max_len:
            log.warning("Clip longer than %.0f s; truncating", MAX_CLIP_SECONDS)
            mono = mono[:max_len]
        mono = _trim_and_normalize(mono)
        with self._lock:
            self._orig = mono
            self._orig_rate = rate
            self._cache.clear()
            self.label = f"{label} ({mono.size / rate:.2f} s)"
        log.info("Response sound loaded: %s", self.label)

    def load_file(self, path: str) -> None:
        import soundfile as sf
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"No such file: {path}")
        try:
            data, rate = sf.read(str(p), dtype="float32", always_2d=True)
        except Exception as exc:  # libsndfile raises its own error types
            raise ValueError(f"Could not decode {p.name}: {exc}") from exc
        self._set(data.mean(axis=1), int(rate), p.name)

    def synthesize_tts(self, text: str) -> str:
        """Render text with Windows System.Speech. Returns the voice used."""
        if os.name != "nt":
            raise RuntimeError("Text-to-speech fallback needs Windows (System.Speech).")
        fd, out_path = tempfile.mkstemp(prefix="chap-tts-", suffix=".wav")
        os.close(fd)
        env = dict(os.environ, CHAP_OUT=out_path, CHAP_TEXT=text)
        encoded = base64.b64encode(_TTS_SCRIPT.encode("utf-16-le")).decode("ascii")
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", encoded],
                env=env, capture_output=True, text=True, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                raise RuntimeError(f"PowerShell TTS failed: {proc.stderr.strip() or proc.stdout.strip()}")
            voice = "unknown voice"
            for line in proc.stdout.splitlines():
                if line.startswith("VOICE="):
                    voice = line[6:].strip()
            import soundfile as sf
            data, rate = sf.read(out_path, dtype="float32", always_2d=True)
            self._set(data.mean(axis=1), int(rate), f"TTS: {voice}")
            if "en-GB" not in voice:
                log.warning("No British SAPI voice installed; using %s", voice)
            return voice
        finally:
            try:
                os.remove(out_path)  # the rendered clip lives in memory only
            except OSError:
                pass

    def rendered(self, rate: int) -> np.ndarray | None:
        """Mono float32 clip at `rate`, cached after the first call."""
        with self._lock:
            if self._orig is None:
                return None
            cached = self._cache.get(rate)
            if cached is None:
                cached = resample(self._orig, self._orig_rate, rate)
                self._cache[rate] = cached
            return cached
