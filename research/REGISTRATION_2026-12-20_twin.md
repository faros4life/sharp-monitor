# Pre-registration: TWIN MONEY validation and diagnostics (Dec 20, 2026, 12:40 ET)

Written before any of the analyses below were run. Research only: no threshold optimization, no paid data,
no production changes. Every population that qualifies is reported, including negative ones.

## H1 - PRIMARY, LOCKED (unchanged from the live TWIN rule)
NFL, pregame. Resting-depth NEW money >= $50K on one exchange and >= $25K on a second, same side
(twin_money.completions). First TWIN per game. First money on the side 12-24h before kickoff.
Bet at the completing alert's price, 1u flat. Graded by the monitor's grader / Kalshi settlement.
Reported as signalled AND with moneyline signals played as the team's Kalshi spread (research_twin_spread.py).
This-season status: found by looking at the data (54 bets, +12.3% +/- 9.0 as signalled). It is NOT evidence until
it holds on data not used to find it.

## Incremental-value test (the most important comparison)
Does the SECOND exchange add profit? Comparison population: SINGLE-exchange signals = sides that reached >= $50K
new money on one exchange and never had >= $25K on any other exchange pregame. Bet at the alert that reached $50K.
First per game. Matched on league (NFL), market (moneyline/spread/total), price band and lead band (below).
Report TWIN ROI, single ROI per cell, and single ROI re-weighted to TWIN's cell mix. Both groups priced the same
way, so the comparison is like-for-like even where the price convention is approximate.

## Diagnostic breakdowns (diagnostics only - not new rules, not selectable)
1. Market: moneyline / spread / total.
2. Price band (signal price): -300 and shorter / -299 to -150 / -149 to +100 / plus money.
3. Lead band (first money on side to kickoff): 0-4h, 4-12h, 12-24h, 24-48h, 48h+.
4. Pinnacle timing: money arriving BEFORE Pinnacle moves toward the side (no move >= 0.5 pt or 2pp in the
   6h before the signal) vs AFTER (Pinnacle already moved that way). Pinnacle from R2 history already downloaded;
   where history is missing the bet is "unknown", never assumed.
5. Obtainability: is the signal price still available (same or better) 1 min, 10 min and 60 min later.

## Independence caveat
Two exchanges are NOT assumed to be two bettors. One participant may execute across venues. Results are read as
"money visible on two venues", not "two sharps agree".

## H2 - Peter's hypothesis (secondary, definitions fixed here, not tuned)
Large, sustained, one-sided EXECUTED money across multiple exchanges before Pinnacle adjusts.
- Executed taker notional, same side, inside a rolling 6h window: >= $50K on one exchange and >= $25K on a second.
- One-sided: that side is >= 70% of the market's executed notional in the window.
- Sustained: the qualifying side's prints fall in >= 2 distinct clock hours of the window.
- Before Pinnacle adjusts: Pinnacle has not moved >= 0.5 pt / 2pp toward the side in the 6h before the signal.
- First per game, pregame, bet at the first obtainable after-fee price after the signal.
Data: Kalshi tape (taker_side confirmed) + Novig public daily trade files (taker direction UNCONFIRMED - flagged).
Validation season: 2025-26 NFL, if both venues' records exist for it. If Novig does not cover it, H2 cannot be
validated and that is reported as such - no weaker substitute is run.

## Decision
ROI decides; CLV and Pinnacle timing are the measuring stick. Pass = positive after-fee ROI on the untouched season
at one bet per game, with SE shown. Everything stays paper. Live is Peter's decision.
