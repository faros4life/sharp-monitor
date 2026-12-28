# VERDICTS

Official weekly review, 2026-12-28 23:46 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification with Peter's Dec 9 amendment - ROI decides, economic CLV is reported three ways (vs Pinnacle's close, venue-adjusted, vs the exchange's close) and blocks nothing (verdict_core.py).

```
VERDICTS - approved Nov 29 specification, Dec 9 amendment: ROI decides (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | economic CLV vs Pinnacle close % (n cert, leg) / venue-adjusted economic CLV / economic CLV vs the exchange's own close % (n) | halves | flags | family
  PROVEN   | alert | LATE UNDER (phone alert) | 97 | +0.272 [+0.099, +0.445] | [+0.099, +0.445] (m=1) | - (0, OPEN) / - / - (0) | OK | - | family unregistered
  KILL     | alert | PULL_FADE (reg 25) | 210 | -0.174 [-0.310, -0.038] | [-0.357, +0.009] (m=6) | -1.67 (171, BLOCK) / +1.31 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | 12K v1 NFL SIGNAL - ALL TRIGGERS (legacy print-price grade; not the live v3 strategy) | 135 | +0.023 [-0.103, +0.149] | [-0.146, +0.193] (m=6) | - (0, OPEN) / - / - (0) | PASS | - | money_flow_depth
  UNPROVEN | alert | BM1 - ALL TRIGGERS (Hard Rock trigger price; bet, held or skipped) | 81 | +0.071 [-0.114, +0.256] | [-0.114, +0.256] (m=1) | - (0, OPEN) / - / - (0) | OK | - | family unregistered
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 46 | +0.128 [-0.133, +0.390] | [-0.191, +0.448] (m=3) | -2.61 (33, OPEN) / +0.79 / +0.29 (30) | FLAG | HALVES | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 125 | +0.086 [-0.085, +0.257] | [-0.123, +0.294] (m=3) | -3.34 (104, BLOCK) / -1.33 / -1.07 (107) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 193 | +0.010 [-0.113, +0.133] | [-0.140, +0.160] (m=3) | -3.35 (134, BLOCK) / -1.31 / -1.69 (193) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | CBB KALSHI UNDERDOGS | 43 | +0.234 [-0.048, +0.516] | [-0.048, +0.516] (m=1) | -0.86 (34, OPEN) / +2.14 / - (0) | OK | - | family unregistered
  UNPROVEN | alert | CBB KALSHI UNDERDOGS - all signals (48-game variant) | 51 | +0.182 [-0.064, +0.429] | [-0.064, +0.429] (m=1) | -0.99 (37, OPEN) / +2.00 / - (0) | OK | - | family unregistered
  UNPROVEN | alert | DOG BAND (reg 12) | 24 | -0.029 [-0.630, +0.572] | [-0.795, +0.737] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 85 | +0.032 [-0.156, +0.221] | [-0.215, +0.280] (m=5) | +0.15 (52, CLEARED) / +2.16 / - (0) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - CURRENT RULE (bets from 2026-12-07, unders only) | 9 | +0.076 [-0.090, +0.242] | [-0.148, +0.299] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 53 | -0.021 [-0.213, +0.171] | [-0.280, +0.237] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | LATE UNDER since 30-second checks | 1 | +1.000 [-, -] | [-, -] (m=1) | - (0, OPEN) / - / - (0) | OK | - | family unregistered
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 178 | +0.040 [-0.106, +0.186] | [-0.138, +0.218] (m=3) | -3.37 (156, BLOCK) / -0.28 / -1.05 (178) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 196 | +0.073 [-0.059, +0.205] | [-0.089, +0.234] (m=3) | -3.54 (176, BLOCK) / -0.48 / +0.42 (196) | FAIL | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 231 | +0.103 [-0.002, +0.208] | [-0.025, +0.231] (m=3) | -3.33 (197, BLOCK) / -0.34 / -0.42 (231) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | MISPRICE 4-12H (phone alert) | 30 | +0.346 [-0.008, +0.700] | [-0.008, +0.700] (m=1) | +0.78 (17, OPEN) / +2.71 / - (0) | OK | - | family unregistered
  UNPROVEN | alert | MISPRICE 4-12H since 30-second checks | 1 | +0.826 [-, -] | [-, -] (m=1) | - (0, OPEN) / - / - (0) | OK | - | family unregistered
  UNPROVEN | alert | ML_STAY (reg 24) | 154 | -0.093 [-0.242, +0.057] | [-0.294, +0.108] (m=6) | -3.19 (118, BLOCK) / -0.15 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 102 | -0.037 [-0.206, +0.132] | [-0.206, +0.132] (m=1) | +0.23 (66, CLEARED) / +2.16 / - (0) | FAIL | - | family unregistered
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 256 | +0.037 [-0.069, +0.144] | [-0.105, +0.180] (m=6) | -2.57 (185, BLOCK) / -1.06 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 1498 | -0.006 [-0.038, +0.026] | [-0.050, +0.037] (m=6) | -1.49 (977, BLOCK) / -0.21 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 84 | -0.261 [-0.711, +0.188] | [-0.834, +0.311] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 206 | +0.010 [-0.086, +0.106] | [-0.120, +0.140] (m=6) | -3.69 (142, BLOCK) / -0.60 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 3651 | +0.001 [-0.027, +0.028] | [-0.036, +0.037] (m=6) | -1.01 (2346, BLOCK) / +0.13 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STEAM HR OVERS (paper class) | 305 | -0.027 [-0.134, +0.080] | [-0.171, +0.116] (m=6) | - (0, OPEN) / - / - (0) | FAIL | - | sharp_alert_feed
  UNPROVEN | alert | STEAM HR SPREADS (paper class) | 449 | -0.041 [-0.138, +0.056] | [-0.172, +0.090] (m=6) | - (0, OPEN) / - / - (0) | FAIL | - | sharp_alert_feed
  UNPROVEN | alert | STEAM HR UNDERS (paper class) | 284 | +0.092 [-0.034, +0.219] | [-0.078, +0.262] (m=6) | - (0, OPEN) / - / - (0) | PASS | - | sharp_alert_feed
  UNPROVEN | alert | STEAM PX SPREADS (paper class) | 398 | -0.014 [-0.097, +0.070] | [-0.126, +0.099] (m=6) | - (0, OPEN) / - / - (0) | FAIL | - | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 72 | +0.060 [-0.211, +0.332] | [-0.211, +0.332] (m=1) | - (0, OPEN) / - / - (0) | OK | - | street_value
  UNPROVEN | fill  | 12K v1 NFL - live fills | 3 | +0.374 [-0.977, +1.725] | [-1.445, +2.192] (m=6) | -4.17 (3, OPEN) / -2.24 / - (0) | OK | - | money_flow_depth
  UNPROVEN | fill  | 12K v2 NFL - live fills | 1 | -1.000 [-, -] | [-, -] (m=6) | -4.75 (1, OPEN) / -2.82 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | 12K v2 NHL - live fills | 18 | -0.359 [-0.631, -0.087] | [-0.725, +0.007] (m=6) | -1.72 (18, OPEN) / +0.20 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | 12K v3 NFL - live fills | 3 | -0.349 [-, -] | [-, -] (m=6) | +1.60 (3, OPEN) / +3.53 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | BM1 - live fills | 12 | -0.022 [-0.465, +0.421] | [-0.465, +0.421] (m=1) | -3.08 (12, OPEN) / -1.15 / - (0) | FLAG | HALVES | family unregistered
  UNPROVEN | fill  | BOARD V4 - live fills | 16 | -0.024 [-0.437, +0.389] | [-0.529, +0.480] (m=3) | -0.61 (16, OPEN) / +1.32 / - (0) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 6 | +0.092 [-0.993, +1.176] | [-1.368, +1.552] (m=6) | -1.30 (6, OPEN) / +0.62 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 26 | +0.139 [-0.208, +0.487] | [-0.329, +0.607] (m=6) | -3.05 (25, OPEN) / -1.12 / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 20 | -0.233 [-0.647, +0.181] | [-0.790, +0.324] (m=6) | -0.05 (14, OPEN) / +1.88 / - (0) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
  Labels count only plays Peter can place: 204 Polymarket Global play(s) excluded across all triggers (still shown in the tables).
  ROI DECIDES (Peter, Dec 9). The three ECONOMIC CLV figures are reported, none blocks: certified vs Pinnacle's close; VENUE-ADJUSTED, the same minus the
  venue baseline (average certified economic CLV across every trigger on that venue:  -1.93, hardrockbet -0.19, kalshi -3.09, novig -0.67, prophetx -2.04; all venues -1.63); vs the exchange's own close, which liquidity money itself moves - a cross-check, never a judge.
```
