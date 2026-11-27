#!/usr/bin/env python3
"""
Persistent local GPU voice-cloning worker using Chatterbox TTS.
Reads JSON lines from stdin: {"text": "...", "ref_wav": "...", "out_wav": "..."}
Writes JSON lines to stdout: {"ok": true} or {"ok": false, "error": "..."}
"""
import json
import sys
import traceback
from pathlib import Path

import perth
import torch
import torchaudio as ta

if getattr(perth, "PerthImplicitWatermarker", None) is None:
    perth.PerthImplicitWatermarker = perth.DummyWatermarker

from chatterbox.tts import ChatterboxTTS
from faster_whisper import WhisperModel


def _load_whisper(device: str):
    model_name = "large-v3-turbo"
    try:
        if device == "cuda":
            print(f"[GPUWorker] Loading Whisper {model_name} on cuda (int8_float16)...", file=sys.stderr, flush=True)
            return WhisperModel(model_name, device="cuda", compute_type="int8_float16")
    except Exception as exc:
        print(f"[GPUWorker] Whisper CUDA load failed ({exc}), falling back to CPU small.en", file=sys.stderr, flush=True)
    return WhisperModel("small.en", device="cpu", compute_type="int8")


def main() -> None:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[GPUWorker] Loading ChatterboxTTS on {device}...", file=sys.stderr, flush=True)
    model = ChatterboxTTS.from_pretrained(device=device)
    whisper = _load_whisper(device)
    print(f"[GPUWorker] Ready on {device} (sr={model.sr}, whisper=ready)", file=sys.stderr, flush=True)
    sys.stdout.write(json.dumps({"ready": True, "device": device, "sr": model.sr}) + "\n")
    sys.stdout.flush()

    # Cache speaker conditionals per (ref_wav, exaggeration) so we don't re-encode reference audio every reply
    cond_cache: dict[tuple[str, float], object] = {}

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if req.get("warmup"):
                # Pre-compute conditionals for provided voice clips
                for item in req.get("voices", []):
                    rw = item["ref_wav"]
                    ex = float(item.get("exaggeration", 0.55))
                    if Path(rw).exists() and (rw, ex) not in cond_cache:
                        model.prepare_conditionals(rw, exaggeration=ex)
                        cond_cache[(rw, ex)] = model.conds
                sys.stdout.write(json.dumps({"ok": True, "warmed": len(cond_cache)}) + "\n")
                sys.stdout.flush()
                continue

            if "transcribe" in req:
                wav_path = req["transcribe"]
                prompt = req.get(
                    "prompt",
                    "Adrian, Akari, Shiori, Minecraft, Sniffer, Applied Energistics, Creepy Nuts, LiSA, Spotify.",
                )
                segments, _info = whisper.transcribe(
                    wav_path,
                    language="en",
                    beam_size=3,
                    vad_filter=True,
                    initial_prompt=prompt,
                )
                text = " ".join(seg.text.strip() for seg in segments).strip()
                sys.stdout.write(json.dumps({"ok": True, "text": text}) + "\n")
                sys.stdout.flush()
                continue

            text = req["text"]
            ref_wav = req["ref_wav"]
            out_wav = req["out_wav"]
            exaggeration = float(req.get("exaggeration", 0.55))
            cfg_weight = float(req.get("cfg_weight", 0.5))

            if not Path(ref_wav).exists():
                raise FileNotFoundError(f"Reference voice clip not found: {ref_wav}")

            key = (ref_wav, exaggeration)
            with torch.inference_mode():
                if key in cond_cache:
                    model.conds = cond_cache[key]
                    wav = model.generate(
                        text,
                        exaggeration=exaggeration,
                        cfg_weight=cfg_weight,
                    )
                else:
                    model.prepare_conditionals(ref_wav, exaggeration=exaggeration)
                    cond_cache[key] = model.conds
                    wav = model.generate(
                        text,
                        exaggeration=exaggeration,
                        cfg_weight=cfg_weight,
                    )
            ta.save(out_wav, wav.cpu(), model.sr)
            sys.stdout.write(json.dumps({"ok": True, "out_wav": out_wav}) + "\n")
            sys.stdout.flush()
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
