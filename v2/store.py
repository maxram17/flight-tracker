"""Saved files: data/state.json and data/history.csv."""
import csv
import json
import os
from datetime import datetime, timedelta

import config

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OLD_STATE = os.path.join(HERE, "..", "tracker_state.json")     # the old tracker's saved file


def new_state():
    return {"prices": {}, "lows": {}, "last": {}, "serpapi_used": {}, "turn": 0,
            "last_run": None, "last_run_status": None, "send_failed": False}


def check_shape(state):
    """Raise ValueError if the saved JSON doesn't look like our state."""
    def number(x):
        return isinstance(x, (int, float))

    if not isinstance(state, dict):
        raise ValueError("not a dictionary")
    full = {**new_state(), **state}
    for name in ("prices", "lows", "last", "serpapi_used"):
        if not isinstance(full[name], dict):
            raise ValueError(name)
    for name in ("lows", "last", "serpapi_used"):
        if not all(number(v) for v in full[name].values()):
            raise ValueError(name)
    for entry in full["prices"].values():
        if not (isinstance(entry, dict) and {"price", "time", "serp"} <= set(entry)
                and (entry["price"] is None or number(entry["price"]))
                and isinstance(entry["time"], str)):
            raise ValueError("price entry")
        datetime.fromisoformat(entry["time"])
    if not isinstance(full["turn"], int):
        raise ValueError("turn")
    return full


def load(folder=None, rename=True):
    """Returns (state, warning). A damaged file is set aside (unless rename=False), not fatal."""
    path = os.path.join(folder or DATA, "state.json")
    if not os.path.exists(path):
        return new_state(), None
    try:
        with open(path, encoding="utf-8") as f:
            return check_shape(json.load(f)), None
    except (ValueError, RecursionError):
        if rename:
            os.replace(path, path + ".bad")
        return new_state(), "saved prices file was damaged, started fresh"


def old_serp_usage(month):
    """SerpApi searches the old tracker already used this month, or 0."""
    try:
        with open(OLD_STATE, encoding="utf-8-sig") as f:
            return int(json.load(f)["serp_usage"][month])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return 0


def save(state, folder=None):
    folder = folder or DATA
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "state.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(path + ".tmp", path)


def remember(state, key, price, now, serp=False, via=None):
    state["prices"][key] = {"price": price, "time": now.isoformat(timespec="seconds"), "serp": serp}
    if via:
        state["prices"][key]["via"] = list(via)


def local_time(text):
    """A saved time as local time without a zone, so it can be compared with now."""
    t = datetime.fromisoformat(text)
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def drop_old(state, now):
    """Forget prices that are too old to use."""
    def fresh(entry):
        if not entry["serp"]:
            limit = timedelta(hours=config.PRICE_MAX_AGE_HOURS)
        elif entry["price"] is None:
            limit = timedelta(days=config.SERPAPI_FAIL_DAYS)
        else:
            limit = timedelta(days=config.SERPAPI_CACHE_DAYS)
        return now - local_time(entry["time"]) <= limit

    state["prices"] = {k: e for k, e in state["prices"].items() if fresh(e)}


def current_prices(state):
    return {k: e["price"] for k, e in state["prices"].items() if e["price"] is not None}


def age(state, key, now):
    """'' if the price was found in this run, otherwise how old it is, e.g. '6h'."""
    seconds = (now.replace(microsecond=0) - local_time(state["prices"][key]["time"])).total_seconds()
    if seconds <= 0:
        return ""
    hours = max(1, round(seconds / 3600))
    return f"{hours}h" if hours < 48 else f"{round(hours / 24)}d"


def add_history(rows, folder=None):
    """rows = [(time, plan, total, description)]. Returns False if the file can't be written."""
    folder = folder or DATA
    path = os.path.join(folder, "history.csv")
    try:
        os.makedirs(folder, exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            if new:
                out.writerow(["time", "plan", "total", "description"])
            out.writerows(rows)
    except OSError:                  # e.g. open in Excel: don't fail the run over history
        print("history.csv could not be written")
        return False
    return True
