"""The trip itself: flights, date windows, plans and ticket shapes.

A flight is (leg, date, us) where us is the US airport, or None for Tokyo <-> Seoul.
A ticket is a tuple of one or two flights.
"""
from datetime import date, timedelta
from itertools import product

import config

ROUTES = {
    "A1": ("US", "Tokyo"), "A2": ("Tokyo", "Seoul"), "A3": ("Seoul", "US"),
    "A4": ("Seoul", "Tokyo"), "A5": ("Tokyo", "US"),
    "B1": ("US", "Seoul"), "B2": ("Seoul", "Tokyo"), "B3": ("Tokyo", "US"),
}
# each plan can be flown in one or more ways
PLANS = {
    "A": {"name": "Japan first", "ways": [["A1", "A2", "A3"], ["A1", "A2", "A4", "A5"]]},
    "B": {"name": "Seoul first", "ways": [["B1", "B2", "B3"]]},
}
ROUND_TRIPS = [("A1", "A5"), ("A2", "A4")]   # out and back between the same places
OPEN_JAWS = [("A1", "A3"), ("B1", "B3")]     # one ticket, but home from the other city
SHARED = ROUND_TRIPS + OPEN_JAWS
US_ENDS = [config.HOME] + config.GATEWAYS


def is_us(leg):
    return "US" in ROUTES[leg]


def us_ends(leg):
    return US_ENDS if is_us(leg) else [None]


def add_days(day, n):
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def leg_dates(leg):
    """Planned date +/- FLEX_DAYS, clipped by the comp rules."""
    days = [add_days(config.PLANNED[leg], i) for i in range(-config.FLEX_DAYS, config.FLEX_DAYS + 1)]
    return [d for d in days if config.EARLIEST.get(leg, d) <= d <= config.LATEST.get(leg, d)]


def arrival(leg, day):
    """US -> Asia lands the next day, everything else the same day."""
    return add_days(day, 1) if ROUTES[leg][0] == "US" else day


def date_sets(legs):
    """Every choice of dates where no flight leaves before the previous one has landed."""
    for days in product(*(leg_dates(leg) for leg in legs)):
        if all(days[i] >= arrival(legs[i - 1], days[i - 1]) for i in range(1, len(legs))):
            yield days


def key(ticket):
    """Name of a ticket in saved prices, e.g. A1@2027-04-03@LAX+A5@2027-04-20@LAX"""
    return "+".join(f"{leg}@{day}@{us or '-'}" for leg, day, us in ticket)


def from_key(name):
    """The ticket that key() named."""
    parts = (part.split("@") for part in name.split("+"))
    return tuple((leg, day, None if us == "-" else us) for leg, day, us in parts)


def kind(ticket):
    if len(ticket) == 1:
        return "one-way"
    legs = (ticket[0][0], ticket[1][0])
    return "round-trip" if legs in ROUND_TRIPS and ticket[0][2] == ticket[1][2] else "multi-city"


def airport_name(ticket):
    """What failures are counted against: the US airport, or the Tokyo <-> Seoul hop."""
    return ticket[0][2] or "Tokyo-Seoul"


def places(leg, us):
    """Readable (from, to) of a flight."""
    return tuple(us if p == "US" else p for p in ROUTES[leg])
