"""Jan 1, 2027: NBA REVERSAL paper record - which fixtures qualify, the faded bet, its grade, and that it never messages him."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import exec_evidence as e, last50_report as L
now = datetime(2027, 1, 2, 15, 3, tzinfo=timezone.utc)
A = {"alert_utc": "2027-01-02T12:00:00Z", "start_utc": "2027-01-03T00:00:00Z", "game": "A @ B", "bet": "Over 220.5 (-110)", "sport": "NBA", "kind": "tot", "book_key": "novig",
     "price": -110, "price_after_fee": -113, "pricing_bettable": True, "executable_book": True, "fade_price": 100, "fade_price_after_fee": -103, "fade_point": 220.5, "fade_book": "novig"}
B = dict(A, alert_utc="2027-01-02T15:00:00Z", bet="Under 219.5 (-112)", fade_price=104, fade_price_after_fee=101, fade_point=219.5, fade_book="prophetx")
R = lambda *a: [b for _, b in e.nba_reversals(a)]
r = R(B, A); assert len(r) == 1 and r[0]["bet"] == "Over 219.5 (+104)" and r[0]["price_after_fee"] == 101 and r[0]["book_key"] == "prophetx" and r[0]["fades"] == B["bet"], r
assert not R(A) and not R(A, dict(B, bet="Over 221.5 (-110)")) and not R(A, dict(B, sport="NCAAB")) and not R(A, dict(B, executable_book=False)) and not R(A, dict(B, fade_price_after_fee=None))
assert len(R(A, B, dict(A, alert_utc="2027-01-02T15:01:00Z"))) == 1, "one per fixture"
s = [x for x in e.select([A, B], now, {}) if x[0] == "NBA REVERSAL"]; assert len(s) == 1
assert not [x for x in e.select([A, B], now, {s[0][3]: {"series": "NBA REVERSAL", "game_key": "x"}}) if x[0] == "NBA REVERSAL"], "recorded once"
rec = e.record("NBA REVERSAL", s[0][1], True, now, {"prophetx": {"status": "ok", "exact_line": True, "dollars_at_alert_price_or_better": 400, "best_price_american": 101}})
assert rec["pricing_venue"] == "prophetx" and rec["pricing_venue_reading"]["dollars_at_alert_price_or_better"] == 400 and rec["fades"] == B["bet"] and not rec["sent_to_phone"]
st = {"k": rec}; assert e.grade(st, [A, dict(B, result="L")]) == 1 and rec["result"] == "W", "the alert lost, so the fade won"
src = open("exec_evidence.py").read(); assert 'if series == "EXCHANGE MISPRICE" and r["lead_bucket"] == PUSH_BUCKET' in src, "only MISPRICE is pushed from this loop"
o = L.sharp_alerts; L.sharp_alerts = lambda: [A, dict(B, result="L")]; v = L.nba_reversal_rows(); L.sharp_alerts = o
assert [(x["res"], x["am"]) for x in v] == [("W", 101)], v
print("ok")
