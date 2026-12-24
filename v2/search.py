"""Getting prices: fast-flights (free), SerpApi (limited), and which tickets to search."""
import calendar
import collections
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import config
import pricing
import trip

HERE = os.path.dirname(os.path.abspath(__file__))
# airport codes per city. fast-flights: city code on US flights, one airport on Tokyo <-> Seoul
CODES = {"Tokyo": {"ff": "TYO", "ff_short": "HND", "serp": "HND,NRT"},
         "Seoul": {"ff": "SEL", "ff_short": "ICN", "serp": "ICN,GMP"}}
# Tokyo -> Seoul often fails in fast-flights, so these airport pairs are tried in turn
TOKYO_SEOUL = [("HND", "ICN"), ("NRT", "ICN"), ("HND", "GMP")]
via = {}        # ticket key -> the (Tokyo, Seoul) airports that gave its latest price


def airports(flight, source):
    """(from, to) airport codes for one flight. source is "ff" or "serp"."""
    leg, _, us = flight
    a, b = trip.ROUTES[leg]
    if source == "ff" and not trip.is_us(leg):
        source = "ff_short"
    return tuple(us if place == "US" else CODES[place][source] for place in (a, b))


def google_query(ticket, pair=None):
    """pair = (Tokyo airport, Seoul airport) to use for Tokyo <-> Seoul flights."""
    from fast_flights import FlightQuery, Passengers, create_query
    flights = []
    for f in ticket:
        a, b = airports(f, "ff")
        if pair and not trip.is_us(f[0]):
            a, b = pair if trip.ROUTES[f[0]][0] == "Tokyo" else pair[::-1]
        flights.append(FlightQuery(date=f[1], from_airport=a, to_airport=b))
    return create_query(flights=flights, seat="economy", trip=trip.kind(ticket),
                        passengers=Passengers(adults=1), language="en", currency="USD")


def link(ticket, pair=None):
    """Google Flights search link for a ticket."""
    try:
        return google_query(ticket, pair).url()
    except Exception:
        return ""


def to_price(value):
    if value is None or isinstance(value, (int, float)):
        return value
    digits = "".join(c for c in str(value) if c.isdigit() or c == ".")
    return float(digits) if digits else None


def lookup(ticket, pair=None):
    """One fast-flights request: the price of every flight it returned."""
    from fast_flights import get_flights
    return [to_price(f.price) for f in get_flights(google_query(ticket, pair))]


def cheapest_of(prices):
    return min((p for p in prices if p and p > 0), default=None)


def google_price(ticket):
    """Cheapest price for a ticket, or None if Google gave nothing."""
    if ticket[0][0] != "A2":
        return cheapest_of(lookup(ticket))
    best, error = None, None
    for number, pair in enumerate(TOKYO_SEOUL):
        if number:
            time.sleep(config.FF_PAUSE)
        try:
            found = lookup(ticket, pair)
        except Exception as e:
            error = e
            continue
        price = cheapest_of(found)
        if price and (best is None or price < best):
            best, via[trip.key(ticket)] = price, pair
        if len(found) >= 3:                 # a full list: no need to try other airports
            break
    if best is None and error:
        raise error
    return best


def fake_price(ticket):
    """Made-up but repeatable price, for tests and --fake."""
    noise = zlib.crc32(trip.key(ticket).encode()) % 200
    if not trip.is_us(ticket[0][0]):
        return (110 if len(ticket) == 1 else 190) + noise // 4
    return (550 if len(ticket) == 1 else 850) + noise


class Searcher:
    """Runs free searches one by one: pause, one retry, and failure counting.

    An airport that keeps failing is skipped for the rest of the run; the others carry on.
    """

    def __init__(self, fetch=google_price, pause=None, sleep=time.sleep):
        self.fetch = fetch
        self.pause = config.FF_PAUSE if pause is None else pause
        self.sleep = sleep
        self.planned = self.ok = self.in_a_row = 0
        self.stopped = False
        self.airports = {}          # name -> [worked, failed]
        self.skipped = []
        self.recent = collections.deque(maxlen=config.BLOCK_WINDOW)     # (airport, worked)

    def price(self, ticket):
        name = trip.airport_name(ticket)
        self.planned += 1           # skipped tickets count too: they were not searched
        if name in self.skipped:
            return None
        if self.stopped:
            return None
        counts = self.airports.setdefault(name, [0, 0])
        for attempt in (1, 2):
            error = "no prices"
            try:
                price = self.fetch(ticket)
            except Exception as e:
                price, error = None, f"{type(e).__name__}: {str(e)[:80]}"
            self.sleep(self.pause * random.uniform(0.8, 1.2))
            if price:
                self.ok += 1
                counts[0] += 1
                self.in_a_row = 0
                self.recent.append((name, True))
                return price
        print(f"   failed: {trip.key(ticket)} ({error})")
        counts[1] += 1
        self.in_a_row += 1
        self.recent.append((name, False))
        if counts[1] >= config.AIRPORT_SKIP_AFTER and counts[1] > counts[0]:
            self.skipped.append(name)
            print(f"{name} keeps failing, skipping it for this run")
        if self.in_a_row >= config.FAIL_STOP_AFTER:
            self.stopped = True
            print("Too many failures in a row, stopping the search.")
        elif self.in_a_row % config.FAIL_PAUSE_AFTER == 0:
            print(f"{self.in_a_row} failures in a row, waiting {config.FAIL_WAIT} s")
            self.sleep(config.FAIL_WAIT)
        return None

    def looks_blocked(self):
        """True when the latest searches mostly fail, on most of the airports among them."""
        if len(self.recent) < 10:
            return False
        score = collections.Counter()
        for name, worked in self.recent:
            score[name] += 1 if worked else -1
        bad = sum(v < 0 for v in score.values())
        failed = sum(not worked for _, worked in self.recent)
        return failed * 2 > len(self.recent) and bad >= 2 and bad * 2 > len(score)


