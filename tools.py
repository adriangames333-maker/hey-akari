import subprocess
import threading
import time
from typing import Optional

from google import genai
from google.genai import types
import spotipy
from spotipy.oauth2 import SpotifyOAuth

import audio
import config

SPOTIFY_SCOPES = (
    "user-read-playback-state "
    "user-modify-playback-state "
    "user-read-currently-playing "
    "playlist-read-private "
    "user-library-read"
)


def _get_spotify() -> Optional[spotipy.Spotify]:
    if not config.SPOTIFY_CLIENT_ID or not config.SPOTIFY_CLIENT_SECRET:
        return None
    auth_manager = SpotifyOAuth(
        client_id=config.SPOTIFY_CLIENT_ID,
        client_secret=config.SPOTIFY_CLIENT_SECRET,
        redirect_uri=config.SPOTIFY_REDIRECT_URI,
        scope=SPOTIFY_SCOPES,
        cache_path=config.SPOTIFY_CACHE_PATH,
        open_browser=False,
    )
    token_info = auth_manager.get_cached_token()
    if not token_info:
        return None
    return spotipy.Spotify(auth_manager=auth_manager)


def _pick_spotify_device(sp: spotipy.Spotify) -> Optional[str]:
    devices = sp.devices().get("devices", [])
    if not devices:
        return None
    for d in devices:
        if d.get("is_active"):
            return d["id"]
    for d in devices:
        if d.get("type", "").lower() == "computer":
            return d["id"]
    return devices[0]["id"]


