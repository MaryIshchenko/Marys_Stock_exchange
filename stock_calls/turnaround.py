"""Turnaround watch: stocks that have been falling and may be about to turn up.

Two stages:

  setting_up  Still falling (down 10%+ from its 3-month high and oversold or on a losing
              streak), but the business looks healthy. Nothing has turned yet: WATCH,
              wait for a turn signal.
  turning     One of the turn signals fired in the last 3 trading days (see SETUPS).
              Becomes "BUY - potential turnaround" only when at least 2 business facts
              support it and nothing serious argues against it; otherwise WATCH.

Every signal carries its backtest record (how often stocks beat the S&P 500 within a week
and a month after it fired, over the last 4 years), so a weak signal is shown as weak.

Inputs: daily OHLCV history (>= ~260 bars), screener fundamentals (quality.json),
the backtest results (backtest.json). Price-only signals: no peeking at future data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .backtest import features, panel

TURN = {
    "dip in an uptrend": "pulled back hard (RSI under 35) while its 12-month trend is still up",
    "oversold, RSI turning up": "was oversold (RSI under 30) and RSI just climbed back above 35",
    "gap-up after 3+ down days": "after 3+ down days, opened more than 2% higher (often news)",
    "turnaround in a 12-month downtrend": "after weeks below its 50-day average, jumped on heavy volume or closed back above its 20-day average",
    "turnaround in a 12-month uptrend": "after weeks below its 50-day average, jumped on heavy volume or closed back above its 20-day average",
    "stopped falling (higher low)": "fell 15%+, then stopped making new lows for 2 weeks and closed back above its 20-day average",
}
LOOKBACK = 3          # a turn signal counts if it fired in the last 3 sessions
MIN_SUPPORT = 3       # business facts needed for a BUY (2 is enough to watch a stock that is still falling)
MAX_BUYS = 5
MAX_PER_SECTOR = 2    # a sector-wide bounce (e.g. all refiners) shouldn't fill the list


def _support(sym: str, q: dict, med: dict, call: str | None) -> tuple[list[str], list[str]]:
    x = q.get(sym) or {}
    pro, con = [], []
    s = x.get("surp")
    if s is not None:
        (pro if s > 0.02 else con if s < -0.02 else []).append(
            f"{'beat' if s > 0 else 'missed'} its last earnings estimate by {abs(s) * 100:.0f}% ({x.get('eps_date', '')})")
    g = x.get("revg")
    if g is not None:
        if g > max(0.08, med.get("revg", 0)):
            pro.append(f"revenue up {g * 100:.0f}% vs a year ago")
        elif g < 0:
            con.append(f"revenue down {abs(g) * 100:.0f}% vs a year ago")
    roe, opm = x.get("roe"), x.get("opm")
    if roe is not None and opm is not None:
        if roe > med.get("roe", 0.15) and opm > med.get("opm", 0.1):
            pro.append(f"very profitable (return on equity {roe * 100:.0f}%, operating margin {opm * 100:.0f}%)")
        elif opm < 0 or roe < 0:
            con.append("losing money")
    elif roe is not None and roe < 0:
        con.append("losing money")
    d = x.get("debt")
    if d is not None and d > 0.6:
        con.append(f"heavy debt ({d * 100:.0f}% of capital)")
    fpe = x.get("fpe")
    if fpe and med.get("fpe") and fpe < 0.8 * med["fpe"]:
        pro.append(f"cheap: {fpe:.1f}x next year's earnings (typical {med['fpe']:.1f}x)")
    if call in ("SELL", "AVOID"):
        con.append(f"the overall model rates it {call}")
    return pro, con


def _stats(bt: dict, setup: str) -> dict:
    r = (bt.get("setups") or {}).get(setup) or {}
    out = {}
    for h in ("week", "month"):
        v = r.get(h) or {}
        if v.get("cases"):
            out[h] = [v.get("beat_spy_pct"), v.get("avg_excess_pct"), v.get("cases")]
    return out


def scan(hist: dict[str, pd.DataFrame], quality: dict, backtest: dict, calls: dict[str, str] | None = None,
         owned: set | None = None, bench: str = "SPY") -> list[dict]:
    calls, owned = calls or {}, owned or set()
    hist = {s: d for s, d in hist.items() if len(d) >= 260 and s != bench}
    close, opn, vol = panel(hist, "close"), panel(hist, "open"), panel(hist, "volume")
    F = features(close, opn, vol)
    fac, st = F["factors"], F["setups"]
    med = {}
    for k in ("revg", "roe", "opm", "fpe"):
        vals = [v[k] for v in quality.values() if isinstance(v, dict) and isinstance(v.get(k), (int, float))]
        if vals:
            med[k] = float(np.median(vals))
    rs = fac["rsi"]
    hi63 = close.rolling(63).max()
    low20 = close.rolling(20).min()
    out = []
    for s in close.columns:
        c = close[s].dropna()
        if len(c) < 260:
            continue
        last = c.index[-1]
        px = float(c.iloc[-1])
        hi = float(hi63[s].loc[last])
        hi_date = str(c.iloc[-63:].idxmax().date())
        drop = px / hi - 1
        fired = [k for k in TURN if bool(st[k][s].iloc[-LOOKBACK:].fillna(False).any())]
        down_days = int((c.diff().iloc[-10:] < 0)[::-1].cumprod().sum())
        r = float(rs[s].iloc[-1])
        pro, con = _support(s, quality, med, calls.get(s))
        base = {"s": s, "px": round(px, 2), "drop": round(drop * 100, 1), "hi": round(hi, 2), "hi_date": hi_date,
                "rsi": round(r, 0), "pro": pro, "con": con, "owned": s in owned, "call": calls.get(s)}
        if fired:
            # prefer the signal with the better backtest record
            best = max(fired, key=lambda k: ((_stats(backtest, k).get("week") or [0])[0] or 0))
            low = float(low20[s].iloc[-1])
            stop = round((low / px - 1) * 100, 1)
            buy = len(pro) >= MIN_SUPPORT and not con
            out.append({**base, "stage": "turning", "verdict": "BUY" if buy else "WATCH", "setup": best,
                        "setup_text": TURN[best], "also": [k for k in fired if k != best], "stats": _stats(backtest, best),
                        "low20": round(low, 2), "stop_pct": stop,
                        "plan": (f"Buy and hold 1-4 weeks; review every Friday; exit if it closes below the recent low ${low:,.2f} ({stop:+.0f}%)"
                                 if buy else "Watch only: the chart turned but the business facts don't back it up enough")})
        elif drop <= -0.10 and (r < 35 or down_days >= 4) and len(pro) >= 2 and not con:
            out.append({**base, "stage": "setting_up", "verdict": "WATCH", "setup": None,
                        "setup_text": f"down {abs(drop) * 100:.0f}% from its {hi_date} high" +
                                      (f", {down_days} down days in a row" if down_days >= 4 else "") + f", RSI {r:.0f}",
                        "stats": {}, "plan": "Not turned yet. Wait for a turn signal (it will move to Turning now when one fires)"})
    order = {("turning", "BUY"): 0, ("turning", "WATCH"): 1, ("setting_up", "WATCH"): 2}
    out.sort(key=lambda x: (order[(x["stage"], x["verdict"])], -len(x["pro"]), x["drop"]))
    # Diversify: at most MAX_PER_SECTOR buys per sector and MAX_BUYS in total
    seen, n = {}, 0
    for x in out:
        if x["verdict"] != "BUY":
            continue
        sec = (quality.get(x["s"]) or {}).get("sector") or "Other"
        x["sector"] = sec
        if calls.get(x["s"]) == "BUY":
            continue  # already a BUY in the main model: keep it, don't use up a slot
        if n >= MAX_BUYS or seen.get(sec, 0) >= MAX_PER_SECTOR:
            x["verdict"] = "WATCH"
            x["capped"] = True
            x["plan"] = f"Watch: same story as stronger {sec} picks above; the list keeps at most {MAX_PER_SECTOR} per sector"
            continue
        seen[sec] = seen.get(sec, 0) + 1
        n += 1
    out.sort(key=lambda x: (order[(x["stage"], x["verdict"])], -len(x["pro"]), x["drop"]))
    return out


def summary(items: list[dict]) -> str:
    def stat(x):
        w = (x.get("stats") or {}).get("week")
        return f" History: after this signal, stocks beat the S&P 500 within a week {w[0]:.0f}% of the time ({w[2]} cases)." if w else ""
    lines = ["TURNAROUND WATCH"]
    t = [x for x in items if x["stage"] == "turning"]
    su = [x for x in items if x["stage"] == "setting_up"]
    for x in [x for x in t if x["verdict"] == "BUY" or len(x["pro"]) >= 2][:8]:
        tag = ("BUY - potential turnaround" if x["verdict"] == "BUY" else
               "WATCH - sector limit reached" if x.get("capped") else "WATCH - turn signal, weak support")
        lines.append(f"- {x['s']}: {tag}. Down {abs(x['drop']):.0f}% from its {x['hi_date']} high, then {x['setup_text']}."
                     + (f" For: {'; '.join(x['pro'])}." if x["pro"] else "") + (f" Against: {'; '.join(x['con'])}." if x["con"] else "")
                     + stat(x) + f"\n    Plan: {x['plan']}")
    if not t:
        lines.append("- No turn signals today.")
    secs = {}
    for x in t:
        if x["verdict"] == "BUY":
            secs.setdefault((x.get("sector") or "Other"), []).append(x["s"])
    for sec, names in secs.items():
        if len(names) >= 3:
            lines.append(f"Concentration warning: {len(names)} of these are {sec} ({', '.join(names)}). They tend to move together, so treat them as one bet.")
    rest = [x["s"] for x in t if not (x["verdict"] == "BUY" or len(x["pro"]) >= 2)]
    if rest:
        lines.append("Also turned up but weak business support (watch only): " + ", ".join(rest))
    if su:
        lines.append("Setting up (still falling, healthy business; waiting for a turn): " +
                     "; ".join(f"{x['s']} ({x['setup_text']})" for x in su[:6]))
    return "\n".join(lines)
