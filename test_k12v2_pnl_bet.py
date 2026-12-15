"""Dec 15 defect: registry ledger rows carry no bet/game text, so the 12K v2 $1,000 stop graded 0 legs.
The leg's bet and game are now built from the row's key + alert line/price, and grade() can settle them."""
import k12v2_pnl as K
fails = 0
def ok(n, c):
    global fails
    print(("  PASS " if c else "  FAIL ") + n); fails += (not c)
row = {"key": "NHL|Columbus vs New York R|side|New York R", "alert_line": -1.5, "alert_price_after_fee": 195,
       "source": "12k", "k12_v2": True}
b, g = K.row_bet_game(row)
ok("bet text built from key + alert line/price", b == "New York Rangers -1.5 (+195)")
ok("game built from key (Kalshi short names expanded)", g == "Columbus vs New York Rangers")
seen = {}
K.fr.settle = lambda r: seen.update(r) or "W"
res = K.grade({"bet": b, "game": g, "league": "NHL", "key": row["key"], "start_utc": "2026-12-13T23:00:00Z"})
ok("grade() settles it (was None for every leg)", res == "W")
ok("graded on the money side at its own line", seen.get("n1") == "New York Rangers" and seen.get("n2") == "Columbus" and seen.get("line") == -1.5)
ok("explicit bet text still wins", K.row_bet_game(dict(row, bet="X +3 (-110)", game="Y vs X")) == ("X +3 (-110)", "Y vs X"))
ok("no line -> no bet (stays ungraded, never guessed)", K.row_bet_game({"key": "NHL|A vs B|side|B"})[0] is None)
print(f"{6 - fails} passed, {fails} failed")
raise SystemExit(1 if fails else 0)
