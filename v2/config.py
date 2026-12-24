"""Every setting for the flight tracker, in one place."""
import os

# ---- Alerts (the message makes a sound when one of these happens) ----
TARGET = 1000                # a plan's total is at or under this
TOKYO_RT_TARGET = 700        # the US<->Tokyo round-trip ticket is at or under this

# ---- Dates: the planned date of each flight. Each one is searched +/- FLEX_DAYS ----
FLEX_DAYS = 2
PLANNED = {
    # Plan A, Japan first
    "A1": "2027-04-03",      # US -> Tokyo (lands next day)
    "A2": "2027-04-14",      # Tokyo -> Seoul
    "A3": "2027-04-20",      # Seoul -> US        (home from Seoul)
    "A4": "2027-04-19",      # Seoul -> Tokyo     (home from Tokyo)
    "A5": "2027-04-20",      # Tokyo -> US        (home from Tokyo)
    # Plan B, Seoul first
    "B1": "2027-04-01",      # US -> Seoul (lands next day)
    "B2": "2027-04-08",      # Seoul -> Tokyo
    "B3": "2027-04-12",      # Tokyo -> US
}
# Comp rules (Tokyo, Apr 9-11): be in Tokyo by Apr 8, leave no earlier than Apr 12
EARLIEST = {"A2": "2027-04-12", "A5": "2027-04-12", "B3": "2027-04-12"}
LATEST = {"A1": "2027-04-07", "B2": "2027-04-08"}

# ---- US end of the long flights: Denver, or a city reached on a Frontier GoWild flight ----
HOME = "DEN"
GATEWAYS = ["LAX", "SFO", "SEA", "LAS"]
GOWILD_EACH_WAY = 120        # dollars per GoWild flight

# ---- Free searches (fast-flights, reads Google Flights) ----
MAX_FREE_SEARCHES = 160      # per run; if everything doesn't fit, gateways take turns
FF_PAUSE = float(os.environ.get("FF_PAUSE") or 3)   # seconds between searches
PRICE_MAX_AGE_HOURS = 48     # a saved price is used for up to this long
RT_DATES_US = 3              # US<->Tokyo round trips: date pairs tried per US city
RT_DATES_ASIA = 4            # Tokyo<->Seoul round trips: date pairs tried
AIRPORT_SKIP_AFTER = 5       # an airport with this many failures (and more failures than
                             # successes) is skipped for the rest of the run
FAIL_PAUSE_AFTER = 5         # this many failures in a row: wait FAIL_WAIT seconds
FAIL_WAIT = 60
FAIL_STOP_AFTER = 25         # this many failures in a row: stop searching
BLOCK_WINDOW = 15            # "Google may be blocking" looks at this many latest searches

# ---- SerpApi (one ticket with two flights, e.g. into Tokyo and home from Seoul) ----
SERPAPI_MONTHLY_BUDGET = int(os.environ.get("SERPAPI_MONTHLY_BUDGET") or 200)
SERPAPI_PER_RUN = 2
SERPAPI_CACHE_DAYS = 7       # a SerpApi price is used for up to this long
SERPAPI_FAIL_DAYS = 2        # a SerpApi search that gave no price isn't retried for this long
SERPAPI_CANDIDATES = 6       # only the cheapest-looking N date/city choices per plan are priced

# ---- When Windows Task Scheduler runs the check (only for "Next check" in the message) ----
CHECK_TIMES = ["00:30", "06:30", "12:30", "18:30"]
