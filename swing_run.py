"""Swing desk (PAPER ONLY): buy short dips in big, liquid stocks; sell a few days later.

Rule (backtested, see data/swing_backtest.json):
  BUY   when a stock's 2-day RSI closes below 10 (sharply oversold for 2 days).
        Buy at the next morning's open. Biggest 5-day drop first (changed Nov 30, 2026 from
        lowest RSI first: better in every test universe, see data/swing_v2.json); max SLOTS positions.
  SELL  at the next morning's open after the first close above its 5-day average,
        or after 5 trading days, whichever comes first.
Account: $10,000 paper, $1,000 per position (10 slots), 0.10% round-trip cost.

Two modes:
  --plan  (morning run, before the open): reads daily bars through yesterday's close,
          decides what to buy and sell at today's open -> state.pending
  --fill  (first intraday run, 10:05): reads today's 5-minute bars and fills the pending
          orders at today's 9:30 open price.
State lives in the dashboard database as swing/state.
"""

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from daytrade_run import DAYTRADE_LIST
from stock_calls.dips import rsi

START_CASH = 10000.0
SLOTS = 10
SIZE = 1000.0
COST = 0.0010
UNIVERSE = [s for s in DAYTRADE_LIST]


def new_state():
    return {"cash": START_CASH, "positions": [], "pending": [], "closed": [], "equity": [], "started": str(date.today())}


def plan(state: dict, daily: dict[str, pd.DataFrame], today: str) -> dict:
    """Decide today's orders from closes through yesterday."""
    pend = []
    held = {p["s"] for p in state["positions"]}
    marks = {}
    for p in state["positions"]:
        df = daily.get(p["s"])
        if df is None:
            continue
        c = df["close"]
        c = c[c.index < pd.Timestamp(today)]
        ma5 = c.rolling(5).mean()
        days = int((c.index > pd.Timestamp(p["entry_date"])).sum()) + 1  # sessions held, counting entry day
        last = float(c.iloc[-1])
        marks[p["s"]] = last
        if last > float(ma5.iloc[-1]) or days >= 5:
            why = "closed above its 5-day average" if last > float(ma5.iloc[-1]) else "5-day time limit"
            pend.append({"action": "SELL", "s": p["s"], "why": why, "last": round(last, 2)})
    selling = {x["s"] for x in pend}
    free = SLOTS - (len(held) - len(selling))
    cands = []
    for s in UNIVERSE:
        df = daily.get(s)
        if df is None or s in held:
            continue
        c = df["close"]
        c = c[c.index < pd.Timestamp(today)]
        if len(c) < 30 or c.iloc[-1] < 5:
            continue
        r2 = float(rsi(c, 2).iloc[-1])
        if r2 < 10:
            d3 = float(c.iloc[-1] / c.iloc[-4] - 1)
            d5 = float(c.iloc[-1] / c.iloc[-6] - 1)
            cands.append({"action": "BUY", "s": s, "rsi2": round(r2, 1), "drop3": round(d3 * 100, 1), "drop5": round(d5 * 100, 1),
                          "last": round(float(c.iloc[-1]), 2),
                          "why": f"2-day RSI {r2:.0f} (very oversold); {d5 * 100:+.1f}% over 5 days"})
    cands.sort(key=lambda x: x["drop5"])
    pend += cands[:max(0, free)]
    state["pending"] = pend
    state["watch"] = cands[max(0, free):max(0, free) + 8]
    state["plan_date"] = today
    # mark-to-market equity at yesterday's close
    eq = state["cash"] + sum(p["shares"] * marks.get(p["s"], p["entry"]) for p in state["positions"])
    state["equity"] = [e for e in state["equity"] if e[0] != today][-400:] + [[today, round(eq, 2)]]
    return state


def fill(state: dict, opens: dict[str, float], today: str) -> dict:
    """Fill pending orders at today's opening price."""
    left = []
    for o in state.get("pending", []):
        px = opens.get(o["s"])
        if px is None:
            left.append(o)
            continue
        if o["action"] == "SELL":
            p = next((p for p in state["positions"] if p["s"] == o["s"]), None)
            if not p:
                continue
            proceeds = p["shares"] * px * (1 - COST / 2)
            state["cash"] += proceeds
            pnl = proceeds - p["cost"]
            state["closed"].append({"s": p["s"], "entry_date": p["entry_date"], "entry": p["entry"], "exit_date": today, "exit": round(px, 2),
                                    "pnl": round(pnl, 2), "pct": round(pnl / p["cost"] * 100, 2), "why": o["why"]})
            state["positions"] = [q for q in state["positions"] if q["s"] != o["s"]]
    for o in state.get("pending", []):
        px = opens.get(o["s"])
        if o["action"] != "BUY" or px is None:
            continue
        if len(state["positions"]) >= SLOTS or state["cash"] < SIZE * 0.5:
            continue
        spend = min(SIZE, state["cash"])
        shares = spend * (1 - COST / 2) / px
        state["cash"] -= spend
        state["positions"].append({"s": o["s"], "entry_date": today, "entry": round(px, 2), "shares": round(shares, 6), "cost": round(spend, 2), "why": o["why"]})
    state["pending"] = [o for o in left]
    state["filled_date"] = today
    state["closed"] = state["closed"][-300:]
    return state


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["plan", "fill"], required=True)
    ap.add_argument("--state")
    ap.add_argument("--daily", nargs="*", help="daily historicals files (plan mode)")
    ap.add_argument("--bars", nargs="*", help="today's 5-minute bar files (fill mode)")
    ap.add_argument("--today", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    state = json.loads(Path(a.state).read_text()) if a.state and Path(a.state).exists() else new_state()
    if a.mode == "plan":
        from stock_calls.patterns import load_ohlcv
        state = plan(state, load_ohlcv(a.daily), a.today)
    else:
        from stock_calls.intraday import load_bars
        bars = load_bars(a.bars)
        d = pd.Timestamp(a.today).date()
        opens = {s: float(df[df.index.date == d]["open"].iloc[0]) for s, df in bars.items() if (df.index.date == d).any()}
        state = fill(state, opens, a.today)
    Path(a.out).write_text(json.dumps(state, indent=1))
    pend = ", ".join(f"{o['action']} {o['s']}" for o in state.get("pending", [])) or "nothing"
    held = ", ".join(f"{p['s']} @ {p['entry']}" for p in state["positions"]) or "none"
    print(f"{a.mode} {a.today}: pending {pend}; holding {held}; cash ${state['cash']:,.2f}")


if __name__ == "__main__":
    main()
