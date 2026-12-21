"""Dec 21: free Pinnacle reference - free key only (never the paid key), odds_screen shape, and the Board's merge
fills Pinnacle distance on games whose paid screen has none. No network."""
import os, sys, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["ODDSPAPI_KEY"] = "PAID"; os.environ["ODDSPAPI_FREE_KEY"] = "FREE"
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
import pin_free as pf
ok("free key only", pf.pb._key() == "FREE")
src = open("pin_free.py").read()
ok("paid key never read", "ODDSPAPI_KEY\")" not in src.replace("ODDSPAPI_FREE_KEY\")", ""))
bk = {"last_update": "x", "markets": [
    {"key": "spreads", "outcomes": [{"name": "Denver Broncos", "point": -7.0, "price": -105}, {"name": "Las Vegas Raiders", "point": 7.0, "price": -105}]},
    {"key": "totals", "outcomes": [{"name": "Over", "point": 44.5, "price": -108}, {"name": "Under", "point": 44.5, "price": -102}]}]}
e = pf.screen_entry("NFL", {"n1": "Denver Broncos", "n2": "Las Vegas Raiders", "start": "2026-12-22T01:00:00Z"}, bk)
ok("odds_screen shape", e["books"]["pinnacle"]["s"]["Denver Broncos"] == [-7.0, -105] and e["books"]["pinnacle"]["t"]["Over"] == [44.5, -108])
import standing_depth as sd
now = time.time()
doc = {"updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "games": [dict(e, start=sd.iso(now + 3600))]}
games = [{"league": "NFL", "teams": ["Denver", "Las Vegas"], "start": now + 3600, "date": sd.datetime.fromtimestamp(now + 3600, sd.lm.ET).date().isoformat(), "pin": None}]
ok("fills the screen game that has no Pinnacle", sd.merge_free_pin(games, doc, now) == 1 and games[0]["pin"]["s"] == {"Denver": [-7.0, -105], "Las Vegas": [7.0, -105]})
ok("distance from the free line", sd.pin_distance("spread", "Denver", -3.0, games[0]) == (4.0, -7.0))
games2 = []
ok("adds a game the screen lacks", sd.merge_free_pin(games2, doc, now) == 1 and games2[0]["pin"]["t"]["Over"][0] == 44.5)
stale = dict(doc, updated_utc="2026-01-01T00:00:00Z")
ok("stale free doc ignored", sd.merge_free_pin([], stale, now) == 0)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
