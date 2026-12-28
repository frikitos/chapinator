"""Packaged-app self test: proves every bundled component loads without a Python install.

Run:  Chapinator.exe --self-test report.json      (exit code 0 = all checks passed)
No audio is played or recorded; devices are only listed.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import time
import traceback
from pathlib import Path


# Cloud build machines have no sound card and may have no interactive desktop. There, a
# failure of these checks is reported as a note instead of failing the build; everything
# else (models, Whisper, Discord voice, classifier, settings, imports) must still pass.
CI_HARDWARE_CHECKS = {"Windows audio (WASAPI)", "global hotkeys", "GUI toolkit"}


def run_self_test(report_path: Path) -> int:
    results: list[dict] = []
    on_ci = os.environ.get("CHAPINATOR_CI", "") == "1"

    def check(name: str, fn) -> None:
        t0 = time.perf_counter()
        try:
            detail = fn()
            results.append({"check": name, "ok": True, "detail": str(detail or ""),
                            "ms": round((time.perf_counter() - t0) * 1000)})
        except BaseException as exc:  # noqa: BLE001 - report everything, never crash the exe
            if on_ci and name in CI_HARDWARE_CHECKS:
                results.append({"check": name, "ok": True, "ci_note": True,
                                "detail": f"not checked on the build server (no hardware): {type(exc).__name__}: {exc}",
                                "ms": round((time.perf_counter() - t0) * 1000)})
                return
            results.append({"check": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}",
                            "trace": traceback.format_exc(limit=6),
                            "ms": round((time.perf_counter() - t0) * 1000)})

    def frozen():
        return f"frozen={getattr(sys, 'frozen', False)} python={platform.python_version()} exe={sys.executable}"

    def numpy_soxr():
        import numpy as np
        import soxr
        y = soxr.resample(np.zeros(4800, dtype=np.float32), 48000, 16000)
        rs = soxr.ResampleStream(44100, 16000, 1, dtype="float32", quality="HQ")
        rs.resample_chunk(np.zeros(441, dtype=np.float32))
        assert y.shape[0] == 1600, y.shape
        return f"numpy {np.__version__}, soxr {getattr(soxr, '__version__', '?')}"

    def phrase():
        from paths import bundled_phrase, bundled_voices
        from response_sound import ResponseSound
        p = bundled_phrase()
        voices = bundled_voices()
        if p is None and not voices:
            return "no bundled phrase (app will use Windows TTS at runtime)"
        for path in ([str(p)] if p else []) + [v["path"] for v in voices]:
            snd = ResponseSound()
            snd.load_file(path)
            clip = snd.rendered(48000)
            assert clip is not None and clip.size > 1000, path
        lines = sum(len(v.get("lines", {})) for v in voices)
        for v in voices:                                 # spot-check one pack line per voice
            extra = [q for k, q in v.get("lines", {}).items() if k != "suppose"]
            if extra:
                snd = ResponseSound()
                snd.load_file(extra[0])
                assert snd.rendered(48000) is not None
        return (f"default clip ok; {len(voices)} neural voice(s), {lines} phrase-pack clip(s) "
                f"({lines // max(1, len(voices))} lines each) load and resample")

    def speech():
        import vosk
        from model_manager import SPEECH_MODELS, find_model
        found = {k: find_model(name) for k, (name, _l) in SPEECH_MODELS.items()}
        path = found["accurate"] or found["fast"]
        if path is None:
            raise FileNotFoundError("bundled speech model missing")
        vosk.SetLogLevel(-1)
        model = vosk.Model(model_path=str(path))
        rec = vosk.KaldiRecognizer(model, 16000)
        rec.SetWords(True)
        from speech import AudioConditioner
        cond = AudioConditioner()
        for _ in range(10):
            rec.AcceptWaveform(cond.process(bytes(3200)))
        json.loads(rec.FinalResult())
        bundled = ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in found.items())
        return f"model {path.name} loaded and decoded 1 s of audio (bundled: {bundled})"

    def whisper():
        import numpy as np
        from whisper_engine import WhisperEngine, available, find_whisper_model
        ok, why = available()
        if not ok:
            raise RuntimeError(why)
        path = find_whisper_model("whisper-base")
        if path is None:
            raise FileNotFoundError("bundled Whisper base.en model missing")
        eng = WhisperEngine()
        eng.load("whisper-base", path)
        t = np.arange(int(16000 * 2.0)) / 16000
        tone = (np.sin(2 * np.pi * 220 * t) * 0.2 * 32767).astype("<i2").tobytes()
        res = eng.transcribe(tone, "Minecraft")
        assert res is not None
        eng.unload()
        return f"Whisper base.en loaded on {eng.cpu_threads()} CPU threads; 2 s clip in {res.seconds:.2f} s"

    def discord_voice():
        import discord
        import discord.opus
        import discord.voice_state as vs
        import nacl.secret  # noqa: F401 - voice transport encryption
        if not vs.has_dave:
            raise RuntimeError("davey (Discord's required DAVE voice encryption) is missing")
        discord.opus._load_default()
        if not discord.opus.is_loaded():
            raise RuntimeError("Opus audio codec failed to load")
        import secret_store
        assert secret_store.unprotect(secret_store.protect("test-token")) == "test-token"
        return f"discord.py {discord.__version__}, Opus loaded, DAVE ready, token encryption ok"

    def gpu_support():
        import gpu_runtime
        import ctranslate2
        n = gpu_runtime.cuda_device_count()
        libs = "installed" if gpu_runtime.runtime_ready() else "not downloaded (optional)"
        from pathlib import Path as _P
        cudnn = (_P(ctranslate2.__file__).parent / "cudnn64_9.dll").is_file()
        if sys.platform == "win32" and not cudnn:
            raise RuntimeError("CTranslate2's cuDNN loader (cudnn64_9.dll) was not bundled; GPU mode would fail")
        return f"{n} NVIDIA GPU(s) found; GPU libraries {libs}; cuDNN loader bundled: {cudnn}"

    def audio_api():
        from audio_engine import AudioEngine
        eng = AudioEngine(asr_sink=lambda *_: None)
        try:
            mics, caps, outs = eng.enumerate()
            import vbcable
            cin, cout = vbcable.find_cable([d.name for d in outs], [d.name for d in mics])
            return (f"WASAPI ok: {len(mics)} inputs, {len(caps)} capture candidates, {len(outs)} outputs; "
                    f"VB-CABLE {'found' if cin and cout else 'not installed'}")
        finally:
            eng.shutdown()

    def hotkeys():
        from pynput import keyboard
        keyboard.HotKey.parse("<ctrl>+<alt>+a")
        listener = keyboard.GlobalHotKeys({"<ctrl>+<alt>+<shift>+<f12>": lambda: None})
        listener.start()
        time.sleep(0.2)
        listener.stop()
        return "pynput global hotkeys ok"

    def gui():
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        version = root.tk.call("info", "patchlevel")
        root.update_idletasks()
        root.destroy()
        return f"Tk {version}"

    def classifier():
        from classifier import RuleClassifier, decide
        import random
        clf, rng = RuleClassifier(), random.Random(0)
        expect = {
            "are you getting on minecraft": True,
            "we should probably head back": True,
            "i reckon i could beat a goose in hand to hand combat": True,
            "what time is it": False,
        }
        for text, want in expect.items():
            got, why = decide(clf.classify(text), 50, rng)
            assert got == want, f"{text!r}: got {got} ({why})"
        return "4/4 example decisions correct"

    def settings_io():
        from config import Settings, load_settings, save_settings
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            save_settings(Settings(cooldown_s=7.5), path)
            assert load_settings(path).cooldown_s == 7.5
        return "settings round-trip ok"

    def core_wiring():
        import controller  # noqa: F401 - import graph of the whole app
        import wizard  # noqa: F401
        return "all modules import"

    for name, fn in [("runtime", frozen), ("numpy + soxr", numpy_soxr), ("bundled phrase", phrase),
                     ("speech model (Vosk)", speech), ("Whisper transcription", whisper),
                     ("Chap bot (Discord voice)", discord_voice), ("NVIDIA GPU support", gpu_support), ("Windows audio (WASAPI)", audio_api),
                     ("global hotkeys", hotkeys), ("GUI toolkit", gui), ("trigger classifier", classifier),
                     ("settings file", settings_io), ("module imports", core_wiring)]:
        check(name, fn)

    ok = all(r["ok"] for r in results)
    report = {"ok": ok, "platform": platform.platform(), "results": results,
              "python_env": {k: os.environ.get(k, "") for k in ("PYTHONHOME", "PYTHONPATH")}}
    try:
        Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1
