"""One calm asset, many bar sizes: is there a pattern that repeats?

    python -m stock_calls.calm --intraday m5.json m30.json h1.json --closes closes.csv --opens opens.csv \
        --extra-daily slv_day.json --fed fed.csv --cpi cpi.csv --symbols GLD SLV TLT KO --out calm.json

Every idea is tested the same way, per symbol and per bar size:
  time_of_day     average return of each bar of the day (e.g. 10:00-10:30)
  follow_through  does a big up/down bar get followed by the same or the opposite move?
  spy_lead        does SPY's last bar tell us anything about this asset's next bar?
  open_to_close   does the first 30 minutes predict the last 30 minutes (known "intraday momentum")?
  overnight       close-to-open vs open-to-close (daily, since 2007)
  weekday, month_turn, after_big_day, fed_day, cpi_day   (daily, since 2007)
Luck filters: a t-test, Benjamini-Hochberg over every test run (10%), and the effect must point the same way
in the first and second half of the data (and, for daily, since 2020). Trade check: what a $1,000 position
would have made per trade after 0.03% cost (intraday) or 0.05% (daily), in the newer half only.
GLD and SLV pay no dividends, so their daily data is clean; TLT/KO overnight numbers include small dividend drops.
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats as st
from stock_calls.barpredict import load, resample
from stock_calls.macro import bh

RESULTS = []


def test(sym, frame, idea, detail, x, cost, split_at=None, recent_from=None):
    """x: a Series of per-trade returns (long; negate for a short/avoid idea before calling). Records one test."""
    x = x.dropna()
    if len(x) < 30: return
    mid = split_at if split_at is not None else x.index[len(x) // 2]
    a, b = x[x.index < mid], x[x.index >= mid]
    t, p = st.ttest_1samp(x, 0)
    r = {"symbol": sym, "frame": frame, "idea": idea, "detail": detail, "n": int(len(x)),
         "avg_pct": round(x.mean() * 100, 4), "up_pct": round((x > 0).mean() * 100, 1), "p": float(p),
         "first_half_pct": round(a.mean() * 100, 4), "second_half_pct": round(b.mean() * 100, 4),
         "second_half_n": int(len(b)), "after_cost_pct_2nd_half": round((abs(b.mean()) - cost) * 100, 4),
         "usd_per_1000_2nd_half": round((abs(b.mean()) - cost) * 1000, 2)}
    r["halves_agree"] = bool(np.sign(a.mean()) == np.sign(b.mean()) == np.sign(x.mean()) and abs(b.mean()) >= abs(x.mean()) / 3)
    if recent_from is not None:
        rc = x[x.index >= recent_from]
        r["since_2020_pct"] = round(rc.mean() * 100, 4) if len(rc) else None
        r["halves_agree"] = r["halves_agree"] and len(rc) >= 20 and np.sign(rc.mean()) == np.sign(x.mean())
    RESULTS.append(r)


def intraday(sym, df, spy, frame, cost):
    d = df.copy(); day = d.index.date; c = d["c"]
    nxt = c.groupby(day).shift(-1) / c - 1          # next bar, same day
    r1 = c.groupby(day).pct_change()
    first = d.groupby(day)["o"].transform("first")
    r1 = r1.fillna(c / first - 1)                   # the first bar's return is open->close of that bar
    slot = d.index.strftime("%H:%M")
    # time of day: return of the bar that STARTS at each slot (open of bar -> close of bar)
    own = c / d["o"] - 1
    for s, g in own.groupby(slot):
        test(sym, frame, "time_of_day", f"bar starting {s}", g, cost)
    # follow-through vs reversal after big bars (top / bottom 10% of this asset's bars)
    q_hi, q_lo = r1.quantile(0.9), r1.quantile(0.1)
    test(sym, frame, "follow_through", "after a big UP bar, next bar (long)", nxt[r1 >= q_hi], cost)
    test(sym, frame, "follow_through", "after a big DOWN bar, next bar (long)", nxt[r1 <= q_lo], cost)
    # SPY lead: SPY's last bar big up/down -> this asset's next bar
    if spy is not None and sym != "SPY":
        s = spy.reindex(d.index)["c"]; sr = s.groupby(day).pct_change()
        test(sym, frame, "spy_lead", "after SPY big UP bar, next bar (long)", nxt[sr >= sr.quantile(0.9)], cost)
        test(sym, frame, "spy_lead", "after SPY big DOWN bar, next bar (long)", nxt[sr <= sr.quantile(0.1)], cost)
        rel = r1 - sr
        test(sym, frame, "spy_lead", "after lagging SPY a lot, next bar (long)", nxt[rel <= rel.quantile(0.1)], cost)
        test(sym, frame, "spy_lead", "after beating SPY a lot, next bar (long)", nxt[rel >= rel.quantile(0.9)], cost)


def open_vs_close(sym, m5, cost):
    """Intraday momentum: sign of first 30 min (9:30-10:00) -> last 30 min (15:30-16:00), and 'rest of day'."""
    d = m5; day = d.index.date
    rows = []
    for dt, g in d.groupby(day):
        g = g.between_time("09:30", "15:55")
        if len(g) < 70: continue
        o = g["o"].iloc[0]; a = g.between_time("09:30", "09:55"); z = g.between_time("15:30", "15:55"); m = g.between_time("10:00", "15:25")
        rows.append({"d": pd.Timestamp(dt), "first": a["c"].iloc[-1] / o - 1, "mid": m["c"].iloc[-1] / m["o"].iloc[0] - 1,
                     "pre_last": z["o"].iloc[0] / o - 1, "last": z["c"].iloc[-1] / z["o"].iloc[0] - 1})
    x = pd.DataFrame(rows).set_index("d")
    if x.empty: return
    sgn = np.sign(x["first"])
    test(sym, "5min", "open_to_close", "trade the last 30 min in the direction of the first 30 min", sgn * x["last"], cost)
    test(sym, "5min", "open_to_close", "trade 10:00-15:30 in the direction of the first 30 min", sgn * x["mid"], cost)
    test(sym, "5min", "open_to_close", "trade the last 30 min in the direction of the day so far", np.sign(x["pre_last"]) * x["last"], cost)


def daily(sym, close, open_, fed, cpi, cost):
    c, o = close.dropna(), open_.reindex(close.index)
    rec = pd.Timestamp("2020-01-01"); mid = pd.Timestamp("2017-01-01")
    cc = c.pct_change(); night = o / c.shift(1) - 1; day = c / o - 1
    test(sym, "day", "overnight", "hold overnight (close -> next open)", night, cost, mid, rec)
    test(sym, "day", "overnight", "hold daytime (open -> close)", day, cost, mid, rec)
    for k, nm in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri"]):
        test(sym, "day", "weekday", f"{nm} close-to-close", cc[cc.index.dayofweek == k], cost, mid, rec)
    ym = c.index.to_period("M"); last = pd.Series(c.index, index=c.index).groupby(ym).transform("max")
    pos_from_end = pd.Series(range(len(c)), index=c.index).groupby(ym).transform(lambda s: s.max() - s)
    pos_in = pd.Series(range(len(c)), index=c.index).groupby(ym).transform(lambda s: s - s.min())
    tom = (pos_from_end == 0) | (pos_in <= 2)
    test(sym, "day", "month_turn", "last day + first 3 days of the month", cc[tom], cost, mid, rec)
    test(sym, "day", "month_turn", "other days", cc[~tom], cost, mid, rec)
    nxt1 = cc.shift(-1); nxt5 = c.shift(-5) / c - 1
    for thr in (0.02, 0.03):
        test(sym, "day", "after_big_day", f"after a {thr*100:.0f}%+ DROP, next day", nxt1[cc <= -thr], cost, mid, rec)
        test(sym, "day", "after_big_day", f"after a {thr*100:.0f}%+ DROP, next 5 days", nxt5[cc <= -thr], cost, mid, rec)
        test(sym, "day", "after_big_day", f"after a {thr*100:.0f}%+ JUMP, next day", nxt1[cc >= thr], cost, mid, rec)
        test(sym, "day", "after_big_day", f"after a {thr*100:.0f}%+ JUMP, next 5 days", nxt5[cc >= thr], cost, mid, rec)
    # streaks: 3 down days in a row
    dn3 = (cc < 0) & (cc.shift(1) < 0) & (cc.shift(2) < 0); up3 = (cc > 0) & (cc.shift(1) > 0) & (cc.shift(2) > 0)
    test(sym, "day", "streak", "after 3 down days, next day", nxt1[dn3], cost, mid, rec)
    test(sym, "day", "streak", "after 3 up days, next day", nxt1[up3], cost, mid, rec)
    for nm, dates in (("fed_day", fed), ("cpi_day", cpi)):
        if dates is None: continue
        idx = c.index[c.index.isin(dates)]
        test(sym, "day", nm, f"{nm.replace('_', ' ')} itself (close-to-close)", cc.reindex(idx), cost, mid, rec)
        prev = c.index[np.searchsorted(c.index, idx) - 1]
        test(sym, "day", nm, f"day before {nm.replace('_', ' ')}", cc.reindex(prev), cost, mid, rec)
        after = c.index[np.minimum(np.searchsorted(c.index, idx) + 1, len(c) - 1)]
        test(sym, "day", nm, f"day after {nm.replace('_', ' ')}", cc.reindex(after), cost, mid, rec)


def bars_daily(path, sym):
    r = [x for x in json.loads(Path(path).read_text())["data"]["results"] if x["symbol"] == sym][0]["bars"]
    i = pd.to_datetime([b["begins_at"][:10] for b in r])
    return pd.Series([float(b["close_price"]) for b in r], i), pd.Series([float(b["open_price"]) for b in r], i)


def main(a):
    syms = a.symbols
    m5 = load([a.intraday[0]]); m30 = load([a.intraday[1]]); h1 = load([a.intraday[2]])
    frames = {"5min": (m5, 0), "15min": (m5, 15), "30min": (m30, 0), "hour": (h1, 0)}
    for fr, (B, mins) in frames.items():
        R = {s: resample(df, mins) for s, df in B.items()}
        for s in syms:
            if s in R: intraday(s, R[s], R.get("SPY"), fr, 0.0003)
    for s in syms:
        if s in m5: open_vs_close(s, m5[s], 0.0003)
    C = pd.read_csv(a.closes, index_col=0, parse_dates=True); O = pd.read_csv(a.opens, index_col=0, parse_dates=True)
    fed = pd.to_datetime(pd.read_csv(a.fed)["date"]) if a.fed else None
    cpi = pd.to_datetime(pd.read_csv(a.cpi)["release_date"]) if a.cpi else None
    for s in syms:
        if s in C:
            daily(s, C[s], O[s], fed, cpi, 0.0005)
        elif a.extra_daily:
            c, o = bars_daily(a.extra_daily, s); daily(s, c, o, fed, cpi, 0.0005)
    for r, ok in zip(RESULTS, bh([r["p"] for r in RESULTS])):
        r["survives_luck_test"] = ok
        r["pattern"] = bool(ok and r["halves_agree"])
        r["tradeable"] = bool(r["pattern"] and r["usd_per_1000_2nd_half"] > 0)
    pats = sorted([r for r in RESULTS if r["pattern"]], key=lambda r: r["p"])
    near = sorted([r for r in RESULTS if not r["pattern"] and r["halves_agree"] and r["p"] < 0.05], key=lambda r: r["p"])
    out = {"symbols": syms, "tests": len(RESULTS), "patterns": pats, "near_misses": near[:25],
           "by_symbol": {s: sum(1 for r in pats if r["symbol"] == s) for s in syms}, "all": RESULTS}
    Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    print(f"{len(RESULTS)} tests, {len(pats)} patterns, {len(near)} near misses")
    for r in pats:
        print(f"  PATTERN {r['symbol']:4s} {r['frame']:5s} {r['detail']}: avg {r['avg_pct']:+.3f}% (n={r['n']}, up {r['up_pct']}%) "
              f"halves {r['first_half_pct']:+.3f}/{r['second_half_pct']:+.3f}  ${r['usd_per_1000_2nd_half']}/trade on $1k  p={r['p']:.1e}")
    for r in near[:25]:
        print(f"  near    {r['symbol']:4s} {r['frame']:5s} {r['detail']}: avg {r['avg_pct']:+.3f}% (n={r['n']}) halves {r['first_half_pct']:+.3f}/{r['second_half_pct']:+.3f} p={r['p']:.3f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--intraday", nargs=3, required=True, help="5minute, 30minute and hour files")
    ap.add_argument("--closes", required=True); ap.add_argument("--opens", required=True); ap.add_argument("--extra-daily")
    ap.add_argument("--fed"); ap.add_argument("--cpi"); ap.add_argument("--symbols", nargs="+", default=["GLD", "SLV", "TLT", "KO"])
    ap.add_argument("--out", required=True)
    main(ap.parse_args())
