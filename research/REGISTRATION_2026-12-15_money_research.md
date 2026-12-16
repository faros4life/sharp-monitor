# Pre-registration: exchange money / Hard Rock lag research (Dec 15, 2026)
Written BEFORE any data for these tests is downloaded or read. Approved scope: Peter, Dec 15 09:45 ET
(2025-26 validation season approved, 450-650K Odds API credits). Research only: no production change.

## Stage 0 - data completeness (no outcomes read)
- Kalshi executed trades (taker side, size, price, time) per league/market for 2025-26 and Oct 22-Dec 14 2026: coverage by week.
- Odds API snapshot coverage for Pinnacle + Hard Rock at signal times; snapshot age; suspended/missing markets.
- Any league/market whose 2025-26 Kalshi coverage is < 50 games/side is labelled THIN and validated on 2026 forward only.

## Periods
- DISCOVERY + WALK-FORWARD: 2025-26 season (Kalshi game markets, all available leagues).
- INDEPENDENT VALIDATION: Oct 22 - Dec 14 2026, read once per registered rule (Kalshi trades were never used to pick rules).

## Definitions
- Executed money: Kalshi trades, dollars = contracts x price paid, credited to the TAKER's side. Displayed money (resting bids,
  Novig/ProphetX/Polymarket depth) is reported separately and labelled "displayed".
- Burst: taker dollars on one side of one market in a rolling 15-minute window.
- Qualifying occurrence: burst >= rolling 80th percentile of EARLIER bursts, same league + market type (min 200 earlier bursts).
  Extreme tiers registered separately: 90th, 95th.
- Independent occurrence: a qualifying burst starting >= 60 min after the previous one on the same side.
- Days: ET calendar date AND elapsed hours (both reported).
- Side map: "Team wins" yes = team ML; "Team wins by over X" yes = team -X; "Over X" yes = over.
- Bet price: (a) best executable exchange price after fees at the snapshot at/before the occurrence (<= 10 min old);
  (b) Hard Rock price at that snapshot. Also the NEXT snapshot price ("first subsequent quote") and how often the
  opportunity is gone. No resting-bid fills assumed.
- Pinnacle fair: no-vig at the same snapshot, same line. Economic CLV: after-fee entry vs Pinnacle same-line no-vig close.
  Missing CLV = unknown, never zero.
- Moneylines bet only at -150 or longer. Spreads from ML money use Hard Rock/exchange main line at the bet moment.
- Hard Rock lag tiers (same line only): HR >= Pinnacle fair; HR >= fair +2%. "Stale": Pinnacle moved >= 0.5 pt or >= 2pp
  in the last 30 min and Hard Rock has not.
- Pinnacle confirmation: Pinnacle moves toward the money side >= 0.5 pt or >= 2pp no-vig after the occurrence; the bet is
  placed AT the confirmation snapshot, never at the earlier price.
- Opposing money: a qualifying occurrence on the other side of the same market before the bet.

## Registered hypotheses (only these; each with groups A-G where marked)
H1 Repeat executed money across days: bet at the 1st / 2nd / 3rd / 4th+ occurrence; cells by distinct days (1,2,3,4+) and gap
   (<15m excluded by definition, 1-6h, 6-24h, 24-48h, 48-72h, >72h).
H2 ML money -> bet the spread (and spread money -> ML at -150 or longer), same team, at the occurrence.
H3 Multi-exchange: Kalshi executed occurrence + Novig/ProphetX displayed alert on the same side (labelled displayed),
   1 vs 2 vs 3 venues; order exploratory only.
H4 Repeat money (2+ occurrences) + Hard Rock lag, bet at Hard Rock.
H5 Money -> Pinnacle confirms -> Hard Rock still >= fair: bet Hard Rock at confirmation.
H6 Money returning while the price got worse (2nd occurrence at a worse price than the 1st).
H7 Accumulation: one big occurrence vs several smaller ones summing to the same; rising vs falling size; final-24h / final-6h share.
H8 Tennis ML executed money (Kalshi), bet ML -150 or longer and Kalshi set spread; exchange prices only (no Hard Rock).
H9 Opposing money as an exclusion filter applied to H1-H5.
Groups for H4/H5: A money alone, B Hard Rock lag alone (matched control: same league/market/time-to-start, no money),
C A+B, D money+Pinnacle, E D+B, F repeat+B, G multi-day+Pinnacle+B.
Money-size curve: quintiles + top 10% + top 5%, per league/market/exchange, with dollar thresholds.
Entry timing: >3d, 2-3d, 1-2d, 12-24h, 6-12h, 1-6h, final hour.

