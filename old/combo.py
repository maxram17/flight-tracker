# combo.py - Max's Japan/Korea flight + hotel tracker (flexible dates + GoWild gateways)
# Two trip options: "Tokyo first" (Tokyo -> Seoul) and "Seoul first" (Seoul -> Tokyo, a week earlier).
# Prices every way to build each trip from separate tickets, on every date in the windows below,
# from Denver or from a gateway city reached on Frontier GoWild, adds hotels, ranks them all,
# logs to CSV, and sends Telegram messages (all-in price per option at the top).
#
# Runs on Max's PC every 6 hours (pc_run.py via Task Scheduler); GitHub Actions (tracker.yml)
# is the cloud watchdog + backup price check.
# Secrets: on GitHub they come from repository Secrets TELEGRAM_TOKEN, TELEGRAM_CHAT_ID,
# SERPAPI_KEY. On a PC: telegram.txt (token line 1, chat ID line 2) and serpapi.txt (key).
# Files it writes: prices.csv (top 50 combos each check), combos.csv (best per check),
#                  tracker_state.json (memory between checks)

# ======================= SETTINGS (edit these) =======================
TARGET = 1000                   # alert when the whole trip is at or under this
TOKYO_RT_TARGET = 700           # separate alert: a round-trip ticket US<->Tokyo at or under this (ticket only)
FLEX_DAYS = 2                   # search this many days before AND after each planned date
CHECK_EVERY_HOURS = 8           # only used when running on a PC (GitHub uses tracker.yml)
SERPAPI_MONTHLY_SEARCHES = 250  # your SerpApi plan: 250 free, 1000 Starter ($25), 5000 Developer ($75)
CLOUD_SEARCHES_PER_DAY = 6      # the cloud backup price check uses this many (one-way calendars, 3 per option)
MULTI_TOP_DATES = 3             # multi-city tickets: price the cheapest-looking N date sets of each
OPENJAW_TOP_DATES = 10          # into one city / home from the other on one ticket: cheapest-looking N date pairs
PC_STALE_HOURS = 7              # cloud watchdog (every 6 h) alerts if the PC hasn't finished a run in this long
PC_RUN_TIMES = ["00:30", "06:30", "12:30", "18:30"]  # when Task Scheduler runs the PC check (for "next check" in messages)
CLOUD_PRICE_EVERY_DAYS = 2      # the cloud's SerpApi price check runs every N days (the PC watchdog runs every 6 h)

# Hotels (SerpApi Google Hotels, from the PC): nights follow the flight dates
HOTEL_SOURCE = "xotelo"         # "xotelo" (free, TripAdvisor data, no limit) or "serpapi" (Google Hotels, uses searches)
HOTEL_EVERY_DAYS = 7            # re-check hotel prices this often
HOTEL_MAX_PER_NIGHT = 150       # ignore places above this (USD per night)
HOTEL_MIN_RATING = 4.0          # ignore places rated below this (out of 5: TripAdvisor for xotelo, Google for serpapi)
HOTEL_MIN_REVIEWS = 50          # ...or with fewer reviews than this (a 5.0 from 3 people means nothing)
HOTEL_AREAS = {"Tokyo": ["Shinjuku, Tokyo", "Ikebukuro, Tokyo", "Ueno, Tokyo", "Akihabara, Tokyo"],
               "Seoul": ["Myeongdong, Seoul", "Hongdae, Seoul"]}  # all on main train lines
HOTEL_STARS = "3,4,5"           # (serpapi) hotel classes to include (no hostels/capsules)
# (xotelo) TripAdvisor city IDs, station points for the areas above (within HOTEL_RADIUS_KM), allowed place types
XOTELO_CITY = {"Tokyo": "g298184", "Seoul": "g294197"}
HOTEL_POINTS = {"Shinjuku": (35.6906, 139.7005), "Ikebukuro": (35.7295, 139.7109), "Ueno": (35.7138, 139.7770),
                "Akihabara": (35.6984, 139.7731), "Myeongdong": (37.5636, 126.9827), "Hongdae": (37.5563, 126.9220)}
HOTEL_RADIUS_KM = 1.5           # about a 20-minute walk from the station
HOTEL_TYPES = {"Hotel": "hotel", "Boutique Hotel": "hotel", "Small Hotel": "hotel", "Specialty Hotel": "hotel",
               "Limited Service Property": "hotel", "Condominium": "apartment"}
HOTEL_SKIP_WORDS = ("hostel", "capsule", "dorm", "guesthouse", "guest house", "bunk", "goshiwon",
                    "shared bath", "shared toilet", "shared shower")
HOTEL_SITES = ("booking.com", "agoda", "expedia", "hotels.com", "trip.com", "airbnb", "vrbo")  # preferred

GATEWAYS = ["LAX", "SFO", "SEA", "LAS"]  # cities to reach on GoWild ([] to turn this off)
GOWILD_EACH_WAY = 120           # GoWild cost per flight incl. checked bag (~$240 round trip)
FLY_DAY_BEFORE = True           # fly to the gateway the day before the international flight
HOTEL_NIGHT = 0                 # staying with friends in every gateway city

PLANNED = {                     # planned date of each flight (the windows are +/- FLEX_DAYS)
    # Option 1, TOKYO FIRST (climbing World Cup Tokyo Apr 9-11):
    "A": "2027-04-05",          # Denver/gateway -> Tokyo (lands next day)
    "B": "2027-04-14",          # Tokyo -> Seoul
    "C": "2027-04-21",          # Seoul -> Denver/gateway   (home from Seoul)
    "D": "2027-04-20",          # Seoul -> Tokyo            (home from Tokyo)
    "E": "2027-04-21",          # Tokyo -> Denver/gateway   (home from Tokyo)
    # Option 2, SEOUL FIRST (a week earlier: a week in Seoul, then a week in Tokyo for the comp):
    "F": "2027-03-28",          # Denver/gateway -> Seoul (lands next day)
    "G": "2027-04-05",          # Seoul -> Tokyo
    "H": "2027-04-12",          # Tokyo -> Denver/gateway   (home from Tokyo)
    "I": "2027-04-12",          # Tokyo -> Seoul            (home from Seoul)
    "J": "2027-04-14",          # Seoul -> Denver/gateway   (home from Seoul)
}
FLEX_OVERRIDE = {}              # e.g. {"A": 0} to lock the first flight's date
LEG_EARLIEST = {"B": "2027-04-12", "H": "2027-04-12", "I": "2027-04-12"}  # leave Tokyo after the finals (Apr 11)
LEG_LATEST = {"A": "2027-04-07", "G": "2027-04-08"}                         # be in Tokyo by Apr 8
# =====================================================================

import csv, json, math, os, subprocess, sys, time, traceback
import urllib.parse, urllib.request
from datetime import date, datetime, timedelta
from itertools import combinations, product

