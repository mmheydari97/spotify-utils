import httpx
import pytest
import respx

from spotify_utils.core import exporter, spotify_api
from spotify_utils.core.spotify_api import API

from conftest import PID


@pytest.mark.parametrize("text", [
    f"https://open.spotify.com/playlist/{PID}?si=abc",
    f"https://open.spotify.com/intl-fr/playlist/{PID}",
    f"spotify:playlist:{PID}",
    PID,
])
def test_playlist_id(text):
    assert exporter.playlist_id(text) == PID


def test_playlist_id_rejects_junk():
    with pytest.raises(exporter.ExportError):
        exporter.playlist_id("https://example.com/hello")


def test_parse_embed_skips_non_tracks(sample_embed):
    pl = exporter.parse_embed(sample_embed)
    assert pl.name == "Tabarnak"
    assert pl.source == "embed"
    assert [t.uri for t in pl.tracks] == ["spotify:track:1", "spotify:track:2"]
    assert pl.tracks[0].artists == "Charles Aznavour"
    assert pl.tracks[0].duration_ms == 212653


def test_parse_embed_without_data():
    with pytest.raises(exporter.ExportError):
        exporter.parse_embed("<html></html>")


@respx.mock
async def test_embed_404_is_friendly():
    respx.get(exporter.EMBED_URL.format(id=PID)).mock(return_value=httpx.Response(404))
    async with httpx.AsyncClient() as c:
        with pytest.raises(exporter.ExportError, match="public"):
            await exporter.fetch_via_embed(c, PID)


@respx.mock
async def test_api_retries_on_429(monkeypatch):
    monkeypatch.setattr(spotify_api.asyncio, "sleep", lambda s: _noop())
    route = respx.get(f"{API}/me").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(200, json={"id": "me"}),
    ])
    async with httpx.AsyncClient() as c:
        assert (await spotify_api.current_user(c, "t"))["id"] == "me"
    assert route.call_count == 2


async def _noop():
    return None


@respx.mock
async def test_create_playlist_falls_back_to_user_endpoint():
    respx.post(f"{API}/me/playlists").mock(return_value=httpx.Response(404))
    respx.get(f"{API}/me").mock(return_value=httpx.Response(200, json={"id": "u1"}))
    respx.post(f"{API}/users/u1/playlists").mock(
        return_value=httpx.Response(201, json={"id": "p1"})
    )
    async with httpx.AsyncClient() as c:
        assert (await spotify_api.create_playlist(c, "t", "n", "", False))["id"] == "p1"


@respx.mock
async def test_add_all_items_batches_by_100():
    route = respx.post(f"{API}/playlists/p1/items").mock(
        return_value=httpx.Response(201, json={"snapshot_id": "s"})
    )
    seen = []
    async with httpx.AsyncClient() as c:
        await spotify_api.add_all_items(
            c, "t", "p1", [f"spotify:track:{i}" for i in range(250)],
            lambda d, t: seen.append((d, t)),
        )
    assert route.call_count == 3
    assert seen == [(100, 250), (200, 250), (250, 250)]


@respx.mock
async def test_fetch_via_api_paginates():
    respx.get(f"{API}/playlists/{PID}").mock(
        return_value=httpx.Response(200, json={"name": "Big", "description": None})
    )
    page2 = "https://api.spotify.com/v1/playlists/x/items?offset=50"
    respx.get(f"{API}/playlists/{PID}/items").mock(return_value=httpx.Response(200, json={
        "items": [{"item": {"type": "track", "uri": "spotify:track:a", "name": "A",
                            "artists": [{"name": "X"}, {"name": "Y"}], "duration_ms": 1}}],
        "next": page2,
    }))
    respx.get(page2).mock(return_value=httpx.Response(200, json={
        "items": [
            {"track": {"type": "track", "uri": "spotify:track:b", "name": "B", "artists": []}},
            {"track": {"type": "track", "uri": "spotify:local:z", "is_local": True}},
            {"track": None},
        ],
        "next": None,
    }))
    async with httpx.AsyncClient() as c:
        pl = await exporter.fetch_via_api(c, "t", PID)
    assert pl.source == "api"
    assert [t.uri for t in pl.tracks] == ["spotify:track:a", "spotify:track:b"]
    assert pl.tracks[0].artists == "X, Y"
