"""Build-time only: render "I suppose, chap." with Piper neural British voices.

Run by build.py inside the build virtual env (where piper-tts is installed).
Piper itself is NOT shipped in the app; only the short WAV clips are.

Usage: python render_voices.py --voices-dir DIR --out DIR [--text "I suppose, chap."]
Writes <out>/<id>.wav for every voice/speaker (the signature line) plus one clip per
phrase-pack line (<out>/<id>/<line>.wav, lines from app/phrases.py) and <out>/voices.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from phrases import LINES, SIGNATURE  # noqa: E402  (plain data module, no app imports)

# (model file stem, short name, credit/licence line)
VOICES = [
    ("en_GB-semaine-medium", "Semaine",
     "SEMAINE corpus (DFKI), CC BY-NC-SA 4.0 - personal, non-commercial use"),
    ("en_GB-northern_english_male-medium", "Northern English male",
     "OpenSLR 83 crowdsourced UK English, CC BY-SA 4.0"),
    ("en_GB-alan-medium", "Alan",
     "Alan Pope voice via Mycroft mimic3-voices (see its licence)"),
]
# SEMAINE's characters have fixed moods; Obadiah (gloomy) is the natural deadpan.
SEMAINE_MOODS = {"obadiah": "gloomy, deadpan male", "spike": "grumpy male",
                 "prudence": "matter-of-fact female", "poppy": "cheerful female"}
PREFERRED_DEFAULT = ["en_gb_semaine_obadiah", "en_gb_northern_english_male", "en_gb_alan"]

# Deadpan delivery: a little slower, flatter pitch/energy, steadier rhythm.
DEADPAN = {"length_scale": 1.22, "noise_scale": 0.45, "noise_w_scale": 0.5}


def _config_cls():
    try:
        from piper import SynthesisConfig
    except ImportError:
        from piper.config import SynthesisConfig  # older layout
    return SynthesisConfig


def render(voices_dir: Path, out: Path, text: str) -> dict:
    from piper import PiperVoice
    SynthesisConfig = _config_cls()
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    for stem, name, credit in VOICES:
        model = voices_dir / f"{stem}.onnx"
        config = voices_dir / f"{stem}.onnx.json"
        if not (model.is_file() and config.is_file()):
            print(f"  skip {stem}: files missing")
            continue
        try:
            voice = PiperVoice.load(str(model), config_path=str(config))
        except Exception as exc:
            print(f"  skip {stem}: could not load ({exc})")
            continue
        speakers = json.loads(config.read_text(encoding="utf-8")).get("speaker_id_map") or {}
        targets = sorted(speakers.items(), key=lambda kv: kv[1]) if len(speakers) > 1 else [(None, None)]
        for spk_name, spk_id in targets:
            vid = stem.lower().replace("-", "_").replace("_medium", "")
            label = f"{name} - British"
            if spk_name:
                vid += f"_{spk_name.lower()}"
                mood = SEMAINE_MOODS.get(spk_name.lower())
                label = f"{name} {spk_name.title()} - British" + (f", {mood}" if mood else "")
            try:
                cfg = SynthesisConfig(speaker_id=spk_id, **DEADPAN) if spk_id is not None \
                    else SynthesisConfig(**DEADPAN)
            except TypeError:
                if spk_id is not None:
                    print(f"  skip {vid}: this piper version cannot select speakers")
                    continue
                cfg = SynthesisConfig()
            path = out / f"{vid}.wav"
            try:
                with wave.open(str(path), "wb") as wav:
                    voice.synthesize_wav(text, wav, syn_config=cfg)
            except Exception as exc:
                print(f"  skip {vid}: synthesis failed ({exc})")
                path.unlink(missing_ok=True)
                continue
            if path.stat().st_size < 4000:
                print(f"  skip {vid}: output too short")
                path.unlink(missing_ok=True)
                continue
            lines = {SIGNATURE: path.name}
            (out / vid).mkdir(exist_ok=True)
            for line in LINES:
                if line.id == SIGNATURE:
                    continue
                lp = out / vid / f"{line.id}.wav"
                try:
                    with wave.open(str(lp), "wb") as wav:
                        voice.synthesize_wav(line.text, wav, syn_config=cfg)
                    if lp.stat().st_size >= 3000:
                        lines[line.id] = f"{vid}/{lp.name}"
                    else:
                        lp.unlink(missing_ok=True)
                except Exception as exc:
                    print(f"  {vid}: line '{line.text}' failed ({exc})")
                    lp.unlink(missing_ok=True)
            manifest.append({"id": vid, "label": label, "file": path.name, "credit": credit, "lines": lines})
            print(f"  rendered {label} ({len(lines)} lines)")
    ids = [m["id"] for m in manifest]
    default = next((p for p in PREFERRED_DEFAULT if p in ids), ids[0] if ids else "")
    for m in manifest:  # put the default first so it is the top choice in the picker
        m["order"] = 0 if m["id"] == default else 1
    manifest.sort(key=lambda m: (m["order"], m["label"]))
    for m in manifest:
        m.pop("order")
    data = {"text": text, "default": default, "voices": manifest}
    (out / "voices.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--text", default="I suppose, chap.")
    args = ap.parse_args()
    data = render(args.voices_dir, args.out, args.text)
    print(f"  {len(data['voices'])} voice clip(s); default: {data['default'] or 'none'}")
    return 0 if data["voices"] else 1


if __name__ == "__main__":
    sys.exit(main())
