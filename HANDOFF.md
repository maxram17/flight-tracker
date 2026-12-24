# Flight tracker handoff (for Claude Code)

## Rules for working with Max
1. It has to actually work. Run things yourself and say plainly what's verified.
2. Max never types commands. You run them; give him click steps only.
3. Short replies, one step at a time.
4. Never ask for or commit secrets: `telegram.txt`, `serpapi.txt` (gitignored).

## What runs now (v2, since Dec 23, 2026)
- Code: `v2/` (config.py has every setting and the trip dates; SPEC.md is the design).
  `run.py` = one check; `--dry-run` = search and print only; `--fake` = no network. Tests: `python -m pytest -q` in v2.
- Task Scheduler "Flight Tracker" runs `pythonw pc_run.py` at 12:30/6:30 AM/PM (wakes the PC).
  pc_run.py: git pull -> v2 check -> commits `v2/data/state.json` + `history.csv` -> push. Log: `pc_run.log`.
- GitHub Actions `tracker.yml` (every 6 h) = watchdog only: Telegram if the PC hasn't saved a run in 7 h,
  and once when it recovers. Google blocks cloud computers, so no searching there.
- One Telegram per run, quiet unless: new low, plan <= $1,000, Tokyo round trip <= $700, or a problem.
- Trip: Plan A Japan first (out Apr 3, Tokyo->Seoul Apr 14, home Apr 20 from Seoul or Tokyo);
  Plan B Seoul first (out Apr 1, Seoul->Tokyo Apr 8, home Apr 12). All +/-2 days; in Tokyo by Apr 8,
  leave >= Apr 12 (comp Apr 9-11). DEN direct or GoWild via LAX/SFO/SEA/LAS ($120 each way).
- SerpApi (free 250/month, budget 200) only prices open-jaw tickets, ~2 per run, paced over the month.
- fast-flights 3.1.0 is flaky Tokyo->Seoul: v2 tries HND-ICN, NRT-ICN, HND-GMP. One airport that keeps
  failing is skipped for the run (noted in the message) instead of aborting.
- Old tracker (combo.py, hotels, old CSVs) is in `old/`, not used.
