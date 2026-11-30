"""Universe and default parameters.

Pairs are only searched *within* a sector group: comparing similar businesses
keeps the number of tests down and makes any relationship more likely to be real.
Edit these lists freely.
"""

UNIVERSE: dict[str, list[str]] = {
    "beverages_snacks": ["KO", "PEP", "KDP", "MNST", "MDLZ", "HSY", "GIS"],
    "household_products": ["PG", "CL", "KMB", "CHD", "CLX"],
    "big_banks": ["JPM", "BAC", "C", "WFC", "GS", "MS", "USB", "PNC"],
    "oil_majors": ["XOM", "CVX", "COP", "EOG", "OXY"],
    "payments": ["V", "MA", "AXP", "PYPL"],
    "home_improvement_retail": ["HD", "LOW", "WMT", "TGT", "COST"],
    "railroads": ["UNP", "CSX", "NSC"],
}

# --- Pair discovery ---
LOOKBACK_YEARS = 3          # history used to test each pair
MIN_CORRELATION = 0.70      # cheap pre-filter on log prices before cointegration
MAX_PVALUE = 0.05           # Engle-Granger cointegration p-value threshold
REQUIRE_STABLE = True       # also require cointegration in the most recent half
MIN_HALF_LIFE_DAYS = 2      # faster than this is probably noise
MAX_HALF_LIFE_DAYS = 60     # slower than this ties up capital too long
HOLDOUT_DAYS = 20           # pairs are discovered on history *before* the last N days,
                            # so a fresh divergence can't knock its own pair out of the test

# --- Divergence signals ---
ZSCORE_WINDOW = 60          # trading days for rolling mean/std of the spread
Z_ENTRY = 2.0               # |z| at or above this = flagged divergence
Z_EXIT = 0.5                # |z| at or below this = spread back to normal
