"""Flight tracker entry point.

  python run.py            one check: search, send ONE Telegram, save
  python run.py --dry-run  search and print the message, don't send or save
  python run.py --fake     made-up prices, no network, nothing sent or saved
"""
import argparse
import os
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import notify   # first, on its own, so problems loading the rest can still be reported

messaged = False   # set once this run's Telegram has gone out: never send a second one


def open_output():
    """pythonw has no console: write to data/run.log instead."""
    if sys.stdout is None or sys.stderr is None:
        os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
        path = os.path.join(HERE, "data", "run.log")
        big = os.path.exists(path) and os.path.getsize(path) > 1_000_000
        sys.stdout = sys.stderr = open(path, "w" if big else "a", encoding="utf-8", buffering=1)
    else:
        sys.stdout.reconfigure(errors="replace")


def check(state, now, searcher, serp, save_usage=lambda: None, notes=None, problems=None):
    """Search, price both plans, and update state["prices"].

    serp = function(ticket) -> (status, price), or None to skip SerpApi.
    SerpApi trouble is added to the notes and problems lists.
    Returns (results, tokyo round trip as (price, ticket key) or None).
    """
    import config
    import pricing
    import search
    import store
    import trip

    store.drop_old(state, now)

    def run_free(tickets):
        for ticket in tickets:
            price = searcher.price(ticket)
            if price:
                store.remember(state, trip.key(ticket), price, now, via=search.via.get(trip.key(ticket)))

    run_free(search.one_way_tickets(state["turn"]))
    run_free(search.round_trip_tickets(store.current_prices(state)))

    notes = [] if notes is None else notes
    problems = [] if problems is None else problems
    if serp:
        open_jaws(state, now, serp, save_usage, notes, problems)

    prices = store.current_prices(state)
    results = {plan: pricing.cheapest(plan, prices) for plan in trip.PLANS}
    return results, pricing.tokyo_round_trip(prices)


def open_jaws(state, now, serp, save_usage, notes, problems):
    """Spend this run's few SerpApi searches on open-jaw tickets."""
    import config
    import search
    import store
    import trip

    month = now.strftime("%Y-%m")
    if state["serpapi_used"].get(month, 0) >= config.SERPAPI_MONTHLY_BUDGET:
        notes.append("SerpApi monthly budget used up, two-city tickets not checked")
        return
    todo = [t for t in search.open_jaw_candidates(store.current_prices(state))
            if trip.key(t) not in state["prices"]]          # includes recent failures
    failed = 0
    for ticket in todo[:config.SERPAPI_PER_RUN]:
        used = state["serpapi_used"].get(month, 0)
        if not search.serpapi_allowed(used, now):
            break
        state["serpapi_used"][month] = used + 1
        save_usage()                                        # count it even if we crash later
        status, price = serp(ticket)
        if status in ("auth", "quota"):                     # not the ticket's fault: don't cache
            problems.append("SerpApi key was rejected" if status == "auth"
                            else "SerpApi search quota is used up")
            break
        failed += status != "ok"
        store.remember(state, trip.key(ticket), price, now, serp=True)
    if failed:
        notes.append(f"{failed} SerpApi search(es) failed, will try other dates next")


def find_problems(searcher, results):
    problems = []
    if searcher.looks_blocked():
        problems.append("Google may be blocking (searches failing on most routes)")
    if searcher.stopped:
        problems.append("search stopped after too many failures in a row")
    if len(searcher.skipped) >= 2:
        problems.append(f"skipped {', '.join(searcher.skipped)} (kept failing)")
    if searcher.ok * 2 < searcher.planned:
        problems.append(f"only {searcher.ok} of {searcher.planned} searches worked")
    problems += [f"no price for Plan {plan}" for plan, result in results.items() if not result]
    return problems


def history_rows(now, results):
    rows = []
    for plan, result in results.items():
        if not result:
            continue
        total = result["total"]
        parts = [f"{a}->{b} {d} (GoWild)" for d, a, b in result["gowild"]]
        parts += [" + ".join(f"{leg} {d} {us or ''}".strip() for leg, d, us in t) + f" ${p:,.0f}"
                  for t, p in result["tickets"]]
        rows.append((now.isoformat(sep=" ", timespec="minutes"), plan, round(total), "; ".join(parts)))
    return rows


