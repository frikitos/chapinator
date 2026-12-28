# I Suppose Chapinator

A Windows desktop companion for Discord voice calls. It listens to the call and, when the moment fits, says a deadpan **"I suppose, chap."**

![Chapinator 1.6](docs/preview.png)

## Download

Get **Chapinator-Setup.exe** from the [latest release](https://github.com/frikitos/chapinator/releases/latest) and run it.
Windows may show "Windows protected your PC" because the installer isn't code-signed: click **More info**, then **Run anyway**.
A setup wizard walks you through the rest on first launch.

## What it does

- **Reacts when it fits:** yes/no questions ("are you getting on Minecraft?"), statements that invite agreement ("that boss was cursed, right?") and out-of-pocket claims ("I reckon I could fight a goose"). It stays quiet for real questions like "what time is it?" and for serious topics.
- **Two ways into Discord** (switch any time on the Discord tab):
  - **Chap bot (recommended):** a bot you create joins your voice channel and says the phrase. No driver and no Discord settings to change. It follows you between channels and joins deafened, so it can't hear the call.
  - **My microphone:** the phrase is mixed into your mic so it sounds like you. Needs the free VB-CABLE driver; works in DMs and group calls too.
- **Accurate hearing, all on your PC:** Vosk follows the call live, then OpenAI's Whisper re-hears each sentence, with the previous sentence and your list of names and game words as context.
- **NVIDIA GPU mode:** with a GeForce card, pick *Whisper large-v3 turbo* for the most accurate transcription. The first start downloads the model (1.6 GB) and NVIDIA's GPU libraries (about 1.3 GB, NVIDIA's official packages on PyPI, hash-checked) once.
- **Phrase packs:** a fitting deadpan line for each moment: "I suppose, chap." for yes/no questions, "Quite right, chap." for agreement bait, "Bold claim, chap." for wild claims, plus rare drops. Switch lines on or off, or add your own recordings, on the Phrases tab.
- **In-app updates:** Chapinator checks this page for new releases and updates itself with one click.
- **Busy-call mode:** when people talk over each other, it hears the pile-up in chunks and finds a question anywhere in it.
- **Controls:** sensitivity slider, cooldown, global hotkeys, a live transcript that explains every decision, your own WAV/MP3 or bundled British voices.

## Privacy

Speech is processed on your PC only. No recordings or transcripts are saved, and the logs contain no speech. Tell people in your calls that the app is listening.
The Chap bot uses its own bot token (stored encrypted for your Windows account), never your Discord password or account token.

## Building

Every push to `main` builds the installer on GitHub's Windows machines (`.github/workflows/build.yml`) and publishes it as a release.
To build on your own PC instead, extract the repo and run `Build-Chapinator-Installer.cmd` (see `READ ME FIRST.txt`).

## Credits

Vosk (Alpha Cephei, Apache 2.0) · Whisper models (OpenAI, MIT) via faster-whisper and CTranslate2 (Systran) · Piper TTS voices (rhasspy/piper-voices) · discord.py · PyAudioWPatch · VB-CABLE by VB-Audio Software (not bundled; donationware).
