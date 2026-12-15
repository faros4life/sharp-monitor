# VERDICTS

Official weekly review, 2026-12-15 11:23 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification with Peter's Dec 9 amendment - ROI decides, economic CLV is reported three ways (vs Pinnacle's close, venue-adjusted, vs the exchange's close) and blocks nothing (verdict_core.py).

```
VERDICTS - approved Nov 29 specification, Dec 9 amendment: ROI decides (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | economic CLV vs Pinnacle close % (n cert, leg) / venue-adjusted economic CLV / economic CLV vs the exchange's own close % (n) | halves | flags | family
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 45 | +0.154 [-0.109, +0.416] | [-0.167, +0.474] (m=3) | -2.48 (30, OPEN) / +1.23 / +4.31 (36) | FLAG | HALVES | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 113 | +0.081 [-0.100, +0.261] | [-0.139, +0.301] (m=3) | -2.83 (79, BLOCK) / -0.94 / +1.92 (113) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 156 | +0.010 [-0.118, +0.137] | [-0.146, +0.166] (m=3) | -2.92 (95, BLOCK) / -1.02 / -1.58 (156) | PASS | INVESTIGATE | board
  UNPROVEN | alert | DOG BAND (reg 12) | 17 | +0.018 [-0.699, +0.734] | [-0.895, +0.930] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 57 | -0.013 [-0.260, +0.234] | [-0.337, +0.311] (m=5) | -0.97 (25, OPEN) / +0.93 / - (0) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - CURRENT RULE (bets from 2026-12-07, unders only) | 9 | +0.076 [-0.090, +0.242] | [-0.148, +0.299] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 53 | -0.021 [-0.213, +0.171] | [-0.280, +0.237] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 152 | +0.037 [-0.119, +0.194] | [-0.153, +0.228] (m=3) | -3.26 (124, BLOCK) / -0.03 / -0.73 (152) | FAIL | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 183 | +0.075 [-0.060, +0.209] | [-0.090, +0.239] (m=3) | -3.28 (148, BLOCK) / -0.06 / +0.56 (183) | FAIL | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 200 | +0.096 [-0.012, +0.205] | [-0.036, +0.229] (m=3) | -3.39 (166, BLOCK) / -0.20 / -0.10 (200) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | ML_STAY (reg 24) | 116 | -0.125 [-0.293, +0.043] | [-0.351, +0.101] (m=6) | -2.94 (53, BLOCK) / -1.04 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 96 | -0.079 [-0.241, +0.083] | [-0.241, +0.083] (m=1) | +0.36 (60, CLEARED) / +2.25 / - (0) | FLAG | HALVES | family unregistered
  UNPROVEN | alert | PULL_FADE (reg 25) | 167 | -0.137 [-0.281, +0.007] | [-0.331, +0.057] (m=6) | -1.67 (96, BLOCK) / +0.22 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 159 | +0.032 [-0.108, +0.173] | [-0.157, +0.222] (m=6) | -3.10 (91, BLOCK) / -1.23 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 914 | -0.005 [-0.042, +0.033] | [-0.055, +0.046] (m=6) | -2.31 (514, BLOCK) / -0.33 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 68 | -0.260 [-0.787, +0.267] | [-0.932, +0.411] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 171 | +0.024 [-0.081, +0.130] | [-0.117, +0.166] (m=6) | -4.06 (80, BLOCK) / -2.17 / - (0) | PASS | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 2577 | -0.001 [-0.033, +0.032] | [-0.045, +0.043] (m=6) | -1.63 (1275, BLOCK) / +0.36 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 59 | -0.041 [-0.363, +0.281] | [-0.363, +0.281] (m=1) | - (0, OPEN) / - / - (0) | FLAG | HALVES | street_value
  UNPROVEN | fill  | 12K - live fills | 9 | -0.273 [-0.885, +0.339] | [-1.097, +0.551] (m=6) | -2.82 (9, OPEN) / -0.92 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | BM1 - live fills | 3 | +0.741 [+0.363, +1.120] | [+0.363, +1.120] (m=1) | -0.88 (3, OPEN) / +1.02 / - (0) | OK | - | family unregistered
  UNPROVEN | fill  | BOARD V4 - live fills | 17 | +0.034 [-0.361, +0.428] | [-0.448, +0.515] (m=3) | -0.62 (17, OPEN) / +1.28 / - (0) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 6 | +0.092 [-0.993, +1.176] | [-1.368, +1.552] (m=6) | -1.30 (6, OPEN) / +0.59 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 20 | +0.115 [-0.281, +0.511] | [-0.418, +0.648] (m=6) | -2.24 (19, OPEN) / -0.35 / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 21 | -0.270 [-0.667, +0.127] | [-0.804, +0.265] (m=6) | +0.12 (15, OPEN) / +2.02 / - (0) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
  Labels count only plays Peter can place: 144 Polymarket Global play(s) excluded across all triggers (still shown in the tables).
  ROI DECIDES (Peter, Dec 9). The three ECONOMIC CLV figures are reported, none blocks: certified vs Pinnacle's close; VENUE-ADJUSTED, the same minus the
  venue baseline (average certified economic CLV across every trigger on that venue:  -1.89, kalshi -3.22; all venues -2.11); vs the exchange's own close, which liquidity money itself moves - a cross-check, never a judge.
```
