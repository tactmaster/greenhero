"""Auth0 token management for Green Hero (device flow + refresh token)."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import aiohttp

from .const import (
    AUTH0_AUDIENCE,
    AUTH0_CLIENT_ID,
    AUTH0_DEVICE_CODE_URL,
    AUTH0_SCOPE,
    AUTH0_TOKEN_URL,
)


class AuthError(Exception):
    """Authentication failure: the login was rejected and must be redone."""


class AuthUnavailable(Exception):
    """Auth0 could not be reached or is overloaded; retry later."""


async def _async_token_request(
    session: aiohttp.ClientSession, what: str, data: dict[str, str]
) -> dict:
    """POST to Auth0's token endpoint and sort failures into rejected
    (AuthError: log in again) and unavailable (AuthUnavailable: retry)."""
    async with session.post(AUTH0_TOKEN_URL, data=data) as resp:
        # Rate limits and server errors say nothing about the login, so
        # they must not send the user to reauth. Nor does a page that isn't
        # Auth0's JSON, e.g. a proxy's or firewall's error page.
        if resp.status == 429 or resp.status >= 500:
            raise AuthUnavailable(f"{what} failed: {resp.status}")
        try:
            body = await resp.json(content_type=None)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise AuthUnavailable(f"{what} failed: {resp.status}, no JSON in reply")
        if resp.status != 200:
            raise AuthError(f"{what} failed: {resp.status} {body}")
        return body


@dataclass
class TokenStore:
    """Holds the current access token and refreshes it when stale."""

    refresh_token: str
    client_id: str = AUTH0_CLIENT_ID
    access_token: str | None = None
    expires_at: float = 0.0
    _session: aiohttp.ClientSession | None = field(default=None, repr=False)
    # The 5-minute and live coordinators share this store and can ask for a
    # token at the same moment. Auth0 rotates refresh tokens, so two parallel
    # refreshes would spend the same refresh token twice (reuse detection can
    # revoke the whole token family). Only one refresh runs at a time.
    _lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, repr=False, compare=False
    )

    # Called with (old, new) as soon as Auth0 replaces the refresh token. The
    # old one is spent by then, so the new one has to be saved right away.
    on_rotate: Callable[[str, str], None] | None = field(
        default=None, repr=False, compare=False
    )

    def set_session(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    async def async_get_token(self) -> str:
        """Return a valid access token, refreshing if needed (60s skew)."""
        if self.access_token and time.time() < self.expires_at - 60:
            return self.access_token
        async with self._lock:
            # Another caller may have refreshed while we waited.
            if self.access_token and time.time() < self.expires_at - 60:
                return self.access_token
            return await self._async_refresh()

    def invalidate(self, access_token: str) -> None:
        """Drop an access token the API refused, unless it's already replaced."""
        if self.access_token == access_token:
            self.expires_at = 0.0

    async def _async_refresh(self) -> str:
        assert self._session is not None
        body = await _async_token_request(self._session, "token refresh", {
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": self.refresh_token,
        })
        self.access_token = body["access_token"]
        self.expires_at = time.time() + int(body.get("expires_in", 86400))
        # Auth0 refresh-token rotation: store the new refresh token if returned.
        old, new = self.refresh_token, body.get("refresh_token")
        if new and new != old:
            self.refresh_token = new
            if self.on_rotate is not None:
                self.on_rotate(old, new)
        return self.access_token


async def async_request_device_code(session: aiohttp.ClientSession) -> dict:
    """Start the device authorization flow."""
    data = {"client_id": AUTH0_CLIENT_ID, "scope": AUTH0_SCOPE}
    if AUTH0_AUDIENCE:
        data["audience"] = AUTH0_AUDIENCE
    async with session.post(AUTH0_DEVICE_CODE_URL, data=data) as resp:
        body = await resp.json()
        if resp.status != 200:
            raise AuthError(f"device code request failed: {resp.status} {body}")
        return body


async def async_poll_device_token(
    session: aiohttp.ClientSession, device_code: str
) -> dict | None:
    """Poll once for the device token. Returns token dict, or None if pending."""
    async with session.post(
        AUTH0_TOKEN_URL,
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
            "client_id": AUTH0_CLIENT_ID,
        },
    ) as resp:
        body = await resp.json()
        if resp.status == 200:
            return body
        if body.get("error") in ("authorization_pending", "slow_down"):
            return None
        raise AuthError(f"device token error: {body.get('error')} {body}")


# --- Authorization Code + PKCE (browser login that gives HA its own token family) ---
import base64 as _b64
import hashlib as _hashlib
import secrets as _secrets
from urllib.parse import urlencode as _urlencode

from .const import AUTH0_DOMAIN, AUTH0_REDIRECT_URI


def generate_pkce() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) for PKCE S256."""
    verifier = _b64.urlsafe_b64encode(_secrets.token_bytes(32)).rstrip(b"=").decode()
    digest = _hashlib.sha256(verifier.encode()).digest()
    challenge = _b64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def generate_state() -> str:
    return _secrets.token_urlsafe(24)


def build_authorize_url(
    code_challenge: str, state: str, *, silent: bool = False
) -> str:
    """Build the Auth0 /authorize URL for the manual browser login.

    response_mode=web_message makes Auth0 answer with a small HTML page on
    login.greenhero.com that embeds the code (meant for postMessage to an
    app.greenhero.com opener; with no opener it just sits there). Any redirect
    to app.greenhero.com instead loads the Green Hero SPA, which navigates away
    and loses our code before the user can copy it.

    silent=True adds prompt=none: if the browser already has a Green Hero
    session the response page comes back immediately, so opening it with a
    `view-source:` prefix shows the code as plain, copyable text.
    """
    params = {
        "client_id": AUTH0_CLIENT_ID,
        "response_type": "code",
        "response_mode": "web_message",
        "redirect_uri": AUTH0_REDIRECT_URI,
        "scope": AUTH0_SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if silent:
        params["prompt"] = "none"
    return f"{AUTH0_DOMAIN}/authorize?{_urlencode(params)}"


async def async_exchange_code(
    session: aiohttp.ClientSession, code: str, code_verifier: str
) -> dict:
    """Exchange an authorization code for tokens (incl. a fresh refresh token)."""
    return await _async_token_request(session, "code exchange", {
        "grant_type": "authorization_code",
        "client_id": AUTH0_CLIENT_ID,
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": AUTH0_REDIRECT_URI,
    })
