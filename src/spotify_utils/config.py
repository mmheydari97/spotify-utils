"""Settings loaded from environment variables and the project's .env file.

Real environment variables take precedence over values in .env.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # From https://developer.spotify.com/dashboard. PKCE is used, so no client secret.
    spotify_client_id: str = ""
    # Must be registered verbatim under your app's Redirect URIs.
    spotify_redirect_uri: str = "http://127.0.0.1:8000/auth/callback"
    # Port of the CLI's one-shot loopback login server (register http://127.0.0.1:<port>/callback).
    cli_redirect_port: int = 8888
    spotify_scopes: str = "playlist-modify-private playlist-modify-public"

    # Where the Streamlit UI lives (the API redirects here after login).
    frontend_url: str = "http://127.0.0.1:8501"
    # Where the Streamlit UI reaches the API.
    api_url: str = "http://127.0.0.1:8000"

    @property
    def cli_redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.cli_redirect_port}/callback"

    def require_client_id(self) -> str:
        if not self.spotify_client_id:
            raise RuntimeError(
                "Missing SPOTIFY_CLIENT_ID. Copy .env.example to .env and fill it in."
            )
        return self.spotify_client_id


@lru_cache
def get_settings() -> Settings:
    return Settings()
