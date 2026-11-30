"""Day-trading backtest and live signals (long only, flat by the close).

Data: Robinhood get_equity_historicals with interval 5minute (about 12 weeks max per call)
or hour (about 2.5 years). Times are converted to New York time; regular session only.

Setups tested (all buy-only, all exit by 15:55 at the latest):
  orb        Opening-range breakout: price trades above the high of the first 30 minutes
             between 10:00 and 11:30 -> buy; stop at the opening-range low; sell at the close.
  gap_go     Gapped up 2%+ and the first 30 minutes closed above the open -> buy at 10:00;
             stop at the morning low; sell at the close.
  gap_rev    Gapped down 2%+ but the first 30 minutes closed green -> buy at 10:00;
             stop at the morning low; sell at the close.
  leaders    At 10:30, buy the 3 stocks up the most since the open (vs SPY); sell at the close.
  dip_noon   At 12:00, stock is down 3%+ from the open -> buy; sell at the close.
  last_30    If the stock is up since yesterday's close at 15:30 -> buy at 15:30, sell at 16:00.
  open_close Baseline: buy every stock at the open, sell at the close.

Costs: 0.05% per side (spread + slippage; Robinhood charges no commission), 0.10% round trip.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

COST = 0.0010  # round trip
NY = "America/New_York"


def load_bars(paths: list[str]) -> dict[str, pd.DataFrame]:
    out = {}
    for p in paths:
        payload = json.loads(Path(p).read_text())
        for res in payload["data"]["results"]:
            bars = [b for b in res.get("bars", []) if not b.get("interpolated")]
            if not bars:
                continue
            idx = pd.to_datetime([b["begins_at"] for b in bars], utc=True).tz_convert(NY)
            df = pd.DataFrame({k: [float(b[f"{k}_price"]) for b in bars] for k in ("open", "high", "low", "close")}, index=idx)
            df["volume"] = [float(b.get("volume") or 0) for b in bars]
            df = df[~df.index.duplicated(keep="last")].sort_index()
            step = {"5minute": 5, "10minute": 10, "30minute": 30, "hour": 60}.get(res.get("interval"), 5)
            mins = df.index.hour * 60 + df.index.minute
            # keep bars that overlap the regular session (an hourly bar starting 9:00 covers 9:30-10:00)
            df = df[(mins + step > 570) & (mins < 960)]
            sym = res["symbol"]
            out[sym] = pd.concat([out[sym], df]).sort_index() if sym in out else df
            out[sym] = out[sym][~out[sym].index.duplicated(keep="last")]
    return out


def _t(hhmm: str):
    return pd.Timestamp(hhmm).time()


def _days(df: pd.DataFrame):
    for d, g in df.groupby(df.index.date):
        if len(g) >= 4:
            yield d, g


def trades(bars: dict[str, pd.DataFrame], step_min: int) -> pd.DataFrame:
    """Simulate every setup on every symbol-day. Returns one row per trade."""
    rows = []
    prev_close = {}
    spy_day = {}
    if "SPY" in bars:
        for d, g in _days(bars["SPY"]):
            spy_day[d] = g
    opening = 30 if step_min <= 30 else 60  # first 30 min on 5-min bars, first hour on hourly bars
    leaders_pool = {}
    for s, df in bars.items():
        for d, g in _days(df):
            o = g["open"].iloc[0]
            pc = prev_close.get(s)
            prev_close[s] = g["close"].iloc[-1]
            end = g["close"].iloc[-1]
            t0 = g.index[0]
            orng = g[g.index < t0 + pd.Timedelta(minutes=opening)]
            rest = g[g.index >= t0 + pd.Timedelta(minutes=opening)]
            if orng.empty or rest.empty:
                continue
            oh, ol, oc = orng["high"].max(), orng["low"].min(), orng["close"].iloc[-1]
            entry_px = rest["open"].iloc[0]

            def run(entry_time_px, stop, after):
                """Buy at entry price; exit at stop (if hit after entry) or at the close."""
                path = g[g.index >= after]
                if stop is not None and len(path) and (path["low"] <= stop).any():
                    return stop / entry_time_px - 1
                return end / entry_time_px - 1

            # orb: first bar after the opening range whose high crosses the OR high, before 11:30
            win = rest[rest.index.time < _t("11:30")]
            hit = win[win["high"] > oh]
            if len(hit):
                ts = hit.index[0]
                px = max(oh * 1.0005, hit["open"].iloc[0])  # buy just above the range high
                r = run(px, ol, ts + pd.Timedelta(minutes=step_min))
                rows.append((s, d, "orb", r - COST))
            if pc:
                gap = o / pc - 1
                if gap >= 0.02 and oc > o:
                    rows.append((s, d, "gap_go", run(entry_px, ol, rest.index[0]) - COST))
                if gap <= -0.02 and oc > o:
                    rows.append((s, d, "gap_rev", run(entry_px, ol, rest.index[0]) - COST))
            noon = g[g.index.time >= _t("12:00")]
            if len(noon) and noon["open"].iloc[0] / o - 1 <= -0.03:
                rows.append((s, d, "dip_noon", end / noon["open"].iloc[0] - 1 - COST))
            if pc and step_min <= 30:
                late = g[g.index.time >= _t("15:30")]
                if len(late) and late["open"].iloc[0] > pc:
                    rows.append((s, d, "last_30", end / late["open"].iloc[0] - 1 - COST))
            rows.append((s, d, "open_close", end / o - 1 - COST))
            # leaders: record return from open to 10:30 and from 10:30 to close
            t1030 = g[g.index.time >= _t("10:30")]
            if len(t1030) and s != "SPY":
                p = t1030["open"].iloc[0]
                leaders_pool.setdefault(d, []).append((s, p / o - 1, end / p - 1))
    for d, lst in leaders_pool.items():
        sp = spy_day.get(d)
        base = 0.0
        if sp is not None:
            t = sp[sp.index.time >= _t("10:30")]
            base = t["open"].iloc[0] / sp["open"].iloc[0] - 1 if len(t) else 0.0
        for s, early, later in sorted(lst, key=lambda x: x[1] - base, reverse=True)[:3]:
            rows.append((s, d, "leaders", later - COST))
    return pd.DataFrame(rows, columns=["s", "d", "setup", "ret"])


def summarize(t: pd.DataFrame, n_days: int) -> dict:
    out = {}
    for k, g in t.groupby("setup"):
        r = g["ret"]
        se = r.std(ddof=1) / np.sqrt(len(r)) if len(r) > 1 else np.nan
        # day-level P&L (equal $ in each trade that day) to judge "money per day"
        daily = g.groupby("d")["ret"].mean()
        out[k] = {"trades": int(len(r)), "trade_days": int(daily.size), "days_total": n_days,
                  "win_pct": round(float((r > 0).mean() * 100), 1),
                  "avg_pct": round(float(r.mean() * 100), 3), "median_pct": round(float(r.median() * 100), 3),
                  "t": round(float(r.mean() / se), 2) if se and se > 0 else None,
                  "worst_day_pct": round(float(daily.min() * 100), 2), "best_day_pct": round(float(daily.max() * 100), 2),
                  "green_days_pct": round(float((daily > 0).mean() * 100), 1)}
    return out


def pair_trades(a: pd.DataFrame, b: pd.DataFrame, enter: float = 0.01, exit_: float = 0.0025, cost: float = 0.0005) -> list[tuple]:
    """Intraday pairs, long only: during 10:00-15:00, when one stock lags its partner by more
    than `enter` since the open, buy the laggard at the next bar's open; sell when the gap
    closes to within `exit_` or at the close. One trade per day per pair."""
    out = []
    for d, ga in a.groupby(a.index.date):
        gb = b[b.index.date == d]
        j = ga.index.intersection(gb.index)
        if len(j) < 10:
            continue
        A, B = ga.loc[j], gb.loc[j]
        spread = np.log(A["close"] / A["open"].iloc[0]) - np.log(B["close"] / B["open"].iloc[0])
        times = pd.Series(j.time, index=j)
        ok = (times >= _t("10:00")) & (times < _t("15:00"))
        sig = spread[ok & (spread.abs() > enter)]
        if sig.empty:
            continue
        ts = sig.index[0]
        i = j.get_loc(ts)
        if i + 1 >= len(j):
            continue
        lag, lead = (A, B) if sig.iloc[0] < 0 else (B, A)
        entry = lag["open"].iloc[i + 1]
        after = spread.iloc[i + 1:]
        closed = after[after.abs() <= exit_]
        exit_px = lag["close"].loc[closed.index[0]] if len(closed) else lag["close"].iloc[-1]
        out.append((d, "A" if lag is A else "B", float(exit_px / entry - 1 - cost)))
    return out
