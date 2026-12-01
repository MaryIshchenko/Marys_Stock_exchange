# Real orders: how a chat session places Mary's trades

Set by Mary on 2026-11-30. Rules live in `data/trade_rules.json`. Read both before any order.

## Hard rules
- Only account **MCP (768785115)**. Never the main account (535232698): it stays read-only.
- Only after Mary says yes **to a specific card in chat** ("buy 1", "yes to SMCI"). A card on the dashboard or in a push is not a yes. Silence is not a yes.
- Long only. Whole shares only.
- **Never borrow (Mary's standing rule).** The full cost of every buy must be covered by Mary's own cash in the account (`cash` from `get_portfolio`, which includes unsettled sale proceeds). Never use margin buying power, even if Robinhood shows more. If cash doesn't cover it, size down or skip the card.
- Only cards with `status: "suggested"` from today's `daytrades/<today>` doc, and only while `cards_blocked` is empty and it is before 15:00 New York time.
- If the price has moved more than 0.5% above the card's limit, say so and don't chase: offer the card at the new price with a re-sized stop/shares, and ask again.

## Steps for "buy N"
1. `db_get` `daytrades/<today>`; find card N. `db_get` `live/<today>` (may not exist). Check the limits in `trade_rules.json` against the live log (max 3 trades, stop after 2 losses or -$15).
2. `get_portfolio` for 768785115: buying power must cover `shares x limit`.
3. `get_equity_quotes` for the symbol; apply the 0.5% chase rule.
4. `review_equity_order`: account 768785115, side buy, type limit, limit_price = card limit, quantity = card shares, time_in_force gfd, market_hours regular_hours.
5. Show Mary in 4 lines: what, shares x price = cost, stop and target, $ at risk / $ possible gain. Ask "Place it?" Wait for yes.
6. On yes: `place_equity_order` with a new ref_id. Follow the tool's guide: if Robinhood needs Mary to approve in the app, tell her.
7. When the buy has filled (`get_equity_orders`), protect it: `review_advanced_order` then `place_advanced_order` OCO sell, same shares, take_profit = card target, stop_loss = card stop, gfd. Tell Mary it's protected.
8. Log it: `merge` `live/<today>` with `{trades: [... {n, s, shares, entry, stop, target, order_id, oco_id, opened_at}]}`.

## Closing
- The OCO closes the trade at the stop or the target.
- By **15:50** anything still open must be closed (day trades only): ask Mary "Close SMCI now at ~$X?" and, on yes, cancel the OCO and sell at a marketable limit. If she isn't there, leave it: never sell without her yes; tell her it's still open and the OCO expires at the close.
- After a close, write `pnl` and `closed_at` into `live/<today>`, and add one line to the dashboard scoreboard.

## Never
- Never raise the budget, risk per trade, or the number of trades without Mary changing `trade_rules.json` herself in chat.
- Never place, change or cancel anything in a scheduled run. Scheduled runs only make cards and send them.

## Exits are GTC
Exit (stop + target) orders are placed as GTC (good till cancelled) so a trade carried overnight stays protected.
No-AI reminders (`.github/workflows/reminders.yml`) push a generic 9:35 / 3:05 note to Mary's phone via ntfy; they contain no trade details.

## Logging a closed trade
When a real trade closes, update its entry in `live/<date it opened>`: set `pnl` (dollars, after the fill prices), `exit`, and `closed_date` (YYYY-MM-DD). The dashboard's Cash flow tab counts it on `closed_date`.
