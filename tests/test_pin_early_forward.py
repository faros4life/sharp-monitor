"""Dec 16: the forward tracker uses the research's own rule (event_bet). A >=1pt Pinnacle total move >24h out triggers;
the bet is the next snapshot >=10 min later at the best after-fee retail price on Pinnacle's number."""
import os, sys, gzip, json, tempfile
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import research_pin_early as P
import pin_early_forward as F
P.grade = lambda *a, **k: "W"
st = datetime(2026, 12, 20, 0, tzinfo=timezone.utc)
d = tempfile.mkdtemp()
def snap(t, pin_pt, hr=None):
    bks = [{"key": "pinnacle", "markets": [{"key": "totals", "outcomes": [{"name": "Over", "price": -110, "point": pin_pt},
                                                                         {"name": "Under", "price": -110, "point": pin_pt}]}]}]
    if hr:
        bks.append({"key": "hardrockbet", "markets": [{"key": "totals", "outcomes": [{"name": "Over", "price": hr, "point": pin_pt},
                                                                                  {"name": "Under", "price": -120, "point": pin_pt}]}]})
    ev = [{"id": "e1", "commence_time": st.strftime("%Y-%m-%dT%H:%M:%SZ"), "home_team": "H", "away_team": "A", "bookmakers": bks}]
    with gzip.open(os.path.join(d, f"basketball_ncaab-{t:%Y-%m-%dT%H%M%SZ}.json.gz"), "wt") as fh:
        json.dump({"sport": "basketball_ncaab", "recv_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "events": ev}, fh)
t0 = st - timedelta(hours=60)
snap(t0, 140.5); snap(t0 + timedelta(minutes=30), 141.5)          # trigger: Over (moved up 1)
snap(t0 + timedelta(minutes=35), 141.5, hr=-105)                 # only 5 min later: too soon
snap(t0 + timedelta(minutes=45), 141.5, hr=-105)                 # the bet snapshot
F.OUT = os.path.join(tempfile.mkdtemp(), "o.json")
ev, files = F.events_from(d)
assert files == 4
r, why = P.event_bet(ev["e1"], "totals", "NCAAB", min_gap_s=600)
assert why == "bet" and r["side"] == "Over" and r["pt"] == 141.5 and r["book"] == "hardrockbet", (why, r)
assert r["t"] == t0 + timedelta(minutes=45)
assert F.main(tempfile.mkdtemp()) == 1, "no archive files must fail loudly"
print("test_pin_early_forward: OK")
