"""I Suppose Chapinator - desktop companion for Discord voice calls.

Launch:   python app.py            (or Chapinator.exe when installed)
Options:  --debug                  verbose logging
          --list-devices           print WASAPI devices and exit
          --config PATH            use a different settings file
          --self-test REPORT.json  check every bundled component and exit (used by the build)
          --wizard                 open the setup wizard even if it was completed
"""
from __future__ import annotations

import argparse
import logging
import math
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import theme as T
from config import Settings, default_config_path, load_settings, save_settings
from paths import bundled_phrase, bundled_voices, is_frozen, log_dir

log = logging.getLogger("chapinator.app")

NONE_MIC = "(none - no microphone)"
NONE_CAPTURE = "(none - don't listen to Discord)"
AUTO_HEADSET = "(auto - where Discord plays)"
VOICE_WINDOWS = "Windows built-in voice (robotic)"
VOICE_FILE = "My own recording..."
TRANSCRIPT_MAX_LINES = 300
APP_VERSION = "1.8.0"


class Hotkeys:
    """Global shortcuts via pynput. Callbacks only enqueue; work happens on the UI thread."""

    def __init__(self, events: queue.Queue) -> None:
        self._events = events
        self._listener = None

    def start(self, toggle: str, play: str) -> str | None:
        self.stop()
        try:
            from pynput import keyboard
        except ImportError:
            return "pynput is not installed (pip install pynput); global shortcuts disabled."
        try:
            keyboard.HotKey.parse(toggle)
            keyboard.HotKey.parse(play)
        except ValueError as exc:
            return f"Invalid shortcut: {exc}. Use the form <ctrl>+<alt>+a"
        if toggle.strip().lower() == play.strip().lower():
            return "The two shortcuts must be different."
        try:
            self._listener = keyboard.GlobalHotKeys({
                toggle: lambda: self._events.put(("hotkey", {"action": "toggle"})),
                play: lambda: self._events.put(("hotkey", {"action": "play"})),
            })
            self._listener.daemon = True
            self._listener.start()
        except Exception as exc:
            self._listener = None
            return f"Could not register shortcuts: {exc}"
        log.info("Shortcuts: toggle=%s play=%s", toggle, play)
        return None

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None


