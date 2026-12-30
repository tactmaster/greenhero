"""Async Green Hero API client (read-only). Mirrors the SPA's /api/v0 surface."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import aiohttp
from homeassistant.util import dt as dt_util

from .auth import TokenStore
from .const import API_BASE, OPENID_ISSUER


class GreenHeroApiError(Exception):
    """API call failed."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GreenHeroApi:
    def __init__(self, session: aiohttp.ClientSession, tokens: TokenStore) -> None:
        self._session = session
        self._tokens = tokens

    async def _get(self, path: str, *, log_path: str | None = None, **params: Any) -> Any:
        # log_path: the path as shown in errors (and so in logs), without ids.
        token = await self._tokens.async_get_token()
        try:
            return await self._get_with(token, path, log_path or path, params)
        except GreenHeroApiError as err:
            if err.status != 401:
                raise
        # The access token was refused before it expired. Try once with a new
        # one: a second 401 means the login itself is no good, and then Home
        # Assistant stops polling until the user logs in again.
        self._tokens.invalidate(token)
        token = await self._tokens.async_get_token()
        return await self._get_with(token, path, log_path or path, params)

    async def _get_with(
        self, token: str, path: str, log_path: str, params: dict[str, Any]
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {token}",
            "X-OpenID-Issuer": OPENID_ISSUER,
            "Accept": "application/json",
        }
        async with self._session.get(
            f"{API_BASE}{path}",
            params={k: v for k, v in params.items() if v is not None} or None,
            headers=headers,
        ) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise GreenHeroApiError(
                    f"{resp.status} {log_path}: {text[:300]}",
                    status=resp.status,
                )
            if "application/json" in resp.headers.get("content-type", ""):
                return await resp.json()
            return text

    async def user(self) -> dict:
        return await self._get("/v0/user")

    async def places(self) -> list[dict]:
        return await self._get("/v0/places")

    async def battery_status(self, place_id: str | None = None) -> dict:
        return await self._get("/v0/battery-status", place_id=place_id)

    async def spot_prices_day(
        self, electricity_area: str, date: str, interval: int = 15
    ) -> dict:
        """Prices for a single day (the web app calls with from_date == to_date)."""
        return await self._get(
            "/v0/spot-prices",
            electricity_area=electricity_area,
            from_date=date,
            to_date=date,
            interval=interval,
        )

    async def overview(
        self, place_id: str, mode: str = "day",
        quantity: str = "currency", timestamp: int | None = None,
    ) -> dict:
        # Like the web app: the period is picked by a Unix timestamp at local
        # noon on the selected day (seconds); lifetime sends no timestamp.
        if timestamp is None and mode != "lifetime":
            noon = dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0)
            timestamp = int(noon.timestamp())
        return await self._get(
            f"/v0/overview/{mode}",
            place_id=place_id,
            quantity=quantity,
            timestamp=timestamp,
        )

    # --- devices (inverter / Green Balance module). GET only: the device
    # command and smart-control policy endpoints change the battery and are
    # never called. ---

    async def devices(self, place_id: str) -> list[dict]:
        return await self._get("/v0/devices", place_id=place_id)

    async def device_live(self, device_id: str, place_id: str) -> dict:
        # The web app's device list calls this without `active`; Green Hero
        # refreshes the readings about once a minute either way.
        return await self._get(
            f"/v0/devices/{quote(device_id, safe='')}/live",
            log_path="/v0/devices/{id}/live", place_id=place_id,
        )

    async def device_energy(
        self, device_id: str, place_id: str, date: str, period: str = "day"
    ) -> dict:
        return await self._get(
            f"/v0/devices/{quote(device_id, safe='')}/energy",
            log_path="/v0/devices/{id}/energy",
            place_id=place_id, date=date, period=period,
        )

    async def device_settings(self, device_id: str, place_id: str) -> dict:
        """Raises GreenHeroApiError with status 409 when the provider's
        settings integration isn't enabled (the usual case)."""
        return await self._get(
            f"/v0/devices/{quote(device_id, safe='')}/settings",
            log_path="/v0/devices/{id}/settings", place_id=place_id,
        )

    async def smart_control_resources(self, place_id: str) -> dict:
        return await self._get("/v0/smart-control/resources", place_id=place_id)
