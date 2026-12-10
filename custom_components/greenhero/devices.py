"""Per-device data: the inverter or Green Balance module behind a place.

Pure parsing, no Home Assistant imports, so it can be tested offline (see
tests/). The platforms turn these plain strings into HA enums and units.

Endpoints (all GET, read-only):
- /v0/devices?place_id=                      -> the place's devices
- /v0/devices/{id}/live?place_id=            -> live measurements, ~1 min old
- /v0/devices/{id}/energy?...&period=day     -> today's kWh per flow, 15-min
- /v0/devices/{id}/settings?place_id=        -> active_mode (409 when the
                                                provider's settings are off)
- /v0/smart-control/resources?place_id=      -> Green Hero smart control state
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Provider -> manufacturer shown on the HA device. green_balance is Green
# Hero's own Green Balance module.
PROVIDERS = {
    "sungrow": "Sungrow",
    "huawei": "Huawei",
    "sigenergy": "Sigenergy",
    "green_balance": "Green Hero",
}

# API units -> HA units (the strings HA's unit constants hold).
UNITS = {
    "W": "W",
    "kW": "kW",
    "kWh": "kWh",
    "%": "%",
    "Hz": "Hz",
    "V": "V",
    "A": "A",
    "Ah": "Ah",
    "Cel": "°C",
    "C": "°C",
    "s": "s",
    "dBm": "dBm",
}
# API units that are labels, not physical units: no unit, no statistics.
LABEL_UNITS = {"code", "flags"}


@dataclass(frozen=True)
class MetricInfo:
    """How to show one live metric. Strings match HA's enum values."""

    name: str
    device_class: str | None = None
    unit: str | None = None
    state_class: str | None = "measurement"
    diagnostic: bool = False
    enabled: bool = True


def _m(name: str, device_class: str | None = None, unit: str | None = None,
       state_class: str | None = "measurement", diagnostic: bool = False,
       enabled: bool = True) -> MetricInfo:
    return MetricInfo(name, device_class, unit, state_class, diagnostic, enabled)


_POWER = ("power", "W")
_TEMP = ("temperature", "°C")
_VOLT = ("voltage", "V")
_AMP = ("current", "A")
_TODAY = ("energy", "kWh", "total_increasing")


def _code(name: str) -> MetricInfo:
    return _m(name, state_class=None, diagnostic=True)


