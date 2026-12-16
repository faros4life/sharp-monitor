"""Dec 16 (Peter): results are known at the ACTUAL settlement time where one exists; otherwise start + the longest settle
lag measured for the league + 1 h; with neither, never (never in a walk-forward prior)."""
import os, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import known_time as K
import rotation_lanes as RL
import research_money as RM

s = datetime(2026, 12, 15, 1, tzinfo=timezone.utc)
assert K.known_at("2026-12-15T09:30:00Z", s, "NBA") == datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)   # actual wins, even late
assert K.known_at(None, s, "NBA") == s + timedelta(hours=4.3)
assert K.known_at(None, s, "NCAAF") == s + timedelta(hours=25.9)          # the measured 24.9 h max, not a 4.5 h game
assert K.known_at(None, s, "CRICKET") == s + timedelta(hours=75.3)        # unknown league: the largest bound
assert K.known_at(None, None, "NBA") == K.NEVER and K.known_epoch(None, None, "NBA") == float("inf")
assert K.known_epoch(1797389725447) == 1797389725.447                     # Novig settledTs (ms)
# every old game-length estimate is at or below the measured bound for its league
for lg, h in RM.GAME_H.items():
    assert K.bound_h(lg) >= h + 1, lg
# rotation: settled_utc wins; lead-only uses the bound; no lead and no settlement -> never (old code: t + 3 days)
t = s - timedelta(hours=2)
assert RL.known_at({"settled_utc": "2026-12-15T04:00:00Z", "lead_min": 120, "league": "NBA"}, t) == datetime(2026, 12, 15, 4, tzinfo=timezone.utc)
assert RL.known_at({"lead_min": 120, "league": "NHL"}, t) == s + timedelta(hours=4.5)
assert RL.known_at({"league": "NHL"}, t) == K.NEVER
# research_money: a row with no lead is never known (excluded from priors)
assert RM.known_t({"t": t.timestamp(), "lg": "NBA"}) == float("inf")
assert abs(RM.known_t({"t": t.timestamp(), "lead_h": 2, "lg": "NBA"}) - (s + timedelta(hours=4.3)).timestamp()) < 1e-6
print("test_known_time: OK")
import last50_report as L5
assert L5._lead_min("2026-12-15T22:00:00Z", "2026-12-16T01:00:00Z") == 180
assert L5._lead_min("x", None, 45) == 45.0 and L5._lead_min(None, None) is None
print("test_known_time lead: OK")