class ChapinatorApp:
    def __init__(self, root: tk.Tk, settings: Settings, config_path: Path, force_wizard: bool = False) -> None:
        from controller import Chapinator  # imported late so --help works without deps

        self.root = root
        self.settings = settings
        self.config_path = config_path
        self.events: queue.Queue = queue.Queue()
        self.core = Chapinator(settings, emit=lambda kind, payload: self.events.put((kind, payload)))
        self.hotkeys = Hotkeys(self.events)
        self._listening_reminded = False
        self._busy = False
        self._devices = ([], [], [])
        self._partials = {"mic": "", "discord": ""}

        root.title("I Suppose Chapinator")
        root.geometry("840x780")
        root.minsize(720, 600)
        self._build_menu()
        self._build_ui()
        self._load_sound_initial()
        self._refresh_devices(initial=True)
        self._apply_hotkeys(show_errors=False)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(50, self._poll_events)
        root.after(250, self._tick_status)
        if is_frozen():
            root.after(4000, self._check_updates)          # quietly look for a newer release
        self.wizard = None
        if force_wizard or not settings.wizard_done:
            root.after(400, self.open_wizard)
        elif settings.output_mode == "mic" and not self._cable_present():
            self._log_line("VB-CABLE not found. Use Setup > Run setup wizard to install it.", "error")

    # =============================================================== menu
    def _build_menu(self) -> None:
        bar = tk.Menu(self.root)
        setup = tk.Menu(bar, tearoff=False)
        setup.add_command(label="Run setup wizard...", command=self.open_wizard)
        setup.add_command(label="Rescan audio devices", command=self._rescan_devices)
        setup.add_separator()
        setup.add_command(label="VB-CABLE official page", command=self._open_vbcable_page)
        setup.add_command(label="Open Windows sound settings", command=self._open_sound_settings)
        bar.add_cascade(label="Setup", menu=setup)
        help_menu = tk.Menu(bar, tearoff=False)
        help_menu.add_command(label="Check for updates...", command=lambda: self._check_updates(manual=True))
        self.check_updates_var = tk.BooleanVar(value=self.settings.check_updates)
        help_menu.add_checkbutton(label="Check for updates at start-up", variable=self.check_updates_var,
                                  command=self._on_update_pref)
        help_menu.add_separator()
        help_menu.add_command(label="Open log folder", command=self._open_logs)
        help_menu.add_command(label="About / credits", command=self._about)
        bar.add_cascade(label="Help", menu=help_menu)
        self.root.configure(menu=bar)

    def open_wizard(self) -> None:
        from wizard import SetupWizard
        if self.wizard is not None and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        self.wizard = SetupWizard(self)

    def after_wizard(self, start_listening: bool, reminded: bool) -> None:
        self.wizard = None
        self._listening_reminded = self._listening_reminded or reminded
        self.source_var.set(self.settings.listen_source)
        self.vol_var.set(self.settings.response_volume)
        self.voice_var.set(self.current_voice_label())
        self.mode_var.set(self.settings.output_mode)
        from model_manager import SPEECH_MODELS
        self.model_var.set(SPEECH_MODELS[self.settings.speech_model][1])
        from whisper_engine import TRANSCRIBER_LABELS
        self.transcriber_var.set(TRANSCRIBER_LABELS[self.settings.transcriber])
        self._refresh_devices()
        if not self.core.engine.running and (self.out_var.get() or self.settings.output_mode == "bot"):
            self._apply_devices(quiet=True)
        self.core.apply_bot()
        self._log_line("Setup finished.", "info")
        if start_listening and self.core.engine.running and not self.core.listening:
            self._toggle_listening()

    def _cable_present(self) -> bool:
        import vbcable
        mics, _caps, outs = self._devices
        cin, cout = vbcable.find_cable([d.name for d in outs], [d.name for d in mics])
        return bool(cin and cout)

    def _open_vbcable_page(self) -> None:
        import webbrowser
        import vbcable
        webbrowser.open(vbcable.OFFICIAL_PAGE)

    @staticmethod
    def _open_sound_settings() -> None:
        import os
        try:
            os.startfile("ms-settings:sound")
        except (OSError, AttributeError):
            pass

    @staticmethod
    def _open_logs() -> None:
        import os
        try:
            os.startfile(str(log_dir()))
        except (OSError, AttributeError):
            pass

    def _about(self) -> None:
        import vbcable
        credits = sorted({f"{v['label'].split(' - ')[0]}: {v.get('credit', '')}" for v in bundled_voices()})
        voice_text = ("Voices rendered with Piper TTS (piper1-gpl) using voice models from "
                      "rhasspy/piper-voices:\n  " + "\n  ".join(credits) + "\n\n") if credits else ""
        messagebox.showinfo(
            "About I Suppose Chapinator",
            f"I Suppose Chapinator {APP_VERSION}\n\n"
            "Offline speech recognition: Vosk (Alpha Cephei), Apache 2.0.\n"
            "Accurate transcription: OpenAI Whisper models (MIT) via faster-whisper and CTranslate2 "
            "(MIT), converted by Systran. Runs on this PC.\n"
            "Audio: PortAudio / PyAudioWPatch, libsoxr, libsndfile.\n\n"
            + voice_text
            + vbcable.ATTRIBUTION + "\n\n"
            "No recordings or transcripts are saved. Logs contain no speech.")

    def _rescan_devices(self) -> None:
        was_listening = self.core.listening
        try:
            self.core.refresh_backend()
        except Exception as exc:
            messagebox.showerror("Audio devices", str(exc))
            return
        self._refresh_devices()
        if self.out_var.get():
            self._apply_devices(quiet=True)
        if was_listening and not self.core.listening:
            self._toggle_listening()

    # =================================================================== UI
    def _build_ui(self) -> None:
        T.apply(self.root)

        # ---- player header: logo, scrolling LCD status, VU meters, visualizer
        self._listen_since: float | None = None
        self.header = T.PlayerHeader(self.root, APP_VERSION, on_listen=self._toggle_listening,
                                     on_say=self._test_play)
        self.header.pack(fill="x")
        self.status_var = tk.StringVar(value="Starting...")
        self.auto_status_var = tk.StringVar()

        outer = ttk.Frame(self.root, padding=(4, 0, 4, 2), style="Window.TFrame")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)
        T.pane(outer)
        row = 1

        # ---- tabs keep the window short enough for laptop screens (glass tab bar drives them)
        nb = ttk.Notebook(outer)
        nb.grid(row=0, column=0, sticky="nsew")
        tab_live = ttk.Frame(nb, padding=(18, 12, 18, 14), style="Window.TFrame")
        tab_audio = ttk.Frame(nb, padding=(18, 12, 18, 14), style="Window.TFrame")
        tab_tune = ttk.Frame(nb, padding=(18, 12, 18, 14), style="Window.TFrame")
        tab_discord = ttk.Frame(nb, padding=(18, 12, 18, 14), style="Window.TFrame")
        tab_phrases = ttk.Frame(nb, padding=(18, 12, 18, 14), style="Window.TFrame")
        labels = ["\u266a Live", "Phrases", "Discord", "Audio devices", "Reactions & hearing"]
        self.tab_index = {"live": 0, "phrases": 1, "discord": 2, "audio": 3, "tune": 4}
        for tab, label in zip((tab_live, tab_phrases, tab_discord, tab_audio, tab_tune), labels):
            tab.columnconfigure(0, weight=1)
            T.pane(tab)
            nb.add(tab, text=label)
        self.notebook = nb
        self.tabbar = T.GlassTabs(self.root, nb, labels,
                                  "Heads-up: tell everyone in the call that this app is listening. "
                                  "Speech stays on this PC; nothing is recorded or saved.")
        self.tabbar.pack(fill="x")
        outer.pack(fill="both", expand=True)
        tab_rows = {tab_live: 0, tab_audio: 0, tab_tune: 0, tab_discord: 0, tab_phrases: 0}

        def place(frame, tab, grow=False):
            r = tab_rows[tab]
            frame.grid(row=r, column=0, sticky="nsew" if grow else "ew", pady=(0 if r == 0 else 24, 0))
            if grow:
                tab.rowconfigure(r, weight=1)
            tab_rows[tab] = r + 1
            T.card(frame)

        # ---- devices
        dev = ttk.LabelFrame(tab_audio, text="Audio devices", padding=8)
        place(dev, tab_audio)
        dev.columnconfigure(1, weight=1)
        self.mic_var = tk.StringVar()
        self.cap_var = tk.StringVar()
        self.out_var = tk.StringVar()
        ttk.Label(dev, text="Your microphone").grid(row=0, column=0, sticky="w")
        self.mic_combo = ttk.Combobox(dev, textvariable=self.mic_var, state="readonly")
        self.mic_combo.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(dev, text="Discord audio capture").grid(row=1, column=0, sticky="w")
        self.cap_combo = ttk.Combobox(dev, textvariable=self.cap_var, state="readonly")
        self.cap_combo.grid(row=1, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(dev, text="Send to Discord (virtual cable)").grid(row=2, column=0, sticky="w")
        self.out_combo = ttk.Combobox(dev, textvariable=self.out_var, state="readonly")
        self.out_combo.grid(row=2, column=1, sticky="ew", padx=6, pady=2)
        btns = ttk.Frame(dev)
        btns.grid(row=0, column=2, rowspan=3, sticky="ns")
        ttk.Button(btns, text="Rescan", command=self._rescan_devices).pack(fill="x", pady=2)
        ttk.Button(btns, text="Apply", command=self._apply_devices).pack(fill="x", pady=2)
        self.pass_var = tk.BooleanVar(value=self.settings.mic_passthrough)
        ttk.Checkbutton(dev, text="Pass my microphone through to Discord", variable=self.pass_var,
                        command=self._on_setting_change).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        gain_row = ttk.Frame(dev)
        gain_row.grid(row=4, column=0, columnspan=3, sticky="ew")
        ttk.Label(gain_row, text="Mic gain").pack(side="left")
        self.gain_var = tk.DoubleVar(value=self.settings.mic_gain)
        ttk.Scale(gain_row, from_=0.0, to=3.0, variable=self.gain_var,
                  command=lambda _v: self._on_setting_change()).pack(side="left", fill="x", expand=True, padx=6)
        self.gain_label = ttk.Label(gain_row, width=6)
        self.gain_label.pack(side="left")
        mon_row = ttk.Frame(dev)
        mon_row.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        mon_row.columnconfigure(1, weight=1)
        self.mon_var = tk.BooleanVar(value=self.settings.monitor_response)
        ttk.Checkbutton(mon_row, text="Hear the phrase on my headset", variable=self.mon_var,
                        command=self._on_setting_change).grid(row=0, column=0, sticky="w")
        self.mon_dev_var = tk.StringVar()
        self.mon_combo = ttk.Combobox(mon_row, textvariable=self.mon_dev_var, state="readonly")
        self.mon_combo.grid(row=0, column=1, sticky="ew", padx=6)
        self.mon_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_devices(quiet=False))
        ttk.Label(mon_row, text="Headset volume").grid(row=1, column=0, sticky="w")
        self.mon_vol_var = tk.DoubleVar(value=self.settings.monitor_volume)
        ttk.Scale(mon_row, from_=0.0, to=1.5, variable=self.mon_vol_var,
                  command=lambda _v: self._on_setting_change()).grid(row=1, column=1, sticky="ew", padx=6)
        row += 1

        # ---- listening
        lis = ttk.LabelFrame(tab_live, text="Listening", padding=8)
        place(lis, tab_live)
        self.source_var = tk.StringVar(value=self.settings.listen_source)
        ttk.Label(lis, text="Listen to:").grid(row=0, column=0, sticky="w")
        for col, (val, txt) in enumerate((("mic", "My microphone"), ("discord", "Discord audio"),
                                          ("both", "Both")), start=1):
            ttk.Radiobutton(lis, text=txt, value=val, variable=self.source_var,
                            command=self._on_setting_change).grid(row=0, column=col, sticky="w", padx=6)
        self.listen_btn = ttk.Button(lis, text=self.LISTEN_TEXT[False], style="Play.TButton", width=18,
                                     command=self._toggle_listening)
        self.listen_btn.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(lis, text="\u266a Say it now", command=self._test_play).grid(
            row=1, column=2, sticky="w", padx=6, pady=(8, 0))
        self.auto_var = tk.BooleanVar(value=self.settings.auto_respond)
        self.auto_check = ttk.Checkbutton(lis, text="Automatic responses", variable=self.auto_var,
                                          command=self._on_setting_change)
        self.auto_check.grid(row=1, column=3, sticky="w", padx=6, pady=(8, 0))
        row += 1

        # ---- triggers
        trg = ttk.LabelFrame(tab_tune, text="Triggers", padding=8)
        place(trg, tab_tune)
        trg.columnconfigure(2, weight=1)
        ttk.Label(trg, text="Sensitivity").grid(row=0, column=0, sticky="w")
        ttk.Label(trg, text="Selective").grid(row=0, column=1, sticky="e")
        self.sens_var = tk.IntVar(value=self.settings.sensitivity)
        ttk.Scale(trg, from_=0, to=100, variable=self.sens_var,
                  command=lambda _v: self._on_setting_change()).grid(row=0, column=2, sticky="ew", padx=6)
        ttk.Label(trg, text="Chaotic").grid(row=0, column=3, sticky="w")
        self.sens_label = ttk.Label(trg, width=26)
        self.sens_label.grid(row=0, column=4, sticky="w", padx=(6, 0))

        nums = ttk.Frame(trg)
        nums.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Label(nums, text="Cooldown (s)").pack(side="left")
        self.cool_var = tk.StringVar(value=f"{self.settings.cooldown_s:g}")
        ttk.Spinbox(nums, from_=0, to=120, increment=0.5, width=6, textvariable=self.cool_var,
                   command=self._on_setting_change).pack(side="left", padx=(4, 16))
        ttk.Label(nums, text="Reaction delay (ms)").pack(side="left")
        self.delay_var = tk.StringVar(value=str(self.settings.reaction_delay_ms))
        ttk.Spinbox(nums, from_=0, to=2000, increment=50, width=6, textvariable=self.delay_var,
                   command=self._on_setting_change).pack(side="left", padx=(4, 16))
        ttk.Label(nums, text="Feedback guard (ms)").pack(side="left")
        self.guard_var = tk.StringVar(value=str(self.settings.feedback_guard_ms))
        ttk.Spinbox(nums, from_=0, to=5000, increment=100, width=6, textvariable=self.guard_var,
                   command=self._on_setting_change).pack(side="left", padx=(4, 0))
        for var in (self.cool_var, self.delay_var, self.guard_var):
            var.trace_add("write", lambda *_: self._on_setting_change())

        clf = ttk.Frame(trg)
        clf.grid(row=2, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Label(clf, text="Classifier:").pack(side="left")
        self.clf_var = tk.StringVar(value=self.settings.classifier)
        ttk.Radiobutton(clf, text="Built-in (instant)", value="builtin", variable=self.clf_var,
                        command=self._on_classifier_change).pack(side="left", padx=6)
        ttk.Radiobutton(clf, text="Local LLM via Ollama", value="ollama", variable=self.clf_var,
                        command=self._on_classifier_change).pack(side="left", padx=6)
        ttk.Label(clf, text="model").pack(side="left", padx=(8, 2))
        self.ollama_model_var = tk.StringVar(value=self.settings.ollama_model)
        ttk.Entry(clf, textvariable=self.ollama_model_var, width=16).pack(side="left")
        ttk.Button(clf, text="Check", command=self._on_classifier_change).pack(side="left", padx=4)
        row += 1

        # ---- hearing
        from model_manager import SPEECH_MODELS
        from whisper_engine import TRANSCRIBER_LABELS
        hear = ttk.LabelFrame(tab_tune, text="Hearing (speech recognition)", padding=8)
        place(hear, tab_tune)
        hear.columnconfigure(1, weight=1)
        ttk.Label(hear, text="Accurate transcription").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self._transcriber_labels = {label: key for key, label in TRANSCRIBER_LABELS.items()}
        self.transcriber_var = tk.StringVar(value=TRANSCRIBER_LABELS[self.settings.transcriber])
        tr_combo = ttk.Combobox(hear, textvariable=self.transcriber_var, values=list(self._transcriber_labels),
                                state="readonly", width=58)
        tr_combo.grid(row=3, column=1, sticky="w", padx=6, pady=(6, 0))
        tr_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_model_change())
        ttk.Label(hear, text="Names and words to expect").grid(row=4, column=0, sticky="w", pady=(4, 0))
        self.hints_var = tk.StringVar(value=self.settings.word_hints)
        hints = ttk.Entry(hear, textvariable=self.hints_var)
        hints.grid(row=4, column=1, sticky="ew", padx=6, pady=(4, 0))
        hints.bind("<FocusOut>", lambda _e: self._on_hints_change())
        hints.bind("<Return>", lambda _e: self._on_hints_change())
        ttk.Label(hear, text="e.g. friends' names, games, servers: Jax, Minecraft, Valorant",
                  foreground=T.DIM).grid(row=5, column=1, sticky="w", padx=6)
        ttk.Label(hear, text="Live listener").grid(row=0, column=0, sticky="w")
        self._model_labels = {label: key for key, (_n, label) in SPEECH_MODELS.items()}
        self.model_var = tk.StringVar(value=SPEECH_MODELS[self.settings.speech_model][1])
        model_combo = ttk.Combobox(hear, textvariable=self.model_var, values=list(self._model_labels),
                                   state="readonly", width=40)
        model_combo.grid(row=0, column=1, sticky="w", padx=6)
        model_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_model_change())
        self.enhance_var = tk.BooleanVar(value=self.settings.asr_enhance)
        ttk.Checkbutton(hear, text="Clean up audio and boost quiet voices", variable=self.enhance_var,
                        command=self._on_setting_change).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        conf_row = ttk.Frame(hear)
        conf_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        conf_row.columnconfigure(1, weight=1)
        ttk.Label(conf_row, text="Ignore unclear speech below").grid(row=0, column=0, sticky="w")
        self.conf_var = tk.DoubleVar(value=self.settings.min_confidence)
        ttk.Scale(conf_row, from_=0.0, to=0.9, variable=self.conf_var,
                  command=lambda _v: self._on_setting_change()).grid(row=0, column=1, sticky="ew", padx=6)
        self.conf_label = ttk.Label(conf_row, width=16)
        self.conf_label.grid(row=0, column=2, sticky="w")
        self.busy_var = tk.BooleanVar(value=self.settings.busy_call_mode)
        ttk.Checkbutton(hear, text="Busy-call mode: when people talk over each other, hear it in chunks and "
                                   "find questions anywhere in the pile-up", variable=self.busy_var,
                        command=self._on_setting_change).grid(row=6, column=0, columnspan=2, sticky="w",
                                                              pady=(6, 0))
        self.gpu_var = tk.BooleanVar(value=self.settings.use_gpu)
        self.gpu_check = ttk.Checkbutton(hear, text="Use my NVIDIA graphics card for Whisper", variable=self.gpu_var,
                                         command=self._on_gpu_change, state="disabled")
        self.gpu_check.grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.gpu_label = ttk.Label(hear, text="Checking for an NVIDIA graphics card...", foreground=T.DIM,
                                   wraplength=700, justify="left")
        self.gpu_label.grid(row=8, column=0, columnspan=2, sticky="w", padx=(42, 0))
        threading.Thread(target=self._probe_gpu, name="gpu-probe", daemon=True).start()
        row += 1

        # ---- sound
        self._build_phrases_tab(tab_phrases, place)

        snd = ttk.LabelFrame(tab_live, text="Response sound", padding=8)
        place(snd, tab_live)
        snd.columnconfigure(1, weight=1)
        ttk.Label(snd, text="Voice").grid(row=0, column=0, sticky="w")
        self.voice_var = tk.StringVar(value=self.current_voice_label())
        voice_combo = ttk.Combobox(snd, textvariable=self.voice_var, values=self.voice_labels(),
                                   state="readonly")
        voice_combo.grid(row=0, column=1, columnspan=3, sticky="ew", padx=6)
        voice_combo.bind("<<ComboboxSelected>>", lambda _e: self.select_voice(self.voice_var.get()))
        self.sound_label_var = tk.StringVar(value="loading...")
        ttk.Label(snd, textvariable=self.sound_label_var, foreground=T.DIM).grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Label(snd, text="Volume").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.vol_var = tk.DoubleVar(value=self.settings.response_volume)
        ttk.Scale(snd, from_=0.0, to=1.5, variable=self.vol_var,
                  command=lambda _v: self._on_setting_change()).grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        self.vol_label = ttk.Label(snd, width=6)
        self.vol_label.grid(row=1, column=2, sticky="w", pady=(6, 0))
        ttk.Button(snd, text="Preview on my speakers", command=self._preview).grid(
            row=1, column=3, sticky="e", pady=(6, 0))
        row += 1

        # ---- hotkeys
        hk = ttk.LabelFrame(tab_tune, text="Global shortcuts", padding=8)
        place(hk, tab_tune)
        ttk.Label(hk, text="Toggle auto-responses").grid(row=0, column=0, sticky="w")
        self.hk_toggle_var = tk.StringVar(value=self.settings.hotkey_toggle)
        ttk.Entry(hk, textvariable=self.hk_toggle_var, width=20).grid(row=0, column=1, padx=6)
        ttk.Label(hk, text="Play phrase now").grid(row=0, column=2, sticky="w")
        self.hk_play_var = tk.StringVar(value=self.settings.hotkey_play)
        ttk.Entry(hk, textvariable=self.hk_play_var, width=20).grid(row=0, column=3, padx=6)
        ttk.Button(hk, text="Apply", command=lambda: self._apply_hotkeys(show_errors=True)).grid(row=0, column=4)
        row += 1

        # ---- Discord: how the phrase gets in
        mode = ttk.LabelFrame(tab_discord, text="How the phrase gets into Discord", padding=8)
        place(mode, tab_discord)
        self.mode_var = tk.StringVar(value=self.settings.output_mode)
        ttk.Radiobutton(mode, text="Chap bot - a bot joins your voice channel and says it (no driver, "
                                   "no Discord settings to change)", value="bot", variable=self.mode_var,
                        command=self._on_mode_change).pack(anchor="w")
        ttk.Radiobutton(mode, text="My microphone - sounds like you (needs VB-CABLE; Discord input = "
                                   "CABLE Output)", value="mic", variable=self.mode_var,
                        command=self._on_mode_change).pack(anchor="w", pady=(4, 0))

        bot = ttk.LabelFrame(tab_discord, text="Chap bot", padding=8)
        place(bot, tab_discord)
        bot.columnconfigure(1, weight=1)
        self.bot_status_var = tk.StringVar(value=self.core.bot.text)
        self.bot_status = tk.Label(bot, textvariable=self.bot_status_var, anchor="w", justify="left",
                                   wraplength=740, font=(T.SEMI, 9), bg=T.LCD_BG, fg=T.DIM, padx=10, pady=6)
        self.bot_status.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        ttk.Label(bot, text="1.", font=(T.UI, 9, "bold")).grid(row=1, column=0, sticky="nw")
        step1 = ttk.Frame(bot)
        step1.grid(row=1, column=1, columnspan=2, sticky="ew")
        ttk.Button(step1, text="Open Discord Developer Portal", command=self._open_portal).pack(anchor="w")
        ttk.Label(step1, wraplength=700, justify="left", foreground=T.DIM,
                  text="Click 'New Application', name it (e.g. Chapinator), open 'Bot', click 'Reset Token' "
                       "and copy the token. Tip: under 'Installation' set Install Link to None, then turn off "
                       "'Public Bot' on the Bot page so only you can add it.").pack(anchor="w", pady=(2, 6))
        ttk.Label(bot, text="2.", font=(T.UI, 9, "bold")).grid(row=2, column=0, sticky="w")
        self.token_var = tk.StringVar()
        token_entry = ttk.Entry(bot, textvariable=self.token_var, show="\u2022")
        token_entry.grid(row=2, column=1, sticky="ew", padx=(0, 6))
        token_entry.bind("<Return>", lambda _e: self._save_bot_token())
        self.save_token_btn = ttk.Button(bot, text="Save token", command=self._save_bot_token)
        self.save_token_btn.grid(row=2, column=2, sticky="w")
        self.token_hint = ttk.Label(bot, foreground=T.DIM,
                                    text=("A token is saved (encrypted for your Windows account). Paste a new "
                                          "one to replace it." if self.settings.bot_token_protected
                                          else "Paste the bot token here. It is stored encrypted for your "
                                               "Windows account."))
        self.token_hint.grid(row=3, column=1, columnspan=2, sticky="w", pady=(2, 6))
        ttk.Label(bot, text="3.", font=(T.UI, 9, "bold")).grid(row=4, column=0, sticky="w")
        self.invite_btn = ttk.Button(bot, text="Invite the bot to my server", command=self._invite_bot,
                                     state="normal" if self.settings.bot_app_id else "disabled")
        self.invite_btn.grid(row=4, column=1, sticky="w")
        ttk.Label(bot, text="4.", font=(T.UI, 9, "bold")).grid(row=5, column=0, sticky="w", pady=(6, 0))
        ttk.Label(bot, text="Join a voice channel in that server. The bot follows you in and out automatically.",
                  wraplength=700).grid(row=5, column=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(bot, foreground=T.DIM, wraplength=740, justify="left",
                  text="Bots can join server voice channels, not DMs or group calls. The bot joins deafened, "
                       "so it can't hear the call; Chapinator still listens on this PC. It's a separate bot, "
                       "not your account: your own password and account token are never needed.").grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))

        # ---- transcript
        tr = ttk.LabelFrame(tab_live, text="Live transcript (memory only, cleared on exit)", padding=8)
        place(tr, tab_live, grow=True)
        tr.columnconfigure(0, weight=1)
        tr.rowconfigure(1, weight=1)
        self.partial_var = tk.StringVar(value="")
        ttk.Label(tr, textvariable=self.partial_var, foreground=T.DIM).grid(row=0, column=0, sticky="w")
        ttk.Button(tr, text="Clear", command=self._clear_transcript).grid(row=0, column=1, sticky="e")
        self.text = tk.Text(tr, height=12, wrap="word", state="disabled")
        T.style_playlist(self.text)
        self.text.grid(row=1, column=0, columnspan=2, sticky="nsew")
        scroll = ttk.Scrollbar(tr, orient="vertical", command=self.text.yview)
        scroll.grid(row=1, column=2, sticky="ns")
        self.text.configure(yscrollcommand=scroll.set)
        self._update_labels()
        T.dark_titlebar(self.root)

    LISTEN_TEXT = {False: "\u25ba  Start listening", True: "\u25a0  Stop listening"}

    def _listen_look(self, listening: bool) -> None:
        self.listen_btn.configure(text=self.LISTEN_TEXT[listening],
                                  style="Stop.TButton" if listening else "Play.TButton")

    # ============================================================ settings
    @staticmethod
    def _num(var: tk.StringVar, default: float) -> float:
        try:
            return float(var.get())
        except (ValueError, tk.TclError):
            return default

    def _on_setting_change(self) -> None:
        s = self.settings
        s.mic_passthrough = bool(self.pass_var.get())
        s.mic_gain = round(float(self.gain_var.get()), 2)
        s.listen_source = self.source_var.get()
        s.auto_respond = bool(self.auto_var.get())
        s.sensitivity = int(round(float(self.sens_var.get())))
        s.cooldown_s = self._num(self.cool_var, s.cooldown_s)
        s.reaction_delay_ms = int(self._num(self.delay_var, s.reaction_delay_ms))
        s.feedback_guard_ms = int(self._num(self.guard_var, s.feedback_guard_ms))
        s.response_volume = round(float(self.vol_var.get()), 2)
        s.asr_enhance = bool(self.enhance_var.get())
        s.busy_call_mode = bool(self.busy_var.get())
        s.min_confidence = round(float(self.conf_var.get()), 2)
        s.monitor_response = bool(self.mon_var.get())
        s.monitor_volume = round(float(self.mon_vol_var.get()), 2)
        s.ollama_model = self.ollama_model_var.get().strip() or s.ollama_model
        try:
            self.core.apply_settings()
        except Exception as exc:
            self._log_line(f"Could not apply settings: {exc}", "error")
        self._update_labels()

    def _update_labels(self) -> None:
        from classifier import chaos_probability, threshold_for
        s = self.settings
        self.gain_label.configure(text=f"{s.mic_gain:.2f}x")
        self.vol_label.configure(text=f"{int(s.response_volume * 100)}%")
        self.conf_label.configure(text=f"{s.min_confidence:.2f}" + ("  (off)" if s.min_confidence <= 0 else ""))
        chaos = chaos_probability(s.sensitivity)
        extra = f", chaos {int(chaos * 100)}%" if chaos else ""
        self.sens_label.configure(text=f"{s.sensitivity} (threshold {threshold_for(s.sensitivity):.2f}{extra})")

    def _on_classifier_change(self) -> None:
        self.settings.classifier = self.clf_var.get()
        self._on_setting_change()
        if self.settings.classifier != "ollama":
            self._log_line("Classifier: built-in rules (local, instant).", "info")
            return
        clf = self.core.classifier

        def probe():
            ok, msg = clf.probe()
            self.events.put(("info" if ok else "error", {"text": msg}))
            if ok:
                clf.warm_up()
                self.events.put(("info", {"text": "Ollama model warmed up."}))

        threading.Thread(target=probe, name="ollama-probe", daemon=True).start()

    # ============================================================= devices
    def _refresh_devices(self, initial: bool = False) -> None:
        try:
            mics, caps, outs = self.core.enumerate_devices()
        except Exception as exc:
            messagebox.showerror("Audio devices", str(exc))
            return
        self._devices = (mics, caps, outs)
        self.mic_combo["values"] = [NONE_MIC] + [d.name for d in mics]
        self.cap_combo["values"] = [NONE_CAPTURE] + [d.name for d in caps]
        self.out_combo["values"] = [d.name for d in outs]
        headsets = [d.name for d in outs if "cable" not in d.name.lower() and "vb-audio" not in d.name.lower()]
        self.mon_combo["values"] = [AUTO_HEADSET] + headsets
        s = self.settings
        if initial and not s.output_device:
            guess = self.core.suggest_defaults(mics, caps, outs)
            s.mic_device = s.mic_device or guess["mic"]
            s.discord_capture_device = s.discord_capture_device or guess["capture"]
            s.output_device = guess["output"]
        self.mic_var.set(s.mic_device if s.mic_device in [d.name for d in mics] else NONE_MIC)
        self.cap_var.set(s.discord_capture_device if s.discord_capture_device in [d.name for d in caps]
                         else NONE_CAPTURE)
        self.out_var.set(s.output_device if s.output_device in [d.name for d in outs] else "")
        self.mon_dev_var.set(s.monitor_device if s.monitor_device in headsets else AUTO_HEADSET)
        if initial:
            if self.out_var.get() or self.settings.output_mode == "bot":
                self._apply_devices(quiet=True)
                self.core.apply_bot()
            else:
                self._log_line("No virtual cable found. Install VB-CABLE (see setup guide), reboot, "
                               "then click Refresh.", "error")

    def _apply_devices(self, quiet: bool = False) -> None:
        s = self.settings
        s.mic_device = "" if self.mic_var.get() in ("", NONE_MIC) else self.mic_var.get()
        s.discord_capture_device = "" if self.cap_var.get() in ("", NONE_CAPTURE) else self.cap_var.get()
        s.output_device = self.out_var.get()
        s.monitor_device = "" if self.mon_dev_var.get() in ("", AUTO_HEADSET) else self.mon_dev_var.get()
        was_listening = self.core.listening
        try:
            self.core.start_routing()
        except Exception as exc:
            self._log_line(f"Audio routing failed: {exc}", "error")
            self.notebook.select(self.tab_index["discord"] if self.settings.output_mode == "bot"
                                 else self.tab_index["audio"])
            if not quiet:
                messagebox.showerror("Audio routing", str(exc))
            return
        save_settings(s, self.config_path)
        mon = self.core.engine.devices.get("monitor")
        if s.output_mode == "bot":
            self._log_line("Listening devices ready; the phrase goes into Discord through the Chap bot.", "info")
        else:
            self._log_line(f"Audio routing on -> {s.output_device}"
                           + (f"; you hear the phrase on {mon.name}" if mon else "; headset monitor off"), "info")
        if was_listening and not self.core.listening:
            self._toggle_listening()

    # =========================================================== listening
    def _toggle_listening(self) -> None:
        if self._busy:
            return
        if self.core.listening:
            self.core.stop_listening()
            self._listen_look(False)
            self._partials = {"mic": "", "discord": ""}
            self.partial_var.set("")
            return
        if not self._listening_reminded:
            if not messagebox.askokcancel(
                    "Let people know",
                    "I Suppose Chapinator will listen to the voice call and react automatically.\n\n"
                    "Please tell everyone in the call that an app is listening. Audio is processed on "
                    "this PC; nothing is recorded or saved.\n\nStart listening?"):
                return
            self._listening_reminded = True
        self._busy = True
        self.listen_btn.configure(text="Loading speech model...", state="disabled")

        def progress(done: int, total: int) -> None:
            self.events.put(("model_progress", {"done": done, "total": total}))

        def work():
            try:
                self.core.start_listening(progress)
                self.events.put(("listening", {"ok": True}))
            except Exception as exc:
                log.exception("Start listening failed")
                self.events.put(("listening", {"ok": False, "error": str(exc)}))

        threading.Thread(target=work, name="start-listening", daemon=True).start()

    # =============================================================== sound
    def _load_sound_initial(self) -> None:
        s = self.settings
        voice = next((v for v in bundled_voices() if v["id"] == s.voice_id), None)
        if s.response_file:
            self._load_file_async(s.response_file, fallback_to_tts=True)
        elif s.voice_id == "windows":
            self._tts_async()
        elif voice is not None:
            self._load_file_async(voice["path"], fallback_to_tts=True, remember=False)
        else:
            self._use_default_phrase(save=False)

    # ---- voice picker -------------------------------------------------------
    def voice_labels(self) -> list[str]:
        return [v["label"] for v in bundled_voices()] + [VOICE_WINDOWS, VOICE_FILE]

    def current_voice_label(self) -> str:
        s = self.settings
        voices = bundled_voices()
        if s.response_file:
            return VOICE_FILE
        if s.voice_id == "windows" or not voices:
            return VOICE_WINDOWS
        chosen = next((v for v in voices if v["id"] == s.voice_id), None)
        chosen = chosen or next((v for v in voices if v["default"]), voices[0])
        return chosen["label"]

    def select_voice(self, label: str, parent=None) -> None:
        s = self.settings
        if label == VOICE_FILE:
            self._choose_file(parent=parent)
            self.voice_var.set(self.current_voice_label())
            return
        s.response_file = ""
        if label == VOICE_WINDOWS:
            s.voice_id = "windows"
            self._tts_async()
        else:
            voice = next((v for v in bundled_voices() if v["label"] == label), None)
            if voice is None:
                return
            s.voice_id = voice["id"]
            self._load_file_async(voice["path"], fallback_to_tts=True, remember=False)
        self.voice_var.set(label)
        save_settings(s, self.config_path)

    # ---- Discord tab ---------------------------------------------------------
    BOT_COLORS = {"in_call": T.GOOD, "online": T.WARN, "connecting": T.INFO,
                  "error": T.BAD, "off": T.DIM}

    def _show_bot_status(self, state: str, text: str) -> None:
        if self.settings.output_mode != "bot" and state == "off":
            text = "Chap bot is off (you're using microphone mode)."
        self.bot_status_var.set(text)
        self.bot_status.configure(fg=self.BOT_COLORS.get(state, T.DIM))
        if state in ("in_call", "error"):
            self._log_line(text, "info" if state == "in_call" else "error")

    def _on_mode_change(self) -> None:
        mode = self.mode_var.get()
        if mode == self.settings.output_mode:
            return
        self.settings.output_mode = mode
        save_settings(self.settings, self.config_path)
        self._log_line("Phrase now goes into Discord through the "
                       + ("Chap bot." if mode == "bot" else "virtual cable (your microphone)."), "info")
        if mode == "bot" and not self.settings.bot_token_protected:
            self._log_line("Set up the Chap bot on the Discord tab (steps 1-4).", "info")
        self._apply_devices(quiet=True)
        self.core.apply_bot()
        self._show_bot_status(self.core.bot.state, self.core.bot.text)

    @staticmethod
    def _open_portal() -> None:
        import webbrowser
        from discord_bot import PORTAL_URL
        webbrowser.open(PORTAL_URL)

    def _invite_bot(self) -> None:
        import webbrowser
        from discord_bot import invite_url
        if self.settings.bot_app_id:
            webbrowser.open(invite_url(self.settings.bot_app_id))

    def _save_bot_token(self) -> None:
        token = self.token_var.get().strip()
        if not token:
            return
        self.save_token_btn.configure(state="disabled")
        self.token_hint.configure(text="Checking the token with Discord...", foreground=T.INFO)

        def work() -> None:
            from discord_bot import check_token
            try:
                ident = check_token(token)
                self.events.put(("bot_token_ok", {"token": token, "app_id": ident.app_id,
                                                  "name": ident.name, "public": ident.public}))
            except ValueError as exc:
                self.events.put(("bot_token_bad", {"text": str(exc)}))

        threading.Thread(target=work, name="bot-token-check", daemon=True).start()

    def _bot_token_result(self, ok: bool, p: dict) -> None:
        self.save_token_btn.configure(state="normal")
        if not ok:
            self.token_hint.configure(text=p["text"], foreground=T.BAD)
            return
        self.core.set_bot_token(p["token"], p["app_id"])
        p["token"] = ""
        self.token_var.set("")
        save_settings(self.settings, self.config_path)
        msg = f"Saved: bot '{p['name']}'. Next, invite it to your server."
        if p["public"]:
            msg += " (It's set to Public Bot: turn that off in the portal so others can't add it.)"
        self.token_hint.configure(text=msg, foreground=T.GOOD)
        self.invite_btn.configure(state="normal")
        if self.settings.output_mode != "bot":
            self.mode_var.set("bot")
            self._on_mode_change()
        else:
            self.core.apply_bot()

    def _on_hints_change(self) -> None:
        hints = " ".join(self.hints_var.get().split())[:300]
        if hints != self.settings.word_hints:
            self.settings.word_hints = hints
            save_settings(self.settings, self.config_path)
            self._log_line("Whisper will listen out for: " + (hints or "(nothing specific)"), "info")

    def _on_model_change(self) -> None:
        key = self._model_labels.get(self.model_var.get(), "accurate")
        transcriber = self._transcriber_labels.get(self.transcriber_var.get(), "whisper-base")
        if key == self.settings.speech_model and transcriber == self.settings.transcriber:
            return
        from whisper_engine import GPU_MODELS
        if transcriber in GPU_MODELS and transcriber != self.settings.transcriber:
            if not self.core.gpu_count:
                ok = messagebox.askyesno(
                    "Whisper large-v3 turbo",
                    "No NVIDIA graphics card was found. This model runs very slowly on a CPU, so reactions "
                    "will often be late or skipped.\n\nUse it anyway?")
            elif self.settings.use_gpu:
                ok = messagebox.askokcancel(
                    "Whisper large-v3 turbo",
                    "The first time you start listening, Chapinator downloads the model (1.6 GB, from Hugging "
                    "Face) and NVIDIA's GPU libraries (about 1.3 GB, NVIDIA's official packages on PyPI). "
                    "This happens once.\n\nContinue?")
            else:
                ok = True
            if not ok:
                from whisper_engine import TRANSCRIBER_LABELS
                self.transcriber_var.set(TRANSCRIBER_LABELS[self.settings.transcriber])
                return
        self.settings.speech_model = key
        self.settings.transcriber = transcriber
        save_settings(self.settings, self.config_path)
        self._restart_listening("Switching speech model...")

    def _restart_listening(self, why: str) -> None:
        if self.core.listening and not self._busy:
            self._log_line(why, "info")
            self.core.stop_listening()
            self._listening_reminded = True
            self._toggle_listening()

    def _probe_gpu(self) -> None:
        import gpu_runtime
        count = self.core.check_gpu()
        name = gpu_runtime.gpu_name() if count else ""
        self.events.put(("gpu", {"count": count, "name": name}))

    def _show_gpu(self, count: int, name: str) -> None:
        import gpu_runtime
        if not count:
            self.gpu_check.configure(state="disabled")
            self.gpu_label.configure(text="No NVIDIA graphics card found, so Whisper runs on the CPU. "
                                          "Whisper small.en is the most accurate choice that keeps up.")
            return
        self.gpu_check.configure(state="normal")
        ready = gpu_runtime.runtime_ready()
        tip = ("GPU libraries are installed." if ready else
               "Pick 'Whisper large-v3 turbo' above for the best accuracy; the first start downloads NVIDIA's "
               "GPU libraries once (about 1.3 GB).")
        self.gpu_label.configure(text=f"{name} found. {tip}")

    def _on_gpu_change(self) -> None:
        self.settings.use_gpu = bool(self.gpu_var.get())
        save_settings(self.settings, self.config_path)
        self._restart_listening("Switching Whisper to the " + ("graphics card..." if self.settings.use_gpu
                                                               else "CPU..."))

    def _choose_file(self, parent=None) -> None:
        path = filedialog.askopenfilename(
            parent=parent or self.root,
            title="Choose your 'I suppose, chap' recording",
            filetypes=[("Audio", "*.wav *.mp3 *.flac *.ogg"), ("All files", "*.*")])
        if path:
            self.settings.voice_id = "file"
            self._load_file_async(path, fallback_to_tts=False)
            self.root.after(800, lambda: self.voice_var.set(self.current_voice_label()))

    def _use_default_phrase(self, save: bool = True) -> None:
        """Built-in clip shipped with the installer; Windows TTS if it is missing."""
        self.settings.response_file = ""
        if save:
            self.settings.voice_id = ""
            save_settings(self.settings, self.config_path)
        builtin = bundled_phrase()
        if builtin:
            self._load_file_async(str(builtin), fallback_to_tts=True, remember=False)
        else:
            self._tts_async()

    def _load_file_async(self, path: str, fallback_to_tts: bool, remember: bool = True) -> None:
        def work():
            try:
                self.core.sound.load_file(path)
                if remember:
                    self.settings.response_file = path
                self._prerender()
                self.events.put(("sound", {"label": self.core.sound.label}))
            except Exception as exc:
                self.events.put(("error", {"text": f"Could not load sound: {exc}"}))
                if fallback_to_tts:
                    self._tts_worker()
        threading.Thread(target=work, name="load-sound", daemon=True).start()

    def _tts_async(self) -> None:
        self.sound_label_var.set("rendering TTS...")
        threading.Thread(target=self._tts_worker, name="tts", daemon=True).start()

    def _tts_worker(self) -> None:
        try:
            voice = self.core.sound.synthesize_tts(self.settings.tts_text)
            self._prerender()
            self.events.put(("sound", {"label": self.core.sound.label}))
            if "en-GB" not in voice:
                self.events.put(("info", {"text": "No British Windows voice found; using " + voice +
                                          ". Install 'English (United Kingdom)' speech or use a recording."}))
        except Exception as exc:
            self.events.put(("error", {"text": f"TTS failed: {exc}. Choose a WAV/MP3 instead."}))

    def _prerender(self) -> None:
        if self.core.engine.running:
            self.core.sound.rendered(self.core.engine.out_rate)

    def _test_play(self) -> None:
        ok, why = self.core.manual_play()
        if not ok:
            messagebox.showwarning("Test", f"Could not play: {why}")

    def _preview(self) -> None:
        ok, why = self.core.engine.preview_locally(self.core.sound.rendered)
        self._log_line(f"Preview: {why}", "info" if ok else "error")

    # ============================================================= hotkeys
    def _apply_hotkeys(self, show_errors: bool) -> None:
        toggle = self.hk_toggle_var.get().strip()
        play = self.hk_play_var.get().strip()
        err = self.hotkeys.start(toggle, play)
        if err:
            self._log_line(err, "error")
            if show_errors:
                messagebox.showerror("Shortcuts", err)
            return
        self.settings.hotkey_toggle, self.settings.hotkey_play = toggle, play
        save_settings(self.settings, self.config_path)
        self._log_line(f"Shortcuts active: {toggle} toggles auto-responses, {play} plays the phrase.", "info")

    # ======================================================== event pump
    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        self.root.after(50, self._poll_events)

    def _handle_event(self, kind: str, p: dict) -> None:
        if kind == "transcript":
            self._log_transcript(p)
        elif kind == "partial":
            self._partials[p["source"]] = p["text"]
            live = "  |  ".join(f"{k}: {v}" for k, v in self._partials.items() if v)
            self.partial_var.set(f"Hearing... {live}" if live else "")
        elif kind == "info":
            self._log_line(p["text"], "info")
        elif kind == "error":
            self._log_line(p["text"], "error")
        elif kind == "sound":
            self.sound_label_var.set(p["label"])
            self._log_line(f"Response sound ready: {p['label']}", "info")
            self.core.refresh_phrases()
            self.root.after(1500, self._refresh_phrase_status)
        elif kind == "update":
            self._show_update(p.get("release"), p.get("manual", False), p.get("error", ""))
        elif kind == "update_progress":
            pct = int(p["done"] * 100 / p["total"]) if p["total"] else 0
            self.tabbar.set_update(f"\u2b07  Downloading update {pct}%", None)
        elif kind == "update_ready":
            self._install_update(p["path"])
        elif kind == "update_failed":
            self.tabbar.set_update(f"\u2b06  Update to {p['version']}", self._click_update)
            messagebox.showerror("Update", f"The update could not be downloaded: {p['error']}")
        elif kind == "model_progress":
            pct = int(p["done"] * 100 / p["total"]) if p["total"] else 0
            self.listen_btn.configure(text=f"Downloading speech model {pct}%"
                                      if pct < 100 else "Loading speech models...")
        elif kind == "listening":
            self._busy = False
            self.listen_btn.configure(state="normal")
            if p["ok"]:
                self._listen_look(True)
                key = self.core.whisper.key
                from whisper_engine import TRANSCRIBER_LABELS
                how = (TRANSCRIBER_LABELS[key].split(" - ")[0] + f" on the {self.core.whisper.label} "
                       "transcribes each finished line" if key else "live listener only")
                self._log_line(f"Listening to: {self.settings.listen_source} ({how})", "info")
            else:
                self._listen_look(False)
                messagebox.showerror("Start listening", p["error"])
        elif kind == "gpu":
            self._show_gpu(p["count"], p["name"])
        elif kind == "bot_token_ok":
            self._bot_token_result(True, p)
        elif kind == "bot_token_bad":
            self._bot_token_result(False, p)
        elif kind == "bot":
            self._show_bot_status(p["state"], p["text"])
        elif kind == "hotkey":
            if p["action"] == "toggle":
                self.auto_var.set(not self.auto_var.get())
                self._on_setting_change()
                self._log_line(f"Automatic responses {'ON' if self.settings.auto_respond else 'OFF'} (shortcut)", "info")
            elif p["action"] == "play":
                self.core.manual_play()

    def _tick_status(self) -> None:
        eng = self.core.engine
        now = time.monotonic()
        if not eng.running:
            color, text = "red", "Audio routing off - pick devices and click Apply"
        elif eng.is_playing():
            color, text = "blue", "Playing: \"I suppose, chap.\""
        elif not self.core.listening:
            color, text = "gray", ("Ready (phrase goes via the Chap bot). Not listening."
                                   if self.settings.output_mode == "bot"
                                   else "Routing on (mic -> Discord). Not listening.")
        else:
            left = self.core.cooldown_remaining(now)
            if self.settings.output_mode == "bot" and self.core.bot.state != "in_call":
                color, text = "orange", "Listening - Chap bot is not in your voice channel (see Discord tab)"
            elif left > 0:
                color, text = "orange", f"Listening - cooldown {left:.1f} s"
            elif not self.settings.auto_respond:
                color, text = "yellow", "Listening - automatic responses OFF"
            else:
                color, text = "green", "Listening"
        self.status_var.set(text)
        auto = f"AUTO {'ON' if self.settings.auto_respond else 'OFF'} [{self.settings.hotkey_toggle.upper()}]"
        self.auto_status_var.set(auto)
        route = "VIA CHAP BOT" if self.settings.output_mode == "bot" else "VIA MIC (VB-CABLE)"
        left = self.core.cooldown_remaining(now) if eng.running else 0.0
        word = {"blue": "PLAYING", "gray": "READY", "red": "ROUTING OFF"}.get(color, "LISTENING")
        if self.core.listening:
            route += "  \u2022  " + (f"WHISPER {self.core.whisper.label}" if self.core.whisper.loaded
                                     else "QUICK LISTENER ONLY")
        tags = (f"{word}  \u2022  AUTO {'ON' if self.settings.auto_respond else 'OFF'}  \u2022  {route}"
                + (f"  \u2022  COOLDOWN {left:.1f}s" if left > 0 else ""))
        if self.core.listening and self._listen_since is None:
            self._listen_since = now
        elif not self.core.listening:
            self._listen_since = None
        clock = (now - self._listen_since) if self._listen_since is not None else None
        self.header.set_status(text, color, tags, clock=clock, listening=self.core.listening)
        levels = {}
        for key in ("mic", "discord"):
            rms = eng.levels.get(key, 0.0)
            db = 20 * math.log10(rms + 1e-9)
            levels[key] = max(0.0, min(1.0, (db + 60.0) / 60.0))
            eng.levels[key] = rms * 0.5  # decay when a device goes quiet
        self.header.set_levels(levels["mic"], levels["discord"], eng.running and eng.is_playing())
        self.root.after(250, self._tick_status)

    # ========================================================== transcript
    def _append(self, line: str, tag: str) -> None:
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        excess = int(self.text.index("end-1c").split(".")[0]) - TRANSCRIPT_MAX_LINES
        if excess > 0:
            self.text.delete("1.0", f"{excess + 1}.0")
        self.text.configure(state="disabled")
        self.text.see("end")

    def _log_line(self, text: str, tag: str) -> None:
        self._append(f"[{time.strftime('%H:%M:%S')}] {text}", tag)

    def _log_transcript(self, p: dict) -> None:
        outcome = p["outcome"]
        tag = "played" if outcome.startswith("PLAYED") else ("skip" if p["fired"] else "quiet")
        engine = p.get("engine") or "live listener"
        more = " \u2026" if p.get("cut") else ""
        self._append(f"[{p['clock']}] {p['source']:>7}: \"{p['text']}\"{more}  [{engine}]", tag)
        quick = p.get("quick_text") or ""
        if quick and quick.lower().strip(" .?!,") != p["text"].lower().strip(" .?!,"):
            self._append(f"           (quick listener heard: \"{quick}\")", "quiet")
        conf = p.get("confidence")
        heard = f" | heard with {conf:.0%} confidence" if conf is not None else ""
        self._append(f"           -> {outcome} | {p['why']}{heard}", tag)
        if p["fired"] and p["reasons"]:
            self._append("              " + "; ".join(p["reasons"][:4]), "quiet")

    def _clear_transcript(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    # ============================================================= phrases tab
    def _build_phrases_tab(self, tab, place) -> None:
        import phrases as P
        card = ttk.LabelFrame(tab, text="Phrase pack", padding=10)
        place(card, tab, grow=True)
        card.columnconfigure(0, weight=1, uniform="cat")
        card.columnconfigure(1, weight=1, uniform="cat")
        self.pack_var = tk.BooleanVar(value=self.settings.phrase_pack)
        ttk.Checkbutton(card, text="Use the phrase pack: a fitting line for each kind of moment",
                        variable=self.pack_var, command=self._on_phrase_change).grid(
            row=0, column=0, columnspan=2, sticky="w")
        self.phrase_status = ttk.Label(card, foreground=T.DIM, wraplength=760, justify="left",
                                       text="Lines use the voice chosen on the Live tab.")
        self.phrase_status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))
        self._phrase_frames = {}
        for i, cat in enumerate(P.CATEGORIES):
            f = ttk.Frame(card)
            f.grid(row=2 + i // 2, column=i % 2, sticky="nsew", padx=(0, 16) if i % 2 == 0 else (0, 0),
                   pady=(0, 10))
            f.columnconfigure(0, weight=1)
            self._phrase_frames[cat] = f
        self.line_vars: dict[str, tk.BooleanVar] = {}
        self.rare_var = tk.BooleanVar(value=self.settings.rare_drops)
        self.rare_chance_var = tk.StringVar(value=str(self.settings.rare_chance))
        self._build_phrase_lists()

    def _build_phrase_lists(self) -> None:
        import phrases as P
        style = ttk.Style(self.root)
        style.configure("Small.TButton", padding=(6, 0), font=(T.UI, 8))
        for cat, f in self._phrase_frames.items():
            for child in f.winfo_children():
                child.destroy()
            head = ttk.Frame(f)
            head.grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Label(head, text=P.CATEGORY_LABELS[cat], font=(T.SEMI, 9)).pack(side="left")
            if cat == P.RARE:
                ttk.Checkbutton(head, text="on", variable=self.rare_var,
                                command=self._on_phrase_change).pack(side="left", padx=(10, 0))
                ttk.Spinbox(head, from_=1, to=50, width=3, textvariable=self.rare_chance_var,
                            command=self._on_phrase_change).pack(side="left", padx=(4, 2))
                ttk.Label(head, text="% of reactions", foreground=T.DIM).pack(side="left")
            r = 1
            for line in (ln for ln in P.LINES if ln.category == cat):
                var = self.line_vars.get(line.id) or tk.BooleanVar(value=line.id not in self.settings.disabled_lines)
                self.line_vars[line.id] = var
                text = line.text + ("  (the classic)" if line.id == P.SIGNATURE else "")
                ttk.Checkbutton(f, text=text, variable=var, command=self._on_phrase_change).grid(
                    row=r, column=0, sticky="w")
                ttk.Button(f, text="\u25b6", width=2, style="Small.TButton",
                           command=lambda k=line.id: self._preview_line(k)).grid(row=r, column=1, sticky="e")
                r += 1
            for path in self.settings.custom_lines.get(cat, []):
                name = Path(path).name
                row = ttk.Frame(f)
                row.grid(row=r, column=0, columnspan=2, sticky="ew")
                row.columnconfigure(0, weight=1)
                ttk.Label(row, text=f"\u266b  {name}", foreground=T.INFO).grid(row=0, column=0, sticky="w",
                                                                                padx=(4, 0))
                ttk.Button(row, text="\u25b6", width=2, style="Small.TButton",
                           command=lambda k=P.custom_key(path): self._preview_line(k)).grid(row=0, column=1)
                ttk.Button(row, text="\u2715", width=2, style="Small.TButton",
                           command=lambda c=cat, p=path: self._remove_recording(c, p)).grid(row=0, column=2,
                                                                                            padx=(4, 0))
                r += 1
            ttk.Button(f, text="+ Add my own recording", style="Small.TButton",
                       command=lambda c=cat: self._add_recording(c)).grid(row=r, column=0, sticky="w", pady=(4, 0))

    def _on_phrase_change(self) -> None:
        import phrases as P
        s = self.settings
        s.phrase_pack = bool(self.pack_var.get())
        s.rare_drops = bool(self.rare_var.get())
        try:
            s.rare_chance = int(self.rare_chance_var.get())
        except ValueError:
            pass
        disabled = [lid for lid, var in self.line_vars.items() if not var.get()]
        if all(lid in disabled for lid in (ln.id for ln in P.LINES if ln.category == P.QUESTION)) \
                and not s.custom_lines.get(P.QUESTION):
            self.line_vars[P.SIGNATURE].set(True)               # always keep at least the classic
            disabled.remove(P.SIGNATURE)
        s.disabled_lines = disabled
        save_settings(s, self.config_path)
        self.rare_chance_var.set(str(s.rare_chance))

    def _add_recording(self, cat: str) -> None:
        import phrases as P
        path = filedialog.askopenfilename(parent=self.root, title=f"Add a recording for: {P.CATEGORY_LABELS[cat]}",
                                          filetypes=[("Audio", "*.wav *.mp3 *.flac *.ogg"), ("All files", "*.*")])
        if not path:
            return
        try:
            from response_sound import ResponseSound
            ResponseSound().load_file(path)                       # reject files that can't be decoded
        except Exception as exc:
            messagebox.showerror("Add recording", str(exc))
            return
        lst = self.settings.custom_lines.setdefault(cat, [])
        if path not in lst:
            lst.append(path)
        save_settings(self.settings, self.config_path)
        self.core.refresh_phrases()
        self._build_phrase_lists()

    def _remove_recording(self, cat: str, path: str) -> None:
        lst = self.settings.custom_lines.get(cat, [])
        if path in lst:
            lst.remove(path)
        if not lst:
            self.settings.custom_lines.pop(cat, None)
        save_settings(self.settings, self.config_path)
        self.core.refresh_phrases()
        self._build_phrase_lists()

    def _preview_line(self, key: str) -> None:
        ok, why = self.core.preview_line(key)
        if not ok:
            self._log_line(f"Preview: {why}", "error")

    def _refresh_phrase_status(self) -> None:
        bank = self.core.phrase_bank
        if bank.loading:
            self.root.after(1500, self._refresh_phrase_status)
        s = self.settings
        if s.voice_id == "file":
            msg = ("You're using your own recording, so it plays for yes/no questions. Add recordings below for "
                   "the other moments; until then they use yours too.")
        elif s.voice_id == "windows":
            msg = "Lines are spoken by the Windows voice, generated on this PC" + (
                " (still generating...)" if bank.loading else ".")
        else:
            n = len(bank.ready_keys()) + 1
            msg = f"Lines use the voice chosen on the Live tab ({n} lines ready)."
        self.phrase_status.configure(text=msg)

    # ============================================================= updates
    def _on_update_pref(self) -> None:
        self.settings.check_updates = bool(self.check_updates_var.get())
        save_settings(self.settings, self.config_path)

    def _check_updates(self, manual: bool = False) -> None:
        if not manual and not self.settings.check_updates:
            return

        def work():
            import updater
            try:
                rel = updater.check(APP_VERSION)
                self.events.put(("update", {"release": rel, "manual": manual}))
            except Exception as exc:
                log.info("Update check failed: %s", exc)
                self.events.put(("update", {"release": None, "manual": manual, "error": str(exc)}))

        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _show_update(self, rel, manual: bool, error: str) -> None:
        if rel is None:
            if manual:
                if error:
                    messagebox.showerror("Check for updates", f"Couldn't reach GitHub: {error}")
                else:
                    messagebox.showinfo("Check for updates", f"You have the latest version ({APP_VERSION}).")
            return
        self._release = rel
        if not manual and rel.version == self.settings.skipped_version:
            return
        self.tabbar.set_update(f"\u2b06  Update to {rel.version}", self._click_update)
        self._log_line(f"Version {rel.version} is available. Click 'Update to {rel.version}' above the tabs.", "info")
        if manual:
            self._click_update()

    def _click_update(self) -> None:
        rel = getattr(self, "_release", None)
        if rel is None:
            return
        notes = rel.notes.strip()
        if len(notes) > 700:
            notes = notes[:700].rsplit("\n", 1)[0] + "\n..."
        size = f"{rel.size / 1e6:.0f} MB" if rel.size else "the installer"
        answer = messagebox.askyesnocancel(
            "Update Chapinator",
            f"Version {rel.version} is available (you have {APP_VERSION}).\n\n"
            + (f"What's new:\n{notes}\n\n" if notes else "")
            + f"Yes: update now (downloads {size}, then Chapinator restarts with your settings)\n"
              "No: skip this version\nCancel: remind me later")
        if answer is None:
            return
        if answer is False:
            self.settings.skipped_version = rel.version
            save_settings(self.settings, self.config_path)
            self.tabbar.set_update(None, None)
            return
        self.tabbar.set_update("\u2b07  Downloading update 0%", None)

        def work():
            import updater
            try:
                path = updater.download(rel, lambda d, t: self.events.put(("update_progress", {"done": d, "total": t})))
                self.events.put(("update_ready", {"path": str(path)}))
            except Exception as exc:
                log.exception("Update download failed")
                self.events.put(("update_failed", {"version": rel.version, "error": str(exc)}))

        threading.Thread(target=work, name="update-download", daemon=True).start()

    def _install_update(self, path: str) -> None:
        import updater
        self.tabbar.set_update("\u2b06  Installing update...", None)
        try:
            updater.install(Path(path))
        except Exception as exc:
            messagebox.showerror("Update", f"Couldn't start the installer: {exc}\n\nIt was saved to:\n{path}")
            return
        self._on_close()

    # ============================================================= closing
    def _on_close(self) -> None:
        self._on_setting_change()
        save_settings(self.settings, self.config_path)
        self.hotkeys.stop()
        try:
            self.core.shutdown()
        except Exception as exc:
            log.error("Shutdown error: %s", exc)
        self._clear_transcript()
        self.root.destroy()


