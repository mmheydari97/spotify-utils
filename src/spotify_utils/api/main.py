"""FastAPI backend: Spotify login, and export/import jobs the UI polls."""

from contextlib import asynccontextmanager
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from spotify_utils.api.jobs import JobManager, JobRun
from spotify_utils.api.sessions import SessionStore, UnknownSession
from spotify_utils.config import Settings, get_settings
from spotify_utils.core import auth, exporter, spotify_api
from spotify_utils.models import Job, Playlist, StepState


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=30)
    app.state.jobs = JobManager()
    app.state.sessions = SessionStore()
    yield
    await app.state.jobs.shutdown()
    await app.state.http.aclose()


app = FastAPI(title="spotify-utils", version="0.1.0", lifespan=lifespan)


def http(request: Request) -> httpx.AsyncClient:
    return request.app.state.http


def jobs(request: Request) -> JobManager:
    return request.app.state.jobs


def sessions(request: Request) -> SessionStore:
    return request.app.state.sessions


def _frontend_redirect(settings: Settings, **params: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.frontend_url}/?{urlencode(params)}")


# ---------- health ----------

@app.get("/health")
async def health(settings: Settings = Depends(get_settings)) -> dict:
    return {"ok": True, "spotify_client_id_set": bool(settings.spotify_client_id)}


# ---------- auth ----------

@app.get("/auth/login")
async def login(
    settings: Settings = Depends(get_settings), store: SessionStore = Depends(sessions)
) -> RedirectResponse:
    try:
        client_id = settings.require_client_id()
    except RuntimeError as e:
        raise HTTPException(500, str(e)) from e
    state, pkce = store.begin_login()
    url = auth.authorize_url(
        client_id, settings.spotify_redirect_uri, settings.spotify_scopes, pkce.challenge, state
    )
    return RedirectResponse(url)


@app.get("/auth/callback")
async def callback(
    state: str = "",
    code: str | None = None,
    error: str | None = None,
    settings: Settings = Depends(get_settings),
    store: SessionStore = Depends(sessions),
    client: httpx.AsyncClient = Depends(http),
) -> RedirectResponse:
    verifier = store.take_verifier(state)
    if error:
        return _frontend_redirect(settings, auth_error=error)
    if not verifier or not code:
        return _frontend_redirect(settings, auth_error="state mismatch or missing code")
    try:
        tokens = await auth.exchange_code(
            client, settings.require_client_id(), settings.spotify_redirect_uri, code, verifier
        )
    except auth.AuthError as e:
        return _frontend_redirect(settings, auth_error=str(e))
    return _frontend_redirect(settings, sid=store.create(tokens))


async def _token(sid: str, store: SessionStore, client: httpx.AsyncClient, settings: Settings) -> str:
    try:
        return await store.access_token(sid, client, settings.require_client_id())
    except (UnknownSession, auth.AuthError) as e:
        raise HTTPException(401, "Not logged in (or the session expired).") from e


@app.get("/auth/me")
async def me(
    sid: str,
    settings: Settings = Depends(get_settings),
    store: SessionStore = Depends(sessions),
    client: httpx.AsyncClient = Depends(http),
) -> dict:
    token = await _token(sid, store, client, settings)
    user = await spotify_api.current_user(client, token)
    return {"id": user.get("id"), "display_name": user.get("display_name") or user.get("id")}


class LogoutRequest(BaseModel):
    sid: str


@app.post("/auth/logout")
async def logout(body: LogoutRequest, store: SessionStore = Depends(sessions)) -> dict:
    store.drop(body.sid)
    return {"ok": True}


# ---------- jobs ----------

class ExportRequest(BaseModel):
    url: str
    sid: str | None = None


EXPORT_STEPS = [
    "Read playlist link",
    "Fetch from Spotify Web API",
    "Fetch public embed page",
    "Collect tracks",
]


@app.post("/jobs/export", response_model=Job)
async def start_export(
    body: ExportRequest,
    settings: Settings = Depends(get_settings),
    manager: JobManager = Depends(jobs),
    store: SessionStore = Depends(sessions),
    client: httpx.AsyncClient = Depends(http),
) -> Job:
    async def run(job: JobRun) -> dict:
        async with job.step(0) as step:
            pid = exporter.playlist_id(body.url)
            step.detail = f"Playlist ID {pid}"

        playlist: Playlist | None = None
        if store.has(body.sid):
            async with job.step(1) as step:
                try:
                    token = await _token(body.sid, store, client, settings)
                    playlist = await exporter.fetch_via_api(client, token, pid)
                    step.detail = f"{len(playlist.tracks)} tracks"
                except HTTPException:
                    step.state = StepState.skipped
                    step.detail = "Login expired; using the public embed page"
                except spotify_api.SpotifyError as e:
                    if e.status not in (401, 403, 404):
                        raise
                    step.state = StepState.skipped
                    step.detail = f"Not available through the API ({e.status}); using the embed page"
        else:
            job.skip(1, "Not logged in; using the public embed page")

        if playlist is None:
            async with job.step(2) as step:
                html = await exporter.fetch_embed_html(client, pid)
                playlist = exporter.parse_embed(html)
                step.detail = f"{len(playlist.tracks)} tracks"
        else:
            job.skip(2, "Not needed")

        async with job.step(3) as step:
            if not playlist.tracks:
                raise exporter.ExportError("The playlist has no tracks that can be exported.")
            total_ms = sum(t.duration_ms or 0 for t in playlist.tracks)
            step.detail = f"'{playlist.name}': {len(playlist.tracks)} tracks"
        capped = playlist.source == "embed" and len(playlist.tracks) >= exporter.EMBED_TRACK_CAP
        return {"playlist": playlist.model_dump(), "total_ms": total_ms, "maybe_truncated": capped}

    return manager.start("export", EXPORT_STEPS, run)


class ImportRequest(BaseModel):
    playlist: Playlist
    sid: str
    name: str | None = None
    public: bool = False


IMPORT_STEPS = ["Check tracks", "Check Spotify login", "Create playlist", "Add tracks"]


@app.post("/jobs/import", response_model=Job)
async def start_import(
    body: ImportRequest,
    settings: Settings = Depends(get_settings),
    manager: JobManager = Depends(jobs),
    store: SessionStore = Depends(sessions),
    client: httpx.AsyncClient = Depends(http),
) -> Job:
    if not store.has(body.sid):
        raise HTTPException(401, "Log in with Spotify first.")

    async def run(job: JobRun) -> dict:
        async with job.step(0) as step:
            uris = [t.uri for t in body.playlist.tracks if t.uri]
            if not uris:
                raise ValueError("No track URIs to add.")
            name = body.name or body.playlist.name or "Imported playlist"
            step.detail = f"{len(uris)} tracks"
            job.progress(0, len(uris))

        async with job.step(1):
            token = await _token(body.sid, store, client, settings)

        async with job.step(2) as step:
            created = await spotify_api.create_playlist(
                client, token, name, body.playlist.description, body.public
            )
            step.detail = f"'{created.get('name', name)}'"

        async with job.step(3) as step:
            def report(done: int, total: int) -> None:
                job.progress(done, total)
                step.detail = f"{done}/{total}"

            await spotify_api.add_all_items(client, token, created["id"], uris, report)

        return {
            "id": created["id"],
            "name": created.get("name", name),
            "url": created.get("external_urls", {}).get("spotify"),
            "added": len(uris),
        }

    return manager.start("import", IMPORT_STEPS, run)


@app.get("/jobs/{job_id}", response_model=Job)
async def get_job(job_id: str, manager: JobManager = Depends(jobs)) -> Job:
    job = manager.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job")
    return job
