import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from spotify_utils.api.main import app
from spotify_utils.core import auth, exporter
from spotify_utils.core.spotify_api import API

from conftest import PID


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def wait_for(client: TestClient, job_id: str) -> dict:
    deadline = time.time() + 5
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def login(client: TestClient) -> str:
    tokens = auth.TokenSet("access", "refresh", time.time() + 3600)
    return client.app.state.sessions.create(tokens)


def test_health(client):
    assert client.get("/health").json()["ok"] is True


@respx.mock
def test_export_job_without_login(client, sample_embed):
    respx.get(exporter.EMBED_URL.format(id=PID)).mock(
        return_value=httpx.Response(200, text=sample_embed)
    )
    job = client.post("/jobs/export", json={"url": f"https://open.spotify.com/playlist/{PID}"}).json()
    job = wait_for(client, job["id"])
    assert job["status"] == "done", job
    assert [s["state"] for s in job["steps"]] == ["done", "skipped", "done", "done"]
    assert job["result"]["playlist"]["name"] == "Tabarnak"
    assert len(job["result"]["playlist"]["tracks"]) == 2
    assert job["result"]["total_ms"] == 212653 + 238955


def test_export_job_bad_url(client):
    job = client.post("/jobs/export", json={"url": "not a playlist"}).json()
    job = wait_for(client, job["id"])
    assert job["status"] == "error"
    assert job["steps"][0]["state"] == "error"


@respx.mock
def test_export_falls_back_to_embed_when_api_forbids(client, sample_embed):
    sid = login(client)
    respx.get(f"{API}/playlists/{PID}").mock(return_value=httpx.Response(403))
    respx.get(exporter.EMBED_URL.format(id=PID)).mock(
        return_value=httpx.Response(200, text=sample_embed)
    )
    job = client.post("/jobs/export", json={"url": PID, "sid": sid}).json()
    job = wait_for(client, job["id"])
    assert job["status"] == "done", job
    assert [s["state"] for s in job["steps"]] == ["done", "skipped", "done", "done"]


def test_import_requires_login(client):
    r = client.post("/jobs/import", json={"playlist": {"tracks": []}, "sid": "nope"})
    assert r.status_code == 401


@respx.mock
def test_import_job(client):
    sid = login(client)
    respx.post(f"{API}/me/playlists").mock(return_value=httpx.Response(201, json={
        "id": "p1", "name": "Copy", "external_urls": {"spotify": "https://open.spotify.com/playlist/p1"},
    }))
    add = respx.post(f"{API}/playlists/p1/items").mock(
        return_value=httpx.Response(201, json={"snapshot_id": "s"})
    )
    tracks = [{"uri": f"spotify:track:{i}"} for i in range(150)]
    r = client.post("/jobs/import", json={"playlist": {"name": "Orig", "tracks": tracks},
                                          "sid": sid, "name": "Copy"})
    job = wait_for(client, r.json()["id"])
    assert job["status"] == "done", job
    assert job["progress"] == {"done": 150, "total": 150}
    assert job["result"]["url"].endswith("/p1")
    assert add.call_count == 2


def test_callback_rejects_unknown_state(client):
    r = client.get("/auth/callback", params={"state": "x", "code": "y"}, follow_redirects=False)
    assert r.status_code == 307
    assert "auth_error" in r.headers["location"]