def setup_logging(debug: bool) -> None:
    """Console when available; rotating file in the packaged (windowed) app. Never logs speech."""
    from logging.handlers import RotatingFileHandler
    handlers: list[logging.Handler] = []
    if sys.stderr is not None and not is_frozen():
        handlers.append(logging.StreamHandler())
    try:
        handlers.append(RotatingFileHandler(log_dir() / "chapinator.log", maxBytes=512_000,
                                            backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers or [logging.NullHandler()],
    )


def list_devices_cli() -> int:
    from audio_engine import AudioEngine
    engine = AudioEngine(asr_sink=lambda *_: None)
    try:
        mics, caps, outs = engine.enumerate()
        print("Microphones (WASAPI inputs):")
        for d in mics:
            print(f"  [{d.index:>3}] {d.name}  ({d.max_in} ch, {d.rate} Hz)")
        print("\nDiscord capture candidates (loopbacks first, then inputs):")
        for d in caps:
            print(f"  [{d.index:>3}] {d.name}  ({d.max_in} ch, {d.rate} Hz)")
        print("\nOutputs (pick the virtual cable's INPUT side for 'Send to Discord'):")
        for d in outs:
            print(f"  [{d.index:>3}] {d.name}  ({d.max_out} ch, {d.rate} Hz)")
    finally:
        engine.shutdown()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="I Suppose Chapinator - deadpan Discord reactions.")
    parser.add_argument("--debug", action="store_true", help="verbose console logging")
    parser.add_argument("--list-devices", action="store_true", help="print audio devices and exit")
    parser.add_argument("--config", type=Path, default=default_config_path(), help="settings file path")
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help="run component checks and exit")
    parser.add_argument("--wizard", action="store_true", help="open the setup wizard")
    args = parser.parse_args()

    if args.self_test:
        from selftest import run_self_test
        return run_self_test(args.self_test)
    setup_logging(args.debug)
    if sys.platform != "win32":
        log.warning("This app targets Windows (WASAPI). Other platforms are unsupported.")
    if args.list_devices:
        return list_devices_cli()

    settings = load_settings(args.config)
    root = tk.Tk()
    try:
        ChapinatorApp(root, settings, args.config, force_wizard=args.wizard)
    except Exception as exc:
        log.exception("Startup failed")
        messagebox.showerror("I Suppose Chapinator", f"Startup failed:\n{exc}")
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
