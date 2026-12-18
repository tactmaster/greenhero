"""Config-entry tests with a mocked Green Hero API (needs Home Assistant).

Run from the repo root in a Home Assistant dev environment that has the
`pytest-homeassistant` plugin (or pytest-homeassistant-custom-component):

    python -m pytest tests -p no:cacheprovider

Skipped automatically where Home Assistant isn't installed.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")
try:
    from pytest_homeassistant_custom_component import common
except ImportError:
    common = pytest.importorskip("pytest_homeassistant.common")

import aiohttp  # noqa: E402
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.greenhero.api import GreenHeroApi, GreenHeroApiError  # noqa: E402
from custom_components.greenhero.auth import AuthError, AuthUnavailable  # noqa: E402
from custom_components.greenhero.const import DOMAIN  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DEV = "00000000-0000-4000-8000-0000000000d1"
PLACE = "00000000-0000-4000-8000-0000000000a1"


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf8"))


def _api_mocks(**override) -> dict[str, AsyncMock]:
    mocks = {
        "places": AsyncMock(return_value=[
            {"db_place": {"place_id": PLACE, "electricity_area": "SE3", "name": "Home"}}
        ]),
        "battery_status": AsyncMock(return_value=_load("battery_status.json")),
        "spot_prices_day": AsyncMock(return_value={"prices": []}),
        "overview": AsyncMock(return_value={"total": {"G_L": 100.0, "P_G": 20.0, "L": 100.0}}),
        "devices": AsyncMock(return_value=_load("devices.json")),
        "device_live": AsyncMock(return_value=_load("live_sungrow.json")),
        "device_energy": AsyncMock(return_value=_load("energy_day.json")),
        "device_settings": AsyncMock(side_effect=GreenHeroApiError(
            '409 /v0/devices/x/settings: {"detail":"Sungrow settings are not enabled"}',
            status=409,
        )),
        "smart_control_resources": AsyncMock(return_value=_load("smart_control.json")),
    }
    mocks.update(override)
    return mocks


async def _setup(hass: HomeAssistant, mocks: dict[str, AsyncMock], options=None):
    entry = common.MockConfigEntry(
        domain=DOMAIN, data={"refresh_token": "dummy"}, options=options or {}
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **mocks),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, entry, key: str):
    ent_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
    assert ent_id, key
    return hass.states.get(ent_id)


async def test_device_sensors(hass: HomeAssistant) -> None:
    mocks = _api_mocks()
    entry = await _setup(hass, mocks)

    # Existing sensors are untouched.
    assert _state(hass, entry, "battery_soc").state == "2.0"
    assert _state(hass, entry, "grid_import_lifetime").state == "100.0"
    # battery-status fields that are filled again.
    assert _state(hass, entry, "load_power").state == "1.785"
    assert _state(hass, entry, "load_power").attributes["source"] == "sungrow:load_power_w"
    assert _state(hass, entry, "battery_stored_energy").state == "0.2"
    src = _state(hass, entry, "battery_data_source")
    assert src.state == "sungrow"
    assert src.attributes["fcr_controller"] is False

    # Live readings, one HA device for the inverter.
    load = _state(hass, entry, f"dev_{DEV}_load_power_w")
    assert float(load.state) > 0
    assert load.attributes["unit_of_measurement"] == "W"
    assert load.attributes["device_class"] == "power"
    assert load.name == "Green Hero Inverter House power"
    assert _state(hass, entry, f"dev_{DEV}_battery_soc_percent").state == "2.0"

    # Today's energy for the Energy dashboard.
    imp = _state(hass, entry, f"dev_{DEV}_energy_today_import")
    assert imp.state == "38.6"
    assert imp.attributes["state_class"] == "total_increasing"
    assert imp.attributes["date"]

    # Smart control, and no control-mode sensor after a 409.
    smart = _state(hass, entry, f"dev_{DEV}_smart_control")
    assert smart.state == "off"
    assert smart.attributes["reason_codes"] == ["resource_not_commissioned"]
    assert er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_dev_{DEV}_control_mode"
    ) is None

    # The device carries model and serial, but entity names don't.
    from homeassistant.helpers import device_registry as dr

    device = next(
        d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if (DOMAIN, DEV) in d.identifiers
    )
    assert device.manufacturer == "Sungrow"
    assert device.serial_number == "SN-DUMMY"
    for ent in er.async_entries_for_device(er.async_get(hass), device.id):
        assert "SN-DUMMY" not in (hass.states.get(ent.entity_id).name or "")

    # Only GETs on the read-only endpoints were made.
    assert mocks["device_live"].await_count >= 1
    assert mocks["device_settings"].await_count == 1


async def test_slow_sources_are_not_refetched_every_cycle(hass: HomeAssistant) -> None:
    mocks = _api_mocks()
    entry = await _setup(hass, mocks)
    coordinator = entry.runtime_data
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **mocks),
    ):
        await coordinator.async_refresh()
    assert mocks["battery_status"].await_count == 2
    assert mocks["devices"].await_count == 1
    assert mocks["device_energy"].await_count == 1
    assert mocks["smart_control_resources"].await_count == 1
    assert mocks["device_settings"].await_count == 1


async def test_device_failures_leave_old_sensors_alone(hass: HomeAssistant) -> None:
    mocks = _api_mocks(
        devices=AsyncMock(side_effect=aiohttp.ClientError("boom")),
        smart_control_resources=AsyncMock(side_effect=GreenHeroApiError("500 x", status=500)),
    )
    entry = await _setup(hass, mocks)
    assert _state(hass, entry, "battery_soc").state == "2.0"
    assert _state(hass, entry, "spot_price_now") is not None
    reg = er.async_get(hass)
    assert not [
        e for e in er.async_entries_for_config_entry(reg, entry.entry_id)
        if "_dev_" in e.unique_id
    ]

    # Next cycle the device list works: device sensors appear without a reload.
    coordinator = entry.runtime_data
    good = _api_mocks()
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **good),
    ):
        await coordinator.async_refresh()
        await coordinator.live.async_refresh()
        await hass.async_block_till_done()
    assert _state(hass, entry, f"dev_{DEV}_energy_today_solar").state == "12.0"
    assert _state(hass, entry, f"dev_{DEV}_solar_power_w").state == "0.0"


async def test_live_failure_only_hits_live_sensors(hass: HomeAssistant) -> None:
    mocks = _api_mocks()
    entry = await _setup(hass, mocks)
    live = entry.runtime_data.live
    bad = _api_mocks(device_live=AsyncMock(side_effect=GreenHeroApiError("502 x", status=502)))
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **bad),
    ):
        await live.async_refresh()
        await hass.async_block_till_done()
    assert _state(hass, entry, f"dev_{DEV}_load_power_w").state == "unavailable"
    assert _state(hass, entry, f"dev_{DEV}_energy_today_import").state == "38.6"
    assert _state(hass, entry, "battery_soc").state == "2.0"


async def test_live_interval_option(hass: HomeAssistant) -> None:
    entry = await _setup(hass, _api_mocks(), options={"live_interval": 5})
    live = entry.runtime_data.live
    assert live.update_interval.total_seconds() == 300
    hass.config_entries.async_update_entry(entry, options={"live_interval": 0})
    await hass.async_block_till_done()
    assert live.update_interval is None
    assert _state(hass, entry, f"dev_{DEV}_load_power_w").state == "unavailable"
    # Tariff sensors still fine.
    assert _state(hass, entry, "battery_soc").state == "2.0"


async def test_live_off_from_the_start(hass: HomeAssistant) -> None:
    mocks = _api_mocks()
    entry = await _setup(hass, mocks, options={"live_interval": 0})
    assert mocks["device_live"].await_count == 0
    assert er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_dev_{DEV}_load_power_w"
    ) is None
    assert _state(hass, entry, f"dev_{DEV}_energy_today_load").state == "49.8"


async def test_reload_keeps_device_entities(hass: HomeAssistant) -> None:
    entry = await _setup(hass, _api_mocks())
    uid = f"{entry.entry_id}_dev_{DEV}_load_power_w"
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **_api_mocks(
            devices=AsyncMock(side_effect=aiohttp.ClientError("down"))
        )),
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    # The registry cleanup for removed sensors leaves device sensors alone.
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, uid)


async def test_diagnostics_redacted(hass: HomeAssistant) -> None:
    from custom_components.greenhero.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass, _api_mocks())
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    for secret in (DEV, PLACE, "SN-DUMMY", "dummy", "00000000-0000-4000-8000-0000000000c1"):
        assert secret not in text, secret
    assert diag["live"]["data"]["device_1"]["measurements"]
    assert diag["data"]["device_energy"]["device_1"]["series"]["import"]["value"] == 38.6
    assert diag["data"]["devices"][0]["model"] == "SH10RT-V112"


# --- login rejected: Home Assistant must ask for a new login (reauth) ---

def _reauth_flows(hass: HomeAssistant) -> list:
    return [
        f for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def _refresh_with(hass: HomeAssistant, coordinator, mocks) -> None:
    with (
        patch(
            "custom_components.greenhero.auth.TokenStore.async_get_token",
            AsyncMock(return_value="token"),
        ),
        patch.multiple(GreenHeroApi, **mocks),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    "error",
    [
        AuthError("token refresh failed: 403 invalid_grant"),
        GreenHeroApiError("401 /v0/battery-status: Unauthorized", status=401),
    ],
    ids=["refresh_token_refused", "api_401"],
)
async def test_rejected_login_starts_reauth(hass: HomeAssistant, error) -> None:
    entry = await _setup(hass, _api_mocks())
    assert not _reauth_flows(hass)
    coordinator = entry.runtime_data
    await _refresh_with(
        hass, coordinator, _api_mocks(battery_status=AsyncMock(side_effect=error))
    )
    assert not coordinator.last_update_success
    assert len(_reauth_flows(hass)) == 1


async def test_401_from_device_data_starts_reauth(hass: HomeAssistant) -> None:
    # Device calls are otherwise "soft" errors that never fail the update.
    entry = await _setup(hass, _api_mocks())
    coordinator = entry.runtime_data
    coordinator._next.clear()  # make the device list due again
    await _refresh_with(hass, coordinator, _api_mocks(
        devices=AsyncMock(side_effect=GreenHeroApiError("401 /v0/devices", status=401))
    ))
    assert len(_reauth_flows(hass)) == 1


@pytest.mark.parametrize(
    "error",
    [
        AuthError("token refresh failed: 403 invalid_grant"),
        GreenHeroApiError("401 /v0/devices/x/live: Unauthorized", status=401),
    ],
    ids=["refresh_token_refused", "api_401"],
)
async def test_live_rejected_login_starts_reauth(hass: HomeAssistant, error) -> None:
    entry = await _setup(hass, _api_mocks())
    await _refresh_with(
        hass, entry.runtime_data.live,
        _api_mocks(device_live=AsyncMock(side_effect=error)),
    )
    assert len(_reauth_flows(hass)) == 1


async def test_auth0_outage_does_not_start_reauth(hass: HomeAssistant) -> None:
    entry = await _setup(hass, _api_mocks())
    coordinator = entry.runtime_data
    outage = AsyncMock(side_effect=AuthUnavailable("token refresh failed: 503"))
    await _refresh_with(hass, coordinator, _api_mocks(battery_status=outage))
    await _refresh_with(hass, coordinator.live, _api_mocks(device_live=outage))
    assert not coordinator.last_update_success
    assert not _reauth_flows(hass)


async def test_setup_token_refused_vs_unavailable(hass: HomeAssistant) -> None:
    refused = common.MockConfigEntry(domain=DOMAIN, data={"refresh_token": "old"})
    refused.add_to_hass(hass)
    with patch(
        "custom_components.greenhero.auth.TokenStore.async_get_token",
        AsyncMock(side_effect=AuthError("403 invalid_grant")),
    ):
        await hass.config_entries.async_setup(refused.entry_id)
        await hass.async_block_till_done()
    assert refused.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1

    down = common.MockConfigEntry(domain=DOMAIN, data={"refresh_token": "x"})
    down.add_to_hass(hass)
    with patch(
        "custom_components.greenhero.auth.TokenStore.async_get_token",
        AsyncMock(side_effect=AuthUnavailable("503")),
    ):
        await hass.config_entries.async_setup(down.entry_id)
        await hass.async_block_till_done()
    assert down.state is ConfigEntryState.SETUP_RETRY
    assert len(_reauth_flows(hass)) == 1  # still only the first one


async def test_token_refresh_status_handling(hass: HomeAssistant, aioclient_mock) -> None:
    from custom_components.greenhero.auth import TokenStore
    from custom_components.greenhero.const import AUTH0_TOKEN_URL

    session = aioclient_mock.create_session(hass.loop)
    tokens = TokenStore(refresh_token="rt")
    tokens.set_session(session)
    try:
        aioclient_mock.post(AUTH0_TOKEN_URL, status=503, text="<html>down</html>")
        with pytest.raises(AuthUnavailable):
            await tokens.async_get_token()

        aioclient_mock.clear_requests()
        aioclient_mock.post(AUTH0_TOKEN_URL, status=403, json={"error": "invalid_grant"})
        with pytest.raises(AuthError):
            await tokens.async_get_token()

        aioclient_mock.clear_requests()
        aioclient_mock.post(
            AUTH0_TOKEN_URL, json={"access_token": "at", "refresh_token": "rt2", "expires_in": 3600}
        )
        assert await tokens.async_get_token() == "at"
        assert tokens.refresh_token == "rt2"
    finally:
        await session.close()


async def test_refresh_token_field_is_a_password(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "refresh_token"}
    )
    assert result["step_id"] == "refresh_token"
    field = next(v for k, v in result["data_schema"].schema.items() if k == "refresh_token")
    assert field.config["type"] == "password"

    with patch(
        "custom_components.greenhero.auth.TokenStore.async_get_token",
        AsyncMock(side_effect=AuthError("403 invalid_grant")),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"refresh_token": "bad"}
        )
    assert result["errors"] == {"base": "invalid_token"}