# Known live metrics. Names follow the Green Hero app's own labels. Add a row
# (and its name in strings.json) to support a new metric; anything not listed
# still gets an entity, with a name and unit guessed from the metric.
METRICS: dict[str, MetricInfo] = {
    # power flows (Sungrow, Huawei, Sigenergy and Green Balance)
    "solar_power_w": _m("Solar power", *_POWER),
    "load_power_w": _m("House power", *_POWER),
    "grid_import_power_w": _m("Grid import power", *_POWER),
    "grid_export_power_w": _m("Grid export power", *_POWER),
    "grid_net_power_w": _m("Net grid power", *_POWER),
    "battery_power_w": _m("Battery power", *_POWER),
    "battery_charge_power_w": _m("Battery charge power", *_POWER),
    "battery_discharge_power_w": _m("Battery discharge power", *_POWER),
    "self_consumption_power_w": _m("Self-consumption power", *_POWER),
    # battery
    "battery_soc_percent": _m("Battery charge", "battery", "%"),
    "battery_soh_percent": _m("Battery health", None, "%", diagnostic=True),
    "soc_percent": _m("Battery charge", "battery", "%"),
    "soh_percent": _m("Battery health", None, "%", diagnostic=True),
    "battery_stored_kwh": _m("Battery stored energy", "energy_storage", "kWh"),
    "battery_capacity_kwh": _m(
        "Battery capacity", "energy_storage", "kWh", diagnostic=True
    ),
    "battery_voltage_v": _m("Battery voltage", *_VOLT, diagnostic=True),
    "battery_current_a": _m("Battery current", *_AMP, diagnostic=True),
    "battery_charge_voltage_v": _m("Charge voltage", *_VOLT, diagnostic=True),
    "battery_max_charge_current_a": _m(
        "Maximum charge current", *_AMP, diagnostic=True
    ),
    "battery_max_discharge_current_a": _m(
        "Maximum discharge current", *_AMP, diagnostic=True
    ),
    "battery_temperature_c": _m("Battery temperature", *_TEMP),
    "battery_rated_capacity_ah": _m("Rated capacity", None, "Ah", diagnostic=True),
    "battery_pack_count": _m("Battery pack count", diagnostic=True),
    "battery_status_code": _code("Battery status code"),
    "battery_alarm_count": _m("Battery alarms", diagnostic=True),
    "battery_alarm_flags": _code("Battery alarm flags"),
    "battery_protection_flags": _code("Battery protection flags"),
    "voltage_v": _m("Voltage", *_VOLT, diagnostic=True),
    "current_a": _m("Current", *_AMP, diagnostic=True),
    "cycles": _m("Cycles", state_class="total_increasing", diagnostic=True),
    "design_capacity_ah": _m("Design capacity", None, "Ah", diagnostic=True),
    "total_capacity_ah": _m("Total capacity", None, "Ah", diagnostic=True),
    "residual_capacity_ah": _m("Remaining capacity", None, "Ah", diagnostic=True),
    "cell_avg_temp_c": _m("Average cell temperature", *_TEMP, diagnostic=True),
    "cell_max_temp_c": _m("Maximum cell temperature", *_TEMP, diagnostic=True),
    "cell_min_temp_c": _m("Minimum cell temperature", *_TEMP, diagnostic=True),
    "cell_avg_voltage_v": _m("Average cell voltage", *_VOLT, diagnostic=True),
    "cell_max_voltage_v": _m("Maximum cell voltage", *_VOLT, diagnostic=True),
    "cell_min_voltage_v": _m("Minimum cell voltage", *_VOLT, diagnostic=True),
    "cell_max_voltage_index": _m(
        "Highest voltage cell index", state_class=None, diagnostic=True,
        enabled=False,
    ),
    "cell_min_voltage_index": _m(
        "Lowest voltage cell index", state_class=None, diagnostic=True,
        enabled=False,
    ),
    "env_max_temp_c": _m("Maximum ambient temperature", *_TEMP, diagnostic=True),
    "mosfet_max_temp_c": _m("Maximum MOSFET temperature", *_TEMP, diagnostic=True),
    "balance_status": _code("Balancing flags"),
    "fault_flags": _code("Fault flags"),
    "protect_flags": _code("Protection flags"),
    "warn_flags": _code("Warning flags"),
    # energy counters some devices report directly. "(device counter)" keeps
    # them apart from the energy-endpoint totals on the same HA device.
    "solar_energy_today_kwh": _m(
        "Solar production today (device counter)", *_TODAY
    ),
    "load_energy_today_kwh": _m(
        "House consumption today (device counter)", *_TODAY
    ),
    "grid_import_energy_today_kwh": _m(
        "Grid import today (device counter)", *_TODAY
    ),
    "grid_export_energy_today_kwh": _m(
        "Grid export today (device counter)", *_TODAY
    ),
    "battery_charge_energy_today_kwh": _m(
        "Battery charge today (device counter)", *_TODAY
    ),
    "battery_discharge_energy_today_kwh": _m(
        "Battery discharge today (device counter)", *_TODAY
    ),
    "charge_energy_total_kwh": _m("Lifetime charge energy", *_TODAY),
    "discharge_energy_total_kwh": _m("Lifetime discharge energy", *_TODAY),
    # grid and inverter
    "grid_frequency_hz": _m("Grid frequency", "frequency", "Hz"),
    "inverter_frequency_hz": _m(
        "Inverter output frequency", "frequency", "Hz", diagnostic=True
    ),
    "grid_voltage_v": _m("Grid voltage", *_VOLT),
    "bus_voltage_v": _m("Bus voltage", *_VOLT, diagnostic=True),
    "dcbus_voltage_v": _m("DC bus voltage", *_VOLT, diagnostic=True),
    "inverter_temperature_c": _m("Inverter temperature", *_TEMP, diagnostic=True),
    "enclosure_temperature_c": _m("Enclosure temperature", *_TEMP, diagnostic=True),
    "dcdc_temperature_c": _m(
        "DC/DC converter temperature", *_TEMP, diagnostic=True
    ),
    "llc_temperature_c": _m("LLC converter temperature", *_TEMP, diagnostic=True),
    "pv_temperature_c": _m("PV input temperature", *_TEMP, diagnostic=True),
    "grid_status_code": _code("Grid status code"),
    "inverter_status_code": _code("Inverter status code"),
    "system_status_code": _code("System status code"),
    "dcdc_status_code": _code("DC/DC status code"),
    "inverter_alarm_flags": _code("Inverter alarm flags"),
    "inverter_alarm_flags_2": _code("Inverter alarm flags 2"),
    "inverter_fault_flags": _code("Inverter fault flags"),
    "inverter_fault_flags_2": _code("Inverter fault flags 2"),
    "active_alarm_count": _m("Active alarms", diagnostic=True),
    # module health
    "ems_uptime_seconds": _m(
        "EMS uptime", "duration", "s", state_class=None, diagnostic=True,
        enabled=False,
    ),
    "network_rssi_dbm": _m(
        "Network signal strength", "signal_strength", "dBm", diagnostic=True
    ),
    "online": _code("Connection"),
}

