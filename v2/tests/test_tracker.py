import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import config
import notify
import pricing
import run
import search
import store
import trip
import watchdog

NOW = datetime(2026, 12, 23, 18, 30)


def one(leg, day, us=None):
    return ((leg, f"2027-04-{day:02d}" if day > 0 else f"2027-03-{31 + day}", us),)


def prices_for(*items):
    return {trip.key(t): p for t, p in items}


def plan_b(us="DEN", out=600, mid=150, back=600):
    return [(one("B1", 1, us), out), (one("B2", 8), mid), (one("B3", 12, us), back)]


def quick(fetch, sleep=lambda s: None):
    return search.Searcher(fetch, pause=0, sleep=sleep)


# ---- dates and comp rules ----
def test_date_windows_follow_comp_rules():
    days = {leg: [d[-5:] for d in trip.leg_dates(leg)] for leg in trip.ROUTES}
    assert days["A1"] == ["04-01", "04-02", "04-03", "04-04", "04-05"]
    assert days["A2"] == ["04-12", "04-13", "04-14", "04-15", "04-16"]
    assert days["B1"] == ["03-30", "03-31", "04-01", "04-02", "04-03"]
    assert days["B2"] == ["04-06", "04-07", "04-08"]
    assert days["B3"] == ["04-12", "04-13", "04-14"]


def test_flights_never_leave_before_arriving():
    assert trip.arrival("A1", "2027-04-03") == "2027-04-04"
    assert trip.arrival("A2", "2027-04-14") == "2027-04-14"
    for legs in trip.PLANS["A"]["ways"]:
        for days in trip.date_sets(legs):
            assert all(days[i] >= trip.arrival(legs[i - 1], days[i - 1]) for i in range(1, len(days)))
    assert any(d[2] == d[3] for d in trip.date_sets(["A1", "A2", "A4", "A5"]))


def test_ticket_kinds():
    ticket = (("A1", "2027-04-03", "LAX"), ("A5", "2027-04-20", "LAX"))
    assert trip.kind(ticket) == "round-trip"
    assert trip.kind((ticket[0], ("A5", "2027-04-20", "SFO"))) == "multi-city"


# ---- cheapest combination ----
def test_one_ways_from_denver():
    result = pricing.cheapest("B", prices_for(*plan_b()))
    assert result["total"] == 1350 and result["gowild"] == []


def test_gateway_costs_each_way():
    result = pricing.cheapest("B", prices_for(*plan_b("LAX", 400, 150, 400)))
    assert result["total"] == 400 + 150 + 400 + 240
    assert result["gowild"] == [("2027-03-31", "DEN", "LAX"), ("2027-04-12", "LAX", "DEN")]
    # a gateway that isn't enough cheaper loses to Denver
    both = prices_for(*plan_b("LAX", 500, 150, 500), *plan_b("DEN", 600, 150, 600))
    assert pricing.cheapest("B", both)["total"] == 1350


def test_us_ends_can_differ():
    items = [(one("B1", 1, "LAX"), 300), (one("B2", 8), 150), (one("B3", 12, "SFO"), 300)]
    assert pricing.cheapest("B", prices_for(*items))["total"] == 300 + 150 + 300 + 240


def test_round_trip_beats_two_one_ways_only_when_cheaper():
    out, back = one("A1", 3, "DEN")[0], one("A5", 20, "DEN")[0]
    items = [((out,), 700), ((back,), 700), (one("A2", 14), 150), (one("A4", 19), 150)]
    base = prices_for(*items)
    assert pricing.cheapest("A", base)["total"] == 1700
    cheap = {**base, trip.key((out, back)): 900}
    result = pricing.cheapest("A", cheap)
    assert result["total"] == 1200
    assert any(trip.kind(t) == "round-trip" for t, _ in result["tickets"])
    assert pricing.cheapest("A", {**base, trip.key((out, back)): 1500})["total"] == 1700
    assert pricing.tokyo_round_trip(cheap) == (900, trip.key((out, back)))


def test_open_jaw():
    jaw = (one("A1", 3, "DEN")[0], one("A3", 20, "DEN")[0])
    prices = prices_for((jaw, 950), (one("A2", 14), 150))
    result = pricing.cheapest("A", prices)
    assert result["total"] == 1100 and len(result["tickets"]) == 2
    assert pricing.cheapest("B", prices) is None


