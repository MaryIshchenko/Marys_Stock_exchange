"""Sell plan for the stocks Mary already owns (main account, read-only). Estimates, not predictions.

For each holding:
  sell zone      price after a typical good month: price x (1 + 1 month of normal movement, 1 sigma).
                 Roughly a 1-in-6 chance to get there within a month.
  rethink below  price x (1 - 1.5 sigma month): a drop bigger than normal noise, time to re-check the reason you own it.
  analyst target 12-month average analyst target (Robinhood consensus), when available.
  timeline       from the model's call: SELL -> within ~2 weeks; BUY/HOLD -> re-check on the review date;
                 'trade' holdings (bought for a 1-4 week move) -> sell zone or 4 weeks, whichever first.
"""
from __future__ import annotations
import json, math, sys
from datetime import date, timedelta
import numpy as np

TRADES = {"FRO": "2026-11-30", "STNG": "2026-11-30"}  # bought as 1-4 week trades

def closes(hist_path):
    raw = json.load(open(hist_path)); raw = json.loads(raw[0]["text"]) if isinstance(raw, list) else raw
    out = {}
    for r in raw["data"]["results"]:
        bars = [b for b in r.get("bars", []) if not b.get("interpolated")]
        out[r["symbol"]] = [float(b["close_price"]) for b in bars]
    return out

def plan(positions, px_hist, ratings, calls, today, quotes=None, iv=None, notes=None):
    quotes = quotes or {}; iv = iv or {}; notes = (notes or {}).get("items", {})
    td = date.fromisoformat(today)
    rows = []
    for p in positions:
        s = p["symbol"]; q = float(p["quantity"]); cost = float(p.get("average_buy_price") or 0)
        c = px_hist.get(s) or []
        if len(c) < 30: continue
        px = float(quotes.get(s) or c[-1])
        r = np.diff(np.log(c[-61:]))
        sd = 1.4826 * float(np.median(np.abs(r - np.median(r))))  # robust: ignores one-off glitches/split days
        sm = min(max(sd, float(r.std()) * 0.6) * math.sqrt(21), 0.35)
        method = "history"
        if iv.get(s) and 0.05 < iv[s] < 2.0:  # big stocks: the options market's own 1-month range
            sm = iv[s] * math.sqrt(21 / 252); method = "options"
        nt = notes.get(s, {})
        evs = sorted([e for e in nt.get("events", []) if e["date"] >= today], key=lambda e: e["date"])
        soon = [e for e in evs if (date.fromisoformat(e["date"]) - td).days <= 35]
        call = calls.get(s, {})
        rt = ratings.get(s) or {}
        tgt = float(rt["mean_price_target"]) if rt.get("mean_price_target") else None
        zone = round(px * (1 + sm), 2); low = round(px * (1 - 1.5 * sm), 2)
        cc = call.get("c")
        if s in TRADES:
            end = (date.fromisoformat(TRADES[s]) + timedelta(weeks=4)).isoformat()
            when = f"Sell at the sell zone or by {date.fromisoformat(end).strftime('%b %-d')}, whichever comes first"
            kind = "trade"
        elif cc == "SELL":
            when = "Model says sell: consider selling within ~2 weeks"; kind = "sell"
        elif tgt and px >= tgt:
            when = "At or above the analyst target: consider taking some profit"; kind = "profit"
        else:
            rv = call.get("r"); rc = date.fromisoformat(rv).strftime('%b %-d') if rv else 'Friday'
            if cost and zone < cost:
                when = f"Hold. Still below what you paid: getting back to ${cost:,.2f} needs {(cost/px-1)*100:+.0f}%. Re-check {rc}"
            else:
                when = f"Hold. Re-check {rc}; consider selling some in the sell zone (that would lock in a gain)"
            kind = "hold"
        for e in soon:
            d = date.fromisoformat(e["date"]).strftime("%b %-d")
            if e["kind"] == "earnings":
                when += f". Earnings {d}: expect a big move; decide before it" + (" whether to take some profit" if cost and px > cost else " whether to hold through it")
            elif e["kind"] == "dividend":
                when += f". Keep it through {d} to collect the dividend"
            else:
                when += f". {e['what']} {d} may move it"
        rows.append(dict(s=s, method=method, events=evs[:3], news=nt.get("news", ""), sources=nt.get("sources", [])[:3], shares=round(q, 4), cost=round(cost, 2), px=round(px, 2),
                         value=round(q * px, 2), pnl=round(q * (px - cost), 2),
                         pnl_pct=round((px / cost - 1) * 100, 1) if cost else None,
                         call=cc, zone=zone, zone_pct=round(sm * 100, 1), rethink=low,
                         target=round(tgt, 2) if tgt else None,
                         target_pct=round((tgt / px - 1) * 100, 1) if tgt else None,
                         zone_vs_cost=round((zone / cost - 1) * 100, 1) if cost else None,
                         breakeven_pct=round((cost / px - 1) * 100, 1) if cost else None,
                         when=when, kind=kind))
    rows.sort(key=lambda x: -x["value"])
    return {"date": today, "account": "main (read-only)", "items": rows,
            "far_targets": [x["s"] for x in rows if x.get("target_pct") and x["target_pct"] > 150],
            "note": "Estimates, not predictions. Sell zone = price after a typical good month, from today (about a 1-in-6 chance within a month); for big stocks it comes from the options market's expected range. Rethink below = a drop bigger than normal noise. Analyst target = 12-month consensus."}

if __name__ == "__main__":
    pos, hist, rat, cal, today, out = sys.argv[1:7]
    Q = json.load(open(sys.argv[7])) if len(sys.argv) > 7 else {}
    IV = json.load(open(sys.argv[8])) if len(sys.argv) > 8 else {}
    N = json.load(open(sys.argv[9])) if len(sys.argv) > 9 else {}
    P = json.load(open(pos)); P = P["data"]["positions"] if "data" in P else P
    R = json.load(open(rat)); R = {x["symbol"]: x.get("ratings") for x in (R["data"]["results"] if "data" in R else R)}
    C = json.load(open(cal)); C = {x["s"]: x for x in C.get("calls", [])}
    doc = plan(P, closes(hist), R, C, today, Q, IV, N)
    json.dump(doc, open(out, "w"), indent=1)
    for x in doc["items"]: print(x["s"], x["px"], x["pnl"], x["zone"], x["rethink"], x["target"], "|", x["when"])
