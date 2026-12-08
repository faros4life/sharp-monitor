# VERDICTS

Official weekly review, 2026-12-08 03:28 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification (verdict_core.py).

```
VERDICTS - approved Nov 29 specification (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | CLV leg (n cert) | halves | flags | family
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 54 | +0.201 [-0.027, +0.429] | [-0.077, +0.479] (m=3) | OPEN (30) | OK | - | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 127 | +0.148 [-0.020, +0.315] | [-0.057, +0.352] (m=3) | BLOCK (79) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 153 | +0.070 [-0.090, +0.229] | [-0.125, +0.265] (m=3) | BLOCK (95) | PASS | INVESTIGATE | board
  UNPROVEN | alert | DOG BAND (reg 12) | 16 | +0.081 [-0.669, +0.831] | [-0.875, +1.037] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 39 | -0.163 [-0.420, +0.095] | [-0.502, +0.176] (m=5) | OPEN (25) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 141 | +0.064 [-0.100, +0.227] | [-0.136, +0.263] (m=3) | BLOCK (124) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 219 | +0.126 [-0.018, +0.271] | [-0.050, +0.303] (m=3) | OPEN (148) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 236 | +0.177 [+0.048, +0.306] | [+0.020, +0.334] (m=3) | OPEN (166) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | ML_STAY (reg 24) | 102 | -0.071 [-0.265, +0.124] | [-0.332, +0.191] (m=6) | BLOCK (53) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 79 | -0.074 [-0.264, +0.116] | [-0.264, +0.116] (m=1) | OPEN (48) | FLAG | HALVES | family unregistered
  UNPROVEN | alert | PULL_FADE (reg 25) | 144 | -0.147 [-0.300, +0.005] | [-0.353, +0.058] (m=6) | BLOCK (96) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 165 | +0.018 [-0.115, +0.150] | [-0.161, +0.196] (m=6) | BLOCK (114) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 922 | -0.000 [-0.040, +0.039] | [-0.053, +0.053] (m=6) | BLOCK (631) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 65 | -0.226 [-0.774, +0.322] | [-0.925, +0.472] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 155 | -0.003 [-0.113, +0.107] | [-0.151, +0.145] (m=6) | BLOCK (80) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 2400 | +0.007 [-0.026, +0.041] | [-0.038, +0.052] (m=6) | BLOCK (1431) | PASS | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 0 | - [-, -] | [-, -] (m=1) | OPEN (0) | OK | - | street_value
  UNPROVEN | fill  | 12K - live fills | 3 | +0.387 [-0.979, +1.753] | [-1.452, +2.226] (m=6) | OPEN (3) | OK | - | money_flow_depth
  UNPROVEN | fill  | BM1 - live fills | 0 | - [-, -] | [-, -] (m=1) | OPEN (0) | OK | - | family unregistered
  UNPROVEN | fill  | BOARD V4 - live fills | 16 | +0.098 [-0.290, +0.487] | [-0.377, +0.573] (m=3) | OPEN (16) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 5 | -0.190 [-1.460, +1.080] | [-1.900, +1.520] (m=6) | OPEN (5) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 18 | +0.138 [-0.276, +0.552] | [-0.420, +0.696] (m=6) | OPEN (17) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 21 | -0.270 [-0.667, +0.127] | [-0.804, +0.265] (m=6) | OPEN (15) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
```
