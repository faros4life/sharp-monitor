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
T = lambda h: e.late_under_text(B, 2.0, -110.0, h)
Z = "2026-12-24T15:02:00Z"
ok("same or better: says when it was read and to check it", all("check it, these can go in minutes" in T(h) and "still there" not in T(h) for h in ({"line": 148.0, "price": -110.0, "read_utc": Z}, {"line": 148.5, "price": -125.0, "read_utc": Z})))
ok("moved (line or price)", all("MOVED" in T(h) for h in ({"line": 146.5, "price": -110.0, "read_utc": Z}, {"line": 148.0, "price": -125.0, "read_utc": None})))
x = T(None); ok("text", "Under 148 at Hard Rock" in x and "-110 or better" in x and "fair: -115 (53.4%)" in x and "check before betting" in x and "LATE UNDER - PLAY MANUAL" in x and "PAPER" not in x)
g = e.game_first(x).split("\n")
ok("the game is the top line, nothing lost", g[0].startswith("A Cats @ B Dogs (NCAAB) - Thu") and g[1].startswith("LATE UNDER") and sorted(g) == sorted(x.split("\n")))
ok("no game in it: unchanged", e.game_first("BOT PAUSED ITSELF\nx") == "BOT PAUSED ITSELF\nx")
print(T({"line": 148.0, "price": -110.0, "read_utc": Z}))
# Jan 2, 2027 (Peter: "Ok do it"): under 1% goes to the phone, 1% and up is paper, both are graded
sent = {}; nm = e.notify_manual
try:
    e.notify_manual = lambda store, reg, label, field, notes: sent.update(notes) or True
    for edge, want in ((0.1, 1), (0.99, 1), (1.0, 0), (2.6, 0)):
        sent.clear(); e.notify_late_unders([dict(B, edge_pct=edge)], now, {}, None); ok(f"edge {edge}: {'phone' if want else 'paper only'}", len(sent) == want)
    sent.clear(); e.notify_late_unders([dict(B, alert_utc="2026-12-24T14:58:00Z", edge_pct=1.5), dict(B, edge_pct=0.5)], now, {}, None)
    ok("a later small-edge alert never revives a game whose first was 1%+", not sent)
    L.sharp_alerts = lambda: [dict(B, result="W", edge_pct=0.5), dict(B, game="C @ D", result="L", edge_pct=1.0)]
    ok("both groups still graded", [r["edge"] for r in L.late_under_rows()] == [0.5, 1.0])
finally:
    e.notify_manual = nm; L.sharp_alerts = o
sys.exit(1 if f else 0)
