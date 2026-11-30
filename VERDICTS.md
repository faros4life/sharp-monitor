# VERDICTS

Official weekly review, 2026-11-30 14:19 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification (verdict_core.py).

```
VERDICTS - approved Nov 29 specification (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | CLV leg (n cert) | halves | flags | family
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 53 | +0.186 [-0.045, +0.417] | [-0.096, +0.468] (m=3) | OPEN (30) | OK | - | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 114 | +0.209 [+0.036, +0.381] | [-0.002, +0.419] (m=3) | BLOCK (79) | PASS | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 134 | +0.089 [-0.086, +0.265] | [-0.125, +0.303] (m=3) | BLOCK (95) | PASS | INVESTIGATE | board
  UNPROVEN | alert | DOG BAND (reg 12) | 15 | +0.153 [-0.635, +0.941] | [-0.851, +1.158] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 33 | -0.180 [-0.430, +0.070] | [-0.508, +0.149] (m=5) | OPEN (25) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 130 | +0.092 [-0.080, +0.264] | [-0.118, +0.302] (m=3) | BLOCK (124) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 204 | +0.151 [-0.001, +0.302] | [-0.034, +0.335] (m=3) | OPEN (148) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 228 | +0.184 [+0.054, +0.315] | [+0.025, +0.343] (m=3) | OPEN (166) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | ML_STAY (reg 24) | 84 | -0.031 [-0.249, +0.188] | [-0.324, +0.263] (m=6) | BLOCK (53) | FLAG | INVESTIGATE,HALVES | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 58 | -0.141 [-0.342, +0.060] | [-0.342, +0.060] (m=1) | OPEN (35) | FLAG | HALVES | family unregistered
  UNPROVEN | alert | PULL_FADE (reg 25) | 125 | -0.129 [-0.293, +0.035] | [-0.350, +0.091] (m=6) | BLOCK (96) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 157 | +0.093 [-0.042, +0.228] | [-0.089, +0.274] (m=6) | BLOCK (124) | PASS | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 876 | +0.012 [-0.028, +0.051] | [-0.042, +0.065] (m=6) | BLOCK (680) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 60 | -0.241 [-0.819, +0.337] | [-0.977, +0.496] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 127 | -0.023 [-0.150, +0.105] | [-0.194, +0.149] (m=6) | BLOCK (80) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 2155 | +0.014 [-0.023, +0.051] | [-0.036, +0.064] (m=6) | BLOCK (1527) | PASS | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 0 | - [-, -] | [-, -] (m=1) | OPEN (0) | OK | - | street_value
  UNPROVEN | fill  | 12K - live fills | 2 | -0.019 [-1.942, +1.903] | [-2.607, +2.568] (m=6) | OPEN (2) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | BOARD V4 - live fills | 16 | +0.098 [-0.290, +0.487] | [-0.377, +0.573] (m=3) | OPEN (16) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 4 | +0.013 [-1.972, +1.997] | [-2.659, +2.684] (m=6) | OPEN (4) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 11 | +0.514 [+0.088, +0.941] | [-0.060, +1.088] (m=6) | OPEN (11) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 21 | -0.270 [-0.667, +0.127] | [-0.804, +0.265] (m=6) | OPEN (15) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
```
