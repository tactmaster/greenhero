"""Spot-price helpers shared by the sensor/binary_sensor platforms.

The API returns {"prices": [[unix_seconds, value], ...], "min", "max",
"average"}, prices in öre/kWh. Also tolerates ISO timestamps and dict entries in case it shifts.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from homeassistant.util import dt as dt_util

# The API (and the Green Hero app) quote spot prices in öre/kWh; HA gets SEK/kWh.
ORE_PER_SEK = 100


def _today() -> dt.date:
    """Today in Home Assistant's time zone; the system's may differ (UTC in
    many containers)."""
    return dt_util.now().date()


def iter_prices(data: dict[str, Any]):
    """Yield (aware-datetime, float) from the spot-prices payload."""
    sp = data.get("spot_prices") or {}
    rows = sp.get("prices") or sp.get("values") or []
    for item in rows:
        ts = val = None
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            ts, val = item[0], item[1]
        elif isinstance(item, dict):
            ts = item.get("timestamp") or item.get("start") or item.get("time")
            val = item.get("value") if item.get("value") is not None else item.get("price")
        if ts is None or val is None:
            continue
        try:
            if isinstance(ts, (int, float)):
                # The API sends Unix seconds (the SPA compares with Date.now()/1e3).
                if ts > 1e11:  # tolerate milliseconds too
                    ts = ts / 1000
                t = dt_util.as_local(dt_util.utc_from_timestamp(ts))
            else:
                t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                if t.tzinfo is None:
                    t = t.replace(tzinfo=dt_util.get_default_time_zone())
            yield t, float(val) / ORE_PER_SEK
        except (ValueError, TypeError, OverflowError, OSError):
            continue


def sorted_prices(data: dict[str, Any]) -> list[tuple[dt.datetime, float]]:
    return sorted(iter_prices(data), key=lambda p: p[0])


def current_price(data: dict[str, Any]) -> float | None:
    now = dt_util.now()
    best = None
    for t, v in iter_prices(data):
        if t <= now and (best is None or t > best[0]):
            best = (t, v)
    return best[1] if best else None


def _by_day(data: dict[str, Any], day: dt.date) -> list[tuple[dt.datetime, float]]:
    return [(t, v) for t, v in sorted_prices(data) if dt_util.as_local(t).date() == day]


def day_rows(data: dict[str, Any], offset: int = 0) -> list[dict[str, Any]]:
    """Prices for today (offset 0) or tomorrow (offset 1) as [{start, price}]."""
    day = _today() + dt.timedelta(days=offset)
    return [{"start": t.isoformat(), "price": v} for t, v in _by_day(data, day)]


def stats_today(data: dict[str, Any]) -> dict[str, float]:
    vals = [v for _, v in _by_day(data, _today())]
    if not vals:
        # fall back to payload-level stats if present
        sp = data.get("spot_prices") or {}
        return {
            k: round(sp[k] / ORE_PER_SEK, 4)
            for k in ("min", "max", "average")
            if isinstance(sp.get(k), (int, float))
        }
    return {"min": min(vals), "max": max(vals), "average": round(sum(vals) / len(vals), 4)}


def cheapest_today(data: dict[str, Any]) -> tuple[dt.datetime, float] | None:
    rows = _by_day(data, _today())
    return min(rows, key=lambda p: p[1]) if rows else None


def peak_today(data: dict[str, Any]) -> tuple[dt.datetime, float] | None:
    rows = _by_day(data, _today())
    return max(rows, key=lambda p: p[1]) if rows else None


def is_cheap_now(data: dict[str, Any]) -> bool | None:
    """True when the current price is at/below today's average."""
    cur = current_price(data)
    avg = stats_today(data).get("average")
    if cur is None or avg is None:
        return None
    return cur <= avg
