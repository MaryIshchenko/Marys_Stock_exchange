"""Hourly paper day-trading desk (PAPER ONLY: nothing is ever sent to Robinhood).

Every hourly run (10:05 ... 16:05 New York):
  1. reads today's 5-minute bars for the day-trade list (one get_equity_historicals call),
  2. opens a paper trade when a setup fires (at most MAX_TRADES per day, $SIZE each),
  3. marks open trades to the latest price and closes them at their stop,
  4. at the 16:05 run closes everything at the 4pm close and books the day's paper P&L.

CLI:
  python3 daytrade_run.py --bars <today's 5-min file> --state today.json --now "2026-12-01T11:05" --out today.json
  (--state: the current daytrades/<today> document, or a missing path on the first run)

Each setup shows its backtest record from data/intraday_backtest.json so you can see how
weak it was. The point of this desk is to measure, live, whether any of it works before
real money is used. Daily target: $50 of paper profit.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from stock_calls.cards import make_card, allowed, passes, RULES

from stock_calls.intraday import COST, load_bars

SIZE = 1000.0       # paper dollars per trade
MAX_TRADES = 5      # per day
TARGET = 50.0       # daily goal in dollars
DAYTRADE_LIST = ["NVDA", "AMD", "TSLA", "META", "AMZN", "AAPL", "MSFT", "GOOGL", "AVGO", "MU", "ORCL", "NFLX",
                 "SMCI", "CRWV", "XOM", "OXY", "VLO", "MPC", "PBR", "NU", "TSM", "CRDO", "VRT", "GEV", "CEG",
                 "LLY", "COST", "BABA", "COIN", "PLTR", "HOOD", "SOFI", "MSTR",
                 # stable, slow-moving names (added Nov 30, 2026 to measure them live)
                 "KO", "PEP", "PG", "CL", "JNJ", "MRK", "MCD", "WMT", "KDP", "MDLZ", "V", "MA",
                 # cheaper liquid names ($5-25, 8M+ shares/day, $3B+ value) so the $100 account gets more cards (added Nov 30, 2026)
                 "F", "T", "AAL", "RIVN", "SNAP", "PINS", "LYFT", "DKNG", "KEY", "HBAN", "PCG", "VALE", "NOK",
                 "RKT", "CLF", "HL", "CDE", "IREN", "RIOT", "APLD", "HIMS", "PATH", "NCLH", "CPNG", "TTD", "VICI"]
RANK = ["dip_noon", "gap_go", "gap_rev", "orb"]  # by combined backtest record
TEXT = {
    "gap_go": "Gapped up 2%+ and held above the open for the first 30 minutes",
    "gap_rev": "Gapped down 2%+ but the first 30 minutes were green",
    "orb": "Broke above its first-30-minute high",
    "dip_noon": "Down 3%+ since the open by noon while the S&P 500 is fine (stock-specific dip)",
}


def t(hhmm):
    return pd.Timestamp(hhmm).time()


def detect(s: str, g: pd.DataFrame, spy: pd.DataFrame | None, prev_close: float | None, now: pd.Timestamp) -> list[dict]:
    """Setups that have fired for symbol s today, as of `now` (only bars that have closed)."""
    out = []
    g = g[g.index + pd.Timedelta(minutes=5) <= now]
    if len(g) < 6:
        return out
    o = g["open"].iloc[0]
    rng = g.iloc[:6]
    oh, ol, oc = rng["high"].max(), rng["low"].min(), rng["close"].iloc[-1]
    after = g.iloc[6:]
    if prev_close:
        gap = o / prev_close - 1
        if gap >= 0.02 and oc > o:
            out.append({"setup": "gap_go", "at": "10:00", "stop": round(ol, 2)})
        if gap <= -0.02 and oc > o:
            out.append({"setup": "gap_rev", "at": "10:00", "stop": round(ol, 2)})
    win = after[after.index.time < t("11:30")]
    hit = win[win["high"] > oh]
    if len(hit):
        out.append({"setup": "orb", "at": hit.index[0].strftime("%H:%M"), "stop": round(ol, 2)})
    noon = g[g.index.time >= t("12:00")]
    if len(noon) and spy is not None:
        sn = spy[(spy.index.time >= t("12:00")) & (spy.index + pd.Timedelta(minutes=5) <= now)]
        if len(sn):
            r = noon["open"].iloc[0] / o - 1
            sr = sn["open"].iloc[0] / spy["open"].iloc[0] - 1
            if r <= -0.03 and sr > -0.01:
                out.append({"setup": "dip_noon", "at": "12:00", "stop": None})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", nargs="+", required=True)
    ap.add_argument("--prev-close", help="json {SYM: yesterday's close}")
    ap.add_argument("--state")
    ap.add_argument("--now", required=True)
    ap.add_argument("--backtest", default="data/intraday_backtest.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cash", type=float, help="cash / buying power left in the MCP account right now (cards are sized to it)")
    ap.add_argument("--live", help="json list of today's real trades from live/<date> (for the daily loss limits)")
    a = ap.parse_args()
    now = pd.Timestamp(a.now).tz_localize("America/New_York") if pd.Timestamp(a.now).tzinfo is None else pd.Timestamp(a.now)
    today = now.date()
    allbars = load_bars(a.bars)
    bars = {s: df[df.index.date == today] for s, df in allbars.items()}
    prev = json.loads(Path(a.prev_close).read_text()) if a.prev_close else {}
    for s, df in allbars.items():  # yesterday's close from the same bars when the fetch starts the day before
        before = df[df.index.date < today]
        if s not in prev and len(before):
            prev[s] = float(before["close"].iloc[-1])
    bt = json.loads(Path(a.backtest).read_text())
    state = json.loads(Path(a.state).read_text()) if a.state and Path(a.state).exists() else {}
    trades = state.get("trades", [])
    taken = {x["s"] for x in trades}  # one paper trade per stock per day
    cards = state.get("cards", [])
    live = json.loads(Path(a.live).read_text()) if a.live and Path(a.live).exists() else []
    blocked = ""
    spy = bars.get("SPY")
    rec = lambda k: {lab: [bt[lab]["setups"][k]["win_pct"], bt[lab]["setups"][k]["avg_pct"], bt[lab]["setups"][k]["trades"]]
                     for lab in ("5min", "hour") if k in bt[lab]["setups"]}
    # 1) new signals
    signals = []
    for s in DAYTRADE_LIST:
        g = bars.get(s)
        if g is None or g.empty:
            continue
        for x in detect(s, g, spy, prev.get(s), now):
            signals.append({"s": s, **x, "text": TEXT[x["setup"]], "record": rec(x["setup"])})
    # take the setups with the better (less bad) backtest record first
    signals.sort(key=lambda x: RANK.index(x["setup"]))
    carded = {c["s"] for c in cards}  # one card per stock per day
    for x in signals:
        s, g = x["s"], bars[x["s"]]
        if now.time() >= t("15:30"):
            continue
        px = float(g[g.index + pd.Timedelta(minutes=5) <= now]["close"].iloc[-1])  # paper fill: last price now
        if s not in taken and len(trades) < MAX_TRADES:
            trades.append({"s": s, "setup": x["setup"], "signal_at": x["at"], "entry_at": now.strftime("%H:%M"), "entry": round(px, 2),
                           "stop": x["stop"], "shares": round(SIZE / px, 4), "status": "open"})
            taken.add(s)
        # Real cards no longer depend on a free paper slot (Dec 1, 2026: the paper desk filled its 5 slots at 10:07
        # with stocks the $100 account couldn't afford, which silently stopped all later cards). Only fresh signals
        # (fired within the last 35 minutes) become cards, so a card's price is never stale.
        fresh = (now - pd.Timestamp(f"{today} {x['at']}").tz_localize(now.tz)) <= pd.Timedelta(minutes=35)
        if s in carded or not fresh:
            continue
        # Dec 7, 2026 (Mary): real cards only from setups that passed the backtest. Others stay paper-only.
        if RULES.get("cards_only_from_passing_setups", True) and not passes(x["setup"]):
            if not blocked:
                blocked = "no setup has passed the backtest yet, so signals stay paper-only"
            continue
        ok, why_not = allowed(cards, live, now.strftime("%H:%M"))
        if ok:
            c = make_card(len([c for c in cards if c["shares"] >= 1]) + 1, s, x["setup"], TEXT[x["setup"]], px, x["stop"], now.strftime("%H:%M"), cash=a.cash)
            if c["shares"] < 1:
                c["n"] = 0
            cards.append(c); carded.add(s)
        elif not blocked:
            blocked = why_not
    # 2) mark to market, stops, close at 4pm
    final = now.time() >= t("16:00")
    for tr in trades:
        if tr["status"] != "open":
            continue
        g = bars.get(tr["s"])
        if g is None or g.empty:
            continue
        g = g[g.index + pd.Timedelta(minutes=5) <= now]
        since = g[g.index.strftime("%H:%M") >= tr["entry_at"]]
        last = float(g["close"].iloc[-1])
        if tr["stop"] and len(since) and (since["low"] <= tr["stop"]).any():
            tr.update(status="stopped", exit=tr["stop"], exit_at=since[since["low"] <= tr["stop"]].index[0].strftime("%H:%M"))
        elif final:
            tr.update(status="closed", exit=round(last, 2), exit_at="16:00")
        else:
            tr["last"] = round(last, 2)
        px_out = tr.get("exit", tr.get("last", tr["entry"]))
        tr["pnl"] = round(SIZE * (px_out / tr["entry"] - 1) - SIZE * COST, 2)
    day_pnl = round(sum(x.get("pnl", 0) for x in trades), 2)
    doc = {"date": str(today), "updated": now.strftime("%H:%M"), "final": final, "cards": cards, "cards_blocked": blocked, "size": SIZE, "target": TARGET,
           "max_trades": MAX_TRADES, "trades": trades, "signals": signals[:25], "pnl": day_pnl,
           "verdict": bt.get("verdict")}
    Path(a.out).write_text(json.dumps(doc, indent=1))
    print(f"{now:%H:%M} paper day P&L ${day_pnl:+.2f} (target ${TARGET:.0f}); {len(trades)} trades; {len(signals)} signals")
    for x in trades:
        print(f"  {x['s']} {x['setup']} in {x['entry_at']} @ {x['entry']} -> {x['status']} {x.get('exit', x.get('last'))}  ${x.get('pnl', 0):+.2f}")


if __name__ == "__main__":
    main()