def one_way_tickets(turn):
    """One-ways to search this run. Denver and Tokyo<->Seoul always; gateways take turns
    if they don't all fit in the search budget. turn = run counter."""
    def group(us):
        return [((leg, day, us),) for leg in trip.ROUTES if us in trip.us_ends(leg)
                for day in trip.leg_dates(leg)]

    reserved = config.RT_DATES_US * len(trip.US_ENDS) + config.RT_DATES_ASIA   # for round trips
    room = config.MAX_FREE_SEARCHES - reserved
    tickets = group(None) + group(config.HOME)
    gateways = config.GATEWAYS
    if gateways:
        size = len(group(gateways[0]))
        fit = max(0, min(len(gateways), (room - len(tickets)) // size))
        for i in range(fit):
            tickets += group(gateways[(turn * fit + i) % len(gateways)])
    return tickets


def round_trip_tickets(prices):
    """Only the most promising date pairs: the ones whose two one-ways are cheapest."""
    tickets = []
    for out, back in trip.ROUND_TRIPS:
        count = config.RT_DATES_US if trip.is_us(out) else config.RT_DATES_ASIA
        for us in trip.us_ends(out):
            ranked = []
            for d1, d2 in trip.date_sets([out, back]):
                pair = ((out, d1, us), (back, d2, us))
                p1, p2 = (prices.get(trip.key((f,))) for f in pair)
                if p1 is not None and p2 is not None:
                    ranked.append((p1 + p2, pair))
            tickets += [pair for _, pair in sorted(ranked, key=lambda r: r[0])[:count]]
    return tickets


# ---------------- SerpApi ----------------
def serpapi_key():
    key = os.environ.get("SERPAPI_KEY", "").strip()
    path = os.path.join(HERE, "serpapi.txt")
    if not os.path.exists(path):
        path = os.path.join(HERE, "..", "serpapi.txt")      # the old tracker's key file
    if not key and os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            key = (f.read().split() or [""])[0]
    return key or None


def open_jaw_candidates(prices):
    """Open-jaw tickets worth pricing, best guess first, alternating between the plans."""
    lists = []
    for out, back in trip.OPEN_JAWS:
        ranked = []
        for u1 in trip.us_ends(out):
            for u2 in trip.us_ends(back):
                for d1, d2 in trip.date_sets([out, back]):
                    pair = ((out, d1, u1), (back, d2, u2))
                    p1, p2 = (prices.get(trip.key((f,))) for f in pair)
                    if p1 is not None and p2 is not None:
                        hops = len(pricing.gowild_flights(pair))
                        ranked.append((p1 + p2 + hops * config.GOWILD_EACH_WAY, pair))
        lists.append([pair for _, pair in sorted(ranked, key=lambda r: r[0])[:config.SERPAPI_CANDIDATES]])
    return [pair for row in zip(*lists) for pair in row] if all(lists) else sum(lists, [])


def serpapi_allowed(used, now):
    """Spread the monthly budget over the month."""
    days = calendar.monthrange(now.year, now.month)[1]
    so_far = config.SERPAPI_MONTHLY_BUDGET * now.day / days + config.SERPAPI_PER_RUN
    return used < min(config.SERPAPI_MONTHLY_BUDGET, so_far)


def serpapi_problem(code, text):
    """Sort a SerpApi failure into "auth", "quota" or "error"."""
    text = text.lower()
    if code == 429 or "run out of searches" in text or "limit" in text:
        return "quota"
    if code in (401, 403) or "api key" in text or "api_key" in text:
        return "auth"
    return "error"


def serpapi_price(ticket, key):
    """Returns (status, price). status is "ok", "auth", "quota" or "error"."""
    legs = [dict(zip(("departure_id", "arrival_id"), airports(f, "serp")), date=f[1]) for f in ticket]
    params = {"engine": "google_flights", "type": 3, "multi_city_json": json.dumps(legs), "adults": 1,
              "travel_class": 1, "currency": "USD", "hl": "en", "gl": "us", "api_key": key}
    code = None
    try:
        url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=120) as reply:
            data = json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as e:           # never print the URL: it holds the key
        code = e.code
        try:
            data = {"error": str(json.loads(e.read().decode("utf-8"))["error"])}
        except Exception:
            data = {"error": f"HTTP {code}"}
    except Exception as e:
        print(f"   SerpApi failed ({type(e).__name__})")
        return "error", None
    error = str(data.get("error") or "")
    if error and "returned any results" not in error:      # "no flights" is not a failure
        print(f"   SerpApi said: {error}")
        return serpapi_problem(code, error), None
    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    prices = [to_price(f.get("price")) for f in options]
    return "ok", min((p for p in prices if p and p > 0), default=None)
