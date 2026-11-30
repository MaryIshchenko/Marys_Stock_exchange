"""Event radar: real-world themes (weather, geopolitics, seasons) -> small score tilts.

How it works
  * THEMES is a fixed rule table: which stocks a theme affects and in which direction
    when the theme is "on" (effect +1 = helped, -1 = hurt).
  * Each daily run judges every theme's current STATE from fresh evidence
    (NOAA, news, prediction markets) and writes radar_state.json:
        {theme_id: {"state": -2..+2, "confidence": "high|medium|low",
                    "summary": "...", "sources": ["https://..."]}}
    state > 0 means the theme is pushing in its stated direction, < 0 means reversing,
    0 means dormant (e.g. hurricane theme outside the season).
  * tilt(stock) = sum(effect x state x confidence weight), clipped to +/-2, then
    TILT_WEIGHT in model.py scales it down further.

Why small: by the time a theme is in the news, much of it is already in prices.
The radar's job is to catch second-order effects and to stop the momentum model
from riding a theme that has turned. Whether it helps is measured, not assumed:
every call keeps its no-radar odds and the scoreboard grades both.
"""

from __future__ import annotations

CONF_WEIGHT = {"high": 1.0, "medium": 0.6, "low": 0.3}

UPSTREAM_OIL = ["XOM", "CVX", "COP", "EOG", "OXY", "PBR", "PBR.A", "BP", "SHEL", "TTE", "EQNR"]

THEMES = {
    "el_nino_winter": {
        "title": "Strong El Niño: milder northern US winter",
        "why": "Warmer Northeast/Midwest winters cut heating demand, so natural gas producers "
               "earn less; the effect is strongest Dec-Feb.",
        "evidence": "NOAA CPC ENSO discussion (monthly), NOAA winter outlook, EIA storage report (Thursdays)",
        "effects": {"EQT": -1, "AR": -1, "RRC": -1, "CTRA": -1},
    },
    "hormuz_oil_risk": {
        "title": "Iran war / Strait of Hormuz oil supply risk",
        "why": "When supply risk rises, oil producers and tanker owners gain while fuel-heavy "
               "businesses (airlines, cruise lines) lose. A peace deal or supply surplus reverses it.",
        "evidence": "Brent price and weekly change, tanker attack reports, Polymarket/Kalshi US-Iran odds, "
                    "bank oil forecasts, OPEC+ meetings, EIA inventories (Wednesdays)",
        "effects": {**{t: 1 for t in UPSTREAM_OIL}, "FRO": 1, "STNG": 1,
                    "DAL": -1, "UAL": -1, "CCL": -1, "RCL": -1},
    },
    "atlantic_hurricanes": {
        "title": "Atlantic hurricane threat (Jun-Nov)",
        "why": "A storm heading for the US Gulf/East coast hurts insurers before landfall, "
               "then lifts home-repair retailers; Gulf refinery outages lift other refiners.",
        "evidence": "NOAA National Hurricane Center active storms and 7-day outlook",
        "effects": {"ALL": -1, "TRV": -1, "HD": 1, "LOW": 1},
    },
    "brazil_el_nino": {
        "title": "El Niño in Brazil: drought north, heavy rain south",
        "why": "Watch-only for now (weak evidence for single US-listed stocks). Can affect "
               "hydropower costs, sugar/coffee harvests and pulp. Good one to compare with a "
               "local's view.",
        "evidence": "INMET (Brazil met office), ONS reservoir levels, coffee/sugar futures",
        "effects": {},
    },
}

THEME_TICKERS = sorted({t for th in THEMES.values() for t in th["effects"]})


def build_tilts(states: dict) -> dict:
    """states: radar_state.json content -> {ticker: {"value": float, "themes": [labels]}}"""
    out: dict = {}
    for tid, th in THEMES.items():
        st = states.get(tid) or {}
        s = float(st.get("state") or 0)
        w = CONF_WEIGHT.get(st.get("confidence", "low"), 0.3)
        if s == 0 or not th["effects"]:
            continue
        for t, eff in th["effects"].items():
            v = eff * s * w
            o = out.setdefault(t, {"value": 0.0, "themes": []})
            o["value"] += v
            o["themes"].append(f"{th['title']} ({'+' if v > 0 else '-'})")
    for o in out.values():
        o["value"] = max(-2.0, min(2.0, o["value"]))
    return out
