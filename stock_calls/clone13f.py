"""Copy famous managers' 13F top-10 holdings on the day the filing becomes public
(quarter end + 46 days), hold until the next filing, compare with SPY.
Price returns only (no dividends) for both sides."""
import numpy as np, pandas as pd

def parse(path):
    rows = []
    for line in open(path):
        line = line.strip()
        if not line: continue
        mgr, rest = line.split('|', 1); q, h = rest.split(': ', 1)
        y, qn = q.split(); qn = int(qn[1])
        w = {}
        for x in h.split(', '):
            t, p = x.split(); t = t.replace('BRK.A', 'BRK.B').replace('FISV', 'FI')
            w[t] = w.get(t, 0) + float(p)
        qend = pd.Timestamp(year=int(y), month=3 * qn, day=1) + pd.offsets.MonthEnd(0)
        rows.append((mgr, qend, w))
    return rows

def run(rows, px, bench='SPY', lag_days=46):
    dates = px[bench].index
    def tday(d):
        i = dates.searchsorted(d); return dates[i] if i < len(dates) else None
    out, by_mgr = [], {}
    for mgr in sorted({r[0] for r in rows}):
        rs = sorted([r for r in rows if r[0] == mgr], key=lambda r: r[1])
        for k, (_, qend, w) in enumerate(rs):
            d0 = tday(qend + pd.Timedelta(days=lag_days))
            d1 = tday(rs[k + 1][1] + pd.Timedelta(days=lag_days)) if k + 1 < len(rs) else dates[-1]
            if d0 is None or d1 is None or d1 <= d0: continue
            got = {t: v for t, v in w.items() if t in px and d0 in px[t].index and d1 in px[t].index}
            if sum(got.values()) < 0.5 * sum(w.values()): continue
            tot = sum(got.values())
            r = sum(v / tot * (px[t][d1] / px[t][d0] - 1) for t, v in got.items())
            b = px[bench][d1] / px[bench][d0] - 1
            out.append(dict(mgr=mgr, q=str(qend.date()), d0=d0, d1=d1, ret=r, bench=b, covered=round(tot / sum(w.values()), 2)))
    return pd.DataFrame(out)

def stats(df, px, bench='SPY'):
    res = {}
    for mgr, g in list(df.groupby('mgr')) + [('ALL (equal mix)', None)]:
        if g is None:
            # combine: each filing window, average across managers active then (approximate by date grid)
            idx = px[bench].index; idx = idx[idx >= df.d0.min()]
            daily = []
            for m, gm in df.groupby('mgr'):
                s = pd.Series(np.nan, index=idx)
                for _, r in gm.iterrows():
                    pass
            g = df
        yrs = (g.d1.max() - g.d0.min()).days / 365.25
        grow = float(np.prod(1 + g.ret)); bgrow = float(np.prod(1 + g.bench))
        res[mgr] = dict(start=str(g.d0.min().date()), end=str(g.d1.max().date()), periods=int(len(g)),
                        cagr=round((grow ** (1 / yrs) - 1) * 100, 1) if mgr != 'ALL (equal mix)' else None,
                        bench_cagr=round((bgrow ** (1 / yrs) - 1) * 100, 1) if mgr != 'ALL (equal mix)' else None,
                        beat_pct=round(float((g.ret > g.bench).mean()) * 100, 0),
                        avg_edge_per_q=round(float((g.ret - g.bench).mean()) * 100, 2))
    return res
