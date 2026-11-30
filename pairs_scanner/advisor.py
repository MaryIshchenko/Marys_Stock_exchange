"""Turn scanner output + the desk's remembered positions into recommendations.

Fixed, testable rules so every run behaves the same way:

New ideas (status "proposed" -> shown under "Needs your answer")
  * Strict-tier pair with |z| >= Z_ENTRY and not already proposed/open.
  * Proposals nobody answered expire after PROPOSAL_TTL_DAYS.

Open pairs (you said "I took it")
  * CLOSE - take profit: |z| <= Z_EXIT, or z crossed zero since entry.
  * CLOSE - stop: |z| >= Z_STOP (gap kept widening; the relationship may be broken).
  * CLOSE - time stop: open longer than TIME_STOP_HALF_LIVES x half-life.
  * CLOSE - broken: pair no longer cointegrated in the recent window.
  * HOLD otherwise.
  No "add more" calls: adding to a widening gap is how pairs traders blow up.

Paper P&L is equal-dollar: half long one leg, half short the other.
"""

from __future__ import annotations

from datetime import datetime, timezone

Z_ENTRY = 2.0
Z_EXIT = 0.5
Z_STOP = 3.5
TIME_STOP_HALF_LIVES = 3.0
BROKEN_P = 0.20
PROPOSAL_TTL_DAYS = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _days_since(iso: str | None, now: datetime) -> float:
    if not iso:
        return 0.0
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (now - t).total_seconds() / 86400


def legs_for(pair_a: str, pair_b: str, z: float) -> tuple[str, str]:
    """(long, short). z > 0 means A is rich vs B."""
    return (pair_b, pair_a) if z > 0 else (pair_a, pair_b)


def paper_pnl_pct(entry: dict, current: dict) -> float | None:
    try:
        lr = current["long_px"] / entry["long_px"] - 1
        sr = current["short_px"] / entry["short_px"] - 1
    except (KeyError, TypeError, ZeroDivisionError):
        return None
    return round((lr - sr) / 2 * 100, 2)


def snapshot(sig: dict, long: str, short: str, prices: dict, now: datetime) -> dict:
    return {"z": sig["z"], "long_px": prices.get(long), "short_px": prices.get(short), "at": now.isoformat()}


def advise(signals: list[dict], positions: list[dict], prices: dict, now: datetime | None = None) -> dict:
    """signals: rows from scan (pair, tier, z, half_life_days, coint_p_recent, group, hedge_ratio, a, b).
    positions: documents from the desk's `positions` collection (with `_id`).
    prices: latest price per ticker.
    Returns {"updates": [...docs to merge], "new": [...docs to create], "changes": [...human lines]}.
    """
    now = now or _now()
    by_pair = {s["pair"]: s for s in signals}
    updates, new, changes = [], [], []
    active_pairs = set()

    for p in positions:
        status, pid, pair = p.get("status"), p["_id"], p.get("pair")
        sig = by_pair.get(pair)

        if status == "proposed":
            active_pairs.add(pair)
            if _days_since(p.get("rec_at"), now) > PROPOSAL_TTL_DAYS:
                updates.append({"_id": pid, "status": "expired", "recommendation": "WAIT",
                                "rec_note": "No answer for 3 days; idea expired.", "rec_at": now.isoformat()})
                changes.append(f"{pair}: idea expired (no answer).")
            elif sig:
                cur = snapshot(sig, p["long"], p["short"], prices, now)
                rec, note = "OPEN", f"Still diverged (z {sig['z']:+.2f})."
                if abs(sig["z"]) < Z_ENTRY:
                    rec, note = "WAIT", f"Gap has narrowed to z {sig['z']:+.2f}; no longer an entry."
                upd = {"_id": pid, "current": cur, "recommendation": rec, "rec_note": note}
                if rec != p.get("recommendation"):
                    upd["rec_at"] = now.isoformat()
                    changes.append(f"{pair}: {p.get('recommendation')} -> {rec}. {note}")
                updates.append(upd)
            continue

        if status != "open":
            continue
        active_pairs.add(pair)
        entry = p.get("entry") or {}
        if not sig:
            updates.append({"_id": pid, "recommendation": "CLOSE", "rec_at": now.isoformat(),
                            "rec_note": "Pair dropped out of the scan (data missing or relationship gone). Consider closing."})
            changes.append(f"{pair}: CLOSE - dropped out of the scan.")
            continue

        z = sig["z"]
        cur = snapshot(sig, p["long"], p["short"], prices, now)
        ez = entry.get("z")
        crossed = isinstance(ez, (int, float)) and ez * z < 0
        hl = sig.get("half_life_days") or 20
        age = _days_since(p.get("opened_at"), now) * 252 / 365  # calendar -> trading days

        if abs(z) <= Z_EXIT or crossed:
            rec, note = "CLOSE", f"Gap closed (z {z:+.2f}). Take the profit."
        elif abs(z) >= Z_STOP:
            rec, note = "CLOSE", f"Stop: gap widened to z {z:+.2f}. The relationship may have broken."
        elif sig.get("coint_p_recent", 0) > BROKEN_P:
            rec, note = "CLOSE", "Stop: pair no longer moves together in recent data."
        elif age > TIME_STOP_HALF_LIVES * hl:
            rec, note = "CLOSE", f"Time stop: open {age:.0f} trading days, about {TIME_STOP_HALF_LIVES:.0f}x the usual reversion time."
        else:
            rec, note = "HOLD", f"z {z:+.2f}, reverting as expected. Target |z| <= {Z_EXIT}."

        upd = {"_id": pid, "current": cur, "recommendation": rec, "rec_note": note,
               "pnl_pct": paper_pnl_pct(entry, cur)}
        if rec != p.get("recommendation"):
            upd["rec_at"] = now.isoformat()
            changes.append(f"{pair}: {p.get('recommendation')} -> {rec}. {note}")
        updates.append(upd)

    for s in signals:
        if s.get("tier") != "strict" or abs(s["z"]) < Z_ENTRY or s["pair"] in active_pairs:
            continue
        long, short = legs_for(s["a"], s["b"], s["z"])
        snap = snapshot(s, long, short, prices, now)
        pid = f"{s['pair'].replace('/', '-')}-{now:%Y%m%d}"
        new.append({"_id": pid, "pair": s["pair"], "group": s["group"], "long": long, "short": short,
                    "hedge_ratio": s.get("hedge_ratio"), "status": "proposed", "recommendation": "OPEN",
                    "rec_note": f"{s['pair']} gap is unusually wide (z {s['z']:+.2f}). Check the news before acting.",
                    "rec_at": now.isoformat(), "proposed": snap, "current": snap,
                    "half_life_days": s.get("half_life_days")})
        changes.append(f"{s['pair']}: NEW idea, long {long} / short {short} (z {s['z']:+.2f}).")

    return {"updates": updates, "new": new, "changes": changes}
