#!/usr/bin/env python3
"""REGISTRY.md's approved Bonferroni families drive m in the verdicts (Peter, Nov 29). OFFLINE."""
import sys
import last50_report as R
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
F = R.load_families()
ck("the block parses with 10 entries", len(F), 10)
ck("approved m values", {k: v["m"] for k, v in F.items()},
   {"sharp_alert_feed": 6, "board": 3, "nba_totals_liquidity": 3, "money_flow_depth": 6, "hard_rock_ev": 4,
    "exchange_vs_pinnacle": 5, "models": 3, "paper_sport_cuts": 3, "street_value": 1, "no_verdict": None})
cases = {"HR1 - LIVE MANUAL PLAYS (from 2026-11-18)": ("sharp_alert_feed", 6),
         "LANE 1 - live fills": ("sharp_alert_feed", 6), "R1 - live fills": ("sharp_alert_feed", 6),
         "SHARP ALERTS - sent to phone": ("sharp_alert_feed", 6), "STEAM (reg 6) - sharp alerts, all graded": ("sharp_alert_feed", 6),
         "BOARD V4 - live fills": ("board", 3), "BOARD v2 (reg 14) - superseded 6 Nov": ("board", 3),
         "LIQ-SMALL (reg 13) - NBA totals, $25-50k prints": ("nba_totals_liquidity", 3),
         "LIQ - NBA UNDER, Kalshi-triggered": ("nba_totals_liquidity", 3),
         "DOGS - live fills": ("money_flow_depth", 6), "12K - live fills": ("money_flow_depth", 6),
         "ML_STAY (reg 24)": ("money_flow_depth", 6), "EXCHANGE MISPRICE (reg 18)": ("exchange_vs_pinnacle", 5),
         "RESTING BIDS (reg 2) - resting legs that filled": ("no_verdict", None)}
for lab, want in cases.items():
    ck(lab[:44], R.family_for(lab, F), want)
ck("HR1 is not the HR scanner family", R.family_for("HR1 - x", F)[0] != "hard_rock_ev", True)
ck("DOG BAND does not fall into DOGS", R.family_for("DOG BAND (reg 12)", F), ("hard_rock_ev", 4))
ck("an unknown label is m=1 and unregistered", R.family_for("SOMETHING NEW", F), (None, 1))
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)
