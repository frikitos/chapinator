"""Accurate transcription of finished lines with Whisper, running locally (faster-whisper / CTranslate2).

How it fits in:
  * Vosk keeps listening live. It shows the "Hearing..." text and decides when
    someone has finished a sentence.
  * The audio of that finished sentence is then handed to Whisper, a much
    stronger speech-to-text AI, which writes down what was actually said.
    Its text is what the trigger classifier judges.
Everything runs on this PC (its CPU, or an NVIDIA graphics card when GPU support is set up).
Nothing is sent anywhere and nothing is saved.
"""
from __future__ import annotations

import logging
import math
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from paths import bundled_models_dir, user_models_dir

log = logging.getLogger("chapinator.whisper")

ASR_RATE = 16000
TRANSCRIBER_OFF = "off"
# key -> (folder name, faster-whisper size name, label, approx bytes, beam size)
WHISPER_MODELS = {
    "whisper-base": ("faster-whisper-base.en", "base.en",
                     "Whisper base.en - accurate (recommended)", 145_000_000, 5),
    "whisper-small": ("faster-whisper-small.en", "small.en",
                      "Whisper small.en - more accurate, needs a fast PC (480 MB download)", 484_000_000, 3),
    "whisper-turbo": ("faster-whisper-large-v3-turbo", "large-v3-turbo",
                      "Whisper large-v3 turbo - best, for NVIDIA graphics cards (1.6 GB download)", 1_620_000_000, 5),
}
GPU_MODELS = {"whisper-turbo"}           # too slow for live use on a CPU
TRANSCRIBER_LABELS = {k: v[2] for k, v in WHISPER_MODELS.items()}
TRANSCRIBER_LABELS[TRANSCRIBER_OFF] = "Off - live listener only (fastest, least accurate)"
REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json")

MIN_SECONDS = 0.3
# Phrases Whisper is known to invent from noise or silence.
HALLUCINATIONS = {
    "thank you", "thank you very much", "thanks for watching", "thank you for watching",
    "thank you so much for watching", "thanks for listening", "please subscribe", "subscribe",
    "like and subscribe", "bye", "bye bye", "you", "so", "the end", "okay", "oh",
    "subtitles by the amara org community", "transcribed by", "music",
}

Progress = Callable[[int, int], None]


@dataclass
class WhisperResult:
    text: str
    confidence: float          # exp(mean token log-probability), 0..1
    no_speech_prob: float
    seconds: float             # how long transcription took


def available() -> tuple[bool, str]:
    try:
        import faster_whisper  # noqa: F401
    except Exception as exc:  # ImportError, or a missing DLL in a broken install
        return False, f"faster-whisper could not be loaded ({type(exc).__name__}: {exc})"
    return True, "ok"