# ---- what gets searched ----
def test_search_budget_and_gateway_rotation(monkeypatch):
    tickets = search.one_way_tickets(0)
    prices = {trip.key(t): search.fake_price(t) for t in tickets}
    assert len(tickets) + len(search.round_trip_tickets(prices)) <= config.MAX_FREE_SEARCHES
    monkeypatch.setattr(config, "MAX_FREE_SEARCHES", 90)
    seen = set()
    for turn in range(4):
        few = search.one_way_tickets(turn)
        assert len(few) <= 90
        assert any(t[0][2] == "DEN" for t in few)
        seen |= {t[0][2] for t in few}
    assert set(config.GATEWAYS) <= seen


def test_serpapi_is_capped_cached_and_optional():
    state, calls = store.new_state(), []
    serp = lambda t: calls.append(t) or ("ok", 900)
    run.check(state, NOW, quick(search.fake_price), serp)
    assert len(calls) == 2 and state["serpapi_used"]["2026-12"] == 2
    assert {t[0][0] for t in calls} == {"A1", "B1"}
    state["serpapi_used"]["2026-12"] = config.SERPAPI_MONTHLY_BUDGET
    run.check(state, NOW, quick(search.fake_price), serp)
    assert len(calls) == 2
    assert run.check(store.new_state(), NOW, quick(search.fake_price), None)[0]["A"]


def test_old_prices_are_dropped_and_ages_shown():
    state = store.new_state()
    store.remember(state, "new", 1, datetime(2026, 12, 23, 12, 30))
    store.remember(state, "old", 1, datetime(2026, 12, 20, 0, 0))
    store.remember(state, "serp", 1, datetime(2026, 12, 18, 0, 0), serp=True)
    store.remember(state, "now", 1, NOW)
    store.drop_old(state, NOW)
    assert set(state["prices"]) == {"new", "serp", "now"}
    assert [store.age(state, k, NOW) for k in ("now", "new", "serp")] == ["", "6h", "6d"]


# ---- failures ----
def test_retry_once():
    answers = iter([None, 500])
    searcher = quick(lambda t: next(answers))
    assert searcher.price(one("B2", 8)) == 500
    assert (searcher.ok, searcher.planned, searcher.in_a_row) == (1, 1, 0)


def test_one_bad_airport_is_skipped_and_the_rest_carry_on():
    def fetch(ticket):
        if ticket[0][2] == "LAX":
            raise IndexError("parse")
        return 500

    searcher = quick(fetch)
    for ticket in search.one_way_tickets(0):
        searcher.price(ticket)
    assert searcher.skipped == ["LAX"] and not searcher.stopped and not searcher.looks_blocked()
    assert searcher.airports["LAX"] == [0, config.AIRPORT_SKIP_AFTER]
    lax = sum(t[0][2] == "LAX" for t in search.one_way_tickets(0))
    assert searcher.planned == len(search.one_way_tickets(0))     # skipped ones still count
    assert searcher.planned - searcher.ok == lax > config.AIRPORT_SKIP_AFTER
    assert run.find_problems(searcher, {}) == []


def test_everything_failing_waits_stops_and_says_blocking():
    waits = []

    def broken(ticket):
        raise AttributeError("'NoneType' object has no attribute 'text'")

    searcher = quick(broken, sleep=lambda s: waits.append(s) if s else None)
    for ticket in search.one_way_tickets(0):
        searcher.price(ticket)
    assert searcher.stopped and searcher.ok == 0 and waits == [60, 60, 60, 60]
    assert searcher.looks_blocked()
    assert "Google may be blocking" in run.find_problems(searcher, {})[0]


def test_success_resets_the_counter():
    good = one("B2", 7)
    searcher = quick(lambda t: 100 if t == good else None)
    for _ in range(4):
        searcher.price(one("B2", 8))
    searcher.price(good)
    assert searcher.in_a_row == 0 and not searcher.skipped


# ---- message ----
RT = (("A1", "2027-04-04", "LAX"), ("A5", "2027-04-20", "LAX"))


def make_message(results, state=None, tokyo=(827, ""), problems=(), ages=lambda t: "", skipped=()):
    searcher = search.Searcher()
    searcher.ok, searcher.planned, searcher.skipped = 158, 160, list(skipped)
    return notify.message(NOW, results, state or store.new_state(), (*tokyo, RT), searcher,
                          list(problems), ages, lambda t: "http://x")


