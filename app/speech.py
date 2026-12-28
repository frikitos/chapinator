"""Offline streaming speech recognition with Vosk.

One recognizer thread per source ("mic", "discord") so two people talking at
once do not get mashed into one transcript. Vosk's endpointer decides when a
person has finished speaking; that end-of-utterance is the only moment a
reaction may be considered.

Hearing aids (v1.1):
  * AudioConditioner - removes rumble/DC (100 Hz high-pass) and lifts quiet
    voices with a slow automatic gain control, so soft-spoken friends and low
    Discord volume still reach the recognizer at a healthy level.
  * Word confidences - words Vosk is unsure about are dropped, and each
    utterance carries its average confidence so mishearings can be ignored.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

log = logging.getLogger("chapinator.speech")

ASR_RATE = 16000
SILENCE_100MS = bytes(int(ASR_RATE * 0.1) * 2)
PREROLL_BYTES = int(ASR_RATE * 1.5) * 2      # audio kept from just before a sentence starts
MAX_UTTERANCE_BYTES = int(ASR_RATE * 20) * 2  # longest sentence handed to Whisper


@dataclass
class Utterance:
    source: str
    text: str
    start: float                 # time.monotonic() when speech was first recognised
    end: float                   # time.monotonic() when the endpointer closed the utterance
    confidence: float | None = None   # mean word confidence 0..1 (None if unavailable)
    dropped_words: int = 0       # low-confidence words removed from `text`
    audio: bytes | None = field(default=None, repr=False)  # 16 kHz int16, memory only, for Whisper
    quick_text: str = ""         # what the live listener (Vosk) heard, when Whisper replaced it
    engine: str = "live listener"
    cut: bool = False            # busy-call mode cut this line while people were still talking
    continued: bool = False      # this line carries on from a cut line


class AudioConditioner:
    """High-pass + slow AGC for 16 kHz mono speech. Boosts only; never attenuates below unity."""

    HP_CUTOFF_HZ = 100.0
    TARGET_RMS = 0.08            # about -22 dBFS, where Vosk models are happiest
    MAX_GAIN = 8.0               # +18 dB at most, so background hiss is not blown up
    NOISE_FLOOR = 0.004          # below this a block is treated as silence (gain frozen)

    def __init__(self) -> None:
        rc = 1.0 / (2 * np.pi * self.HP_CUTOFF_HZ)
        self._a = rc / (rc + 1.0 / ASR_RATE)
        self._x_prev = 0.0
        self._y_prev = 0.0
        self._env = self.TARGET_RMS
        self._gain = 1.0

    def _highpass(self, x: np.ndarray) -> np.ndarray:
        """y[n] = a*(y[n-1] + x[n] - x[n-1]), vectorised in short sub-blocks."""
        a = self._a
        out = np.empty_like(x, dtype=np.float64)
        for start in range(0, x.size, 256):
            seg = x[start:start + 256].astype(np.float64)
            d = np.diff(seg, prepend=self._x_prev)
            p = a ** np.arange(1, seg.size + 1)
            y = p * (self._y_prev + a * np.cumsum(d / p))
            out[start:start + seg.size] = y
            self._x_prev = float(seg[-1])
            self._y_prev = float(y[-1])
        return out

    def process(self, pcm16: bytes) -> bytes:
        x = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if x.size == 0:
            return pcm16
        y = self._highpass(x)
        rms = float(np.sqrt(np.mean(y * y)))
        if rms > self.NOISE_FLOOR:   # adapt only while someone is talking
            coeff = 0.5 if rms > self._env else 0.05      # fast attack, slow release
            self._env += coeff * (rms - self._env)
            wanted = min(self.MAX_GAIN, max(1.0, self.TARGET_RMS / max(self._env, 1e-6)))
            self._gain += 0.2 * (wanted - self._gain)
        y = np.tanh(y * self._gain)  # soft limiter instead of hard clipping
        return (y * 32767.0).astype("<i2").tobytes()

    @property
    def gain(self) -> float:
        return self._gain


def _rms(pcm16: bytes) -> float:
    if not pcm16:
        return 0.0
    x = np.frombuffer(pcm16, dtype="<i2").astype(np.float32)
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


class SourceRecognizer(threading.Thread):
    def __init__(self, source: str, model, hub: "SpeechHub",
                 on_partial: Callable[[str, str], None],
                 on_final: Callable[[Utterance], None]) -> None:
        super().__init__(name=f"asr-{source}", daemon=True)
        self.source = source
        self._model = model
        self._hub = hub
        self._on_partial = on_partial
        self._on_final = on_final
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=600)  # ~6 s of 10 ms blocks
        self._stop_evt = threading.Event()
        self._partial = ""
        self._partial_time = 0.0
        self.conditioner = AudioConditioner()
        self.dropped = 0
        self._preroll: deque[bytes] = deque()
        self._preroll_bytes = 0
        self._chunks: list[bytes] = []
        self._chunk_bytes = 0

    def feed(self, pcm16: bytes) -> None:
        """Called from the audio callback. Never blocks."""
        try:
            self._q.put_nowait(pcm16)
        except queue.Full:
            try:
                self._q.get_nowait()
                self.dropped += 1
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(pcm16)
            except queue.Full:
                pass

    def stop(self) -> None:
        self._stop_evt.set()

    def mid_speech(self, now: float) -> bool:
        """True while someone on this source is part-way through a sentence."""
        return bool(self._partial) and (now - self._partial_time) < 1.5

    def _new_recognizer(self):
        import vosk
        rec = vosk.KaldiRecognizer(self._model, ASR_RATE)
        rec.SetWords(True)           # per-word confidences
        return rec

    def _finalize(self, result_json: str, start: float, end: float) -> Utterance | None:
        result = json.loads(result_json)
        words = result.get("result") or []
        text = result.get("text", "").strip()
        if not text:
            return None
        if not words:
            return Utterance(self.source, text, start, end)
        floor = self._hub.word_confidence_floor
        kept = [w["word"] for w in words if float(w.get("conf", 1.0)) >= floor]
        mean_conf = sum(float(w.get("conf", 1.0)) for w in words) / len(words)
        return Utterance(self.source, " ".join(kept), start, end, round(mean_conf, 3),
                         dropped_words=len(words) - len(kept))

    def _remember(self, raw: bytes, active: bool) -> None:
        """Keep the sentence's raw audio (memory only) so Whisper can re-hear it."""
        self._preroll.append(raw)
        self._preroll_bytes += len(raw)
        while self._preroll_bytes > PREROLL_BYTES and len(self._preroll) > 1:
            self._preroll_bytes -= len(self._preroll.popleft())
        if active:
            self._chunks.append(raw)
            self._chunk_bytes += len(raw)
            while self._chunk_bytes > MAX_UTTERANCE_BYTES and len(self._chunks) > 1:
                self._chunk_bytes -= len(self._chunks.pop(0))

    def _start_chunks(self) -> None:
        self._chunks = list(self._preroll)
        self._chunk_bytes = self._preroll_bytes

    def _take_audio(self) -> bytes | None:
        chunks = self._chunks or list(self._preroll)
        self._chunks, self._chunk_bytes = [], 0
        return b"".join(chunks) if chunks else None

    def run(self) -> None:
        rec = self._new_recognizer()
        utter_start: float | None = None
        last_audio = time.monotonic()
        last_partial_emit = 0.0
        continuing = False            # the next line carries on from a forced cut
        loud = 0.0                    # running loudness of the current line (for choosing a cut point)
        while not self._stop_evt.is_set():
            try:
                raw = self._q.get(timeout=0.1)
                last_audio = time.monotonic()
                data = self.conditioner.process(raw) if self._hub.enhance else raw
            except queue.Empty:
                # WASAPI loopback delivers nothing when the device is silent.
                # Feed synthetic silence so the endpointer can close the sentence.
                if utter_start is not None and time.monotonic() - last_audio > 0.25:
                    raw = data = SILENCE_100MS
                else:
                    continue
            keep = self._hub.keep_audio
            if keep:
                self._remember(raw, active=utter_start is not None)
            try:
                done = rec.AcceptWaveform(data)
            except Exception as exc:
                log.error("Recognizer %s failed: %s", self.source, exc)
                rec = self._new_recognizer()
                utter_start = None
                self._chunks, self._chunk_bytes = [], 0
                continue
            now = time.monotonic()
            limit = self._hub.max_sentence_s
            forced = False
            if not done and limit > 0 and utter_start is not None:
                level = _rms(raw)
                loud = level if loud == 0.0 else loud * 0.95 + level * 0.05
                talked = now - utter_start
                # Past the limit, cut at the next quiet moment (a breath or gap between words) so no
                # word is chopped in half; give up waiting after 1.5 s.
                forced = talked >= limit and (level < loud * 0.35 or talked >= limit + 1.5)
            if done or forced:
                start = utter_start if utter_start is not None else now
                utter_start = None
                if not forced:
                    self._partial = ""
                    self._on_partial(self.source, "")
                try:
                    utt = self._finalize(rec.FinalResult() if forced else rec.Result(), start, now)
                except (ValueError, KeyError, TypeError) as exc:
                    log.debug("Unparseable recognizer result: %s", exc)
                    utt = None
                if forced:
                    # People are still talking: hand this stretch over now and keep listening.
                    rec = self._new_recognizer()
                    self._preroll.clear()
                    self._preroll_bytes = 0
                audio = self._take_audio() if keep else None
                if utt is not None:
                    utt.audio = audio
                    utt.cut, utt.continued = forced, continuing
                    self._on_final(utt)
                continuing = forced
                loud = 0.0
            else:
                partial = json.loads(rec.PartialResult()).get("partial", "").strip()
                if partial:
                    if utter_start is None:
                        utter_start = now
                        if keep:
                            self._start_chunks()
                    if partial != self._partial:
                        self._partial = partial
                        self._partial_time = now
                        if now - last_partial_emit > 0.15:
                            last_partial_emit = now
                            self._on_partial(self.source, partial)
        log.debug("Recognizer %s stopped (dropped %d blocks)", self.source, self.dropped)


