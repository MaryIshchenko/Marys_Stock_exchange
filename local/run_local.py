"""One loop that runs all of Mary's local scripts on schedule. Start it with:  ./local/start.sh

Weekdays, New York time:
  6:45-7:30  once: outside_data (NOAA outlook, insider buys) + public_watch (SEC insiders, big funds,
             headlines, analyst changes, Reddit buzz, prediction odds) -> pushed to GitHub before the 7:41 report
  16:30-17:30 once: public_watch again (insider filings made during the day)
  every minute, every day (Kalshi trades 24/7): kalshi_log (Bitcoin 15-minute market prices, read-only);
             pushed to GitHub once a day around 7:00
  9:35-16:00 every 5 minutes: price_watch (sell-zone / rethink alerts on your holdings)
             every 30 minutes: git pull (so the watcher uses the latest morning sell plan)
Uses no Claude usage. Stop it with Ctrl+C.
"""
import sys, time, traceback
from datetime import datetime, time as T
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import json
import gitsync, kalshi_log, outside_data, price_watch, public_watch

NY = ZoneInfo("America/New_York")
last = {"outside": None, "public_am": None, "public_pm": None, "watch": 0.0, "pull": 0.0, "kalshi_push": None}


def safe(name, fn):
    try: fn()
    except Exception: print(f"{name} failed:"); traceback.print_exc()


def run_public():
    """Fetch public data; show a Mac notification for each new insider buy/sell in a stock Mary owns."""
    old = {}
    try: old = json.loads(public_watch.OUT.read_text())
    except Exception: pass
    key = lambda r: (r["s"], r["who"], r["side"], r["date"], r["value"])
    seen = {key(r) for rows in ((old.get("sec_insiders") or {}).get("by_symbol") or {}).values() for r in rows}
    doc = public_watch.main()
    own = set(doc.get("owned", []))
    for s, rows in ((doc.get("sec_insiders") or {}).get("by_symbol") or {}).items():
        for r in rows:
            if s in own and key(r) not in seen and seen is not None and old:
                verb = "bought" if r["side"] == "BUY" else "sold"
                price_watch.notify_mac("Insider trade in your stock",
                                       f"{r['who']} ({r['title'] or 'insider'}) {verb} ${r['value']:,.0f} of {s} on {r['date']}.")


def tick(now):
    safe("kalshi_log", kalshi_log.poll)
    if T(7, 0) <= now.time() <= T(7, 30) and last["kalshi_push"] != now.date():
        safe("kalshi_push", kalshi_log.push); last["kalshi_push"] = now.date()
    if now.weekday() >= 5: return
    t, today = now.time(), now.date()
    if T(6, 45) <= t <= T(7, 30) and last["outside"] != today:
        gitsync.pull(); safe("outside_data", outside_data.main); last["outside"] = today
    if T(6, 45) <= t <= T(7, 30) and last["public_am"] != today:
        safe("public_watch", run_public); last["public_am"] = today
    if T(16, 30) <= t <= T(17, 30) and last["public_pm"] != today:
        gitsync.pull(); safe("public_watch", run_public); last["public_pm"] = today
    if T(9, 35) <= t <= T(16, 0):
        if time.time() - last["pull"] >= 1800: gitsync.pull(); last["pull"] = time.time()
        if time.time() - last["watch"] >= 300: safe("price_watch", price_watch.main); last["watch"] = time.time()


if __name__ == "__main__":
    if "--once" in sys.argv:   # quick test: run everything one time, now
        safe("outside_data", lambda: outside_data.main(push="--push" in sys.argv))
        safe("public_watch", lambda: public_watch.main(push="--push" in sys.argv))
        safe("price_watch", price_watch.main); safe("kalshi_log", kalshi_log.poll); sys.exit()
    print("Local runner started. Leave this window open; Ctrl+C to stop.")
    while True:
        tick(datetime.now(NY)); time.sleep(60)
