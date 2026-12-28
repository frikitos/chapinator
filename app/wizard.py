"""First-run setup wizard: cable check, devices, speech model, phrase test, Discord settings."""
from __future__ import annotations

import logging
import math
import os
import queue
import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

import theme as T
import vbcable
from config import save_settings
from model_manager import SPEECH_MODELS, ensure_model, find_model, model_name_for
from whisper_engine import TRANSCRIBER_LABELS, TRANSCRIBER_OFF, ensure_whisper_model, find_whisper_model

if TYPE_CHECKING:
    from app import ChapinatorApp

log = logging.getLogger("chapinator.wizard")

PAGES = ("Welcome", "Getting into Discord", "Microphone and headphones", "Speech model",
         "Test the phrase", "Discord settings", "All set")


def _mb(done: int, total: int) -> str:
    if total:
        return f"{done / 1e6:.1f} of {total / 1e6:.1f} MB"
    return f"{done / 1e6:.1f} MB"


class SetupWizard(tk.Toplevel):
    def __init__(self, app: "ChapinatorApp") -> None:
        super().__init__(app.root)
        self.app = app
        self.core = app.core
        self.settings = app.settings
        self.title("I Suppose Chapinator - Setup")
        self.geometry("680x640")
        self.minsize(620, 600)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._q: queue.Queue = queue.Queue()
        self._page = 0
        self._busy = False
        self._meter_job: str | None = None
        self._caps: list = []
        self.dev_status: ttk.Label | None = None
        self.cable_in: str | None = None
        self.cable_out: str | None = None
        self.headphones = tk.StringVar()
        self.mic = tk.StringVar()
        self.source = tk.StringVar(value=self.settings.listen_source)
        self.start_now = tk.BooleanVar(value=True)
        self.told_people = tk.BooleanVar(value=False)

        T.apply(self)
        self.configure(bg=T.BG)
        T.pane(self, flat=T.BG)
        self.header = ttk.Label(self, style="WizHeader.TLabel", padding=(16, 12, 16, 2))
        self.header.pack(fill="x")
        self.step = ttk.Label(self, style="WizStep.TLabel", padding=(17, 0, 16, 8))
        self.step.pack(fill="x")
        self.body = ttk.Frame(self, padding=(12, 10, 12, 10))
        self.body.pack(fill="both", expand=True, padx=18, pady=(4, 10))
        T.card(self.body)
        foot = ttk.Frame(self, padding=(6, 4, 6, 4))
        foot.pack(fill="x", padx=18, pady=(4, 14))
        T.card(foot)
        self.back_btn = ttk.Button(foot, text="< Back", command=self._back)
        self.back_btn.pack(side="left")
        self.next_btn = ttk.Button(foot, text="Next >", command=self._next)
        self.next_btn.pack(side="right")
        self.after(100, self._poll)
        self._show(0)
        T.dark_titlebar(self)
        self.grab_set()
        self.focus_force()

    # ------------------------------------------------------------- framework
    def _poll(self) -> None:
        try:
            while True:
                fn = self._q.get_nowait()
                fn()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll)

    def _ui(self, fn) -> None:
        """Run fn on the Tk thread (safe to call from workers)."""
        self._q.put(fn)

    def _clear(self) -> None:
        if self._meter_job:
            self.after_cancel(self._meter_job)
            self._meter_job = None
        for w in self.body.winfo_children():
            w.destroy()

    def _show(self, i: int) -> None:
        self._clear()
        self._page = i
        self.header.configure(text=PAGES[i])
        self.step.configure(text=f"Step {i + 1} of {len(PAGES)}")
        self.back_btn.configure(state="normal" if i > 0 else "disabled")
        self.next_btn.configure(text="Finish" if i == len(PAGES) - 1 else "Next >", state="normal")
        getattr(self, f"_page_{i}")()

    def _text(self, text: str, **kw) -> ttk.Label:
        lbl = ttk.Label(self.body, text=text, wraplength=620, justify="left", **kw)
        lbl.pack(anchor="w", pady=(0, 8))
        return lbl

    def _back(self) -> None:
        if not self._busy and self._page > 0:
            self._show(self._page - 1)

    def _next(self) -> None:
        if self._busy:
            return
        leave = getattr(self, f"_leave_{self._page}", None)
        if leave is not None and not leave():
            return
        if self._page == len(PAGES) - 1:
            self._finish()
        else:
            self._show(self._page + 1)

    def _on_close(self) -> None:
        if self._busy:
            return
        if messagebox.askyesno("Setup", "Close setup now? It will open again next time you start the app.",
                               parent=self):
            self._clear()
            self.grab_release()
            self.destroy()

    # ------------------------------------------------------------ 0 welcome
    def _page_0(self) -> None:
        self._text("I Suppose Chapinator listens to your Discord call and plays a deadpan "
                   "\"I suppose, chap.\" into the call when it fits.")
        self._text("This setup takes about two minutes. It will:\n"
                   "  1. choose how the phrase gets into Discord (Chap bot or your microphone),\n"
                   "  2. pick your microphone and headphones,\n"
                   "  3. get the offline speech model,\n"
                   "  4. let you hear the phrase, and\n"
                   "  5. show what to do in Discord.")
        box = T.ticker(self.body, "Please tell everyone in your calls that this app listens to the "
                                  "conversation. Speech is processed on this PC only; nothing is recorded "
                                  "or saved.", wraplength=600)
        box.pack(anchor="w", fill="x", pady=(8, 0))

    # -------------------------------------------------------------- 1 cable
    def _scan(self) -> tuple[list, list, list]:
        mics, caps, outs = self.core.enumerate_devices()
        self.cable_in, self.cable_out = vbcable.find_cable([d.name for d in outs], [d.name for d in mics])
        return mics, caps, outs

    def _page_1(self) -> None:
        if not hasattr(self, "mode_choice"):
            self.mode_choice = tk.StringVar(
                value=self.settings.output_mode if self.settings.wizard_done else "bot")
            self.settings.output_mode = self.mode_choice.get()
            self.app.mode_var.set(self.settings.output_mode)
        self._text("How should \"I suppose, chap.\" get into your Discord call?", font=(T.UI, 10, "bold"))
        ttk.Radiobutton(self.body, value="bot", variable=self.mode_choice, command=self._mode_changed,
                        text="Chap bot (recommended): a bot joins your voice channel and says it.\n"
                             "No driver, no restart, no Discord settings to change.").pack(anchor="w")
        ttk.Radiobutton(self.body, value="mic", variable=self.mode_choice, command=self._mode_changed,
                        text="My microphone: sounds like it's you.\n"
                             "Needs the free VB-CABLE driver and a restart.").pack(anchor="w", pady=(4, 0))
        ttk.Separator(self.body).pack(fill="x", pady=10)
        if self.mode_choice.get() == "bot":
            self._page_1_bot()
        else:
            self._page_1_cable()

    def _mode_changed(self) -> None:
        if self._busy:
            self.mode_choice.set(self.settings.output_mode)
            return
        self.settings.output_mode = self.mode_choice.get()
        save_settings(self.settings, self.app.config_path)
        self.app.mode_var.set(self.settings.output_mode)
        self._show(1)

    def _page_1_bot(self) -> None:
        self.wiz_bot_status = tk.Label(self.body, anchor="w", justify="left", wraplength=600,
                                       font=(T.SEMI, 9), bg=T.LCD_BG, fg=T.DIM, padx=10, pady=6)
        self.wiz_bot_status.pack(anchor="w", fill="x", pady=(0, 6))
        steps = ttk.Frame(self.body)
        steps.pack(fill="x")
        steps.columnconfigure(1, weight=1)
        ttk.Label(steps, text="1.", font=(T.UI, 9, "bold")).grid(row=0, column=0, sticky="nw")
        ttk.Button(steps, text="Open Discord Developer Portal", command=self.app._open_portal).grid(
            row=0, column=1, sticky="w")
        ttk.Label(steps, wraplength=580, justify="left", foreground=T.DIM,
                  text="'New Application' > name it > 'Bot' > 'Reset Token' > copy the token.").grid(
            row=1, column=1, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Label(steps, text="2.", font=(T.UI, 9, "bold")).grid(row=2, column=0, sticky="w")
        self.wiz_token = tk.StringVar()
        entry = ttk.Entry(steps, textvariable=self.wiz_token, show="\u2022")
        entry.grid(row=2, column=1, sticky="ew", padx=(0, 6))
        ttk.Button(steps, text="Save token", command=self._wiz_save_token).grid(row=2, column=2)
        self.wiz_token_hint = ttk.Label(steps, wraplength=580, justify="left")
        self.wiz_token_hint.grid(row=3, column=1, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Label(steps, text="3.", font=(T.UI, 9, "bold")).grid(row=4, column=0, sticky="w")
        self.wiz_invite = ttk.Button(steps, text="Invite the bot to my server", command=self.app._invite_bot)
        self.wiz_invite.grid(row=4, column=1, sticky="w")
        ttk.Label(steps, text="4.", font=(T.UI, 9, "bold")).grid(row=5, column=0, sticky="w", pady=(8, 0))
        ttk.Label(steps, wraplength=580, text="Join a voice channel in that server: the bot follows you.").grid(
            row=5, column=1, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(self.body, foreground=T.DIM, wraplength=620, justify="left",
                  text="It's a separate bot, not your account. Bots can't join DMs or group calls.").pack(
            anchor="w", side="bottom")
        self._poll_bot_page()

    def _wiz_save_token(self) -> None:
        self.app.token_var.set(self.wiz_token.get())
        self.wiz_token.set("")
        self.app._save_bot_token()

    def _poll_bot_page(self) -> None:
        if not self.winfo_exists() or self._page != 1 or not hasattr(self, "wiz_bot_status"):
            return
        try:
            self.wiz_bot_status.configure(text=self.app.bot_status_var.get(),
                                          fg=self.app.bot_status.cget("fg"))
            self.wiz_token_hint.configure(text=self.app.token_hint.cget("text"),
                                          foreground=self.app.token_hint.cget("foreground"))
            self.wiz_invite.configure(state="normal" if self.settings.bot_app_id else "disabled")
        except tk.TclError:
            return
        self._meter_job = self.after(400, self._poll_bot_page)

    def _page_1_cable(self) -> None:
        try:
            self._scan()
        except Exception as exc:
            self._text(f"Could not read audio devices: {exc}", foreground=T.BAD)
            return
        if self.cable_in and self.cable_out:
            self._text("VB-CABLE is installed.", foreground=T.GOOD, font=(T.UI, 10, "bold"))
            self._text(f"Chapinator sends to:  {self.cable_in}\nDiscord listens to:   {self.cable_out}")
            default = vbcable.default_playback_name(self.core.engine.pa)
            if default and vbcable.is_cable(default):
                self._text("Problem: Windows is using the cable as your default speakers, so all your PC "
                           "sounds would go into Discord. Set your normal headphones or speakers as the "
                           "default output.", foreground=T.BAD)
                ttk.Button(self.body, text="Open Windows sound settings",
                           command=lambda: os.startfile("ms-settings:sound")).pack(anchor="w")
                ttk.Button(self.body, text="Check again", command=lambda: self._rescan_and_show(1)).pack(
                    anchor="w", pady=(6, 0))
            ttk.Label(self.body, text=vbcable.ATTRIBUTION, foreground=T.DIM, wraplength=600).pack(
                anchor="w", side="bottom")
            return

        self._text("VB-CABLE is not installed yet.", foreground=T.BAD, font=(T.UI, 10, "bold"))
        self._text("Discord can only hear a microphone. VB-CABLE is a free virtual microphone: Chapinator "
                   "plays your voice plus the phrase into it, and Discord listens to it. Playing the phrase "
                   "on your speakers would not reach Discord.")
        self._text("Clicking the button below downloads the official package from vb-audio.com and starts "
                   "its setup. Windows will ask for administrator approval, then click 'Install Driver' in "
                   "the VB-Audio window. A restart is needed afterwards.")
        self.cable_status = ttk.Label(self.body, text="", wraplength=600, justify="left")
        self.cable_progress = ttk.Progressbar(self.body, maximum=100)
        row = ttk.Frame(self.body)
        row.pack(anchor="w", pady=(4, 8))
        self.install_btn = ttk.Button(row, text="Download and install VB-CABLE", command=self._install_cable)
        self.install_btn.pack(side="left")
        ttk.Button(row, text="Open official page", command=lambda: webbrowser.open(vbcable.OFFICIAL_PAGE)).pack(
            side="left", padx=6)
        ttk.Button(row, text="Check again", command=lambda: self._rescan_and_show(1)).pack(side="left")
        self.cable_progress.pack(fill="x", pady=(0, 4))
        self.cable_status.pack(anchor="w")
        self.reboot_row = ttk.Frame(self.body)
        ttk.Label(self.body, text=vbcable.ATTRIBUTION, foreground=T.DIM, wraplength=600).pack(
            anchor="w", side="bottom")

    def _rescan_and_show(self, page: int) -> None:
        try:
            self.core.refresh_backend()
        except Exception as exc:
            messagebox.showerror("Audio devices", str(exc), parent=self)
        self._show(page)

    def _install_cable(self) -> None:
        self._busy = True
        self.install_btn.configure(state="disabled")
        workdir = Path(tempfile.mkdtemp(prefix="chapinator-vbcable-"))

        def progress(done: int, total: int) -> None:
            pct = done * 100 / total if total else 0
            self._ui(lambda: (self.cable_progress.configure(value=pct),
                              self.cable_status.configure(text=f"Downloading VB-CABLE... {_mb(done, total)}")))

        def work() -> None:
            try:
                zip_path = vbcable.download_driver(workdir, progress)
                setup = vbcable.extract_setup(zip_path, workdir)
                ok, msg = vbcable.launch_elevated(setup)
            except Exception as exc:
                ok, msg = False, f"Download or setup failed: {exc}"
            self._ui(lambda: self._after_cable_setup(ok, msg))

        threading.Thread(target=work, name="vbcable", daemon=True).start()

    def _after_cable_setup(self, ok: bool, msg: str) -> None:
        self._busy = False
        self.install_btn.configure(state="normal")
        if not ok:
            self.cable_status.configure(text=msg + ". You can retry, or use 'Open official page'.",
                                        foreground=T.BAD)
            return
        self.cable_status.configure(
            foreground=T.GOOD,
            text="The VB-Audio setup window is open. Click 'Install Driver', wait for 'installation "
                 "complete', then restart Windows. Chapinator reopens after the restart and continues here.")
        self.reboot_row.pack(anchor="w", pady=(8, 0))
        ttk.Button(self.reboot_row, text="Restart Windows now", command=self._reboot).pack(side="left")
        ttk.Button(self.reboot_row, text="I'll restart later", command=self._later).pack(side="left", padx=6)

    def _reboot(self) -> None:
        if not messagebox.askyesno("Restart", "Save your work in other apps. Restart Windows in 15 seconds?",
                                   parent=self):
            return
        vbcable.schedule_relaunch_after_reboot()
        save_settings(self.settings, self.app.config_path)
        vbcable.reboot_now(15)
        self.app._on_close()

    def _later(self) -> None:
        vbcable.schedule_relaunch_after_reboot()
        self.cable_status.configure(text="OK. Restart when convenient; setup reopens automatically afterwards. "
                                         "Some PCs pick the cable up without a restart: try 'Check again'.")

    def _leave_1(self) -> bool:
        if self.settings.output_mode == "bot":
            if self.settings.bot_token_protected:
                return True
            return messagebox.askyesno(
                "Chap bot", "The Chap bot isn't set up yet, so the phrase can't reach Discord. Continue "
                            "anyway? (You can finish it later on the Discord tab.)", parent=self)
        if self.cable_in and self.cable_out:
            return True
        return messagebox.askyesno(
            "No virtual cable", "Without VB-CABLE the phrase cannot reach Discord. Continue anyway?", parent=self)

    # ------------------------------------------------------------ 2 devices
    def _page_2(self) -> None:
        self.dev_status = None
        try:
            mics, caps, outs = self._scan()
        except Exception as exc:
            self._text(f"Could not read audio devices: {exc}", foreground=T.BAD)
            return
        self._caps = caps
        real_mics = [d.name for d in mics if not vbcable.is_cable(d.name)]
        real_outs = [d.name for d in outs if not vbcable.is_cable(d.name)]
        guess = self.core.suggest_defaults(mics, caps, outs)
        default_out = vbcable.default_playback_name(self.core.engine.pa)
        if not self.mic.get():
            self.mic.set(self.settings.mic_device if self.settings.mic_device in real_mics
                         else (guess["mic"] if guess["mic"] in real_mics else (real_mics[0] if real_mics else "")))
        if not self.headphones.get():
            current = self.settings.discord_capture_device.replace(" [Loopback]", "")
            pick = current if current in real_outs else default_out if default_out in real_outs else ""
            self.headphones.set(pick or (real_outs[0] if real_outs else ""))

        self._text("Pick the microphone you talk into and the headphones you hear Discord on. "
                   "These were detected automatically.")
        grid = ttk.Frame(self.body)
        grid.pack(fill="x", pady=(0, 8))
        grid.columnconfigure(1, weight=1)
        ttk.Label(grid, text="Microphone").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(grid, textvariable=self.mic, values=real_mics, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=8)
        ttk.Label(grid, text="Headphones / speakers").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Combobox(grid, textvariable=self.headphones, values=real_outs, state="readonly").grid(
            row=1, column=1, sticky="ew", padx=8)
        ttk.Label(grid, text="Sends to Discord via").grid(row=2, column=0, sticky="w", pady=3)
        via = ("Chap bot" if self.settings.output_mode == "bot" else (self.cable_in or "(VB-CABLE missing)"))
        ttk.Label(grid, text=via).grid(row=2, column=1, sticky="w", padx=8)

        src = ttk.Frame(self.body)
        src.pack(anchor="w", pady=(0, 8))
        ttk.Label(src, text="React to:").pack(side="left")
        for val, txt in (("both", "Everyone"), ("discord", "Only other people"), ("mic", "Only me")):
            ttk.Radiobutton(src, text=txt, value=val, variable=self.source).pack(side="left", padx=6)

        ttk.Button(self.body, text="Test my microphone", command=self._apply_devices).pack(anchor="w")
        meter_row = ttk.Frame(self.body)
        meter_row.pack(fill="x", pady=(6, 0))
        ttk.Label(meter_row, text="Mic level").pack(side="left")
        self.mic_meter = ttk.Progressbar(meter_row, maximum=100)
        self.mic_meter.pack(side="left", fill="x", expand=True, padx=8)
        self.dev_status = ttk.Label(self.body, text="", wraplength=600, justify="left")
        self.dev_status.pack(anchor="w", pady=(6, 0))
        if self.core.engine.running:
            self._tick_meter()

    def _apply_devices(self) -> bool:
        if self.dev_status is None or not self.dev_status.winfo_exists():
            return True
        s = self.settings
        s.mic_device = self.mic.get()
        s.output_device = self.cable_in or ""
        loop = next((d.name for d in self._caps
                     if d.loopback and d.name.replace(" [Loopback]", "") == self.headphones.get()), "")
        s.discord_capture_device = loop
        s.monitor_device = self.headphones.get()
        s.listen_source = self.source.get()
        if not loop and s.listen_source != "mic":
            s.listen_source = "mic"
            self.source.set("mic")
        try:
            self.core.apply_settings()
            self.core.start_routing()
        except Exception as exc:
            self.dev_status.configure(text=f"Could not start audio: {exc}", foreground=T.BAD)
            return False
        self.dev_status.configure(
            text="Audio is running. Speak: the bar should move."
                 + ("" if self.settings.output_mode == "bot" else " Your voice is now passed to the virtual cable."),
            foreground=T.GOOD)
        self._tick_meter()
        return True

    def _tick_meter(self) -> None:
        if not self.winfo_exists() or self._page != 2:
            return
        rms = self.core.engine.levels.get("mic", 0.0)
        self.mic_meter.configure(value=max(0.0, min(100.0, (20 * math.log10(rms + 1e-9) + 60) * 100 / 60)))
        self.core.engine.levels["mic"] = rms * 0.6
        self._meter_job = self.after(100, self._tick_meter)

    def _leave_2(self) -> bool:
        if self.settings.output_mode == "mic" and not self.cable_in:
            return True
        if not self.mic.get():
            messagebox.showwarning("Microphone", "Pick a microphone.", parent=self)
            return False
        return self._apply_devices() or messagebox.askyesno(
            "Audio", "Audio could not start with these devices. Continue anyway?", parent=self)

    # -------------------------------------------------------------- 3 model
    def _page_3(self) -> None:
        self._text("Two AIs listen, both offline on this PC. A quick one follows the conversation live and "
                   "spots when someone finishes a sentence; then Whisper listens to that sentence again "
                   "and writes down exactly what was said.")
        self.transcriber_choice = tk.StringVar(value=self.settings.transcriber)
        ttk.Label(self.body, text="Whisper (accurate transcription)", font=(T.UI, 9, "bold")).pack(anchor="w")
        has_gpu = self.core.check_gpu() > 0
        keys = (["whisper-turbo"] if has_gpu else []) + ["whisper-base", "whisper-small", TRANSCRIBER_OFF]
        for key in keys:
            label = TRANSCRIBER_LABELS[key]
            if key == "whisper-turbo":
                label = ("Whisper large-v3 turbo - best, uses your NVIDIA graphics card "
                         "(downloads 1.6 GB model + 1.3 GB GPU libraries once)")
            ttk.Radiobutton(self.body, text=label, value=key, variable=self.transcriber_choice,
                            command=self._model_choice_changed).pack(anchor="w")
        ttk.Label(self.body, text="Live listener", font=(T.UI, 9, "bold")).pack(anchor="w", pady=(8, 0))
        self.model_choice = tk.StringVar(value=self.settings.speech_model)
        for key in ("accurate", "fast"):
            ttk.Radiobutton(self.body, text=SPEECH_MODELS[key][1], value=key, variable=self.model_choice,
                            command=self._model_choice_changed).pack(anchor="w")
        hint_row = ttk.Frame(self.body)
        hint_row.pack(fill="x", pady=(8, 4))
        ttk.Label(hint_row, text="Names and words to expect").pack(side="left")
        self.hints_choice = tk.StringVar(value=self.settings.word_hints)
        entry = ttk.Entry(hint_row, textvariable=self.hints_choice)
        entry.pack(side="left", fill="x", expand=True, padx=8)
        entry.bind("<FocusOut>", lambda _e: self._save_hints())
        ttk.Label(self.body, text="Friends' names and games help Whisper spell them right, e.g. Jax, Minecraft.",
                  foreground=T.DIM).pack(anchor="w")
        found = find_model(model_name_for(self.settings), self.settings.vosk_model_path)
        import gpu_runtime
        needs_gpu_libs = (self.settings.transcriber == "whisper-turbo" and self.settings.use_gpu
                          and self.core.check_gpu() > 0 and not gpu_runtime.runtime_ready())
        whisper_ready = (self.settings.transcriber == TRANSCRIBER_OFF
                         or find_whisper_model(self.settings.transcriber) is not None) and not needs_gpu_libs
        if found and whisper_ready:
            self._text("The chosen speech models are ready.", foreground=T.GOOD,
                       font=(T.UI, 10, "bold"))
            return
        self._text("A chosen model is not on this PC yet; it downloads once (Vosk from alphacephei.com, "
                   "Whisper from Hugging Face).")
        self.model_progress = ttk.Progressbar(self.body, maximum=100)
        self.model_progress.pack(fill="x", pady=(4, 4))
        self.model_status = ttk.Label(self.body, text="")
        self.model_status.pack(anchor="w")
        self.model_btn = ttk.Button(self.body, text="Download now", command=self._download_model)
        self.model_btn.pack(anchor="w", pady=(8, 0))
        self._download_model()

    def _download_model(self) -> None:
        self._busy = True
        self.model_btn.configure(state="disabled")

        def progress(done: int, total: int) -> None:
            pct = done * 100 / total if total else 0
            self._ui(lambda: (self.model_progress.configure(value=pct),
                              self.model_status.configure(text=f"Downloading... {_mb(done, total)}")))

        def work() -> None:
            try:
                ensure_model(model_name_for(self.settings), self.settings.vosk_model_path, progress)
                if self.settings.transcriber != TRANSCRIBER_OFF:
                    ensure_whisper_model(self.settings.transcriber, progress)
                if (self.settings.transcriber == "whisper-turbo" and self.settings.use_gpu
                        and self.core.check_gpu() > 0):
                    import gpu_runtime
                    gpu_runtime.ensure_runtime(progress)
                result = (True, "Ready.")
            except Exception as exc:
                result = (False, f"Download failed: {exc}")
            self._ui(lambda: self._after_model(*result))

        threading.Thread(target=work, name="model-download", daemon=True).start()

    def _save_hints(self) -> None:
        self.settings.word_hints = " ".join(self.hints_choice.get().split())[:300]
        save_settings(self.settings, self.app.config_path)

    def _model_choice_changed(self) -> None:
        if self._busy:
            self.model_choice.set(self.settings.speech_model)
            self.transcriber_choice.set(self.settings.transcriber)
            return
        self._save_hints()
        self.settings.speech_model = self.model_choice.get()
        self.settings.transcriber = self.transcriber_choice.get()
        save_settings(self.settings, self.app.config_path)
        self._show(3)

    def _leave_3(self) -> bool:
        self._save_hints()
        self.app.hints_var.set(self.settings.word_hints)
        return True

    def _after_model(self, ok: bool, msg: str) -> None:
        self._busy = False
        if not self.winfo_exists() or self._page != 3:
            return
        self.model_status.configure(text=msg, foreground=T.GOOD if ok else T.BAD)
        if ok:
            self.model_progress.configure(value=100)
            self.model_btn.pack_forget()
        else:
            self.model_btn.configure(state="normal", text="Try again")

    # -------------------------------------------------------------- 4 sound
    def _page_4(self) -> None:
        self._text("This is what Discord will hear. 'Play on my headphones' is just for you; "
                   "'Send to Discord' plays it into the call (through the Chap bot or the virtual cable), the same "
                   "way automatic reactions do.")
        pick = ttk.Frame(self.body)
        pick.pack(fill="x", pady=(0, 6))
        ttk.Label(pick, text="Voice").pack(side="left")
        self.voice_var = tk.StringVar(value=self.app.current_voice_label())
        combo = ttk.Combobox(pick, textvariable=self.voice_var, values=self.app.voice_labels(),
                             state="readonly", width=48)
        combo.pack(side="left", padx=8)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._voice_selected())
        self.sound_label = ttk.Label(self.body, text=f"Current clip: {self.core.sound.label}")
        self.sound_label.pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(self.body)
        row.pack(anchor="w")
        ttk.Button(row, text="Play on my headphones", command=self._preview).pack(side="left")
        ttk.Button(row, text="Send to Discord", command=self._send_test).pack(side="left", padx=6)
        row2 = ttk.Frame(self.body)
        row2.pack(anchor="w", pady=(8, 0))
        ttk.Button(row2, text="Use my own recording...", command=self._own_recording).pack(side="left")
        vol = ttk.Frame(self.body)
        vol.pack(fill="x", pady=(12, 0))
        ttk.Label(vol, text="Volume").pack(side="left")
        self.vol = tk.DoubleVar(value=self.settings.response_volume)
        ttk.Scale(vol, from_=0.0, to=1.5, variable=self.vol, command=self._set_volume).pack(
            side="left", fill="x", expand=True, padx=8)
        self.sound_msg = ttk.Label(self.body, text="", wraplength=600)
        self.sound_msg.pack(anchor="w", pady=(8, 0))

    def _voice_selected(self) -> None:
        self.app.select_voice(self.voice_var.get(), parent=self)
        self.after(900, self._refresh_clip_label)

    def _refresh_clip_label(self) -> None:
        if self.winfo_exists() and self._page == 4:
            self.sound_label.configure(text=f"Current clip: {self.core.sound.label}")
            self.voice_var.set(self.app.current_voice_label())

    def _set_volume(self, _v=None) -> None:
        self.settings.response_volume = round(float(self.vol.get()), 2)
        self.app.vol_var.set(self.settings.response_volume)
        self.core.apply_settings()

    def _preview(self) -> None:
        ok, why = self.core.engine.preview_locally(self.core.sound.rendered)
        self.sound_msg.configure(text=why)

    def _send_test(self) -> None:
        ok, why = self.core.manual_play()
        self.sound_msg.configure(text=f"Sent: {why}." if ok else f"Could not play: {why}")

    def _own_recording(self) -> None:
        self.app._choose_file(parent=self)
        self.after(900, self._refresh_clip_label)

    # ------------------------------------------------------------ 5 discord
    def _page_5_bot(self) -> None:
        self._text("Bot mode needs no Discord settings changes. Keep your normal microphone as Discord's input.")
        for label, value in (
                ("Join a call", "Join a voice channel in a server the Chap bot is in; it follows you in."),
                ("Permissions", "If it can't join, give its role Connect and Speak for that channel."),
                ("Can't hear it?", "In the call, right-click the bot and check its User Volume isn't 0%."),
                ("Leaving", "When you leave the channel, the bot leaves too.")):
            row = ttk.Frame(self.body)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label, width=16, font=(T.UI, 9, "bold")).pack(side="left", anchor="n")
            ttk.Label(row, text=value, wraplength=460, justify="left").pack(side="left")
        ttk.Button(self.body, text="Open Discord", command=self._open_discord).pack(anchor="w", pady=(10, 0))
        self.copy_msg = ttk.Label(self.body, text="", foreground=T.GOOD)
        self.copy_msg.pack(anchor="w", pady=(6, 0))

    def _page_5(self) -> None:
        if self.settings.output_mode == "bot":
            self._page_5_bot()
            return
        self._text("In Discord, open User Settings (gear icon) > Voice & Video and set:")
        rows = [
            ("Input Device", self.cable_out or "CABLE Output (VB-Audio Virtual Cable)"),
            ("Output Device", self.headphones.get() or "your headphones"),
            ("Input Mode", "Voice Activity  (with Push to Talk the phrase only sends while you hold the key)"),
            ("Noise Suppression", "Standard or None  (Krisp can cut the phrase)"),
            ("Echo Cancellation", "Off"),
        ]
        grid = ttk.Frame(self.body)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        for r, (label, value) in enumerate(rows):
            ttk.Label(grid, text=label, font=(T.UI, 9, "bold")).grid(row=r, column=0, sticky="nw", pady=4)
            ttk.Label(grid, text=value, wraplength=420, justify="left").grid(row=r, column=1, sticky="w", padx=8)
            if r < 2:
                ttk.Button(grid, text="Copy", width=6,
                           command=lambda v=value: self._copy(v)).grid(row=r, column=2, sticky="e")
        self._text("")
        self._text("Then click 'Let's Check' in Discord and talk: you should hear yourself. Close "
                   "Chapinator? Switch Discord's Input Device back to your normal microphone.")
        ttk.Button(self.body, text="Open Discord", command=self._open_discord).pack(anchor="w")
        self.copy_msg = ttk.Label(self.body, text="", foreground=T.GOOD)
        self.copy_msg.pack(anchor="w", pady=(6, 0))

    def _copy(self, value: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(value)
        self.copy_msg.configure(text=f"Copied: {value}")

    def _open_discord(self) -> None:
        try:
            os.startfile("discord://")
        except OSError:
            self.copy_msg.configure(text="Discord did not open. Start it from the Start menu.",
                                    foreground=T.BAD)

    # --------------------------------------------------------------- 6 done
    def _page_6(self) -> None:
        self._text("Setup is complete.", foreground=T.GOOD, font=(T.UI, 11, "bold"))
        self._text(f"Shortcuts: {self.settings.hotkey_toggle} turns automatic reactions on/off, "
                   f"{self.settings.hotkey_play} plays the phrase now. Change sensitivity and cooldown "
                   "(default 5 s) in the main window. You can rerun this setup from the Setup menu.")
        ttk.Checkbutton(self.body, text="I'll tell the people in my call that the app is listening",
                        variable=self.told_people).pack(anchor="w", pady=(8, 0))
        ttk.Checkbutton(self.body, text="Start listening now", variable=self.start_now).pack(anchor="w")

    def _finish(self) -> None:
        self.settings.wizard_done = True
        save_settings(self.settings, self.app.config_path)
        self._clear()
        self.grab_release()
        self.destroy()
        self.app.after_wizard(start_listening=self.start_now.get(), reminded=self.told_people.get())
