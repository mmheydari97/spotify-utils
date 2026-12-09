"""Spotify Authorization Code + PKCE flow (no client secret needed)."""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"


class AuthError(Exception):
    pass


@dataclass
class PkcePair:
    verifier: str
    challenge: str


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: float

    @property
    def expired(self) -> bool:
        return time.time() >= self.expires_at - 60  # refresh a minute early


def new_pkce() -> PkcePair:
    verifier = secrets.token_urlsafe(64)[:128]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    return PkcePair(verifier, challenge)


def new_state() -> str:
    return secrets.token_urlsafe(16)


def authorize_url(client_id: str, redirect_uri: str, scopes: str, challenge: str, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "scope": scopes,
        "state": state,
    })


def _token_set(data: dict, previous_refresh: str | None = None) -> TokenSet:
    return TokenSet(
        access_token=data["access_token"],
        # Spotify may omit refresh_token on refresh; keep the old one then.
        refresh_token=data.get("refresh_token") or previous_refresh,
        expires_at=time.time() + int(data.get("expires_in", 3600)),
    )


async def _post_token(client: httpx.AsyncClient, form: dict) -> dict:
    resp = await client.post(
        TOKEN_URL, data=form, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    if resp.is_error:
        raise AuthError(f"Token request failed: {resp.status_code} {resp.text}")
    return resp.json()


async def exchange_code(
    client: httpx.AsyncClient, client_id: str, redirect_uri: str, code: str, verifier: str
) -> TokenSet:
    data = await _post_token(client, {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    })
    return _token_set(data)


async def refresh(client: httpx.AsyncClient, client_id: str, tokens: TokenSet) -> TokenSet:
    if not tokens.refresh_token:
        raise AuthError("Session expired; please log in again.")
    data = await _post_token(client, {
        "grant_type": "refresh_token",
        "refresh_token": tokens.refresh_token,
        "client_id": client_id,
    })
    return _token_set(data, tokens.refresh_token)