def test_message_shape_and_quiet():
    b = pricing.cheapest("B", prices_for(*plan_b("LAX", 400, 150, 400)))
    a = pricing.cheapest("A", prices_for((one("A1", 3, "DEN"), 700), (one("A2", 14), 150),
                                         (one("A3", 20, "DEN"), 700)))
    state = {**store.new_state(), "lows": {"B": 1100}, "last": {"B": 1200}}
    text, loud = make_message({"A": a, "B": b}, state)
    assert not loud
    assert text.startswith("Japan/Korea flights - Dec 23, 6:30 PM\n")
    assert "Plan B (Seoul first): $1,190  (was $1,200)" in text
    assert "  Mar 31 DEN->LAX GoWild $120\n  Apr 1 LAX->Seoul (one-way) $400  http://x" in text
    assert "Plan B is $360 cheaper." in text
    assert "Tokyo round trip: $827 LAX<->Tokyo Apr 4-20 (buy at $700) http://x" in text
    assert "saved" not in text and "Skipped" not in text
    assert text.endswith("Searched 158/160 OK. Next check 12:30 AM.")


def test_message_problem_comes_first_with_fresh_and_saved():
    b = pricing.cheapest("B", prices_for(*plan_b()))
    text, loud = make_message({"A": None, "B": b}, problems=["no price for Plan A"],
                              ages=lambda t: "6h" if t[0][0] == "B2" else "", skipped=["LAX"],
                              tokyo=(827, "1d"))
    assert loud and text.startswith("PROBLEM: no price for Plan A.\n")
    assert "Skipped LAX this check" in text
    assert "2 ticket prices below are fresh, 1 are saved ones" in text
    assert "$150 (saved, 6h old)" in text and "$827, saved 1d old LAX<->Tokyo" in text


def test_message_loud_cases():
    b = pricing.cheapest("B", prices_for(*plan_b()))
    state = {**store.new_state(), "lows": {"B": 1400}}
    text, loud = make_message({"B": b}, state)
    assert loud and "(new low)" in text
    assert make_message({"B": b}, tokyo=(700, ""))[1]
    assert make_message({"B": {**b, "total": 1000}})[1]
    assert make_message({"B": b}, problems=["x"])[1]
    assert not make_message({"B": b})[1]


def test_split_long_messages():
    text = "\n".join("x" * 100 for _ in range(100))
    parts = notify.split(text)
    assert all(len(p) <= 3900 for p in parts) and "\n".join(parts) == text


# ---- files and the whole run ----
def test_state_saved_and_damaged_file_set_aside(tmp_path):
    state = store.new_state()
    state["turn"] = 3
    store.save(state, tmp_path)
    assert store.load(tmp_path) == (state, None)
    (tmp_path / "state.json").write_text("{oops")
    fresh, warning = store.load(tmp_path)
    assert fresh == store.new_state() and warning


def fake_live_run(tmp_path, monkeypatch):
    sent = []
    real = search.Searcher
    monkeypatch.setattr(store, "DATA", str(tmp_path))
    monkeypatch.setattr(store, "OLD_STATE", str(tmp_path / "no_old_state.json"))
    monkeypatch.setattr(search, "Searcher", lambda *a, **k: real(search.fake_price, pause=0))
    monkeypatch.setattr(search, "serpapi_key", lambda: None)
    monkeypatch.setattr(notify, "send", lambda text, quiet=False: sent.append(text) or True)
    return sent


def test_real_run_saves_and_sends_once(tmp_path, monkeypatch):
    sent = fake_live_run(tmp_path, monkeypatch)
    assert run.cli(["--once"]) == 0
    saved = json.loads((tmp_path / "state.json").read_text())
    assert saved["last_run_status"] == "ok" and saved["turn"] == 1 and set(saved["lows"]) == {"A", "B"}
    assert len((tmp_path / "history.csv").read_text().splitlines()) == 3 and len(sent) == 1


def test_crash_while_saving_still_sends_only_one(tmp_path, monkeypatch):
    sent = fake_live_run(tmp_path, monkeypatch)

    def boom(*a):
        raise OSError("disk full")

    monkeypatch.setattr(store, "add_history", boom)
    assert run.cli([]) == 1
    assert len(sent) == 1 and sent[0].startswith("Flight tracker problem: OSError")


def test_dry_run_sends_and_saves_nothing(tmp_path, monkeypatch):
    sent = fake_live_run(tmp_path, monkeypatch)
    assert run.cli(["--dry-run"]) == 0
    assert not sent and not list(tmp_path.iterdir())


def test_fake_run_touches_nothing(tmp_path, monkeypatch, capsys):
    sent = fake_live_run(tmp_path, monkeypatch)
    assert run.cli(["--fake"]) == 0
    assert not sent and not list(tmp_path.iterdir())
    assert "Plan A (Japan first): $" in capsys.readouterr().out


