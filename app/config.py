"""Settings for I Suppose Chapinator.

Only settings are persisted (device names, sliders, hotkeys). Audio and
transcripts are never written to disk.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "ISupposeChapinator"
log = logging.getLogger("chapinator.config")


def default_config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / APP_NAME / "config.json"


@dataclass
class Settings:
    # How the phrase reaches Discord: "mic" (virtual cable, sounds like you) or "bot" (Chap bot).
    output_mode: str = "mic"
    bot_token_protected: str = ""        # DPAPI-encrypted for this Windows user; never plain text
    bot_app_id: str = ""

    # Devices are stored by name because Windows device indices change.
    mic_device: str = ""
    discord_capture_device: str = ""
    output_device: str = ""

    listen_source: str = "both"          # "mic" | "discord" | "both"
    mic_passthrough: bool = True
    mic_gain: float = 1.0

    auto_respond: bool = True
    sensitivity: int = 50                # 0 = selective, 100 = chaotic
    cooldown_s: float = 5.0
    reaction_delay_ms: int = 300         # comedic beat after the speaker stops
    max_reaction_age_s: float = 3.0      # older reactions are discarded
    feedback_guard_ms: int = 1200        # ears closed this long after playback

    classifier: str = "builtin"          # "builtin" | "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_s: float = 2.0

    speech_model: str = "accurate"       # "accurate" (en-us 0.22 lgraph) | "fast" (small)
    asr_enhance: bool = True             # high-pass + automatic gain before recognition
    transcriber: str = "whisper-base"    # "whisper-base" | "whisper-small" | "whisper-turbo" | "off"
    use_gpu: bool = True                 # run Whisper on an NVIDIA graphics card when GPU support is set up
    word_hints: str = ""                 # names and game words Whisper should expect
    min_confidence: float = 0.45         # ignore lines the recognizer was unsure about
    busy_call_mode: bool = True          # overlapping talk: cut run-on speech, find questions anywhere
    max_sentence_s: float = 7.0          # busy-call mode: force a cut after this much non-stop talk
    talk_over_wait_s: float = 0.8        # busy-call mode: wait this long for a gap, then play anyway
    vosk_model: str = "vosk-model-small-en-us-0.15"   # legacy; custom names still honoured
    vosk_model_path: str = ""

    response_file: str = ""
    response_volume: float = 0.9
    phrase_pack: bool = True             # different lines for different moments (phrases.py)
    rare_drops: bool = True
    rare_chance: int = 4                 # percent of reactions that use a rare line
    disabled_lines: list = field(default_factory=list)     # phrase ids switched off
    custom_lines: dict = field(default_factory=dict)       # category -> [recording paths]
    check_updates: bool = True           # look for a newer release on GitHub at start-up
    skipped_version: str = ""            # "Skip this version" in the update prompt
    voice_id: str = ""                   # bundled voice id, "windows", or "" for the default
    monitor_response: bool = True        # also hear the phrase on your own headset
    monitor_device: str = ""             # "" = the device Discord plays to
    monitor_volume: float = 0.7
    tts_text: str = "I suppose, chap."

    wizard_done: bool = False

    hotkey_toggle: str = "<ctrl>+<alt>+a"
    hotkey_play: str = "<ctrl>+<alt>+s"

    def _validate_phrases(self) -> None:
        from phrases import CATEGORIES, LINES_BY_ID
        self.rare_chance = int(_clamp(self.rare_chance, 1, 50))
        dl = self.disabled_lines if isinstance(self.disabled_lines, list) else []
        self.disabled_lines = sorted({str(x) for x in dl if str(x) in LINES_BY_ID})
        cl = self.custom_lines if isinstance(self.custom_lines, dict) else {}
        clean = {}
        for cat, paths in cl.items():
            if cat in CATEGORIES and isinstance(paths, list):
                seen = []
                for p in paths:
                    if isinstance(p, str) and p.strip() and p not in seen:
                        seen.append(p)
                if seen:
                    clean[cat] = seen[:12]
        self.custom_lines = clean

    def validate(self) -> "Settings":
        self._validate_phrases()
        if self.output_mode not in ("mic", "bot"):
            self.output_mode = "mic"
        if self.listen_source not in ("mic", "discord", "both"):
            self.listen_source = "both"
        if self.classifier not in ("builtin", "ollama"):
            self.classifier = "builtin"
        if self.speech_model not in ("accurate", "fast"):
            self.speech_model = "accurate"
        if self.transcriber not in ("whisper-base", "whisper-small", "whisper-turbo", "off"):
            self.transcriber = "whisper-base"
        self.word_hints = " ".join(self.word_hints.split())[:300]
        self.min_confidence = _clamp(self.min_confidence, 0.0, 0.95)
        self.mic_gain = _clamp(self.mic_gain, 0.0, 4.0)
        self.sensitivity = int(_clamp(self.sensitivity, 0, 100))
        self.cooldown_s = _clamp(self.cooldown_s, 0.0, 120.0)
        self.reaction_delay_ms = int(_clamp(self.reaction_delay_ms, 0, 2000))
        self.max_reaction_age_s = _clamp(self.max_reaction_age_s, 0.5, 10.0)
        self.max_sentence_s = _clamp(self.max_sentence_s, 3.0, 20.0)
        self.talk_over_wait_s = _clamp(self.talk_over_wait_s, 0.0, 3.0)
        self.feedback_guard_ms = int(_clamp(self.feedback_guard_ms, 0, 5000))
        self.ollama_timeout_s = _clamp(self.ollama_timeout_s, 0.3, 15.0)
        self.response_volume = _clamp(self.response_volume, 0.0, 2.0)
        self.monitor_volume = _clamp(self.monitor_volume, 0.0, 2.0)
        if not self.tts_text.strip():
            self.tts_text = "I suppose, chap."
        return self


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def load_settings(path: Path | None = None) -> Settings:
    path = path or default_config_path()
    settings = Settings()
    if not path.exists():
        log.info("No config at %s, using defaults", path)
        return settings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Config unreadable (%s); using defaults", exc)
        return settings
    if not isinstance(raw, dict):
        log.warning("Config is not an object; using defaults")
        return settings
    for f in fields(Settings):
        if f.name not in raw:
            continue
        default = getattr(settings, f.name)
        value = raw[f.name]
        try:
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, int):
                value = int(value)
            elif isinstance(default, float):
                value = float(value)
            elif isinstance(default, str):
                value = str(value)
        except (TypeError, ValueError):
            log.warning("Bad value for %s in config; keeping default", f.name)
            continue
        setattr(settings, f.name, value)
    return settings.validate()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or default_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="config-", suffix=".json", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(asdict(settings.validate()), fh, indent=2)
        os.replace(tmp, path)
        log.debug("Settings saved to %s", path)
    except OSError as exc:
        log.error("Could not save settings to %s: %s", path, exc)
