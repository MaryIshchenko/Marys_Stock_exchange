# Runbook for scheduled runs

Scheduled tasks follow this file. It is written for Claude running in a fresh cloud session.

**Mode: OBSERVE (paper).** Never place, review, cancel or approve orders. Never call any Robinhood tool whose name starts with `place_`, `review_`, `cancel_`, `decline_` or `exercise_`, and never create alerts or change watchlists. Read-only tools only.

## Fixed IDs

- Dashboard ("Mary's Stock Exchange") artifact slug: `4554c8e9-61bc-4be9-83d3-7a7fea898dfc`
- Dashboard URL: https://claude.ai/artifact/9ZZFWfoQ9j1P189NWwS54P
- Database collections:
  - `positions/<id>`: one document per pair idea.
  - `reports/<YYYY-MM-DD>`: the daily report text.
  - `meta/status`: the last run.

## Steps (both run types)

1. **Set up.** Run `pip install --break-system-packages -q pandas numpy statsmodels` in the repo root.
2. **Prices.** Call `get_equity_historicals` once:
   - `symbols`: every ticker in `pairs_scanner/config.py` → `UNIVERSE`.
   - `start_time`: about 3 years before today.
   - `interval`: `day`.
   - `adjustment_type`: `all`.

   The result is usually too large and gets saved to a file. Copy that file to `prices.json`. If it comes back inline, write it to `prices.json`.
3. **Positions.** Call `db_query` on the slug above with collection `positions`. Write `positions.json` as a JSON list, with each item being the document's data plus `"_id": <id>`. Keep each document's `version` aside, because you need it for writes. An empty database means `[]`.
4. **Intraday only.** Call `get_equity_quotes` for all universe tickers, in batches of 20. Write `quotes.json` as `{"TICKER": last_trade_price_as_number}`.
5. **Run.** Run `python3 daily.py --robinhood-json prices.json --positions positions.json [--quotes quotes.json] --out run.json`.
6. **News check.** Do this for every item in `run.json.new` and every update whose `recommendation` is CLOSE and differs from the stored one.
   - Run one WebSearch per ticker for the last ~2 weeks of news.
   - If there's a company-specific event (earnings miss or beat, guidance change, M&A, lawsuit, CEO change) that explains the gap, add ` News: <one-line summary>.` to `rec_note`.
   - For a **new** idea where the event looks like a lasting change, set `recommendation` to `WAIT` and say why. The gap may be permanent.
7. **Write to the dashboard.** Use `db_write`, one call at a time and at most 50 ops per call.
   - **New ideas:** `set` on `positions/<_id>`, with the data minus `_id`.
   - **Updates:** `merge` on `positions/<_id>`, with the data minus `_id`, and `ifVersion` = the version from step 3. If a write is refused for its version, re-query that document, re-apply, and retry once.
   - **Daily only:** `set` on `reports/<as_of date>`, with `{"date", "at": now ISO, "summary": <the report text below>}`.
   - **Always:** `set` on `meta/status`, with `{"mode": "paper", "last_run": now ISO, "last_kind": "daily"|"intraday"}`. Use `ifVersion` if it exists, and get it via `db_get`.
8. **Final message.** This is what gets emailed and pushed to Mary's phone, so keep it short and plain. No tool chatter.


## Module 2: Stock calls (daily run only, after the pairs steps)

The universe is built fresh each day. Use read-only tools only.

