# THE ONE LIST — official registry

**Agreed 7 November 2026. Supplied by Peter 9 November 2026 as the authoritative registry.**

This file exists so the registry is versioned with the code it governs rather than living only in
chat. If a name here and a name in the code disagree, this file wins and the code gets corrected.

**Standing rules**
- One name per thing.
- A new test registers here first, or it does not exist.
- Nothing renamed, merged, deleted, activated or promoted without Peter's approval.
- MISPRICE-ALL is an umbrella VIEW over SLOW-HR / RETAIL LAG / PLIMIT-CUT / EXCHANGE MISPRICE / EV.
  Never pooled.

Totals: 7 live/manual channels, 16 paper tests, 3 lenses, 6 research tracks.

---

## LIVE — real money (bot)

| # | Name | Definition |
| --- | --- | --- |
| 1 | **LANE 1** | ProphetX-priced totals (NBA/NFL unders, NCAAF unders + Top-25 overs), $200 unit, −130 cap, T-60 cutoff. **KEPT UNCHANGED.** |
| 2 | **RESTING BIDS** | Lane 1's resting-order lane, Novig GTT / Kalshi GTC, expires T-30, graded separately. KEPT. |
| 33 | **12K** | NFL only. Trigger: one moneyline print carrying $12,000+ of this-side depth on **each** of Kalshi, Novig and ProphetX. Play the spread for that game and side (direct entry, or the mirrored `NOT <team> wins by over L` form at the complement price), from the first qualifying print 12–24h before start, first side only, one play per matchup. Unit to win $200 ($200 risked at plus money). Entry at the alert line's after-fee price or better, with the standard take tolerance of 2c on ProphetX and Novig and 0 elsewhere (Peter, Nov 29: approved to match the live gate after two 2c-worse fills); a resting bid rests at the alert's after-fee price exactly. Immediate take across ProphetX / Kalshi / Novig / Polymarket US with partials allowed and one attempt per book; otherwise rests at the same fee-adjusted alert price, expiring T-30. $1,200 daily risk, 5 plays maximum. **BUILT, SWITCHED OFF** (`EXEC_12K_LIVE`), pending Peter's activation approval. |
| 34 | **BM1** | Board + Move. NBA/NFL/NHL totals and NHL moneylines, pre-game. Trigger: Bets Board money on the same game, market and side within 24h; Pinnacle no-vig moves 1.5+ points off its 30-minute low/high; Hard Rock still 1.5+ points behind. 1-minute watcher (board_move.py). Unit to win $100; 10 plays and $1,300 a day; one play per game-direction. Execution (Peter, Dec 7): best venue after fees at the ORIGINAL Hard Rock alert price or better (the floor), fair or better whenever offered; Novig bids at max(current fair, alert), 10-minute re-posts to T-5; same rules down to 5 min before the start; only Hard Rock qualifying, or a bot order ending unfilled, is Peter's MANUAL PLAY at the alert price. Graded apart: bot fills FAIR_OR_BETTER vs ALERT_OR_BETTER, manual Hard Rock plays, every valid signal. 30-play / -10% ROI review (review only), 15-play CLV tripwire. **LIVE** (`EXEC_BM1_LIVE`, `BM_LIVE`) since Dec 6, 2026. |

## MANUAL — Peter bets by hand

| # | Name | Definition |
| --- | --- | --- |
| 3 | **PETER — FEED PLAYS** | Hand bets off the alert feed (spreads, MLs, out-of-scope totals, non-Top-25 college). KEPT. |
| 4 | **HR SCANNER FLAGS** | Hard Rock flags passing the full qualification chain, pushed to the phone. KEPT. |
| 5 | **STREET VALUE** | NFL + CFB Top-25 spread cards (TAKE/FADE, QB rule, bye rule). KEPT. |
| 6 | **STEAM** | Steam-move alerts, manual only, NO BOT, judged at 50 playable plays. KEPT + ON. |
| 7 | **BETS BOARD PLAYS** | The board's PLAY calls, bet by hand. Keep/delete still open as a lane; chat alerts ON (8 Nov), Telegram confirmed live 9 Nov. |

