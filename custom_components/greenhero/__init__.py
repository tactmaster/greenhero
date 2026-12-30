"""The Green Hero integration."""
from __future__ import annotations

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GreenHeroApi
from .auth import AuthError, AuthUnavailable, TokenStore
from .const import CONF_REFRESH_TOKEN
from .coordinator import GreenHeroCoordinator, GreenHeroLiveCoordinator

PLATFORMS = ["sensor", "binary_sensor"]
type GreenHeroConfigEntry = ConfigEntry[GreenHeroCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: GreenHeroConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    tokens = TokenStore(refresh_token=entry.data[CONF_REFRESH_TOKEN])
    tokens.set_session(session)

    # Save each new refresh token as Auth0 rotates it. Only the TokenStore
    # getting a new token triggers a write, and only while the entry still
    # holds the token it replaces: after a re-login the entry has a newer
    # one, which this (old) store must not overwrite.
    @callback
    def _persist_token(old: str, new: str) -> None:
        if entry.data[CONF_REFRESH_TOKEN] == old:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: new}
            )

    tokens.on_rotate = _persist_token
    try:
        await tokens.async_get_token()
    except AuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except (AuthUnavailable, aiohttp.ClientError, TimeoutError) as err:
        raise ConfigEntryNotReady(f"Green Hero login unavailable: {err}") from err

    api = GreenHeroApi(session, tokens)
    coordinator = GreenHeroCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # Live device readings run on their own (faster) coordinator. A plain
    # refresh, not the first-refresh variant: failing here must not stop the
    # rest of the integration from loading.
    live = GreenHeroLiveCoordinator(hass, entry, coordinator)
    coordinator.live = live
    await live.async_refresh()

    # Tariff sensors read entry.options live; redraw them when options change.
    # (No reload: this listener also fires on every refresh-token rotation.)
    async def _options_updated(hass: HomeAssistant, entry: GreenHeroConfigEntry) -> None:
        live.apply_options(entry.options)
        coordinator.async_update_listeners()

    entry.async_on_unload(entry.add_update_listener(_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GreenHeroConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