# Top-level numbers in the live payload that are worth a sensor too.
LIVE_TOP_LEVEL = ("battery_stored_kwh", "battery_capacity_kwh")

# Unit -> (device_class, state_class) for metrics not in METRICS.
_GUESS_BY_UNIT: dict[str, tuple[str | None, str | None]] = {
    "W": ("power", "measurement"),
    "kW": ("power", "measurement"),
    "kWh": ("energy", "total_increasing"),
    "Hz": ("frequency", "measurement"),
    "V": ("voltage", "measurement"),
    "A": ("current", "measurement"),
    "°C": ("temperature", "measurement"),
    "s": ("duration", None),
    "dBm": ("signal_strength", "measurement"),
    "%": (None, "measurement"),
    "Ah": (None, "measurement"),
}


# Unit suffixes dropped from metric ids when guessing a name.
_UNIT_SUFFIXES = ("_kwh", "_w", "_percent", "_hz", "_v", "_a", "_ah", "_c", "_dbm")


def metric_info(metric: str, api_unit: str | None = None) -> MetricInfo:
    """Display info for a live metric; guesses for metrics not in METRICS.

    The API's own unit wins over the table, so a metric that changes unit
    keeps working.
    """
    unit = UNITS.get(api_unit or "")
    known = METRICS.get(metric)
    if known is not None:
        if api_unit in LABEL_UNITS or unit is None or unit == known.unit:
            return known
        # Unit changed upstream: keep the name, re-derive class from the unit.
        dc, sc = _GUESS_BY_UNIT.get(unit, (None, "measurement"))
        return MetricInfo(known.name, dc, unit, sc, known.diagnostic, known.enabled)

    base = metric
    for suffix in _UNIT_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            break
    name = base.replace("_", " ").strip().capitalize()
    if api_unit in LABEL_UNITS or metric.endswith(("_code", "_flags", "_status")):
        return MetricInfo(name, None, None, None, True)
    if unit is None:
        return MetricInfo(name, None, None, "measurement", True)
    dc, sc = _GUESS_BY_UNIT.get(unit, (None, "measurement"))
    if dc == "energy" and not ("today" in metric or "total" in metric):
        sc = "total"
    return MetricInfo(name, dc, unit, sc, unit in ("s", "dBm"))


