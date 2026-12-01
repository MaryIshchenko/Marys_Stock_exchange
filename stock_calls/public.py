"""Public figures watch: what members of Congress and company insiders are buying or selling.

Context only: never used to make a call. Congress trades are disclosed up to 45 days late,
and amounts are ranges.

    python -m stock_calls.public <politician_files...> --owned SYM,SYM --ideas SYM,SYM \
        --outside data/local/outside.json --today YYYY-MM-DD --out public.json

politician_files: saved get_politician_trades responses (by stock or by politician name; any mix).
Writes public.json = {"date", "congress": {...}, "insiders": {...}, "counts": {SYM: [buys, sells]}, "summary": [lines]}.
"""
import argparse, json
from datetime import date, timedelta
from pathlib import Path

DAYS_NEW = 7      # a disclosure this recent counts as news for the email
DAYS_KEEP = 90    # trades shown on the dashboard


def load_trades(paths):
    seen, out = set(), []
    for p in paths:
        d = json.loads(Path(p).read_text())
        for t in (d.get("data") or d).get("trades", []):
            amt = t.get("amount_range") or {}
            row = {"who": t.get("politician_name", ""), "party": (t.get("party") or "")[:1],
                   "s": t.get("symbol", ""), "side": t.get("transaction_type", ""),
                   "kind": "option" if t.get("asset_type") == "OPTION" else "stock",
                   "min": _num(amt.get("min")), "max": _num(amt.get("max")),
                   "traded": t.get("transaction_date"), "disclosed": t.get("disclosure_date")}
            key = tuple(row.values())
            if key not in seen and row["s"] and row["disclosed"]:
                seen.add(key); out.append(row)
    return out


def _num(v):
    try: return int(float(v))
    except (TypeError, ValueError): return None


def money_range(t):
    f = lambda v: f"${v/1e6:g}M" if v and v >= 1e6 else (f"${v/1e3:,.0f}K" if v else "?")
    return f"{f(t['min'])}-{f(t['max'])}"


def build(trades, owned, ideas, watched, outside, today):
    t0 = date.fromisoformat(today)
    recent = lambda d, n: d and date.fromisoformat(d[:10]) >= t0 - timedelta(days=n)
    keep = [t for t in trades if recent(t["disclosed"], DAYS_KEEP)]
    keep.sort(key=lambda t: (t["disclosed"], t["traded"] or ""), reverse=True)
    mine = set(owned) | set(ideas)
    counts = {}
    for t in keep:
        if t["s"] in mine and recent(t["traded"], 90):
            c = counts.setdefault(t["s"], [0, 0]); c[0 if t["side"] == "BUY" else 1] += 1
    new = [t for t in keep if recent(t["disclosed"], DAYS_NEW)
           and (t["s"] in mine or any(w.lower() in t["who"].lower() for w in watched))]

    ins = {}
    sec = (outside.get("_public_watch") or {}).get("sec_insiders") or {}
    if sec.get("ok"):
        for s, rows in (sec.get("by_symbol") or {}).items():
            r = [x for x in rows if recent(x.get("date"), 30)]
            if r: ins[s] = r
    o = {} if ins else (outside.get("insiders_holdings") or {})
    if o.get("ok"):
        for s, rows in (o.get("by_symbol") or {}).items():
            r = [x for x in rows if recent(x.get("date"), 30)]
            if r: ins[s] = r

    lines = []
    for t in new[:3]:
        own = " (you own it)" if t["s"] in owned else ""
        lines.append(f"{t['who']} {'bought' if t['side'] == 'BUY' else 'sold'} {t['s']}{own}"
                     f"{' options' if t['kind'] == 'option' else ''}, {money_range(t)}, traded {t['traded']}, disclosed {t['disclosed']}.")
    for s in owned:
        r = ins.get(s, [])
        buys = [x for x in r if x.get("side") == "BUY"]; sells = [x for x in r if x.get("side") == "SELL"]
        if buys or sells:
            v = lambda xs: sum(x.get("value") or 0 for x in xs)
            parts = ([f"{len(buys)} insider buy{'s' if len(buys) != 1 else ''} (${v(buys):,.0f})"] if buys else []) + \
                    ([f"{len(sells)} insider sale{'s' if len(sells) != 1 else ''} (${v(sells):,.0f})"] if sells else [])
            lines.append(f"{s} (you own it): {' and '.join(parts)} in the last 30 days.")
    return {"date": today, "watched": watched, "new": new, "congress": keep[:150], "insiders": ins,
            "counts": counts, "summary": lines[:4],
            "note": "Congress trades are disclosed up to 45 days late; amounts are ranges. Source: Tip Ranks via Robinhood; company insiders: SEC Form 4 filings (via the Mac script). Context only, not a signal."}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--owned", default=""); ap.add_argument("--ideas", default="")
    ap.add_argument("--outside", default="data/local/outside.json")
    ap.add_argument("--watch", default="data/public_figures.json")
    ap.add_argument("--today", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    split = lambda s: [x for x in s.split(",") if x]
    try: outside = json.loads(Path(a.outside).read_text())
    except Exception: outside = {}
    try: outside["_public_watch"] = json.loads(Path(a.outside).with_name("public_watch.json").read_text())
    except Exception: pass
    try: watched = json.loads(Path(a.watch).read_text()).get("politicians", [])
    except Exception: watched = []
    doc = build(load_trades(a.files), split(a.owned), split(a.ideas), watched, outside, a.today)
    Path(a.out).write_text(json.dumps(doc, indent=1))
    print("\n".join(doc["summary"]) or "no new public-figure trades")
