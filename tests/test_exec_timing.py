"""Dec 17: execution-timing research - take now / wait k / rest at fair, decisions from prices at or before their time."""
import gzip, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import exec_timing as X
d = tempfile.mkdtemp()
def snap(t, nov, pin_u, pin_o):
    ev = [{"id": "e1", "home_team": "Utah Jazz", "away_team": "Boston Celtics", "commence_time": "2026-12-10T02:00:00Z",
           "bookmakers": [{"key": "novig", "markets": [{"key": "totals", "outcomes": [{"name": "Under", "price": nov, "point": 220.5},
                                                                                       {"name": "Over", "price": -110, "point": 220.5}]}]},
                          {"key": "pinnacle", "markets": [{"key": "totals", "outcomes": [{"name": "Under", "price": pin_u, "point": 220.5},
                                                                                          {"name": "Over", "price": pin_o, "point": 220.5}]}]}]}]
    with gzip.open(os.path.join(d, f"basketball_nba-{t.replace(':', '')}.json.gz"), "wt") as f:
        json.dump({"sport": "basketball_nba", "recv_utc": t, "events": ev}, f)
snap("2026-12-09T20:00:30Z", -105, -110, -110)
snap("2026-12-09T20:05:30Z", 102, -115, -105)
a = {"alert_utc": "2026-12-09T20:00:00Z", "sport": "NBA", "game": "Boston Celtics @ Utah Jazz", "start_utc": "2026-12-10T02:00:00Z",
     "kind": "tot", "point": 220.5, "bet": "Under 220.5 (-105)", "book_key": "novig", "price": -105, "price_after_fee": -105, "result": "W"}
cwd = os.getcwd(); os.chdir(d)
json.dump({"alerts": [a]}, open("alerts.json", "w"))
assert X.main(d) == 0
os.chdir(cwd)
assert X.side_of(a) == "under" and X.side_of({"kind": "spr", "bet": "Utah Jazz -3.5 (-110)"}) == "Utah Jazz"
e = json.load(gzip.open(os.path.join(d, "basketball_nba-2026-12-09T200530Z.json.gz"), "rt"))["events"][0]
assert abs(X.fair(e, "totals", "under", 220.5, "tot") - (1/X.dec(-115)) / (1/X.dec(-115) + 1/X.dec(-105))) < 1e-9
assert X.fair(e, "totals", "under", 221.5, "tot") is None, "Pinnacle at another line is not our fair"
print("test_exec_timing: OK")
