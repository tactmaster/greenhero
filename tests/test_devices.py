"""Offline tests for devices.py: saved (redacted) API responses through the
parsing used by the device sensors. No Home Assistant needed.

    python tests/test_devices.py      (or: pytest tests)

Fixtures: live_sungrow, devices, energy_day, battery_status and smart_control
are real responses from November 2026 with ids, names and serial numbers
replaced by dummies (energy_day keeps only the last 3 points per series).
live_green_balance and settings_green_balance are made up from the web app's
parser, as no such device was available.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "greenhero"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Load devices.py on its own: the package __init__ needs Home Assistant.
_spec = importlib.util.spec_from_file_location("gh_devices", COMPONENT / "devices.py")
devices = importlib.util.module_from_spec(_spec)
sys.modules["gh_devices"] = devices
_spec.loader.exec_module(devices)


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf8"))


DEV = "00000000-0000-4000-8000-0000000000d1"


def test_device_list():
    devs = devices.device_list(load("devices.json"))
    assert len(devs) == 1
    assert devices.manufacturer(devs[0]) == "Sungrow"
    assert devices.device_name(devs[0]) == "Green Hero Inverter"
    assert devices.device_name({"device_id": "x", "provider": "huawei"}) == "Green Hero Huawei"
    assert devices.manufacturer({"provider": "green_balance"}) == "Green Hero"
    assert devices.manufacturer({"provider": "new_brand"}) == "New Brand"
    assert devices.device_list({"detail": "nope"}) == []
    assert devices.device_list([{"name": "no id"}]) == []


def test_live_sungrow():
    live = load("live_sungrow.json")
    rows = devices.measurements(live)
    assert set(rows) == {
        "solar_power_w", "load_power_w", "grid_import_power_w",
        "grid_export_power_w", "battery_charge_power_w",
        "battery_discharge_power_w", "battery_soc_percent",
        "self_consumption_power_w", "battery_power_w", "grid_net_power_w",
        "battery_stored_kwh", "battery_capacity_kwh",
    }
    assert devices.live_ok(live)
    assert devices.metric_value(live, "load_power_w") > 0
    assert devices.metric_value(live, "battery_soc_percent") == 2.0
    assert devices.metric_value(live, "battery_capacity_kwh") == 10.0
    assert rows["battery_stored_kwh"]["quality"] == "estimated"
    assert rows["self_consumption_power_w"]["quality"] == "derived"
    assert devices.metric_value(live, "not_there") is None

    info = devices.metric_info("solar_power_w", "W")
    assert (info.name, info.device_class, info.unit, info.state_class) == (
        "Solar power", "power", "W", "measurement",
    )
    soc = devices.metric_info("battery_soc_percent", "%")
    assert (soc.device_class, soc.unit) == ("battery", "%")
    stored = devices.metric_info("battery_stored_kwh", "kWh")
    assert (stored.device_class, stored.state_class) == ("energy_storage", "measurement")


def test_live_stale_or_offline():
    live = load("live_sungrow.json")
    assert not devices.live_ok({**live, "fresh": False})
    assert not devices.live_ok({**live, "upstream_available": False})
    assert not devices.live_ok(None)
    assert devices.measurements(None) == {}
    assert devices.measurements({"measurements": [{"value": 1}]}) == {}


def test_live_green_balance_generic():
    live = load("live_green_balance.json")
    rows = devices.measurements(live)
    assert devices.metric_value(live, "battery_power_w") == -3909.0
    assert devices.metric_value(live, "grid_frequency_hz") == 49.98

    freq = devices.metric_info("grid_frequency_hz", "Hz")
    assert (freq.device_class, freq.unit) == ("frequency", "Hz")
    temp = devices.metric_info("cell_max_temp_c", rows["cell_max_temp_c"]["unit"])
    assert (temp.device_class, temp.unit, temp.diagnostic) == ("temperature", "°C", True)
    code = devices.metric_info("inverter_status_code", "code")
    assert (code.unit, code.state_class, code.diagnostic) == (None, None, True)
    assert devices.metric_value(live, "inverter_status_code") == 3
    flags = devices.metric_info("fault_flags", "flags")
    assert flags.unit is None and flags.state_class is None
    uptime = devices.metric_info("ems_uptime_seconds", "s")
    assert (uptime.device_class, uptime.unit, uptime.enabled) == ("duration", "s", False)
    cycles = devices.metric_info("cycles", "count")
    assert (cycles.unit, cycles.state_class) == (None, "total_increasing")
    rssi = devices.metric_info("network_rssi_dbm", "dBm")
    assert (rssi.device_class, rssi.unit) == ("signal_strength", "dBm")
    today = devices.metric_info("solar_energy_today_kwh", "kWh")
    assert (today.device_class, today.state_class) == ("energy", "total_increasing")
    # bools become on/off text
    assert devices.metric_value(live, "online") == "on"

    # Metrics nobody has listed yet still get a sensor.
    unknown = devices.metric_info("future_widget_power_w", "W")
    assert unknown.name == "Future widget power"
    assert (unknown.device_class, unknown.unit) == ("power", "W")
    assert devices.metric_value(live, "future_widget_power_w") == 12.5
    status = devices.metric_info("future_mode_status", None)
    assert (status.unit, status.state_class, status.diagnostic) == (None, None, True)
    assert devices.metric_value(live, "future_mode_status") == "idle"

    # A known metric whose unit changes upstream keeps its name, new unit.
    kw = devices.metric_info("solar_power_w", "kW")
    assert (kw.name, kw.device_class, kw.unit) == ("Solar power", "power", "kW")
    # Text in a numeric metric is dropped rather than breaking HA.
    bad = {"measurements": [{"metric": "solar_power_w", "value": "n/a", "unit": "W"}]}
    assert devices.metric_value(bad, "solar_power_w") is None
    ok = {"measurements": [{"metric": "solar_power_w", "value": "12.34567", "unit": "W"}]}
    assert devices.metric_value(ok, "solar_power_w") == 12.346


def test_energy_today():
    summary = devices.summarize_energy(load("energy_day.json"), "2026-11-22")
    assert summary["date"] == "2026-11-22"
    assert set(summary["series"]) == set(devices.ENERGY_SERIES)
    assert devices.energy_value(summary, "solar") == 12.0
    assert devices.energy_value(summary, "import") == 38.6  # float noise rounded
    assert devices.energy_value(summary, "load") == 49.8
    assert devices.energy_value(summary, "export") == 0.1
    assert devices.energy_value(summary, "nope") is None
    assert summary["series"]["solar"]["complete"] is False
    assert summary["series"]["solar"]["points"] == 3  # a count, not the points
    assert summary["soc_mean"] == 25.2
    assert devices.summarize_energy({"detail": "x"}, "2026-11-22")["series"] == {}
    assert devices.summarize_energy(None, "2026-11-22") is None


def test_energy_never_drops_within_a_day():
    def summ(day, **vals):
        return {"date": day, "series": {k: {"value": v} for k, v in vals.items()}}

    prev = summ("2026-11-22", solar=12.0, load=49.8)
    held = devices.hold_max(prev, summ("2026-11-22", solar=11.9, load=50.1))
    assert devices.energy_value(held, "solar") == 12.0  # dip ignored
    assert devices.energy_value(held, "load") == 50.1
    # A series missing from one response keeps its last value.
    held = devices.hold_max(prev, summ("2026-11-22", load=50.0))
    assert devices.energy_value(held, "solar") == 12.0
    # New day: resets.
    held = devices.hold_max(prev, summ("2026-11-23", solar=0.0, load=0.4))
    assert devices.energy_value(held, "solar") == 0.0
    assert devices.hold_max(None, None) is None
    assert devices.hold_max(prev, None) == prev


def test_battery_source():
    now = load("battery_status.json")
    assert devices.battery_source(now) == "sungrow"
    attrs = devices.battery_source_attrs(now)
    assert attrs["fcr_controller"] is False
    assert attrs["sources"]["load_power"] == "sungrow:load_power_w"
    assert attrs["qualities"]["self_consumption_power"] == "derived"
    # The fields REMOVED_SENSORS.md found empty are filled now.
    for key in ("load_power", "production_power", "grid_import_power",
                "grid_export_power", "self_consumption_power", "stored_energy_kwh"):
        assert isinstance(now[key], (int, float)), key

    old = load("battery_status_fcr.json")
    assert devices.battery_source(old) == "balans.fcr.flextools.90"
    assert devices.battery_source_attrs(old)["fcr_controller"] is True
    assert devices.battery_source(None) is None
    assert devices.battery_source({"soc": 1}) is None


def test_smart_control():
    res = devices.smart_resources(load("smart_control.json"))
    assert len(res) == 1
    assert devices.smart_resource_key(res[0]) == DEV
    assert devices.smart_state(res[0]) == "off"
    attrs = devices.smart_attrs(res[0])
    assert attrs["enabled"] is False
    assert attrs["reason_codes"] == ["resource_not_commissioned"]
    assert attrs["provider"] == "sungrow"
    assert "has_battery" not in attrs  # null upstream
    assert devices.smart_resources({"detail": "x"}) == []
    assert devices.smart_state(None) is None


def test_control_mode():
    settings = load("settings_green_balance.json")
    assert devices.control_mode(settings) == "frequency_regulation"
    attrs = devices.control_mode_attrs(settings)
    assert attrs["label"] == "Frequency regulation"
    assert devices.control_mode(None) is None
    assert devices.control_mode({"detail": "Sungrow settings are not enabled"}) is None


def test_strings_cover_every_name():
    strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf8"))
    en = json.loads((COMPONENT / "translations" / "en.json").read_text(encoding="utf8"))
    assert strings == en
    names = strings["entity"]["sensor"]
    for metric, info in devices.METRICS.items():
        assert names[metric]["name"] == info.name, metric
    for key in [*devices.ENERGY_SERIES.values(), "smart_control", "control_mode",
                "battery_data_source", "solar_power", "load_power",
                "grid_import_power", "grid_export_power",
                "self_consumption_power", "battery_stored_energy"]:
        assert key in names, key
    assert "live_interval" in strings["options"]["step"]["init"]["data"]


def test_fixtures_hold_no_private_data():
    uuid = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    for path in FIXTURES.glob("*.json"):
        text = path.read_text(encoding="utf8")
        for found in uuid.findall(text):
            assert found.startswith("00000000-0000-4000-8000-"), (path.name, found)
        for key in ("serial_number", "name", "label"):
            for value in re.findall(rf'"{key}": "([^"]*)"', text):
                assert value in {"SN-DUMMY", "Inverter", "Module", "Mode",
                                 "Green Balance", "Self-consumption",
                                 "Frequency regulation"}, (path.name, key, value)
        for word in ("latitude", "longitude", "street", "postal_code", "email"):
            assert word not in text, (path.name, word)


if __name__ == "__main__":
    failed = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except Exception as err:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {err!r}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
