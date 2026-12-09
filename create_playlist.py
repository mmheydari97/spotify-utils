#!/usr/bin/env python3
"""Create a Spotify playlist on your account from playlist.json.

Uses the Authorization Code + PKCE flow, so no client secret is needed.
Standard library only — no pip install required.

Setup (one time):
  Copy .env.example to .env and set SPOTIFY_CLIENT_ID.
  In https://developer.spotify.com/dashboard -> your app -> Settings,
  add this exact Redirect URI:  http://127.0.0.1:8888/callback

Usage:
  python3 create_playlist.py                 # uses playlist.json
  python3 create_playlist.py other.json --public
"""

import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser



def load_env(path=".env"):
    """Minimal .env loader (KEY=VALUE lines); real env vars take precedence."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env()
CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID")
if not CLIENT_ID:
    sys.exit("Missing SPOTIFY_CLIENT_ID. Copy .env.example to .env and fill it in.")
REDIRECT_PORT = 8888
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
SCOPES = "playlist-modify-private playlist-modify-public"
API = "https://api.spotify.com/v1"


# ---------- Auth (PKCE) ----------

def get_access_token() -> str:
    verifier = secrets.token_urlsafe(64)[:128]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            result.update(urllib.parse.parse_qs(parsed.query))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h2>Done - you can close this tab and go back to the terminal.</h2>")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()

    auth_url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "scope": SCOPES,
        "state": state,
    })
    print("Opening browser to log in to Spotify...")
    print(f"If it doesn't open, visit:\n  {auth_url}\n")
    webbrowser.open(auth_url)

    thread.join(timeout=300)
    server.server_close()

    if "error" in result:
        sys.exit(f"Authorization failed: {result['error'][0]}")
    if result.get("state", [None])[0] != state or "code" not in result:
        sys.exit("Authorization failed: no code received (or state mismatch).")

    body = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": result["code"][0],
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
        "code_verifier": verifier,
    }).encode()
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.load(resp)["access_token"]
    except urllib.error.HTTPError as e:
        sys.exit(f"Token exchange failed: {e.code} {e.read().decode()}")


# ---------- API helper ----------

class SpotifyError(Exception):
    def __init__(self, status, body):
        super().__init__(f"{status}: {body}")
        self.status = status


def api(token, method, path, payload=None):
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode() if payload is not None else None
    for _ in range(5):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 429:  # rate limited
                wait = int(e.headers.get("Retry-After", "2"))
                print(f"  Rate limited, waiting {wait}s...")
                time.sleep(wait)
                continue
            raise SpotifyError(e.code, e.read().decode())
    raise SpotifyError(429, "Too many retries")


def create_playlist(token, name, description, public):
    payload = {"name": name, "description": description, "public": public}
    try:
        return api(token, "POST", "/me/playlists", payload)
    except SpotifyError as e:
        if e.status not in (404, 405):
            raise
    # Fallback to the older endpoint
    user_id = api(token, "GET", "/me")["id"]
    return api(token, "POST", f"/users/{urllib.parse.quote(user_id)}/playlists", payload)


def add_items(token, playlist_id, uris):
    try:
        return api(token, "POST", f"/playlists/{playlist_id}/items", {"uris": uris})
    except SpotifyError as e:
        if e.status not in (404, 405):
            raise
    return api(token, "POST", f"/playlists/{playlist_id}/tracks", {"uris": uris})


# ---------- Main ----------

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", default="playlist.json")
    parser.add_argument("--name", help="Override the playlist name from the JSON")
    parser.add_argument("--public", action="store_true", help="Make the playlist public (default: private)")
    args = parser.parse_args()

    with open(args.file, encoding="utf-8") as f:
        data = json.load(f)

    name = args.name or data.get("name") or "Imported playlist"
    uris = [t["uri"] for t in data.get("tracks", []) if t.get("uri")]
    if not uris:
        sys.exit(f"No track URIs found in {args.file}")
    print(f"Playlist '{name}': {len(uris)} tracks")

    token = get_access_token()

    playlist = create_playlist(token, name, data.get("description", ""), args.public)
    print(f"Created playlist: {playlist['external_urls']['spotify']}")

    for i in range(0, len(uris), 100):  # API limit: 100 per request
        chunk = uris[i:i + 100]
        add_items(token, playlist["id"], chunk)
        print(f"  Added {i + len(chunk)}/{len(uris)}")

    print("All done!")


if __name__ == "__main__":
    main()
