"""Nightly data collection for Mary's Stock Exchange. Runs on GitHub Actions (.github/workflows/data.yml):
no Claude usage, no Mac needed, no Robinhood login. Writes into OUT (the workflow pushes it to the `data` branch).

    python tools/data/collect.py --out out/            # everything
    python tools/data/collect.py --out out/ --only macro

Files written (all wide tables: one column per symbol or series, one row per day):
  prices_adj.parquet    daily close adjusted for splits AND dividends (Yahoo), 1998 -> today, float32
  prices_close.parquet  daily close, split-adjusted only (matches Robinhood), for checks
  prices_open.parquet   daily open, split-adjusted only (overnight vs daytime studies)
  volume.parquet        daily share volume
  macro.parquet         FRED series (rates, yield curve, inflation, jobs, VIX, dollar, real, oil, credit spreads)
  macro_latest.json     latest value, 1-month and 3-month change and simple regime flags (small, easy to read)
  universe.json         which symbols are in each group, and what failed to download
  meta.json             when it ran, row/column counts, errors
"""
import argparse, io, json, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
START = "1998-01-01"
UA = {"User-Agent": "Mozilla/5.0 (personal research; github actions)"}

ETFS = ["SPY", "QQQ", "IWM", "DIA", "RSP", "EEM", "VWO", "EWZ", "EWW", "FXI", "INDA", "ARGT", "EWJ", "EFA", "BRAZ",
        "GLD", "SLV", "USO", "UNG", "DBC", "TLT", "IEF", "SHY", "TIP", "HYG", "LQD", "UUP", "FXE", "BITO",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "XOP", "OIH", "ITA", "JETS", "IBB", "XBI", "SMH", "KRE", "XHB", "VNQ", "ICLN", "URA", "COPX", "GDX"]
MARKETS = ["^GSPC", "^VIX", "^TNX", "^IRX", "DX-Y.NYB", "BRL=X", "MXN=X", "CL=F", "BZ=F", "NG=F", "GC=F", "HG=F"]
FRED = {
    "fed_funds": "DFF", "t3m": "DTB3", "t2y": "DGS2", "t10y": "DGS10", "t30y": "DGS30",
    "curve_10y_2y": "T10Y2Y", "curve_10y_3m": "T10Y3M", "breakeven_5y": "T5YIE", "real_10y": "DFII10",
    "cpi": "CPIAUCSL", "core_cpi": "CPILFESL", "pce_core": "PCEPILFE", "unemployment": "UNRATE", "payrolls": "PAYEMS",
    "jobless_claims": "ICSA", "vix": "VIXCLS", "dollar_broad": "DTWEXBGS", "brl_per_usd": "DEXBZUS", "mxn_per_usd": "DEXMXUS",
    "wti": "DCOILWTICO", "brent": "DCOILBRENTEU", "high_yield_spread": "BAMLH0A0HYM2", "ig_spread": "BAMLC0A0CM",
    "fin_stress": "STLFSI4", "consumer_sentiment": "UMCSENT", "retail_sales": "RSAFS", "industrial_prod": "INDPRO",
    "housing_starts": "HOUST", "m2": "M2SL", "recession_prob": "RECPROUSM156N",
}


def universe():
    sp = []
    try:  # current S&P 500 list from Wikipedia; fall back to the saved list
        html = urllib.request.urlopen(urllib.request.Request("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", headers=UA), timeout=30).read().decode()
        sp = pd.read_html(io.StringIO(html))[0]["Symbol"].astype(str).str.replace(".", "-", regex=False).tolist()
    except Exception as e:
        print("wikipedia S&P list failed, using saved list:", type(e).__name__)
    if len(sp) < 400:
        sp = [l.strip().replace(".", "-") for l in (ROOT / "data" / "universe_sp500.txt").read_text().splitlines() if l.strip() and not l.startswith("#")]
    extra = set()
    try:  # Mary's own stocks and ideas, from the files the morning run keeps up to date
        sys.path.insert(0, str(ROOT))
        from stock_calls import universe as u, radar as r
        extra |= set(u.OIL) | set(u.BRAZIL) | set(u.EMERGING) | set(r.THEME_TICKERS)
        from daytrade_run import DAYTRADE_LIST
        extra |= set(DAYTRADE_LIST)
    except Exception as e:
        print("could not read the repo's symbol lists:", type(e).__name__, e)
    for f in ("holdings_latest.json", "ideas_latest.json"):
        p = ROOT / "data" / f
        if p.exists():
            d = json.loads(p.read_text())
            extra |= {x["s"] for x in d.get("items", [])} | set(d.get("buys", []))
    extra = {s.replace(".", "-") for s in extra}
    groups = {"sp500": sorted(set(sp)), "etfs": ETFS, "markets": MARKETS, "extra": sorted(extra - set(sp) - set(ETFS))}
    return groups


