"""Audio routing for I Suppose Chapinator (Windows, WASAPI via PyAudioWPatch).

Signal paths
------------
  physical mic --(gain)--+--> [mix] --> virtual cable playback device --> Discord input
                         |      ^
  response clip ---------|------+   (never touches the capture path)
                         |
                         +--> 16 kHz --> speech recognizer "mic"

  Discord output device (loopback) or 2nd cable --> 16 kHz --> recognizer "discord"

Incoming Discord audio is only ever analysed, never mixed into the outgoing
signal, so nobody hears themselves echoed. While the clip plays, and for a
guard period afterwards, both recognizer feeds receive silence so the app
cannot hear its own "I suppose, chap." and loop.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np

log = logging.getLogger("chapinator.audio")

ASR_RATE = 16000
BLOCK_SECONDS = 0.010
LOOPBACK_SUFFIX = " [Loopback]"


def _pyaudio():
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as exc:
        raise RuntimeError(
            "PyAudioWPatch is not installed or this is not Windows. Run: pip install PyAudioWPatch"
        ) from exc
    return pyaudio


@dataclass(frozen=True)
class Device:
    index: int
    name: str
    max_in: int
    max_out: int
    rate: int
    loopback: bool

    @property
    def label(self) -> str:
        return self.name


def list_devices(pa) -> tuple[list[Device], list[Device], list[Device]]:
    """Return (microphones, capture candidates, outputs) on the WASAPI host API."""
    pyaudio = _pyaudio()
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    except OSError as exc:
        raise RuntimeError("WASAPI is not available on this system") from exc

    seen: dict[int, Device] = {}
    for i in range(int(wasapi["deviceCount"])):
        info = pa.get_device_info_by_host_api_device_index(wasapi["index"], i)
        seen[int(info["index"])] = _to_device(info)
    try:
        for info in pa.get_loopback_device_info_generator():
            seen[int(info["index"])] = _to_device(info, force_loopback=True)
    except Exception as exc:  # older builds
        log.debug("Loopback enumeration failed: %s", exc)

    devices = sorted(seen.values(), key=lambda d: d.name.lower())
    mics = [d for d in devices if d.max_in > 0 and not d.loopback]
    outputs = [d for d in devices if d.max_out > 0 and not d.loopback]
    loopbacks = [d for d in devices if d.loopback and d.max_in > 0]
    capture = loopbacks + mics  # a 2nd virtual cable's output is a normal input
    return mics, capture, outputs


def _to_device(info: dict, force_loopback: bool = False) -> Device:
    name = str(info["name"])
    loopback = bool(info.get("isLoopbackDevice", False)) or force_loopback
    if loopback and not name.endswith(LOOPBACK_SUFFIX) and "[Loopback]" not in name:
        name += LOOPBACK_SUFFIX
    return Device(
        index=int(info["index"]),
        name=name,
        max_in=int(info["maxInputChannels"]),
        max_out=int(info["maxOutputChannels"]),
        rate=int(info["defaultSampleRate"]),
        loopback=loopback,
    )


def routing_problem(mic: Device | None, capture: Device | None, output: Device | None,
                    output_required: bool = True) -> str | None:
    """Detect device combos that would create a feedback loop or echo."""
    if output is None:
        if output_required:
            return "Pick the virtual cable playback device (e.g. 'CABLE Input') as 'Send to Discord'."
        if mic is None and capture is None:
            return "Pick your microphone or the device Discord plays to, so the app has something to hear."
        return None
    base_out = output.name.lower()
    if mic is not None:
        if mic.name.lower() == base_out:
            return "Microphone and 'Send to Discord' are the same device."
        if "cable" in base_out and "cable" in mic.name.lower() and _same_cable(mic.name, output.name):
            return ("Your microphone is the output side of the cable you send to; the app would hear "
                    "itself. Pick your real microphone.")
    if capture is not None:
        cap_base = capture.name.replace(LOOPBACK_SUFFIX, "").strip().lower()
        if capture.loopback and cap_base == base_out:
            return ("Discord capture is the loopback of the cable you send to; outgoing audio would be "
                    "re-captured. Capture the device Discord *plays* to instead.")
        if not capture.loopback and _same_cable(capture.name, output.name):
            return ("Discord capture is the other end of the cable you send to; outgoing audio would be "
                    "re-captured. Use a separate cable (e.g. CABLE-A) for Discord's output.")
    return None


def _cable_tag(name: str) -> str | None:
    lowered = name.lower()
    if "vb-audio" not in lowered and "cable" not in lowered:
        return None
    for tag in ("cable-a", "cable-b", "cable-c", "cable-d"):
        if tag in lowered:
            return tag
    return "cable"


def _same_cable(a: str, b: str) -> bool:
    ta, tb = _cable_tag(a), _cable_tag(b)
    return ta is not None and ta == tb


class SampleFifo:
    """Bounded, self-priming mono sample FIFO between two audio clocks."""

    def __init__(self, max_samples: int, prime_samples: int) -> None:
        self._chunks: deque[np.ndarray] = deque()
        self._count = 0
        self._max = max_samples
        self._prime = prime_samples
        self._primed = False
        self._lock = threading.Lock()

    def push(self, x: np.ndarray) -> None:
        if x.size == 0:
            return
        with self._lock:
            self._chunks.append(x)
            self._count += x.size
            while self._count > self._max:  # drop the oldest audio to cap latency
                over = self._count - self._max
                head = self._chunks[0]
                if head.size <= over:
                    self._chunks.popleft()
                    self._count -= head.size
                else:
                    self._chunks[0] = head[over:]
                    self._count -= over

    def pop(self, n: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float32)
        with self._lock:
            if not self._primed:
                if self._count < self._prime:
                    return out
                self._primed = True
            filled = 0
            while filled < n and self._chunks:
                head = self._chunks[0]
                take = min(n - filled, head.size)
                out[filled:filled + take] = head[:take]
                if take == head.size:
                    self._chunks.popleft()
                else:
                    self._chunks[0] = head[take:]
                filled += take
                self._count -= take
            if filled < n:
                self._primed = False  # underrun: rebuild a cushion before resuming
        return out

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._count = 0
            self._primed = False


class _Resampler:
    """Streaming resampler; pass-through when rates match."""

    def __init__(self, src: int, dst: int, quality: str) -> None:
        self._identity = src == dst
        self._rs = None
        if not self._identity:
            import soxr
            self._rs = soxr.ResampleStream(src, dst, 1, dtype="float32", quality=quality)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if self._identity:
            return x
        return self._rs.resample_chunk(x)


class AudioEngine:
    def __init__(self, asr_sink: Callable[[str, bytes], None]) -> None:
        self.pyaudio = _pyaudio()
        self.pa = self.pyaudio.PyAudio()
        self._asr_sink = asr_sink

        # Tunables, safe to set from any thread.
        self.volume = 0.9
        self.mic_gain = 1.0
        self.passthrough = True
        self.feedback_guard_s = 1.2
        self.asr_sources: set[str] = set()
        self.monitor_enabled = True       # also play the phrase on your own headset
        self.monitor_volume = 0.7

        self._lock = threading.Lock()
        self._clip: np.ndarray | None = None
        self._clip_pos = 0
        self._playing = False
        self._play_started = 0.0
        self._last_play_end = -1e9
        self._ext_until = 0.0            # Chap bot playback in progress until this time
        self._gate_start = -1e9
        self._gate_until = -1e9
        self._preview_busy = False
        self._mon_clip: np.ndarray | None = None
        self._mon_pos = 0
        self._mon_playing = False
        self._mon_deadline = 0.0
        self._mon_stream = None
        self._mon_channels = 2
        self.mon_rate = 48000

        self.levels = {"mic": 0.0, "discord": 0.0}
        self.running = False
        self.out_rate = 48000
        self._streams: list = []
        self._out_channels = 2
        self._mic_channels = 1
        self._cap_channels = 2
        self._mic_fifo: SampleFifo | None = None
        self._mic_to_out: _Resampler | None = None
        self._mic_to_asr: _Resampler | None = None
        self._cap_to_asr: _Resampler | None = None
        self._clip_provider: Callable[[int], np.ndarray | None] | None = None
        self._cb_errors = 0
        self.devices: dict[str, Device | None] = {"mic": None, "capture": None, "output": None,
                                                  "monitor": None}

    # ------------------------------------------------------------------ devices
    def enumerate(self) -> tuple[list[Device], list[Device], list[Device]]:
        return list_devices(self.pa)

    def find(self, name: str, pool: list[Device]) -> Device | None:
        for d in pool:
            if d.name == name:
                return d
        return None

    # ---------------------------------------------------------------- lifecycle
    def start(self, mic: Device | None, capture: Device | None, output: Device | None,
              clip_provider: Callable[[int], np.ndarray | None], monitor: Device | None = None) -> None:
        """output=None: listen-only (bot mode). The phrase then goes out through the Chap bot."""
        self.stop()
        problem = routing_problem(mic, capture, output, output_required=False)
        if problem:
            raise RuntimeError(problem)
        if output is None:
            monitor = None
        if monitor is not None and (monitor.name == output.name or _cable_tag(monitor.name)):
            log.warning("Headset device %s is a virtual cable; not using it to monitor", monitor.name)
            monitor = None
        pa, pyaudio = self.pa, self.pyaudio
        self._clip_provider = clip_provider
        self.out_rate = output.rate if output is not None else 48000
        # WASAPI shared mode wants the device's own mix format, so open with its
        # native channel count and rate, then convert in code.
        self._out_channels = max(1, output.max_out) if output is not None else 2
        out_block = max(64, int(self.out_rate * BLOCK_SECONDS))
        self._mic_fifo = SampleFifo(max_samples=int(self.out_rate * 0.12),
                                    prime_samples=int(self.out_rate * 0.03))
        self.devices = {"mic": mic, "capture": capture, "output": output, "monitor": None}
        opened = []
        try:
            if output is not None:
                opened.append(pa.open(
                    format=pyaudio.paFloat32, channels=self._out_channels, rate=self.out_rate,
                    output=True, output_device_index=output.index,
                    frames_per_buffer=out_block, stream_callback=self._out_cb, start=False))
            if mic is not None:
                self._mic_channels = max(1, mic.max_in)
                self._mic_to_out = _Resampler(mic.rate, self.out_rate, "MQ")
                self._mic_to_asr = _Resampler(mic.rate, ASR_RATE, "HQ")
                opened.append(pa.open(
                    format=pyaudio.paFloat32, channels=self._mic_channels, rate=mic.rate,
                    input=True, input_device_index=mic.index,
                    frames_per_buffer=max(64, int(mic.rate * BLOCK_SECONDS)),
                    stream_callback=self._mic_cb, start=False))
            if capture is not None:
                self._cap_channels = capture.max_in
                self._cap_to_asr = _Resampler(capture.rate, ASR_RATE, "HQ")
                opened.append(pa.open(
                    format=pyaudio.paFloat32, channels=self._cap_channels, rate=capture.rate,
                    input=True, input_device_index=capture.index,
                    frames_per_buffer=max(64, int(capture.rate * BLOCK_SECONDS)),
                    stream_callback=self._cap_cb, start=False))
            for s in opened:
                s.start_stream()
        except Exception as exc:
            for s in opened:
                try:
                    s.close()
                except Exception:
                    pass
            raise RuntimeError(f"Could not open audio devices: {exc}") from exc
        self._streams = opened
        if monitor is not None:  # optional extra output; a failure here must not break routing
            try:
                self.mon_rate = monitor.rate
                self._mon_channels = max(1, monitor.max_out)
                mon = pa.open(
                    format=pyaudio.paFloat32, channels=self._mon_channels, rate=self.mon_rate,
                    output=True, output_device_index=monitor.index,
                    frames_per_buffer=max(64, int(self.mon_rate * BLOCK_SECONDS)),
                    stream_callback=self._mon_cb, start=False)
                mon.start_stream()
                self._streams.append(mon)
                self._mon_stream = mon
                self.devices["monitor"] = monitor
            except Exception as exc:
                log.warning("Could not open headset %s for monitoring: %s", monitor.name, exc)
        self.running = True
        log.info("Audio running: mic=%s | capture=%s | out=%s @ %d Hz | headset=%s",
                 mic.name if mic else "-", capture.name if capture else "-",
                 output.name if output else "(none: Chap bot)", self.out_rate,
                 monitor.name if self.devices["monitor"] else "-")

    def stop(self) -> None:
        for s in self._streams:
            try:
                s.stop_stream()
                s.close()
            except Exception as exc:
                log.debug("Closing stream: %s", exc)
        self._streams = []
        self._mon_stream = None
        self.running = False
        with self._lock:
            self._playing = False
            self._clip = None
            self._mon_playing = False
            self._mon_clip = None
        if self._mic_fifo:
            self._mic_fifo.clear()

    def reinitialize(self) -> None:
        """Re-create PortAudio so devices installed since launch (e.g. VB-CABLE) appear."""
        self.stop()
        try:
            self.pa.terminate()
        except Exception:
            pass
        self.pa = self.pyaudio.PyAudio()

    def shutdown(self) -> None:
        self.stop()
        try:
            self.pa.terminate()
        except Exception:
            pass

    # ----------------------------------------------------------------- playback
    def begin_external(self, duration_s: float, slack_s: float = 0.4) -> tuple[bool, str]:
        """Reserve the 'speaker' for a clip played elsewhere (the Chap bot): no overlap, ears closed."""
        now = time.monotonic()
        self._check_monitor_stall(now)
        with self._lock:
            if self._playing or self._mon_playing or now < self._ext_until:
                return False, "already playing"
            self._prev_gate = (self._gate_start, self._gate_until)
            self._ext_until = now + duration_s + slack_s     # network + Discord jitter
            self._play_started = now
            self._gate_start = now
            self._gate_until = self._ext_until + self.feedback_guard_s
            self._prev_play_end = self._last_play_end
            self._last_play_end = self._ext_until
        return True, "reserved"

    def cancel_external(self) -> None:
        """The bot could not play after all: release the reservation."""
        with self._lock:
            self._ext_until = 0.0
            self._gate_start, self._gate_until = getattr(self, "_prev_gate", (-1e9, -1e9))
            self._last_play_end = getattr(self, "_prev_play_end", -1e9)

    def play_response(self) -> tuple[bool, str]:
        """Start the clip. Never overlaps and never queues."""
        if not self.running:
            return False, "audio routing is not running"
        if self.devices.get("output") is None:
            return False, "no virtual cable selected (mic mode needs 'Send to Discord')"
        if time.monotonic() < self._ext_until:
            return False, "already playing"
        clip = self._clip_provider(self.out_rate) if self._clip_provider else None
        if clip is None or clip.size == 0:
            return False, "no response sound loaded"
        mon_clip = None
        if self._mon_stream is not None and self.monitor_enabled:
            mon_clip = self._clip_provider(self.mon_rate)
        self._check_monitor_stall(time.monotonic())
        with self._lock:
            if self._playing or self._mon_playing:
                return False, "already playing"
            self._clip = clip
            self._clip_pos = 0
            self._playing = True
            if mon_clip is not None and mon_clip.size:
                self._mon_clip = mon_clip
                self._mon_pos = 0
                self._mon_playing = True
                self._mon_deadline = time.monotonic() + mon_clip.size / self.mon_rate + 1.0
            now = time.monotonic()
            self._play_started = now
            self._gate_start = now
            self._gate_until = float("inf")
        return True, "playing"

    def preview_locally(self, clip_provider: Callable[[int], np.ndarray | None]) -> tuple[bool, str]:
        """Play the clip on the default Windows speakers (not into Discord)."""
        if self._preview_busy:
            return False, "preview already playing"
        try:
            dev = self.pa.get_default_wasapi_device(d_out=True)
        except Exception:
            dev = self.pa.get_default_output_device_info()
        rate = int(dev["defaultSampleRate"])
        clip = clip_provider(rate)
        if clip is None:
            return False, "no response sound loaded"
        channels = max(1, int(dev["maxOutputChannels"]))
        frames = np.repeat((clip * self.volume)[:, None], channels, axis=1).astype(np.float32)
        duration = clip.size / rate
        with self._lock:  # the loopback capture may hear the speakers
            now = time.monotonic()
            self._gate_start = now
            self._gate_until = max(self._gate_until, now + duration + self.feedback_guard_s + 0.3)
        self._preview_busy = True

        def worker():
            try:
                stream = self.pa.open(format=self.pyaudio.paFloat32, channels=channels, rate=rate,
                                      output=True, output_device_index=int(dev["index"]))
                stream.write(np.clip(frames, -1, 1).tobytes())
                stream.stop_stream()
                stream.close()
            except Exception as exc:
                log.error("Local preview failed: %s", exc)
            finally:
                self._preview_busy = False

        threading.Thread(target=worker, name="preview", daemon=True).start()
        return True, f"previewing on {dev['name']}"

    def is_playing(self) -> bool:
        now = time.monotonic()
        self._check_monitor_stall(now)
        return self._playing or self._mon_playing or now < self._ext_until

    def _check_monitor_stall(self, now: float) -> None:
        """If the headset stops pulling audio (unplugged), don't stay deaf or blocked forever."""
        if self._mon_playing and now > self._mon_deadline:
            with self._lock:
                if self._mon_playing and now > self._mon_deadline:
                    log.warning("Headset playback stalled; releasing it")
                    self._mon_playing = False
                    self._mon_clip = None
                    self._end_gate(now)

    @property
    def last_play_end(self) -> float:
        return self._last_play_end

    def gate_window(self) -> tuple[float, float]:
        return self._gate_start, self._gate_until

    def _gated(self, now: float) -> bool:
        self._check_monitor_stall(now)
        return self._playing or self._mon_playing or now < self._ext_until or now < self._gate_until

    # ---------------------------------------------------------------- callbacks
    def _report_cb_error(self, where: str, exc: Exception) -> None:
        self._cb_errors += 1
        if self._cb_errors <= 5 or self._cb_errors % 500 == 0:
            log.error("Audio callback error in %s (%d total): %s", where, self._cb_errors, exc)

    def _feed_asr(self, source: str, x16k: np.ndarray, now: float) -> None:
        if x16k.size == 0:
            return
        level = float(np.sqrt(np.mean(x16k * x16k)))
        self.levels[source] = max(level, self.levels[source] * 0.85)
        if source not in self.asr_sources:
            return
        if self._gated(now):
            x16k = np.zeros_like(x16k)
        pcm = (np.clip(x16k, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self._asr_sink(source, pcm)

    def _mic_cb(self, in_data, frame_count, time_info, status):
        try:
            x = np.frombuffer(in_data, dtype=np.float32)
            if self._mic_channels > 1:
                x = x.reshape(-1, self._mic_channels).mean(axis=1)
            x = (x * self.mic_gain).astype(np.float32)
            if self.passthrough and self._mic_fifo is not None and self.devices.get("output") is not None:
                self._mic_fifo.push(self._mic_to_out(x))
            self._feed_asr("mic", self._mic_to_asr(x), time.monotonic())
        except Exception as exc:
            self._report_cb_error("mic", exc)
        return None, self.pyaudio.paContinue

    def _cap_cb(self, in_data, frame_count, time_info, status):
        try:
            x = np.frombuffer(in_data, dtype=np.float32)
            if self._cap_channels > 1:
                x = x.reshape(-1, self._cap_channels).mean(axis=1)
            self._feed_asr("discord", self._cap_to_asr(x.astype(np.float32)), time.monotonic())
        except Exception as exc:
            self._report_cb_error("capture", exc)
        return None, self.pyaudio.paContinue

    def _end_gate(self, now: float) -> None:
        """Called (under lock) when one playback path finishes; ears stay shut until both are done."""
        if self._playing or self._mon_playing:
            self._gate_until = float("inf")
        else:
            self._gate_until = now + self.feedback_guard_s

    def _mon_cb(self, in_data, frame_count, time_info, status):
        """Headset monitor: carries only the phrase, never your mic or Discord audio."""
        out = np.zeros(frame_count, dtype=np.float32)
        try:
            if self._mon_playing:
                with self._lock:
                    clip = self._mon_clip
                    if clip is not None:
                        end = min(self._mon_pos + frame_count, clip.size)
                        n = end - self._mon_pos
                        out[:n] = clip[self._mon_pos:end] * (self.volume * self.monitor_volume)
                        self._mon_pos = end
                        if end >= clip.size:
                            self._mon_playing = False
                            self._mon_clip = None
                            self._end_gate(time.monotonic())
            np.clip(out, -1.0, 1.0, out=out)
            if self._mon_channels > 1:
                out = np.repeat(out[:, None], self._mon_channels, axis=1)
            return out.astype(np.float32).tobytes(), self.pyaudio.paContinue
        except Exception as exc:
            self._report_cb_error("headset", exc)
            return (np.zeros(frame_count * self._mon_channels, dtype=np.float32).tobytes(),
                    self.pyaudio.paContinue)

    def _out_cb(self, in_data, frame_count, time_info, status):
        try:
            if self.passthrough and self._mic_fifo is not None:
                mix = self._mic_fifo.pop(frame_count)
            else:
                mix = np.zeros(frame_count, dtype=np.float32)
            if self._playing:
                with self._lock:
                    clip = self._clip
                    if clip is not None:
                        end = min(self._clip_pos + frame_count, clip.size)
                        n = end - self._clip_pos
                        mix[:n] += clip[self._clip_pos:end] * self.volume
                        self._clip_pos = end
                        if end >= clip.size:
                            now = time.monotonic()
                            self._playing = False
                            self._clip = None
                            self._last_play_end = now
                            self._end_gate(now)
            np.clip(mix, -1.0, 1.0, out=mix)
            if self._out_channels > 1:
                mix = np.repeat(mix[:, None], self._out_channels, axis=1)
            return mix.astype(np.float32).tobytes(), self.pyaudio.paContinue
        except Exception as exc:
            self._report_cb_error("output", exc)
            silence = np.zeros(frame_count * self._out_channels, dtype=np.float32)
            return silence.tobytes(), self.pyaudio.paContinue
