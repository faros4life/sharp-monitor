#!/usr/bin/env python3
"""hr_lag_verify._ml_to_spread (Dec 5): an ML-triggered play re-priced at Hard Rock's MAIN spread. Offline."""
import sys
import hr_lag_verify as hv
import lead_bet as lb

P = F = 0


def ok(name, cond):
    global P, F
    P, F = P + bool(cond), F + (not cond)
    print(("PASS " if cond else "FAIL ") + name)


def oc(*ticks):
    return {"players": {"0": [{"createdAt": t, "price": p} for t, p in ticks]}}


T0, T1 = "2026-11-20T18:00:00Z", "2026-11-20T23:58:00Z"
# mid 10: -3.5/+3.5 main (1.91/1.91); mid 11: alt -7.5 (2.60/1.50); mid 12: other sport
MK = {"10": [11, "spreads", -3.5, {"a10": "1", "b10": "2"}],
      "11": [11, "spreads", -7.5, {"a11": "1", "b11": "2"}],
      "12": [15, "spreads", -1.5, {"a12": "1", "b12": "2"}]}
hr = {"10": {"outcomes": {"a10": oc((T0, 1.91)), "b10": oc((T0, 1.91))}},
      "11": {"outcomes": {"a11": oc((T0, 2.60)), "b11": oc((T0, 1.50))}},
      "12": {"outcomes": {"a12": oc((T0, 1.95)), "b12": oc((T0, 1.87))}}}
pin = {"10": {"outcomes": {"a10": oc((T1, 1.80)), "b10": oc((T1, 2.05))}}}
H = {"bookmakers": {lb.HR: {"markets": hr}, "pinnacle": {"markets": pin}}}
hv._MK = MK
lb.FOLLOW_S = 60
r = {"fixture": "f1", "mid": "ml1", "oid": "x", "league": "NBA", "market": "moneyline", "side": "1", "line": None,
     "start_utc": "2026-11-21T00:00:00Z", "move_utc": "2026-11-20T20:00:00Z", "variant": "path60",
     "entry_dec_after_fee": 1.6, "n1": "A", "n2": "B"}
y = hv._ml_to_spread(r, H, {})
ok("converted", y is not None)
ok("main line picked, not the alt", y["mid"] == "10" and y["line"] == -3.5)
ok("same team side and oid", y["side"] == "1" and y["oid"] == "a10")
ok("market spreads, Board flag from the ML trigger", y["market"] == "spreads" and y["trig_market"] == "moneyline")
ok("CLV computed vs Pinnacle close on that number", y["clv_pct"] is not None and y["close_fair"] == round(1/1.80/(1/1.80+1/2.05), 4))
ok("original row untouched", r["market"] == "moneyline" and r["line"] is None)
r2 = dict(r, side="2")
y2 = hv._ml_to_spread(r2, H, {})
ok("underdog side gets +3.5", y2["line"] == 3.5 and y2["oid"] == "b10")
r3 = dict(r, move_utc="2026-11-20T17:00:00Z")
ok("no HR price at the bet time -> no row", hv._ml_to_spread(r3, H, {}) is None)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
