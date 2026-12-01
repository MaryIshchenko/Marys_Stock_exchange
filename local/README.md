# Local scripts (run on Mary's Mac)

These scripts run on your MacBook. They use no Claude usage, never log in to Robinhood, and never trade.

| Script | When | What it does |
|---|---|---|
| `outside_data.py` | weekdays, once between 6:45 and 7:30 am (New York) | Reads the NOAA 8–14 day weather outlook (and the ENSO update on the 2nd Thursday) and the openinsider insider cluster buys, saves them to `data/local/outside.json` and pushes to GitHub before the 7:41 report. The cloud can't reach those sites; the morning report uses this file. |
| `price_watch.py` | weekdays, every 5 min, 9:35 am–4:00 pm | Checks live prices of your holdings against the morning sell plan (`data/holdings_latest.json`). Shows a Mac notification when a stock is within 3% of its sell zone, reaches it, or falls below its rethink level (once per stock and kind per day). |
| `public_watch.py` | weekdays ~7:00 am and ~4:30 pm | Public information the cloud can't reach: official SEC insider filings (CEOs and directors buying or selling your stocks), big investors' quarterly holdings (Buffett, Ackman, Burry, Dalio, Druckenmiller), Yahoo headlines, analyst upgrades/downgrades and short interest for your stocks and ideas, Reddit buzz, Polymarket odds on Iran/Hormuz, and the EIA gas report on Thursdays. Saves `data/local/public_watch.json`, pushes it, and pops a Mac notification when an insider buys or sells a stock you own. |
| `run_local.py` | all day | Runs everything on schedule. |

## One-time setup (about 5 minutes, in Terminal)

```bash
cd ~                     # or wherever you keep projects
git clone https://github.com/MaryIshchenko/Marys_Stock_exchange.git
cd Marys_Stock_exchange
python3 --version        # needs 3.9 or newer; if missing, macOS offers to install the developer tools
export SEC_CONTACT="Mary <your email>"   # the SEC asks scripts to say who they are
./local/start.sh --once  # test run: fetches everything once and checks prices once
```

The test run prints what it fetched. The first time, macOS may ask to allow notifications from "Script Editor" or Terminal: allow them.

To let the Mac push the morning data to GitHub, `git push` must work from this folder. If it asks for a password, sign in with GitHub's browser prompt or a personal access token once.

## Every day

```bash
cd ~/Marys_Stock_exchange
export SEC_CONTACT="Mary <your email>"
./local/start.sh
```

Leave that Terminal window open, the Mac **plugged in**, and the lid open (or connected to a monitor). `start.sh` keeps the Mac awake while it runs. Stop with Ctrl+C.

Optional phone ping: `NTFY_TOPIC=<your topic> ./local/start.sh` also sends a short phone alert through the ntfy app. It never includes stock names or prices, because ntfy topics are public.

## If something fails

- A site that doesn't answer is skipped for that day; the morning report falls back to its own lookups.
- If `git push` fails, the file is pushed on the next run; nothing breaks.

## Kalshi logger (read-only)
`kalshi_log.py` saves Kalshi's 15-minute Bitcoin market prices every minute (24/7, while the Mac is awake and
`start.sh` is running) into `data/local/kalshi/`, and pushes once a day around 7:00. It never trades and needs no
Kalshi account. After 2-3 weeks, `python3 -m stock_calls.kalshi_check --out kalshi_check.json` shows whether any
price level wins more often than it costs (after fees). Test it now with `python3 local/kalshi_log.py --once`.
