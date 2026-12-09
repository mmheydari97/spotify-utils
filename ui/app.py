"""Streamlit front end for spotify-utils. Run: streamlit run ui/app.py"""

import json
import time

import httpx
import pandas as pd
import streamlit as st

from spotify_utils.config import get_settings
from spotify_utils.models import Playlist

POLL_INTERVAL = 0.4
STEP_ICONS = {"pending": "⚪", "running": "⏳", "done": "✅", "error": "❌", "skipped": "⏭️"}

settings = get_settings()
API = settings.api_url.rstrip("/")

st.set_page_config(page_title="Spotify Utils", page_icon="🎧", layout="wide")


# ---------- API helpers ----------

def api_get(path: str, **params) -> httpx.Response:
    return httpx.get(f"{API}{path}", params=params, timeout=30)


def api_post(path: str, body: dict) -> httpx.Response:
    return httpx.post(f"{API}{path}", json=body, timeout=30)


def error_text(resp: httpx.Response) -> str:
    try:
        return resp.json().get("detail") or resp.text
    except ValueError:
        return resp.text


def fmt_ms(ms: int | None) -> str:
    if not ms:
        return ""
    s = ms // 1000
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def render_steps(job: dict) -> str:
    lines = []
    for step in job["steps"]:
        detail = f" — {step['detail']}" if step["detail"] else ""
        lines.append(f"{STEP_ICONS.get(step['state'], '•')} **{step['label']}**{detail}")
    return "\n\n".join(lines)


def run_job(path: str, body: dict, title: str, show_progress: bool = False) -> dict | None:
    """Start a job and show its steps live until it finishes. Returns the finished job."""
    resp = api_post(path, body)
    if resp.is_error:
        st.error(error_text(resp))
        return None
    job = resp.json()
    with st.status(title, expanded=True) as status:
        steps_box = st.empty()
        bar = st.progress(0.0) if show_progress else None
        while True:
            steps_box.markdown(render_steps(job))
            prog = job["progress"]
            if bar is not None and prog["total"]:
                bar.progress(prog["done"] / prog["total"], text=f"{prog['done']}/{prog['total']} tracks")
            if job["status"] in ("done", "error"):
                break
            time.sleep(POLL_INTERVAL)
            job = api_get(f"/jobs/{job['id']}").json()
        if job["status"] == "done":
            status.update(label=f"{title}: done", state="complete", expanded=False)
        else:
            status.update(label=f"{title}: failed", state="error", expanded=True)
            st.error(job["error"])
    return job


# ---------- backend check & session ----------

try:
    health = api_get("/health").json()
except httpx.HTTPError:
    st.error(
        f"Can't reach the API at {API}. Start it with:\n\n"
        "`uv run uvicorn spotify_utils.api.main:app --port 8000`"
    )
    st.stop()

if err := st.query_params.get("auth_error"):
    st.error(f"Spotify login failed: {err}")
    del st.query_params["auth_error"]

# The session id stays in the URL so a page refresh keeps you logged in.
sid = st.query_params.get("sid")
user = None
if sid:
    r = api_get("/auth/me", sid=sid)
    if r.is_success:
        user = r.json()
    else:
        del st.query_params["sid"]
        sid = None


# ---------- sidebar ----------

with st.sidebar:
    st.header("🎧 Spotify Utils")
    if user:
        st.success(f"Logged in as **{user['display_name']}**")
        if st.button("Log out"):
            api_post("/auth/logout", {"sid": sid})
            del st.query_params["sid"]
            st.rerun()
    elif not health.get("spotify_client_id_set"):
        st.warning("SPOTIFY_CLIENT_ID is not set in .env, so login is disabled. Export still works.")
    else:
        st.markdown(
            f'<a href="{API}/auth/login" target="_self" style="display:inline-block;padding:0.5em 1em;'
            'background:#1DB954;color:white;border-radius:2em;text-decoration:none;font-weight:600">'
            "Log in with Spotify</a>",
            unsafe_allow_html=True,
        )
        st.caption("Optional for export (lifts the ~100 track cap). Required to clone.")
    st.divider()
    st.caption("1. **Export** a public playlist to JSON.\n\n2. **Clone** it into your account.")


# ---------- main ----------

st.title("Spotify playlist export & clone")
tab_export, tab_clone = st.tabs(["① Export", "② Clone to my Spotify"])

with tab_export:
    with st.form("export"):
        url = st.text_input(
            "Playlist link", placeholder="https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
        )
        submitted = st.form_submit_button("Fetch playlist", type="primary")
    if submitted and url.strip():
        job = run_job("/jobs/export", {"url": url, "sid": sid}, "Fetching playlist")
        if job and job["status"] == "done":
            st.session_state["export_result"] = job["result"]

    result = st.session_state.get("export_result")
    if result:
        pl = Playlist.model_validate(result["playlist"])
        st.subheader(pl.name or "Untitled playlist")
        c1, c2, c3 = st.columns(3)
        c1.metric("Tracks", len(pl.tracks))
        c2.metric("Total length", fmt_ms(result["total_ms"]))
        c3.metric("Source", "Web API" if pl.source == "api" else "Public embed page")
        if result.get("maybe_truncated"):
            st.warning(
                "The public embed page may stop near 100 tracks. "
                "Log in with Spotify and fetch again to get the full list."
            )
        st.dataframe(
            pd.DataFrame(
                [
                    {"#": i, "Title": t.name, "Artists": t.artists,
                     "Duration": fmt_ms(t.duration_ms), "URI": t.uri}
                    for i, t in enumerate(pl.tracks, 1)
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        st.download_button(
            "⬇️ Download JSON",
            data=json.dumps(pl.model_dump(exclude_none=True), indent=2, ensure_ascii=False),
            file_name=f"{(pl.name or 'playlist').strip().replace('/', '_')}.json",
            mime="application/json",
        )

with tab_clone:
    exported = st.session_state.get("export_result")
    options = (["Playlist fetched in Export"] if exported else []) + ["Upload a JSON file"]
    choice = st.radio("Source", options, horizontal=True)

    source: Playlist | None = None
    if choice == "Upload a JSON file":
        upload = st.file_uploader("Playlist JSON", type="json")
        if upload is not None:
            try:
                source = Playlist.model_validate_json(upload.getvalue())
            except ValueError as e:
                st.error(f"That file isn't a playlist JSON: {e}")
    else:
        source = Playlist.model_validate(exported["playlist"])

    if source:
        st.info(f"**{source.name or 'Untitled'}**: {len(source.tracks)} tracks")
        name = st.text_input("New playlist name", value=source.name or "Imported playlist")
        public = st.toggle("Public playlist", value=False)
        if not user:
            st.warning("Log in with Spotify (sidebar) to create the playlist.")
        if st.button("Create on my Spotify", type="primary", disabled=not user):
            job = run_job(
                "/jobs/import",
                {"playlist": source.model_dump(), "sid": sid, "name": name, "public": public},
                "Creating playlist",
                show_progress=True,
            )
            if job and job["status"] == "done":
                res = job["result"]
                st.success(f"Created **{res['name']}** with {res['added']} tracks.")
                if res.get("url"):
                    st.link_button("Open in Spotify", res["url"])