def download(symbols, chunk=80, tries=3):
    import yfinance as yf
    frames, failed = [], []
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        for t in range(tries):
            try:
                df = yf.download(part, start=START, auto_adjust=False, actions=False, progress=False, threads=True, group_by="column")
                if df is not None and len(df): frames.append(df); break
            except Exception as e:
                print("download retry", i, type(e).__name__, e); time.sleep(10 * (t + 1))
        else:
            failed += part
        time.sleep(2)
    if not frames: return {}, symbols
    big = pd.concat(frames, axis=1)
    out = {}
    for field in ("Adj Close", "Close", "Open", "Volume"):
        if field in big.columns.get_level_values(0):
            w = big[field]; w = w.loc[:, ~w.columns.duplicated()]
            out[field] = w.dropna(how="all", axis=1)
    got = set(out.get("Close", pd.DataFrame()).columns)
    failed += [s for s in symbols if s not in got and s not in failed]
    return out, failed


def fred(series):
    cols = {}
    for name, sid in series.items():
        try:
            raw = urllib.request.urlopen(urllib.request.Request(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={START}", headers=UA), timeout=60).read().decode()
            df = pd.read_csv(io.StringIO(raw))
            df.columns = ["date", "v"]
            s = pd.to_numeric(df["v"], errors="coerce"); s.index = pd.to_datetime(df["date"])
            cols[name] = s.dropna()
        except Exception as e:
            print("FRED failed", name, sid, type(e).__name__)
        time.sleep(0.5)
    return pd.DataFrame(cols).sort_index()


def macro_latest(m):
    """Latest value, 1- and 3-month change, and plain regime flags the reports and the macro study can use."""
    out = {}
    for c in m.columns:
        s = m[c].dropna()
        if s.empty: continue
        last_d = s.index[-1]
        ago = lambda days: s[:last_d - pd.Timedelta(days=days)]
        row = {"date": str(last_d.date()), "value": round(float(s.iloc[-1]), 4)}
        for lab, d in (("chg_1m", 31), ("chg_3m", 92), ("chg_12m", 366)):
            a = ago(d)
            if len(a): row[lab] = round(float(s.iloc[-1] - a.iloc[-1]), 4)
        out[c] = row
    flags = {}
    g = lambda k, f="value": out.get(k, {}).get(f)
    if g("curve_10y_2y") is not None: flags["curve_inverted"] = g("curve_10y_2y") < 0
    if g("fed_funds", "chg_3m") is not None: flags["fed"] = "cutting" if g("fed_funds", "chg_3m") <= -0.2 else "hiking" if g("fed_funds", "chg_3m") >= 0.2 else "on hold"
    if "core_cpi" in m:
        c = m["core_cpi"].dropna(); yoy = c.pct_change(12) * 100
        if len(yoy.dropna()) > 3:
            flags["core_inflation_yoy"] = round(float(yoy.iloc[-1]), 2)
            flags["inflation"] = "rising" if yoy.iloc[-1] > yoy.iloc[-4] + 0.1 else "falling" if yoy.iloc[-1] < yoy.iloc[-4] - 0.1 else "flat"
    if g("vix") is not None: flags["fear"] = "high" if g("vix") >= 25 else "low" if g("vix") <= 15 else "normal"
    if g("dollar_broad", "chg_3m") is not None: flags["dollar"] = "rising" if g("dollar_broad", "chg_3m") > 1 else "falling" if g("dollar_broad", "chg_3m") < -1 else "flat"
    if g("brl_per_usd", "chg_3m") is not None: flags["brazil_real"] = "weakening" if g("brl_per_usd", "chg_3m") > 0.1 else "strengthening" if g("brl_per_usd", "chg_3m") < -0.1 else "flat"
    if g("wti", "chg_3m") is not None: flags["oil"] = "rising" if g("wti", "chg_3m") > 5 else "falling" if g("wti", "chg_3m") < -5 else "flat"
    if g("high_yield_spread") is not None: flags["credit_stress"] = g("high_yield_spread") >= 5
    return {"series": out, "flags": flags}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--only", choices=["prices", "macro"])
    a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    meta = {"ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "start": START, "errors": []}
    if a.only in (None, "macro"):
        m = fred(FRED)
        m.astype("float32").to_parquet(out / "macro.parquet")
        (out / "macro_latest.json").write_text(json.dumps(macro_latest(m), indent=1))
        meta["macro"] = {"series": list(m.columns), "missing": sorted(set(FRED) - set(m.columns)), "last": str(m.index[-1].date()) if len(m) else None}
    if a.only in (None, "prices"):
        groups = universe()
        syms = sorted(set(sum(groups.values(), [])))
        data, failed = download(syms)
        names = {"Adj Close": "prices_adj", "Close": "prices_close", "Open": "prices_open", "Volume": "volume"}
        for k, df in data.items():
            df = df.astype("float32"); df.index = pd.to_datetime(df.index).tz_localize(None)
            df.to_parquet(out / f"{names[k]}.parquet")
        groups["failed"] = failed
        (out / "universe.json").write_text(json.dumps(groups, indent=1))
        c = data.get("Close")
        meta["prices"] = {"symbols": int(c.shape[1]) if c is not None else 0, "days": int(c.shape[0]) if c is not None else 0,
                          "first": str(c.index[0].date()) if c is not None and len(c) else None,
                          "last": str(c.index[-1].date()) if c is not None and len(c) else None, "failed": len(failed)}
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
