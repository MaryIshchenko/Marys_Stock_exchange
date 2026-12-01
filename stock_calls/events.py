"""Event and calendar study: did stocks move in a repeatable way after events or on certain days, beyond luck?

    python -m stock_calls.events closes.csv data/events.json --calendar --opens opens.csv --out result.json

closes.csv / opens.csv: daily split-adjusted closes / opens, one column per symbol, must include SPY.

Three kinds of "events" are tested for every symbol:
  1. Catalog events from data/events.json (elections, wars, Fed, CPI, OPEC, ...).
  2. Calendar days generated from the price history itself (--calendar): weekday, turn of the month,
     pre/post holiday, options expiration, Santa rally, days before/after Fed and CPI, the day after a
     big market move, and per stock: the day after the stock itself jumped or dropped 5%+.
  3. Overnight vs daytime (--opens): buying at the close and selling at the next open, per stock.

Each test measures the move vs the S&P 500 (SPY itself: its own move) from the close BEFORE the event day,
over 1, 5 and 20 trading days (some families use their own window). Luck filters:
  - random days: the same number of random trading days, 2,000 times; p = share at least as extreme (two-sided)
  - multiple testing: Benjamini-Hochberg over every test (false discovery rate 10%)
  - consistency: at least 55% of events move the same way (75% for families under 20 events)
  - still works lately: the 2020-2026 events alone move the same way, with at least a third of the size
Families with fewer than 4 events are case studies only, never patterns.
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

WINDOWS = (1, 5, 20)
MIN_EVENTS = 4
N_RANDOM = 2000
RECENT = pd.Timestamp("2020-01-01")
# Day-to-day families are measured on the stock's own move (vs its normal day), not vs the S&P 500,
# so an S&P 500 swing doesn't make everything else look up or down.
RAW_KINDS = {"calendar", "season", "market"}
# Prices are split-adjusted but NOT dividend-adjusted: funds pay out on fixed calendar days (SPY and many ETFs
# around the quarterly 3rd Friday, bond funds at the start of each month), which shows up as a fake drop.
# Patterns on these families need dividend-adjusted prices before they count.
DIVIDEND_SENSITIVE = {"opex_day", "quad_witching", "week_after_opex", "month_day1", "month_day2", "month_day3",
                      "month_last_day", "turn_of_month", "pre_holiday", "post_holiday"}


# ---------- calendar families ----------
def calendar_families(px, catalog):
    idx = px.index
    days = pd.Series(idx, index=idx)
    fam = {}
    add = lambda k, label, ds, kind="calendar", windows=None, per=None: fam.__setitem__(
        k, {"label": label, "kind": kind, "days": [str(d.date()) for d in ds], **({"windows": windows} if windows else {}), **({"per_symbol": per} if per else {})})
    for i, name in enumerate(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]):
        add(f"dow_{name[:3].lower()}", f"{name}s", idx[idx.dayofweek == i], windows=[1])
    ym = idx.to_period("M")
    first = days.groupby(ym).first(); last = days.groupby(ym).last()
    nth = lambda k: days.groupby(ym).nth(k)
    add("month_last_day", "Last trading day of the month", last, windows=[1])
    for k in (0, 1, 2):
        add(f"month_day{k + 1}", f"Trading day {k + 1} of the month", nth(k), windows=[1])
    add("turn_of_month", "Turn of the month (last day + first 3 days, held 4 days)", last, windows=[4])
    add("mid_month", "Middle of the month (trading days 8-12, held 5 days)", nth(7), windows=[5])
    for m in range(1, 13):
        add(f"month_{m:02d}", pd.Timestamp(2000, m, 1).strftime("%B") + " (whole month)", first[first.dt.month == m], kind="season", windows=[20])
    # holidays: weekdays with no trading
    alld = pd.bdate_range(idx[0], idx[-1]); hol = alld.difference(idx)
    pre = [idx[idx.searchsorted(h) - 1] for h in hol if 0 < idx.searchsorted(h) < len(idx)]
    post = [idx[idx.searchsorted(h)] for h in hol if idx.searchsorted(h) < len(idx)]
    add("pre_holiday", "Day before a market holiday", sorted(set(pre)), windows=[1])
    add("post_holiday", "Day after a market holiday", sorted(set(post)), windows=[1])
    # options expiration: 3rd Friday (or the trading day before it)
    opex, quad = [], []
    for p in sorted(set(ym)):
        fr = pd.date_range(p.start_time, p.end_time, freq="WOM-3FRI")[0]
        j = idx.searchsorted(fr, side="right") - 1
        if j >= 0 and idx[j].to_period("M") == p:
            opex.append(idx[j]); (quad.append(idx[j]) if p.month in (3, 6, 9, 12) else None)
    add("opex_day", "Monthly options expiration day", opex, windows=[1])
    add("quad_witching", "Quarterly options expiration (quad witching)", quad, windows=[1])
    add("week_after_opex", "Week after options expiration", [idx[idx.searchsorted(d) + 1] for d in opex if idx.searchsorted(d) + 1 < len(idx)], windows=[5])
    # Santa rally: last 5 trading days of December + first 2 of January
    dec = [days[(days.dt.year == y) & (days.dt.month == 12)].iloc[-5] for y in sorted(set(idx.year)) if ((days.dt.year == y) & (days.dt.month == 12)).sum() >= 5]
    add("santa_rally", "Santa rally (last 5 days of Dec + first 2 of Jan)", dec, kind="season", windows=[7])
    # around Fed and CPI (from the catalog)
    F = catalog.get("families", {})
    def shift(ds, k):
        out = []
        for d in ds:
            j = idx.searchsorted(pd.Timestamp(d)) + k
            if 0 <= j < len(idx): out.append(idx[j])
        return out
    if "fed_decision_all" in F:
        add("pre_fed", "Day before a Fed decision", shift(F["fed_decision_all"]["days"], -1), kind="fed", windows=[1])
        add("post_fed", "Day after a Fed decision", shift(F["fed_decision_all"]["days"], 1), kind="fed", windows=[1])
    if "cpi_all" in F:
        add("pre_cpi", "Day before an inflation report", shift(F["cpi_all"]["days"], -1), kind="inflation", windows=[1])
    # market state: the day after the S&P 500 moved 2%+
    r = px["SPY"].pct_change()
    add("after_spy_drop2", "Day after the S&P 500 fell 2%+", shift([str(d.date()) for d in r.index[r <= -0.02]], 1), kind="market", windows=[1, 5])
    add("after_spy_jump2", "Day after the S&P 500 rose 2%+", shift([str(d.date()) for d in r.index[r >= 0.02]], 1), kind="market", windows=[1, 5])
    # per stock: the day after the stock itself moved 5%+ more than the S&P 500
    add("after_self_drop5", "Day after this stock fell 5%+ vs the S&P 500", [], kind="stock", windows=[1, 5], per="drop")
    add("after_self_jump5", "Day after this stock rose 5%+ vs the S&P 500", [], kind="stock", windows=[1, 5], per="jump")
    return fam


def per_symbol_days(px, sym, how):
    rel = px[sym].pct_change(fill_method=None) - px["SPY"].pct_change()
    hit = rel.index[(rel <= -0.05) if how == "drop" else (rel >= 0.05)]
    pos = px.index.searchsorted(hit) + 1
    return [str(px.index[j].date()) for j in pos if j < len(px.index)]


# ---------- engine ----------
def rel_returns(px, sym, h, raw=False):
    """Series indexed by reaction day d: move from close(d-1) to close(d+h-1); vs SPY unless raw or sym is SPY."""
    col = px[sym]
    r = col.shift(-(h - 1)) / col.shift(1) - 1
    if sym != "SPY" and not raw: r = r - (px["SPY"].shift(-(h - 1)) / px["SPY"].shift(1) - 1)
    return r


def run(px, catalog, calendar=False, seed=7):
    rng = np.random.default_rng(seed)
    fams = dict(catalog.get("families", {}))
    if calendar: fams.update(calendar_families(px, catalog))
    cache, rows = {}, []
    for fam, f in fams.items():
        for sym in px.columns:
            days = per_symbol_days(px, sym, f["per_symbol"]) if f.get("per_symbol") else f["days"]
            if sym == "SPY" and f.get("per_symbol"): continue
            for h in f.get("windows", WINDOWS):
                raw = f.get("kind") in RAW_KINDS
                key = (sym, h, raw)
                if key not in cache:
                    rr = rel_returns(px, sym, h, raw); cache[key] = (rr, rr.dropna().values)
                rr, pool = cache[key]
                ts = pd.DatetimeIndex([px.index[j] for j in px.index.searchsorted(pd.to_datetime(days)) if j < len(px.index)])
                vals = rr.reindex(ts).dropna()
                n = len(vals)
                if n == 0: continue
                avg = float(vals.mean())
                same = float(max((vals > 0).mean(), (vals < 0).mean()))
                row = {"family": fam, "label": f["label"], "kind": f.get("kind", "event"), "s": sym, "h": h, "n": n,
                       "measure": "own move" if raw else ("own move" if sym == "SPY" else "vs S&P 500"),
                       "avg_pct": round(avg * 100, 3), "same_sign_pct": round(same * 100), "case_study": n < MIN_EVENTS}
                if n <= 12: row["events"] = [[str(d.date()), round(v * 100, 2)] for d, v in vals.items()]
                rec = vals[vals.index >= RECENT]
                if len(rec): row.update(n_recent=len(rec), avg_recent_pct=round(float(rec.mean()) * 100, 3))
                if n >= MIN_EVENTS and len(pool) >= n * 3:
                    rm = rng.choice(pool, size=(N_RANDOM, n)).mean(axis=1); c0 = pool.mean()
                    row["p"] = float((np.abs(rm - c0) >= abs(avg - c0)).mean())
                    row["base_pct"] = round(float(c0) * 100, 3)
                rows.append(row)
    tested = [r for r in rows if "p" in r]
    for r, ok in zip(tested, bh([r["p"] for r in tested])):
        r["survives_fdr"] = ok
        need_same = 55 if r["n"] >= 20 else 75
        edge = r["avg_pct"] - r["base_pct"]
        recent_ok = (r.get("n_recent", 0) >= 3 and np.sign(r["avg_recent_pct"] - r["base_pct"]) == np.sign(edge)
                     and abs(r["avg_recent_pct"] - r["base_pct"]) >= abs(edge) / 3)
        r["recent_ok"] = bool(recent_ok)
        r["needs_dividend_data"] = r["family"] in DIVIDEND_SENSITIVE
        r["pattern"] = bool(ok and r["same_sign_pct"] >= need_same and recent_ok and not r["needs_dividend_data"])
    return rows, tested


def bh(pvals, q=0.10):
    p = np.asarray(pvals); m = len(p)
    if not m: return []
    order = np.argsort(p); ok = np.zeros(m, bool)
    passed = [k for k, i in enumerate(order) if p[i] <= q * (k + 1) / m]
    if passed: ok[order[:max(passed) + 1]] = True
    return ok.tolist()


def overnight(close, open_, cost=0.0005):
    """Per symbol: average overnight move (close -> next open) and daytime move (open -> close), all days and 2020+.
    'net' = overnight average minus a round-trip cost (buy at the close, sell at the next open)."""
    out = []
    for s in close.columns:
        c, o = close[s], open_[s].reindex(close.index)
        night = (o / c.shift(1) - 1).dropna(); day = (c / o - 1).dropna()
        if len(night) < 250: continue
        t = lambda x: float(x.mean() / (x.std() / np.sqrt(len(x)))) if x.std() > 0 else 0.0
        rn = night[night.index >= RECENT]
        out.append({"s": s, "days": len(night), "night_avg_pct": round(night.mean() * 100, 3), "night_t": round(t(night), 1),
                    "day_avg_pct": round(day.mean() * 100, 3), "day_t": round(t(day), 1),
                    "night_win_pct": round((night > 0).mean() * 100, 1), "night_recent_pct": round(rn.mean() * 100, 3) if len(rn) else None,
                    "net_after_cost_pct": round((night.mean() - cost) * 100, 3)})
    return sorted(out, key=lambda r: -r["night_t"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("closes"); ap.add_argument("catalog"); ap.add_argument("--out", required=True)
    ap.add_argument("--calendar", action="store_true"); ap.add_argument("--opens")
    a = ap.parse_args()
    px = pd.read_csv(a.closes, index_col=0, parse_dates=True).sort_index()
    rows, tested = run(px, json.loads(Path(a.catalog).read_text()), calendar=a.calendar)
    pats = sorted([r for r in tested if r["pattern"]], key=lambda r: r["p"])
    res = {"tests": len(tested), "raw_p05": sum(r["p"] < 0.05 for r in tested), "expected_by_luck": round(0.05 * len(tested), 1),
           "patterns": pats, "near_misses": sorted([r for r in tested if r["p"] < 0.005 and not r["pattern"] and not r["needs_dividend_data"]], key=lambda r: r["p"])[:40],
           "needs_dividend_data": sorted([r for r in tested if r["needs_dividend_data"] and r["survives_fdr"]], key=lambda r: r["p"])[:40],
           "case_studies": [r for r in rows if r["case_study"] and r["h"] in (1, 5)]}
    if a.opens:
        res["overnight"] = overnight(px, pd.read_csv(a.opens, index_col=0, parse_dates=True).sort_index())
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(f"{res['tests']} tests; {res['raw_p05']} hit p<0.05 (luck alone ~{res['expected_by_luck']}); {len(pats)} patterns survive every filter")
    print(f"  ({len(res['needs_dividend_data'])} more on dividend-heavy dates wait for dividend-adjusted prices)")
    for r in pats[:80]:
        print(f"  {r['label']} -> {r['s']} {r['h']}d [{r['measure']}]: avg {r['avg_pct']:+.2f}% (normal {r['base_pct']:+.2f}%), n={r['n']}, same way {r['same_sign_pct']}%, "
              f"2020+ {r.get('avg_recent_pct')}% (n={r.get('n_recent')}), p={r['p']:.4f}")
