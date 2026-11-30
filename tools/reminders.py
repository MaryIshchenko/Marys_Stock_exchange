"""No-AI phone reminders (GitHub Actions -> ntfy.sh). Sends NO trade details: no symbols, prices or account info.
Mary subscribes to the topic in the free ntfy app. Never trades, never reads the account."""
import os, sys, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TOPIC = os.environ.get("NTFY_TOPIC", "mse-mary-e8a62e1684")
MSG = {
    "open":  ("Market open", "Market is open. If you have trade cards today they come at :05 each hour. Any open trade is protected by its stop/target."),
    "close": ("3:05 check", "If you have an open trade, decide before 3:50: tell Claude 'close <SYM>' or 'hold'. No open trade = nothing to do."),
}
now = datetime.now(ZoneInfo("America/New_York"))
slot = sys.argv[1] if len(sys.argv) > 1 else "close"
if now.weekday() >= 5 or slot not in MSG:
    sys.exit(0)
title, body = MSG[slot]
req = urllib.request.Request(f"https://ntfy.sh/{TOPIC}", data=body.encode(),
                             headers={"Title": title, "Priority": "high" if slot == "close" else "default"})
urllib.request.urlopen(req, timeout=15)
print("sent", slot)
