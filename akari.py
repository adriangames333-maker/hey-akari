#!/usr/bin/env python3
import argparse
import collections
import glob
import json
import queue
import signal
import struct
import sys
import threading
import time
from typing import Optional

from google import genai
from google.genai import types
from vosk import KaldiRecognizer, Model, SetLogLevel

import audio
import config
import tools

BASE_RULES = """Rules:
- Keep replies concise and natural for speech (1 to 3 short sentences, no markdown, no bullet points, no asterisks, no URLs) by default — EXCEPT when the user explicitly asks for a longer response (like multiple paragraphs, a story, or a detailed explanation), in which case deliver the full response right away instead of just saying you will!
- For normal conversation, chatting, jokes, compliments, playful roasts, or lighthearted friend banter (like teasing Adrian's friends with harmless slang/jokes), DO NOT call any tools and don't lecture or refuse — just play along in character!
- ONLY call web_search when the user asks a factual question, game/mod question (like Minecraft), weather, or something you need to look up.
- ONLY call play_spotify when the user EXPLICITLY asks to play music, a song, an artist, an album, a playlist, or mentions "Spotify" / "play" / "put on" music. NEVER call play_spotify for casual chat!
- ONLY call control_media when the user explicitly asks to pause, resume, skip, or go to the previous track.
- ONLY call set_volume when the user explicitly asks to change volume or mute.
- ONLY call set_timer when the user explicitly asks to set a timer.
- If the audio contains only silence, background noise, or just the wake word "Hey Akari" or "Hey Goku" with no actual request, reply with exactly: SILENT
"""


def _match_wake_word(text: str) -> Optional[tuple[str, str]]:
    """Return (persona, matched_phrase) if text matches Akari or Goku wake words."""
    lowered = f" {text.lower().strip()} "
    for phrase in config.GOKU_WAKE_WORDS:
        if f" {phrase} " in lowered:
            return ("goku", phrase)
    for phrase in config.AKARI_WAKE_WORDS:
        if f" {phrase} " in lowered:
            return ("akari", phrase)
    return None


def _ask_gemini(wav_bytes: bytes, persona: str = "akari") -> str:
    if not config.GEMINI_API_KEY:
        return "My Gemini API key is not set yet. Add GEMINI_API_KEY to your hey-akari dot env file."

    p = config.PERSONAS.get(persona, config.PERSONAS["akari"])
    persona_name = p["name"]
    system_instruction = (
        f"{p['style']}\n"
        f"The user's name is {config.USER_NAME}. Use their name naturally when it fits.\n"
        "The user often talks about Minecraft (including modded Minecraft), "
        "Spotify music/anime artists (like Creepy Nuts, LiSA, etc.), and PC controls.\n\n"
        f"{BASE_RULES}"
    )

    # Prefer local GPU Whisper transcription for much higher speech accuracy
    transcript = audio.transcribe_audio(wav_bytes)
    if transcript is not None:
        print(f"[{persona_name}] Heard (Whisper): {transcript!r}", flush=True)
        if not transcript:
            return "SILENT"
        parts: list = [
            f"User voice command (transcribed by Whisper; ignore any leading wake word like 'Hey Akari' or 'Hey Goku'): {transcript}"
        ]
    else:
        parts = [
            types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
            "Carefully listen to the user's speech and respond or call the appropriate tool.",
        ]

    client = genai.Client(
        api_key=config.GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=12_000),
    )

    models_to_try = [config.GEMINI_MODEL] + [
        m for m in config.GEMINI_FALLBACK_MODELS if m != config.GEMINI_MODEL
    ]
    last_err = None
    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=parts,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    tools=tools.ALL_TOOLS,
                    temperature=0.5,
                ),
            )
            return (response.text or "").strip()
        except Exception as exc:
            last_err = exc
            if "503" in str(exc) or "UNAVAILABLE" in str(exc) or "429" in str(exc):
                continue
            raise
    raise last_err  # type: ignore[misc]


def run_single_test() -> None:
    print("[Akari] Test mode: speak your command now...")
    audio.play_chime("wake", blocking=False)
    mic = audio.start_mic_stream()
    try:
        wav_bytes = audio.record_command(mic)
    finally:
        mic.terminate()

    audio.play_chime("done", blocking=False)
    print("[Akari] Sending audio to Gemini...")
    reply = _ask_gemini(wav_bytes)
    print(f"[Akari] Reply: {reply}")
    if reply and reply.upper() != "SILENT":
        audio.speak(reply)