1. **Owned.** Call `get_equity_positions` for account `535232698` (Mary's main account, which is read-only to you) and collect the symbols.
2. **Watchlist.** Call `get_watchlists`, then `get_watchlist_items` for each list named in `stock_calls/universe.py` → `WATCHLIST_NAMES`. Keep only instrument symbols.
3. **Themes.** Add `OIL`, `BRAZIL` and `EMERGING` from `stock_calls/universe.py`.
4. **S&P 500 ideas.** Run 4 `preview_scan` calls, one per `SP500_SECTOR_GROUPS` entry.
   - Filters: `{"expression":"symbol","predicate":"PREDICATE_IN_LIST","values":["SP500"]}` and `{"filter_type":"FILTER_TYPE_SECTOR","predicate":"PREDICATE_ANY_OF","values":<group>}`.
   - Columns: `Market cap`, `Forward P/E`, `PEG`, `RSI`.
   - Save each response to a file, then run `python3 -m stock_calls.screen scan1.json scan2.json scan3.json scan4.json`. That gives `{"cheap":[...],"pricey":[...]}`.
   - The groups are `sp_cheap` and `sp_pricey`.
5. **Groups.** Write `groups.json` as `{SYM: [labels]}`, with each symbol carrying every label that applies (`owned`, `watchlist`, `oil`, `brazil`, `emerging`, `sp_cheap`, `sp_pricey`).
6. **Valuation.** Run one `preview_scan` with filter `{"expression":"symbol","predicate":"PREDICATE_ANY_OF","values":<all symbols>}` and columns `P/E`, `Forward P/E`, `PEG`, `Sector`.
   - `fundamentals[SYM] = {"pe_ratio": P/E or else Forward P/E or null, "sector": Sector code}`.
   - If a symbol is missing from the scan (e.g. PBR.A), take `pe_ratio` from `get_equity_fundamentals`.
7. **Analysts.** Call `get_equity_analyst_ratings` with up to 75 symbols per call. Then `ratings[SYM] = result.ratings`, keeping `updated_at`.
8. **Earnings.** Call `get_earnings_calendar` with `days=7` and `symbols` = all symbols. Then `earnings[SYM] = report.date`.
9. **Prices.** Call `get_equity_historicals` with:
   - `symbols`: all symbols plus `SPY`, at most 75 per call.
   - `start_time`: 15 months ago.
   - `interval`: `day`.
   - `adjustment_type`: `all`.

   Save each response file.
10. **Score.** Write `inputs.json = {"ratings","fundamentals","owned","groups","earnings"}`, then run `python3 calls.py --prices <files> --inputs inputs.json --out calls.json`.
11. **Save the calls.** Write `calls/<today>` to the dashboard: `set` with `{date, as_of, spy, calls}`. Trim each call to these keys:
    - `symbol`, `call`, `groups`, `price`
    - `p_week`, `p_month`, `p_year`
    - `analyst_target`, `analyst_upside_pct`
    - `earnings_soon`, `reasons_for`, `reasons_against`

    Drop empty or null keys. Keep it under 200 KB.
12. **Grade.**
    - Call `db_query` on `calls` (all documents) and on `opinions` (add `_id`).
    - Run `python3 grade.py --prices <files> --calls calls_docs.json --opinions opinions.json --out grades.json`.
    - `set` `scoreboard/latest` = `grades.scoreboard` plus `{"at": now}`.
    - For each `grades.opinion_updates` item, `merge` `opinions/<_id>` with `{result, rel_return_pct}`. Each existing document needs its `ifVersion`.
13. **News check.** For every **owned SELL** and the **top 3 BUYs**, run one WebSearch each. If there's company-specific news from the last 2 weeks, add one line to the final message: `News: ...`.

## Daily final message, part 2

Append the `summary` from `calls.json` (holdings to review, top BUYs capped at 2 per sector, AVOIDs), plus any news lines. Then add:

`Odds are uncalibrated until the scoreboard has graded enough calls.`

## Final message format

**Daily (8am):**
```
Mary's Stock Exchange: <weekday, date> (paper mode, prices as of <as_of> close)

ACTION
- <pair>: <OPEN|CLOSE> - <rec_note>   (or "No action today.")

OPEN PAIRS
- <pair> long X / short Y: HOLD, z <z>, paper P&L <pnl>%   (or "None open.")

WAITING FOR YOUR ANSWER
- <pair> proposed <date>: did you take it? Tap I took it / Skip on the dashboard.   (or omit)

WATCHLIST (not trade-grade)
- top 3 watch-tier pairs by |z|, one line each

Dashboard: https://claude.ai/artifact/9ZZFWfoQ9j1P189NWwS54P
Signals, not advice. You decide every trade.
```

**Intraday (hourly):**
- If `run.json.changes` is empty, the whole final message is: `No changes.`
- Otherwise, list only the changes, one line each, with the dashboard link. Lead with the most urgent change (CLOSE first).

## Edge cases

- **US market holiday.** If quotes show no trades today (`has_traded` false, or every `venue_last_trade_time` is before today), an intraday run's whole final message is `Market closed.` and it writes nothing.
- **A tool fails twice.** Write nothing. The final message is `Run failed: <one line why>`.
