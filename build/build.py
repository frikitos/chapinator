"""Builds Chapinator-Setup.exe on this Windows PC.

Started by "Build-Chapinator-Installer.cmd", which provides a private Python.
Steps: virtual env + dependencies -> speech model -> phrase audio -> icon ->
PyInstaller app -> self-test of the packaged app without Python on PATH ->
Inno Setup installer -> cleanup.

Options:
  --work DIR      scratch folder (default %LOCALAPPDATA%\\ChapinatorBuild)
  --out DIR       where Chapinator-Setup.exe is written
  --keep          keep the scratch folder and build tools afterwards
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
APP = ROOT / "app"
ISS = ROOT / "installer" / "Chapinator.iss"

APP_VERSION = "1.7.0"
MODEL_URL = "https://alphacephei.com/vosk/models/{name}.zip"
MODELS = [("vosk-model-en-us-0.22-lgraph", "accurate model, ~128 MB"),
          ("vosk-model-small-en-us-0.15", "fast model, ~40 MB")]
PIPER_SPEC = "piper-tts>=1.3,<2"
WHISPER_SIZE, WHISPER_FOLDER = "base.en", "faster-whisper-base.en"   # bundled; small.en downloads on demand
VOICE_URL = ("https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/"
             "{folder}/medium/en_GB-{folder}-medium.{ext}")
VOICE_FOLDERS = ["semaine", "northern_english_male", "alan"]
INNO_URL = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_3/innosetup-6.7.3.exe"
PYINSTALLER_SPEC = "pyinstaller>=6.10,<7"
PHRASE_TEXT = "I suppose, chap."

LOG_FH = None


# --------------------------------------------------------------------------- output
def say(msg: str = "") -> None:
    print(msg, flush=True)
    if LOG_FH:
        LOG_FH.write(msg + "\n")
        LOG_FH.flush()


def step(n: int, total: int, title: str) -> None:
    say("")
    say(f"=== [{n}/{total}] {title} ===")


class BuildError(Exception):
    pass


def run(cmd: list, cwd: Path | None = None, env: dict | None = None, timeout: int | None = None) -> None:
    say("  > " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
    proc = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    assert proc.stdout is not None
    count = 0
    for line in proc.stdout:
        line = line.rstrip()
        count += 1
        if count % 40 == 0:
            print("    ...working", flush=True)
        if LOG_FH:
            LOG_FH.write("    " + line + "\n")
        if any(k in line for k in ("ERROR", "Error", "error:", "Successfully installed", "WARNING: lib")):
            print("    " + line, flush=True)
    rc = proc.wait(timeout=timeout)
    if rc != 0:
        raise BuildError(f"Command failed with exit code {rc}: {cmd[0]} (details in build.log)")


def download(url: str, dest: Path, label: str) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        say(f"  {label}: already downloaded")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "ChapinatorBuilder/1.0"})
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as fh:
                total = int(resp.headers.get("Content-Length") or 0)
                done, last = 0, 0.0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if time.time() - last > 0.25:
                        last = time.time()
                        if total:
                            pct = done * 100 / total
                            bar = "#" * int(pct / 4)
                            print(f"\r  {label}: [{bar:<25}] {pct:5.1f}%  {done / 1e6:.1f}/{total / 1e6:.1f} MB",
                                  end="", flush=True)
                        else:
                            print(f"\r  {label}: {done / 1e6:.1f} MB", end="", flush=True)
            print()
            if total and done != total:
                raise IOError(f"incomplete download ({done}/{total} bytes)")
            part.replace(dest)
            say(f"  {label}: done ({dest.stat().st_size / 1e6:.1f} MB)")
            return dest
        except Exception as exc:  # retry network hiccups
            print()
            say(f"  {label}: attempt {attempt} failed: {exc}")
            time.sleep(2 * attempt)
    raise BuildError(f"Could not download {url}")


# --------------------------------------------------------------------------- icon
def _png(size: int, pixel) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            raw.extend(pixel((x + 0.5) / size, (y + 0.5) / size, size))
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def _icon_pixel(u: float, v: float, size: int) -> tuple[int, int, int, int]:
    aa = 1.5 / size

    def cover(d: float) -> float:          # d < 0 inside, smooth edge
        return max(0.0, min(1.0, 0.5 - d / aa))

    def rrect(x0, y0, x1, y1, r):
        qx = max(x0 + r - u, 0, u - (x1 - r))
        qy = max(y0 + r - v, 0, v - (y1 - r))
        return math.hypot(qx, qy) - r

    layers = []
    layers.append(((31, 77, 58), cover(rrect(0.03, 0.03, 0.97, 0.97, 0.2))))      # tile
    layers.append(((24, 24, 24), cover(rrect(0.33, 0.10, 0.67, 0.36, 0.03))))      # hat crown
    layers.append(((150, 32, 40), cover(rrect(0.33, 0.28, 0.67, 0.33, 0.0))))      # hat band
    layers.append(((24, 24, 24), cover(rrect(0.20, 0.34, 0.80, 0.40, 0.03))))      # brim
    layers.append(((245, 240, 225), cover(math.hypot(u - 0.36, v - 0.60) - 0.05)))  # eye
    ring = abs(math.hypot(u - 0.64, v - 0.60) - 0.15) - 0.03
    layers.append(((232, 190, 80), cover(ring)))                                  # monocle
    t = max(0.0, min(1.0, (v - 0.75) / 0.17))
    chain = math.hypot(u - (0.64 - 0.22 * t), v - (0.75 + 0.17 * t)) - 0.018 if 0.74 < v < 0.93 else 1.0
    layers.append(((232, 190, 80), cover(chain)))
    layers.append(((235, 228, 210), cover(rrect(0.26, 0.76, 0.50, 0.82, 0.03))))   # moustache

    r = g = b = a = 0.0                      # straight-alpha "over" compositing
    for (cr, cg, cb), alpha in layers:
        out_a = alpha + a * (1 - alpha)
        if out_a > 0:
            r = (cr * alpha + r * a * (1 - alpha)) / out_a
            g = (cg * alpha + g * a * (1 - alpha)) / out_a
            b = (cb * alpha + b * a * (1 - alpha)) / out_a
        a = out_a
    return int(round(r)), int(round(g)), int(round(b)), int(round(a * 255))


def make_icon(path: Path) -> Path:
    sizes = [16, 32, 48, 256]
    pngs = [_png(s, _icon_pixel) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, blobs = b"", b""
    for s, data in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + blobs)
    return path


# --------------------------------------------------------------------------- phrase
_TTS_PS = r"""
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
$name = $s.Voice.Name + ' (' + $s.Voice.Culture.Name + ')'
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(44100, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($env:CHAP_OUT, $fmt)
$s.Speak($env:CHAP_TEXT)
$s.SetOutputToNull()
$s.Dispose()
Write-Output ("VOICE=" + $name)
"""


def make_phrase(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CHAP_OUT=str(path), CHAP_TEXT=PHRASE_TEXT)
    encoded = base64.b64encode(_TTS_PS.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-EncodedCommand", encoded], env=env, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not path.exists() or path.stat().st_size < 2000:
        raise BuildError(f"Windows speech synthesis failed: {proc.stderr.strip() or proc.stdout.strip()}")
    voice = next((l[6:] for l in proc.stdout.splitlines() if l.startswith("VOICE=")), "unknown voice")
    return voice


# --------------------------------------------------------------------------- tools
def find_iscc(extra: Path) -> Path | None:
    candidates = [extra / "ISCC.exe"]
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            sub = "Programs" if env == "LOCALAPPDATA" else ""
            candidates.append(Path(base) / sub / "Inno Setup 6" / "ISCC.exe")
    return next((c for c in candidates if c.is_file()), None)


def clean_env() -> dict:
    """Environment with no Python on PATH, to prove the packaged app is self-contained."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONSTARTUP", "PYTHONUSERBASE")}
    root = os.environ.get("SystemRoot", r"C:\Windows")
    env["PATH"] = os.pathsep.join([rf"{root}\System32", root, rf"{root}\System32\WindowsPowerShell\v1.0"])
    return env


