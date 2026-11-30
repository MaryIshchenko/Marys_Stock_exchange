"""Turn day-desk signals into trade cards sized for the real MCP account (data/trade_rules.json).
A card is a suggestion only. Orders are placed only after Mary says yes to that card in chat (see ORDERS.md)."""
import json, math
from pathlib import Path

RULES = json.loads((Path(__file__).resolve().parent.parent / "data" / "trade_rules.json").read_text())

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
            "status": "suggested" if shares >= 1 else "too pricey for the $%.0f cash left" % budget}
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
