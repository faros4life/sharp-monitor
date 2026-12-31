"""Dec 31 (Peter: "always take the best value"): the pick on a manual alert is the highest value after fees vs Pinnacle at the SAME number."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import best_line as B, sharp_monitor as sm, exec_evidence as e
now, Z = datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc), "2026-12-31T17:59:00Z"
def bk(k, rows, t=Z):
    return {"key": k, "markets": [{"key": "x", "last_update": t, "outcomes": [dict({"name": n, "point": p, "price": a}, **({"bet_limit": l[0]} if l else {})) for n, p, a, *l in rows]}]}
pin = bk("pinnacle", [("Under", 148, -110), ("Over", 148, -110), ("Under", 149.5, -130), ("Over", 149.5, 110), ("Under", 151, -400), ("Over", 151, 300)])
ev = {"bookmakers": [pin, bk("novig", [("Under", 148, 100), ("Under", 149.5, -105)]), bk("prophetx", [("Under", 148, 104)]),
      bk("kalshi", [("Under", 148.5, 200), ("Under", 151, 500), ("Under", 149.5, 150, 20)]), bk("hardrockbet", [("Under", 149.5, 105)])]}
C = B.choices(ev, "total", "Under", "Over", 148, B.books(now), now)
assert C[0][1:4] == ("novig", 149.5, -105), C                                   # another number can be the best value
assert all(c[1] != "hardrockbet" for c in C), "no Hard Rock before he is home"
assert not any(c[1] == "kalshi" for c in C), "no Pinnacle price at 148.5, 151 is too far, $20 is not a bet"
assert abs(next(c for c in C if c[1] == "prophetx")[0] - 100 * (B._dec(sm.net(104, "prophetx")) / 2 - 1)) < .01
assert "hardrockbet" in B.books(datetime(2027, 1, 2, tzinfo=timezone.utc))
sp = {"bookmakers": [bk("pinnacle", [("Bengals", -9.5, -135), ("Ravens", 9.5, 115)]), bk("novig", [("Bengals", -9.5, -120), ("Ravens", -9.5, 900)])]}
assert [c[1:4] for c in B.choices(sp, "spread", "Bengals", "Ravens", -10, B.books(now), now)] == [("novig", -9.5, -120)]
assert not B.choices({"bookmakers": [pin, bk("novig", [("Under", 148, 100)], "2026-12-31T17:00:00Z")]}, "total", "Under", "Over", 148, B.books(now), now), "old quote"
a = {"game": "A Cats @ B Dogs", "sport": "NCAAB", "bet": "Under 148 (-110)", "start_utc": "2026-12-31T23:00:00Z"}
scr = {"games": [{"id": "1", "away": "A Cats", "home": "B Dogs", "start": "2026-12-31T23:00:00Z"}]}
os.environ["ODDS_API_KEY"] = "x"
B.fetch = lambda *k: ev
t = B.text(a, scr, now)
assert t.startswith("BEST CHOICE: Under 149.5 on Novig") and "51.2% (-105)" in t, t
B.fetch = lambda *k: {"bookmakers": [pin, bk("novig", [("Under", 148, -115)])]}
assert "PASS" in B.text(a, scr, now)
def boom(*k): raise TimeoutError()
B.fetch = boom
assert B.add("HEAD\nrest", a, scr) == "HEAD\nrest", "a failed read never costs the alert"
B.text = lambda *k: "BEST CHOICE: x"
assert B.add("HEAD\nrest", a, scr) == "HEAD\nBEST CHOICE: x\n\nrest"
W = lambda f: open(f".github/workflows/{f}.yml").read()
assert all("ODDS_API_KEY: ${{ secrets.ODDS_API_KEY }}" in W(f) for f in ("exec-evidence", "misprice-live", "line-quote"))
print("ok")