## Unit of analysis and statistics
- One bet per game x selection x entry policy; distinct games reported; game-clustered bootstrap 95% CI.
- Holm correction over every registered cell actually computed (count reported).
- Walk-forward: weekly, each week bets only cells positive on all EARLIER weeks with >= 40 earlier games.
- Sensitivity: remove the 3 biggest winners; no single league/day/exchange may carry the result.
- Scorecard: rules, alerts, distinct games, distinct days, W-L-P, units, after-fee ROI, halves, last 50, walk-forward ROI,
  validation ROI, econ CLV (+halves, coverage), market-movement CLV, max drawdown, longest losing streak, 95% CI,
  adjusted p, plays/week, execution rate, capacity at $100/$300/$500/$1,000 (simulation only).

## Classification (ROI decides; CLV is the measuring stick)
LIVE CANDIDATE - PENDING APPROVAL only if: >= 100 distinct games, positive ROI in both halves, positive walk-forward ROI,
positive independent-validation ROI, positive econ CLV, survives Holm, executable at Hard Rock/exchange now.
Otherwise PAPER TEST / WATCH / REJECT. Muse reproduces any live candidate. Nothing is activated without Peter.

## Not repeated (already failed): BM1 core expansion, alt lines, Board spread/total walk-forward, HR1 bands and HR1
walk-forward, Pinnacle reversal, MLB stale totals, tennis stale ML, CBB ML->spread on Board alerts, NBA/CBB 12K.

## Amendment 1 (Dec 15 09:50 ET, still before any data read) - items from the 09:41 review not yet listed
- Period roles, stated plainly: 2025-26 is DISCOVERY + WALK-FORWARD; Oct 22-Dec 14 2026 is the INDEPENDENT VALIDATION.
  Reason: the 2026 alerts/depth were used for 12K v3, the Board walk-forward and the NHL paper rule, but Kalshi EXECUTED
  trades in 2026 have never been used to choose any rule, so the 2026 trade-based tests are untouched. Any 2026 rule that
  leans on displayed depth (H3) is labelled "validation influenced" and capped at PAPER TEST.
- H8 tennis adds GAME spread where Odds API history exists (2025 Wimbledon/US Open spreads already in R2), exchange prices only.
- H10 Lead/follow: for every qualifying executed occurrence, minutes until Pinnacle moves >= 0.5 pt / 2pp toward it, and
  share of occurrences that come AFTER Pinnacle already moved (descriptive; not a betting rule on its own).
- Novig executed trades exist only from Dec 11 2026: exploratory, reported separately, never used to choose rules.
- Credits approved: 450-650K (Peter 09:45). Spend tracked per stage; 1M reserve floor enforced by oddsapi_hist.

## Amendment 2 (Dec 15 21:40 ET, before any corrected analysis output exists) - Peter 21:37: "Money that appears top 1/3 3 days in a row, tennis and all leagues"
H11: executed Kalshi moneyline money. Qualifying ET day = at least one 15-min burst at/above the rolling 2/3 rank of EARLIER
bursts in the same league + market family (>= 200 earlier). Bet at the first qualifying burst of the 3rd CONSECUTIVE qualifying
day; also reported: 2 days in a row, 3+ days not consecutive. Kalshi's own traded price after the taker fee, -150 or longer,
graded on Kalshi settlement, econ CLV vs Pinnacle close where available. 36 cells (3 rules x 6 leagues x 2 periods), Holm k=36.
Tennis: no match start exists, so a conservative cutoff (market expiry - 8h) is used and labelled; tennis stays out of H1-H10.
Also fixed before running (Dec 15 21:05): real game start from Odds API events (Kalshi 'start' = market expiry let in-game
money count as pre-game - the first analysis run is VOID), 2026 team labels.
