# combo.py - Max's Japan/Korea flight tracker (flexible dates + GoWild gateways)
# Prices every way to build the trip from separate tickets, on every date in the
# windows below, from Denver or from a gateway city reached on Frontier GoWild.
# Ranks them all, logs to CSV, and sends Telegram alerts.
#
# Runs on GitHub Actions every 8 hours (see .github/workflows/tracker.yml),
# or on a PC with the Run button (it then loops by itself).
# Secrets: on GitHub they come from repository Secrets TELEGRAM_TOKEN, TELEGRAM_CHAT_ID,
# SERPAPI_KEY. On a PC: telegram.txt (token line 1, chat ID line 2) and serpapi.txt (key).
# Files it writes: prices.csv (top 50 combos each check), combos.csv (best per check),
#                  tracker_state.json (memory between checks)

# ======================= SETTINGS (edit these) =======================
TARGET = 1000                   # alert when the whole trip is at or under this
FLEX_DAYS = 3                   # search this many days before AND after each planned date
CHECK_EVERY_HOURS = 8           # only used when running on a PC (GitHub uses tracker.yml)
SERPAPI_MONTHLY_SEARCHES = 1000 # your SerpApi plan: 250 free, 1000 Starter ($25), 5000 Developer ($75)
MULTI_TOP_DATES = 3             # multi-city tickets: price the cheapest-looking N date sets of each

GATEWAYS = ["LAX", "SFO", "SEA", "LAS"]  # cities to reach on GoWild ([] to turn this off)
GOWILD_EACH_WAY = 120           # GoWild cost per flight incl. checked bag (~$240 round trip)
FLY_DAY_BEFORE = True           # fly to the gateway the day before the international flight
HOTEL_NIGHT = 0                 # staying with friends in every gateway city

PLANNED = {                     # planned date of each flight (the windows are +/- FLEX_DAYS)
    "A": "2027-04-20",          # Denver/gateway -> Tokyo
    "B": "2027-04-28",          # Tokyo -> Seoul
    "C": "2027-05-05",          # Seoul -> Denver/gateway   (trips that fly home from Seoul)
    "D": "2027-05-04",          # Seoul -> Tokyo            (trips that fly home from Tokyo)
    "E": "2027-05-05",          # Tokyo -> Denver/gateway   (trips that fly home from Tokyo)
}
FLEX_OVERRIDE = {}              # e.g. {"A": 0} to lock the first flight's date
# =====================================================================

import csv, json, os, subprocess, sys, time, traceback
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
PAUSE = float(os.environ.get("FF_PAUSE") or 8)  # seconds between free searches, so Google doesn't block us
SERPAPI_CALENDAR_BACKUP = False # SerpApi date calendars as backup when Google blocks (off: returned nothing, wasted searches)
MULTI_MAX_AGE_DAYS = 10         # ignore saved multi-city prices older than this
HOME = "DEN"
US_ENDS = [HOME] + [g for g in GATEWAYS if g != HOME]

# "US" = Denver or a gateway. fast-flights: TYO/SEL for US legs, HND/ICN for Tokyo-Seoul (verified)
PLACES = {"Tokyo": {"ff": "TYO", "ff_short": "HND", "serp": "HND,NRT"},
          "Seoul": {"ff": "SEL", "ff_short": "ICN", "serp": "ICN,GMP"}}
ROUTE = {"A": ("US", "Tokyo"), "B": ("Tokyo", "Seoul"), "C": ("Seoul", "US"),
         "D": ("Seoul", "Tokyo"), "E": ("Tokyo", "US")}
TRIPS = {"home from Seoul": ["A", "B", "C"], "home from Tokyo": ["A", "B", "D", "E"]}
# a ticket is a tuple of flights; a flight is (leg, date, us) where us = US airport or None


# ---------------- helpers ----------------
def leg_dates(leg):
    d0 = date.fromisoformat(PLANNED[leg])
    f = FLEX_OVERRIDE.get(leg, FLEX_DAYS)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(-f, f + 1)]


def nice(d):
    return datetime.strptime(d, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")


def city(place, us):
    return ("Denver" if us == HOME else us) if place == "US" else place


def code(place, other, us, src):
    if place == "US":
        return us
    if src == "serp":
        return PLACES[place]["serp"]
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
    parts, prev = [], None
    for l, d, u in t:
        x, y = (city(p, u) for p in ROUTE[l])
        parts.append(f"{y} {nice(d)}" if prev == x else f"/ {x}->{y} {nice(d)}")
        prev = y
    s = "->".join(parts).replace("->/ ", " / ")
    s = s[2:] if s.startswith("/ ") else s
    return ("Open-jaw " if len(t) == 2 and " / " in s else "Multi-city ") + s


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
    json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), indent=1)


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


def serp_get(params, key, state):
    month = datetime.now().strftime("%Y-%m")
    usage = state.setdefault("serp_usage", {})
    if usage.get(month, 0) >= SERPAPI_MONTHLY_SEARCHES:
        print("   SerpApi monthly limit reached, skipping")
        return None
    params = dict(params, currency="USD", hl="en", gl="us", api_key=key)
    usage[month] = usage.get(month, 0) + 1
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


def serp_ends(l, u):
    a, b = ROUTE[l]
    return code(a, b, u, "serp"), code(b, a, u, "serp")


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


def serp_calendar_oneway(leg, u, key, state):
    # one search = prices for every date in the window (backup if fast-flights is blocked)
    dep, arr = serp_ends(leg, u)
    ds = leg_dates(leg)
    data = serp_get({"engine": "google_flights_calendar", "type": 2, "departure_id": dep,
                     "arrival_id": arr, "date_range_start": ds[0], "date_range_end": ds[-1]}, key, state)
    return {r["outbound_date"]: to_price(r["price"]) for r in (data or {}).get("prices") or []
            if r.get("outbound_date") in ds and to_price(r.get("price"))}


