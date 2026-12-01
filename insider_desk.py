"""Paper desk: copy company insiders' cluster buys. PAPER ONLY.

Rule (fixed in advance, Dec 1 2026):
  Signal   a "cluster buy" on openinsider.com/latest-cluster-buys (collected each morning by local/outside_data.py on
           Mary's Mac into data/local/outside.json): 3 or more insiders bought the same stock, $100,000+ in total,
           company worth $300 million or more (market cap from Robinhood fundamentals).
  Entry    $500 at the first opening price AFTER the filing date (filings are public; no peeking).
  Exit     the close 126 trading days (about 6 months) later. No stop-loss: the research signal is slow.
  Cost     0.20% per round trip (smaller companies have wider prices).
  One position per stock at a time; a repeat signal while held is ignored.
Research: insider purchases (not sales) predicted returns over the next 6-12 months, strongest for cluster buys and in
smaller companies (Lakonishok & Lee 2001; Cohen, Malloy & Pomorski 2012). The edge has shrunk since filings became fast.

The signal ledger (data/insider_signals.json) is kept in the repo because openinsider only shows recent rows.
Everything else is replayed from prices each run, so results are deterministic.

    python3 insider_desk.py --outside data/local/outside.json --list                 # symbols needing caps / prices
    python3 insider_desk.py --outside data/local/outside.json --caps caps.json --daily <day files> --out insider.json
"""
import argparse, json
from datetime import date
from pathlib import Path
import pandas as pd

START = "2026-12-01"
SIZE, HOLD_DAYS, COST = 500.0, 126, 0.002
MIN_INSIDERS, MIN_VALUE, MIN_CAP = 3, 100_000, 300e6
LEDGER = Path(__file__).parent / "data" / "insider_signals.json"


def read_ledger():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"start": START, "signals": [], "skipped": []}


def new_rows(outside, ledger):
    rows = ((json.loads(Path(outside).read_text()).get("insiders") or {}).get("rows")) or []
    seen = {(s["sym"], s["date"]) for s in ledger["signals"] + ledger["skipped"]}
    return [r for r in rows if r.get("date", "") >= START and (r["sym"], r["date"]) not in seen]


def update_ledger(rows, caps, ledger):
    for r in rows:
        why = None
        if (r.get("insiders") or 0) < MIN_INSIDERS: why = f"only {r.get('insiders')} insiders"
        elif (r.get("value") or 0) < MIN_VALUE: why = f"only ${r.get('value') or 0:,.0f}"
        elif r["sym"] not in caps: why = "no market cap (not on Robinhood?)"
        elif caps[r["sym"]] < MIN_CAP: why = f"too small (${caps[r['sym']] / 1e6:,.0f}M)"
        rec = {**r, "cap": caps.get(r["sym"]), "logged": str(date.today())}
        if why: ledger["skipped"].append({**rec, "why": why})
        else: ledger["signals"].append(rec)
    ledger["signals"].sort(key=lambda s: s["date"]); ledger["skipped"] = ledger["skipped"][-300:]
    return ledger


def load_daily(files):
    o, c = {}, {}
    for f in files:
        for r in json.loads(Path(f).read_text())["data"]["results"]:
            b = [x for x in r.get("bars", []) if not x.get("interpolated")]
            if not b: continue
            i = pd.to_datetime([x["begins_at"][:10] for x in b])
            o[r["symbol"]] = pd.Series([float(x["open_price"]) for x in b], i)
            c[r["symbol"]] = pd.Series([float(x["close_price"]) for x in b], i)
    return o, c


def replay(ledger, o, c):
    trades, held_until = [], {}
    for s in ledger["signals"]:
        sym = s["sym"]
        if sym not in c: trades.append({"s": sym, "signal": s["date"], "status": "no prices yet"}); continue
        days = c[sym].index[c[sym].index > pd.Timestamp(s["date"])]
        if not len(days): trades.append({"s": sym, "signal": s["date"], "status": "buys at the next open"}); continue
        d_in = days[0]
        if sym in held_until and d_in <= held_until[sym]: continue              # already holding it
        buy = float(o[sym][d_in]); i_out = HOLD_DAYS
        t = {"s": sym, "signal": s["date"], "insiders": s.get("insiders"), "value": s.get("value"), "in": str(d_in.date()), "buy": round(buy, 2)}
        if len(days) > i_out:
            d_out = days[i_out]; sell = float(c[sym][d_out]); held_until[sym] = d_out
            t.update(status="closed", out=str(d_out.date()), sell=round(sell, 2))
        else:
            d_out = days[-1]; sell = float(c[sym].iloc[-1]); held_until[sym] = pd.Timestamp.max
            t.update(status="open", days_held=int(len(days)), sell_due_in_days=int(i_out - len(days) + 1), last=round(sell, 2), as_of=str(d_out.date()))
        r = sell / buy - 1 - COST
        t.update(pct=round(r * 100, 2), usd=round(r * SIZE, 2))
        trades.append(t)
    return trades


def summarize(trades):
    done = [t for t in trades if t.get("status") == "closed"]; live = [t for t in trades if t.get("status") == "open"]
    f = lambda ts: round(sum(t["usd"] for t in ts), 2)
    return {"open": len(live), "closed": len(done), "invested_usd": len(live) * SIZE, "open_usd": f(live), "closed_usd": f(done),
            "total_usd": f(live + done), "win_pct_closed": round(100 * sum(t["usd"] > 0 for t in done) / len(done), 1) if done else None}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--outside"); ap.add_argument("--caps"); ap.add_argument("--daily", nargs="*", default=[])
    ap.add_argument("--list", action="store_true"); ap.add_argument("--out")
    a = ap.parse_args()
    L = read_ledger()
    rows = new_rows(a.outside, L) if a.outside and Path(a.outside).exists() else []
    if a.list:
        print(json.dumps({"need_caps": sorted({r["sym"] for r in rows}), "need_prices": sorted({s["sym"] for s in L["signals"]} | {r["sym"] for r in rows})}))
        raise SystemExit
    caps = json.loads(Path(a.caps).read_text()) if a.caps else {}
    L = update_ledger(rows, caps, L); LEDGER.write_text(json.dumps(L, indent=1))
    o, c = load_daily(a.daily)
    tr = replay(L, o, c)
    doc = {"start": START, "rules": f"{MIN_INSIDERS}+ insiders, ${MIN_VALUE:,}+, company ${MIN_CAP / 1e6:.0f}M+; ${SIZE:.0f} at the next open; sell after ~6 months ({HOLD_DAYS} trading days); {COST * 100:.2f}% cost",
           "summary": summarize(tr), "trades": tr[-60:], "new_today": [r["sym"] for r in rows], "skipped_recent": L["skipped"][-15:],
           "source_ok": bool(a.outside and Path(a.outside).exists())}
    if a.out: Path(a.out).write_text(json.dumps(doc, indent=1))
    s = doc["summary"]; print(f"insider desk: {s['open']} open, {s['closed']} closed, ${s['total_usd']:+.2f} total; new signals today: {doc['new_today'] or 'none'}")
