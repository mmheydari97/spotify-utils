# spotify-utils

Export a public Spotify playlist to JSON, then clone it into your own account.
It has a web UI (Streamlit) backed by an API (FastAPI), plus a CLI.

## Setup

1. Install [uv](https://docs.astral.sh/uv/), then run `uv sync`.
2. Create an app at <https://developer.spotify.com/dashboard>. Under **Settings → Redirect URIs**, add both:
   - `http://127.0.0.1:8000/auth/callback` (web app)
   - `http://127.0.0.1:8888/callback` (CLI)
3. Run `cp .env.example .env` and set `SPOTIFY_CLIENT_ID`. The app uses PKCE, so it doesn't need a client secret.

## Web app

```sh
./run.sh              # starts the API and the UI, then opens http://127.0.0.1:8501
./run.sh --dev        # the API reloads when you change code
./run.sh --no-browser # doesn't open a browser tab
```

The script installs dependencies, warns if `.env` or `SPOTIFY_CLIENT_ID` is missing, and stops both processes on Ctrl+C.

Or run the two processes yourself:

```sh
uv run uvicorn spotify_utils.api.main:app --port 8000
uv run streamlit run ui/app.py --server.address 127.0.0.1
```

Open <http://127.0.0.1:8501>. Use `127.0.0.1` rather than `localhost`, because Spotify only accepts loopback redirect URIs by IP.

- **Export**: paste a playlist link. The UI shows each step and lists the tracks, and you can download them as JSON.
  Without login, it reads the public embed page, which may stop near 100 tracks.
  With login, it reads the full playlist through the Web API.
- **Clone**: create a playlist on your account from the fetched playlist or from an uploaded JSON file.

The API documentation is at <http://127.0.0.1:8000/docs>.

## CLI

```sh
uv run spotify-utils export "https://open.spotify.com/playlist/<id>" -o playlist.json [--login]
uv run spotify-utils import playlist.json [--name "New name"] [--public]
```

## JSON format

```json
{"name": "…", "tracks": [{"uri": "spotify:track:…", "name": "…", "artists": "…", "duration_ms": 123456}]}
```

## Tests

```sh
uv run pytest
```