def serp_calendar_rt(l1, l2, d1, u, key, state):
    dep, arr = serp_ends(l1, u)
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
    remaining = SERPAPI_MONTHLY_SEARCHES * 0.95 - used
    if remaining < cost:
        return False, None
    nxt = (now.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0)
    hours_left = max(1, (nxt - now).total_seconds() / 3600)
    gap = max(3, hours_left / (remaining / cost))
    waited = (time.time() - state.get(last_name, 0)) / 3600
    return waited >= gap - 0.2, gap - waited


# ---------------- Telegram ----------------
def send(msg):
    try:
        token = os.environ.get("TELEGRAM_TOKEN", "").strip()
        chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not (token and chat):
            token, chat = open("telegram.txt", encoding="utf-8-sig").read().split()[:2]
        data = json.dumps({"chat_id": chat, "text": msg[:4000]}).encode("utf-8")
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=data, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30)
        print("   Telegram sent.")
    except Exception as e:
        print(f"   Telegram FAILED ({type(e).__name__}). Check the Telegram secrets / telegram.txt")


# ---------------- what to search ----------------
def us_of(l, uo, ub):
    return uo if l == "A" else ub if l in ("C", "E") else None


def date_sets():
    for trip, legs in TRIPS.items():
        for ds in product(*[leg_dates(l) for l in legs]):
            if increasing(ds):
                yield trip, legs, ds


def simple_tickets(us_list):
    out = set()
    for u in us_list:
        for l in "ACE":
            for d in leg_dates(l):
                out.add(((l, d, u),))
        for d1, d2 in product(leg_dates("A"), leg_dates("E")):
            if d1 < d2:
                out.add((("A", d1, u), ("E", d2, u)))
    for l in "BD":
        for d in leg_dates(l):
            out.add(((l, d, None),))
    for d1, d2 in product(leg_dates("B"), leg_dates("D")):
        if d1 < d2:
            out.add((("B", d1, None), ("D", d2, None)))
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
        if legs == ("A", "C"):          # the classic open-jaw: every date pair
            chosen += sorted(ts)
            continue
        scored = []
        for t in ts:
            ows = [prices.get(((l, d, u),)) for l, d, u in t]
            if all(ows):
                scored.append((sum(ows), t))
        chosen += [t for _, t in sorted(scored)[:MULTI_TOP_DATES]]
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

    print(f"Waiting {PAUSE:g} s between searches.")
    fails_in_row, blocked, n_ok, n_fail = 0, False, 0, 0
    for i, t in enumerate(this_run, 1):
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
            print(f"   ...{i}/{len(this_run)} done")
        time.sleep(PAUSE)
    print(f"Free searches: {n_ok} worked, {n_fail} failed, {len(this_run) - n_ok - n_fail} not tried.")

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

    rows = []
    for s, trip, legs, ds, uo, ub, pi in found[:50]:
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
        rows.append((s, " + ".join(names) + f" ({trip})", " | ".join(detail)))

    mins = (time.time() - t_start) / 60
    print(f"\nRanked {len(found):,} of {total_n:,} possible combos ({mins:.0f} min). Top 10:")
    for i, (tot, label, _) in enumerate(rows[:10], 1):
        print(f"{i:2d}. ${tot:,.0f}  {label}")
    save_state(state)
    return rows, len(found)


def log_and_alert(rows, n_found, state, first_run):
    now = datetime.now().isoformat(timespec="minutes")
    if not rows:
        print("No complete combos this time.")
        if not state.get("problem_sent"):
            send("Flight tracker problem: no prices found this check. It will keep trying.")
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

    top3 = "\n".join(f"{i}. ${t:,.0f}  {l}" for i, (t, l, _) in enumerate(rows[:3], 1))
    last_alert = state.get("last_alert_price")
    msg = None
    if best <= TARGET and (last_alert is None or best < last_alert):
        msg = f"FLIGHT ALERT: whole trip ${best:,.0f} (target ${TARGET:,})"
    elif prev and best < min(prev):
        msg = f"New low: whole trip ${best:,.0f} (was ${min(prev):,.0f})"
    elif first_run:
        msg = f"Flight tracker running. Cheapest now: ${best:,.0f} (target ${TARGET:,})"
    if msg:
        extra = ""
        if state.get("rt_check") and not state.get("rt_check_sent"):
            a, b = state["rt_check"]
            extra = (f"\n\nSelf-check, Denver-Tokyo round trip: fast-flights ${a:,.0f}, SerpApi "
                     + (f"${b:,.0f}" if b else "n/a"))
            state["rt_check_sent"] = True
        send(f"{msg}\n{detail}\n\nTop 3 of {n_found:,} priced combos:\n{top3}{extra}")
        if best <= TARGET:
            state["last_alert_price"] = best
    save_state(state)


def main():
    once = "--once" in sys.argv
    if not once:
        print("Flight tracker running. To stop: click in the terminal below and press Ctrl+C.")
    first_run = (not once) or not os.path.exists(STATE_FILE)
    while True:
        state = load_state()
        try:
            rows, n_found = check(state, first_run)
            log_and_alert(rows, n_found, state, first_run)
            if state.get("crash_sent"):
                state["crash_sent"] = False
                save_state(state)
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            if not state.get("crash_sent"):
                send("Flight tracker hit an error. Check GitHub Actions (or VS Code).")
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
