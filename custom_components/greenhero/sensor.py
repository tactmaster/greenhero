"""Green Hero sensors."""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import devices, prices, tariffs
from .const import CURRENCY, DOMAIN, PRICE_UNIT
from .coordinator import GreenHeroCoordinator, GreenHeroLiveCoordinator


# Overview totals are energy flows between Production, Battery, Grid and Load:
# P_B, P_L, P_G, B_L, B_G, G_L, plus L (total load). With quantity=currency the
# same keys hold money instead of kWh.
_FLOWS = ("P_B", "P_L", "P_G", "B_L", "B_G", "G_L", "L")


def _flows(payload: Any) -> dict[str, float]:
    total = payload.get("total") if isinstance(payload, dict) else None
    if not isinstance(total, dict):
        return {}
    return {
        k: float(total[k]) for k in _FLOWS if isinstance(total.get(k), (int, float))
    }


def _sum(f: dict[str, float], *keys: str) -> float | None:
    vals = [f[k] for k in keys if k in f]
    return round(sum(vals), 3) if vals else None


def _consumption(payload: Any) -> float | None:
    """Total household use in kWh: L, or grid + solar + battery into the load."""
    f = _flows(payload)
    if "L" in f:
        return round(f["L"], 3)
    return _sum(f, "G_L", "P_L", "B_L")


def _grid_cost(payload: Any) -> float | None:
    """What grid electricity used at home cost (G_L in currency mode)."""
    f = _flows(payload)
    return round(f["G_L"], 2) if "G_L" in f else None


def _all(payload: Any, *keys: str, digits: int = 3) -> float | None:
    """Sum of flows, or None unless every one is reported.

    Lets e.g. solar production read Unknown instead of a misleading partial
    total when the API leaves solar-to-home or battery flows empty.
    """
    f = _flows(payload)
    if not all(k in f for k in keys):
        return None
    return round(sum(f[k] for k in keys), digits)


def _exported(payload: Any, digits: int = 3) -> float | None:
    """Solar + battery to grid; a missing battery flow counts as none."""
    f = _flows(payload)
    if "P_G" not in f:
        return None
    return round(f["P_G"] + f.get("B_G", 0.0), digits)


def _status(key: str) -> Callable[[dict[str, Any]], Any]:
    """A field of /v0/battery-status (kW / kWh)."""
    return lambda d: (d.get("battery") or {}).get(key)