## PAPER TESTS — registered, judged at their own bars

| # | Name | Definition |
| --- | --- | --- |
| 8 | **LANE 2** | LOW-limit sharp alerts. Paper + dry-run. Friday go-live package still owed. |
| 9 | **LIQ-BOT** | NBA totals 4h+ liquidity lane. Approved as a bot, HELD OFF; shadow logging on. |
| 10 | **POST & WAIT** | Rests board plays at the fee-equivalent price on Novig. **NOT Lane 3 — that name is retired.** |
| 11 | **SLOW-HR** | Hard Rock ≥ +2% EV; decisive cell = Type P ML underdogs. Diagnostic at 64 of 100. KEPT. |
| 12 | **DOG BAND** | Subgroup of SLOW-HR: ML dogs +100 to +299 only, forward from 7 Nov, tracked separately. Paper. |
| 13 | **LIQ-SMALL** | $25–50k-print NBA totals subset. Paper. |
| 14 | **BOARD v2** | The board's earlier rule, graded in parallel (+15-min gettable basis). |
| 15 | **P-NHL-DOGS** | NHL ML dogs. Checkpoint 50, judged 100. |
| 16 | **P-CFB-OVER / P-NFL-OVER** | NCAAF and NFL totals overs. Same bars as P-NHL-DOGS. |
| 17 | **HR-A** | Hard Rock ≥ +4% EV with +1-min recheck. Judged at 100 sightings. |
| 18 | **EXCHANGE MISPRICE** | A SENT alert offered by an exchange at ≥ +2% EV vs Pinnacle fair. EDGE2 is the broad build inside it, not part of the name. Readout at 100. |
| 19 | **PLIMIT-CUT MISPRICE** | Pinnacle limit cut ≥ 25% triggers a stale-price check. Readout at 100 gettable. |
| 20 | **EX-B** | Exchange after-fee price beats Pinnacle fair by ≥ +1.5%, $100 half unit. Judged at 100. |
| 21 | **EV TRIGGER B / B-TOTALS** | EV study sightings; judged at the EV final report, due 10 Nov. |
| 22 | **RETAIL LAG** | FanDuel/DraftKings lag slices. *Muse recommends delete — unadopted.* |
| 23 | **NCAAB OPENERS** | Our frozen openers vs Pinnacle's open. First read early December. |

## LENSES — slices inside other tests, NOT standalone strategies

| # | Name | Definition |
| --- | --- | --- |
| 24 | **ML_STAY** | $100k+ ML money that stays posted (lanes.json). |
| 25 | **PULL_FADE** | Fade after a pull (lanes.json). *Muse recommends retiring as a candidate — unadopted.* |
| 26 | **SOLO** | Unconfirmed single-book money that stays (lanes.json). |

## RESEARCH / MEASUREMENT — not betting lanes

| # | Name | Definition |
| --- | --- | --- |
| 27 | **MODEL LAB** | One fixed model per league vs Pinnacle's opener. |
| 28 | **NBA TOTALS MODEL** | Own-number NBA totals model, paper. |
| 29 | **SMALL-BOOK SURGE** | Relative-liquidity backtest. *Muse recommends closing — unadopted.* |
| 30 | **CLV-WORKS** | Does beating the close sort plays into beating expectation? Per-row export landed 9 Nov. |
| 31 | **TOTALS STUDY** | Pre-registration draft ready; ratification outstanding. |
| 32 | **CLOSE-VS-CLOSE / DECAY CURVE** | Benchmark test (Run 2 owed) and the scorecard row. |

## CLOSED — names retired, never reuse

**EV-LANE A** · **EXCHANGE-LAG ×4** · **GATE 1** · **LANE 3 (live)**

---

## Naming corrections this registry settles

- **LANE 3 is retired.** `post_test.py` called itself "LANE 3" in its docstring, report header and
  email subject; it is **POST & WAIT** (10). Corrected 9 Nov. The live Lane 3 board shadow in
  `executor.py` belongs to a retired name and should not be extended under it.