def _number(value: Any) -> float | int | str | None:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (int, float, str)):
        return value
    return None


def measurements(live: Any) -> dict[str, dict[str, Any]]:
    """{metric: {value, unit, measured_at, quality}} from a live payload."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(live, dict):
        return out
    for row in live.get("measurements") or []:
        if not isinstance(row, dict) or not isinstance(row.get("metric"), str):
            continue
        out[row["metric"]] = {
            "value": _number(row.get("value")),
            "unit": row.get("unit"),
            "measured_at": row.get("measured_at"),
            "quality": row.get("quality"),
        }
    for key in LIVE_TOP_LEVEL:
        val = live.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and key not in out:
            out[key] = {
                "value": val,
                "unit": "kWh",
                "measured_at": None,
                "quality": (
                    "estimated"
                    if key == "battery_stored_kwh" and live.get("stored_energy_estimated")
                    else None
                ),
            }
    return out


def live_ok(live: Any) -> bool:
    """Same test the Green Hero app uses before showing live readings."""
    return (
        isinstance(live, dict)
        and live.get("fresh") is not False
        and live.get("upstream_available") is not False
    )


def metric_value(live: Any, metric: str) -> Any:
    """State for one metric, or None if absent or not usable for its unit."""
    row = measurements(live).get(metric)
    if row is None:
        return None
    value = row["value"]
    info = metric_info(metric, row["unit"])
    if info.unit is not None or info.state_class is not None:
        if isinstance(value, str):
            try:
                value = float(value)
            except ValueError:
                return None
        if isinstance(value, float):
            value = round(value, 3)
    return value


# --- energy today (/v0/devices/{id}/energy, period=day) -------------------

# Series key -> sensor key. Names live in strings.json.
ENERGY_SERIES = {
    "solar": "energy_today_solar",
    "load": "energy_today_load",
    "import": "energy_today_import",
    "export": "energy_today_export",
    "self": "energy_today_self",
    "charge": "energy_today_charge",
    "discharge": "energy_today_discharge",
}


def summarize_energy(payload: Any, day: str) -> dict[str, Any] | None:
    """Day totals from an energy payload, without the 15-minute points.

    The full payload is ~200 kB; only the totals are kept.
    """
    if not isinstance(payload, dict):
        return None
    series: dict[str, dict[str, Any]] = {}
    for s in payload.get("series") or []:
        if not isinstance(s, dict) or not isinstance(s.get("key"), str):
            continue
        val = s.get("value")
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        points = s.get("points") or []
        series[s["key"]] = {
            "value": round(float(val), 3),
            "unit": s.get("unit"),
            "complete": s.get("complete"),
            "points": len(points),
            "last_point_end": points[-1].get("end") if points and isinstance(points[-1], dict) else None,
        }
    soc = payload.get("soc") if isinstance(payload.get("soc"), dict) else {}
    return {
        "date": day,
        "start": payload.get("start"),
        "end": payload.get("end"),
        "upstream_available": payload.get("upstream_available"),
        "series": series,
        "soc_mean": (
            round(soc["mean"], 1) if isinstance(soc.get("mean"), (int, float)) else None
        ),
    }


def hold_max(prev: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any] | None:
    """Never let a day's total go down within the same day.

    Green Hero re-aligns 15-minute points as late data arrives; a small dip
    would make HA's Energy dashboard see a meter reset and count the day
    twice. A new date resets as normal.
    """
    if new is None:
        return prev if prev is not None and prev.get("date") is not None else None
    if not prev or prev.get("date") != new.get("date"):
        return new
    out = {**new, "series": dict(new.get("series") or {})}
    for key, old in (prev.get("series") or {}).items():
        cur = out["series"].get(key)
        if cur is None:
            out["series"][key] = old
        elif cur["value"] < old["value"]:
            out["series"][key] = {**cur, "value": old["value"]}
    return out


def energy_value(summary: Any, series_key: str) -> float | None:
    if not isinstance(summary, dict):
        return None
    row = (summary.get("series") or {}).get(series_key)
    return row["value"] if row else None


# --- battery-status sources ------------------------------------------------


def source_system(source: str | None) -> str | None:
    """'sungrow:battery_power_w' -> 'sungrow'; FCR module ids are kept whole."""
    if not isinstance(source, str) or not source:
        return None
    return source.split(":", 1)[0] if ":" in source else source


def battery_source(battery: Any) -> str | None:
    """Which system supplies Green Hero's battery figures."""
    if not isinstance(battery, dict):
        return None
    sources = battery.get("sources") or {}
    if not isinstance(sources, dict):
        return None
    return source_system(sources.get("power") or sources.get("soc"))


