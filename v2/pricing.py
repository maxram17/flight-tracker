"""Find the cheapest way to fly each plan from the ticket prices we have."""
from itertools import product

import config
import trip


def splits(legs):
    """Every way to cover the legs with one-way tickets and two-flight tickets."""
    if not legs:
        yield []
        return
    first, rest = legs[0], legs[1:]
    for more in splits(rest):
        yield [(first,)] + more
    for other in rest:
        if (first, other) in trip.SHARED:
            for more in splits([x for x in rest if x != other]):
                yield [(first, other)] + more


def gowild_flights(flights):
    """The (date, from, to) GoWild hops needed to reach the chosen US airports."""
    hops = []
    for leg, day, us in flights:
        if us and us != config.HOME:
            if trip.ROUTES[leg][0] == "US":          # fly out to the gateway the day before
                hops.append((trip.add_days(day, -1), config.HOME, us))
            else:                                    # come home the same day
                hops.append((day, us, config.HOME))
    return hops


def connects(legs, days, groups):
    """Flights on different tickets need a night between them: never connect the same day."""
    for i in range(1, len(legs)):
        same_ticket = any(legs[i - 1] in g and legs[i] in g for g in groups)
        if not same_ticket and days[i] <= trip.arrival(legs[i - 1], days[i - 1]):
            return False
    return True


def cheapest(plan, prices):
    """Cheapest way to fly a plan, or None. prices = {ticket key: dollars}.

    Returns {"total": $, "tickets": [(ticket, $)], "gowild": [(date, from, to)]}.
    """
    best = None
    for legs in trip.PLANS[plan]["ways"]:
        ways_to_split = list(splits(legs))
        for days in trip.date_sets(legs):
            for ends in product(*(trip.us_ends(leg) for leg in legs)):
                flights = dict(zip(legs, zip(legs, days, ends)))
                hops = gowild_flights(flights.values())
                extra = len(hops) * config.GOWILD_EACH_WAY
                for groups in ways_to_split:
                    if not connects(legs, days, groups):
                        continue
                    total, tickets = extra, []
                    for group in groups:
                        ticket = tuple(flights[leg] for leg in group)
                        price = prices.get(trip.key(ticket))
                        if price is None:
                            break
                        total += price
                        tickets.append((ticket, price))
                    else:
                        if best is None or total < best["total"]:
                            best = {"total": total, "tickets": tickets, "gowild": hops}
    return best


def tokyo_round_trip(prices):
    """Cheapest US<->Tokyo round-trip ticket as (price, ticket key), or None."""
    found = [(price, name) for name, price in prices.items()
             if name.startswith("A1@") and "+A5@" in name]
    return min(found, default=None)