- **"Lane 2: Hard Rock moneyline underdogs" is not Lane 2.** The 9 Nov work list used that heading
  for Hard Rock slow-price Type P ML underdogs with a 64-observation diagnostic and a +100–299
  band. Those are **SLOW-HR** (11) and **DOG BAND** (12). Lane 2 (8) is the LOW-limit sharp-alert
  lane in `lane2.py`. Building the Type P work as "lane2" would repeat the Lane 3 collision.
- **Circa / ps3838 close capture** is measurement serving the CLV basis, not a betting lane. It is
  not a registry entry; it is infrastructure under the CLV standard (see `CLV_STANDARD.md`). Noted
  here only so nobody later registers it as a lane.


## Bonferroni families (machine-readable) - approved by Peter, Nov 29 2026

Triggers built from the same signal source form ONE family, because picking the best of several cuts of
the same data is a multiple test. A trigger is PROVEN only on the 1 - 0.05/m interval. `last50_report.py`
reads this block (and nothing else) for m: each report row is matched to a family by the LONGEST
`prefixes` entry its label starts with. A row matching nothing is graded at m = 1 and printed as
"family unregistered" so a gap is visible; a row under `no_verdict` gets no label at all.

HR1 is NOT #4 HR SCANNER FLAGS: HR1 is `agree_rules.hr1` applied to the sharp-alert feed (Hard Rock-priced,
lead floor, totals band), so it sits in the sharp-alert family (Peter, Nov 29), making that family m = 6.

<!-- FAMILIES:BEGIN -->
```json
{
  "sharp_alert_feed":     {"m": 6, "members": "Lane 1 (1), R1, NCS, Lane 2 (8), Steam (6), HR1",
                           "prefixes": ["LANE 1", "R1", "NCS", "LANE 2", "STEAM", "HR1", "SHARP ALERTS"]},
  "board":                {"m": 3, "members": "Board V4 (7), Board v2 (14), Post & Wait (10)",
                           "prefixes": ["BOARD V4", "BOARD V2", "POST & WAIT"]},
  "nba_totals_liquidity": {"m": 3, "members": "as defined in SCORECARD B2b",
                           "prefixes": ["LIQ-BOT", "LIQ-SMALL", "LIQ - NBA UNDER"]},
  "money_flow_depth":     {"m": 6, "members": "DOGS, 12K (33), ML_STAY (24), PULL_FADE (25), SOLO (26), Small-book surge (29)",
                           "prefixes": ["DOGS", "12K", "ML_STAY", "PULL_FADE", "SOLO", "SMALL-BOOK SURGE"]},
  "hard_rock_ev":         {"m": 4, "members": "HR scanner (4), Slow-HR (11), Dog band (12), HR-A (17)",
                           "prefixes": ["HR SCANNER", "SLOW-HR", "DOG BAND", "HR-A"]},
  "exchange_vs_pinnacle": {"m": 5, "members": "Exchange mispricing (18), P-limit cut (19), EX-B (20), EV trigger B (21), Retail lag (22)",
                           "prefixes": ["EXCHANGE MISPRICE", "PLIMIT-CUT", "EX-B", "EV TRIGGER B", "RETAIL LAG"]},
  "models":               {"m": 3, "members": "NCAAB openers (23), Model lab (27), NBA totals model (28)",
                           "prefixes": ["NCAAB OPENERS", "MODEL LAB", "NBA TOTALS MODEL"]},
  "paper_sport_cuts":     {"m": 3, "members": "P-NHL dogs (15), P-CFB over / P-NFL over (16)",
                           "prefixes": ["P-NHL-DOGS", "P-CFB-OVER", "P-NFL-OVER"]},
  "street_value":         {"m": 1, "members": "Street Value (5)", "prefixes": ["STREET VALUE"]},
  "no_verdict":           {"m": null, "members": "Resting bids (2): execution, not a trigger; CLV-works, totals study, close-vs-close (30-32): studies",
                           "prefixes": ["RESTING BIDS", "CLV-WORKS", "TOTALS STUDY", "CLOSE-VS-CLOSE"]}
}
```
<!-- FAMILIES:END -->