def _mpris_call(method: str) -> bool:
    """Control Spotify or any MPRIS media player via gdbus (works with Flatpak Spotify too)."""
    # Find available MPRIS players on session bus
    res = subprocess.run(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            "org.freedesktop.DBus",
            "--object-path",
            "/org/freedesktop/DBus",
            "--method",
            "org.freedesktop.DBus.ListNames",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    players = []
    for token in res.stdout.replace("'", " ").replace(",", " ").split():
        if token.startswith("org.mpris.MediaPlayer2."):
            players.append(token)

    if not players:
        return False

    # Prefer Spotify if running
    players.sort(key=lambda name: (0 if "spotify" in name.lower() else 1, name))
    target = players[0]

    call = subprocess.run(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            target,
            "--object-path",
            "/org/mpris/MediaPlayer2",
            "--method",
            f"org.mpris.MediaPlayer2.Player.{method}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return call.returncode == 0


def web_search(query: str) -> str:
    """Search the web for up-to-date information, game wikis, facts, weather, or news."""
    import html
    import re
    import requests

    try:
        resp = requests.post(
            "https://lite.duckduckgo.com/lite/",
            data={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HeyAkari/1.0"},
            timeout=6,
        )
        resp.raise_for_status()
        snippets = re.findall(
            r'class=["\']result-snippet["\'][^>]*>(.*?)</td>',
            resp.text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        cleaned = []
        for s in snippets[:5]:
            text = re.sub(r"<[^>]+>", "", s)
            text = html.unescape(" ".join(text.split()))
            if text:
                cleaned.append(text)
        if cleaned:
            return "\n".join(f"- {c}" for c in cleaned)
    except Exception:
        pass

    # Fallback: ask Gemini directly without search grounding
    try:
        client = genai.Client(api_key=config.GEMINI_API_KEY)
        response = client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=f"Answer concisely and accurately: {query}",
        )
        return response.text or "No search results found."
    except Exception as exc:
        return f"Search failed: {exc}"


def play_spotify(query: str, content_type: str = "track") -> str:
    """
    ONLY call this when the user EXPLICITLY asks to play music, a song, an artist, an album,
    a playlist, or Spotify (e.g. 'play Creepy Nuts', 'put on some music', 'play something on Spotify').
    NEVER call this for normal conversation, chat, or non-music requests.
    content_type must be one of:
    - 'artist' when the user asks to play an artist/band (e.g. 'play Creepy Nuts', 'play Daft Punk')
    - 'track' when the user asks to play a specific song (e.g. 'play Bling-Bang-Bang-Born')
    - 'album' when the user asks for an album
    - 'playlist' ONLY when the user explicitly asks for a playlist
    If query is empty or generic like 'something', resumes playback or plays liked music.
    """
    sp = _get_spotify()
    if sp is None:
        return (
            "Spotify Web API is not linked yet. "
            "Run spotify_auth.py in the hey-akari folder after adding your Spotify keys to .env."
        )

    try:
        device_id = _pick_spotify_device(sp)
        if not device_id:
            # Wake up local Spotify client via MPRIS if it's idle/sleeping
            if _mpris_call("Play"):
                time.sleep(1.0)
                device_id = _pick_spotify_device(sp)
        if not device_id:
            msg = "No active Spotify device found. Open Spotify on your PC first."
            print(f"[Tool:play_spotify] {msg}", flush=True)
            return msg

        cleaned_query = (query or "").strip()
        print(f"[Tool:play_spotify] query={cleaned_query!r} type={content_type!r} device={device_id}", flush=True)
        if not cleaned_query or cleaned_query.lower() in {"something", "music", "anything"}:
            # Try resuming first; if nothing is loaded, play user's top/saved tracks
            try:
                sp.start_playback(device_id=device_id)
                return "Resumed Spotify playback."
            except Exception:
                saved = sp.current_user_saved_tracks(limit=20).get("items", [])
                uris = [item["track"]["uri"] for item in saved if item.get("track")]
                if uris:
                    sp.start_playback(device_id=device_id, uris=uris)
                    return "Playing your liked songs on Spotify."
                return "Couldn't find anything to play on Spotify."

        valid_type = content_type if content_type in {"track", "artist", "album", "playlist"} else "track"
        search_order = [valid_type] + [t for t in ("artist", "track", "playlist") if t != valid_type]
        item = None
        chosen_type = valid_type
        for t in search_order:
            results = sp.search(q=cleaned_query, type=t, limit=10)
            raw_items = results.get(f"{t}s", {}).get("items", []) or []
            items = [x for x in raw_items if x and isinstance(x, dict) and x.get("uri")]
            if items:
                item = items[0]
                chosen_type = t
                break

        if not item:
            return f"Couldn't find '{cleaned_query}' on Spotify."

        uri = item["uri"]
        name = item.get("name", cleaned_query)

        if chosen_type == "track":
            artist = item["artists"][0]["name"] if item.get("artists") else ""
            sp.start_playback(device_id=device_id, uris=[uri])
            return f"Playing {name} by {artist} on Spotify."
        else:
            sp.start_playback(device_id=device_id, context_uri=uri)
            return f"Playing {name} on Spotify."
    except Exception as exc:
        print(f"[Tool:play_spotify] ERROR: {exc}", flush=True)
        return f"Spotify error: {exc}"


def control_media(action: str) -> str:
    """
    Control media playback on the PC (Spotify or active media player).
    action must be one of: 'play', 'pause', 'toggle', 'next', 'previous', 'stop'.
    """
    action = action.lower().strip()
    mpris_map = {
        "play": "Play",
        "pause": "Pause",
        "toggle": "PlayPause",
        "next": "Next",
        "skip": "Next",
        "previous": "Previous",
        "back": "Previous",
        "stop": "Stop",
    }
    method = mpris_map.get(action)
    if not method:
        return f"Unknown media action: {action}"

    if _mpris_call(method):
        return f"Done: {action}."

    # Fallback to Spotify Web API if MPRIS isn't available
    sp = _get_spotify()
    if sp:
        try:
            if action == "play":
                sp.start_playback()
            elif action in {"pause", "stop"}:
                sp.pause_playback()
            elif action in {"next", "skip"}:
                sp.next_track()
            elif action in {"previous", "back"}:
                sp.previous_track()
            return f"Done: {action} on Spotify."
        except Exception as exc:
            return f"Media control failed: {exc}"

    return "No active media player found."


def set_volume(action: str, percent: Optional[int] = None) -> str:
    """
    Adjust PC volume via PipeWire wpctl.
    action: 'set', 'up', 'down', 'mute', 'unmute', 'toggle_mute'.
    percent: integer 0-100 when action is 'set', or delta like 10 for 'up'/'down'.
    """
    action = action.lower().strip()
    try:
        if action == "set" and percent is not None:
            clamped = max(0, min(100, int(percent)))
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped}%"], check=True)
            return f"Volume set to {clamped}%."
        elif action == "up":
            delta = int(percent) if percent is not None else 10
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{delta}%+"], check=True)
            return f"Volume raised by {delta}%."
        elif action == "down":
            delta = int(percent) if percent is not None else 10
            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{delta}%-"], check=True)
            return f"Volume lowered by {delta}%."
        elif action == "mute":
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"], check=True)
            return "Audio muted."
        elif action == "unmute":
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], check=True)
            return "Audio unmuted."
        elif action == "toggle_mute":
            subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], check=True)
            return "Toggled mute."
        return f"Unknown volume action: {action}"
    except Exception as exc:
        return f"Failed to adjust volume: {exc}"


def set_timer(seconds: int, label: str = "Timer") -> str:
    """Set a countdown timer in seconds and notify/speak when it finishes."""
    secs = max(1, int(seconds))

    def _timer_worker():
        time.sleep(secs)
        audio.play_chime("timer", blocking=True)
        audio.notify(f"Timer done: {label}", f"{secs}s timer finished.")
        audio.speak(f"Your {label} timer is done.")

    threading.Thread(target=_timer_worker, daemon=True).start()
    if secs >= 60:
        mins, rem = divmod(secs, 60)
        pretty = f"{mins} minute{'s' if mins != 1 else ''}" + (f" and {rem} seconds" if rem else "")
    else:
        pretty = f"{secs} seconds"
    return f"Set a {label} timer for {pretty}."


ALL_TOOLS = [web_search, play_spotify, control_media, set_volume, set_timer]
