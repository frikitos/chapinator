"""Core orchestration: audio engine + speech + classifier + trigger rules.

GUI-agnostic. Everything the UI needs arrives through `emit(kind, payload)`,
which is called from worker threads; the UI must marshal it to its own thread.
"""
from __future__ import annotations

import logging
import random
import os
import threading
import time
from typing import Callable

from audio_engine import AudioEngine, Device
from classifier import OllamaClassifier, RuleClassifier, classify_wall, decide, is_self_echo, split_clauses
import numpy as np

import secret_store
from config import Settings
from discord_bot import ChapBot
from model_manager import Progress, ensure_model, model_name_for
import phrases
from response_sound import ResponseSound
from speech import SpeechHub, Utterance
import gpu_runtime
from whisper_engine import GPU_MODELS, TRANSCRIBER_OFF, WhisperEngine, ensure_whisper_model, is_hallucination

log = logging.getLogger("chapinator.core")

Emit = Callable[[str, dict], None]


class LatestSlot:
    """Holds at most one pending utterance. Newer replaces older: no backlog."""

    def __init__(self) -> None:
        self._item: Utterance | None = None
        self._cond = threading.Condition()

    def put(self, item: Utterance) -> Utterance | None:
        with self._cond:
            dropped = self._item
            self._item = item
            self._cond.notify()
            return dropped

    def get(self, timeout: float) -> Utterance | None:
        with self._cond:
            if self._item is None:
                self._cond.wait(timeout)
            item, self._item = self._item, None
            return item


class PhraseBank:
    """Clips for the phrase pack (everything except the classic line, which is Chapinator.sound)."""

    def __init__(self) -> None:
        self._clips: dict[str, ResponseSound] = {}
        self._lock = threading.Lock()
        self._gen = 0
        self.loading = False

    def ready_keys(self) -> set[str]:
        with self._lock:
            return {k for k, c in self._clips.items() if c.loaded and not k.startswith("custom:")}

    def has(self, key: str) -> bool:
        with self._lock:
            c = self._clips.get(key)
            return c is not None and c.loaded

    def get(self, key: str) -> ResponseSound | None:
        with self._lock:
            return self._clips.get(key)

    @staticmethod
    def sources(settings, voices: list[dict]) -> dict[str, tuple[str, str]]:
        """key -> ("file", path) or ("tts", text) for the current voice and custom recordings."""
        src: dict[str, tuple[str, str]] = {}
        vid = settings.voice_id
        if vid == "windows" or (not voices and vid != "file"):
            if os.name == "nt":
                for line in phrases.LINES:
                    if line.id != phrases.SIGNATURE:
                        src[line.id] = ("tts", line.text)
        elif vid != "file":
            voice = next((v for v in voices if v["id"] == vid), None)
            voice = voice or next((v for v in voices if v.get("default")), voices[0] if voices else None)
            for line_id, path in (voice or {}).get("lines", {}).items():
                if line_id != phrases.SIGNATURE and line_id in phrases.LINES_BY_ID:
                    src[line_id] = ("file", path)
        for paths in settings.custom_lines.values():
            for p in paths:
                src[phrases.custom_key(p)] = ("file", p)
        return src

    def rebuild(self, settings, voices: list[dict] | None = None) -> None:
        if voices is None:
            from paths import bundled_voices
            voices = bundled_voices()
        src = self.sources(settings, voices)
        with self._lock:
            self._gen += 1
            gen = self._gen
        self.loading = True

        def work() -> None:
            fresh: dict[str, ResponseSound] = {}
            for key, (kind, value) in src.items():
                with self._lock:
                    if gen != self._gen:
                        return
                    old = self._clips.get(key)
                if old is not None and getattr(old, "_source", None) == (kind, value) and old.loaded:
                    fresh[key] = old
                    continue
                clip = ResponseSound()
                try:
                    if kind == "file":
                        clip.load_file(value)
                    else:
                        clip.synthesize_tts(value)
                    clip._source = (kind, value)
                    fresh[key] = clip
                except Exception as exc:
                    log.warning("Phrase %s unavailable: %s", key, exc)
                with self._lock:                      # make each clip usable as soon as it is ready
                    if gen == self._gen and key in fresh:
                        self._clips[key] = fresh[key]
            with self._lock:
                if gen == self._gen:
                    self._clips = fresh
                    self.loading = False

        threading.Thread(target=work, name="phrase-bank", daemon=True).start()


