#!/usr/bin/env python3
"""One-time interactive Spotify Premium authentication helper for Hey Akari."""
import sys

import spotipy
from spotipy.oauth2 import SpotifyOAuth

import config
from tools import SPOTIFY_SCOPES


def main() -> None:
    if not config.SPOTIFY_CLIENT_ID or not config.SPOTIFY_CLIENT_SECRET:
        print(
            f"Error: Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET in {config.BASE_DIR / '.env'} first.",
            file=sys.stderr,
        )
        sys.exit(1)

    auth_manager = SpotifyOAuth(
        client_id=config.SPOTIFY_CLIENT_ID,
        client_secret=config.SPOTIFY_CLIENT_SECRET,
        redirect_uri=config.SPOTIFY_REDIRECT_URI,
        scope=SPOTIFY_SCOPES,
        cache_path=config.SPOTIFY_CACHE_PATH,
        open_browser=True,
    )
    sp = spotipy.Spotify(auth_manager=auth_manager)
    me = sp.current_user()
    print(f"Authenticated Spotify as: {me.get('display_name')} ({me.get('id')})")
    devices = sp.devices().get("devices", [])
    if devices:
        print("Detected Spotify devices:")
        for d in devices:
            print(f"  - {d['name']} ({d['type']}, active={d['is_active']})")
    else:
        print("No active Spotify devices right now — open Spotify on your PC before using voice playback.")


if __name__ == "__main__":
    main()