os.chdir(os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

try:
    from fast_flights import FlightQuery, Passengers, create_query, get_flights
except ImportError:
    print("Installing fast-flights (one time)...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "fast-flights"])
    from fast_flights import FlightQuery, Passengers, create_query, get_flights

STATE_FILE = "tracker_state.json"
CLOUD_STATE_FILE = "cloud_state.json"
PC_SERP_BUDGET = max(0, SERPAPI_MONTHLY_SEARCHES - -(-31 // CLOUD_PRICE_EVERY_DAYS) * CLOUD_SEARCHES_PER_DAY)
# (what the PC may spend per month on hotels + multi-city: the plan minus the cloud check)
PAUSE = float(os.environ.get("FF_PAUSE") or 8)  # seconds between free searches, so Google doesn't block us
SERPAPI_CALENDAR_BACKUP = False # SerpApi date calendars as backup when Google blocks (off: returned nothing, wasted searches)
MULTI_MAX_AGE_DAYS = 10         # ignore saved multi-city prices older than this
HOME = "DEN"
US_ENDS = [HOME] + [g for g in GATEWAYS if g != HOME]

# "US" = Denver or a gateway. fast-flights: TYO/SEL for US legs, HND/ICN for Tokyo-Seoul (verified)
# SerpApi: "serp" = airport list (flights search), "serp_city" = Google city ID (calendar search,
# which doesn't accept airport lists; Tokyo city ID verified Dec 20)
PLACES = {"Tokyo": {"ff": "TYO", "ff_short": "HND", "serp": "HND,NRT", "serp_city": "/m/07dfk"},
          "Seoul": {"ff": "SEL", "ff_short": "ICN", "serp": "ICN,GMP", "serp_city": "/m/0hsqf"}}
ROUTE = {"A": ("US", "Tokyo"), "B": ("Tokyo", "Seoul"), "C": ("Seoul", "US"),
         "D": ("Seoul", "Tokyo"), "E": ("Tokyo", "US"),
         "F": ("US", "Seoul"), "G": ("Seoul", "Tokyo"), "H": ("Tokyo", "US"),
         "I": ("Tokyo", "Seoul"), "J": ("Seoul", "US")}
TRIPS = {"Tokyo first, home from Seoul": ["A", "B", "C"],
         "Tokyo first, home from Tokyo": ["A", "B", "D", "E"],
         "Seoul first, home from Tokyo": ["F", "G", "H"],
         "Seoul first, home from Seoul": ["F", "G", "I", "J"]}
OPTIONS = ["Tokyo first", "Seoul first"]    # message order; each option's first trip is its main shape


def option_of(trip):
    return trip.split(",")[0]


MAIN_TRIP = {o: next(t for t in TRIPS if option_of(t) == o) for o in OPTIONS}
# legs that can share a round-trip ticket (same trip, reversed route)
RT_PAIRS = sorted({(a, b) for legs in TRIPS.values() for i, a in enumerate(legs) for b in legs[i + 1:]
                   if ROUTE[b] == ROUTE[a][::-1]})
# a ticket is a tuple of flights; a flight is (leg, date, us) where us = US airport or None


# ---------------- helpers ----------------
def leg_dates(leg):
    d0 = date.fromisoformat(PLANNED[leg])
    f = FLEX_OVERRIDE.get(leg, FLEX_DAYS)
    ds = [(d0 + timedelta(days=i)).isoformat() for i in range(-f, f + 1)]
    return [d for d in ds if LEG_EARLIEST.get(leg, d) <= d <= LEG_LATEST.get(leg, d)]


def nice(d):
    return datetime.strptime(d, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")


def city(place, us):
    return ("Denver" if us == HOME else us) if place == "US" else place


def code(place, other, us, src):
    if place == "US":
        return us
    if src in ("serp", "serp_city"):
        return PLACES[place][src]
    return PLACES[place]["ff"] if other == "US" else PLACES[place]["ff_short"]


def kind_of(t):
    if len(t) == 1:
        return "one-way"
    if len(t) == 2 and ROUTE[t[0][0]] == ROUTE[t[1][0]][::-1] and t[0][2] == t[1][2]:
        return "round-trip"
    return "multi-city"


def ticket_name(t):
    k = kind_of(t)
    (l0, d0, u0) = t[0]
    a, b = (city(p, u0) for p in ROUTE[l0])
    if k == "one-way":
        return f"One-way {a}->{b} {nice(d0)}"
    if k == "round-trip":
        return f"Round trip {a}<->{b} {nice(d0)}-{nice(t[1][1])}"
    # several flights on ONE ticket (what airlines call open-jaw / multi-city): say it plainly
    legs = [f"{'->'.join(city(p, u) for p in ROUTE[l])} {nice(d)}" for l, d, u in t]
    return f"One ticket, {len(t)} flights: " + ", then ".join(legs)


def tkey(t):
    return "+".join(f"{l}@{d}@{u or '-'}" for l, d, u in t)


def partitions(items):
    if not items:
        yield []
        return
    first, rest = items[0], items[1:]
    for k in range(len(rest) + 1):
        for others in combinations(rest, k):
            group = [first] + list(others)
            for p in partitions([x for x in rest if x not in others]):
                yield [group] + p


PARTS = {trip: list(partitions(legs)) for trip, legs in TRIPS.items()}


def increasing(ds):
    return all(ds[i] < ds[i + 1] for i in range(len(ds) - 1))


def to_price(p):
    if p is None:
        return None
    if isinstance(p, (int, float)):
        return float(p)
    s = "".join(ch for ch in str(p) if ch.isdigit() or ch == ".")
    return float(s) if s else None


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            return json.load(open(STATE_FILE, encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state):
    # write to a temp file, then swap it in, so a run that's stopped mid-save can't leave a broken file
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)


# ---------------- fast-flights (free) ----------------
def ff_search(t):
    qs = []
    for l, d, u in t:
        a, b = ROUTE[l]
        qs.append(FlightQuery(date=d, from_airport=code(a, b, u, "ff"), to_airport=code(b, a, u, "ff")))
    for attempt in (1, 2):
        try:
            q = create_query(flights=qs, seat="economy", trip=kind_of(t),
                             passengers=Passengers(adults=1), language="en")
            ps = [to_price(f.price) for f in get_flights(q)]
            ps = [p for p in ps if p and p > 0]
            if ps:
                return min(ps)
        except Exception as e:
            if attempt == 2:
                print(f"   failed: {ticket_name(t)} ({type(e).__name__}: {str(e)[:80]})")
        time.sleep(PAUSE)
    return None


# ---------------- SerpApi (paid) ----------------
def serp_key():
    if os.environ.get("SKIP_SERPAPI", "").strip().lower() == "true":
        return None
    if os.environ.get("SERPAPI_KEY", "").strip():
        return os.environ["SERPAPI_KEY"].strip()
    if os.path.exists("serpapi.txt"):
        k = open("serpapi.txt", encoding="utf-8-sig").read().split()
        return k[0] if k else None
    return None


def serp_get(params, key, state, budget=None):
    month = datetime.now().strftime("%Y-%m")
    usage = state.setdefault("serp_usage", {})
    if usage.get(month, 0) >= (PC_SERP_BUDGET if budget is None else budget):
        print("   SerpApi monthly limit reached, skipping")
        return None
    params = dict(params, currency="USD", hl="en", gl="us", api_key=key)
    usage[month] = usage.get(month, 0) + 1
    if budget is None:                  # PC run: save the count now (cloud saves its own file at the end)
        save_state(state)
    try:
        url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
        data = json.loads(urllib.request.urlopen(url, timeout=120).read().decode("utf-8"))
    except Exception as e:
        print(f"   SerpApi failed ({type(e).__name__})")
        return None
    if data.get("error"):
        print(f"   SerpApi said: {data['error']}")
        return None
    return data


def serp_ends(l, u, src="serp"):
    a, b = ROUTE[l]
    return code(a, b, u, src), code(b, a, u, src)


def serp_ticket(t, key, state):
    k = kind_of(t)
    (l0, d0, u0) = t[0]
    dep, arr = serp_ends(l0, u0)
    p = {"engine": "google_flights", "adults": 1, "travel_class": 1}
    if k == "one-way":
        p.update(type=2, departure_id=dep, arrival_id=arr, outbound_date=d0)
    elif k == "round-trip":
        p.update(type=1, departure_id=dep, arrival_id=arr, outbound_date=d0, return_date=t[1][1])
    else:
        p.update(type=3, multi_city_json=json.dumps(
            [dict(zip(("departure_id", "arrival_id"), serp_ends(l, u)), date=d) for l, d, u in t]))
    data = serp_get(p, key, state)
    if not data:
        return None
    ps = [to_price(f.get("price")) for f in (data.get("best_flights") or []) + (data.get("other_flights") or [])]
    ps = [x for x in ps if x and x > 0]
    return min(ps) if ps else None


def serp_calendar_oneway(leg, u, key, state, budget=None):
    # one search = prices for every date in the window
    dep, arr = serp_ends(leg, u, "serp_city")
    ds = leg_dates(leg)
    data = serp_get({"engine": "google_flights_calendar", "type": 2, "departure_id": dep,
                     "arrival_id": arr, "date_range_start": ds[0], "date_range_end": ds[-1]},
                    key, state, budget)
    return {r["outbound_date"]: to_price(r["price"]) for r in (data or {}).get("prices") or []
            if r.get("outbound_date") in ds and to_price(r.get("price"))}


def serp_calendar_rt(l1, l2, d1, u, key, state):
    dep, arr = serp_ends(l1, u, "serp_city")
    rets = leg_dates(l2)
    data = serp_get({"engine": "google_flights_calendar", "type": 1, "fixed_outbound_date": "true",
                     "departure_id": dep, "arrival_id": arr,
                     "date_range_start": d1, "date_range_end": rets[-1]}, key, state)
    return {r["return_date"]: to_price(r["price"]) for r in (data or {}).get("prices") or []
            if r.get("outbound_date") == d1 and r.get("return_date") in rets and to_price(r.get("price"))}


def pace_ok(state, cost, last_name):
    # spread SerpApi searches over the rest of the month so the plan never runs out
    now = datetime.now()
    used = state.get("serp_usage", {}).get(now.strftime("%Y-%m"), 0)
    remaining = PC_SERP_BUDGET * 0.95 - used
    if remaining < cost:
        return False, None
    nxt = (now.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0)
    hours_left = max(1, (nxt - now).total_seconds() / 3600)
    gap = max(3, hours_left / (remaining / cost))
    waited = (time.time() - state.get(last_name, 0)) / 3600
    return waited >= gap - 0.2, gap - waited


# ---------------- Hotels (SerpApi Google Hotels) ----------------
def hotel_search(place, area, check_in, check_out, rentals, key, state):
    p = {"engine": "google_hotels", "q": area, "check_in_date": check_in,
         "check_out_date": check_out, "adults": 1, "sort_by": 3, "max_price": HOTEL_MAX_PER_NIGHT}
    if rentals:
        p["vacation_rentals"] = "true"
    else:
        p["rating"] = 8                 # 4.0+
        p["hotel_class"] = HOTEL_STARS  # real hotels, not hostels/capsules
    data = serp_get(p, key, state)
    found = []
    for pr in (data or {}).get("properties") or []:
        rate = to_price((pr.get("rate_per_night") or {}).get("extracted_lowest"))
        rating = pr.get("overall_rating") or 0
        name = pr.get("name") or "?"
        if any(w in name.lower() for w in HOTEL_SKIP_WORDS):
            continue
        reviews = pr.get("reviews") or 0
        if rate and rate <= HOTEL_MAX_PER_NIGHT and rating >= HOTEL_MIN_RATING and reviews >= HOTEL_MIN_REVIEWS:
            found.append({"rate": rate, "name": name, "rating": round(rating, 1), "reviews": reviews,
                          "kind": "apartment" if rentals else "hotel", "area": area.split(",")[0],
                          "token": pr.get("property_token"), "source": "Google (any site)",
                          "link": booking_link(name, place, check_in, check_out)})
    found.sort(key=lambda o: o["rate"])
    n = len((data or {}).get("properties") or [])
    print(f"   {area} {'apartments' if rentals else 'hotels'}: {n} results, {len(found)} fit, cheapest: "
          + (f"${found[0]['rate']:,.0f}/night {found[0]['name']} ({found[0]['rating']})" if found else "none"))
    return found, data is not None


def final_url(link):
    # Google's price links redirect to the booking site's page (exact hotel, dates, room): keep that page
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(NoRedirect).open(
            urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0"}), timeout=30)
    except urllib.error.HTTPError as e:
        if e.headers.get("Location", "").startswith("http"):
            return e.headers["Location"]
    except Exception:
        pass
    return link


def hotel_details(o, place, check_in, check_out, key, state):
    # 1 search: each booking site's own price for these dates; use the cheapest site and its link
    if not o.get("token"):
        return o
    data = serp_get({"engine": "google_hotels", "q": f"{o['name']}, {place}", "property_token": o["token"],
                     "check_in_date": check_in, "check_out_date": check_out, "adults": 1}, key, state)
    sites = []
    for s in (data or {}).get("prices") or []:
        r = to_price((s.get("rate_per_night") or {}).get("extracted_lowest"))
        if r and s.get("link"):
            sites.append((r, s))
    if not sites:
        return o
    good = [x for x in sites if x[1].get("official") or any(w in (x[1].get("source") or "").lower() for w in HOTEL_SITES)]
    r, s = min(good or sites, key=lambda x: x[0])     # cheapest on a major site (or the hotel's own)
    total = to_price((s.get("total_rate") or {}).get("extracted_lowest"))
    return dict(o, rate=r, total=total, source=s.get("source", "?"), link=final_url(s["link"]))


def update_hotels(state, key):
    stale = time.time() - state.get("hotel_last_time", 0) >= HOTEL_EVERY_DAYS * 86400 - 3600
    if HOTEL_SOURCE == "xotelo":
        missing = set(OPTIONS) - set(state.get("hotel_opts", {}))   # e.g. a trip option was just added
        if stale or (missing and time.time() - state.get("hotel_force_time", 0) > 12 * 3600):
            state["hotel_force_time"] = time.time()
            update_hotels_xotelo(state)
        return
    hotels = state.setdefault("hotel_opts", {}).setdefault(OPTIONS[0], {})   # (SerpApi: Tokyo first only)
    if not stale or not key:
        return
    n = sum(2 * len(a) for a in HOTEL_AREAS.values()) + 3 * len(HOTEL_AREAS)
    used = state.get("serp_usage", {}).get(datetime.now().strftime("%Y-%m"), 0)
    if used + n > PC_SERP_BUDGET:
        print(f"Hotels: not enough SerpApi searches left this month ({used} of {PC_SERP_BUDGET} used), "
              f"checking again next run")
        return
    print(f"Checking hotel prices (SerpApi, about {n} searches)...")
    arrive = (date.fromisoformat(PLANNED["A"]) + timedelta(days=1)).isoformat()
    stays = {"Tokyo": (arrive, PLANNED["B"]), "Seoul": (PLANNED["B"], PLANNED["C"])}
    tried = False
    for place, (cin, cout) in stays.items():
        opts, seen = [], set()
        for area in HOTEL_AREAS[place]:
            for rentals in (False, True):
                found, ok = hotel_search(place, area, cin, cout, rentals, key, state)
                tried = tried or ok
                opts += found
        top = []
        for o in sorted(opts, key=lambda o: o["rate"]):
            if o["name"].lower() not in seen:
                seen.add(o["name"].lower())
                top.append(o)
        # real per-site prices for the cheapest few (a site's price can differ from Google's "lowest")
        top = sorted([hotel_details(o, place, cin, cout, key, state) for o in top[:3]], key=lambda o: o["rate"])
        for o in top:
            print(f"   {place}: ${o['rate']:,.0f}/night on {o['source']}  {o['name']} ({o['area']})")
        if top:
            hotels[place] = dict(top[0], top=top, dates=[cin, cout], time=time.time())
    if tried:
        state["hotel_last_time"] = time.time()
        state["hotels_fresh"] = True    # send the weekly trip update after this check


# ---------------- Hotels (Xotelo: free TripAdvisor data, per-site prices) ----------------
def xotelo(path, **params):
    url = "https://data.xotelo.com/api/" + path + "?" + urllib.parse.urlencode(params)
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (flight-tracker)"})
            data = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))
            if data.get("error"):
                print(f"   Xotelo said: {data['error']}")
                return None
            return data.get("result")
        except Exception as e:
            if attempt == 2:
                print(f"   Xotelo failed ({type(e).__name__})")
            time.sleep(3)
    return None


def km_between(a, b):
    (la1, lo1), (la2, lo2) = a, b
    x = math.sin(math.radians(la2 - la1) / 2) ** 2 + math.cos(math.radians(la1)) * math.cos(math.radians(la2)) \
        * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(x))


def xotelo_candidates(place, pages):
    # well-reviewed hotels/apartments near the stations in HOTEL_AREAS, best-value order
    areas = {a.split(",")[0]: HOTEL_POINTS[a.split(",")[0]] for a in HOTEL_AREAS[place]}
    cands, seen = [], set()
    for page in range(pages):                   # 100 per page
        res = xotelo("list", location_key=XOTELO_CITY[place], limit=100, offset=100 * page, sort="best_value")
        time.sleep(1)
        if not res:
            break
        for h in res.get("list") or []:
            rs, geo, name = h.get("review_summary") or {}, h.get("geo") or {}, h.get("name") or "?"
            if h.get("key") in seen or h.get("accommodation_type") not in HOTEL_TYPES:
                continue
            if (rs.get("rating") or 0) < HOTEL_MIN_RATING or (rs.get("count") or 0) < HOTEL_MIN_REVIEWS:
                continue
            if any(w in name.lower() for w in HOTEL_SKIP_WORDS) or not geo.get("latitude"):
                continue
            where = (geo["latitude"], geo["longitude"])
            area, dist = min(((a, km_between(where, p)) for a, p in areas.items()), key=lambda x: x[1])
            if dist <= HOTEL_RADIUS_KM:
                seen.add(h["key"])
                cands.append({"key": h["key"], "name": name, "rating": rs["rating"], "reviews": rs["count"],
                              "kind": HOTEL_TYPES[h["accommodation_type"]], "area": area,
                              "tripadvisor": h.get("url")})
    print(f"   {place}: {len(cands)} well-reviewed places near {', '.join(areas)}")
    return cands


def update_hotels_xotelo(state, pages=8, max_rates=90):
    # each trip option has its own dates, so each gets its own hotel prices
    print("Checking hotel prices (Xotelo, free)...")
    opts, worked, cands_by_city = state.setdefault("hotel_opts", {}), False, {}
    for opt in OPTIONS:
        legs = TRIPS[MAIN_TRIP[opt]]
        stays = {p: spans[0] for p, spans in stay_dates(legs, [PLANNED[l] for l in legs]).items()}
        for place, (cin, cout) in stays.items():
            if place not in cands_by_city:
                cands_by_city[place] = xotelo_candidates(place, pages)
            nights = (date.fromisoformat(cout) - date.fromisoformat(cin)).days
            priced = []
            for c in cands_by_city[place][:max_rates]:
                res = xotelo("rates", hotel_key=c["key"], chk_in=cin, chk_out=cout, adults=1, currency="USD")
                time.sleep(1)
                rates = [(r.get("rate"), r.get("name") or r.get("code")) for r in (res or {}).get("rates") or []
                         if r.get("rate")]
                if res is not None:
                    worked = True
                if not rates:
                    continue                     # no site has a room on these dates
                booking = [x for x in rates if "booking" in (x[1] or "").lower()]
                good = [x for x in rates if any(w in (x[1] or "").lower() for w in HOTEL_SITES)]
                rate, site = booking[0] if booking else min(good or rates)
                if rate > HOTEL_MAX_PER_NIGHT:
                    continue
                link = booking_link(c["name"], place, cin, cout) if "booking" in site.lower() else c["tripadvisor"]
                cheapest = min(rates)
                priced.append(dict(c, rate=float(rate), source=site, link=link, total=float(rate) * nights,
                                   note=(f"cheapest: ${cheapest[0]:,.0f} on {cheapest[1]}"
                                         if cheapest[0] < rate else "")))
            priced.sort(key=lambda o: o["rate"])
            for o in priced[:3]:
                print(f"   {opt}, {place} {cin}..{cout}: ${o['rate']:,.0f}/night on {o['source']}  {o['name']} "
                      f"({o['area']}, {o['rating']}/5 from {o['reviews']})")
            if priced:
                opts.setdefault(opt, {})[place] = dict(priced[0], top=priced[:3], dates=[cin, cout],
                                                       time=time.time())
    if worked:
        state["hotel_last_time"] = time.time()
        state["hotels_fresh"] = True
        state.pop("hotels", None)               # old single-option format


def booking_link(name, place, cin, cout):
    # fallback: Booking.com search in English, dates and 1 adult filled in
    return ("https://www.booking.com/searchresults.html?" + urllib.parse.urlencode(
        {"ss": f"{name}, {place}", "checkin": cin, "checkout": cout, "group_adults": 1,
         "selected_currency": "USD", "lang": "en-us"}))


def stay_dates(legs, ds):
    # check-in/check-out per city from the flight dates (flights from the US land the next day)
    out = {}
    for i, l in enumerate(legs[:-1]):
        cin = date.fromisoformat(ds[i]) + timedelta(days=1 if ROUTE[l][0] == "US" else 0)
        out.setdefault(ROUTE[l][1], []).append((cin.isoformat(), ds[i + 1]))
    return out


def hotels_for(state, opt):
    h = state.get("hotel_opts", {}).get(opt)
    if not h and opt == OPTIONS[0]:
        h = state.get("hotels")                 # old format, until the next hotel check
    return h or {}


def hotel_section(h):
    lines = []
    for place, x in h.items():
        cin, cout = x.get("dates") or ("?", "?")
        nights = (date.fromisoformat(cout) - date.fromisoformat(cin)).days if cin != "?" else "?"
        lines.append(f"{place} top 3 (priced for {nice(cin)}-{nice(cout)}, {nights} nights):")
        for i, o in enumerate(x.get("top") or [x], 1):
            src = o.get("source", "?").replace(" (before tax)", "")
            note = f"; {o['note']}" if o.get("note") else ""
            kind = "apartment, " if o.get("kind") == "apartment" else ""
            lines.append(f"{i}. ${o['rate']:,.0f}/night, {o['name']} ({kind}{o.get('area', place)}, "
                         f"{o['rating']}/5 from {o.get('reviews', '?')} reviews) on {src}{note}\n"
                         f"   {o['link']}")
    return "\n".join(lines)


def ticket_link(t):
    qs = []
    for l, d, u in t:
        a, b = ROUTE[l]
        qs.append(FlightQuery(date=d, from_airport=code(a, b, u, "ff"), to_airport=code(b, a, u, "ff")))
    try:
        return create_query(flights=qs, seat="economy", trip=kind_of(t), passengers=Passengers(adults=1),
                            language="en").url().replace("&curr=", "&curr=USD")
    except Exception:
        return None


def stays_cost(trip, legs, ds, state):
    # nights per city follow the flight dates, at the option's cheapest saved nightly rate
    h = hotels_for(state, option_of(trip))
    nights = {}
    for place, spans in stay_dates(legs, ds).items():
        nights[place] = sum((date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in spans)
    if not nights or any(p not in h for p in nights):
        return None
    cost = sum(n * h[p]["rate"] for p, n in nights.items())
    return cost, ("Hotels: " + " + ".join(f"{p} {n} nights x ${h[p]['rate']:,.0f}" for p, n in nights.items())
                  + f" = ${cost:,.0f}")


# ---------------- Telegram ----------------
def send(msg, quiet=False):
    # quiet=True: shows up in the chat without a sound (used for the routine 'check done' message)
    try:
        token = os.environ.get("TELEGRAM_TOKEN", "").strip()
        chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not (token and chat):
            token, chat = open("telegram.txt", encoding="utf-8-sig").read().split()[:2]
        parts, cur = [], ""
        for line in msg.split("\n"):        # Telegram max is 4096 chars: split at line breaks
            if len(cur) + len(line) + 1 > 3900 and cur:
                parts.append(cur)
                cur = ""
            cur += line[:3900] + "\n"
        parts.append(cur)
        for part in parts:
            data = json.dumps({"chat_id": chat, "text": part, "disable_web_page_preview": True,
                               "disable_notification": quiet}).encode("utf-8")
            req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                         data=data, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=30)
        print("   Telegram sent.")
    except Exception as e:
        print(f"   Telegram FAILED ({type(e).__name__}). Check the Telegram secrets / telegram.txt")


# ---------------- what to search ----------------
def us_of(l, uo, ub):
    return uo if ROUTE[l][0] == "US" else ub if ROUTE[l][1] == "US" else None


def date_sets():
    for trip, legs in TRIPS.items():
        for ds in product(*[leg_dates(l) for l in legs]):
            if increasing(ds):
                yield trip, legs, ds


def simple_tickets(us_list):
    out = set()
    for l in ROUTE:
        for u in (us_list if "US" in ROUTE[l] else [None]):
            for d in leg_dates(l):
                out.add(((l, d, u),))
    for a, b in RT_PAIRS:
        for u in (us_list if "US" in ROUTE[a] else [None]):
            for d1, d2 in product(leg_dates(a), leg_dates(b)):
                if d1 < d2:
                    out.add(((a, d1, u), (b, d2, u)))
    return sorted(out, key=lambda t: (len(t), t[0][2] or "", t))


def multi_tickets():
    # open-jaw / multi-city tickets (SerpApi), from Denver only to keep the budget sane
    out = set()
    for trip, legs, ds in date_sets():
        for p in PARTS[trip]:
            for g in p:
                t = tuple((l, ds[legs.index(l)], us_of(l, HOME, HOME)) for l in g)
                if kind_of(t) == "multi-city":
                    out.add(t)
    return out


def pick_multi(multi, prices):
    groups = {}
    for t in multi:
        groups.setdefault(tuple(l for l, _, _ in t), []).append(t)
    chosen = []
    for legs, ts in sorted(groups.items()):
        top = MULTI_TOP_DATES
        if len(legs) == 2 and ROUTE[legs[0]][0] == "US" and ROUTE[legs[1]][1] == "US":  # in one city, home from the other
            if not OPENJAW_TOP_DATES:
                chosen += sorted(ts)
                continue
            top = OPENJAW_TOP_DATES
        scored = []
        for t in ts:
            ows = [prices.get(((l, d, u),)) for l, d, u in t]
            if all(ows):
                scored.append((sum(ows), t))
        chosen += [t for _, t in sorted(scored)[:top]]
    return chosen


# ---------------- one check ----------------
def check(state, first_run):
    t_start = time.time()
    key = serp_key()
    gi = state.get("gw_index", 0)
    gw_now = GATEWAYS[gi % len(GATEWAYS)] if GATEWAYS else None
    state["gw_index"] = gi + 1
    this_run = simple_tickets([HOME] + ([gw_now] if gw_now else []))
    all_simple = simple_tickets(US_ENDS)
    prices = {}
    print(f"\n=== Check at {datetime.now():%b %d %I:%M %p} ===")
    print(f"Dates +/-{FLEX_DAYS} days. Pricing {len(this_run)} one-way/round-trip tickets (free): "
          f"Denver{' + gateway ' + gw_now if gw_now else ''}...")

    def sig(t):
        return tuple((ROUTE[l], d, u) for l, d, u in t)
    uniq = {}
    for t in this_run:
        uniq.setdefault(sig(t), t)
    to_search = list(uniq.values())
    print(f"Waiting {PAUSE:g} s between searches ({len(to_search)} different searches).")
    fails_in_row, blocked, n_ok, n_fail = 0, False, 0, 0
    for i, t in enumerate(to_search, 1):
        if blocked:
            break
        p = ff_search(t)
        prices[t] = p
        n_ok, n_fail = n_ok + bool(p), n_fail + (not p)
        fails_in_row = 0 if p else fails_in_row + 1
        if fails_in_row >= 5:
            blocked = True
            print("   fast-flights keeps failing (Google may be blocking it).")
        if i % 25 == 0:
            print(f"   ...{i}/{len(to_search)} done")
        time.sleep(PAUSE)
    for t in this_run:
        if t not in prices:
            prices[t] = prices.get(uniq[sig(t)])
    n_all = len(to_search)
    print(f"Free searches: {n_ok} worked, {n_fail} failed, {n_all - n_ok - n_fail} not tried.")
    state["last_free_ok"], state["last_free_total"] = n_ok, n_all
    if n_ok < n_all * 0.5:              # most free searches failed: tell Max every run until it recovers
        send(f"Flight tracker problem: only {n_ok} of {n_all} free Google searches worked "
             f"(Google may be blocking). Prices may be stale until this is fixed. Tell Claude.")
        state["blocked_sent"] = True
    elif state.get("blocked_sent"):
        send(f"Flight tracker recovered: free searches working again ({n_ok} of {n_all}).")
        state["blocked_sent"] = False

    scache = state.setdefault("simple_cache", {})
    for t in this_run:
        if prices.get(t):
            scache[tkey(t)] = [prices[t], time.time()]
    missing = [t for t in this_run if not prices.get(t)]
    use_fallback = False
    if missing and key and SERPAPI_CALENDAR_BACKUP:
        ow_groups = {(t[0][0], t[0][2]) for t in missing if len(t) == 1}
        rt_groups = {(t[0][0], t[1][0], t[0][1], t[0][2]) for t in missing if len(t) == 2}
        use_fallback, _ = pace_ok(state, len(ow_groups) + len(rt_groups), "fallback_last_time")
        if not use_fallback:
            print("Saving SerpApi searches: using recent saved prices for the missing ones.")
    if use_fallback:
        state["fallback_last_time"] = time.time()
        print(f"Filling {len(missing)} missing prices with SerpApi date calendars...")
        for leg, u in sorted(ow_groups, key=str):
            for d, p in serp_calendar_oneway(leg, u, key, state).items():
                t = ((leg, d, u),)
                if not prices.get(t):
                    prices[t] = p
                    scache[tkey(t)] = [p, time.time()]
        for l1, l2, d1, u in sorted(rt_groups, key=str):
            for d2, p in serp_calendar_rt(l1, l2, d1, u, key, state).items():
                t = ((l1, d1, u), (l2, d2, u))
                if not prices.get(t):
                    prices[t] = p
                    scache[tkey(t)] = [p, time.time()]
    # everything not searched this time: use saved prices (Denver < 36 h old, gateways < 5 days)
    now = time.time()
    for t in all_simple:
        if not prices.get(t):
            c = scache.get(tkey(t))
            limit = 36 if t[0][2] in (HOME, None) else 120
            if c and now - c[1] < limit * 3600:
                prices[t] = c[0]
    got = sum(1 for t in all_simple if prices.get(t))
    print(f"Have prices for {got} of {len(all_simple)} one-way/round-trip tickets "
          f"(gateways not searched this time use saved prices).")

    update_hotels(state, key)

    cache = state.setdefault("multi_cache", {})
    if key and got:
        chosen = pick_multi(multi_tickets(), prices)
        go, wait_h = pace_ok(state, max(1, len(chosen)) + 1, "multi_last_time")
        if go:
            print(f"Pricing {len(chosen)} open-jaw/multi-city tickets (SerpApi)...")
            for t in chosen:
                cache[tkey(t)] = [serp_ticket(t, key, state), time.time()]
            state["multi_last_time"] = time.time()
            if "rt_check" not in state:
                rt = (("A", PLANNED["A"], HOME), ("E", PLANNED["E"], HOME))
                if prices.get(rt):
                    state["rt_check"] = [prices[rt], serp_ticket(rt, key, state)]
        else:
            when = f"next in about {wait_h:.0f} h" if wait_h else "SerpApi searches used up this month"
            print(f"Multi-city: using saved prices to fit your SerpApi plan ({when})")
    elif not key and first_run:
        print("No SerpApi key, so open-jaw/multi-city tickets are skipped.")
    for k, v in list(cache.items()):
        if now - v[1] > MULTI_MAX_AGE_DAYS * 86400:
            del cache[k]
    for k, v in list(scache.items()):
        if now - v[1] > 6 * 86400:
            del scache[k]

    def price_of(t):
        if kind_of(t) == "multi-city":
            c = cache.get(tkey(t))
            return c[0] if c else None
        return prices.get(t)

    # rank every combo: dates x ticket types x (Denver or gateway out) x (Denver or gateway back)
    found, total_n = [], 0
    for trip, legs, ds in date_sets():
        for uo in US_ENDS:
            for ub in US_ENDS:
                extra = (GOWILD_EACH_WAY + HOTEL_NIGHT if uo != HOME else 0) + \
                        (GOWILD_EACH_WAY if ub != HOME else 0)
                for pi, p in enumerate(PARTS[trip]):
                    total_n += 1
                    s = extra
                    for g in p:
                        v = price_of(tuple((l, ds[legs.index(l)], us_of(l, uo, ub)) for l in g))
                        if v is None:
                            break
                        s += v
                    else:
                        found.append((s, trip, legs, ds, uo, ub, pi))
    found.sort(key=lambda r: r[0])

    def describe(s, trip, legs, ds, uo, ub, pi):
        ts = [tuple((l, ds[legs.index(l)], us_of(l, uo, ub)) for l in g) for g in PARTS[trip][pi]]
        names = [ticket_name(t) for t in ts]
        detail = [f"{n} ${price_of(t):,.0f}" for n, t in zip(names, ts)]
        if uo != HOME:
            dA = (date.fromisoformat(ds[0]) - timedelta(days=1 if FLY_DAY_BEFORE else 0)).isoformat()
            names.insert(0, f"GoWild Denver->{uo} {nice(dA)}")
            detail.insert(0, f"GoWild Denver->{uo} {nice(dA)} ~${GOWILD_EACH_WAY}"
                             + (f" + hotel ~${HOTEL_NIGHT}" if HOTEL_NIGHT else ""))
        if ub != HOME:
            names.append(f"GoWild {ub}->Denver {nice(ds[-1])}")
            detail.append(f"GoWild {ub}->Denver {nice(ds[-1])} ~${GOWILD_EACH_WAY}")
        return " + ".join(names) + f" ({trip})", " | ".join(detail)

    def flights_block(s, trip, legs, ds, uo, ub, pi):
        # one line per ticket with its price, and its Google Flights link under it
        out = []
        if uo != HOME:
            dA = (date.fromisoformat(ds[0]) - timedelta(days=1 if FLY_DAY_BEFORE else 0)).isoformat()
            out.append(f"- GoWild Denver->{uo} {nice(dA)}: ~${GOWILD_EACH_WAY} (flyfrontier.com, seats open ~1 day before)")
        for g in PARTS[trip][pi]:
            t = tuple((l, ds[legs.index(l)], us_of(l, uo, ub)) for l in g)
            out.append(f"- {ticket_name(t)}: ${price_of(t):,.0f}\n  {ticket_link(t) or ''}")
        if ub != HOME:
            out.append(f"- GoWild {ub}->Denver {nice(ds[-1])}: ~${GOWILD_EACH_WAY}")
        return "\n".join(out)

    def span(s, trip, legs, ds, uo, ub, pi):
        start = ds[0] if uo == HOME else \
            (date.fromisoformat(ds[0]) - timedelta(days=1 if FLY_DAY_BEFORE else 0)).isoformat()
        return f"{nice(start)}-{nice(ds[-1])}"

    rows = [(r[0], *describe(*r)) for r in found[:50]]
    info = {}

    # flights + hotels: nights in each city follow the flight dates, at the option's cheapest nightly rate
    with_stays, sc = [], {}
    for r in found:
        k = (r[1], r[3])
        if k not in sc:
            sc[k] = stays_cost(r[1], r[2], r[3], state)
        if sc[k]:
            with_stays.append((r[0] + sc[k][0], sc[k][0], sc[k][1], r))
    with_stays.sort(key=lambda x: x[0])

    # best per trip option: cheapest all-in (flights + hotels) and cheapest flights alone
    opts, stay_rows = {}, []
    for o in OPTIONS:
        fo = next((r for r in found if option_of(r[1]) == o), None)
        if not fo:
            continue
        d = {"fl_total": fo[0], "fl_span": span(*fo), "fl_label": describe(*fo)[0], "fl_flights": flights_block(*fo)}
        wo = next((x for x in with_stays if option_of(x[3][1]) == o), None)
        if wo:
            tot, stay, sdesc, r = wo
            label, detail = describe(*r)
            d.update(allin=tot, allin_fl=r[0], allin_stay=stay, allin_span=span(*r), allin_hotels=sdesc,
                     allin_flights=flights_block(*r), allin_label=label)
            stay_rows.append((tot, r[0], stay, label, detail + " | " + sdesc))
        opts[o] = d
    info["options"] = opts

    # cheapest round-trip ticket US<->Tokyo (Denver or any gateway), ticket price only
    rts = [(p, t) for t, p in prices.items() if p and len(t) == 2 and kind_of(t) == "round-trip"
           and t[0][0] == "A" and t[1][0] == "E"]
    if rts:
        p, t = min(rts, key=lambda x: x[0])
        info["tokyo_rt"] = (p, ticket_name(t), ticket_link(t), t[0][2])
        print(f"\nCheapest Tokyo round trip: ${p:,.0f}  {ticket_name(t)}")

    mins = (time.time() - t_start) / 60
    print(f"\nRanked {len(found):,} of {total_n:,} possible combos ({mins:.0f} min). Top 10:")
    for i, (tot, label, _) in enumerate(rows[:10], 1):
        print(f"{i:2d}. ${tot:,.0f}  {label}")
    print("\nBest all-in per option (flights + hotels):")
    for o, d in opts.items():
        if d.get("allin"):
            print(f"   {o}: ${d['allin']:,.0f} = flights ${d['allin_fl']:,.0f} + hotels ${d['allin_stay']:,.0f}"
                  f"  ({d['allin_span']})  {d['allin_label']}")
        print(f"   {o}: cheapest flights alone ${d['fl_total']:,.0f} ({d['fl_span']})")
    save_state(state)
    return rows, len(found), stay_rows, info


def summary_lines(info):
    # the top of every message: one all-in price per trip option
    out = []
    for i, o in enumerate(OPTIONS, 1):
        d = info.get("options", {}).get(o)
        if not d:
            out.append(f"{i}. {o}: no complete price yet")
        elif d.get("allin"):
            out.append(f"{i}. {o}, {d['allin_span']}: ${d['allin']:,.0f} "
                       f"(flights ${d['allin_fl']:,.0f} + hotels ${d['allin_stay']:,.0f})")
        else:
            out.append(f"{i}. {o}, {d['fl_span']}: flights ${d['fl_total']:,.0f} (hotels not priced yet)")
    return out


def trip_report(state, info):
    out = ["ALL-IN, 1 person (flights + hotels before tax):"] + summary_lines(info)
    for i, o in enumerate(OPTIONS, 1):
        d = info.get("options", {}).get(o)
        if not d:
            continue
        out.append(f"\n===== {i}. {o.upper()} =====")
        if d.get("allin"):
            out.append(f"Best all-in: ${d['allin']:,.0f}, {d['allin_span']}")
            out.append(f"Flights ${d['allin_fl']:,.0f}:\n{d['allin_flights']}")
            out.append(f"{d['allin_hotels']}. Your options:")
            out.append(hotel_section(hotels_for(state, o)))
            if d["fl_total"] < d["allin_fl"] - 1:
                out.append(f"(Cheapest flights alone: ${d['fl_total']:,.0f}, {d['fl_span']}, "
                           f"but more expensive once hotels are added.)")
        else:
            out.append(f"Cheapest flights: ${d['fl_total']:,.0f}, {d['fl_span']}\n{d['fl_flights']}")
    if info.get("tokyo_rt"):
        p, name, link, u = info["tokyo_rt"]
        out.append(f"\nTOKYO ROUND-TRIP TICKET ALONE: ${p:,.0f} (alert at ${TOKYO_RT_TARGET:,})\n- {name}"
                   + (f" (+ GoWild Denver<->{u} ~${2 * GOWILD_EACH_WAY})" if u != HOME else "")
                   + f"\n  {link}")
    return "\n".join(out)


def log_and_alert(rows, n_found, state, first_run, stay_rows=(), info=None):
    now = datetime.now().isoformat(timespec="minutes")
    info = info or {}
    reasons = []
    if not rows:
        print("No complete combos this time.")
        send("Flight tracker problem: no prices found this check. Tell Claude (log: pc_run.log).")
        state["problem_sent"] = True
        save_state(state)
        return
    state["problem_sent"] = False

    with open("prices.csv", "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for rank, (tot, label, detail) in enumerate(rows, 1):
            w.writerow([now, rank, round(tot), label, detail])
    prev = []
    if os.path.exists("combos.csv"):
        for r in csv.reader(open("combos.csv", encoding="utf-8", errors="replace")):
            try:
                prev.append(float(r[1]))
            except Exception:
                pass
    best, label, detail = rows[0]
    with open("combos.csv", "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([now, round(best), label])
    with open("stays.csv", "a", newline="", encoding="utf-8") as f:
        for tot, fl, stay, slabel, sdetail in stay_rows:
            csv.writer(f).writerow([now, round(tot), round(fl), round(stay), slabel, sdetail])

    # new lows, per trip option (flights alone, and all-in with hotels)
    lows_f, lows_a = state.setdefault("opt_low_flights", {}), state.setdefault("opt_low_allin", {})
    if OPTIONS[0] not in lows_f and prev:       # history from before there were two options
        lows_f[OPTIONS[0]] = min(prev)
    if OPTIONS[0] not in lows_a and state.get("best_with_stays"):
        lows_a[OPTIONS[0]] = state["best_with_stays"]
    new_opts = []
    for o, d in info.get("options", {}).items():
        fl, al = d["fl_total"], d.get("allin")
        if o not in lows_f:
            new_opts.append(o)
        elif fl < lows_f[o] - 1:
            reasons.append(f"New low, {o}: flights ${fl:,.0f} (was ${lows_f[o]:,.0f})")
        if al and o in lows_a and al < lows_a[o] - 1:
            reasons.append(f"New low, {o}: all-in ${al:,.0f} (was ${lows_a[o]:,.0f})")
        lows_f[o] = min(fl, lows_f.get(o, fl))
        if al:
            lows_a[o] = min(al, lows_a.get(o, al))
    if new_opts:
        reasons.append("Now also pricing: " + ", ".join(new_opts) + ".")
    if state.pop("hotels_fresh", False):
        reasons.append("Weekly trip update (hotel prices refreshed).")
    if info.get("tokyo_rt"):
        p = info["tokyo_rt"][0]
        last_rt = state.get("last_tokyo_rt_alert")
        if p <= TOKYO_RT_TARGET and (last_rt is None or p < last_rt):
            reasons.insert(0, f"TOKYO ROUND TRIP ALERT: ${p:,.0f} (target ${TOKYO_RT_TARGET:,})")
            state["last_tokyo_rt_alert"] = p
    last_alert = state.get("last_alert_price")
    if best <= TARGET and (last_alert is None or best < last_alert):
        reasons.insert(0, f"FLIGHT ALERT: flights ${best:,.0f} (target ${TARGET:,}), {label}")
        state["last_alert_price"] = best
    if first_run and not reasons:
        reasons.append("Flight tracker running.")
    if reasons:
        send("\n".join(reasons) + "\n\n" + trip_report(state, info))
    else:       # nothing new: still say the check ran, quietly, so silence never means "broken"
        hb = [f"Check done {datetime.now():%b %d %I:%M %p}: OK, nothing changed."] + summary_lines(info)
        if info.get("tokyo_rt"):
            hb.append(f"Tokyo round-trip ticket alone: ${info['tokyo_rt'][0]:,.0f}")
        if state.get("last_free_total"):
            hb.append(f"Searches: {state['last_free_ok']} of {state['last_free_total']} worked.")
        hb.append(f"Next check: {next_run_text()}")
        send("\n".join(hb), quiet=True)
    save_state(state)


def next_run_text():
    now = datetime.now()
    for day in (0, 1):
        for t in PC_RUN_TIMES:
            h, m = map(int, t.split(":"))
            d = (now + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            if d > now + timedelta(minutes=5):
                return d.strftime("%I:%M %p").lstrip("0")
    return "?"


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {}


def cloud_check():
    # Daily backup on GitHub: (1) alert if the PC tracker hasn't run, (2) cheap SerpApi price check
    cs = load_json(CLOUD_STATE_FILE)
    pc = load_json(STATE_FILE)
    now = time.time()
    print(f"\n=== Cloud check at {datetime.now():%b %d %I:%M %p} UTC ===")

    last = pc.get("last_run")
    hours = (now - last) / 3600 if last else None
    print("PC tracker last ran:", f"{hours:.1f} h ago" if hours is not None else "never")
    if hours is None or hours > PC_STALE_HOURS:                  # alert every watchdog run until it's back
        when = f"{hours:.0f} hours" if last else "ever"
        send(f"Flight tracker problem: the PC check hasn't run in {when} (it should run every 6 hours). "
             f"Is the PC shut down or unplugged? Asleep is fine. Otherwise tell Claude.")
        cs["stale_sent_for"] = str(last)
    elif cs.get("stale_sent_for") is not None:
        send("Flight tracker: PC checks are running again.")
        cs["stale_sent_for"] = None

    key = serp_key()
    due = now - cs.get("last_price_check", 0) > CLOUD_PRICE_EVERY_DAYS * 86400 - 3 * 3600
    if not key:
        print("No SerpApi key: skipping the price check.")
    elif not due:
        print(f"Price check runs every {CLOUD_PRICE_EVERY_DAYS} days: not due today.")
    else:
        cs["last_price_check"] = now
        ow = {}
        for leg in [l for o in OPTIONS for l in TRIPS[MAIN_TRIP[o]]]:   # one-ways of each option's main trip
            u = us_of(leg, HOME, HOME)
            got = serp_calendar_oneway(leg, u, key, cs, budget=10 ** 6)
            if not got:                     # Google's calendar sometimes comes back empty: try once more
                time.sleep(5)
                got = serp_calendar_oneway(leg, u, key, cs, budget=10 ** 6)
            print(f"   {leg} {'->'.join(city(p, u) for p in ROUTE[leg])}: {len(got)} dates priced")
            for d, p in got.items():
                ow[(leg, d)] = p
        best = None
        for trip, legs, ds in date_sets():
            vals = [ow.get((l, d)) for l, d in zip(legs, ds)]
            if all(vals) and (best is None or sum(vals) < best[0]):
                best = (sum(vals), trip, legs, ds, vals)
        if not ow:
            print("SerpApi returned no prices at all.")
            send("Flight tracker problem: the cloud backup price check got no prices from SerpApi "
                 "(the PC checks are separate). Tell Claude.")
            cs["serp_problem_sent"] = True
        elif not best:      # some routes came back empty: the PC check is the main one, so just log it
            print("Backup price check incomplete (a route had no calendar prices): no whole-trip total today.")
        else:
            cs["serp_problem_sent"] = False
            tot, trip, legs, ds, vals = best
            desc = " + ".join(f"{'->'.join(city(p, HOME) for p in ROUTE[l])} {nice(d)} ${v:,.0f}"
                              for l, d, v in zip(legs, ds, vals))
            print(f"Cheapest from Denver with one-way tickets: ${tot:,.0f} ({trip}): {desc}")
            with open("cloud_prices.csv", "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow([datetime.now().isoformat(timespec="minutes"), round(tot), trip, desc])
            pc_best = []
            if os.path.exists("combos.csv"):
                for r in csv.reader(open("combos.csv", encoding="utf-8", errors="replace")):
                    try:
                        pc_best.append(float(r[1]))
                    except Exception:
                        pass
            low = min(pc_best + ([cs["best"]] if cs.get("best") else []), default=None)
            if tot <= TARGET and (cs.get("last_alert") is None or tot < cs["last_alert"]):
                send(f"FLIGHT ALERT (cloud check): whole trip ${tot:,.0f} (target ${TARGET:,})\n{desc}")
                cs["last_alert"] = tot
            elif low is not None and tot < low:
                send(f"New low (cloud check): whole trip ${tot:,.0f} (was ${low:,.0f})\n{desc}")
            cs["best"] = min(tot, cs.get("best") or tot)
    cs["last_cloud_run"] = now
    json.dump(cs, open(CLOUD_STATE_FILE, "w", encoding="utf-8"), indent=1)


def keep_awake():
    # Windows: don't let the PC fall back asleep in the middle of a check
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
        except Exception:
            pass


def main():
    if "--cloud" in sys.argv:
        cloud_check()
        return
    keep_awake()
    once = "--once" in sys.argv
    if not once:
        print("Flight tracker running. To stop: click in the terminal below and press Ctrl+C.")
    first_run = (not once) or not os.path.exists(STATE_FILE)
    while True:
        state = load_state()
        try:
            rows, n_found, stay_rows, info = check(state, first_run)
            log_and_alert(rows, n_found, state, first_run, stay_rows, info)
            state["last_run"] = time.time()
            if state.get("crash_sent"):
                state["crash_sent"] = False
            save_state(state)
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            send("Flight tracker problem: the PC check crashed. Tell Claude (log: pc_run.log in the flights folder).")
            state["crash_sent"] = True
            save_state(state)
            if once:
                sys.exit(1)
        first_run = False
        if once:
            break
        nxt = datetime.fromtimestamp(time.time() + CHECK_EVERY_HOURS * 3600)
        print(f"\nNext check at {nxt:%I:%M %p}. Leave this running.")
        time.sleep(CHECK_EVERY_HOURS * 3600)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
