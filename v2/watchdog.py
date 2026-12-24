"""Runs on GitHub (not the PC): warns if the PC's price check has stopped running.

  python watchdog.py               send a Telegram if needed
  python watchdog.py --test-stale  only print the warning it would send
Standard library only. Needs TELEGRAM_TOKEN / TELEGRAM_CHAT_ID.
"""
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import notify

DATA = os.path.join(HERE, "data")
STALE_HOURS = 7
BACK = "Flight tracker: PC checks are running again."


def read(name):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def hours_since_run(now):
    """Hours since the last check, or None if there is no usable record."""
    try:
        last = datetime.fromisoformat(read("state.json")["last_run"])
        return (now - last).total_seconds() / 3600
    except (KeyError, TypeError, ValueError):
        return None


def warning(hours):
    since = "at all yet" if hours is None else f"in {int(hours)} hours"
    return (f"Flight tracker problem: the PC check hasn't run {since} (it should run every "
            "6 hours). Is the PC shut down or unplugged? Asleep is fine.")


def main(argv=None, now=None):
    argv = sys.argv[1:] if argv is None else argv
    hours = hours_since_run(now or datetime.now(timezone.utc))
    stale = hours is None or hours > STALE_HOURS
    if "--test-stale" in argv:
        print(warning(hours if stale else STALE_HOURS + 1))
        return 0
    if stale == bool(read("watchdog.json").get("alerted")):
        return 0                                  # nothing new to say
    if not notify.send(warning(hours) if stale else BACK):
        return 1                                  # try again next time
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "watchdog.json"), "w", encoding="utf-8") as f:
        json.dump({"alerted": stale}, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
