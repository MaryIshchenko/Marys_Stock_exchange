"""Before earnings: what to expect from stocks that report in the next 3 weeks.

For each upcoming report we show:
  - beat record: how many of the last 6 reports beat the analysts' estimate, and by how much
  - reaction record: how the stock moved vs the S&P 500 on the first trading day after each report
  - expected move: what the options market is pricing (30-day implied volatility scaled to
    the days until the report plus one day)
  - the read: what that history does and doesn't tell you

What our own data showed (166 reports, 25 large stocks, 2025-2026; data/eps_history.txt):
  - Companies that beat 3 times in a row beat again 93% of the time (vs 75% otherwise).
  - But a beat moved the stock up only 50% of the time: the market already expects it.
  - A miss moved it up only 29% of the time.
  - Past reactions did not predict the next reaction; there was no reliable run-up before reports.
So the useful signal is mostly about risk: a weak beat record means higher odds of a miss,
and misses usually hurt. Holding through earnings is a bet on a big move either way.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FINDINGS = {"n": 166, "beat_after_3": 93, "beat_other": 75, "up_after_beat": 50, "up_after_miss": 29}


def load_history(path: str) -> dict[str, dict]:
    """data/eps_history.txt: 'SYM am|pm DATE EST ACT|DATE EST ACT|...' one line per symbol."""
    out = {}
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        head, *rest = line.split("|")
        sym, tm, *first = head.split()
        out[sym] = {"timing": tm, "reports": [(d, float(e), float(a)) for d, e, a in [first] + [r.split() for r in rest]]}
    return out


def _reaction(close: pd.Series, spy: pd.Series, date: str, timing: str):
    i = close.index.searchsorted(pd.Timestamp(date)) + (1 if timing == "pm" else 0)
    if i < 1 or i >= len(close):
        return None
    r = close.iloc[i] / close.iloc[i - 1] - 1
    b = spy.loc[close.index[i]] / spy.loc[close.index[i - 1]] - 1 if close.index[i] in spy.index else 0
    return float(r - b)


def watch(upcoming: list[dict], history: dict, hist: dict[str, pd.DataFrame], iv: dict[str, float],
          calls: dict[str, str] | None = None, today: pd.Timestamp | None = None) -> list[dict]:
    """upcoming: [{s, date, timing, est}]; iv: {SYM: 30-day implied vol as a decimal}."""
    calls = calls or {}
    today = today or pd.Timestamp.today().normalize()
    spy = hist["SPY"]["close"]
    out = []
    for u in upcoming:
        s = u["s"]
        h = history.get(s, {"timing": u.get("timing") or "pm", "reports": []})
        reps = h["reports"][-6:]
        beats = [a > e for _, e, a in reps]
        surp = [(a - e) / abs(e) for _, e, a in reps if e]
        reacts = []
        if s in hist:
            for d, _, _ in reps:
                r = _reaction(hist[s]["close"], spy, d, h["timing"])
                if r is not None:
                    reacts.append(r)
        days = max(1, int(np.busday_count(today.date(), pd.Timestamp(u["date"]).date())) + 1)
        px = float(hist[s]["close"].iloc[-1]) if s in hist else None
        v = iv.get(s)
        move = round(v * np.sqrt(days / 252) * 100, 1) if v else None
        streak = 0
        for b in reversed(beats):
            if not b:
                break
            streak += 1
        nb = sum(beats)
        if len(beats) >= 3 and streak >= 3:
            read = f"Likely to beat again (last {streak} in a row). A beat alone is not a reason to buy before the report."
            risk = "normal"
        elif len(beats) >= 3:
            read = f"Higher miss risk (beat only {nb} of {len(beats)}). Misses usually hurt; if you own it, consider trimming before the report."
            risk = "high"
        else:
            read = "Not enough history to judge."
            risk = "unknown"
        if move:
            read += f" Options price a ±{move}% swing."
        out.append({"s": s, "date": u["date"], "timing": u.get("timing"), "est": u.get("est"), "days": days,
                    "beats": f"{nb}/{len(beats)}" if beats else None, "streak": streak,
                    "avg_surp": round(float(np.mean(surp)) * 100, 1) if surp else None,
                    "react_up": f"{sum(r > 0 for r in reacts)}/{len(reacts)}" if reacts else None,
                    "react_avg": round(float(np.mean(np.abs(reacts))) * 100, 1) if reacts else None,
                    "move": move, "price": round(px, 2) if px else None, "risk": risk, "call": calls.get(s), "read": read})
    out.sort(key=lambda x: x["date"])
    return out


def summary(items: list[dict]) -> str:
    if not items:
        return "BEFORE EARNINGS\n- No covered stock reports in the next 3 weeks."
    lines = ["BEFORE EARNINGS (next 3 weeks)"]
    for x in items:
        surp = f", avg surprise {x['avg_surp']:+.0f}%" if x["avg_surp"] is not None else ""
        lines.append(f"- {x['s']} reports {x['date']} ({x['timing'] or '?'}): beat {x['beats'] or '?'} recent reports{surp}; "
                     f"stock rose the next day {x['react_up'] or '?'} times. {x['read']}")
    return "\n".join(lines)