# --------------------------------------------------------------------------- main
def build(work: Path, out: Path, keep: bool) -> Path:
    total = 8
    downloads = work / "downloads"
    stage = work / "stage"
    venv = work / "venv"
    vpy = venv / "Scripts" / "python.exe"
    dist = work / "dist"
    inno_dir = work / "innosetup"
    installed_inno = False

    step(1, total, "Python environment and libraries")
    say(f"  Build Python: {sys.version.split()[0]} at {sys.executable}")
    if sys.version_info < (3, 10):
        raise BuildError("Python 3.10 or newer is required")
    if not vpy.exists():
        run([sys.executable, "-m", "venv", venv])
    run([vpy, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"])
    run([vpy, "-m", "pip", "install", "--disable-pip-version-check", "-r", APP / "requirements.txt",
         PYINSTALLER_SPEC])
    piper_ok = True
    try:  # build-time only: renders the voice clips, never shipped in the app
        run([vpy, "-m", "pip", "install", "--disable-pip-version-check", PIPER_SPEC])
    except BuildError as exc:
        piper_ok = False
        say(f"  warning: Piper TTS unavailable ({exc}); falling back to the Windows voice.")

    step(2, total, "Offline speech models (Vosk + Whisper)")
    models = stage / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name, what in MODELS:
        if (models / name / "am").is_dir():
            say(f"  {name}: ready")
            continue
        model_zip = download(MODEL_URL.format(name=name), downloads / f"{name}.zip", what)
        shutil.rmtree(models / name, ignore_errors=True)
        with zipfile.ZipFile(model_zip) as zf:
            zf.extractall(models)
        if not (models / name / "am").is_dir():
            raise BuildError(f"{name}: archive has an unexpected layout")
        say(f"  bundled: {models / name}")

    wdir = models / WHISPER_FOLDER
    if not all((wdir / f).is_file() for f in ("model.bin", "config.json", "tokenizer.json")):
        say(f"  downloading Whisper {WHISPER_SIZE} (~145 MB) from Hugging Face (Systran)...")
        shutil.rmtree(wdir, ignore_errors=True)
        env = dict(os.environ, HF_HUB_DISABLE_TELEMETRY="1")
        run([vpy, "-c", "import sys; from faster_whisper import download_model; "
                        "download_model(sys.argv[1], output_dir=sys.argv[2])", WHISPER_SIZE, wdir], env=env)
        shutil.rmtree(wdir / ".cache", ignore_errors=True)
        if not all((wdir / f).is_file() for f in ("model.bin", "config.json", "tokenizer.json")):
            raise BuildError("Whisper model download is incomplete")
    size = sum(f.stat().st_size for f in wdir.rglob("*") if f.is_file())
    say(f"  bundled: {wdir} ({size / 1e6:.0f} MB)")

    step(3, total, "'I suppose, chap.' voices")
    assets = stage / "assets"
    voices_out = assets / "voices"
    phrase = assets / "i_suppose_chap.wav"
    assets.mkdir(parents=True, exist_ok=True)
    rendered = False
    if piper_ok:
        vdir = downloads / "piper-voices"
        try:
            for folder in VOICE_FOLDERS:
                for ext in ("onnx", "onnx.json"):
                    download(VOICE_URL.format(folder=folder, ext=ext),
                             vdir / f"en_GB-{folder}-medium.{ext}", f"voice {folder} ({ext})")
        except BuildError as exc:
            say(f"  warning: {exc}; using whichever voices downloaded")
        shutil.rmtree(voices_out, ignore_errors=True)
        try:
            run([vpy, HERE / "render_voices.py", "--voices-dir", vdir, "--out", voices_out,
                 "--text", PHRASE_TEXT])
            manifest = json.loads((voices_out / "voices.json").read_text(encoding="utf-8"))
            default = next(v for v in manifest["voices"] if v["id"] == manifest["default"])
            shutil.copy2(voices_out / default["file"], phrase)
            for v in manifest["voices"]:
                say(f"  voice: {v['label']}")
            say(f"  default voice: {default['label']}")
            rendered = True
        except (BuildError, OSError, ValueError, StopIteration, KeyError) as exc:
            say(f"  warning: neural voices failed ({exc}); falling back to the Windows voice.")
    if not rendered:
        try:
            voice = make_phrase(phrase)
            say(f"  rendered with Windows voice: {voice}")
        except Exception as exc:
            say(f"  warning: {exc}. The app will generate the phrase on first launch instead.")
    (assets / "README.txt").write_text(
        "Default 'I suppose, chap.' clips used by I Suppose Chapinator.\n", encoding="utf-8")

    step(4, total, "App icon")
    icon = make_icon(stage / "chapinator.ico")
    say(f"  {icon}")

    step(5, total, "Packaging the app (PyInstaller)")
    shutil.rmtree(dist, ignore_errors=True)
    sep = os.pathsep
    run([vpy, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "Chapinator",
         "--icon", icon, "--distpath", dist, "--workpath", work / "pyi", "--specpath", work / "pyi",
         "--paths", APP,
         "--add-data", f"{stage / 'assets'}{sep}assets",
         "--add-data", f"{stage / 'models'}{sep}models",
         "--collect-all", "vosk", "--collect-all", "pyaudiowpatch", "--collect-binaries", "soxr",
         "--hidden-import", "pynput.keyboard._win32", "--hidden-import", "pynput.mouse._win32",
         "--hidden-import", "_cffi_backend",
         "--collect-all", "faster_whisper", "--collect-all", "ctranslate2", "--collect-all", "av",
         "--collect-all", "tokenizers",
         "--collect-all", "discord", "--collect-all", "davey", "--collect-binaries", "nacl",
         "--hidden-import", "audioop", "--hidden-import", "nacl.secret",
         # Piper only renders the clips at build time; Silero VAD (onnxruntime) is never used.
         "--exclude-module", "piper", "--exclude-module", "onnxruntime",
         APP / "app.py"], cwd=work)
    exe = dist / "Chapinator" / "Chapinator.exe"
    if not exe.is_file():
        raise BuildError("PyInstaller did not produce Chapinator.exe")
    size = sum(f.stat().st_size for f in (dist / "Chapinator").rglob("*") if f.is_file())
    say(f"  app folder: {exe.parent} ({size / 1e6:.0f} MB)")

    step(6, total, "Self-test of the packaged app (no Python on PATH)")
    report = work / "selftest.json"
    report.unlink(missing_ok=True)
    proc = subprocess.run([str(exe), "--self-test", str(report)], env=clean_env(), cwd=str(work), timeout=300)
    if not report.exists():
        raise BuildError(f"Packaged app produced no self-test report (exit code {proc.returncode})")
    data = json.loads(report.read_text(encoding="utf-8"))
    for r in data["results"]:
        say(f"  {'PASS' if r['ok'] else 'FAIL'}  {r['check']:<26} {r['detail']}")
        if not r["ok"] and r.get("trace"):
            for line in r["trace"].splitlines():
                say("        " + line)
    shutil.copy2(report, out / "Chapinator-selftest.json")
    if not data["ok"]:
        raise BuildError("Packaged app failed its self-test; installer not built (see above).")

    step(7, total, "Building the installer (Inno Setup)")
    iscc = find_iscc(inno_dir)
    if iscc is None:
        inno_exe = download(INNO_URL, downloads / "innosetup-6.7.3.exe", "Inno Setup")
        run([inno_exe, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER",
             f"/DIR={inno_dir}", "/NOICONS", "/TASKS=", f"/LOG={work / 'innosetup-install.log'}"], timeout=600)
        installed_inno = True
        iscc = find_iscc(inno_dir)
        if iscc is None:
            raise BuildError("Inno Setup installed but ISCC.exe was not found")
    say(f"  compiler: {iscc}")
    run([iscc, "/Qp", f"/DSourceDir={dist / 'Chapinator'}", f"/DOutputDir={out}",
         f"/DAppVersion={APP_VERSION}", f"/DIconFile={icon}", ISS])
    setup = out / "Chapinator-Setup.exe"
    if not setup.is_file():
        raise BuildError("Inno Setup did not produce Chapinator-Setup.exe")
    say(f"  installer: {setup} ({setup.stat().st_size / 1e6:.0f} MB)")

    step(8, total, "Cleaning up build tools")
    if keep:
        say(f"  --keep given; leaving {work}")
    else:
        if installed_inno:
            unins = inno_dir / "unins000.exe"
            if unins.exists():
                subprocess.run([str(unins), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300)
                time.sleep(2)
        for sub in ("venv", "pyi", "dist", "stage", "downloads", "innosetup"):
            shutil.rmtree(work / sub, ignore_errors=True)
        say("  removed build-only files")
    return setup


def main() -> int:
    global LOG_FH
    ap = argparse.ArgumentParser(description="Build Chapinator-Setup.exe")
    ap.add_argument("--work", type=Path,
                    default=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChapinatorBuild")
    ap.add_argument("--out", type=Path, default=ROOT)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if os.name != "nt":
        print("This builder runs on Windows only.")
        return 2
    work, out = args.work.resolve(), args.out.resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    LOG_FH = open(out / "build.log", "w", encoding="utf-8")
    started = time.time()
    try:
        setup = build(work, out, args.keep)
    except (BuildError, subprocess.TimeoutExpired) as exc:
        say("")
        say(f"BUILD FAILED: {exc}")
        say(f"Full log: {out / 'build.log'}  (scratch files kept in {work} so a re-run is faster)")
        return 1
    except Exception as exc:  # unexpected: keep the trace in the log
        import traceback
        say("")
        say(f"BUILD FAILED unexpectedly: {exc}")
        say(traceback.format_exc())
        return 1
    finally:
        if LOG_FH:
            LOG_FH.flush()
    say("")
    say(f"SUCCESS in {(time.time() - started) / 60:.1f} min: {setup}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
