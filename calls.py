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
from stock_calls.radar import build_tilts, THEMES
from stock_calls.model import LABELS

MAX_PER_BUCKET = 2
# Scanner "Sector" codes (Morningstar) -> names, used for the diversification cap.
SECTORS = {"101": "Materials", "102": "Consumer cyclical", "103": "Financials", "104": "Real estate",
           "205": "Consumer defensive", "206": "Healthcare", "207": "Utilities", "308": "Communication",
           "309": "Energy", "310": "Industrials", "311": "Technology"}
GROUP_NAMES = {"owned": "You own", "watchlist": "Watchlist", "oil": "Oil", "brazil": "Brazil",
               "emerging": "Emerging mkts", "sp_cheap": "S&P idea (cheap)", "sp_pricey": "S&P idea (pricey)"}


# Reverse map "strong 12-month momentum" -> "mom_12_1+" so the dashboard doc stays small
_CODE = {txt: f"{k}{'+' if i == 0 else '-'}" for k, pair in LABELS.items() for i, txt in enumerate(pair)}
_THEME_CODE = {th["title"]: tid for tid, th in THEMES.items()}


def _fund(ex: dict) -> dict:
    """Screener fundamentals in display units (percent), for the dashboard's "Why" lines."""
    pct = lambda v: None if v is None else round(v * 100, 1)
    pf = ex.get("pfcf")
    put, call = ex.get("put"), ex.get("call")
    return {"roe": pct(ex.get("roe")), "opm": pct(ex.get("opm")), "debt": pct(ex.get("debt")),
            "revg": pct(ex.get("revg")), "epsg": pct(ex.get("epsg")),
            "fcfy": round(100 / pf, 1) if pf and pf > 0 else None, "beta": ex.get("beta"),
            "inst": pct(ex.get("inst")), "pcr": round(put / call, 2) if put and call else None,
            "fpe": ex.get("fpe"), "peg": ex.get("peg"), "divy": pct(ex.get("divy")), "ins": pct(ex.get("insider")),
            "sec": ex.get("sector"), "pol": ex.get("pol"),
            "eps": [ex["eps_est"], ex["eps_act"], ex["eps_date"]] if "eps_act" in ex else None,
            "surp": pct(ex.get("surp"))}


def compact(c: dict) -> dict:
    """Short-key form of a call for the dashboard database (the page expands it)."""
    d = {"s": c["symbol"], "c": c["call"], "g": c["groups"], "px": c["price"],
         "w": c["p_week"], "m": c["p_month"], "y": c["p_year"],
         "wb": c["p_week_base"], "mb": c["p_month_base"], "yb": c["p_year_base"],
         "t": c["analyst_target"], "u": c["analyst_upside_pct"], "e": c["earnings_soon"],
         "rf": ["turn+" if x.startswith("potential turnaround") else _CODE[x] for x in c["reasons_for"]], "tn": c.get("turn"), "ra": [_CODE[x] for x in c["reasons_against"]],
         "th": [_THEME_CODE[x.rsplit(" (", 1)[0]] + x[-2] for x in c["themes"]],
         "h": c["horizon"], "r": c["review_by"], "st": c["stop_pct"]}
    return {k: v for k, v in d.items() if v is not None and not (isinstance(v, (list, str)) and len(v) == 0)}


def load_prices(paths: list[str]) -> pd.DataFrame:
    frames = [load_robinhood_json(p) for p in paths]
    px = pd.concat(frames, axis=1)
    return px.loc[:, ~px.columns.duplicated()].sort_index().ffill()


