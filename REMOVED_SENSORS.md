# Removed sensors

Sensors that were added in v0.2.6 and removed in v0.2.7 because Green Hero
returns no data for them. Checked against the integration's diagnostics on a
live install (place in SE3) on 2026-10-17.

If Green Hero starts filling these fields, a sensor can come back by restoring
its `GreenHeroSensorDescription` in `sensor.py` (see git history for v0.2.6,
commit `9be1560`) and its name in `strings.json` / `translations/en.json`.
Check the raw data first: Settings → Devices & services → Green Hero → ⋮ →
*Download diagnostics*.

## Live power (from `/v0/battery-status`) - restored in v0.3.0

**Update 2026-11-22:** Green Hero fills these fields now, from the inverter's
cloud link instead of the FCR controller, so the four sensors are back in
v0.3.0 (same keys, so the old entity ids return), with Self-consumption power
and Battery stored energy added:

```json
{"stored_energy_kwh": 0.2, "soc": 2.0, "power": -0.0,
 "grid_import_power": 1.813, "grid_export_power": 0.0,
 "load_power": 1.785, "production_power": 0.0, "self_consumption_power": 0.0,
 "sources": {"soc": "sungrow:battery_soc_percent", "power": "sungrow:battery_power_w",
             "load_power": "sungrow:load_power_w", "...": "..."},
 "qualities": {"soc": "measured", "self_consumption_power": "derived", "...": "..."}}
```

Each sensor carries its `source` and `quality` as attributes, and the new
*Battery data source* diagnostic shows which system supplies the data
(`sungrow` now, `balans.fcr.flextools.733` on 2026-10-17).

On 2026-10-17 Green Hero only filled `soc` and `power`; every other field was
`null`:

```json
{"soc": 78.0, "power": -3.909,
 "grid_import_power": null, "grid_export_power": null,
 "load_power": null, "production_power": null,
 "sources": {"soc": "balans.fcr.flextools.733", "power": "balans.fcr.flextools.90"}}
```

| Sensor | Field | Status |
|---|---|---|
| Solar power | `production_power` | restored in v0.3.0 |
| House power | `load_power` | restored in v0.3.0 |
| Grid import power | `grid_import_power` | restored in v0.3.0 |
| Grid export power | `grid_export_power` | restored in v0.3.0 |

The `sources` values suggest battery data comes from the battery's grid-balancing
(FCR) service, not from a meter, which would explain why there are no meter
readings here.

## Today (from `/v0/overview/day`)

Every flow in the day total is `null`, for both `currency` and `energy`:

```json
{"P_B": null, "P_L": null, "P_G": null, "B_L": null, "B_G": null, "G_L": null, "L": null}
```

The integration no longer requests the day overview at all. Still empty on
2026-11-22.

v0.3.0 adds today's figures per device instead, from
`/v0/devices/{id}/energy?period=day` (solar, house, grid import and export,
battery charge and discharge, in 15-minute steps). That needs an inverter or
Green Balance module linked to Green Hero; the place-level day overview
stays empty.

| Sensor | Value used |
|---|---|
| Cost today | `G_L` (currency) |
| Energy today | `L`, or `G_L + P_L + B_L` |
| Grid import today | `G_L` (energy) |
| Grid export today | `P_G + B_G` (energy) |
| Solar production today | `P_L + P_B + P_G` (energy) |
| Export earnings today | `P_G + B_G` (currency) |

The month overview does contain a per-day list (`days`, e.g. 17 entries up to
the 17th), so a "yesterday" or "latest day" sensor could be built from that
instead if it's wanted.

## Solar and battery energy (from `/v0/overview/lifetime`)

Solar-to-home and every battery flow are `null` in every period, including all
27 months of lifetime data. Only grid import (`G_L`), export (`P_G`) and total
use (`L`) are reported.

| Sensor | Flows needed |
|---|---|
| Solar production lifetime | `P_L + P_B + P_G` |
| Battery charged lifetime | `P_B` |
| Battery discharged lifetime | `B_L + B_G` |

Still `null` on 2026-11-22. The per-device energy endpoint also has
`period=month|year|lifetime`, but it only counts from when the inverter was
linked to Green Hero (`since_connection: true`; for a Sungrow linked in
November 2026 the lifetime solar total was 42.8 kWh). Lifetime sensors from
it would be misleading, so they're not added.

## Other observations (sensors kept)

- **Cost this month = Cost this year (621.63 SEK).** In the year data, grid cost
  (`G_L`) is `null` for every month before October 2026, so the year total only
  covers this month. Export earnings do go back further (1,612.88 SEK for the
  year), so this is Green Hero's data, not a parsing problem.
- **Energy lifetime = Grid import lifetime.** Green Hero's total use (`L`)
  equals grid import (`G_L`) because it doesn't report solar or battery
  supplying the home. Both are kept; use *Grid import lifetime* in the Energy
  dashboard.
- **Cheapest hour today** is really the cheapest 15-minute slot.
