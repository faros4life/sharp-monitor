# VERDICTS

Official weekly review, 2026-12-21 22:01 UTC. Units only - no dollars in this repo. Rules: the approved Nov 29 specification with Peter's Dec 9 amendment - ROI decides, economic CLV is reported three ways (vs Pinnacle's close, venue-adjusted, vs the exchange's close) and blocks nothing (verdict_core.py).

```
VERDICTS - approved Nov 29 specification, Dec 9 amendment: ROI decides (OFFICIAL, Monday review)
  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | economic CLV vs Pinnacle close % (n cert, leg) / venue-adjusted economic CLV / economic CLV vs the exchange's own close % (n) | halves | flags | family
  UNPROVEN | alert | 12K v1 NFL SIGNAL - ALL TRIGGERS (legacy print-price grade; not the live v3 strategy) | 119 | -0.007 [-0.128, +0.114] | [-0.170, +0.156] (m=6) | - (0, OPEN) / - / - (0) | FAIL | - | money_flow_depth
  UNPROVEN | alert | BM1 - ALL TRIGGERS (Hard Rock trigger price; bet, held or skipped) | 65 | +0.033 [-0.195, +0.262] | [-0.195, +0.262] (m=1) | - (0, OPEN) / - / - (0) | FLAG | HALVES | family unregistered
  UNPROVEN | alert | BOARD V4 (reg 7) - LIVE since 17 Nov | 45 | +0.154 [-0.109, +0.416] | [-0.167, +0.474] (m=3) | -2.61 (33, OPEN) / +0.89 / +4.31 (36) | FLAG | HALVES | board
  UNPROVEN | alert | BOARD V4 (reg 7) - shadow | 119 | +0.076 [-0.101, +0.253] | [-0.140, +0.292] (m=3) | -3.35 (104, BLOCK) / -1.96 / +2.03 (119) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | BOARD v2 (reg 14) - superseded 6 Nov | 178 | -0.004 [-0.128, +0.120] | [-0.155, +0.148] (m=3) | -3.36 (134, BLOCK) / -1.93 / -1.45 (178) | FAIL | INVESTIGATE | board
  UNPROVEN | alert | DOG BAND (reg 12) | 19 | +0.100 [-0.600, +0.800] | [-0.792, +0.992] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | EXCHANGE MISPRICE (reg 18) | 68 | +0.037 [-0.191, +0.265] | [-0.262, +0.337] (m=5) | +0.28 (49, OPEN) / +1.63 / - (0) | FLAG | HALVES | exchange_vs_pinnacle
  UNPROVEN | alert | HR1 - CURRENT RULE (bets from 2026-12-07, unders only) | 9 | +0.076 [-0.090, +0.242] | [-0.148, +0.299] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | HR1 - LIVE MANUAL PLAYS (from 2026-11-18) | 53 | -0.021 [-0.213, +0.171] | [-0.280, +0.237] (m=6) | - (0, OPEN) / - / - (0) | FLAG | HALVES | sharp_alert_feed
  UNPROVEN | alert | LIQ - NBA UNDER, Kalshi-triggered | 165 | +0.028 [-0.123, +0.178] | [-0.156, +0.211] (m=3) | -3.37 (156, BLOCK) / -0.20 / -0.74 (165) | FAIL | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-BOT (reg 9) - NBA totals, 4h+ lead | 190 | +0.066 [-0.069, +0.201] | [-0.099, +0.231] (m=3) | -3.54 (176, BLOCK) / -0.39 / +0.64 (190) | FAIL | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | LIQ-SMALL (reg 13) - NBA totals, $25-50k prints | 215 | +0.094 [-0.013, +0.200] | [-0.036, +0.224] (m=3) | -3.33 (197, BLOCK) / -0.23 / -0.16 (215) | PASS | INVESTIGATE | nba_totals_liquidity
  UNPROVEN | alert | ML_STAY (reg 24) | 131 | -0.093 [-0.253, +0.068] | [-0.309, +0.124] (m=6) | -3.18 (118, BLOCK) / -0.06 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | PETER - FEED PLAYS (reg 3) | 109 | -0.100 [-0.254, +0.055] | [-0.254, +0.055] (m=1) | +0.43 (73, CLEARED) / +1.73 / - (0) | FAIL | - | family unregistered
  UNPROVEN | alert | PULL_FADE (reg 25) | 187 | -0.132 [-0.271, +0.007] | [-0.320, +0.055] (m=6) | -1.67 (171, BLOCK) / +1.43 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | SHARP ALERTS - NBA unders | 154 | -0.009 [-0.161, +0.143] | [-0.213, +0.196] (m=6) | -2.72 (132, BLOCK) / -1.42 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SHARP ALERTS - sent to phone | 931 | +0.000 [-0.038, +0.038] | [-0.051, +0.052] (m=6) | -1.53 (700, BLOCK) / -0.24 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | SLOW-HR (reg 11) - registered cell | 76 | -0.291 [-0.772, +0.190] | [-0.904, +0.322] (m=4) | - (0, OPEN) / - / - (0) | FLAG | HALVES | hard_rock_ev
  UNPROVEN | alert | SOLO (reg 26) | 193 | +0.011 [-0.087, +0.109] | [-0.121, +0.143] (m=6) | -3.72 (142, BLOCK) / -0.53 / - (0) | FAIL | INVESTIGATE | money_flow_depth
  UNPROVEN | alert | STEAM (reg 6) - sharp alerts, all graded | 2675 | -0.002 [-0.034, +0.030] | [-0.045, +0.041] (m=6) | -1.03 (1864, BLOCK) / +0.31 / - (0) | FAIL | INVESTIGATE | sharp_alert_feed
  UNPROVEN | alert | STREET VALUE (reg 5) | 64 | +0.004 [-0.289, +0.298] | [-0.289, +0.298] (m=1) | - (0, OPEN) / - / - (0) | FLAG | HALVES | street_value
  UNPROVEN | fill  | 12K v1 NFL - live fills | 3 | +0.387 [-0.979, +1.753] | [-1.452, +2.226] (m=6) | -3.05 (3, OPEN) / -1.74 / - (0) | OK | - | money_flow_depth
  UNPROVEN | fill  | 12K v2 NFL - live fills | 1 | -1.000 [-, -] | [-, -] (m=6) | -2.82 (1, OPEN) / -1.52 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | 12K v2 NHL - live fills | 18 | -0.359 [-0.630, -0.087] | [-0.724, +0.007] (m=6) | -0.74 (18, OPEN) / +0.56 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | 12K v3 NFL - live fills | 3 | -0.340 [-, -] | [-, -] (m=6) | +3.52 (3, OPEN) / +4.83 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | BM1 - live fills | 12 | -0.011 [-0.459, +0.437] | [-0.459, +0.437] (m=1) | -0.65 (11, OPEN) / +0.66 / - (0) | FLAG | HALVES | family unregistered
  UNPROVEN | fill  | BOARD V4 - live fills | 17 | +0.034 [-0.361, +0.428] | [-0.448, +0.515] (m=3) | -0.62 (17, OPEN) / +0.68 / - (0) | FLAG | HALVES | board
  UNPROVEN | fill  | DOGS - live fills | 6 | +0.092 [-0.993, +1.176] | [-1.368, +1.552] (m=6) | -1.30 (6, OPEN) / -0.00 / - (0) | FLAG | HALVES | money_flow_depth
  UNPROVEN | fill  | LANE 1 - live fills | 26 | +0.144 [-0.204, +0.493] | [-0.324, +0.613] (m=6) | -2.63 (25, OPEN) / -1.33 / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | LANE 2 - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | NCS - live fills | 0 | - [-, -] | [-, -] (m=6) | - (0, OPEN) / - / - (0) | OK | - | sharp_alert_feed
  UNPROVEN | fill  | R1 - live fills | 21 | -0.270 [-0.667, +0.127] | [-0.804, +0.265] (m=6) | +0.12 (15, OPEN) / +1.43 / - (0) | FLAG | HALVES | sharp_alert_feed
  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.
  Labels count only plays Peter can place: 144 Polymarket Global play(s) excluded across all triggers (still shown in the tables).
  ROI DECIDES (Peter, Dec 9). The three ECONOMIC CLV figures are reported, none blocks: certified vs Pinnacle's close; VENUE-ADJUSTED, the same minus the
  venue baseline (average certified economic CLV across every trigger on that venue:  -1.30, kalshi -3.17; all venues -1.73); vs the exchange's own close, which liquidity money itself moves - a cross-check, never a judge.
```
