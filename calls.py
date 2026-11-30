"""Module 2 run: score every covered stock and write calls as JSON + a text summary.

    python calls.py --prices hist1.json [hist2.json ...] --inputs inputs.json --out calls.json

inputs.json:
  {"ratings": {SYM: robinhood ratings dict},          # get_equity_analyst_ratings
   "fundamentals": {SYM: {"pe_ratio": x}},            # scanner P/E (or get_equity_fundamentals)
   "owned": [SYM, ...],                               # main-account positions
   "groups": {SYM: ["owned","watchlist","oil","brazil","emerging","sp_cheap","sp_pricey"]},
   "earnings": {SYM: "YYYY-MM-DD"}}                   # reports in the next 7 days
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd

from pairs_scanner.robinhood import load_robinhood_json
from stock_calls.model import score

MAX_PER_BUCKET = 2
# Scanner "Sector" codes (Morningstar) -> names, used for the diversification cap.
SECTORS = {"101": "Materials", "102": "Consumer cyclical", "103": "Financials", "104": "Real estate",
           "205": "Consumer defensive", "206": "Healthcare", "207": "Utilities", "308": "Communication",
           "309": "Energy", "310": "Industrials", "311": "Technology"}
GROUP_NAMES = {"owned": "You own", "watchlist": "Watchlist", "oil": "Oil", "brazil": "Brazil",
               "emerging": "Emerging mkts", "sp_cheap": "S&P idea (cheap)", "sp_pricey": "S&P idea (pricey)"}


def load_prices(paths: list[str]) -> pd.DataFrame:
    frames = [load_robinhood_json(p) for p in paths]
    px = pd.concat(frames, axis=1)
    return px.loc[:, ~px.columns.duplicated()].sort_index().ffill()


def summary(calls: list[dict], as_of: str) -> str:
    def line(c):
        why = "; ".join(c["reasons_for"][:2]) if c["call"] == "BUY" else "; ".join(c["reasons_against"][:2])
        tgt = f", analysts' avg target ${c['analyst_target']:,.2f} ({c['analyst_upside_pct']:+.0f}%)" if c["analyst_target"] else ""
        e = f" [earnings {c['earnings_soon']}]" if c["earnings_soon"] else ""
        return (f"- {c['symbol']}: {c['call']} | beats S&P odds: wk {c['p_week']:.0%} / mo {c['p_month']:.0%} / yr {c['p_year']:.0%}"
                f"{tgt}. {why}{e}")

    owned_sell = [c for c in calls if c["owned"] and c["call"] == "SELL"]
    # Diversify the idea list: at most MAX_PER_BUCKET buys from the same bucket (sector,
    # or oil / Brazil / emerging group), so one hot sector can't fill the whole list.
    buys, seen = [], {}
    for c in (c for c in calls if c["call"] == "BUY"):
        b = c.get("bucket") or "other"
        if seen.get(b, 0) < MAX_PER_BUCKET:
            buys.append(c)
            seen[b] = seen.get(b, 0) + 1
        if len(buys) == 8:
            break
    avoid = [c for c in calls if c["call"] == "AVOID"][:5]
    owned_hold = [c["symbol"] for c in calls if c["owned"] and c["call"] in ("HOLD", "BUY")]
    out = [f"STOCK CALLS (prices as of {as_of})"]
    out.append("YOUR HOLDINGS TO REVIEW (SELL)")
    out += [line(c) for c in owned_sell] or ["- None. Nothing you own scores as a sell."]
    out.append(f"Holding fine: {', '.join(owned_hold) or 'none'}")
    out.append("TOP BUY IDEAS")
    out += [line(c) for c in buys] or ["- None today."]
    out.append("AVOID (scores worst, you don't own them)")
    out += [line(c) for c in avoid] or ["- None today."]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prices", nargs="+", required=True)
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    inp = json.loads(Path(a.inputs).read_text())
    px = load_prices(a.prices)
    universe = [t for t in inp["groups"] if t in px.columns]
    missing = sorted(set(inp["groups"]) - set(px.columns))
    calls = [c.as_dict() for c in score(px[universe], inp["fundamentals"], inp["ratings"],
                                        set(inp["owned"]), inp["groups"], inp.get("earnings"))]
    for c in calls:
        sec = (inp["fundamentals"].get(c["symbol"]) or {}).get("sector")
        c["sector"] = SECTORS.get(str(sec), None)
        c["bucket"] = "Energy" if "oil" in c["groups"] else (c["sector"] or ("Brazil" if "brazil" in c["groups"] else "Funds/other"))
    spy = float(px["SPY"].iloc[-1]) if "SPY" in px.columns else None
    as_of = str(px.index[-1].date())
    result = {"date": str(date.today()), "as_of": as_of, "spy": spy, "calls": calls,
              "missing_prices": missing, "summary": summary(calls, as_of)}
    Path(a.out).write_text(json.dumps(result, indent=1))
    print(result["summary"])
    if missing:
        print("no price history for:", ", ".join(missing))


if __name__ == "__main__":
    main()
