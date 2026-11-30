"""Backtests of the 'smart money' setups from TikTok: CRT, FVG retrace, BOS + FVG.
No lookahead: swing points are confirmed only after their right-hand bars close; entries fill at
the next bar's open or at a limit price touched later; if a bar hits both stop and target we
count the stop (conservative). Costs per side as a fraction of price."""
import numpy as np, pandas as pd

def _exit(H, L, C, O, i0, entry, stop, target, side, max_bars, day=None):
    """Walk forward from bar i0 (the fill bar). Returns (exit_price, bars_held)."""
    n = len(C)
    for j in range(i0, min(n, i0 + max_bars)):
        if day is not None and j > i0 and day[j] != day[i0]:
            return O[j - 0] if False else C[j - 1], j - i0  # flat at prior close (end of session)
        first = j == i0
        if side > 0:
            if L[j] <= stop: return (min(stop, entry) if first else min(stop, O[j])), j - i0 + 1
            if not first and H[j] >= target: return max(target, O[j]), j - i0 + 1
        else:
            if H[j] >= stop: return (max(stop, entry) if first else max(stop, O[j])), j - i0 + 1
            if not first and L[j] <= target: return min(target, O[j]), j - i0 + 1
    j = min(n, i0 + max_bars) - 1
    return C[j], j - i0 + 1

def crt(df, max_bars=10, longs=True, shorts=True, intraday=False):
    """Bar i-1 = parent range, bar i sweeps one side, closes back inside. Enter bar i+1 open.
    Target = other side of parent range; stop = sweep extreme."""
    O, H, L, C = (df[k].values for k in ("open", "high", "low", "close"))
    day = df.index.normalize().values if intraday else None
    out = []
    i = 1
    while i < len(C) - 1:
        ph, pl = H[i - 1], L[i - 1]
        side = 0
        if longs and L[i] < pl and H[i] <= ph and pl < C[i] < ph: side = 1
        elif shorts and H[i] > ph and L[i] >= pl and pl < C[i] < ph: side = -1
        if side and (day is None or day[i + 1] == day[i]):
            e = O[i + 1]; stop = L[i] if side > 0 else H[i]; tgt = ph if side > 0 else pl
            if (side > 0 and stop < e < tgt) or (side < 0 and tgt < e < stop):
                x, k = _exit(H, L, C, O, i + 1, e, stop, tgt, side, max_bars, day)
                out.append((df.index[i + 1], side, (x / e - 1) * side, abs(e - stop) / e, df.index[min(len(C) - 1, i + k)])); i += k; continue
        i += 1
    return pd.DataFrame(out, columns=["t", "side", "ret", "risk", "t_out"])

def fvg(df, rr=2.0, wait=12, max_bars=24, bos=False, swing=3, intraday=True, min_gap_atr=0.25):
    """Bullish FVG at bar i: L[i] > H[i-2]. Limit buy at the gap top (H[i-2]) if touched within `wait`
    bars; stop at the gap bottom minus nothing (L[i-2]); target = entry + rr * risk. Mirror for shorts.
    bos=True: only gaps whose displacement bar also closed beyond the last confirmed swing high/low."""
    O, H, L, C = (df[k].values for k in ("open", "high", "low", "close"))
    tr = np.maximum(H - L, np.abs(H - np.r_[C[0], C[:-1]]))
    atr = pd.Series(tr).rolling(14).mean().values
    day = df.index.normalize().values if intraday else None
    n = len(C); out = []; busy_until = -1
    # confirmed swings: pivot at k known at k+swing
    sh = np.full(n, np.nan); sl = np.full(n, np.nan); last_h = last_l = np.nan
    for k in range(swing, n):
        p = k - swing
        if p >= swing:
            if H[p] == max(H[p - swing:p + swing + 1]): last_h = H[p]
            if L[p] == min(L[p - swing:p + swing + 1]): last_l = L[p]
        sh[k], sl[k] = last_h, last_l
    for i in range(2, n - 1):
        if i <= busy_until or not np.isfinite(atr[i]): continue
        for side in (1, -1):
            if side > 0 and L[i] > H[i - 2] and (L[i] - H[i - 2]) >= min_gap_atr * atr[i]:
                if bos and not (np.isfinite(sh[i - 1]) and C[i - 1] > sh[i - 2] or np.isfinite(sh[i]) and C[i] > sh[i - 1]): continue
                e, stop = H[i - 2], L[i - 2]
            elif side < 0 and H[i] < L[i - 2] and (L[i - 2] - H[i]) >= min_gap_atr * atr[i]:
                if bos and not (np.isfinite(sl[i - 1]) and C[i - 1] < sl[i - 2] or np.isfinite(sl[i]) and C[i] < sl[i - 1]): continue
                e, stop = L[i - 2], H[i - 2]
            else:
                continue
            risk = abs(e - stop)
            if risk <= 0: continue
            tgt = e + side * rr * risk
            for j in range(i + 1, min(n, i + 1 + wait)):
                if day is not None and day[j] != day[i]: break
                if (side > 0 and L[j] <= e) or (side < 0 and H[j] >= e):
                    fill = min(e, O[j]) if side > 0 else max(e, O[j])
                    x, k = _exit(H, L, C, O, j, fill, stop, tgt, side, max_bars, day)
                    out.append((df.index[j], side, (x / fill - 1) * side, risk / fill, df.index[min(n - 1, j + k - 1)])); busy_until = j + k
                    break
            break
    return pd.DataFrame(out, columns=["t", "side", "ret", "risk", "t_out"])

def summarize(t, cost):
    if not len(t): return dict(trades=0)
    r = t.ret - 2 * cost
    return dict(trades=int(len(t)), win_pct=round(float((r > 0).mean()) * 100, 1),
                avg_pct=round(float(r.mean()) * 100, 3), total_pct=round(float(r.sum()) * 100, 1),
                t_stat=round(float(r.mean() / (r.std() / np.sqrt(len(r)))), 2) if len(r) > 2 else None,
                first_half=round(float(r[: len(r) // 2].mean()) * 100, 3), second_half=round(float(r[len(r) // 2:].mean()) * 100, 3))
