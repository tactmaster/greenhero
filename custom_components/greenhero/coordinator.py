"""Data update coordinator for Green Hero."""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Awaitable, Mapping
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import devices
from .api import GreenHeroApi, GreenHeroApiError
from .auth import AuthError, AuthUnavailable
from .const import (
    CONF_LIVE_INTERVAL,
    DEFAULT_LIVE_INTERVAL,
    DEVICES_INTERVAL,
    DOMAIN,
    ENERGY_DAY_LAG,
    ENERGY_INTERVAL,
    SETTINGS_INTERVAL,
    SMART_CONTROL_INTERVAL,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

# Errors from the device endpoints that must never fail the whole update.
_SOFT_ERRORS = (GreenHeroApiError, aiohttp.ClientError, TimeoutError, ValueError)
# Keys _update_devices always sets; on their own they don't make a good update.
_DEVICE_KEYS = {"devices", "smart_control", "device_energy", "device_settings"}


def _raise_if_login_rejected(err: Exception) -> None:
    """Start reauth when Green Hero rejected the login.

    AuthError: the refresh token was refused (revoked or expired). A 401
    from the API: the access token was refused. Either way only a new
    login helps, so Home Assistant should ask for one instead of just
    marking the sensors unavailable.
    """
    if isinstance(err, AuthError) or (
        isinstance(err, GreenHeroApiError) and err.status == 401
    ):
        raise ConfigEntryAuthFailed(f"Green Hero login rejected: {err}") from err


def _rows_from(payload) -> list:
    """Extract a price-row list from a spot-prices payload, tolerant of shape."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("prices", "values", "data", "spot_prices"):
            v = payload.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                for kk in ("prices", "values"):
                    if isinstance(v.get(kk), list):
                        return v[kk]
    return []


class GreenHeroCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: GreenHeroApi) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        self.entry = entry
        self.place_id: str | None = None
        self.electricity_area: str | None = None
        self.place_name: str | None = None
        self._warned: set[str] = set()
        # Device data is fetched less often than every 5 minutes, so the last
        # good result is kept between fetches.
        self.devices: list[dict[str, Any]] = []
        self._next: dict[str, dt.datetime] = {}
        self._smart_control: dict[str, Any] | None = None
        self._energy: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, dict[str, Any]] = {}
        self.live: GreenHeroLiveCoordinator | None = None

    def _log_failure(self, key: str, err: Exception) -> None:
        """Warn once per data source, then keep further repeats at debug."""
        if key in self._warned:
            _LOGGER.debug("%s unavailable: %s", key, err)
        else:
            self._warned.add(key)
            _LOGGER.warning("Green Hero %s unavailable: %s", key, err)

    async def _async_setup(self) -> None:
        """Resolve the primary place once."""
        try:
            places = await self.api.places()
        except (AuthError, GreenHeroApiError) as err:
            _raise_if_login_rejected(err)
            raise UpdateFailed(f"could not load places: {err}") from err
        except AuthUnavailable as err:
            raise UpdateFailed(f"Green Hero login unavailable: {err}") from err
        if places:
            db = places[0].get("db_place", places[0])
            self.place_id = db.get("place_id")
            self.electricity_area = db.get("electricity_area")
            self.place_name = db.get("name")

    async def _try(self, data: dict, key: str, coro) -> None:
        try:
            data[key] = await coro
        except GreenHeroApiError as err:
            _raise_if_login_rejected(err)
            self._log_failure(key, err)

    async def _safe(self, key: str, coro: Awaitable[Any]) -> Any:
        """Await a device-data call; on an API or network error log once and
        return None, so the older sensors never fail because of it."""
        try:
            return await coro
        except _SOFT_ERRORS as err:
            _raise_if_login_rejected(err)
            self._log_failure(key, err)
            return None

    def _due(self, key: str, now: dt.datetime) -> bool:
        return now >= self._next.get(key, now)

    def _done(self, key: str, now: dt.datetime, every: dt.timedelta) -> None:
        self._next[key] = now + every

    async def _update_devices(self, data: dict[str, Any]) -> None:
        """Device list, smart control, control mode and today's energy.

        Each source has its own interval (const.py); a failed fetch is
        retried on the next 5-minute cycle.
        """
        place = self.place_id
        if place is None:
            return
        now = dt_util.utcnow()

        if self._due("devices", now):
            payload = await self._safe("device list", self.api.devices(place))
            if payload is not None:
                self.devices = devices.device_list(payload)
                self._done("devices", now, DEVICES_INTERVAL)

        if self._due("smart_control", now):
            payload = await self._safe(
                "smart control", self.api.smart_control_resources(place)
            )
            if payload is not None:
                self._smart_control = payload
                self._done("smart_control", now, SMART_CONTROL_INTERVAL)

        day = (dt_util.now() - ENERGY_DAY_LAG).date().isoformat()
        for dev in self.devices:
            dev_id = dev["device_id"]
            label = devices.manufacturer(dev)

            if self._due(f"energy {dev_id}", now):
                payload = await self._safe(
                    f"energy today ({label})",
                    self.api.device_energy(dev_id, place, day),
                )
                if payload is not None:
                    summary = devices.summarize_energy(payload, day)
                    held = devices.hold_max(self._energy.get(dev_id), summary)
                    if held is not None:
                        self._energy[dev_id] = held
                    self._done(f"energy {dev_id}", now, ENERGY_INTERVAL)

            if self._due(f"settings {dev_id}", now):
                try:
                    self._settings[dev_id] = await self.api.device_settings(
                        dev_id, place
                    )
                except GreenHeroApiError as err:
                    _raise_if_login_rejected(err)
                    if err.status in (403, 404, 409):
                        # e.g. 409 "Sungrow settings are not enabled": the
                        # normal state for most systems, so stay quiet.
                        _LOGGER.debug("Green Hero settings not available: %s", err)
                        self._settings.pop(dev_id, None)
                    else:
                        self._log_failure(f"settings ({label})", err)
                except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                    self._log_failure(f"settings ({label})", err)
                self._done(f"settings {dev_id}", now, SETTINGS_INTERVAL)

        known = {d["device_id"] for d in self.devices}
        data["devices"] = self.devices
        if self._smart_control is not None:
            data["smart_control"] = self._smart_control
        data["device_energy"] = {k: v for k, v in self._energy.items() if k in known}
        data["device_settings"] = {
            k: v for k, v in self._settings.items() if k in known
        }

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self._fetch()
        except AuthError as err:
            raise ConfigEntryAuthFailed(f"Green Hero login rejected: {err}") from err
        except AuthUnavailable as err:
            raise UpdateFailed(f"Green Hero login unavailable: {err}") from err

    async def _fetch(self) -> dict[str, Any]:
        if self.place_id is None:
            await self._async_setup()
        data: dict[str, Any] = {}

        await self._try(data, "battery", self.api.battery_status(self.place_id))
        if self.electricity_area:
            # The web app fetches one day at a time; get today + tomorrow and merge
            # so we have day-ahead prices for charts/automations.
            merged: list = []
            for off in (0, 1):
                day = (dt_util.now().date() + dt.timedelta(days=off)).isoformat()
                try:
                    payload = await self.api.spot_prices_day(self.electricity_area, day)
                except GreenHeroApiError as err:
                    _raise_if_login_rejected(err)
                    # Tomorrow's prices only appear in the afternoon; not an error.
                    if off == 0:
                        self._log_failure("spot_prices", err)
                    continue
                rows = _rows_from(payload)
                merged.extend(rows)
            if merged:
                data["spot_prices"] = {"prices": merged}
        if self.place_id:
            # cost (currency) and energy. The day overview is skipped: Green Hero
            # leaves it empty (see REMOVED_SENSORS.md).
            await self._try(data, "cost_month", self.api.overview(self.place_id, "month", "currency"))
            await self._try(data, "cost_year", self.api.overview(self.place_id, "year", "currency"))
            await self._try(data, "energy_lifetime", self.api.overview(self.place_id, "lifetime", "energy"))
            # Inverter / Green Balance data (devices.py); never fails the update.
            await self._update_devices(data)

        if not any(k not in _DEVICE_KEYS for k in data):
            raise UpdateFailed("no data returned from Green Hero")
        return data


def live_interval(options: Mapping[str, Any]) -> dt.timedelta | None:
    """Live polling interval from the options; None when switched off."""
    try:
        minutes = float(options.get(CONF_LIVE_INTERVAL, DEFAULT_LIVE_INTERVAL))
    except (TypeError, ValueError):
        minutes = DEFAULT_LIVE_INTERVAL
    if minutes <= 0:
        return None
    return dt.timedelta(minutes=max(minutes, 1))


class GreenHeroLiveCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Live readings per device: {device_id: /live payload}.

    Separate from the 5-minute coordinator so it can run faster and so its
    failures only touch the live sensors.
    """

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, main: GreenHeroCoordinator
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} live",
            update_interval=live_interval(entry.options),
        )
        self.main = main

    @property
    def enabled(self) -> bool:
        return self.update_interval is not None

    def apply_options(self, options: Mapping[str, Any]) -> None:
        """Pick up a changed live interval without reloading the entry."""
        interval = live_interval(options)
        if interval == self.update_interval:
            return
        self.update_interval = interval
        if interval is None:
            self.async_set_updated_data({})
        else:
            self.hass.async_create_task(self.async_request_refresh())

    async def _async_update_data(self) -> dict[str, Any]:
        main = self.main
        if not self.enabled or main.place_id is None or not main.devices:
            return {}
        out: dict[str, Any] = {}
        first_error: str | None = None
        for dev in main.devices:
            try:
                out[dev["device_id"]] = await main.api.device_live(
                    dev["device_id"], main.place_id
                )
            except _SOFT_ERRORS as err:
                _raise_if_login_rejected(err)
                main._log_failure(f"live data ({devices.manufacturer(dev)})", err)
                first_error = first_error or str(err)
            except AuthError as err:
                raise ConfigEntryAuthFailed(f"Green Hero login rejected: {err}") from err
            except AuthUnavailable as err:
                raise UpdateFailed(f"Green Hero login unavailable: {err}") from err
        if first_error and not out:
            raise UpdateFailed(f"no live data from Green Hero: {first_error}")
        return out
