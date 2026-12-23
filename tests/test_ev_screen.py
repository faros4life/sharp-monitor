"""Dec 23: price-screen paper test - exact line, no-vig fair, after-fee EV, one signal per game+market, second reading,
junk quotes excluded. No network."""
import os, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
import ev_screen as e
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
now = datetime(2026, 12, 23, 14, tzinfo=timezone.utc)
g = {"lg": "NFL", "away": "Giants", "home": "Lions", "start": "2026-12-23T22:00:00Z", "books": {
    "pinnacle": {"s": {"Giants": [5.5, -105], "Lions": [-5.5, -115]}, "t": {"Over": [44.5, -110], "Under": [44.5, -110]}},
    "novig": {"s": {"Giants": [5.5, 112], "Lions": [-5.5, -125]}, "t": {"Over": [43.5, 120], "Under": [44.5, -500000]}},
    "kalshi": {"s": {"Giants": [5.5, 105]}}}}
q = e.quotes(g)
ok("exact line only + junk excluded", all(x[3] != "novig" or x[0] != "total" for x in q))
gi = [x for x in q if x[1] == "Giants" and x[3] == "novig"][0]
ok("no-vig fair", abs(gi[6] - (e.imp(-105) / (e.imp(-105) + e.imp(-115)))) < 1e-4)
ok("ev computed", abs(gi[7] - (gi[6] * e.dec(gi[5]) - 1)) < 1e-3)
st = {}
new = e.scan({"games": [g]}, st, now)
ok("one signal per game+market (best first)", len(new) == 1 and new[0]["market"] == "spread")
ok("lead bucket", new[0]["lead_bucket"] == "4-12h")
ok("no repeat", e.scan({"games": [g]}, st, now) == [])
ok("second reading", e.second_reading({"games": [g]}, st, now + timedelta(minutes=5)) == 1 and new[0]["second"]["price"] is not None)
g2 = dict(g, start="2026-12-23T13:00:00Z")
ok("started game ignored", e.scan({"games": [g2]}, {}, now) == [])
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
