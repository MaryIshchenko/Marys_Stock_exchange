"""Shortlist large-cap ideas from Robinhood scanner output (preview_scan responses).

The scanner has no S&P 500 filter, so we use US-listed stocks over $15B market cap,
fetched in four sector groups (each under the scanner's 200-row page).

Candidates (then scored by the full model like every other stock):
  cheap   : PEG in (0, 1.2], forward P/E below its sector median, RSI 30-65  -> top N by PEG
  pricey  : forward P/E > 2x sector median, PEG > 3, RSI > 60               -> top N by P/E vs sector
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


def load_scans(paths: list[str]) -> pd.DataFrame:
    rows = []
    for p in paths:
        raw = json.loads(Path(p).read_text())
        if isinstance(raw, list):  # persisted MCP output: [{"type":"text","text": "..."}]
            raw = json.loads(raw[0]["text"])
        for r in raw["data"]["result"]["results"]:
            c = r["columns"]
            rows.append({
                "symbol": r["ticker"], "name": c.get("Name"), "sector": c.get("Sector"),
                "fwd_pe": _f(c.get("Forward P/E")), "peg": _f(c.get("PEG")),
                "rsi": _f(c.get("RSI")), "mcap": _f(c.get("Market cap")),
            })
    df = pd.DataFrame(rows).drop_duplicates("symbol").set_index("symbol")
    df = df[~df.index.str.contains(r"\.B$|\.A$", regex=True) | (df.index == "PBR.A")]  # skip duplicate share classes
    return df


def shortlist(df: pd.DataFrame, n_cheap: int = 10, n_pricey: int = 5) -> dict:
    med = df.groupby("sector")["fwd_pe"].transform("median")
    rel = df["fwd_pe"] / med
    cheap = df[(df.peg > 0) & (df.peg <= 1.2) & (rel < 1) & df.rsi.between(30, 65)].sort_values("peg").head(n_cheap)
    pricey = df[(rel > 2) & (df.peg > 3) & (df.rsi > 60)].assign(rel=rel).sort_values("rel", ascending=False).head(n_pricey)
    return {"cheap": list(cheap.index), "pricey": list(pricey.index), "screened": int(len(df))}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    import sys
    s = shortlist(load_scans(sys.argv[1:]))
    print(json.dumps(s))
