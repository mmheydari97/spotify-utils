"""Thin async wrapper around the Spotify Web API."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import quote

import httpx

API = "https://api.spotify.com/v1"
MAX_ITEMS_PER_REQUEST = 100  # Spotify's limit for adding items in one call
MAX_RETRIES = 5

log = logging.getLogger(__name__)


class SpotifyError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"Spotify API error {status}: {body}")
        self.status = status
        self.body = body


async def api(
    client: httpx.AsyncClient,
    token: str,
    method: str,
    path: str,
    payload: dict | None = None,
    params: dict | None = None,
) -> dict:
    """Call the Web API, waiting out 429 rate limits."""
    url = path if path.startswith("http") else API + path
    for _ in range(MAX_RETRIES):
        resp = await client.request(
            method,
            url,
            json=payload,
            params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", "2"))
            log.info("Rate limited, waiting %ss", wait)
            await asyncio.sleep(wait)
            continue
        if resp.is_error:
            raise SpotifyError(resp.status_code, resp.text)
        return resp.json() if resp.content else {}
    raise SpotifyError(429, "Too many retries")


async def current_user(client: httpx.AsyncClient, token: str) -> dict:
    return await api(client, token, "GET", "/me")


async def create_playlist(
    client: httpx.AsyncClient, token: str, name: str, description: str, public: bool
) -> dict:
    payload = {"name": name, "description": description, "public": public}
    try:
        return await api(client, token, "POST", "/me/playlists", payload)
    except SpotifyError as e:
        if e.status not in (404, 405):
            raise
    # Fall back to the older endpoint.
    user_id = (await current_user(client, token))["id"]
    return await api(client, token, "POST", f"/users/{quote(user_id)}/playlists", payload)


async def add_items(client: httpx.AsyncClient, token: str, playlist_id: str, uris: list[str]) -> dict:
    try:
        return await api(client, token, "POST", f"/playlists/{playlist_id}/items", {"uris": uris})
    except SpotifyError as e:
        if e.status not in (404, 405):
            raise
    return await api(client, token, "POST", f"/playlists/{playlist_id}/tracks", {"uris": uris})


async def add_all_items(
    client: httpx.AsyncClient,
    token: str,
    playlist_id: str,
    uris: list[str],
    on_progress: Callable[[int, int], Awaitable[None] | None] | None = None,
) -> None:
    """Add every URI in batches of 100, reporting (done, total) after each batch."""
    total = len(uris)
    for i in range(0, total, MAX_ITEMS_PER_REQUEST):
        chunk = uris[i : i + MAX_ITEMS_PER_REQUEST]
        await add_items(client, token, playlist_id, chunk)
        if on_progress:
            res = on_progress(i + len(chunk), total)
            if asyncio.iscoroutine(res):
                await res
