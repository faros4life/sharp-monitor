"""Dec 24: LATE UNDER - which signals alert, and that the alert rule and the scorecard line select the same plays."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import exec_evidence as e, last50_report as L
f = 0
def ok(n, c):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n)
now = datetime(2026, 12, 24, 15, 3, tzinfo=timezone.utc)
B = {"alert_utc": "2026-12-24T15:00:00Z", "start_utc": "2026-12-24T20:00:00Z", "game": "A Cats @ B Dogs", "bet": "Under 148 (-110)", "sport": "NCAAB",
     "kind": "tot", "book_key": "hardrockbet", "edge_pct": 2.0, "price": -110, "price_after_fee": -110, "pricing_bettable": True, "executable_book": True}
N = lambda *a: len(dict(e.late_under_notes(list(a), now)))
ok("qualifies", N(B) == 1)
for n, d in (("edge 0", {"edge_pct": 0}), ("no edge", {"edge_pct": None}), ("over", {"bet": "Over 148 (-110)"}), ("novig", {"book_key": "novig"}), ("stale", {"alert_utc": "2026-12-24T14:20:00Z"})):
    ok("refused: " + n, N(dict(B, **d)) == 0)
first = dict(B, alert_utc="2026-12-24T14:50:00Z", bet="Over 147 (-110)", book_key="novig")
ok("only the first signal on the total", N(first, B) == 0)
o = L.sharp_alerts
try:
    L.sharp_alerts = lambda: [dict(B, result="W"), dict(first, game="C @ D", result="W"), dict(B, game="C @ D", result="W")]
    r = L.late_under_rows()
finally:
    L.sharp_alerts = o
ok("scorecard line uses the same rule", [x["game"] for x in r] == ["A Cats @ B Dogs"])
sys.exit(1 if f else 0)
