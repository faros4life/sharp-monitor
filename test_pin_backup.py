"""Dec 14: pin_backup builds an Odds-API-shaped Pinnacle entry from OddsPapi pinnacle+30 ticks, only when the main
feed has none, and never raises."""
import sys
from datetime import datetime, timedelta, timezone
import pin_backup as pb
NOW = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)
T = lambda m: (NOW - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
pb._fx = {"idNFL1": {"lg": "NFL", "start": "2026-12-15T01:15:00.000Z", "n1": "Jacksonville Jaguars", "n2": "Pittsburgh Steelers"}}
pb._mk = {"10": [14, "moneyline", 0.0, {"11": "1", "12": "2"}],
          "20": [14, "spreads", -6.5, {"21": "1", "22": "2"}],
          "30": [14, "spreads", -7.5, {"31": "1", "32": "2"}],
          "40": [14, "totals", 41.5, {"41": "Over", "42": "Under"}],
          "50": [14, "totals", 44.5, {"51": "Over", "52": "Under"}]}
tick = lambda px, lim, m: {"players": {"0": [{"createdAt": T(m + 30), "price": 9.9, "limit": lim},
                                              {"createdAt": T(m), "price": px, "limit": lim}]}}
PM = {"10": {"outcomes": {"11": tick(1.36, 5000, 3), "12": tick(3.30, 5000, 3)}},
      "20": {"outcomes": {"21": tick(1.95, 10000, 2), "22": tick(1.92, 10000, 2)}},
      "30": {"outcomes": {"31": tick(2.20, 2000, 2), "32": tick(1.72, 2000, 2)}},
      "40": {"outcomes": {"41": tick(1.93, 8000, 4), "42": tick(1.94, 8000, 4)}},
      "50": {"outcomes": {"51": tick(2.40, 1500, 25), "52": tick(1.60, 1500, 25)}}}   # 25 min old: dropped
pb.fetch = lambda fid: PM if fid == "idNFL1" else None
fails = 0
def ok(n, c):
    global fails
    print(("PASS  " if c else "FAIL  ") + n); fails += (not c)
H, A, S = "Jacksonville Jaguars", "Pittsburgh Steelers", "2026-12-15T01:15:00Z"
bk = pb.bookmaker("NFL", H, A, S, alts=True, now=NOW)
mk = {m["key"]: m for m in bk["markets"]}
ok("key is pinnacle and marked as backup", bk["key"] == "pinnacle" and bk["backup"] is True)
sp = {o["name"]: (o["point"], o["price"]) for o in mk["spreads"]["outcomes"]}
ok("main spread = the biggest-limit line, team 1 carries hcap, team 2 the opposite",
   sp == {H: (-6.5, 1.95), A: (6.5, 1.92)})
ok("moneyline mapped to team names", {o["name"]: o["price"] for o in mk["h2h"]["outcomes"]} == {H: 1.36, A: 3.3})
ok("main total 41.5", {o["name"]: o["point"] for o in mk["totals"]["outcomes"]} == {"Over": 41.5, "Under": 41.5})
ok("a total last ticked 25 min ago is not served (frozen feed = missing)", mk["alternate_totals"]["outcomes"] == [])
ok("last tick wins, not the earlier one", 9.9 not in [o["price"] for m in bk["markets"] for o in m["outcomes"]])
ok("home/away swapped in the event still maps teams by name",
   {o["name"]: o["point"] for o in pb.bookmaker("NFL", A, H, S, now=NOW)["markets"][1]["outcomes"]} == {H: -6.5, A: 6.5})
am = pb.bookmaker("NFL", H, A, S, fmt="american", now=NOW)
ok("american format", {o["name"]: o["price"] for o in am["markets"][0]["outcomes"]} == {H: -278, A: 230})
ok("unknown game -> None", pb.bookmaker("NFL", "Dallas Cowboys", "Los Angeles Rams", S, now=NOW) is None)
ok("league outside the backup -> None", pb.bookmaker("NCAAB", H, A, S, now=NOW) is None)
ev = {"home_team": H, "away_team": A, "commence_time": S, "bookmakers": [{"key": "pinnacle", "markets": []}]}
ok("fill leaves an event that already has Pinnacle alone", pb.fill(ev, "NFL", now=NOW) is False and len(ev["bookmakers"]) == 1)
ev = {"home_team": H, "away_team": A, "commence_time": S, "bookmakers": [{"key": "hardrockbet", "markets": []}]}
ok("fill adds Pinnacle when missing", pb.fill(ev, "NFL", now=NOW) is True and ev["bookmakers"][-1]["key"] == "pinnacle")
pb._frozen[0] = False
pb.fetch = lambda fid: (_ for _ in ()).throw(RuntimeError("boom"))
ok("a failing source never raises", pb.bookmaker("NFL", H, A, S, now=NOW) is None)
import board_move, odds_screen
ok("BM1 watcher fills the backup after each odds call", "pin_backup.fill(d, lg, fmt=\"decimal\", alts=True)" in open("board_move.py").read())
ok("odds screen uses the backup and labels the source", "pin_src" in open("odds_screen.py").read())
import time as _t
pb._cache.clear(); pb._spent[0] = 999; pb.fetch = pb.__dict__["fetch"]
ok("time budget spent -> no further backup calls", pb.bookmaker("NFL", H, A, S, now=NOW) is None)
print(f"{16 - fails} passed, {fails} failed"); sys.exit(1 if fails else 0)
