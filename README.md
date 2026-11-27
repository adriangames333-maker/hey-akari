# Hey Akari — Personal Linux Voice Assistant

A fast, customizable Linux desktop voice assistant (built for PipeWire / Bazzite / Fedora / Arch / Ubuntu) with:

- **Always-on local wake word** (`"Hey Akari"` / `"Hey Goku"`, or customize to any characters you want) via lightweight offline Vosk
- **Optional Push-to-Talk** via Linux `evdev` (works globally even in fullscreen games — great with a SayoDevice O3C or macro pad!)
- **Local GPU Speech-to-Text** (`faster-whisper` `large-v3-turbo`, ~60ms on RTX GPUs) with automatic fallback to Gemini audio
- **Local GPU Voice Cloning** (`Chatterbox TTS` — drop in any 6–12 second `.wav` clip to clone any character's voice!) with automatic `edge-tts` fallback
- **Gemini AI + Built-in Tools:**
  - Live web search (DuckDuckGo Lite — free, no extra API key)
  - **Spotify Premium** playback (`"play [song/artist/playlist] on Spotify"`)
  - Media controls (play/pause/skip via MPRIS & Spotify)
  - PipeWire volume & mute (`wpctl`)
  - Countdown timers with spoken & desktop notifications

---

## Requirements

- Linux with **PipeWire** (`pw-record`, `pw-play`, `wpctl`), `ffmpeg`, `notify-send`
- Python 3.10+ (and **Python 3.11 + NVIDIA GPU** if you want local Chatterbox voice cloning + Whisper)
- Free **Gemini API key** from https://aistudio.google.com/apikey
- *(Optional)* **Spotify Premium** + free app from https://developer.spotify.com/dashboard for `"play <song> on Spotify"`

---

## Quick Install

```bash
git clone https://github.com/adriangames333-maker/hey-akari.git
cd hey-akari
chmod +x install.sh
./install.sh
```

Then:
1. Open `.env` and paste your `GEMINI_API_KEY` (and change `USER_NAME=` to your name).
2. *(Optional)* To enable **"play [song/artist] on Spotify"**:
   - Create a free app at https://developer.spotify.com/dashboard
   - Add Redirect URI: `http://127.0.0.1:8888/callback` and check **Web API**
   - Paste `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` into `.env`
   - Run once:
     ```bash
     .venv/bin/python spotify_auth.py
     ```
3. Start & auto-start on login:
   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now hey-akari.service
   ```

---

## Custom Character Voices (GPU Voice Cloning)

Drop any clean **6–12 second** speaking clip (minimal background music) into `voices/` using `prep_voice.py`:

```bash
.venv/bin/python prep_voice.py akari /path/to/clip.mp4 --start 00:05 --duration 10
.venv/bin/python prep_voice.py goku /path/to/clip.mp3 --start 00:01 --duration 7
```

That creates `voices/akari.wav` and `voices/goku.wav` — as soon as they exist, the assistant automatically switches from `edge-tts` to your cloned voices on GPU!

You can edit character names, personalities, and wake words in `config.py`.

---

## Optional: Macro Pad / SayoDevice Push-to-Talk

By default, holding **`F18`** triggers Akari and holding **`F19`** triggers Goku on any matching `/dev/input/by-id/*SayoDevice*event-kbd` device (configurable via `PTT_DEVICE_GLOB`, `PTT_AKARI_KEY`, `PTT_GOKU_KEY` in `.env`).

Grant read permission once:
```bash
sudo usermod -aG input $USER
```
Then log out and log back in.

---

## Troubleshooting & Debug Commands

- **Test mic & wake-word recognition:**
  ```bash
  .venv/bin/python akari.py --mic-test
  ```
- **View live logs:**
  ```bash
  journalctl --user -u hey-akari.service -f
  ```
- **Pick a specific mic:** run `pactl list short sources` and paste your mic name into `MIC_TARGET=` in `.env`.
