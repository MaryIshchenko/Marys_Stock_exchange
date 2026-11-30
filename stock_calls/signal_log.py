"""Daily logs for the three inputs we can't backtest from the data we have:

1. Analyst estimate changes: forward EPS implied by price / forward P/E, logged daily.
   A rise over 20 trading days means analysts raised next year's estimate.
2. Options activity: 10-day vs 1-month average call and put volume (pre-market safe).
3. Insider cluster buys: rows from openinsider.com/latest-cluster-buys.

Once enough days are logged, evaluate() checks whether each one predicted the next
5/20 trading days' return vs SPY. Until then it reports how many days are logged.
"""
import csv, os
import numpy as np, pandas as pd

SIG_COLS = ["date", "sym", "px", "fpe", "fwd_eps", "call10", "put10", "call1mo", "put1mo"]
INS_COLS = ["date", "sym", "insiders", "value", "own_chg"]
MIN_DAYS = 60          # logged days before the estimate/options tests mean anything
MIN_INSIDER = 40       # insider events (with 20 days of price after) before that test counts


def _append(path, cols, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        if new: w.writeheader()
        for r in rows: w.writerow({c: r.get(c, "") for c in cols})


def log_signals(quality, today, path):
    """quality = {SYM: {...,'px','fpe','call10','put10','call','put'}} from runbook step 10b."""
    have = set()
    if os.path.exists(path):
        have = {(r["date"], r["sym"]) for r in csv.DictReader(open(path))}
    rows = []
    for s, q in quality.items():
        if (today, s) in have: continue
        px, fpe = q.get("px"), q.get("fpe")
        fe = round(px / fpe, 4) if px and fpe and fpe > 0 else ""
        rows.append(dict(date=today, sym=s, px=px or "", fpe=fpe or "", fwd_eps=fe,
                         call10=q.get("call10", ""), put10=q.get("put10", ""),
                         call1mo=q.get("call", ""), put1mo=q.get("put", "")))
    _append(path, SIG_COLS, rows)
    return len(rows)


def log_insiders(rows, path):
    """rows = [{'date','sym','insiders','value','own_chg'}]; skips (date, sym) already logged."""
    have = set()
    if os.path.exists(path):
        have = {(r["date"], r["sym"]) for r in csv.DictReader(open(path))}
    new = [r for r in rows if (r["date"], r["sym"]) not in have]
    _append(path, INS_COLS, new)
    return len(new)


def _fwd(close, spy, d, H):
    i = close.index.searchsorted(pd.Timestamp(d))
    if i + H >= len(close): return None
    j = spy.index.searchsorted(close.index[i]); k = spy.index.searchsorted(close.index[i + H])
    if k >= len(spy): return None
    return (close.iloc[i + H] / close.iloc[i] - 1) - (spy.iloc[k] / spy.iloc[j] - 1)


def _grp(x):
    return dict(n=int(len(x)), avg=round(float(x.mean()) * 100, 2) if len(x) else None,
                win=round(float((x > 0).mean()) * 100, 1) if len(x) else None)


def evaluate(hist, sig_path, ins_path, cost=0.001):
    """hist = {SYM: DataFrame(close)} incl. SPY. Returns a dict for the dashboard."""
    out = {}
    spy = hist["SPY"]["close"]
    if os.path.exists(sig_path):
        df = pd.read_csv(sig_path)
        days = sorted(df.date.unique())
        out["days_logged"] = len(days)
        if len(days) >= MIN_DAYS:
            df = df.sort_values(["sym", "date"])
            df["rev20"] = df.groupby("sym").fwd_eps.pct_change(20)
            df["csurge"] = df.call10 / df.call1mo
            res = {}
            for name, col in (("estimates_up", "rev20"), ("call_surge", "csurge")):
                rows = []
                for d, g in df.dropna(subset=[col]).groupby("date"):
                    if len(g) < 15: continue
                    q = g[col].rank(pct=True)
                    for s, top in zip(g.sym, q):
                        if s in hist and (top >= .8 or top <= .2):
                            r = _fwd(hist[s]["close"], spy, d, 20)
                            if r is not None: rows.append((d, top >= .8, r - cost))
                r = pd.DataFrame(rows, columns=["d", "top", "ex"])
                if not len(r): res[name] = None; continue
                # top minus bottom on the same day removes moves that hit every stock
                by_day = r.groupby(["d", "top"]).ex.mean().unstack().dropna()
                spread = by_day[True] - by_day[False] if len(by_day) else pd.Series(dtype=float)
                res[name] = {"top": _grp(r[r.top].ex), "bottom": _grp(r[~r.top].ex),
                             "spread_avg": round(float(spread.mean()) * 100, 2) if len(spread) else None,
                             "top_won_days_pct": round(float((spread > 0).mean()) * 100, 1) if len(spread) else None,
                             "note": "20-day windows overlap, so days are not independent; need 3+ months before trusting it"}
            out["tests"] = res
    if os.path.exists(ins_path):
        ins = pd.read_csv(ins_path)
        out["insider_events"] = int(len(ins))
        rr = [r for d, s in zip(ins.date, ins.sym) if s in hist
              for r in [_fwd(hist[s]["close"], spy, d, 20)] if r is not None]
        if len(rr) >= MIN_INSIDER:
            out["insider_test"] = _grp(pd.Series(rr) - cost)
    out["status"] = ("testing" if out.get("days_logged", 0) >= MIN_DAYS else
                     f"collecting: {out.get('days_logged', 0)} of {MIN_DAYS} days logged")
    return out