def commit_totals(state, results):
    """Update lows and last totals. Only once Max has actually been told."""
    for plan, result in results.items():
        if result:
            total = result["total"]
            state["last"][plan] = total
            state["lows"][plan] = min(total, state["lows"].get(plan, total))


def timestamp():
    """Now, with the time-zone offset (watchdog.py runs on a UTC computer)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def main(args):
    global messaged
    import search
    import store
    import trip

    now = datetime.now()
    started = timestamp()
    live = not (args.fake or args.dry_run)
    notes, problems, warning = [], [], None
    if args.fake:
        state = store.new_state()
        searcher = search.Searcher(search.fake_price, pause=0)
        serp = lambda ticket: ("ok", search.fake_price(ticket))
    else:
        state, warning = store.load(rename=live)
        searcher = search.Searcher()
        month = now.strftime("%Y-%m")
        if month not in state["serpapi_used"]:
            state["serpapi_used"][month] = store.old_serp_usage(month)
        key = search.serpapi_key() if live else None
        serp = (lambda ticket: search.serpapi_price(ticket, key)) if key else None
        if not key:
            notes.append("two-city tickets not checked (" +
                         ("no SerpApi key)" if live else "SerpApi is off on a dry run)"))

    def save_usage():
        """Save the SerpApi count right away: the quota is really used."""
        if live:
            saved = store.load()[0]
            saved["serpapi_used"] = state["serpapi_used"]
            store.save(saved)

    results, tokyo_rt = check(state, now, searcher, serp, save_usage, notes, problems)
    problems = find_problems(searcher, results) + problems + ([warning] if warning else [])
    if state["send_failed"]:
        problems.insert(0, "last message failed to send")
    if live and not store.add_history(history_rows(now, results)):
        notes.append("history.csv not updated (is it open in Excel?)")
    if tokyo_rt:
        tokyo_rt = (tokyo_rt[0], store.age(state, tokyo_rt[1], now), trip.from_key(tokyo_rt[1]))

    def link(ticket):
        return search.link(ticket, state["prices"].get(trip.key(ticket), {}).get("via"))

    text, loud = notify.message(now, results, state, tokyo_rt, searcher, problems,
                                lambda t: store.age(state, trip.key(t), now), link, notes)
    print(text)
    print(f"[{'LOUD' if loud else 'quiet'}]")
    if not live:
        return

    # save first, then send, so a failed save can't lead to a second message
    state["turn"] += 1
    state["last_run"] = started
    state["last_run_status"] = "problem" if problems else "ok"
    store.save(state)
    messaged = True                       # from here on, never send a crash message too
    if notify.send(text, quiet=not loud):
        commit_totals(state, results)
        state["send_failed"] = False
    else:
        state["send_failed"] = True
        state["last_run_status"] = "problem"
    store.save(state)


def record_crash(send_failed):
    """Note the crash in state.json, if it can be read and written."""
    try:
        import store
        state, warning = store.load(rename=False)
        if warning:
            return
        state["last_run"] = timestamp()
        state["last_run_status"] = "crash"
        state["send_failed"] = state["send_failed"] or send_failed
        store.save(state)
    except Exception:
        traceback.print_exc()


def cli(argv=None):
    global messaged
    messaged = False
    parser = argparse.ArgumentParser(description="Japan/Korea flight price check")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="one real check (default)")
    mode.add_argument("--dry-run", action="store_true", help="search and print, don't send or save")
    mode.add_argument("--fake", action="store_true", help="made-up prices, no network")
    try:
        open_output()
    except Exception:               # e.g. run.log is locked: carry on without a log
        sys.stdout = sys.stderr = open(os.devnull, "w")
    args = parser.parse_args(argv)
    try:
        main(args)
    except Exception as error:
        traceback.print_exc()
        if not (args.fake or args.dry_run):
            record_crash(not messaged and not notify.send(notify.crash_text(error)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli())
