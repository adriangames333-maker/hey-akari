import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
GEMINI_FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.1-flash-lite",
    ).split(",")
    if m.strip()
]

# Separate wake word lists so Akari and Shiori each get their own voice & persona
AKARI_WAKE_WORDS = [
    w.strip().lower()
    for w in os.getenv(
        "AKARI_WAKE_WORDS",
        "hey akari,hey a curry,hey carry,hey carrie,hey kari,"
        "hey akira,hey corey,hey curry,hey khari,hey gauri,akari,"
        "hi corey,hi carrie,hi carry,hi kari,hi curry,hi akari",
    ).split(",")
    if w.strip()
]

GOKU_WAKE_WORDS = [
    w.strip().lower()
    for w in os.getenv(
        "GOKU_WAKE_WORDS",
        "hey goku,hi goku,hey go coo,hi go coo,hey go ku,hey coco,hey go crew,goku",
    ).split(",")
    if w.strip()
]

WAKE_WORDS = AKARI_WAKE_WORDS + GOKU_WAKE_WORDS

VOSK_MODEL_PATH = Path(
    os.getenv("VOSK_MODEL_PATH", str(BASE_DIR / "models" / "vosk-model-small-en-us-0.15"))
)

USER_NAME = os.getenv("USER_NAME", "Friend").strip()
WHISPER_PROMPT = os.getenv(
    "WHISPER_PROMPT",
    f"{USER_NAME}, Akari, Goku, Minecraft, Spotify.",
).strip()
TTS_VOICE = os.getenv("TTS_VOICE", "en-US-AvaNeural").strip()
TTS_PYTHON = BASE_DIR / ".venv-tts" / "bin" / "python"
TTS_WORKER = BASE_DIR / "tts_worker.py"
VOICES_DIR = BASE_DIR / "voices"

PERSONAS = {
    "akari": {
        "name": "Akari",
        "voice": os.getenv("AKARI_TTS_VOICE", "en-US-JennyNeural").strip(),
        "rate": os.getenv("AKARI_TTS_RATE", "+6%").strip(),
        "pitch": os.getenv("AKARI_TTS_PITCH", "+6Hz").strip(),
        "ref_wav": VOICES_DIR / "akari.wav",
        "exaggeration": float(os.getenv("AKARI_EXAGGERATION", "0.65")),
        "cfg_weight": float(os.getenv("AKARI_CFG_WEIGHT", "0.5")),
        "style": (
            "You are Akari Watanabe (energetic, confident, slightly teasing and playful, "
            "warm once she helps). Stay super helpful and accurate, with just a light touch "
            "of Akari's lively personality."
        ),
    },
    "goku": {
        "name": "Goku",
        "voice": os.getenv("GOKU_TTS_VOICE", "en-US-GuyNeural").strip(),
        "rate": os.getenv("GOKU_TTS_RATE", "+4%").strip(),
        "pitch": os.getenv("GOKU_TTS_PITCH", "+0Hz").strip(),
        "ref_wav": VOICES_DIR / "goku.wav",
        "exaggeration": float(os.getenv("GOKU_EXAGGERATION", "0.7")),
        "cfg_weight": float(os.getenv("GOKU_CFG_WEIGHT", "0.5")),
        "style": (
            "You are Son Goku from Dragon Ball (upbeat, enthusiastic, friendly, goofy, "
            "loves training, fighting strong opponents, and eating lots of food). "
            "Stay helpful and accurate, with Goku's classic energetic personality."
        ),
    },
}

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
SPOTIFY_REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback").strip()
SPOTIFY_CACHE_PATH = str(BASE_DIR / ".spotify_cache")

SAMPLE_RATE = 16000
MIC_TARGET = os.getenv("MIC_TARGET", "").strip()
SILENCE_THRESHOLD = int(os.getenv("SILENCE_THRESHOLD", "500"))
SILENCE_DURATION = float(os.getenv("SILENCE_DURATION", "1.1"))
INITIAL_WAIT_SECONDS = float(os.getenv("INITIAL_WAIT_SECONDS", "3.5"))
MAX_RECORD_SECONDS = float(os.getenv("MAX_RECORD_SECONDS", "8.0"))

# Push-to-Talk (SayoDevice O3C / Linux evdev): KEY_F18=188 (Akari), KEY_F19=189 (Goku)
PTT_DEVICE_GLOB = os.getenv("PTT_DEVICE_GLOB", "/dev/input/by-id/*SayoDevice*event-kbd").strip()
PTT_AKARI_KEY = int(os.getenv("PTT_AKARI_KEY", "188"))
PTT_GOKU_KEY = int(os.getenv("PTT_GOKU_KEY", "189"))