def load_model(model_path) -> object:
    """Load a Vosk model from a folder (see model_manager for locating/downloading it)."""
    try:
        import vosk
    except ImportError as exc:
        raise RuntimeError("Vosk is not installed. Run: pip install vosk") from exc
    vosk.SetLogLevel(-1)
    log.info("Loading Vosk model from %s", model_path)
    return vosk.Model(model_path=str(model_path))


class SpeechHub:
    """Owns the model and the per-source recognizer threads."""

    def __init__(self, on_partial: Callable[[str, str], None],
                 on_final: Callable[[Utterance], None]) -> None:
        self._on_partial = on_partial
        self._on_final = on_final
        self._model = None
        self._model_key: str | None = None
        self._recognizers: dict[str, SourceRecognizer] = {}
        self._lock = threading.Lock()
        # Read live by the recognizer threads.
        self.enhance = True
        self.word_confidence_floor = 0.30
        self.keep_audio = False      # True while Whisper re-hears finished sentences
        self.max_sentence_s = 0.0    # > 0: force a cut after this much non-stop talk (busy calls)

    def ensure_model(self, model_path) -> None:
        key = str(model_path)
        if self._model is not None and self._model_key == key:
            return
        was = sorted(self._recognizers)
        self.stop()
        self._model = None           # free the old model before loading a big one
        self._model = load_model(model_path)
        self._model_key = key
        if was:
            self.start(set(was))

    @property
    def model_key(self) -> str | None:
        return self._model_key

    def start(self, sources: set[str]) -> None:
        if self._model is None:
            raise RuntimeError("Speech model not loaded")
        self.stop()
        with self._lock:
            for src in sorted(sources):
                r = SourceRecognizer(src, self._model, self, self._on_partial, self._on_final)
                r.start()
                self._recognizers[src] = r

    def stop(self) -> None:
        with self._lock:
            for r in self._recognizers.values():
                r.stop()
            for r in self._recognizers.values():
                r.join(timeout=1.0)
            self._recognizers.clear()

    def feed(self, source: str, pcm16: bytes) -> None:
        r = self._recognizers.get(source)
        if r is not None:
            r.feed(pcm16)

    def anyone_mid_speech(self, now: float) -> bool:
        return any(r.mid_speech(now) for r in list(self._recognizers.values()))

    def gains(self) -> dict[str, float]:
        return {k: r.conditioner.gain for k, r in list(self._recognizers.items())}

    @property
    def active(self) -> bool:
        return bool(self._recognizers)
