import json

import pytest

PID = "37i9dQZF1DXcBWIGoYBM5M"


def embed_html(name: str, tracks: list[dict]) -> str:
    data = {"props": {"pageProps": {"state": {"data": {"entity": {"name": name, "trackList": tracks}}}}}}
    return (
        "<html><head></head><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        "</body></html>"
    )


EMBED_TRACKS = [
    {"uri": "spotify:track:1", "title": "Emmenez-moi", "subtitle": "Charles Aznavour",
     "duration": 212653, "entityType": "track"},
    {"uri": "spotify:track:2", "title": "Caméléon", "subtitle": "GIMS", "duration": 238955},
    {"uri": "spotify:episode:9", "title": "A podcast", "subtitle": "Someone", "entityType": "episode"},
]


@pytest.fixture(autouse=True)
def test_settings(monkeypatch):
    """Isolate tests from the developer's real .env."""
    from spotify_utils.config import get_settings

    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "test-client-id")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def sample_embed() -> str:
    return embed_html("Tabarnak", EMBED_TRACKS)
