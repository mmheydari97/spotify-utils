"""Read a public playlist's tracks.

Two sources:
* the public embed page (open.spotify.com/embed/playlist/<id>): no login needed,
  but Spotify may cap it at around 100 tracks;
* the Web API, when a user token is available: paginated and complete.
"""

import json
import re

import httpx

from spotify_utils.core.spotify_api import SpotifyError, api
from spotify_utils.models import Playlist, Track

EMBED_URL = "https://open.spotify.com/embed/playlist/{id}"
EMBED_TRACK_CAP = 100
_ID_RE = re.compile(r"playlist[/:]([A-Za-z0-9]+)")
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9]{10,}$")
_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


class ExportError(Exception):
    pass


def playlist_id(url_or_id: str) -> str:
    """Accept a playlist URL, a spotify:playlist: URI, or a bare ID."""
    text = url_or_id.strip()
    if m := _ID_RE.search(text):
        return m.group(1)
    if _BARE_ID_RE.match(text):
        return text
    raise ExportError("That doesn't look like a Spotify playlist URL or ID.")


async def fetch_embed_html(client: httpx.AsyncClient, pid: str) -> str:
    resp = await client.get(
        EMBED_URL.format(id=pid), headers={"User-Agent": "Mozilla/5.0"}, timeout=30
    )
    if resp.status_code == 404:
        raise ExportError("Playlist not found (is it public?)")
    if resp.is_error:
        raise ExportError(f"Spotify returned HTTP {resp.status_code} for the embed page.")
    return resp.text


def parse_embed(html: str) -> Playlist:
    m = _NEXT_DATA_RE.search(html)
    if not m:
        raise ExportError(
            "Could not find playlist data in the embed page (Spotify may have changed it)."
        )
    try:
        entity = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError) as e:
        raise ExportError(f"Unexpected embed page structure: {e}") from e
    tracks = [
        Track(
            uri=t["uri"],
            name=t.get("title", ""),
            artists=t.get("subtitle", ""),
            duration_ms=t.get("duration"),
        )
        for t in entity.get("trackList", [])
        if t.get("entityType", "track") == "track" and t.get("uri")
    ]
    return Playlist(name=entity.get("name") or entity.get("title"), tracks=tracks, source="embed")


async def fetch_via_embed(client: httpx.AsyncClient, pid: str) -> Playlist:
    return parse_embed(await fetch_embed_html(client, pid))


def _track_from_api_item(item: dict) -> Track | None:
    # Newer responses use "item", older ones "track".
    t = item.get("item") or item.get("track")
    if not t or t.get("type", "track") != "track" or not t.get("uri") or t.get("is_local"):
        return None
    return Track(
        uri=t["uri"],
        name=t.get("name", ""),
        artists=", ".join(a.get("name", "") for a in t.get("artists", [])),
        duration_ms=t.get("duration_ms"),
    )


async def fetch_via_api(client: httpx.AsyncClient, token: str, pid: str) -> Playlist:
    """Read the full playlist with the Web API, following pagination."""
    meta = await api(client, token, "GET", f"/playlists/{pid}", params={"fields": "name,description"})
    tracks: list[Track] = []
    try:
        page = await api(client, token, "GET", f"/playlists/{pid}/items", params={"limit": 50})
    except SpotifyError as e:
        if e.status not in (404, 405):
            raise
        page = await api(client, token, "GET", f"/playlists/{pid}/tracks", params={"limit": 50})
    while page:
        tracks.extend(t for item in page.get("items", []) if (t := _track_from_api_item(item)))
        nxt = page.get("next")
        page = await api(client, token, "GET", nxt) if nxt else None
    return Playlist(
        name=meta.get("name"),
        description=meta.get("description") or "",
        tracks=tracks,
        source="api",
    )


async def export_playlist(
    client: httpx.AsyncClient, url_or_id: str, token: str | None = None
) -> Playlist:
    """Use the Web API when logged in, falling back to the embed page."""
    pid = playlist_id(url_or_id)
    if token:
        try:
            return await fetch_via_api(client, token, pid)
        except SpotifyError as e:
            if e.status not in (401, 403, 404):
                raise
    return await fetch_via_embed(client, pid)
