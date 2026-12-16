# Registration — pro systems queue (Dec 15, 2026)

Approved by Peter Dec 15 21:53 ET ("Do them all"). Rules below are frozen BEFORE any data is
looked at. Any change after this commit is an amendment, dated, and flagged as data-influenced.

## Common rules (all tests)
- ROI decides; economic CLV (vs Pinnacle no-vig close, after fees) reported as the measuring stick.
- Discovery = 2025-26 season. Validation = 2026-10-22 onward, run ONCE after rules are frozen.
- Walk-forward: any threshold chosen from data is chosen on earlier data only.
- Report per test: record, ROI, 1st/2nd half, econ CLV, distinct games (one bet per game-direction
  figure beside every headline), plays/week, pre-game only, Holm-corrected bar across all cells.
- No favorites shorter than -150. Every trigger computable at bet time (first tick to cross, never a
  window's last value). Bet price = an executable price at trigger time + 1 min, after real fees.
- One job at a time. Protect the 1M credit reserve and the live feed. Save to R2 every 15 min.
- Order: 1, 6, 8, 9, 10, 5, 3.

## 1. Kalshi favorite-longshot / maker vs taker  (0 credits)
Per league x price bucket (5c): settled win rate vs price; taker return after taker fee; maker
return after maker fee (0.0175*p*(1-p)) on the opposite side of each trade. Edge cell = maker or
taker return > 0 in discovery AND both halves > 0; then validation.

## 6. Fade exchange over-reaction  (0 credits)
Trigger: Kalshi last price moves >= 5c within 15 min (first bucket to cross) while Pinnacle no-vig
fair moves < 1.5pp over the same window (nearest snapshot at or before trigger). Bet the side the
exchange moved AWAY from, at Kalshi price +1 min, taker. Pre-game, ML only.

## 8. NBA fatigue  (0 credits)
Spot: home team on 2nd night of a back-to-back, visitor with >= 1 day rest. Bet visitor ATS at
Pinnacle close. Sub-cell (reported, not separately chosen): home team travelled east into the game.

## 9. CBB big favorites  (0 credits)
Pinnacle closing spread buckets: -15 to -19.5, -20 or more. Bet favorite ATS at close. Also report
the dog side (pass needs one side > 0 in both halves and validation).

## 10. CBB big line moves  (0 credits)
Pinnacle spread moved >= 3 points open -> first snapshot >= 3h before start. Bet the side it moved
to at that snapshot's price (not the close). Buckets 3-4.5, 5+.

## 5. Pinnacle limits / market maturity  (0 credits)
Pinnacle move >= 2pp no-vig in the >24h-before-start window (first tick to cross). Bet the moved-to
side at the best of Novig/Kalshi/Hard Rock available at trigger + 1 min. Pass = ROI > 0 at the
executable price, not at Pinnacle.

## 3. News lag  (est. ~100K credits; run last, abort if 1/5/6 show nothing)
Pinnacle no-vig move >= 3pp within 10 min in the final 3h before start (proxy for news). Measure
minutes until Hard Rock / Novig / Kalshi move half the distance; bet the lagging book at its stale
price if still available at trigger + 1 min. Report lag distribution and ROI.

## Amendment A1 (Dec 16, before any #9/#10/#1 result was seen) - data windows
- #9 / #10: no NCAAB spreads are stored for 2025-26. DISCOVERY = 2024-25 (Pinnacle 10-min history, Nov 15 - Apr 7),
  VALIDATION = 2026-10-23 .. 2026-12-14. #10 bets at Pinnacle's price at the trigger snapshot and, separately, at the best
  retail price on the same number when posted.
- #1: priced on the money-research 15-min Kalshi buckets (bucket last price), pre-game only; cells with |edge| < 1.5c a
  contract are flagged as needing an exact per-trade re-pull before belief. Cells split by market family (ML / spread+total).
