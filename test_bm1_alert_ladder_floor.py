"""Dec 13 (Peter): Hard Rock prices move in 5s, BM1 floors come from BM1's own line, NO PLAY / held are not pushed."""
import executor as ex
n = [0, 0]
def ok(name, c, info=""):
    n[0 if c else 1] += 1
    print(("PASS " if c else "FAIL ") + name + ("" if c else "  " + str(info)))
ok("-141 -> -140 (the Bills Over 49.5 case)", ex.hr_snap_better(-141) == -140)
ok("on-ladder prices unchanged", all(ex.hr_snap_better(x) == x for x in (-110, -115, -135, 100, 115, -145, 150)))
ok("plus odds snap up, minus odds snap toward even", ex.hr_snap_better(112) == 115 and ex.hr_snap_better(-134) == -130)
ok("never worse than the input", all((ex.hr_snap_better(x) >= x) for x in range(-300, -99)) and all(ex.hr_snap_better(x) >= x for x in range(100, 400)))
ok("always a multiple of 5", all(ex.hr_snap_better(x) % 5 == 0 for x in list(range(-300, -99)) + list(range(100, 400))))
sent = []
orig = ex.push
ex.push = lambda t, b, *a, **k: sent.append((t, b))
p = {"bet": "Over 49.5 (-141)", "bm1_hr_price": -141, "bm1_fair": -141, "bm1_flag_et": "5:53 PM ET", "sport": "NFL",
     "game": "Buffalo Bills @ Green Bay Packers", "start_utc": "2030-01-01T18:00:00Z"}
ex.bm1_alert(p, "manual", r={})
ok("manual alert quotes a bettable price and minimum", sent and "ALERT PRICE: Over 49.5 -140" in sent[-1][1] and "MINIMUM PRICE: -140" in sent[-1][1], sent)
ok("manual alert size is for the snapped price", sent and "SIZE: $280.00 to win $200.00" in sent[-1][1], sent[-1:] )
k = len(sent)
ex.bm1_alert(p, "none", "no fill - blocked by bet-only-at floor (222)", r={})
ex.bm1_alert(p, "held", "blind run", r={})
ok("NO PLAY and bot-held are not pushed", len(sent) == k, sent[k:])
src = open("executor.py").read()
ok("BM1 never inherits another alert's floor", 'p.get("floor_line") is None and p.get("source") != "bm1":' in src)
ex.push = orig
print(f"{n[0]} passed, {n[1]} failed")
raise SystemExit(1 if n[1] else 0)
