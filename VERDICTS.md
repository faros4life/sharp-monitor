# VERDICTS

Official weekly review, 2026-12-01 04:39 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification (verdict_core.py).

```
VERDICTS - approved Nov 29 specification (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | CLV leg (n cert) | halves | flags | family
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 53 | +0.186 [-0.045, +0.417] | [-0.096, +0.468] (m=3) | OPEN (30) | OK | - | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 117 | +0.195 [+0.026, +0.365] | [-0.012, +0.402] (m=3) | BLOCK (79) | PASS | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 139 | +0.093 [-0.076, +0.262] | [-0.114, +0.299] (m=3) | BLOCK (95) | PASS | INVESTIGATE | board
  UNPROVEN | alert | DOG BAND (reg 12) | 15 | +0.153 [-0.635, +0.941] | [-0.851, +1.158] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 33 | -0.180 [-0.430, +0.070] | [-0.508, +0.149] (m=5) | OPEN (25) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 133 | +0.098 [-0.071, +0.267] | [-0.108, +0.304] (m=3) | BLOCK (124) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 208 | +0.148 [-0.000, +0.296] | [-0.033, +0.329] (m=3) | OPEN (148) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 228 | +0.184 [+0.054, +0.315] | [+0.025, +0.343] (m=3) | OPEN (166) | PASS | - | nba_totals_liquidity
  UNPROVEN | alert | ML_STAY (reg 24) | 85 | -0.042 [-0.258, +0.174] | [-0.333, +0.249] (m=6) | BLOCK (53) | FLAG | INVESTIGATE,HALVES | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 59 | -0.156 [-0.359, +0.048] | [-0.359, +0.048] (m=1) | OPEN (35) | FLAG | HALVES | family unregistered
  UNPROVEN | alert | PULL_FADE (reg 25) | 125 | -0.129 [-0.293, +0.035] | [-0.350, +0.091] (m=6) | BLOCK (96) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 159 | +0.091 [-0.042, +0.224] | [-0.088, +0.271] (m=6) | BLOCK (124) | PASS | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 884 | +0.014 [-0.026, +0.054] | [-0.040, +0.068] (m=6) | BLOCK (679) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 60 | -0.241 [-0.819, +0.337] | [-0.977, +0.496] (m=4) | OPEN (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 131 | -0.018 [-0.141, +0.106] | [-0.184, +0.149] (m=6) | BLOCK (80) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 2163 | +0.013 [-0.024, +0.050] | [-0.037, +0.063] (m=6) | BLOCK (1522) | PASS | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 0 | - [-, -] | [-, -] (m=1) | OPEN (0) | OK | - | street_value
  UNPROVEN | fill  | 12K - live fills | 2 | -0.019 [-1.942, +1.903] | [-2.607, +2.568] (m=6) | OPEN (2) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | BOARD V4 - live fills | 16 | +0.098 [-0.290, +0.487] | [-0.377, +0.573] (m=3) | OPEN (16) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 5 | -0.190 [-1.460, +1.080] | [-1.900, +1.520] (m=6) | OPEN (5) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 12 | +0.388 [-0.079, +0.855] | [-0.241, +1.017] (m=6) | OPEN (12) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | OPEN (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 21 | -0.270 [-0.667, +0.127] | [-0.804, +0.265] (m=6) | OPEN (15) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
```