def summary(calls: list[dict], as_of: str) -> str:
    def line(c):
        why = "; ".join(c["reasons_for"][:2]) if c["call"] == "BUY" else "; ".join(c["reasons_against"][:2])
        tgt = f", analysts' avg target ${c['analyst_target']:,.2f} ({c['analyst_upside_pct']:+.0f}%)" if c["analyst_target"] else ""
        e = f" [earnings {c['earnings_soon']}]" if c["earnings_soon"] else ""
        th = f" Radar: {'; '.join(c['themes'])}." if c.get("themes") else ""
        return (f"- {c['symbol']}: {c['call']} | beats S&P odds: wk {c['p_week']:.0%} / mo {c['p_month']:.0%} / yr {c['p_year']:.0%}"
                f"{tgt}. {why}.{th}\n    Plan: {c['plan']}{e}")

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
    ap.add_argument("--radar", help="radar_state.json written by the daily run (optional)")
    ap.add_argument("--quality", help="quality.json: screener fundamentals per symbol (optional)")
    ap.add_argument("--turnaround", help="turnaround.json from turnaround_run.py (optional)")
    a = ap.parse_args()

    inp = json.loads(Path(a.inputs).read_text())
    px = load_prices(a.prices)
    universe = [t for t in inp["groups"] if t in px.columns]
    missing = sorted(set(inp["groups"]) - set(px.columns))
    radar = json.loads(Path(a.radar).read_text()) if a.radar else {}
    tilts = build_tilts(radar)
    extra = json.loads(Path(a.quality).read_text()) if a.quality else {}
    calls = [c.as_dict() for c in score(px[universe], inp["fundamentals"], inp["ratings"],
                                        set(inp["owned"]), inp["groups"], inp.get("earnings"), tilts, extra=extra)]
    turn = json.loads(Path(a.turnaround).read_text())["items"] if a.turnaround else []
    tmap = {x["s"]: x for x in turn}
    for c in calls:
        x = tmap.get(c["symbol"])
        if not x:
            continue
        c["turn"] = x["stage"] + (":buy" if x["verdict"] == "BUY" else "")
        if x["verdict"] == "BUY" and c["call"] not in ("SELL", "AVOID"):
            c["call"] = "BUY"
            c["plan"] = "Potential turnaround: " + x["plan"][0].lower() + x["plan"][1:]
            c["reasons_for"] = ["potential turnaround: " + x["setup_text"]] + c["reasons_for"][:1]
    for c in calls:
        sec = (inp["fundamentals"].get(c["symbol"]) or {}).get("sector")
        c["sector"] = SECTORS.get(str(sec), None)
        c["bucket"] = "Energy" if "oil" in c["groups"] else (c["sector"] or ("Brazil" if "brazil" in c["groups"] else "Funds/other"))
    spy = float(px["SPY"].iloc[-1]) if "SPY" in px.columns else None
    as_of = str(px.index[-1].date())
    changed = [c for c in calls if (c["p_month"] >= 0.5) != (c["p_month_base"] >= 0.5) or c["themes"]]
    result = {"date": str(date.today()), "as_of": as_of, "spy": spy, "calls": calls, "radar_touched": len(changed),
              "missing_prices": missing,
              "summary": summary(calls, as_of) + ("\n\n" + json.loads(Path(a.turnaround).read_text())["summary"] if a.turnaround else "")}
    Path(a.out).write_text(json.dumps(result, indent=1))
    doc = {"date": result["date"], "as_of": as_of, "spy": spy, "v": 2, "calls": [compact(c) for c in calls]}
    Path(a.out).with_name(Path(a.out).stem + "_doc.json").write_text(json.dumps(doc, separators=(",", ":")))
    # Display-only details (real numbers + sources), published as an artifact file next to charts.json
    import numpy as np
    med = lambda k: (round(float(np.nanmedian([c[k] for c in calls if c.get(k) is not None])), 1)
                     if any(c.get(k) is not None for c in calls) else None)
    bs = [c["ratings_bhs"][0] / sum(c["ratings_bhs"]) * 100 for c in calls if c["ratings_bhs"] and sum(c["ratings_bhs"]) >= 5]
    details = {"date": result["date"], "as_of": as_of,
               "med": {"m12": med("mom_12_1_pct"), "tr": med("trend_pct"), "pe": med("pe"),
                       "u": med("analyst_upside_pct"), "bs": round(float(np.median(bs)), 0) if bs else None, "rsi": med("rsi")},
               "d": {c["symbol"]: {k: v for k, v in {"m12": c["mom_12_1_pct"], "tr": c["trend_pct"], "rsi": c["rsi"], "pe": c["pe"],
                                                     "r": c["ratings_bhs"], "ud": c["ratings_updated"], "n": c["n_analysts"],
                                                     **_fund(extra.get(c["symbol"]) or {})}.items()
                                   if v not in (None, [], "")} for c in calls}}
    fk = ["roe", "opm", "debt", "revg", "epsg", "fcfy", "fpe", "surp", "divy"]
    for k in fk:
        vals = [v[k] for v in details["d"].values() if k in v]
        details["med"][k] = round(float(np.median(vals)), 1) if vals else None
    Path(a.out).with_name("details.json").write_text(json.dumps(details, separators=(",", ":")))
    print(result["summary"])
    if missing:
        print("no price history for:", ", ".join(missing))


if __name__ == "__main__":
    main()