def run_mic_debug() -> None:
    if not config.VOSK_MODEL_PATH.exists():
        print(f"Vosk model not found at {config.VOSK_MODEL_PATH}", file=sys.stderr)
        sys.exit(1)

    SetLogLevel(-1)
    model = Model(str(config.VOSK_MODEL_PATH))
    rec = KaldiRecognizer(model, config.SAMPLE_RATE)
    mic = audio.start_mic_stream()
    print("[Akari] Mic debug mode. Say 'Hey Akari' to see what Vosk hears. Ctrl+C to quit.", flush=True)
    print(f"[Akari] Active wake phrases: {config.WAKE_WORDS}", flush=True)
    last_partial = ""
    chunks_read = 0
    try:
        assert mic.stdout is not None
        while True:
            data = mic.stdout.read(3200)
            if not data:
                err = mic.stderr.read().decode(errors="ignore").strip() if mic.stderr else ""
                print(f"[Akari] Mic stream ended. stderr={err!r}", file=sys.stderr, flush=True)
                break
            chunks_read += 1
            if chunks_read == 10:
                rms = audio._rms_16bit(data)
                print(f"[Akari] Mic stream active! Sample RMS={rms:.0f} (speak to test)", flush=True)
            if rec.AcceptWaveform(data):
                text = json.loads(rec.Result()).get("text", "")
                if text:
                    hit = _match_wake_word(text)
                    print(f"[FINAL]   '{text}'" + (f"  <-- MATCHED '{hit}'" if hit else ""), flush=True)
                last_partial = ""
            else:
                partial = json.loads(rec.PartialResult()).get("partial", "")
                if partial and partial != last_partial:
                    last_partial = partial
                    hit = _match_wake_word(partial)
                    print(f"[PARTIAL] '{partial}'" + (f"  <-- MATCHED '{hit}'" if hit else ""), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        mic.terminate()


def _start_ptt_listeners(ptt_queue: "queue.Queue[tuple[str, threading.Event]]") -> None:
    """Listen to SayoDevice O3C (evdev) for press-and-hold F18 (Akari) / F19 (Goku)."""
    paths = sorted(glob.glob(config.PTT_DEVICE_GLOB))
    if not paths:
        print(f"[PTT] No devices matched {config.PTT_DEVICE_GLOB}", flush=True)
        return

    ev_struct = struct.Struct("llHHI")  # 64-bit Linux struct input_event (24 bytes)
    ev_size = ev_struct.size
    key_map = {
        config.PTT_AKARI_KEY: "akari",
        config.PTT_GOKU_KEY: "goku",
    }

    def _watch(dev_path: str) -> None:
        active_releases: dict[int, threading.Event] = {}
        try:
            with open(dev_path, "rb") as f:
                print(
                    f"[PTT] Listening on {dev_path} (Akari=key {config.PTT_AKARI_KEY}, Goku=key {config.PTT_GOKU_KEY})",
                    flush=True,
                )
                while True:
                    raw = f.read(ev_size)
                    if len(raw) < ev_size:
                        break
                    _sec, _usec, ev_type, code, value = ev_struct.unpack(raw)
                    if ev_type != 1 or code not in key_map:
                        continue
                    if value == 1:  # key down
                        if code not in active_releases:
                            rel = threading.Event()
                            active_releases[code] = rel
                            ptt_queue.put((key_map[code], rel))
                    elif value == 0:  # key up
                        rel = active_releases.pop(code, None)
                        if rel is not None:
                            rel.set()
        except PermissionError:
            print(
                f"[PTT] Permission denied reading {dev_path}. Run: sudo usermod -aG input $USER (then re-login)",
                file=sys.stderr,
                flush=True,
            )
        except Exception as exc:
            print(f"[PTT] Watcher stopped on {dev_path}: {exc}", file=sys.stderr, flush=True)

    for p in paths:
        threading.Thread(target=_watch, args=(p,), daemon=True).start()


def run_daemon() -> None:
    if not config.VOSK_MODEL_PATH.exists():
        print(f"Vosk model not found at {config.VOSK_MODEL_PATH}", file=sys.stderr)
        sys.exit(1)

    SetLogLevel(-1)
    print(f"[Akari] Loading Vosk model from {config.VOSK_MODEL_PATH}...", flush=True)
    model = Model(str(config.VOSK_MODEL_PATH))
    rec = KaldiRecognizer(model, config.SAMPLE_RATE)

    mic = audio.start_mic_stream()
    stop_flag = False

    def _handle_stop(_signum, _frame):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    print("[Akari] Ready! Say 'Hey Akari' followed by your request.", flush=True)
    audio.warmup_tts_async()
    ptt_queue: "queue.Queue[tuple[str, threading.Event]]" = queue.Queue()
    _start_ptt_listeners(ptt_queue)
    audio.notify("Hey Akari", "Listening for 'Hey Akari' or SayoDevice PTT...")

    # Keep a 0.6s rolling ring buffer so fast one-shot sentences never clip the first words
    pre_buffer: collections.deque[bytes] = collections.deque(maxlen=6)
    ambient_rms_samples: collections.deque[float] = collections.deque(maxlen=30)
    last_trigger = 0.0

    def _handle_reply(persona: str, wav_bytes: bytes) -> None:
        nonlocal mic
        persona_name = config.PERSONAS[persona]["name"]
        audio.play_chime("done", blocking=False)
        try:
            reply = _ask_gemini(wav_bytes, persona=persona)
            print(f"[{persona_name}] Reply: {reply}", flush=True)
            if reply and reply.upper() != "SILENT":
                audio.notify(persona_name, reply[:140])
                audio.speak(reply, persona=persona)
        except Exception as exc:
            print(f"[{persona_name}] Error: {exc}", file=sys.stderr, flush=True)
            audio.play_chime("error", blocking=False)
            audio.speak("Sorry, I ran into an error.", persona=persona)

        rec.Reset()
        pre_buffer.clear()
        mic.terminate()
        try:
            mic.wait(timeout=2)
        except Exception:
            mic.kill()
        mic = audio.start_mic_stream()

    try:
        assert mic.stdout is not None
        while not stop_flag:
            # Check SayoDevice push-to-talk first (instant press-and-hold)
            try:
                ptt_persona, release_ev = ptt_queue.get_nowait()
                persona_name = config.PERSONAS[ptt_persona]["name"]
                print(f"[{persona_name}] Push-to-talk held (SayoDevice)", flush=True)
                audio.play_chime("wake", blocking=False)
                audio.notify(f"Hey {persona_name}", "Listening (hold button)...")
                wav_bytes = audio.record_while_held(mic, release_ev)
                _handle_reply(ptt_persona, wav_bytes)
                assert mic.stdout is not None
                continue
            except queue.Empty:
                pass

            data = mic.stdout.read(3200)  # 0.1s at 16kHz s16 mono
            if not data:
                time.sleep(0.2)
                mic = audio.start_mic_stream()
                assert mic.stdout is not None
                continue

            pre_buffer.append(data)
            ambient_rms_samples.append(audio._rms_16bit(data))

            if rec.AcceptWaveform(data):
                heard = json.loads(rec.Result()).get("text", "")
            else:
                heard = json.loads(rec.PartialResult()).get("partial", "")

            if not heard:
                continue

            matched = _match_wake_word(heard)
            now = time.monotonic()
            if matched and (now - last_trigger) > 2.5:
                persona, phrase = matched
                persona_name = config.PERSONAS[persona]["name"]
                last_trigger = now

                # Use lower-quartile RMS as ambient floor so the wake word itself doesn't skew it
                sorted_rms = sorted(ambient_rms_samples)
                ambient_floor = sorted_rms[len(sorted_rms) // 4] if sorted_rms else 0.0

                print(
                    f"[{persona_name}] Wake word triggered ('{phrase}' in '{heard}', floor={ambient_floor:.0f})",
                    flush=True,
                )
                audio.play_chime("wake", blocking=False)
                audio.notify(f"Hey {persona_name}", "Listening...")

                wav_bytes = audio.record_command(
                    mic, ambient_rms=ambient_floor, pre_pcm=b"".join(pre_buffer)
                )
                _handle_reply(persona, wav_bytes)
                assert mic.stdout is not None
    finally:
        mic.terminate()
        print("[Akari] Stopped.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hey Akari - Linux Voice Assistant")
    parser.add_argument("--test", action="store_true", help="Record one command immediately (skip wake word)")
    parser.add_argument("--mic-test", action="store_true", help="Print live Vosk transcriptions to tune wake word")
    args = parser.parse_args()

    if args.test:
        run_single_test()
    elif args.mic_test:
        run_mic_debug()
    else:
        run_daemon()


if __name__ == "__main__":
    main()
