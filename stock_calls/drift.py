"""Earnings drift test: after a report, does the stock keep moving in the direction of the
surprise / first-day reaction? Entry = close of the first trading day after the news
(so we never use the reaction we could not have traded), excess return vs SPY."""
import numpy as np, pandas as pd

def load_events(path):
    out = []
    for line in open(path):
        p = line.split()
        if len(p) < 3: continue
        s, tm = p[0], p[1]
        for e in " ".join(p[2:]).split('|'):
            d, est, act = e.split()
            out.append((s, tm, pd.Timestamp(d), float(est), float(act)))
    return out

def run(hist, path, horizons=(5, 20, 60)):
    spy = hist['SPY']['close']; rows = []
    for s, tm, d, est, act in load_events(path):
        if s not in hist: continue
        c = hist[s]['close']; idx = c.index
        pos = idx.searchsorted(d) if tm == 'am' else idx.searchsorted(d + pd.Timedelta(days=1))
        if pos < 1 or pos >= len(idx): continue
        sp = lambda i: spy.iloc[min(spy.index.searchsorted(idx[i]), len(spy) - 1)]
        day1 = (c.iloc[pos] / c.iloc[pos - 1] - 1) - (sp(pos) / sp(pos - 1) - 1)
        surp = (act - est) / max(abs(est), .05)
        for H in horizons:
            if pos + H >= len(idx): continue
            ex = (c.iloc[pos + H] / c.iloc[pos] - 1) - (sp(pos + H) / sp(pos) - 1)
            rows.append(dict(s=s, d=d, H=H, surp=surp, day1=day1, ex=ex))
    return pd.DataFrame(rows)

def summarize(df, cost=0.001):
    res = {}
    for H, x in df.groupby('H'):
        x = x.copy(); x['ex'] -= cost
        half = x.d < x.d.median()
        def grp(m):
            g = x[m]; return dict(n=int(len(g)), avg=round(g.ex.mean()*100, 2), med=round(g.ex.median()*100, 2),
                                  win=round((g.ex > 0).mean()*100, 1),
                                  avg_h1=round(g[half[m]].ex.mean()*100, 2), avg_h2=round(g[~half[m]].ex.mean()*100, 2))
        q = x.surp.rank(pct=True)
        res[int(H)] = {'big_beat': grp(q >= 2/3), 'miss_or_small': grp(q <= 1/3),
                       'day1_up': grp(x.day1 > 0.02), 'day1_down': grp(x.day1 < -0.02),
                       'beat_and_up': grp((x.surp > 0) & (x.day1 > 0.02)), 'all': grp(x.ex == x.ex)}
    return res
