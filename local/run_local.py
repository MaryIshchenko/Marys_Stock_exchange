"""One loop that runs all of Mary's local scripts on schedule. Start it with:  ./local/start.sh

Weekdays, New York time:
  6:45-7:30  once: outside_data (NOAA outlook, insider buys) -> pushed to GitHub before the 7:41 report
  9:35-16:00 every 5 minutes: price_watch (sell-zone / rethink alerts on your holdings)
             every 30 minutes: git pull (so the watcher uses the latest morning sell plan)
Uses no Claude usage. Stop it with Ctrl+C.
"""
import sys, time, traceback
from datetime import datetime, time as T
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import gitsync, outside_data, price_watch

NY = ZoneInfo("America/New_York")
last = {"outside": None, "watch": 0.0, "pull": 0.0}


def safe(name, fn):
    try: fn()
    except Exception: print(f"{name} failed:"); traceback.print_exc()


def tick(now):
    if now.weekday() >= 5: return
    t, today = now.time(), now.date()
    if T(6, 45) <= t <= T(7, 30) and last["outside"] != today:
        gitsync.pull(); safe("outside_data", outside_data.main); last["outside"] = today
    if T(9, 35) <= t <= T(16, 0):
        if time.time() - last["pull"] >= 1800: gitsync.pull(); last["pull"] = time.time()
        if time.time() - last["watch"] >= 300: safe("price_watch", price_watch.main); last["watch"] = time.time()


if __name__ == "__main__":
    if "--once" in sys.argv:   # quick test: run everything one time, now
        safe("outside_data", lambda: outside_data.main(push="--push" in sys.argv)); safe("price_watch", price_watch.main); sys.exit()
    print("Local runner started. Leave this window open; Ctrl+C to stop.")
    while True:
        tick(datetime.now(NY)); time.sleep(60)
