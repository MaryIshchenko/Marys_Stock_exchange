"""Turn day-desk signals into trade cards sized for the real MCP account (data/trade_rules.json).
A card is a suggestion only. Orders are placed only after Mary says yes to that card in chat (see ORDERS.md)."""
import json, math
from pathlib import Path

RULES = json.loads((Path(__file__).resolve().parent.parent / "data" / "trade_rules.json").read_text())
try:
    BT = json.loads((Path(__file__).resolve().parent.parent / "data" / "intraday_backtest.json").read_text())
except Exception:
    BT = {}
SETUP_NAME = {"gap_go": "Gap up and hold", "gap_rev": "Gap down, green start", "orb": "Opening-range breakout",
              "dip_noon": "Noon dip", "leaders": "Morning leaders", "last_30": "Last 30 minutes", "open_close": "Buy open, sell close"}


def odds(setup):
    """Backtest record for a setup: win chance over all tested trades, and over the most recent sample.
    '5min' = Sep-Nov 2026 (5-minute bars), 'hour' = Jan-Sep 2026 (hourly bars)."""
    recs = [(BT.get(k, {}).get("setups") or {}).get(setup) for k in ("5min", "hour")]
    recs = [r for r in recs if r]
    if not recs: return None
    n = sum(r["trades"] for r in recs)
    win = sum(r["win_pct"] * r["trades"] for r in recs) / n
    recent = (BT.get("5min", {}).get("setups") or {}).get(setup)
    return {"win_pct": round(win), "trades": n, "recent_win_pct": round(recent["win_pct"]) if recent else None,
            "recent_trades": recent["trades"] if recent else None}

def passes(setup, bt=None):
    """RUNBOOK rule: a setup passes only if its average per trade after costs is above +0.10% with t >= 2
    in BOTH the 5-minute and hourly backtest samples."""
    bt = BT if bt is None else bt
    for k in ("5min", "hour"):
        r = (bt.get(k, {}).get("setups") or {}).get(setup)
        if not r or r["avg_pct"] <= 0.10 or r["t"] < 2:
            return False
    return True


def make_card(n, s, setup, text, entry, stop, now_hhmm, rules=RULES, cash=None):
    budget = rules["budget"] if cash is None else max(0.0, min(rules["budget"], cash))
    if stop is None or stop >= entry:
        stop = round(entry * 0.985, 2)  # no natural stop: 1.5% below entry
    risk_ps = round(entry - stop, 2)
    if risk_ps < entry * 0.0035:  # OCO legs must be >= 0.25% from market; keep some room
        risk_ps = round(entry * 0.0035, 2); stop = round(entry - risk_ps, 2)
    target = round(entry + rules["reward_to_risk"] * risk_ps, 2)
    shares = math.floor(min(budget / entry, rules["risk_per_trade"] / risk_ps))
    card = {"n": n, "s": s, "setup": setup, "why": text, "at": now_hhmm, "side": "buy", "limit": round(entry, 2),
            "stop": stop, "target": target, "shares": shares, "risk_usd": round(shares * risk_ps, 2),
            "reward_usd": round(shares * (target - entry), 2), "cost_usd": round(shares * entry, 2),
            "status": "suggested" if shares >= 1 else "too pricey for the $%.0f cash left" % budget,
            "setup_name": SETUP_NAME.get(setup, setup)}
    o = odds(setup)
    if o:
        p = o["win_pct"] / 100
        card.update(win_pct=o["win_pct"], tested=o["trades"], recent_win_pct=o["recent_win_pct"], recent_tested=o["recent_trades"],
                    ev_usd=round(p * card["reward_usd"] - (1 - p) * card["risk_usd"], 2))
    return card

def allowed(cards_today, live_today, now_hhmm, rules=RULES):
    """Can we show another card? live_today = list of real trades with 'pnl' (closed) from the live log."""
    if now_hhmm >= rules["no_new_entries_after"]:
        return False, "no new trades after " + rules["no_new_entries_after"]
    if len([c for c in cards_today if c["shares"] >= 1]) >= rules["max_cards_per_day"]:
        return False, "max %d cards today" % rules["max_cards_per_day"]
    closed = [t for t in live_today if t.get("pnl") is not None]
    if sum(1 for t in closed if t["pnl"] < 0) >= rules["max_losses_per_day"]:
        return False, "%d losing trades today: done for the day" % rules["max_losses_per_day"]
    if sum(t["pnl"] for t in closed) <= -rules["max_loss_per_day"]:
        return False, "daily loss limit reached"
    if rules.get("daily_goal") and sum(t["pnl"] for t in closed) >= rules["daily_goal"]:
        return False, "daily goal of $%d reached: done for the day" % rules["daily_goal"]
    if rules.get("one_position_at_a_time") and any(t.get("pnl") is None for t in live_today):
        return False, "a real trade is still open (one at a time with the $%d budget)" % rules["budget"]
    return True, ""
