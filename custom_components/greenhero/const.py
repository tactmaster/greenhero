"""Constants for the Green Hero integration."""
from datetime import timedelta

DOMAIN = "greenhero"

# API
API_BASE = "https://app.greenhero.com/api"

# Auth0 (custom domain). These are PUBLIC values from the SPA, not secrets.
AUTH0_DOMAIN = "https://login.greenhero.com"
AUTH0_TOKEN_URL = f"{AUTH0_DOMAIN}/oauth/token"
AUTH0_DEVICE_CODE_URL = f"{AUTH0_DOMAIN}/oauth/device/code"
# Backend accepts tokens whose iss is the canonical tenant; send this header.
OPENID_ISSUER = "https://login.greenhero.com/"
AUTH0_SCOPE = "openid profile email offline_access"
AUTH0_REDIRECT_URI = "https://app.greenhero.com"

# TODO: fill from the login.greenhero.com/authorize request (public values).
AUTH0_CLIENT_ID = "s37BNkGesz6HLgWo8vLtVZcFl3iL5eUa"
AUTH0_AUDIENCE = ""

UPDATE_INTERVAL = timedelta(minutes=5)
CONF_REFRESH_TOKEN = "refresh_token"

# Device data (inverter / Green Balance module). The slow sources ride on the
# 5-minute coordinator but are only fetched when due.
DEVICES_INTERVAL = timedelta(hours=1)  # the device list rarely changes
SMART_CONTROL_INTERVAL = timedelta(minutes=30)
SETTINGS_INTERVAL = timedelta(hours=1)  # control mode; 409 when not enabled
# Today's kWh come in 15-minute steps and a response grows to ~250 kB by the
# evening (~11 kB gzipped), so fetching more often than that gains nothing.
ENERGY_INTERVAL = timedelta(minutes=15)
# Keep reading yesterday until this long after midnight, so the last
# quarter-hour of the day is counted before the totals reset.
ENERGY_DAY_LAG = timedelta(minutes=20)
# Live readings: Green Hero refreshes them about once a minute. Polled by a
# separate coordinator so a slow or failing live call never holds up the rest.
CONF_LIVE_INTERVAL = "live_interval"  # minutes, 0 = off
DEFAULT_LIVE_INTERVAL = 2

# Units (Swedish market)
CURRENCY = "SEK"
PRICE_UNIT = "SEK/kWh"

# Tariff options (set per grid company under Configure). Per-kWh rates are in
# öre/kWh including VAT, as private-customer price lists show them.
CONF_TRANSFER_FEE = "transfer_fee"  # grid company överföringsavgift
CONF_ENERGY_TAX = "energy_tax"  # energiskatt
CONF_FIXED_GRID_FEE = "fixed_grid_fee"  # grid company fast avgift, SEK/month
CONF_EXPORT_COMPENSATION = "export_compensation"  # nätnytta + supplier bonus
VAT_RATE = 0.25
DEFAULT_OPTIONS = {
    CONF_TRANSFER_FEE: 0.0,
    CONF_ENERGY_TAX: 45.0,  # 2026: 36.0 öre + 25% VAT
    CONF_FIXED_GRID_FEE: 0.0,
    CONF_EXPORT_COMPENSATION: 0.0,
    CONF_LIVE_INTERVAL: DEFAULT_LIVE_INTERVAL,
}