def battery_source_attrs(battery: Any) -> dict[str, Any]:
    if not isinstance(battery, dict):
        return {}
    sources = battery.get("sources") if isinstance(battery.get("sources"), dict) else {}
    qualities = battery.get("qualities") if isinstance(battery.get("qualities"), dict) else {}
    return {
        "fcr_controller": any(
            isinstance(v, str) and v.startswith("balans.fcr") for v in sources.values()
        ),
        "sources": sources,
        "qualities": qualities,
    }


# --- smart control and settings --------------------------------------------


def smart_resources(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    return [r for r in payload.get("resources") or [] if isinstance(r, dict)]


def smart_resource_key(resource: dict[str, Any]) -> str | None:
    """Stable key: the device it controls, else the resource itself."""
    return resource.get("device_id") or resource.get("resource_id")


def smart_state(resource: Any) -> str | None:
    policy = resource.get("policy") if isinstance(resource, dict) else None
    return policy.get("state") if isinstance(policy, dict) else None


def smart_attrs(resource: Any) -> dict[str, Any]:
    if not isinstance(resource, dict):
        return {}
    policy = resource.get("policy") if isinstance(resource.get("policy"), dict) else {}
    attrs = {
        "enabled": policy.get("enabled"),
        "reason_codes": policy.get("reason_codes") or [],
        "executable": resource.get("executable"),
        "kind": resource.get("kind"),
        "provider": resource.get("provider"),
        "has_battery": resource.get("has_battery"),
    }
    return {k: v for k, v in attrs.items() if v is not None}


def settings_field(settings: Any, key: str) -> dict[str, Any] | None:
    if not isinstance(settings, dict):
        return None
    for f in settings.get("fields") or []:
        if isinstance(f, dict) and f.get("key") == key:
            return f
    return None


def control_mode(settings: Any) -> str | None:
    field = settings_field(settings, "active_mode")
    val = field.get("value") if field else None
    return str(val) if val is not None else None


def control_mode_attrs(settings: Any) -> dict[str, Any]:
    field = settings_field(settings, "active_mode") or {}
    label = None
    for c in field.get("choices") or []:
        if isinstance(c, dict) and c.get("value") == field.get("value"):
            label = c.get("label")
    attrs = {
        "label": label,
        "quality": field.get("quality"),
        "observed_at": field.get("observed_at"),
    }
    return {k: v for k, v in attrs.items() if v is not None}


# --- the device list ---------------------------------------------------------


def device_list(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        return []
    return [d for d in payload if isinstance(d, dict) and d.get("device_id")]


def manufacturer(device: dict[str, Any]) -> str:
    provider = device.get("provider") or ""
    return PROVIDERS.get(provider, provider.replace("_", " ").title() or "Green Hero")


def device_name(device: dict[str, Any]) -> str:
    """'Green Hero Sungrow': prefixed so entity ids don't clash with a local
    (Modbus) integration for the same inverter."""
    base = device.get("name") or manufacturer(device)
    return f"Green Hero {base}"
