#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "==> Setting up Hey Akari in $DIR"

# 1. Core Python venv
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

# 2. Download small English Vosk wake-word model (~40 MB)
mkdir -p models voices
if [ ! -d "models/vosk-model-small-en-us-0.15" ]; then
    echo "==> Downloading Vosk wake-word model..."
    curl -L -o models/vosk-model-small-en-us-0.15.zip \
        https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
    unzip -q -o models/vosk-model-small-en-us-0.15.zip -d models
    rm -f models/vosk-model-small-en-us-0.15.zip
fi

# 3. Copy .env template if missing
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "==> Created .env from .env.example (edit it to add your GEMINI_API_KEY!)"
fi

# 4. Optional GPU voice cloning + local Whisper (requires Python 3.11 + NVIDIA GPU)
if command -v python3.11 >/dev/null 2>&1; then
    read -r -p "Install optional local GPU voice cloning (Chatterbox TTS) + Whisper STT? [y/N] " ans
    if [[ "${ans:-N}" =~ ^[Yy]$ ]]; then
        python3.11 -m venv .venv-tts
        .venv-tts/bin/pip install --upgrade pip
        .venv-tts/bin/pip install -r requirements-gpu.txt
        echo "==> GPU voice cloning + Whisper installed in .venv-tts!"
    fi
else
    echo "==> Tip: Install Python 3.11 if you want local GPU voice cloning (Chatterbox TTS) + Whisper."
fi

# 5. Install systemd user service
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/hey-akari.service" <<EOF
[Unit]
Description=Hey Akari Voice Assistant
After=pipewire.service pipewire-pulse.service wireplumber.service graphical-session.target
Wants=pipewire.service

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python $DIR/akari.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

echo ""
echo "Done! Next steps:"
echo "  1. Edit $DIR/.env and add your free GEMINI_API_KEY (and optional Spotify keys)."
echo "  2. (Optional) Link Spotify: $DIR/.venv/bin/python $DIR/spotify_auth.py"
echo "  3. Start on login: systemctl --user daemon-reload && systemctl --user enable --now hey-akari.service"
