# Registration - rotation system (Dec 16, 2026, frozen before any result)

Peter, Dec 16 09:43-09:50 ET: "LOOK FOR TREND FORWARD ... LIKE STOCK SYSTEM ... WE PLAY TILL IT DOESNT WORK" and the
locked spec he sent ("GO. Lock down the rotation research before running it"). The test is of the RE-PICKING METHOD.
A first run of an earlier 18-design draft was cancelled UNREAD and replaced by this spec.

- Pool (phase 1): the 480 registered money-research rules (research_money.py cells), graded bets at executable after-fee
  prices. Phase 2 (separate run): live-lane alert records.
- 30 designs: re-pick every 1 / 2 / 4 weeks x lookback rolling 4 / 8 / 12 active weeks or rolling 25 / 50 distinct games
  x selection ROI > 0, or ROI > 0 AND economic CLV > 0 (>= 10 measured bets). Week lookbacks need >= 20 games.
- A bet is "known" 6h after placement; a re-pick uses only known bets. Picked rules are played blind to the next re-pick.
  Periods with zero qualifying rules are allowed. One bet per game + market + side however many picked rules hold it.
- Locked choice: best 2025-26 ROI among the 30 (Holm bar shown for k=30); PASS only if that same design is positive on
  2026, read once. All 30 shown with turnover and rules picked.
- Early exit tested separately on the chosen design: skip a rule's bet the day its last 25 known games are negative.
- Baselines on 2026: keep the same rules (positive all 2025-26 with both halves) and every rule always on.
- Report: ROI, max drawdown, turnover, both halves, economic CLV, per league, and what it would pick today. No production change.

## Amendment R1 (Dec 16 09:57 ET, Peter, before any rotation result was read) - HYBRID, kept separate
Monday re-pick (weekly). Eligible only with >= 50 distinct known games inside the last 12 calendar weeks (fewer =
ineligible, still tracked on paper); picked when ROI > 0 over those last 50 games. Daily monitoring: a picked rule's
bet is skipped the day its last 25 known games are negative. One bet per game + market + side. Run on 2025-26 and on
2026 (a SECOND look at 2026 - labelled not clean). The clean verdict for both the 30-design winner and the hybrid is
FORWARD paper tracking under these locked rules.

## Amendment R2 (Dec 16 10:12 ET, Peter "GO on Phase 2", before any phase-2 result) - live lane families
Pool = every lane/trigger record the weekly review grades (last50_report rows, alert basis at the alert price after
fees), live, paused and failed alike. Same locked HYBRID and W30 rules; ALL-ON baseline. Known 6h after placement; one
bet per play key across lanes (cross-lane keys of different feeds may not match - stated limit). Live-fill records shown
apart, never rotated. Forward paper from Monday 2026-12-21: each Monday's picks are written to rotation/forward/ before
the week is played (workflow rotation-lanes.yml).
