"""The Telegram message: how it looks and how it is sent."""
import html
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
LIMIT = 3900
RETRIES, RETRY_WAIT = 2, 10      # extra send attempts on network errors, seconds apart


def money(x):
    return f"${x:,.0f}"


def day(d):
    d = datetime.fromisoformat(d) if isinstance(d, str) else d
    return f"{d:%b} {d.day}"


def clock(t):
    return f"{t:%I:%M %p}".lstrip("0")


def next_check(now, times):
    for extra in (0, 1):
        for hhmm in sorted(times):
            hour, minute = map(int, hhmm.split(":"))
            t = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=extra)
            if t > now:
                return clock(t)


def ticket_line(ticket, price, age, link):
    import trip
    leg, d1, us1 = ticket[0]
    a, b = trip.places(leg, us1)
    text = f"{day(d1)} {a}->{b}"
    if len(ticket) == 2:
        other, d2, us2 = ticket[1]
        if trip.kind(ticket) == "round-trip":
            text += f", back {day(d2)} (round trip)"
        else:
            c, d = trip.places(other, us2)
            text += f", {day(d2)} {c}->{d} (one ticket)"
    else:
        text += " (one-way)"
    text += f" {money(price)}"
    if age:
        text += f" (saved, {age} old)"
    return text + (f"  {link}" if link else "")


def plan_lines(result, ages, links, gowild_cost):
    """In trip order: GoWild out, the tickets by first flight, GoWild home last."""
    import config
    out, home = [], []
    for d, a, b in sorted(result["gowild"]):
        (out if a == config.HOME else home).append(f"{day(d)} {a}->{b} GoWild {money(gowild_cost)}")
    tickets = sorted(result["tickets"], key=lambda t: t[0][0][0])       # leg names are in order
    middle = [ticket_line(t, price, ages(t), links(t)) for t, price in tickets]
    return ["  " + text for text in out + middle + home]


def round_trip_line(price, age, ticket, link, target):
    import trip
    (leg, first, us), (_, last, _) = ticket
    a, b = trip.places(leg, us)
    first, last = datetime.fromisoformat(first), datetime.fromisoformat(last)
    until = str(last.day) if first.month == last.month else day(last)
    saved = f", saved {age} old" if age else ""
    return (f"Tokyo round trip: {money(price)}{saved} {a}<->{b} {day(first)}-{until} "
            f"(buy at {money(target)}) {link}").rstrip()


def message(now, results, state, tokyo_rt, searcher, problems, ages, links, notes=()):
    """The one message of a run. Returns (text, loud).

    results = {"A": result or None, "B": ...}. state holds the all-time lows and last totals
    from BEFORE this run. tokyo_rt = (price, age, ticket) or None. ages(ticket) = "" if fresh.
    """
    import config
    import trip
    loud = bool(problems)
    lines = [f"PROBLEM: {'; '.join(problems)}."] if problems else []
    lines.append(f"Japan/Korea flights - {day(now)}, {clock(now)}")
    if searcher.skipped:
        lines.append(f"Skipped {', '.join(searcher.skipped)} this check (kept failing). "
                     "The others were searched.")
    lines += [f"Note: {note}." for note in notes]
    used = [ages(t) for r in results.values() if r for t, _ in r["tickets"]]
    reused = sum(bool(a) for a in used)
    if used and (problems or searcher.skipped or reused):
        lines.append(f"{len(used) - reused} ticket prices below are fresh, {reused} are saved ones "
                     "(age shown).")
    for plan, result in results.items():
        name = f"Plan {plan} ({trip.PLANS[plan]['name']})"
        if not result:
            lines.append(f"{name}: no price")
            continue
        total, low, last = result["total"], state["lows"].get(plan), state["last"].get(plan)
        note = ""
        if low is not None and round(total) < round(low):
            note, loud = "  (new low)", True
        elif last is not None and round(last) != round(total):
            note = f"  (was {money(last)})"
        if total <= config.TARGET:
            note, loud = note + "  UNDER TARGET", True
        lines.append(f"{name}: {money(total)}{note}")
        lines += plan_lines(result, ages, links, config.GOWILD_EACH_WAY)
    a, b = results.get("A"), results.get("B")
    if a and b:
        gap = round(a["total"]) - round(b["total"])
        cheaper = "B" if gap > 0 else "A"
        lines.append(f"Plan {cheaper} is {money(abs(gap))} cheaper." if gap else "Both plans cost the same.")
    if tokyo_rt is not None:
        price, age, ticket = tokyo_rt
        lines.append(round_trip_line(price, age, ticket, links(ticket), config.TOKYO_RT_TARGET))
        loud = loud or price <= config.TOKYO_RT_TARGET
    lines.append(f"Searched {searcher.ok}/{searcher.planned} OK. "
                 f"Next check {next_check(now, config.CHECK_TIMES)}.")
    return "\n".join(lines), loud


def split(text, limit=LIMIT):
    """Cut a long message at line breaks."""
    parts = []
    for line in text.split("\n"):
        while True:
            piece, line = line[:limit], line[limit:]
            if parts and len(parts[-1]) + 1 + len(piece) <= limit:
                parts[-1] += "\n" + piece
            else:
                parts.append(piece)
            if not line:
                break
    return parts


def secrets():
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat:
        return token, chat
    path = os.path.join(HERE, "telegram.txt")
    if not os.path.exists(path):
        path = os.path.join(HERE, "..", "telegram.txt")     # the old tracker's file
    with open(path, encoding="utf-8-sig") as f:
        token, chat = f.read().split()[:2]
    return token, chat


def post(request):
    """One Telegram request, retried if the network is the problem."""
    for attempt in range(RETRIES + 1):
        try:
            urllib.request.urlopen(request, timeout=30).close()
            return
        except (OSError, http.client.HTTPException) as e:
            refused = isinstance(e, urllib.error.HTTPError) and e.code < 500
            if refused or attempt == RETRIES:
                raise
            time.sleep(RETRY_WAIT)


def to_html(text):
    """Escape the text and turn every address into a short "link"."""
    pieces = re.split(r"(https?://\S+)", text)         # odd pieces are the addresses
    return "".join(f'<a href="{html.escape(p)}">link</a>' if i % 2 else html.escape(p, quote=False)
                   for i, p in enumerate(pieces))


def send(text, quiet=False):
    """Returns True if Telegram accepted it."""
    try:
        token, chat = secrets()
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        for part in split(text):
            message = {"chat_id": chat, "disable_web_page_preview": True, "disable_notification": quiet}

            def deliver(**content):
                body = json.dumps({**message, **content}).encode("utf-8")
                post(urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}))

            try:
                deliver(text=to_html(part), parse_mode="HTML")
            except urllib.error.HTTPError as e:
                if e.code != 400:
                    raise
                deliver(text=part)                  # Telegram didn't like the HTML: send plain
        print("Telegram sent.")
        return True
    except Exception as e:                  # never print the URL: it holds the token
        print(f"Telegram FAILED ({type(e).__name__}). Check telegram.txt")
        return False


def crash_text(error):
    detail = re.sub(r"[\w:-]{30,}", "***", str(error))[:300]      # hide anything key-like
    return f"Flight tracker problem: {type(error).__name__}: {detail}"
