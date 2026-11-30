"""Fixed coverage lists. Holdings and watchlists come live from Robinhood each run;
these are the themes Mary asked to always cover."""

OIL = ["XOM", "CVX", "COP", "EOG", "OXY", "SLB", "PSX", "MPC", "VLO", "PBR", "PBR.A", "BP", "SHEL", "TTE", "EQNR"]

# Brazil (Mary's husband follows this market: compare his calls on the dashboard)
BRAZIL = ["PBR", "PBR.A", "VALE", "ITUB", "BBD", "ABEV", "SBS", "EMBJ", "GGB", "SUZ",
          "STNE", "PAGS", "NU", "XP", "MELI", "EWZ", "BRAZ"]

# Other emerging markets: leaders plus country/region funds for diversified exposure
EMERGING = ["TSM", "BABA", "PDD", "INFY", "HDB", "IBN", "SE", "TCOM",
            "EEM", "VWO", "INDA", "FXI", "EWW", "ARGT"]

WATCHLIST_NAMES = ["My First List", "Stocks to watch", "Brazil"]
BENCHMARK = "SPY"

# S&P 500 screen, split so each scanner page stays under 200 rows
SP500_SECTOR_GROUPS = [
    ["Technology", "Communication Services"],
    ["Financial Services", "Real Estate", "Utilities"],
    ["Healthcare", "Consumer Defensive", "Consumer Cyclical"],
    ["Industrials", "Energy", "Basic Materials"],
]
