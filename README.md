# Undervisited Radar: Rank the Next Roblox Breakout

Entry for the make.fun bounty "Undervisited Radar: Rank the Next Roblox
Breakout" (slug `u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4`).
A Python 3.13, stdlib-only program that reads one snapshot of Roblox game
records and ranks the games under 25,000 total visits most likely to pass
100,000 visits within the following 30 days.

## Run

The grader runs the program once per test case with only that case mounted:

```
python3 main.py            # reads /input/<id>.in, writes /output/<id>.out
```

For local testing, input and output paths can be passed explicitly:

```
python3 main.py examples/input/p01.in /tmp/p01.out
```

Runtime is a few tens of milliseconds per case (limit: 2 s). Output is
deterministic: identical bytes on every run. No network access, no
randomness, no files besides `main.py`.

## How it picks

1. **Growth projection.** For each eligible game, fit a log-linear growth
   slope over its nonzero daily visits and take the mean of the last three
   nonzero days as its current level. Project 30 days at that slope
   (daily level capped at 30x, since exponential growth cannot compound
   unchecked) and keep the game only if projected visits reach
   `100,000 - current visits`.
2. **Spike rejection.** A game whose daily visits jump more than 3x in one
   day (from a base of at least 30) is a one-day spike that fades: in the
   practice data no breakout ever jumped more than 2.5x in a day, while
   233 non-breakouts did. Games whose last three days fall off a cliff
   are rejected the same way.
3. **Age discount.** A slope fitted on 1–4 days is mostly noise, so young
   games are scaled down (0.2x for 1–2 nonzero days, 0.4x for 3–4, 0.8x
   for 5–6, 0.9x for 7–9, full weight at 10+). For established games the
   smoothness of the log-linear fit (R²) boosts the score.
4. **Staying power.** A favorites share below 0.03 halves the score; an
   average session under 8 minutes scales it by 0.7.
5. **Week gate.** The median growth slope of the established games
   (visits ≥ 25,000) reveals the week's drift — about +0.027/day in viral
   weeks, ~0 in normal weeks, ~−0.01 in quiet weeks, ~−0.023 in
   no-breakout weeks. Below −0.017/day the program outputs an empty list
   (any pick scores 0 in a no-breakout week). Otherwise it picks at most
   10 in a viral week, 5 in a normal week, and only the 2 most confident
   in a quiet week, because with 2–4 breakouts extra picks dilute the
   DCG-style score.

Games that are flat at the snapshot and only start rising afterwards are
unpredictable by construction; those are accepted as misses.

## Dev results (12 practice snapshots + example, kit checker bars)

| case | kind | score | bar 0.4 |
|------|------|-------|---------|
| ex1  | example | 1.000 (exactly `["g114"]`) | pass (needs 1.0) |
| p01  | quiet | 0.613 | pass |
| p02  | quiet | 1.000 | pass |
| p03  | quiet | 0.765 | pass |
| p04  | normal | 0.640 | pass |
| p05  | normal | 0.553 | pass |
| p06  | normal | 0.567 | pass |
| p07  | viral | 0.553 | pass |
| p08  | viral | 0.700 | pass |
| p09  | viral | 0.573 | pass |
| p10  | none | 1.000 (empty list) | pass |
| p11  | none | 1.000 (empty list) | pass |
| p12  | none | 1.000 (empty list) | pass |

Total: **100 / 100 dev points** (ex1 4 + 12 × 8). All 3 no-breakout cases
output an empty list; viral weeks are the tightest (0.55–0.70), since
several viral breakouts are new launches or flat late-risers that no
snapshot signal can identify.

## Files

- `main.py` — the whole entry (stdlib only)
- `LICENSE` — MIT
- `.makefun/owner.json` — payout wallet address
