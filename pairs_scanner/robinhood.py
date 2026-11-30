"""Load prices from a saved Robinhood `get_equity_historicals` JSON response.

The Robinhood MCP returns {"data": {"results": [{"symbol", "bars": [...]}, ...]}}.
Use interval=day and adjustment_type=all (split + dividend adjusted).
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


def load_robinhood_json(path: str | Path) -> pd.DataFrame:
    payload = json.loads(Path(path).read_text())
    cols = {}
    for res in payload["data"]["results"]:
        bars = [b for b in res.get("bars", []) if not b.get("interpolated")]
        if not bars:
            continue
        s = pd.Series(
            [float(b["close_price"]) for b in bars],
            index=pd.to_datetime([b["begins_at"][:10] for b in bars]),
            name=res["symbol"],
        )
        cols[res["symbol"]] = s[~s.index.duplicated(keep="last")]
    prices = pd.DataFrame(cols).sort_index()
    prices = prices.dropna(axis=1, thresh=int(len(prices) * 0.95)).ffill().dropna()
    return prices