class Chapinator:
    def __init__(self, settings: Settings, emit: Emit) -> None:
        self.settings = settings
        self.emit = emit
        self.sound = ResponseSound()
        self.engine = AudioEngine(asr_sink=self._asr_sink)
        self.speech = SpeechHub(on_partial=self._on_partial, on_final=self._on_final)
        self.whisper = WhisperEngine()
        self.whisper_problem = ""
        self.bot = ChapBot(on_status=lambda state, text: self.emit("bot", {"state": state, "text": text}))
        self.rules = RuleClassifier()
        self.classifier = self.rules
        self.listening = False
        self._rng = random.Random()
        self._slot = LatestSlot()
        self._stop = threading.Event()
        self._last_manual_play = -1e9
        self._tails: dict[str, tuple[str, float]] = {}   # source -> (end of a cut line, when)
        self._current = self.sound                       # the clip the next/current play uses
        self.last_line = ""
        self.sound_path_key = "__signature_file__"
        self.picker = phrases.PhrasePicker()
        self.phrase_bank = PhraseBank()
        self._context: dict[str, tuple[str, float]] = {}  # source -> (last line Whisper heard, when)
        self.gpu_count: int | None = None                 # NVIDIA GPUs found (None = not checked yet)
        self.apply_settings()
        self._decider = threading.Thread(target=self._decision_loop, name="decider", daemon=True)
        self._decider.start()

    # ------------------------------------------------------------- settings
    def sources(self) -> set[str]:
        src = self.settings.listen_source
        return {"mic", "discord"} if src == "both" else {src}

    def apply_settings(self) -> None:
        s = self.settings.validate()
        self.engine.volume = s.response_volume
        self.engine.mic_gain = s.mic_gain
        self.engine.passthrough = s.mic_passthrough
        self.engine.feedback_guard_s = s.feedback_guard_ms / 1000.0
        self.engine.monitor_enabled = s.monitor_response
        self.speech.enhance = s.asr_enhance
        self.speech.keep_audio = s.transcriber != TRANSCRIBER_OFF and self.whisper.loaded
        self.speech.max_sentence_s = s.max_sentence_s if s.busy_call_mode else 0.0
        self.engine.monitor_volume = s.monitor_volume
        if s.classifier == "ollama":
            self.classifier = OllamaClassifier(s.ollama_url, s.ollama_model, s.ollama_timeout_s, self.rules)
        else:
            self.classifier = self.rules
        if self.listening:
            wanted = self.sources()
            if wanted != set(self.engine.asr_sources):
                self.engine.asr_sources = set()
                self.speech.start(wanted)
                self.engine.asr_sources = wanted

    # -------------------------------------------------------------- devices
    def enumerate_devices(self) -> tuple[list[Device], list[Device], list[Device]]:
        return self.engine.enumerate()

    def refresh_backend(self) -> None:
        """Rescan audio hardware. Routing stops; call start_routing() afterwards."""
        self.engine.reinitialize()

    def suggest_defaults(self, mics: list[Device], caps: list[Device], outs: list[Device]) -> dict[str, str]:
        out = next((d for d in outs if d.name.lower().startswith("cable input")), None)
        out = out or next((d for d in outs if "cable" in d.name.lower() and "input" in d.name.lower()), None)
        mic_name = ""
        try:
            default_in = self.engine.pa.get_default_wasapi_device(d_in=True)
            mic_name = str(default_in["name"])
        except Exception:
            pass
        if not mic_name or "cable" in mic_name.lower():
            real = next((d for d in mics if "cable" not in d.name.lower()), None)
            mic_name = real.name if real else ""
        cap_name = ""
        try:
            lb = self.engine.pa.get_default_wasapi_loopback()
            cap = next((d for d in caps if d.index == int(lb["index"])), None)
            if cap and not (out and cap.name.startswith(out.name)):
                cap_name = cap.name
        except Exception:
            pass
        return {"mic": mic_name, "capture": cap_name, "output": out.name if out else ""}

    def resolve_monitor(self, outs: list[Device], cap: Device | None) -> Device | None:
        """Your own headset: the chosen device, else where Discord plays, else Windows' default."""
        from audio_engine import LOOPBACK_SUFFIX
        name = self.settings.monitor_device
        if not name and cap is not None and cap.loopback:
            name = cap.name.replace(LOOPBACK_SUFFIX, "").strip()
        if not name:
            try:
                name = str(self.engine.pa.get_default_wasapi_device(d_out=True)["name"])
            except Exception:
                name = ""
        dev = self.engine.find(name, outs) if name else None
        if dev is not None and ("cable" in dev.name.lower() or "vb-audio" in dev.name.lower()):
            return None
        return dev

    # ------------------------------------------------------------ Chap bot
    def bot_token(self) -> str:
        return secret_store.unprotect(self.settings.bot_token_protected)

    def set_bot_token(self, token: str, app_id: str) -> None:
        self.settings.bot_token_protected = secret_store.protect(token.strip())
        self.settings.bot_app_id = app_id

    def apply_bot(self) -> None:
        """Run the Chap bot only in bot mode and only with a saved token."""
        token = self.bot_token()
        if self.settings.output_mode == "bot" and token:
            self.bot.start(token)
        elif self.bot.running:
            self.bot.stop()

    # ------------------------------------------------------------- phrases
    def refresh_phrases(self, voices: list[dict] | None = None) -> None:
        """(Re)load the phrase-pack clips for the current voice in the background."""
        self.phrase_bank.rebuild(self.settings, voices)

    def choose_line(self, category: str) -> tuple[ResponseSound, str]:
        """The clip to play for this kind of moment, and what the transcript should call it."""
        s = self.settings
        signature_label = (phrases.LINES_BY_ID[phrases.SIGNATURE].text if s.voice_id != "file"
                           else "your recording")
        if not s.phrase_pack:
            return self.sound, signature_label
        bank = self.phrase_bank
        available = bank.ready_keys()
        if self.sound.loaded and s.voice_id != "file":
            available.add(phrases.SIGNATURE)
        custom = {cat: [p for p in paths if bank.has(phrases.custom_key(p))]
                  for cat, paths in s.custom_lines.items()}
        if s.voice_id == "file" and self.sound.loaded:   # their own recording stands in for the classic line
            custom = dict(custom)
            custom[phrases.QUESTION] = custom.get(phrases.QUESTION, []) + [self.sound_path_key]
        choice = self.picker.pick(category, available, set(s.disabled_lines), custom,
                                  s.rare_chance / 100.0 if s.rare_drops else 0.0)
        if choice is None:
            return self.sound, signature_label
        if choice.key in (phrases.SIGNATURE, phrases.custom_key(self.sound_path_key)):
            clip = self.sound
            label = signature_label
        else:
            clip = bank.get(choice.key) or self.sound
            label = choice.label
        return clip, ("\u2605 rare: " if choice.rare else "") + label

    def preview_line(self, key: str) -> tuple[bool, str]:
        clip = self.sound if key == phrases.SIGNATURE else self.phrase_bank.get(key)
        if clip is None or not clip.loaded:
            return False, "that line isn't ready yet"
        return self.engine.preview_locally(clip.rendered)

    def send_phrase(self, category: str = phrases.QUESTION) -> tuple[bool, str]:
        """Play a fitting line the way the user chose. Never overlaps, never queues."""
        clip, label = self.choose_line(category)
        self._current = clip
        self.last_line = label
        if self.settings.output_mode != "bot":
            return self.engine.play_response()
        clip = clip.rendered(48000)
        if clip is None or clip.size == 0:
            return False, "no response sound loaded"
        ok, why = self.engine.begin_external(clip.size / 48000)
        if not ok:
            return ok, why
        mono = np.clip(clip * self.settings.response_volume, -1.0, 1.0)
        pcm = (np.repeat(mono[:, None], 2, axis=1) * 32767).astype("<i2").tobytes()
        ok, why = self.bot.play(pcm)
        if not ok:
            self.engine.cancel_external()
        return ok, why

    def start_routing(self) -> None:
        mics, caps, outs = self.enumerate_devices()
        s = self.settings
        out = None
        if s.output_mode != "bot":
            out = self.engine.find(s.output_device, outs)
            if out is None:
                raise RuntimeError("Choose a 'Send to Discord' device (the virtual cable's playback side, "
                                   "usually 'CABLE Input (VB-Audio Virtual Cable)'), or switch to the "
                                   "Chap bot on the Discord tab.")
        mic = self.engine.find(s.mic_device, mics) if s.mic_device else None
        cap = self.engine.find(s.discord_capture_device, caps) if s.discord_capture_device else None
        if s.mic_device and mic is None:
            raise RuntimeError(f"Microphone '{s.mic_device}' not found. Click Refresh.")
        if s.discord_capture_device and cap is None:
            raise RuntimeError(f"Discord capture device '{s.discord_capture_device}' not found. Click Refresh.")
        monitor = self.resolve_monitor(outs, cap)
        self.engine.start(mic, cap, out, clip_provider=lambda rate: self._current.rendered(rate), monitor=monitor)
        self.sound.rendered(self.engine.out_rate)  # preload at the output rate
        if self.listening:
            self.engine.asr_sources = self.sources()

    # ------------------------------------------------------------ listening
    def load_model(self, progress: Progress | None = None) -> None:
        path = ensure_model(model_name_for(self.settings), self.settings.vosk_model_path, progress)
        self.speech.ensure_model(path)
        self.load_whisper(progress)

    def load_whisper(self, progress: Progress | None = None) -> None:
        """Load the chosen Whisper model. Failure is not fatal: the live listener's text is used."""
        key = self.settings.transcriber
        self.whisper_problem = ""
        if key == TRANSCRIBER_OFF:
            self.whisper.unload()
        else:
            try:
                path = ensure_whisper_model(key, progress)
                device = self._whisper_device(key, progress)
                try:
                    self.whisper.load(key, path, device)
                except Exception as exc:
                    if device != "cuda":
                        raise
                    log.exception("Whisper on the GPU failed; falling back to the CPU")
                    self.emit("error", {"text": f"The graphics card could not run Whisper ({exc}). Using the "
                                                "CPU instead; update your NVIDIA driver and try again."})
                    self.whisper.load(key, path, "cpu")
            except Exception as exc:
                log.exception("Whisper unavailable")
                self.whisper.unload()
                self.whisper_problem = f"{type(exc).__name__}: {exc}"
                self.emit("error", {"text": "Accurate transcription (Whisper) is unavailable, so the quicker "
                                            f"listener's text is used instead. Reason: {self.whisper_problem}"})
        self.speech.keep_audio = self.whisper.loaded

    def check_gpu(self) -> int:
        if self.gpu_count is None:
            self.gpu_count = gpu_runtime.cuda_device_count()
        return self.gpu_count

    def _whisper_device(self, key: str, progress: Progress | None) -> str:
        """'cuda' when an NVIDIA GPU is there and allowed; downloads the NVIDIA libraries for the turbo model."""
        if not self.settings.use_gpu or self.check_gpu() <= 0:
            return "cpu"
        if not gpu_runtime.runtime_ready():
            if key not in GPU_MODELS:
                return "cpu"                       # small models are fine on the CPU; no 1.3 GB download
            gpu_runtime.ensure_runtime(progress)
        return "cuda" if gpu_runtime.activate() else "cpu"

    def start_listening(self, progress: Progress | None = None) -> None:
        if not self.engine.running:
            raise RuntimeError("Start audio routing first (pick devices, click Apply).")
        wanted = self.sources()
        if "mic" in wanted and self.engine.devices.get("mic") is None:
            raise RuntimeError("Listening to the microphone needs a microphone device selected.")
        if "discord" in wanted and self.engine.devices.get("capture") is None:
            raise RuntimeError("Listening to Discord needs a 'Discord audio capture' device selected.")
        self.load_model(progress)
        self.speech.start(wanted)
        self.engine.asr_sources = wanted
        self.listening = True
        log.info("Listening to: %s", ", ".join(sorted(wanted)))

    def stop_listening(self) -> None:
        self.engine.asr_sources = set()
        self.speech.stop()
        self.listening = False
        log.info("Listening stopped")

    # ------------------------------------------------------------- playback
    def manual_play(self) -> tuple[bool, str]:
        ok, why = self.send_phrase(phrases.QUESTION)
        if ok:
            why = f"\"{self.last_line}\" - {why}"
        if ok:
            self._last_manual_play = time.monotonic()
        self.emit("info", {"text": f"Manual play: {why}"})
        return ok, why

    def cooldown_remaining(self, now: float | None = None) -> float:
        now = now or time.monotonic()
        last = max(self.engine.last_play_end, self._last_manual_play)
        return max(0.0, self.settings.cooldown_s - (now - last))

    # ------------------------------------------------------------ callbacks
    def _asr_sink(self, source: str, pcm16: bytes) -> None:
        self.speech.feed(source, pcm16)

    def _on_partial(self, source: str, text: str) -> None:
        self.emit("partial", {"source": source, "text": text})

    def _on_final(self, utt: Utterance) -> None:
        if not self.listening:
            return
        dropped = self._slot.put(utt)
        if dropped is not None:
            self._report(dropped, False, "not evaluated", "dropped: a newer line arrived first")

    def _report(self, utt: Utterance, fired: bool, why: str, outcome: str, reasons: list[str] | None = None) -> None:
        self.emit("transcript", {
            "clock": time.strftime("%H:%M:%S"),
            "source": utt.source,
            "text": utt.text,
            "fired": fired,
            "why": why,
            "outcome": outcome,
            "reasons": reasons or [],
            "confidence": utt.confidence,
            "engine": utt.engine,
            "quick_text": utt.quick_text,
            "cut": utt.cut,
        })

    # -------------------------------------------------------- decision loop
    def _decision_loop(self) -> None:
        while not self._stop.is_set():
            utt = self._slot.get(timeout=0.25)
            if utt is None:
                continue
            try:
                self._handle(utt)
            except Exception as exc:
                log.exception("Decision error")
                self.emit("error", {"text": f"Decision error: {exc}"})

    def _rehear(self, utt: Utterance) -> bool:
        """Replace the live listener's text with Whisper's. False = Whisper heard no real speech."""
        audio, utt.audio = utt.audio, None          # the audio is dropped as soon as it is used
        if audio is None or not self.whisper.loaded:
            return True
        slow = self.whisper.device == "cpu" and self.whisper.key in GPU_MODELS
        if slow and self.cooldown_remaining() > self.settings.max_reaction_age_s:
            return True                             # big model on a CPU and we can't react anyway: skip it
        prev = self._context.get(utt.source)
        context = prev[0] if prev and utt.start - prev[1] < 20.0 else ""
        try:
            res = self.whisper.transcribe(audio, self.settings.word_hints, context)
        except Exception as exc:
            log.warning("Whisper failed on a line: %s", exc)
            return True
        if res is None:
            return True
        engine = f"Whisper {self.whisper.label} {res.seconds:.1f}s"
        if not res.text or is_hallucination(res.text, self.settings.word_hints, context):
            utt.quick_text, utt.text = utt.text, res.text
            utt.engine = engine
            return False
        utt.quick_text = utt.text
        utt.text = res.text
        utt.confidence = res.confidence
        utt.dropped_words = 0
        utt.engine = engine
        self._context[utt.source] = (res.text, utt.end)
        return True

    def _handle(self, utt: Utterance) -> None:
        s = self.settings
        gate_start, gate_until = self.engine.gate_window()
        if is_self_echo(utt.text):
            utt.audio = None
            self._report(utt, False, "own phrase", "ignored: sounds like our own 'I suppose, chap'")
            return
        if utt.end >= gate_start and utt.start <= gate_until:
            utt.audio = None
            self._report(utt, False, "feedback guard", "ignored: overlapped our playback")
            return
        if not self._rehear(utt):
            self._report(utt, False, "Whisper found no clear speech", "ignored: noise, not speech")
            return
        if is_self_echo(utt.text):
            self._report(utt, False, "own phrase", "ignored: sounds like our own 'I suppose, chap'")
            return
        if utt.end >= gate_start and utt.start <= gate_until:
            self._report(utt, False, "feedback guard", "ignored: overlapped our playback")
            return
        if utt.confidence is not None and utt.confidence < s.min_confidence:
            self._report(utt, False, f"confidence {utt.confidence:.2f} < {s.min_confidence:.2f}",
                         "ignored: unclear speech")
            return
        if not utt.text.strip():
            self._report(utt, False, "every word was unclear", "ignored: unclear speech")
            return

        verdict = self._classify(utt)
        fire, why = decide(verdict, s.sensitivity, self._rng)
        if verdict.clause and verdict.clause != utt.text:
            why += f' in "{verdict.clause}"'
        if not fire:
            self._report(utt, False, why, "no reaction", verdict.reasons)
            return
        if not s.auto_respond:
            self._report(utt, True, why, "skipped: auto-respond is off", verdict.reasons)
            return

        deadline = utt.end + s.max_reaction_age_s
        earliest = utt.end + s.reaction_delay_ms / 1000.0
        while True:
            now = time.monotonic()
            left = self.cooldown_remaining(now)
            if left > 0:  # lines spoken during the cooldown are skipped, not delayed
                self._report(utt, True, why, f"skipped: cooldown ({left:.1f} s left)", verdict.reasons)
                return
            if now > deadline:
                self._report(utt, True, why, f"discarded: stale ({now - utt.end:.1f} s old)", verdict.reasons)
                return
            if now >= earliest:
                if not self.speech.anyone_mid_speech(now):
                    break
                # Busy call: people talk over each other, so a quiet gap may never come.
                if s.busy_call_mode and now >= earliest + s.talk_over_wait_s:
                    break
            time.sleep(0.03)

        if self.engine.is_playing():
            self._report(utt, True, why, "skipped: already playing", verdict.reasons)
            return
        ok, msg = self.send_phrase(phrases.pack_category(verdict.category))
        delay = time.monotonic() - utt.end
        outcome = f"PLAYED \"{self.last_line}\" after {delay:.2f} s" if ok else f"failed: {msg}"
        self._report(utt, True, why, outcome, verdict.reasons)

    def _classify(self, utt: Utterance):
        """Whole line normally; in busy-call mode every thought in a run-on line is scored."""
        s = self.settings
        lead_in = ""
        tail = self._tails.pop(utt.source, None)
        if utt.continued and tail and utt.start - tail[1] < 3.0:
            lead_in = tail[0]
        if utt.cut:
            parts = split_clauses(utt.text)
            if parts:
                self._tails[utt.source] = (" ".join(parts[-1].split()[-6:]), utt.end)
        if s.busy_call_mode and self.classifier is self.rules:
            return classify_wall(self.rules, utt.text, lead_in)
        return self.classifier.classify(utt.text)

    # ------------------------------------------------------------- shutdown
    def shutdown(self) -> None:
        self._stop.set()
        try:
            self.stop_listening()
        except Exception:
            pass
        try:
            self.bot.stop()
        except Exception:
            pass
        self.engine.shutdown()
