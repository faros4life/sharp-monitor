"""Jan 1, 2027 (Peter: "Do it name it college overs"): which alerts qualify, one per game, never against a LATE UNDER, same rule in the report."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import best_line, exec_evidence as e, last50_report as L
now = datetime(2027, 1, 2, 15, 3, tzinfo=timezone.utc)
B = {"alert_utc": "2027-01-02T15:00:00Z", "start_utc": "2027-01-02T20:00:00Z", "game": "A Cats @ B Dogs", "bet": "Over 148 (-110)", "sport": "NCAAB",
     "kind": "tot", "book_key": "hardrockbet", "edge_pct": 2.0, "price": -110, "price_after_fee": -110, "pricing_bettable": True}
N = lambda *a: len(list(e.college_over_plays(list(a), now)))
assert N(B) == 1
for d in ({"edge_pct": 0}, {"edge_pct": None}, {"bet": "Under 148 (-110)"}, {"book_key": "novig"}, {"sport": "NBA"}, {"kind": "spr"}, {"pricing_bettable": False}, {"alert_utc": "2027-01-02T14:20:00Z"}, {"result": "W"}):
    assert N(dict(B, **d)) == 0, d
assert N(dict(B, alert_utc="2027-01-02T14:20:00Z"), B) == 0, "one per game"
assert N(dict(B, alert_utc="2027-01-02T14:50:00Z", book_key="novig"), B) == 1, "another book's alert first does not block it"
T = lambda h: e.late_under_text(B, 2.0, -110.0, h, name="COLLEGE OVERS - PLAY MANUAL", side="Over")
Z = "2027-01-02T15:02:00Z"
assert "check it" in T({"line": 147.5, "price": -120.0, "read_utc": Z}) and "MOVED" in T({"line": 148.5, "price": -105.0, "read_utc": Z}), "a lower number is the better one for an Over"
x = e.game_first(T(None)).split("\n"); assert x[0].startswith("A Cats @ B Dogs (NCAAB)") and x[1] == "COLLEGE OVERS - PLAY MANUAL" and "Bet: Over 148 at Hard Rock" in x, x
out = []; e.telegram_only = lambda t: out.append(t) or True; best_line.add = lambda n, a: n
class R:
    put_json = staticmethod(lambda *a, **k: True)
K = "A Cats @ B Dogs|2027-01-02|tot"; s = {}
assert e.notify_college_overs([B], now, s, R) and e.notify_college_overs([B], now, s, R) and len(out) == 1 and K in s["college_over_telegram"], "sent once"
assert e.notify_college_overs([B], now, {"late_under_telegram": {K: {}}}, R) and len(out) == 1, "never against a LATE UNDER"
H = {"line": 148.0, "price": -110.0, "read_utc": Z}; M = {"line": 150.5, "price": -110.0, "read_utc": Z}
def msg(h, block):
    best_line.add = lambda n, a: n.replace("\n", "\n" + block + "\n\n", 1) if block else n
    return e.manual_note(T(h), B)
assert "PLAY MANUAL" in msg(M, "BEST CHOICE: Over 149.5 on Novig"), "another book still has value"
m = msg(H, "BEST CHOICE: PASS - nothing"); assert "PLAY MANUAL\nBEST CHOICE: Over 148 on Hard Rock" in m and "PASS" not in m, m
assert all("NO PLAY" in msg(M, b) and "PLAY MANUAL" not in msg(M, b) for b in ("BEST CHOICE: PASS - nothing", "")), "gone everywhere: no play"
assert "PLAY MANUAL" in msg(H, ""), "price check failed but Hard Rock still has it"
o = L.sharp_alerts
L.sharp_alerts = lambda: [dict(B, result="W"), dict(B, alert_utc="2027-01-02T16:00:00Z", result="W"), dict(B, game="C @ D", bet="Under 148 (-110)", result="W")]
assert [r["game"] for r in L.college_over_rows()] == ["A Cats @ B Dogs"]; L.sharp_alerts = o
print("ok")
