import asyncio
import io
import json
import math
import struct
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Optional

import edge_tts

import config

_TTS_WORKER_LOCK = threading.Lock()
_TTS_WORKER_PROC: Optional[subprocess.Popen] = None


def _ensure_tts_worker() -> Optional[subprocess.Popen]:
    """Lazily start the persistent GPU Chatterbox + Whisper worker subprocess."""
    global _TTS_WORKER_PROC
    if not config.TTS_PYTHON.exists() or not config.TTS_WORKER.exists():
        return None
    if _TTS_WORKER_PROC is not None and _TTS_WORKER_PROC.poll() is None:
        return _TTS_WORKER_PROC

    import os
    env = os.environ.copy()
    site_pkgs = config.BASE_DIR / ".venv-tts" / "lib" / "python3.11" / "site-packages"
    nvidia_libs = [
        str(p)
        for p in (
            site_pkgs / "nvidia" / "cublas" / "lib",
            site_pkgs / "nvidia" / "cudnn" / "lib",
            site_pkgs / "nvidia" / "cuda_runtime" / "lib",
        )
        if p.exists()
    ]
    if nvidia_libs:
        existing = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = ":".join(nvidia_libs + ([existing] if existing else []))

    proc = subprocess.Popen(
        [str(config.TTS_PYTHON), str(config.TTS_WORKER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,  # inherit stderr so journalctl shows worker logs
        text=True,
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    ready_line = proc.stdout.readline().strip()
    if not ready_line:
        proc.terminate()
        return None
    info = json.loads(ready_line)
    if not info.get("ready"):
        proc.terminate()
        return None
    _TTS_WORKER_PROC = proc
    return proc


def transcribe_audio(wav_bytes: bytes) -> Optional[str]:
    """Transcribe recorded command WAV locally on GPU using faster-whisper."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        wav_path = Path(tmp.name)

    try:
        with _TTS_WORKER_LOCK:
            proc = _ensure_tts_worker()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            req = {
                "transcribe": str(wav_path),
                "prompt": config.WHISPER_PROMPT,
            }
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            resp_line = proc.stdout.readline().strip()
            if not resp_line:
                return None
            resp = json.loads(resp_line)
            if not resp.get("ok"):
                return None
            return (resp.get("text") or "").strip()
    except Exception:
        return None
    finally:
        wav_path.unlink(missing_ok=True)


def _play_audio_file(path: Path) -> None:
    """Decode any audio file via ffmpeg and play via PipeWire pw-play --raw."""
    ffmpeg = subprocess.Popen(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-f",
            "s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    pw_play = subprocess.Popen(
        ["pw-play", "--raw", "--rate=24000", "--channels=1", "--format=s16", "-"],
        stdin=ffmpeg.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert ffmpeg.stdout is not None
    ffmpeg.stdout.close()
    pw_play.wait(timeout=60)
    ffmpeg.wait(timeout=5)


def warmup_tts_async() -> None:
    """Pre-load the GPU Chatterbox worker and speaker embeddings in the background."""
    def _warm():
        has_any = any(
            p.get("ref_wav") and Path(p["ref_wav"]).exists()
            for p in config.PERSONAS.values()
        )
        if not has_any:
            return
        with _TTS_WORKER_LOCK:
            proc = _ensure_tts_worker()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return
            voices = [
                {"ref_wav": str(p["ref_wav"]), "exaggeration": p.get("exaggeration", 0.55)}
                for p in config.PERSONAS.values()
                if p.get("ref_wav") and Path(p["ref_wav"]).exists()
            ]
            try:
                proc.stdin.write(json.dumps({"warmup": True, "voices": voices}) + "\n")
                proc.stdin.flush()
                proc.stdout.readline()
            except Exception:
                pass

    threading.Thread(target=_warm, daemon=True).start()


def _split_sentences(text: str) -> list[str]:
    import re
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    return parts or [text]


def _speak_cloned(text: str, persona_cfg: dict) -> bool:
    """Synthesize speech with local GPU Chatterbox TTS (sentence-pipelined for low latency)."""
    ref_wav: Path = persona_cfg.get("ref_wav")
    if not ref_wav or not ref_wav.exists():
        return False

    sentences = _split_sentences(text)

    def _synth_one(sentence: str) -> Optional[Path]:
        with _TTS_WORKER_LOCK:
            proc = _ensure_tts_worker()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                out_wav = Path(tmp.name)
            try:
                req = {
                    "text": sentence,
                    "ref_wav": str(ref_wav),
                    "out_wav": str(out_wav),
                    "exaggeration": persona_cfg.get("exaggeration", 0.55),
                    "cfg_weight": persona_cfg.get("cfg_weight", 0.5),
                }
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                resp_line = proc.stdout.readline().strip()
                if not resp_line or not json.loads(resp_line).get("ok"):
                    out_wav.unlink(missing_ok=True)
                    return None
                return out_wav
            except Exception:
                out_wav.unlink(missing_ok=True)
                return None

    # Generate first sentence right away, then pipeline generation of sentence N+1 while N plays
    play_queue: list[Optional[Path]] = []
    ready_event = threading.Event()
    done_event = threading.Event()

    def _producer():
        try:
            for s in sentences:
                wav_path = _synth_one(s)
                play_queue.append(wav_path)
                ready_event.set()
        finally:
            done_event.set()
            ready_event.set()

    prod = threading.Thread(target=_producer, daemon=True)
    prod.start()

    idx = 0
    played_any = False
    while True:
        while idx >= len(play_queue) and not done_event.is_set():
            ready_event.wait(timeout=0.05)
            ready_event.clear()
        if idx >= len(play_queue):
            break
        wav_path = play_queue[idx]
        idx += 1
        if wav_path is None:
            continue
        try:
            _play_audio_file(wav_path)
            played_any = True
        finally:
            wav_path.unlink(missing_ok=True)

    prod.join(timeout=5)
    return played_any


def _generate_tone_pcm(notes: list[tuple[float, float]], volume: float = 0.25) -> bytes:
    """Generate a short multi-note chime as raw 24kHz mono s16le PCM bytes."""
    rate = 24000
    frames = bytearray()
    for freq, dur in notes:
        n_samples = int(rate * dur)
        for i in range(n_samples):
            t = i / rate
            # Smooth fade-in and fade-out envelope to avoid clicks
            env = 1.0
            fade = int(rate * 0.015)
            if i < fade:
                env = i / max(fade, 1)
            elif i > n_samples - fade:
                env = (n_samples - i) / max(fade, 1)
            sample = math.sin(2.0 * math.pi * freq * t) * volume * env
            frames.extend(struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767)))
    return bytes(frames)


_CHIME_CACHE: dict[str, bytes] = {}


def play_chime(kind: str = "wake", blocking: bool = False) -> None:
    """Play a subtle chime via PipeWire (pw-play --raw)."""
    if kind not in _CHIME_CACHE:
        if kind == "wake":
            _CHIME_CACHE[kind] = _generate_tone_pcm([(587.33, 0.08), (880.0, 0.11)])
        elif kind == "done":
            _CHIME_CACHE[kind] = _generate_tone_pcm([(659.25, 0.08), (523.25, 0.10)])
        elif kind == "timer":
            _CHIME_CACHE[kind] = _generate_tone_pcm(
                [(880.0, 0.12), (0.0, 0.06), (880.0, 0.12), (0.0, 0.06), (1174.66, 0.22)],
                volume=0.35,
            )
        else:
            _CHIME_CACHE[kind] = _generate_tone_pcm([(330.0, 0.12), (261.63, 0.15)])

    pcm_data = _CHIME_CACHE[kind]
    try:
        proc = subprocess.Popen(
            ["pw-play", "--raw", "--rate=24000", "--channels=1", "--format=s16", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if blocking:
            proc.communicate(pcm_data, timeout=3)
        else:
            assert proc.stdin is not None
            proc.stdin.write(pcm_data)
            proc.stdin.close()
    except Exception:
        pass


def _rms_16bit(pcm: bytes) -> float:
    count = len(pcm) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", pcm)
    mean_sq = sum(s * s for s in samples) / count
    return math.sqrt(mean_sq)


def start_mic_stream() -> subprocess.Popen:
    """Open a continuous 16kHz mono 16-bit raw PCM PipeWire mic stream."""
    cmd = [
        "pw-record",
        "--raw",
        f"--rate={config.SAMPLE_RATE}",
        "--channels=1",
        "--format=s16",
    ]
    if config.MIC_TARGET:
        cmd.extend(["--target", config.MIC_TARGET])
    cmd.append("-")
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def record_command(
    proc: subprocess.Popen,
    chunk_bytes: int = 3200,
    ambient_rms: float = 0.0,
    pre_pcm: bytes = b"",
) -> bytes:
    """
    Record speech from an already-open pw-record stream until silence is detected.
    Prepends pre_pcm so words spoken immediately after the wake word are never clipped.
    """
    assert proc.stdout is not None
    threshold = max(float(config.SILENCE_THRESHOLD), ambient_rms * 1.65)
    frames = bytearray(pre_pcm)
    start_time = time.monotonic()
    last_speech_time = start_time
    heard_speech = False

    while True:
        chunk = proc.stdout.read(chunk_bytes)
        if not chunk:
            break
        frames.extend(chunk)
        now = time.monotonic()
        elapsed = now - start_time
        rms = _rms_16bit(chunk)

        if rms >= threshold:
            heard_speech = True
            last_speech_time = now

        if heard_speech and (now - last_speech_time) >= config.SILENCE_DURATION:
            break
        if not heard_speech and elapsed >= config.INITIAL_WAIT_SECONDS:
            break
        if elapsed >= config.MAX_RECORD_SECONDS:
            break

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(config.SAMPLE_RATE)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def record_while_held(
    proc: subprocess.Popen,
    release_event: threading.Event,
    chunk_bytes: int = 1600,
    max_seconds: float = 15.0,
) -> bytes:
    """
    Push-to-talk recording: captures mic audio while a button is held down and
    stops immediately when release_event is set (chunk_bytes=1600 is 0.05s).
    """
    assert proc.stdout is not None
    frames = bytearray()
    start_time = time.monotonic()

    while not release_event.is_set():
        chunk = proc.stdout.read(chunk_bytes)
        if not chunk:
            break
        frames.extend(chunk)
        if (time.monotonic() - start_time) >= max_seconds:
            break

    # Grab one tiny 0.1s tail so the last syllable isn't clipped on release
    for _ in range(2):
        tail = proc.stdout.read(chunk_bytes)
        if tail:
            frames.extend(tail)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(config.SAMPLE_RATE)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


async def _synthesize_edge_tts(
    text: str, out_path: Path, voice: str, rate: str = "+0%", pitch: str = "+0Hz"
) -> None:
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
    await communicate.save(str(out_path))


def speak(text: str, persona: str = "akari") -> None:
    """Speak text aloud using local voice cloning if ref_wav exists, else edge-tts."""
    cleaned = text.replace("*", "").replace("`", "").replace("#", "").strip()
    if not cleaned:
        return

    p = config.PERSONAS.get(persona, config.PERSONAS["akari"])

    # 1. Try local GPU voice cloning (Chatterbox TTS) if voices/<character>.wav exists
    if _speak_cloned(cleaned, p):
        return

    # 2. Fallback to edge-tts neural voice
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        mp3_path = Path(tmp.name)

    try:
        asyncio.run(
            _synthesize_edge_tts(
                cleaned,
                mp3_path,
                voice=p["voice"],
                rate=p["rate"],
                pitch=p["pitch"],
            )
        )
        _play_audio_file(mp3_path)
    except Exception:
        # Offline fallback
        subprocess.run(
            ["espeak-ng", cleaned],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    finally:
        mp3_path.unlink(missing_ok=True)


def notify(title: str, body: str = "") -> None:
    """Show a desktop notification on Bazzite."""
    try:
        subprocess.run(
            ["notify-send", "-a", "Hey Akari", "-t", "3000", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass
