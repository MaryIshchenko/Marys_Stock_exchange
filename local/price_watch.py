"""Watch Mary's holdings against their sell plan during market hours, on her Mac.

Reads data/holdings_latest.json (written by the morning run) and checks live prices from Yahoo Finance.
Alerts once per stock, per kind, per day:
  near_zone  price within 3% of the 1-month sell zone
  at_zone    price at or above the sell zone
  rethink    price below the rethink level
Alerts show as a Mac notification (with details). If NTFY_TOPIC is set, the phone gets a short
ping with NO stock names or prices (that topic is public), just "check the dashboard".
Read-only: never trades, never touches the Robinhood account.
"""
import json, os, subprocess, sys, urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
HOLD = ROOT / "data" / "holdings_latest.json"
STATE = Path(__file__).resolve().parent / ".state.json"   # git-ignored
NY = ZoneInfo("America/New_York")


def yahoo(sym):
    return sym.replace(".", "-")   # PBR.A -> PBR-A


def prices(syms):
    import yfinance as yf
    out = {}
    for s in syms:
        try:
            p = yf.Ticker(yahoo(s)).fast_info["last_price"]
            if p and p > 0: out[s] = float(p)
        except Exception as e:
            print("no price for", s, type(e).__name__)
    return out


def check(items, px):
    """Pure logic (tested): returns [(sym, kind, text)]."""
    alerts = []
    for x in items:
        s, p = x.get("s"), px.get(x.get("s"))
        if not p: continue
        z, r, cost = x.get("zone"), x.get("rethink"), x.get("cost")
        vs = f" ({(p / cost - 1) * 100:+.0f}% vs what you paid)" if cost else ""
        if z and p >= z:
            alerts.append((s, "at_zone", f"{s} ${p:.2f} reached its sell zone ${z:.2f}{vs}. Consider selling some."))
        elif z and p >= z * 0.97:
            alerts.append((s, "near_zone", f"{s} ${p:.2f} is within 3% of its sell zone ${z:.2f}{vs}."))
        if r and p < r:
            alerts.append((s, "rethink", f"{s} ${p:.2f} fell below its rethink level ${r:.2f}{vs}. Check whether the reason you bought still holds."))
    return alerts


def notify_mac(title, text):
    if sys.platform != "darwin": print("[notify]", title, "|", text); return
    esc = lambda v: v.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(["osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}" sound name "Glass"'])


def notify_phone(n):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic: return
    body = f"{n} of your stocks hit a sell-plan level. Open the dashboard (My stocks) to see which."
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), headers={"Title": "Sell plan alert"})
    try: urllib.request.urlopen(req, timeout=15)
    except Exception as e: print("ntfy failed:", e)


def main():
    if not HOLD.exists(): print("no holdings file yet"); return
    doc = json.loads(HOLD.read_text()); items = doc.get("items", [])
    today = datetime.now(NY).date().isoformat()
    try: state = json.loads(STATE.read_text())
    except Exception: state = {}
    if state.get("date") != today: state = {"date": today, "seen": []}
    px = prices([x["s"] for x in items if x.get("s")])
    new = [a for a in check(items, px) if f"{a[0]}:{a[1]}" not in state["seen"]]
    for s, kind, text in new:
        notify_mac("Mary's Stock Exchange", text); print("ALERT", text)
        state["seen"].append(f"{s}:{kind}")
    if new: notify_phone(len(new))
    STATE.write_text(json.dumps(state))
    print(f"{datetime.now(NY):%H:%M} checked {len(px)}/{len(items)} holdings, {len(new)} new alerts")


if __name__ == "__main__":
    main()
