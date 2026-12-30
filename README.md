# Green Hero for Home Assistant

Unofficial [HACS](https://hacs.xyz/) custom integration for the
[Green Hero](https://www.greenhero.com/en/app/) energy app (Green Hero AB, Sweden).

It reads your data from the same private API the Green Hero web app uses
(`app.greenhero.com/api/v0`) and exposes it as Home Assistant sensors.

> **Unofficial & unsupported.** Not affiliated with or endorsed by Green Hero AB.
> The API is private and may change or break at any time. Read-only usage only.
>
> **Written by Claude.** The code, tests and docs were written by
> [Claude](https://claude.ai), Anthropic's AI assistant, directed and tested
> by the maintainer.

## What's new

### 0.3.3

- **Logging in again now sticks the first time.** The running integration
  could overwrite the new login with the old one, so Home Assistant asked
  twice.
- A refused access token is replaced and tried once more before you're asked
  to log in again.
- A renewed login token is saved right away, even when Green Hero's data
  can't be loaded, so a restart at a bad moment no longer costs you the login.
- The login dialog says so when Green Hero can't be reached, instead of
  showing an unknown error.
- "Today" and "tomorrow" follow Home Assistant's time zone. They followed the
  system clock, which is UTC in many containers, so prices could show the wrong
  day around midnight.

### 0.3.2

- **Re-login prompt.** If Green Hero rejects the login (the refresh token was
  revoked or expired, or the API answers 401), Home Assistant now asks you to
  log in again instead of leaving the sensors unavailable. See
  [When the login stops working](#when-the-login-stops-working).
- A short outage of Green Hero's login service (rate limit or server error)
  no longer counts as a failed login. The integration retries on the next
  update.
- The refresh token field in the setup dialog is a password field.
- Needs Home Assistant 2025.1 or newer.

### 0.3.0

Inverter and battery data from Green Hero's link to your equipment, for
people who can't read their inverter locally (no Modbus or local API):

- **One device per inverter / Green Balance module** with live power,
  battery charge and whatever else Green Hero reports for it, about every
  2 minutes.
- **Today's energy** per flow (solar, house, grid import and export, battery
  charge and discharge), usable in the Energy dashboard.
- **House, solar and grid power** on the main device again: Green Hero now
  fills these in `/v0/battery-status` (see [REMOVED_SENSORS.md](REMOVED_SENSORS.md)).
- **Battery data source**, **Smart control** and **Control mode**
  diagnostics: which system feeds Green Hero, and whether Green Hero
  controls the battery.

Everything stays read-only: the integration never calls the endpoints that
send commands to the inverter or switch smart control on or off.

## Entities

**Battery** (from `/v0/battery-status`, every 5 minutes)
- Battery charge (%) and Battery power (kW)
- Solar power, House power, Grid import power, Grid export power and
  Self-consumption power (kW), Battery stored energy (kWh). Each has the
  `source` Green Hero used (e.g. `sungrow:solar_power_w`) as an attribute
- Battery data source (diagnostic): `sungrow`, `huawei`, ... when the figures
  come from the inverter's cloud, or the controller's id (e.g.
  `balans.fcr.flextools.733`) when they come from Green Hero's FCR
  controller. Attribute `fcr_controller` is true in that case

**Spot price (incl. future)**
- Spot price now (SEK/kWh) — with `prices_today` / `prices_tomorrow` arrays and
  `min` / `max` / `average` as attributes (the day-ahead prices live here)
- Cheapest / peak price today, and Cheapest hour today (a timestamp)
- `binary_sensor` **Electricity cheap now** — on when the current price is at or
  below today's average (handy for charging automations)

**Cost & energy** (from `/v0/overview`)
- Cost this month / this year (SEK): what the electricity you took from the
  grid cost
- Energy lifetime (kWh): total household use as Green Hero reports it
- Each one has the full breakdown as attributes: `from_grid`, `from_solar`,
  `from_battery`, `solar_to_battery`, `solar_to_grid`, `battery_to_grid`,
  `total_use`, `exported`

- Export earnings this month / this year (SEK)

**Energy dashboard** (kWh, `total_increasing`)
- Grid import lifetime and Grid export lifetime

**Real grid cost** (needs your tariff, see below)
- Import price now (SEK/kWh): spot × 1.25 VAT + transfer fee + energy tax.
  What a kWh from the grid costs right now, apart from Green Hero's own
  charges (see [below](#what-green-hero-charges-on-top-of-the-spot-price))
- Export price now (SEK/kWh): spot + any extra paid for exported power
- Grid fees this month / this year (SEK): imported kWh × (transfer fee +
  energy tax) + fixed grid fee
- Net electricity cost this month (SEK): Green Hero import cost + grid fees −
  export earnings

**Per device** (inverter or Green Balance module, one Home Assistant device
each, named e.g. *Green Hero Sungrow*)

| Entities | From | How often |
|---|---|---|
| Live readings: Solar power, House power, Grid import / export power, Net grid power, Battery power, Battery charge / discharge power, Battery charge (%), Self-consumption power (W), Battery stored energy and Battery capacity (kWh) | `/v0/devices/{id}/live` | every 2 minutes (option) |
| Solar production, House consumption, Grid import, Grid export, Solar self-consumption (solar not exported), Battery charge and Battery discharge **today** (kWh, `total_increasing`, resets about 20 minutes after midnight) | `/v0/devices/{id}/energy` | every 15 minutes |
| Smart control (diagnostic): `off`, ... with `enabled` and `reason_codes` (e.g. `resource_not_commissioned`) | `/v0/smart-control/resources` | every 30 minutes |
| Control mode: `green_balance`, `self_consumption`, `peak_shaving`, `valley_shifting` or `frequency_regulation` | `/v0/devices/{id}/settings` | hourly, only if Green Hero has the settings link enabled |

Live sensors are created only for what your device actually reports. The
Green Hero app knows many more metrics (grid frequency, battery health, cell
temperatures, status codes, fault flags, ..., apparently for Green Balance
modules); those get sensors too when a device reports them, and a metric
Green Hero adds later gets a sensor with a name guessed from its id.
Status codes and flags are diagnostic entities. Live sensors show
*unavailable* when Green Hero says its readings are stale, as the Green Hero
app does.

For the Energy dashboard use *Grid import today* / *Grid export today* (or
the lifetime sensors), *Solar production today*, and *Battery charge today* /
*Battery discharge today*. A day's total never goes down within the day, so a
late correction from Green Hero can't make Home Assistant count the day twice.
The totals reset about 20 minutes after midnight, once the last quarter-hour
of the day is in.

**Which data needs which hardware**

| Data | Needs |
|---|---|
| Spot prices, costs, export earnings, grid lifetime totals | A Green Hero electricity contract |
| Battery charge and power | A battery Green Hero can see (Green Balance module or a linked inverter) |
| House / solar / grid power, battery stored energy | An inverter linked to Green Hero (Sungrow, Huawei or Sigenergy cloud) or a Green Balance module |
| Per-device live readings and today's energy | Same: a device listed in the Green Hero app |
| Control mode | Green Hero's settings link for your inverter (most systems: not enabled, so no sensor) |

If Home Assistant already reads your inverter locally (e.g. Sungrow over
Modbus), set the live interval to 0 under **Configure**: the local data is
fresher, and today's energy and the diagnostics still work.

Today's figures from `/v0/overview/day` and the solar and battery flows in the
yearly / lifetime overview are still empty; see
[REMOVED_SENSORS.md](REMOVED_SENSORS.md).

Spot prices come from the API in öre/kWh and are shown in SEK/kWh.

**Diagnostics**: Settings → Devices & services → Green Hero → ⋮ →
*Download diagnostics* gives the raw API data behind every sensor (refresh
token, location, place and device ids, serial numbers and device names
removed).

Not included on purpose: invoices, account, notifications and weather.

## Grid fees and tariffs

In Sweden every imported kWh pays the grid company's transfer fee and energy
tax on top of the electricity itself, all with 25% VAT. An exported kWh only
earns about the spot price (plus a few öre of nätnytta at some grid companies),
and the 60 öre/kWh tax credit for exported power ended on 1 January 2026.
Using your own solar or battery power is therefore worth the full import price,
not just the spot price.

Green Hero is the electricity supplier, so its import cost covers the
electricity but not the grid company's charges. Set your rates under
**Settings → Devices & services → Green Hero → Configure**:

| Setting | Unit | Example (Ellevio, from 1 June 2026) |
|---|---|---|
| Grid transfer fee | öre/kWh incl. VAT | 26 |
| Energy tax | öre/kWh incl. VAT | 45.0 (default, the 2026 rate) |
| Fixed grid fee | SEK/month | 590 for a 20 A fuse |
| Paid extra for exported power | öre/kWh | 0 if none |
| Live readings every | minutes | 2 (0 = off) |

Rates are per grid company and change, so check your own price list. Yearly
grid fees use today's rates for the whole year.

### What Green Hero charges on top of the spot price

Green Hero's invoices add their own charges to the spot price. On invoices
from October 2025 to September 2026 these were (excl. VAT):

| | Import (consumption) | Export (production) |
|---|---|---|
| Per kWh | Variable costs ("Rörliga kostnader", 19.5–20.4 öre, changes monthly) + fixed markup ("Fast påslag", 1.44 öre) ≈ **21.4 öre** | Spot minus a balance fee ("Avgift balansansvar", ~3.4 öre) |
| Per month | 47.20 SEK monthly fee + 12 SEK Green Balance (74 SEK incl. VAT) | 12 SEK monthly fee (15 SEK incl. VAT) |

The API doesn't expose these rates (only the contract name, e.g. "TimPris -
Bra Miljöval"), so they can't be read automatically. How that affects the
sensors:

- **Cost this month / this year** and **Net electricity cost this month**
  already include the per-kWh charges: Green Hero's import cost estimate covers
  spot + charges + VAT. It runs a few percent above the invoice and leaves out
  the monthly fees, so the real bill is about 89 SEK/month higher.
- **Export earnings** for past months are the invoiced amounts, net of the
  balance fee and monthly fee. The current month is Green Hero's estimate.
- **Import price now** leaves out Green Hero's charges, so it reads about
  27 öre/kWh (21.4 öre + VAT) below the full price. It's still fine for
  comparing hours or deciding between using and exporting your own power,
  since the charge is the same every hour.
- **Export price now** doesn't subtract the ~3.4 öre balance fee.

## Showing future (day-ahead) prices

Core Home Assistant history only plots the past, so day-ahead prices are exposed
as **attributes** on `sensor.green_hero_spot_price_now` and plotted with the
[ApexCharts card](https://github.com/RomRider/apexcharts-card) (HACS):

```yaml
type: custom:apexcharts-card
graph_span: 48h
span:
  start: day
now:
  show: true
  label: Now
header:
  show: true
  title: Spot price (today + tomorrow)
series:
  - entity: sensor.green_hero_spot_price_now
    name: Price
    type: column
    data_generator: |
      const t = entity.attributes.prices_today || [];
      const m = entity.attributes.prices_tomorrow || [];
      return [...t, ...m].map(p => [new Date(p.start).getTime(), p.price]);
```

Adjust the entity id to match your install.

## Installation

Needs Home Assistant 2025.1 or newer.

1. In HACS, search for **Green Hero** and download it.
2. Restart Home Assistant.
3. **Settings → Devices & Services → Add Integration → Green Hero**.

If HACS doesn't list it yet, add it as a custom repository first: HACS → ⋮ →
**Custom repositories** → `https://github.com/tactmaster/greenhero`, type
**Integration**.

## Authentication

Green Hero logs in through Auth0. When you add the integration you get two options:

### Log in with browser (recommended)

Use a browser on a computer (Chrome, Edge or Firefox).

1. **Sign in** (skip if you're already logged in to Green Hero in that
   browser): click **Sign in to Green Hero** in the dialog and sign in (Google
   works). You'll end on a blank page. That's expected.
2. **Get the code**: copy the line in the dialog that starts with
   `view-source:`, paste it into the address bar and press Enter. You'll see a
   short page of code.
3. Press **Ctrl+A**, **Ctrl+C** (Cmd on a Mac) and paste the whole page into
   the dialog.

Nothing redirects, so there's no rush. If it says the code expired, reload the
`view-source:` page and paste again; each load gives a fresh code.

Home Assistant exchanges that code for its **own** refresh token (a separate
token family from the web/phone apps), then mints short-lived access tokens from
it automatically and rotates it in the background. You log in once.

**Why `view-source:`?** Auth0 only allows this client to send the code back to
`app.greenhero.com`. Loading that page starts the Green Hero web app, which
moves to another page and loses the code before you can copy it. Instead, the
links use Auth0's `web_message` mode: Auth0 answers with a small page on
`login.greenhero.com` that holds the code and never redirects. With
`prompt=none`, a browser that's already signed in gets that page immediately,
and `view-source:` shows it as copyable text.

### Paste a refresh token (advanced)

Pull the `refresh_token` from a logged-in web session (browser console, the
`@@auth0spajs@@` localStorage entry) and paste it. **Caveat:** refresh tokens
rotate and are single-use. If the web app keeps running it will rotate the shared
token and break Home Assistant, so prefer the browser login above. Do **not**
run the `tools/` scripts with a token you also give Home Assistant — that
consumes it.

### When the login stops working

If Green Hero rejects Home Assistant's login, for example because the refresh
token was revoked, expired or used by something else, Home Assistant flags
Green Hero under **Settings → Devices & services** as needing attention, with
a button to log in again. Use either option above. Your sensors,
history and settings stay as they are.

A short outage of Green Hero's login service doesn't trigger this: the
sensors show *unavailable* until the next successful update.

## Live polling

Green Hero refreshes live readings about once a minute. The integration asks
every 2 minutes by default: close enough to live for dashboards, half the
requests of matching Green Hero's rate. Set 1–60 minutes, or 0 to switch
live readings off, under **Configure**. Live readings have their own update
cycle, so a slow or failing live request never holds up the other sensors.
The rest is polled every 5 minutes, and the slower device data less often
(today's energy every 15 minutes, as it comes in 15-minute steps; smart
control every 30 minutes; the device list and control mode hourly).

## Development helpers

The `tools/` directory contains standalone scripts used to explore the API
(no Home Assistant required): `client.py`, `try_it.py`, `pkce_login.py`, `refresh_login.py`,
`device_login.py`. They use only the public Auth0 client id.

Tests: `python tests/test_devices.py` runs the device parsing against saved,
redacted API responses in `tests/fixtures` (no Home Assistant needed).
`python -m pytest tests` with `pytest-homeassistant-custom-component`
installed also sets up the integration with a mocked API: sensors, the
re-login prompt, and the setup dialog. That package doesn't install on
Windows (it needs a C compiler), so use Linux, WSL, or the **Tests** job that
runs on every push in GitHub Actions, alongside Hassfest and the HACS check.

## Disclaimer

Provided as-is under the MIT License. Use at your own risk.