def _norm(text: str) -> str:
    text = text.lower().replace("\u2019", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", text)).strip()


def is_hallucination(text: str, hints: str = "", context: str = "") -> bool:
    t = _norm(text)
    if not t or t in HALLUCINATIONS:
        return True
    c = _norm(context)
    if c and len(t) > 6 and (t == c or (t in c and len(t) > len(c) * 0.6)):
        return True                                   # repeated the previous sentence from the prompt
    words = t.split()
    if len(words) >= 6 and len(set(words)) <= len(words) // 3:   # "the the the the..."
        return True
    h = _norm(hints)
    return bool(h) and len(h) > 8 and h in t and len(t) <= len(h) + 12  # echoed the word list back


def is_valid_model(path: Path) -> bool:
    return path.is_dir() and all((path / f).is_file() for f in REQUIRED_FILES)


def find_whisper_model(key: str) -> Path | None:
    if key not in WHISPER_MODELS:
        return None
    folder = WHISPER_MODELS[key][0]
    for root in (bundled_models_dir(), user_models_dir()):
        if is_valid_model(root / folder):
            return root / folder
    return None


def _folder_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def ensure_whisper_model(key: str, progress: Progress | None = None) -> Path:
    """Return the model folder, downloading it once from Hugging Face (Systran) if needed."""
    found = find_whisper_model(key)
    if found:
        return found
    if key not in WHISPER_MODELS:
        raise ValueError(f"Unknown Whisper model: {key}")
    folder, size_name, _label, approx, _beam = WHISPER_MODELS[key]
    ok, why = available()
    if not ok:
        raise RuntimeError(why)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from faster_whisper.utils import download_model

    root = user_models_dir()
    tmp = root / (folder + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    done = threading.Event()

    def watch() -> None:  # Hugging Face's own progress bar is off; measure the folder instead
        while not done.wait(0.5):
            if progress:
                progress(min(_folder_bytes(tmp), approx - 1), approx)

    watcher = threading.Thread(target=watch, name="whisper-download", daemon=True)
    watcher.start()
    log.info("Downloading Whisper %s", size_name)
    try:
        download_model(size_name, output_dir=str(tmp))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    finally:
        done.set()
        watcher.join(timeout=2)
    shutil.rmtree(tmp / ".cache", ignore_errors=True)
    if not is_valid_model(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
        raise IOError("Whisper download was incomplete")
    target = root / folder
    shutil.rmtree(target, ignore_errors=True)
    tmp.replace(target)
    if progress:
        progress(approx, approx)
    return target


class WhisperEngine:
    """One Whisper model, used from one thread at a time."""

    def __init__(self) -> None:
        self._model = None
        self._key: str | None = None
        self._beam = 5
        self._lock = threading.Lock()
        self.device = "cpu"                # "cpu" or "cuda"
        self.compute_type = ""

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def key(self) -> str | None:
        return self._key

    @staticmethod
    def cpu_threads() -> int:
        # Leave cores free for the game and Discord.
        return max(2, min(6, (os.cpu_count() or 4) // 2))

    @property
    def label(self) -> str:
        return "GPU" if self.device == "cuda" else "CPU"

    @staticmethod
    def _gpu_compute_type() -> str:
        import ctranslate2
        supported = set(ctranslate2.get_supported_compute_types("cuda"))
        for ct in ("float16", "int8_float16", "int8", "float32"):
            if ct in supported:
                return ct
        return "default"

    def load(self, key: str, path: Path, device: str = "cpu") -> None:
        """Load a model. device="cuda" runs it on the NVIDIA GPU (the caller activates the CUDA DLLs)."""
        with self._lock:
            if self._model is not None and self._key == key and self.device == device:
                return
            self._model = None
            from faster_whisper import WhisperModel
            t0 = time.perf_counter()
            if device == "cuda":
                ct = self._gpu_compute_type()
                self._model = WhisperModel(str(path), device="cuda", compute_type=ct, num_workers=1,
                                           local_files_only=True)
            else:
                ct = "int8"
                self._model = WhisperModel(str(path), device="cpu", compute_type=ct,
                                           cpu_threads=self.cpu_threads(), num_workers=1,
                                           local_files_only=True)
            self._key = key
            self._beam = WHISPER_MODELS[key][4]
            self.device = device
            self.compute_type = ct
        try:
            self.transcribe(bytes(int(ASR_RATE * 1.0) * 2))  # warm-up; on a GPU this also proves cuDNN works
        except Exception:
            self.unload()
            raise
        log.info("Whisper %s ready on %s (%s) in %.1f s", key, self.label, ct, time.perf_counter() - t0)

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._key = None
            self.device = "cpu"

    @staticmethod
    def _level(audio: np.ndarray) -> np.ndarray:
        """Bring quiet voices up to a healthy level (Whisper does no gain control of its own)."""
        peak = float(np.percentile(np.abs(audio), 99.7)) if audio.size else 0.0
        if 0.002 < peak < 0.35:
            audio = audio * min(8.0, 0.5 / peak)
        return np.clip(audio, -1.0, 1.0)

    @staticmethod
    def build_prompt(hints: str, context: str) -> str | None:
        """Word list plus the previous sentence: helps Whisper spell names and follow the topic."""
        hints = " ".join(hints.split())[:300]
        context = " ".join(context.split())[-200:]
        parts = []
        if hints:
            parts.append(f"Names and words that may come up: {hints}.")
        if context:
            parts.append(context)
        return " ".join(parts) or None

    def transcribe(self, pcm16: bytes, hints: str = "", context: str = "") -> WhisperResult | None:
        """Transcribe 16 kHz mono int16 audio. None if no model or too short."""
        with self._lock:
            model = self._model
            beam = self._beam
            if model is None:
                return None
            audio = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
            if audio.size < MIN_SECONDS * ASR_RATE:
                return None
            audio = self._level(audio)
            prompt = self.build_prompt(hints, context)
            t0 = time.perf_counter()
            segments, _info = model.transcribe(
                audio,
                language="en",
                beam_size=beam,
                temperature=0.0,                      # one pass: predictable speed
                condition_on_previous_text=False,
                without_timestamps=True,
                vad_filter=False,                     # Vosk already found the speech
                initial_prompt=prompt,
                no_speech_threshold=0.6,
                log_prob_threshold=-1.0,
            )
            segs = list(segments)                     # the generator does the actual work
            seconds = time.perf_counter() - t0
        text = " ".join(s.text.strip() for s in segs).strip()
        if not segs or not text:
            return WhisperResult("", 0.0, 1.0, seconds)
        weights = [max(1, len(s.tokens)) for s in segs]
        mean_lp = sum(s.avg_logprob * w for s, w in zip(segs, weights)) / sum(weights)
        confidence = max(0.0, min(1.0, math.exp(mean_lp)))
        return WhisperResult(text, round(confidence, 3), max(s.no_speech_prob for s in segs), seconds)
