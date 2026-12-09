"""In-memory login sessions. Fine for a local, single-user app; lost on restart."""

import secrets
import time

import httpx

from spotify_utils.core import auth

PENDING_LOGIN_TTL = 600  # seconds a user has to finish the Spotify consent screen


class UnknownSession(Exception):
    pass


class SessionStore:
    def __init__(self) -> None:
        self._pending: dict[str, tuple[str, float]] = {}  # state -> (pkce verifier, created)
        self._tokens: dict[str, auth.TokenSet] = {}  # sid -> tokens

    def begin_login(self) -> tuple[str, auth.PkcePair]:
        self._prune()
        state = auth.new_state()
        pkce = auth.new_pkce()
        self._pending[state] = (pkce.verifier, time.time())
        return state, pkce

    def take_verifier(self, state: str) -> str | None:
        self._prune()
        entry = self._pending.pop(state, None)
        return entry[0] if entry else None

    def create(self, tokens: auth.TokenSet) -> str:
        sid = secrets.token_urlsafe(24)
        self._tokens[sid] = tokens
        return sid

    def drop(self, sid: str) -> None:
        self._tokens.pop(sid, None)

    def has(self, sid: str | None) -> bool:
        return bool(sid) and sid in self._tokens

    async def access_token(self, sid: str, client: httpx.AsyncClient, client_id: str) -> str:
        """Return a valid access token, refreshing it if it has expired."""
        tokens = self._tokens.get(sid)
        if tokens is None:
            raise UnknownSession(sid)
        if tokens.expired:
            try:
                tokens = await auth.refresh(client, client_id, tokens)
            except auth.AuthError:
                self.drop(sid)
                raise
            self._tokens[sid] = tokens
        return tokens.access_token

    def _prune(self) -> None:
        cutoff = time.time() - PENDING_LOGIN_TTL
        for state in [s for s, (_, t) in self._pending.items() if t < cutoff]:
            del self._pending[state]
