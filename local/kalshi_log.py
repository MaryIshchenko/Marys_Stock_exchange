"""Log Kalshi's 15-minute Bitcoin markets every minute, plus the Bitcoin price, then record how each window ended.
NO TRADING: it only reads Kalshi's public market data (no account, no key).

    python3 local/kalshi_log.py --once      # one snapshot now (test)
    (run_local.py calls poll() every minute and push() once a day)

Writes data/local/kalshi/YYYY-MM-DD.csv (UTC date), one row per open market per minute:
  ts, ticker, close_time, target, yes_bid, yes_ask, no_bid, no_ask, last, volume, btc
and data/local/kalshi/results.csv: ticker, close_time, target, result (yes/no), settle_value.
Later, `python3 -m stock_calls.kalshi_check` asks: when a contract cost X cents, did it win more than X% of the time
after fees? If not, there is no edge.
"""
import csv, json, re, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gitsync

API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ["KXBTC15M"]                    # add "KXETH15M" etc. later if wanted
DIR = Path(__file__).resolve().parents[1] / "data" / "local" / "kalshi"
COLS = ["ts", "ticker", "close_time", "target", "yes_bid", "yes_ask", "no_bid", "no_ask", "last", "volume", "btc"]
_pending = {}                            # ticker -> close_time, waiting for a result


def get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Mary's Stock Exchange logger)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def dollars(m, k):
    """Kalshi gives prices either as '<k>_dollars' strings or as integer cents in <k>."""
    v = m.get(f"{k}_dollars")
    if v not in (None, ""): return float(v)
    v = m.get(k)
    return None if v is None else float(v) / 100


def target(m):
    for k in ("floor_strike", "cap_strike"):
        if m.get(k) not in (None, ""): return float(m[k])
    for k in ("yes_sub_title", "subtitle", "title", "rules_primary"):
        x = re.search(r"\$([\d,]+\.\d+|[\d,]+)", m.get(k) or "")
        if x: return float(x.group(1).replace(",", ""))
    return None


def btc():
    try: return float(get("https://api.coinbase.com/v2/prices/BTC-USD/spot")["data"]["amount"])
    except Exception: return None


def poll():
    DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc); spot = btc(); rows = []
    for s in SERIES:
        for m in get(f"{API}/markets?series_ticker={s}&status=open&limit=20").get("markets", []):
            rows.append([now.isoformat(timespec="seconds"), m["ticker"], m.get("close_time"), target(m),
                         dollars(m, "yes_bid"), dollars(m, "yes_ask"), dollars(m, "no_bid"), dollars(m, "no_ask"),
                         dollars(m, "last_price"), m.get("volume_fp") or m.get("volume"), spot])
            _pending[m["ticker"]] = m.get("close_time")
    f = DIR / f"{now.date()}.csv"; new = not f.exists()
    with f.open("a", newline="") as fh:
        w = csv.writer(fh)
        if new: w.writerow(COLS)
        w.writerows(rows)
    settle()
    return len(rows)


def settle():
    """Look up windows that have closed and record yes/no."""
    res = DIR / "results.csv"; done = set()
    if res.exists():
        with res.open() as fh: done = {r["ticker"] for r in csv.DictReader(fh)}
    now = datetime.now(timezone.utc).isoformat()
    out = []
    for t, ct in list(_pending.items()):
        if t in done: _pending.pop(t, None); continue
        if ct and ct > now: continue
        try: m = get(f"{API}/markets/{t}")["market"]
        except Exception: continue
        if m.get("result") in ("yes", "no"):
            out.append([t, m.get("close_time"), target(m), m["result"], m.get("expiration_value") or m.get("settlement_value")])
            _pending.pop(t, None)
    if out:
        new = not res.exists()
        with res.open("a", newline="") as fh:
            w = csv.writer(fh)
            if new: w.writerow(["ticker", "close_time", "target", "result", "settle_value"])
            w.writerows(out)


def push():
    files = sorted(DIR.glob("*.csv"))
    if files: gitsync.commit_push(files, f"kalshi log {datetime.now(timezone.utc).date()}")


if __name__ == "__main__":
    n = poll(); print(f"logged {n} open Kalshi markets to {DIR}")
    if "--push" in sys.argv: push()
