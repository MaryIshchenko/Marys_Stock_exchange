"""Event study: how did stocks and sectors move after past events, and is the pattern more than luck?

    python -m stock_calls.events closes.csv data/events.json --out events_result.json

closes.csv: daily split+dividend-adjusted closes, one column per symbol, must include SPY.
For each event family x symbol x window (1, 5, 20 trading days) it measures the move vs the S&P 500
(SPY itself: its own move) from the close BEFORE the reaction day, then filters for luck:
  - random dates: the same number of random trading days, 2,000 times; p = share of random draws at
    least as extreme as the real average (two-sided)
  - consistency: share of events moving the same way
  - multiple testing: Benjamini-Hochberg over every test run (false discovery rate 10%)
  - first half vs second half of the events must agree in sign (families with 6+ events)
Families with fewer than 4 events are reported as case studies only, never as patterns.
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

WINDOWS = (1, 5, 20)
MIN_EVENTS = 4
N_RANDOM = 2000


def event_moves(px, sym, days, h):
    """Moves vs SPY over h trading days starting at each reaction day (close before -> close h days later)."""
    out = []
    for d in days:
        i = px.index.searchsorted(pd.Timestamp(d))
        if i == 0 or i + h - 1 >= len(px): continue
        a, b = px.index[i - 1], px.index[i + h - 1]
        s0, s1 = px.at[a, sym], px.at[b, sym]
        if pd.isna(s0) or pd.isna(s1): continue
        r = s1 / s0 - 1
        if sym != "SPY": r -= px.at[b, "SPY"] / px.at[a, "SPY"] - 1
        out.append((str(px.index[i].date()), float(r)))
    return out


def random_means(px, sym, n, h, rng):
    col = px[sym].dropna(); spy = px["SPY"].reindex(col.index)
    r = col.shift(-(h - 1)) / col.shift(1) - 1
    if sym != "SPY": r = r - (spy.shift(-(h - 1)) / spy.shift(1) - 1)
    r = r.dropna().values
    if len(r) < n * 5: return None
    return rng.choice(r, size=(N_RANDOM, n)).mean(axis=1)


def bh(pvals, q=0.10):
    """Benjamini-Hochberg: boolean list, True = survives at false discovery rate q."""
    p = np.asarray(pvals); m = len(p)
    if not m: return []
    order = np.argsort(p); ok = np.zeros(m, bool)
    passed = [k for k, i in enumerate(order) if p[i] <= q * (k + 1) / m]
    if passed: ok[order[:max(passed) + 1]] = True
    return ok.tolist()


def run(px, catalog, seed=7):
    rng = np.random.default_rng(seed)
    rows = []
    for fam, f in catalog["families"].items():
        for sym in px.columns:
            for h in WINDOWS:
                mv = event_moves(px, sym, f["days"], h)
                n = len(mv)
                if n == 0: continue
                vals = np.array([v for _, v in mv]); avg = vals.mean()
                row = {"family": fam, "label": f["label"], "s": sym, "h": h, "n": n, "avg_pct": round(avg * 100, 2),
                       "same_sign_pct": round(max((vals > 0).mean(), (vals < 0).mean()) * 100),
                       "events": [[d, round(v * 100, 2)] for d, v in mv], "case_study": n < MIN_EVENTS}
                if n >= MIN_EVENTS:
                    rm = random_means(px, sym, n, h, rng)
                    if rm is not None:
                        center = rm.mean()
                        row["p"] = float((np.abs(rm - center) >= abs(avg - center)).mean())
                        if n >= 6:
                            half = n // 2
                            row["halves_agree"] = bool(np.sign(vals[:half].mean()) == np.sign(vals[half:].mean()))
                rows.append(row)
    tested = [r for r in rows if "p" in r]
    for r, ok in zip(tested, bh([r["p"] for r in tested])):
        r["survives_fdr"] = ok
        r["pattern"] = ok and r["same_sign_pct"] >= 75 and r.get("halves_agree", True)
    raw_hits = sum(r["p"] < 0.05 for r in tested)
    return {"tests": len(tested), "raw_p05": raw_hits, "expected_by_luck": round(0.05 * len(tested), 1),
            "patterns": sorted([r for r in tested if r.get("pattern")], key=lambda r: r["p"]),
            "near_misses": sorted([r for r in tested if r["p"] < 0.01 and not r.get("pattern")], key=lambda r: r["p"])[:15],
            "case_studies": [r for r in rows if r["case_study"] and r["h"] == 5],
            "rows": rows}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("closes"); ap.add_argument("catalog"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    px = pd.read_csv(a.closes, index_col=0, parse_dates=True).sort_index()
    res = run(px, json.loads(Path(a.catalog).read_text()))
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(f"{res['tests']} tests; {res['raw_p05']} hit p<0.05 (luck alone would give ~{res['expected_by_luck']}); "
          f"{len(res['patterns'])} survive all filters")
    for r in res["patterns"]:
        print(f"  PATTERN {r['label']} -> {r['s']} {r['h']}d: avg {r['avg_pct']:+.2f}% vs S&P, n={r['n']}, same way {r['same_sign_pct']}%, p={r['p']:.4f}")
    for r in res["near_misses"]:
        print(f"  near miss {r['label']} -> {r['s']} {r['h']}d: avg {r['avg_pct']:+.2f}%, n={r['n']}, same way {r['same_sign_pct']}%, p={r['p']:.4f}")
