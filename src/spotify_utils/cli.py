"""Command-line interface (replaces the original spotify_clone.py / create_playlist.py).

  spotify-utils export "https://open.spotify.com/playlist/<id>" [-o playlist.json] [--login]
  spotify-utils import playlist.json [--name NAME] [--public]
"""

import argparse
import asyncio
import http.server
import json
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

import httpx

from spotify_utils.config import get_settings
from spotify_utils.core import auth, exporter, spotify_api
from spotify_utils.models import Playlist

LOGIN_TIMEOUT = 300


def _wait_for_code(port: int, auth_url: str) -> dict[str, list[str]]:
    """Open the browser and catch Spotify's redirect on a one-shot loopback server."""
    result: dict[str, list[str]] = {}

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

    server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    print("Opening browser to log in to Spotify...")
    print(f"If it doesn't open, visit:\n  {auth_url}\n")
    webbrowser.open(auth_url)
    thread.join(timeout=LOGIN_TIMEOUT)
    server.server_close()
    return result


async def _login(client: httpx.AsyncClient) -> str:
    settings = get_settings()
    client_id = settings.require_client_id()
    pkce, state = auth.new_pkce(), auth.new_state()
    url = auth.authorize_url(
        client_id, settings.cli_redirect_uri, settings.spotify_scopes, pkce.challenge, state
    )
    result = await asyncio.to_thread(_wait_for_code, settings.cli_redirect_port, url)
    if "error" in result:
        sys.exit(f"Authorization failed: {result['error'][0]}")
    if result.get("state", [None])[0] != state or "code" not in result:
        sys.exit("Authorization failed: no code received (or state mismatch).")
    tokens = await auth.exchange_code(
        client, client_id, settings.cli_redirect_uri, result["code"][0], pkce.verifier
    )
    return tokens.access_token


async def _export(args: argparse.Namespace) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        token = await _login(client) if args.login else None
        playlist = await exporter.export_playlist(client, args.url, token)
    out = Path(args.output)
    out.write_text(
        json.dumps(playlist.model_dump(exclude_none=True), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Saved {len(playlist.tracks)} tracks from '{playlist.name}' to {out}")
    if playlist.source == "embed" and len(playlist.tracks) >= exporter.EMBED_TRACK_CAP:
        print("Note: the public embed page may cap playlists near 100 tracks; use --login for all of them.")


async def _import(args: argparse.Namespace) -> None:
    playlist = Playlist.model_validate_json(Path(args.file).read_text(encoding="utf-8"))
    name = args.name or playlist.name or "Imported playlist"
    uris = [t.uri for t in playlist.tracks if t.uri]
    if not uris:
        sys.exit(f"No track URIs found in {args.file}")
    print(f"Playlist '{name}': {len(uris)} tracks")

    async with httpx.AsyncClient(timeout=30) as client:
        token = await _login(client)
        created = await spotify_api.create_playlist(
            client, token, name, playlist.description, args.public
        )
        print(f"Created playlist: {created['external_urls']['spotify']}")
        await spotify_api.add_all_items(
            client, token, created["id"], uris,
            lambda done, total: print(f"  Added {done}/{total}"),
        )
    print("All done!")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="spotify-utils", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("export", help="Save a public playlist's tracks to JSON")
    p_exp.add_argument("url", help="Playlist URL, spotify:playlist: URI, or ID")
    p_exp.add_argument("-o", "--output", default="playlist.json")
    p_exp.add_argument("--login", action="store_true",
                       help="Log in and read through the Web API (no ~100-track cap)")

    p_imp = sub.add_parser("import", help="Create a playlist on your account from a JSON file")
    p_imp.add_argument("file", nargs="?", default="playlist.json")
    p_imp.add_argument("--name", help="Override the playlist name from the JSON")
    p_imp.add_argument("--public", action="store_true", help="Make the playlist public (default: private)")

    args = parser.parse_args(argv)
    try:
        asyncio.run(_export(args) if args.command == "export" else _import(args))
    except (exporter.ExportError, auth.AuthError, spotify_api.SpotifyError, RuntimeError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