def _status_attrs(key: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Where Green Hero got the field, e.g. source sungrow:solar_power_w."""

    def attrs(d: dict[str, Any]) -> dict[str, Any]:
        b = d.get("battery") or {}
        out = {
            "source": (b.get("sources") or {}).get(key),
            "quality": (b.get("qualities") or {}).get(key),
        }
        return {k: v for k, v in out.items() if v is not None}

    return attrs


def _flow_attrs(payload: Any) -> dict[str, Any]:
    f = _flows(payload)
    attrs: dict[str, Any] = {
        "from_grid": f.get("G_L"),
        "from_solar": f.get("P_L"),
        "from_battery": f.get("B_L"),
        "solar_to_battery": f.get("P_B"),
        "solar_to_grid": f.get("P_G"),
        "battery_to_grid": f.get("B_G"),
        "total_use": f.get("L"),
        "exported": _sum(f, "P_G", "B_G"),
    }
    return {k: v for k, v in attrs.items() if v is not None}


def _cheapest_price(d: dict) -> float | None:
    r = prices.cheapest_today(d)
    return round(r[1], 4) if r else None


def _cheapest_time(d: dict) -> dt.datetime | None:
    r = prices.cheapest_today(d)
    return r[0] if r else None


def _peak_price(d: dict) -> float | None:
    r = prices.peak_today(d)
    return round(r[1], 4) if r else None


def _spot_now(d: dict) -> float | None:
    v = prices.current_price(d)
    return round(v, 4) if v is not None else None


def _spot_attrs(d: dict) -> dict[str, Any]:
    attrs: dict[str, Any] = dict(prices.stats_today(d))
    attrs["prices_today"] = prices.day_rows(d, 0)
    attrs["prices_tomorrow"] = prices.day_rows(d, 1)
    return attrs


@dataclass(frozen=True, kw_only=True)
class GreenHeroSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any] | None = None
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Tariff sensors also need the entry's options (grid fees etc.).
    tariff_fn: Callable[[dict[str, Any], Mapping[str, Any]], Any] | None = None
    tariff_attrs_fn: (
        Callable[[dict[str, Any], Mapping[str, Any]], dict[str, Any]] | None
    ) = None


SENSORS: tuple[GreenHeroSensorDescription, ...] = (
    # --- battery ---
    GreenHeroSensorDescription(
        key="battery_soc", translation_key="battery_soc",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: (d.get("battery") or {}).get("soc"),
    ),
    GreenHeroSensorDescription(
        key="battery_power", translation_key="battery_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: (d.get("battery") or {}).get("power"),
    ),
    # --- live power from battery-status. Empty until autumn 2026 (see
    # REMOVED_SENSORS.md); Green Hero now fills them from the inverter's
    # cloud. Same keys as v0.2.6, so old entity ids come back. ---
    GreenHeroSensorDescription(
        key="solar_power", translation_key="solar_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("production_power"),
        attrs_fn=_status_attrs("production_power"),
    ),
    GreenHeroSensorDescription(
        key="load_power", translation_key="load_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("load_power"),
        attrs_fn=_status_attrs("load_power"),
    ),
    GreenHeroSensorDescription(
        key="grid_import_power", translation_key="grid_import_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("grid_import_power"),
        attrs_fn=_status_attrs("grid_import_power"),
    ),
    GreenHeroSensorDescription(
        key="grid_export_power", translation_key="grid_export_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("grid_export_power"),
        attrs_fn=_status_attrs("grid_export_power"),
    ),
    GreenHeroSensorDescription(
        key="self_consumption_power", translation_key="self_consumption_power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("self_consumption_power"),
        attrs_fn=_status_attrs("self_consumption_power"),
    ),
    GreenHeroSensorDescription(
        key="battery_stored_energy", translation_key="battery_stored_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_status("stored_energy_kwh"),
    ),
    GreenHeroSensorDescription(
        key="battery_data_source", translation_key="battery_data_source",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: devices.battery_source(d.get("battery")),
        attrs_fn=lambda d: devices.battery_source_attrs(d.get("battery")),
    ),
    # --- spot price (incl. future via attributes) ---
    GreenHeroSensorDescription(
        key="spot_price_now", translation_key="spot_price_now",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_spot_now, attrs_fn=_spot_attrs,
    ),
    GreenHeroSensorDescription(
        key="spot_price_cheapest", translation_key="spot_price_cheapest",
        native_unit_of_measurement=PRICE_UNIT,
        value_fn=_cheapest_price,
    ),
    GreenHeroSensorDescription(
        key="spot_price_peak", translation_key="spot_price_peak",
        native_unit_of_measurement=PRICE_UNIT,
        value_fn=_peak_price,
    ),
    GreenHeroSensorDescription(
        key="spot_price_cheapest_time", translation_key="spot_price_cheapest_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_cheapest_time,
    ),
    # --- cost (currency) ---
    GreenHeroSensorDescription(
        key="cost_month", translation_key="cost_month",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: _grid_cost(d.get("cost_month")),
        attrs_fn=lambda d: _flow_attrs(d.get("cost_month")),
    ),
    GreenHeroSensorDescription(
        key="cost_year", translation_key="cost_year",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: _grid_cost(d.get("cost_year")),
        attrs_fn=lambda d: _flow_attrs(d.get("cost_year")),
    ),
    # --- energy (Energy dashboard compatible) ---
    GreenHeroSensorDescription(
        key="energy_lifetime", translation_key="energy_lifetime",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: _consumption(d.get("energy_lifetime")),
        attrs_fn=lambda d: _flow_attrs(d.get("energy_lifetime")),
    ),
    # --- grid flows for the Energy dashboard ---
    GreenHeroSensorDescription(
        key="grid_import_lifetime", translation_key="grid_import_lifetime",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: _all(d.get("energy_lifetime"), "G_L"),
    ),
    GreenHeroSensorDescription(
        key="grid_export_lifetime", translation_key="grid_export_lifetime",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: _exported(d.get("energy_lifetime")),
    ),
    # --- export earnings (currency) ---
    GreenHeroSensorDescription(
        key="export_earnings_month", translation_key="export_earnings_month",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: _exported(d.get("cost_month"), digits=2),
    ),
    GreenHeroSensorDescription(
        key="export_earnings_year", translation_key="export_earnings_year",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda d: _exported(d.get("cost_year"), digits=2),
    ),
    # --- real grid cost, from the tariff options (see tariffs.py) ---
    GreenHeroSensorDescription(
        key="import_price_now", translation_key="import_price_now",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        tariff_fn=tariffs.import_price_now,
    ),
    GreenHeroSensorDescription(
        key="export_price_now", translation_key="export_price_now",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        tariff_fn=tariffs.export_price_now,
    ),
    GreenHeroSensorDescription(
        key="grid_fees_month", translation_key="grid_fees_month",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        tariff_fn=tariffs.grid_fees,
        tariff_attrs_fn=tariffs.grid_fee_attrs,
    ),
    GreenHeroSensorDescription(
        key="grid_fees_year", translation_key="grid_fees_year",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        tariff_fn=lambda d, o: tariffs.grid_fees(d, o, year=True),
        tariff_attrs_fn=lambda d, o: tariffs.grid_fee_attrs(d, o, year=True),
    ),
    GreenHeroSensorDescription(
        key="net_cost_month", translation_key="net_cost_month",
        native_unit_of_measurement=CURRENCY,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        tariff_fn=tariffs.net_cost_month,
        tariff_attrs_fn=tariffs.net_cost_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: GreenHeroCoordinator = entry.runtime_data

    # Drop registry entries for sensors this version no longer provides, so
    # they don't linger as "unavailable" (see REMOVED_SENSORS.md). Device
    # sensors come and go with what Green Hero reports, so they're left alone.
    current = {f"{entry.entry_id}_{d.key}" for d in SENSORS}
    device_prefix = f"{entry.entry_id}_dev_"
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            ent.domain == "sensor"
            and ent.unique_id not in current
            and not ent.unique_id.startswith(device_prefix)
        ):
            registry.async_remove(ent.entity_id)

    async_add_entities(GreenHeroSensor(coordinator, d) for d in SENSORS)

    # Device sensors are created for whatever each device actually reports,
    # and added later if new data turns up (a new metric, a second device).
    live = coordinator.live
    added: set[str] = set()

    @callback
    def _add_device_sensors() -> None:
        new = [
            e for e in _device_sensors(coordinator, live) if e.unique_id not in added
        ]
        if new:
            added.update(e.unique_id for e in new)
            async_add_entities(new)

    _add_device_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_add_device_sensors))
    if live is not None:
        entry.async_on_unload(live.async_add_listener(_add_device_sensors))


class GreenHeroSensor(CoordinatorEntity[GreenHeroCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: GreenHeroSensorDescription

    def __init__(
        self, coordinator: GreenHeroCoordinator, description: GreenHeroSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.entry.entry_id)},
            name=coordinator.place_name or "Green Hero",
            manufacturer="Green Hero",
        )

    @property
    def native_value(self) -> Any:
        desc = self.entity_description
        if desc.tariff_fn is not None:
            return desc.tariff_fn(self.coordinator.data, self.coordinator.entry.options)
        return desc.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        desc = self.entity_description
        if desc.tariff_attrs_fn is not None:
            return desc.tariff_attrs_fn(
                self.coordinator.data, self.coordinator.entry.options
            )
        if desc.attrs_fn is None:
            return None
        return desc.attrs_fn(self.coordinator.data)


# --- device sensors (devices.py) -------------------------------------------


def _device_info(dev: dict[str, Any]) -> DeviceInfo:
    """One HA device per Green Hero device. (No via_device link to the place:
    it's deprecated in newer HA and its replacement doesn't exist in older.)"""
    return DeviceInfo(
        identifiers={(DOMAIN, dev["device_id"])},
        name=devices.device_name(dev),
        manufacturer=devices.manufacturer(dev),
        model=dev.get("model"),
        serial_number=dev.get("serial_number"),
    )


def _place_info(coordinator: GreenHeroCoordinator) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.entry.entry_id)},
        name=coordinator.place_name or "Green Hero",
        manufacturer="Green Hero",
    )


def _device_sensors(
    coordinator: GreenHeroCoordinator, live: GreenHeroLiveCoordinator | None
) -> list[SensorEntity]:
    """Every device sensor the current data supports."""
    data = coordinator.data or {}
    energy = data.get("device_energy") or {}
    settings = data.get("device_settings") or {}
    out: list[SensorEntity] = []
    by_id = {d["device_id"]: d for d in coordinator.devices}
    for dev_id, dev in by_id.items():
        for series, key in devices.ENERGY_SERIES.items():
            if devices.energy_value(energy.get(dev_id), series) is not None:
                out.append(EnergyTodaySensor(coordinator, dev, series, key))
        if devices.control_mode(settings.get(dev_id)) is not None:
            out.append(ControlModeSensor(coordinator, dev))
        if live is not None:
            for metric in devices.measurements((live.data or {}).get(dev_id)):
                out.append(LiveSensor(live, coordinator, dev, metric))
    for res in devices.smart_resources(data.get("smart_control")):
        key = devices.smart_resource_key(res)
        if res.get("device_id") and not by_id:
            # Device list not loaded yet: wait, or the sensor would be put on
            # the main device instead of its inverter.
            continue
        if key:
            out.append(SmartControlSensor(coordinator, key, by_id.get(key)))
    return out


class _DeviceSensor(SensorEntity):
    _attr_has_entity_name = True

    def _setup(
        self, coordinator: GreenHeroCoordinator, dev: dict[str, Any] | None,
        dev_key: str, key: str,
    ) -> None:
        self._dev_key = dev_key
        self._attr_unique_id = f"{coordinator.entry.entry_id}_dev_{dev_key}_{key}"
        self._attr_device_info = (
            _device_info(dev) if dev else _place_info(coordinator)
        )


class LiveSensor(CoordinatorEntity[GreenHeroLiveCoordinator], _DeviceSensor):
    """One metric from /v0/devices/{id}/live."""

    def __init__(
        self, live: GreenHeroLiveCoordinator, main: GreenHeroCoordinator,
        dev: dict[str, Any], metric: str,
    ) -> None:
        super().__init__(live)
        self._setup(main, dev, dev["device_id"], metric)
        self._metric = metric
        row = devices.measurements((live.data or {}).get(dev["device_id"])).get(metric)
        info = devices.metric_info(metric, row["unit"] if row else None)
        if metric in devices.METRICS:
            self._attr_translation_key = metric
        else:
            self._attr_name = info.name
        self._attr_device_class = (
            SensorDeviceClass(info.device_class) if info.device_class else None
        )
        self._attr_native_unit_of_measurement = info.unit
        self._attr_state_class = (
            SensorStateClass(info.state_class) if info.state_class else None
        )
        if info.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_entity_registry_enabled_default = info.enabled

    def _payload(self) -> Any:
        return (self.coordinator.data or {}).get(self._dev_key)

    @property
    def available(self) -> bool:
        payload = self._payload()
        return (
            super().available
            and self.coordinator.enabled
            and devices.live_ok(payload)
            and self._metric in devices.measurements(payload)
        )

    @property
    def native_value(self) -> Any:
        return devices.metric_value(self._payload(), self._metric)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        row = devices.measurements(self._payload()).get(self._metric) or {}
        attrs = {"measured_at": row.get("measured_at"), "quality": row.get("quality")}
        return {k: v for k, v in attrs.items() if v is not None} or None


class EnergyTodaySensor(CoordinatorEntity[GreenHeroCoordinator], _DeviceSensor):
    """Today's kWh for one flow, from /v0/devices/{id}/energy. Resets just
    after local midnight (ENERGY_DAY_LAG)."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(
        self, coordinator: GreenHeroCoordinator, dev: dict[str, Any],
        series: str, key: str,
    ) -> None:
        super().__init__(coordinator)
        self._setup(coordinator, dev, dev["device_id"], key)
        self._series = series
        self._attr_translation_key = key

    def _summary(self) -> Any:
        return ((self.coordinator.data or {}).get("device_energy") or {}).get(
            self._dev_key
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        return devices.energy_value(self._summary(), self._series)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        summary = self._summary() or {}
        row = (summary.get("series") or {}).get(self._series) or {}
        return {"date": summary.get("date"), "complete": row.get("complete")}


class ControlModeSensor(CoordinatorEntity[GreenHeroCoordinator], _DeviceSensor):
    """active_mode from /v0/devices/{id}/settings, when Green Hero has the
    provider's settings integration enabled (409 otherwise)."""

    _attr_translation_key = "control_mode"

    def __init__(self, coordinator: GreenHeroCoordinator, dev: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self._setup(coordinator, dev, dev["device_id"], "control_mode")

    def _settings(self) -> Any:
        return ((self.coordinator.data or {}).get("device_settings") or {}).get(
            self._dev_key
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> str | None:
        return devices.control_mode(self._settings())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return devices.control_mode_attrs(self._settings()) or None


class SmartControlSensor(CoordinatorEntity[GreenHeroCoordinator], _DeviceSensor):
    """Green Hero smart control for one resource (its policy state)."""

    _attr_translation_key = "smart_control"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: GreenHeroCoordinator, key: str, dev: dict[str, Any] | None
    ) -> None:
        super().__init__(coordinator)
        self._setup(coordinator, dev, key, "smart_control")

    def _resource(self) -> dict[str, Any] | None:
        for res in devices.smart_resources(
            (self.coordinator.data or {}).get("smart_control")
        ):
            if devices.smart_resource_key(res) == self._dev_key:
                return res
        return None

    @property
    def available(self) -> bool:
        return super().available and self._resource() is not None

    @property
    def native_value(self) -> str | None:
        return devices.smart_state(self._resource())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return devices.smart_attrs(self._resource()) or None