# ---- review fixes ----
def test_failed_serpapi_tickets_are_cached_and_others_tried():
    state, calls, notes = store.new_state(), [], []
    serp = lambda t: calls.append(t) or ("error", None)
    run.check(state, NOW, quick(search.fake_price), serp, notes=notes)
    run.check(state, NOW, quick(search.fake_price), serp)
    assert len(calls) == len(set(calls)) == 4 and "failed" in notes[0]
    later = NOW + timedelta(days=config.SERPAPI_FAIL_DAYS, hours=1)
    store.drop_old(state, later)
    assert not any(e["serp"] for e in state["prices"].values())


def test_serpapi_auth_and_quota_are_problems():
    for status in ("auth", "quota"):
        state, problems, calls = store.new_state(), [], []
        run.check(state, NOW, quick(search.fake_price),
                  lambda t: calls.append(t) or (status, None), problems=problems)
        assert len(calls) == 1 and "SerpApi" in problems[0]
        assert not any(e["serp"] for e in state["prices"].values())


def test_serpapi_usage_seeded_from_old_tracker(tmp_path, monkeypatch):
    fake_live_run(tmp_path, monkeypatch)
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"serp_usage": {datetime.now().strftime("%Y-%m"): 165}}))
    monkeypatch.setattr(store, "OLD_STATE", str(old))
    assert run.cli([]) == 0
    assert list(store.load()[0]["serpapi_used"].values()) == [165]


def test_failed_send_keeps_old_lows_and_is_reported_next_time(tmp_path, monkeypatch):
    sent = fake_live_run(tmp_path, monkeypatch)
    store.save({**store.new_state(), "lows": {"B": 99999}})
    monkeypatch.setattr(notify, "send", lambda text, quiet=False: False)
    assert run.cli([]) == 0
    state = store.load()[0]
    assert state["lows"] == {"B": 99999} and state["last"] == {} and state["send_failed"]
    monkeypatch.setattr(notify, "send", lambda text, quiet=False: sent.append(text) or True)
    assert run.cli([]) == 0
    assert sent[0].startswith("PROBLEM: last message failed to send") and "(new low)" in sent[0]
    state = store.load()[0]
    assert state["lows"]["B"] < 99999 and not state["send_failed"]


def test_send_retries_network_errors_only(monkeypatch):
    waits, calls = [], []
    monkeypatch.setattr(notify, "secrets", lambda: ("t", "c"))
    monkeypatch.setattr(notify.time, "sleep", waits.append)

    def down(*a, **k):
        calls.append(1)
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(notify.urllib.request, "urlopen", down)
    assert not notify.send("x") and len(calls) == 3 and waits == [10, 10]


def test_skipped_airports_counted_and_two_are_loud():
    searcher = quick(lambda t: None if t[0][2] in ("LAX", "SFO") else 500)
    for ticket in search.one_way_tickets(0):
        searcher.price(ticket)
    assert searcher.planned == len(search.one_way_tickets(0))
    assert any("skipped LAX, SFO" in p for p in run.find_problems(searcher, {}))


def test_blocking_noticed_after_many_successes():
    blocked = []
    searcher = quick(lambda t: None if blocked else 500)
    tickets = search.one_way_tickets(0)
    for ticket in tickets[:60]:
        searcher.price(ticket)
    blocked.append(True)
    for ticket in tickets[60:]:
        searcher.price(ticket)
    assert searcher.looks_blocked()


@pytest.mark.parametrize("text", ["null", "[]", '{"prices": {"x": {"price": 1}}}', '{"lows": []}'])
def test_wrong_shaped_state_is_set_aside(tmp_path, text):
    (tmp_path / "state.json").write_text(text)
    state, warning = store.load(tmp_path)
    assert state == store.new_state() and warning
    assert (tmp_path / "state.json.bad").exists()


def test_dry_run_leaves_damaged_state_alone(tmp_path, monkeypatch):
    fake_live_run(tmp_path, monkeypatch)
    (tmp_path / "state.json").write_text("[]")
    assert run.cli(["--dry-run"]) == 0
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]
    assert (tmp_path / "state.json").read_text() == "[]"


def test_last_run_has_offset_and_crash_is_recorded(tmp_path, monkeypatch):
    fake_live_run(tmp_path, monkeypatch)
    assert run.cli([]) == 0
    assert datetime.fromisoformat(store.load()[0]["last_run"]).utcoffset() is not None

    def boom(*a):
        raise OSError("disk full")

    monkeypatch.setattr(store, "add_history", boom)
    assert run.cli([]) == 1
    assert store.load()[0]["last_run_status"] == "crash"


