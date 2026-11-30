# Mary's Stock Exchange

Personal trading research desk. Module 1: pairs scanner. Finds stock pairs that historically move together (cointegrated) and flags the ones whose gap is unusually wide right now.

## Setup

```bash
cd pairs-scanner
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python scan.py --demo                      # offline test on synthetic data
python scan.py                             # all sectors in pairs_scanner/config.py
python scan.py --sectors big_banks oil_majors
python scan.py --z-entry 1.5               # more sensitive flagging
python scan.py --no-cache                  # force a fresh download
```

Output goes to the terminal and to `output/pairs_*.csv` and `output/signals_*.csv`.

## How it works

1. **Data**: daily split- and dividend-adjusted closes from Yahoo Finance (`yfinance`), cached per day in `data/`.
2. **Discovery** (`discovery.py`): within each sector group it does the following.
   - Correlation pre-filter (≥ 0.70 on log prices).
   - Engle-Granger cointegration test in both directions (p ≤ 0.05).
   - **Stability:** the pair must also be cointegrated in the most recent half of the window.
   - Hedge ratio from OLS of log(A) on log(B).
   - **Half-life:** how many days the gap takes to shrink by half. It must be 2–60 days.
   - **Holdout:** discovery uses history *before* the last 20 days, so a fresh divergence can't fail its own test.
3. **Signals** (`signals.py`): it computes a rolling 60-day z-score of the spread.
   - |z| ≥ 2 is marked `DIVERGED`, with the suggested legs.
   - |z| ≤ 0.5 is marked `normal`.
   - Anything in between is marked `watch`.
   - The 20-day return of each leg shows which stock caused the gap.

All thresholds are in `pairs_scanner/config.py`.

## Caveats

- **Multiple testing:** scanning ~60 pairs at p < 0.05 will turn up a few false positives by chance. The stability and half-life filters help, but don't trust any single pair blindly.
- **Missing costs:** there's no handling yet for transaction costs, borrow fees, or execution. This is a scanner, not a trading system.
- **Survivorship bias:** the universe is today's large caps.

## Roadmap

- [ ] **News check:** for each DIVERGED pair, send recent headlines and filings to an LLM and ask whether there's a fundamental reason for the gap. Skip the pair if there is.
- [ ] **Backtest:** walk-forward (re-discover pairs every N months, trade out-of-sample) with costs.
- [ ] **Paper trading:** use the Alpaca paper API.
- [ ] **Scheduling:** run daily after market close and send an alert when new pairs are flagged.

## Daily desk run (`daily.py`)

`daily.py` combines the scan with the remembered positions from the Pairs Desk dashboard and outputs JSON with new ideas, updates and human-readable changes. The rules live in `pairs_scanner/advisor.py`:

- **Proposing:** a new idea is proposed only for **strict**-tier pairs with |z| ≥ 2. **Watch**-tier pairs are reported but never proposed.
- **Closing open pairs:** CLOSE on any of these:
  - **Take profit:** |z| ≤ 0.5, or z crossed zero.
  - **Stop:** |z| ≥ 3.5.
  - **Broken:** the pair no longer moves together in recent data.
  - **Time stop:** open longer than 3× the half-life.
- **Holding:** otherwise HOLD. There are no "add more" calls.
- **Expiring:** an idea nobody answers expires after 3 days.
- **Paper P&L:** equal dollars on each leg.
