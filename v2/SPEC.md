# Flight tracker v2: spec (Japan and Korea trip, spring 2027)

Replaces `../combo.py` (1,173 lines, too clunky). Use `../combo.py` only as a reference for
how fast-flights 3.1.0, SerpApi and Telegram are called (functions `ff_search`, `serp_get`,
`serp_ticket`, `send`, `code`, `PLACES`). Do NOT edit or delete anything outside `v2/`.

## Goal
Every 6 hours, on Max's Windows PC, find the cheapest way to fly each trip plan from Denver,
and send ONE short Telegram message. Flights only (no hotels).

## The trip (one traveller, prices per person, economy)
Each flight has a planned date and searches +/- FLEX_DAYS (2) around it, clipped by the
comp rules: the climbing comp in Tokyo is Apr 9-11, 2027, so be IN Tokyo by Apr 8
and leave Tokyo no earlier than Apr 12. US -> Asia flights land the next day.

Plan A, Japan first (out ~Apr 3, home ~Apr 20):
- A1 US -> Tokyo, Apr 3 (must depart <= Apr 7)
- A2 Tokyo -> Seoul, Apr 14 (>= Apr 12)
- home from Seoul: A3 Seoul -> US, Apr 20
- OR home from Tokyo: A4 Seoul -> Tokyo, Apr 19, then A5 Tokyo -> US, Apr 20 (A4 date <= A5 date)

Plan B, Seoul first (out ~Apr 1, home ~Apr 12-13):
- B1 US -> Seoul, Apr 1
- B2 Seoul -> Tokyo, Apr 8 (<= Apr 8)
- B3 Tokyo -> US, Apr 12 (>= Apr 12)

Within a trip, each flight's date must be >= the previous flight's arrival date
(US -> Asia arrives date+1; everything else arrives the same day).

"US" means Denver (DEN) directly, or a Frontier GoWild gateway: LAX, SFO, SEA, LAS.
Gateway cost: $120 each way (GOWILD_EACH_WAY). Outbound: fly DEN -> gateway the day before
the international flight. Return: gateway -> DEN the same day. Hotel cost in gateways: $0.
The US end of the outbound and return may differ (e.g. out of LAX, home into SFO).

## Ticket shapes to price
- One-ways for every flight (free, fast-flights).
- Round trips where a plan goes out and back between the same two places:
  US <-> Tokyo (A1 + A5), Tokyo <-> Seoul (A2 + A4). Same US end both ways.
- One ticket, two or three flights (open-jaw / multi-city, SerpApi only, limited budget):
  Plan A: A1 + A3 (into Tokyo, home from Seoul). Plan B: B1 + B3 (into Seoul, home from Tokyo).
  Price only the few cheapest-looking date pairs (guided by one-way prices).
- A trip's price = cheapest way to cover its flights with these tickets, + GoWild legs.

## Search budget and reliability
- fast-flights scrapes Google from Max's home PC. Google blocks cloud computers, so the
  price search only runs on the PC. Keep free searches per run <= ~160 (config
  MAX_FREE_SEARCHES). Rotate gateways if needed: DEN every run + some gateways per run;
  unsearched tickets use the last saved price if it is <= 2 days old (PRICE_MAX_AGE_HOURS=48).
- Pause FF_PAUSE seconds between searches (env var, default 3 on the PC).
- A failed search is retried once. Do NOT give up the whole run after a few failures:
  after 5 failures in a row, wait 60 s and carry on; stop only if 25 fail in a row.
- Round trips: price only the most promising date pairs (cheapest one-way days), not every pair.
- SerpApi: key from env SERPAPI_KEY or `serpapi.txt`. Free plan = 250 searches a month.
  Track usage per calendar month in state; default budget 200/month for the PC
  (SERPAPI_MONTHLY_BUDGET). Spread it: at most ~2 SerpApi searches per run. Cache results
  for up to 7 days. If the key is missing or the budget is used up, carry on without it.
- Never crash silently: any unhandled error sends a loud Telegram "Flight tracker problem: ..."

## Telegram message (one per run, short, plain text)
Secrets: env TELEGRAM_TOKEN / TELEGRAM_CHAT_ID, else `telegram.txt` (token line 1, chat id line 2).
Example shape:
```
Japan/Korea flights - Dec 23, 6:30 PM
Plan A (Japan first): $1,332  (was $1,350)
  Apr 3 DEN->LAX GoWild $120
  Apr 4 LAX->Tokyo, back Apr 20 (round trip) $827  <link>
  Apr 14 Tokyo->Seoul, back Apr 19 (round trip) $265  <link>
  Apr 20 LAX->DEN GoWild $120
Plan B (Seoul first): $1,250  (new low)
  ...
Plan B is $82 cheaper.
Tokyo round-trip ticket: $827 (buy at $700)
Searched 158/160 OK. Next check 12:30 AM.
```
- Links: a Google Flights search link per ticket (see `ticket_link` in combo.py).
- Sound (loud) only when: a plan hits a new all-time low, a plan total <= TARGET ($1,000),
  the Tokyo round trip <= TOKYO_RT_TARGET ($700), or there is a problem. Otherwise quiet
  (disable_notification). Max reads silence as "broken", so a quiet message every run.
- Problems (loud): fewer than 50% of searches worked, no price for a plan, crash.
- Messages over 3,900 chars are split at line breaks.

## Files (keep it small)
- `config.py`: every setting above, with plain-English comments. Dates in one place.
- A few small modules (e.g. `trip.py` dates/legs, `search.py` fast-flights + SerpApi,
  `pricing.py` cheapest combination, `notify.py` Telegram/message, `run.py` entry point).
  Aim for well under 800 lines total, excluding tests.
- `data/history.csv`: one row per run per plan: time, plan, total, short description.
- `data/state.json`: small. Last prices per ticket (with time), all-time lows per plan,
  SerpApi usage per month, last run time + status. Write atomically (temp file + replace).
- `run.py --once` (default): one check. `run.py --dry-run`: search and print the message,
  don't send Telegram or save state. `run.py --fake`: fake prices, no network (for tests).
- `tests/` with pytest: date windows and comp rules, cheapest-combination logic (including
  round trip vs two one-ways, gateway costs, open-jaw), message format, the failure counter.
  Use fake prices only; tests must not touch the network.

## Out of scope (Claude does these after testing, not the subagents)
Switching Task Scheduler / pc_run.py / the GitHub workflow over to v2, moving old files.