def test_watchdog_alerts_once_and_reports_recovery(tmp_path, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(watchdog, "DATA", str(tmp_path))
    monkeypatch.setattr(notify, "send", lambda text, quiet=False: sent.append(text) or True)
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

    def ran(hours_ago):
        when = (now - timedelta(hours=hours_ago)).astimezone(timezone(timedelta(hours=-7)))
        (tmp_path / "state.json").write_text(json.dumps({"last_run": when.isoformat()}))

    ran(3)
    watchdog.main([], now)
    assert not sent
    ran(9)
    watchdog.main(["--test-stale"], now)
    assert not sent and "9 hours" in capsys.readouterr().out
    watchdog.main([], now)
    watchdog.main([], now)
    assert len(sent) == 1 and "hasn't run in 9 hours" in sent[0]
    ran(1)
    watchdog.main([], now)
    watchdog.main([], now)
    assert len(sent) == 2 and "running again" in sent[1]


# ---- live-test fixes ----
def test_separate_tickets_never_connect_the_same_day():
    base = [(one("A1", 3, "DEN"), 500), (one("A2", 14), 150)]
    same_day = prices_for(*base, (one("A4", 20), 100), (one("A5", 20, "DEN"), 500))
    assert pricing.cheapest("A", same_day) is None
    apart = {**same_day, trip.key(one("A4", 19)): 130}
    assert pricing.cheapest("A", apart)["total"] == 1280
    # legs on one ticket are not a connection between tickets
    legs, days = ["A2", "A4"], ["2027-04-16", "2027-04-16"]
    assert pricing.connects(legs, days, [("A2", "A4")])
    assert not pricing.connects(legs, days, [("A2",), ("A4",)])


def fake_lookup(monkeypatch, answers):
    calls = []

    def lookup(ticket, pair=None):
        calls.append(pair)
        answer = answers[pair]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(search, "lookup", lookup)
    monkeypatch.setattr(search.time, "sleep", lambda s: None)
    monkeypatch.setattr(search, "via", {})
    return calls


def test_tokyo_seoul_tries_other_airports(monkeypatch):
    hnd, nrt, gmp = search.TOKYO_SEOUL
    ticket = one("A2", 14)
    calls = fake_lookup(monkeypatch, {hnd: [638, 700], nrt: IndexError(), gmp: [300, 310, 320]})
    assert search.google_price(ticket) == 300 and calls == [hnd, nrt, gmp]
    assert search.via[trip.key(ticket)] == gmp
    calls = fake_lookup(monkeypatch, {hnd: [200, 210, 220]})
    assert search.google_price(ticket) == 200 and calls == [hnd]
    fake_lookup(monkeypatch, {p: IndexError() for p in search.TOKYO_SEOUL})
    searcher = quick(search.google_price)
    assert searcher.price(ticket) is None and (searcher.planned, searcher.in_a_row) == (1, 1)
    assert search.link(ticket, list(gmp)) != search.link(ticket)


def test_lines_are_in_trip_order():
    result = {"gowild": [("2027-04-20", "LAX", "DEN"), ("2027-04-02", "DEN", "LAX")],
              "tickets": [(one("A4", 20), 100), (one("A1", 3, "LAX"), 500)]}
    lines = notify.plan_lines(result, lambda t: "", lambda t: "", 120)
    assert [line.split()[2] for line in lines] == ["DEN->LAX", "LAX->Tokyo", "Seoul->Tokyo", "LAX->DEN"]


@pytest.mark.parametrize("code, sends", [(None, 1), (400, 2)])
def test_send_uses_short_links_and_falls_back_to_plain(monkeypatch, code, sends):
    bodies = []

    def urlopen(request, timeout):
        bodies.append(json.loads(request.data))
        if code and "parse_mode" in bodies[-1]:
            raise urllib.error.HTTPError("u", code, "bad", {}, None)
        return type("Reply", (), {"close": lambda self: None})()

    monkeypatch.setattr(notify, "secrets", lambda: ("t", "c"))
    monkeypatch.setattr(notify.urllib.request, "urlopen", urlopen)
    text = "A<->B & more  https://x.test/?a=1&b=2"
    assert notify.send(text) and len(bodies) == sends
    assert bodies[0]["text"] == 'A&lt;-&gt;B &amp; more  <a href="https://x.test/?a=1&amp;b=2">link</a>'
    if code:
        assert bodies[1]["text"] == text and "parse_mode" not in bodies[1]


def test_zoned_price_times_and_deeply_nested_state(tmp_path):
    state = store.new_state()
    state["prices"]["x"] = {"price": 1, "time": NOW.astimezone().isoformat(), "serp": False}
    store.drop_old(state, NOW)
    assert "x" in state["prices"] and store.age(state, "x", NOW) == ""
    (tmp_path / "state.json").write_text("[" * 100000)
    assert store.load(tmp_path)[1] and (tmp_path / "state.json.bad").exists()
