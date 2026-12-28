"""Dec 3: catch-window logger (paper only) - events open on fair-or-better, close with reason, against-moves logged."""
import os, json, tempfile
from datetime import datetime, timedelta, timezone
d = tempfile.mkdtemp(); os.chdir(d)
import sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) if "__file__" in dir() else ".")
import catch_window as cw
now = datetime(2026, 12, 3, 23, 20, tzinfo=timezone.utc); tip = now + timedelta(minutes=40)
sig = {"id": "NBA|A @ B|tot|Under|220.5", "src": "alert", "label": "NBA", "game": "A @ B", "kind": "tot", "side": "Under",
       "point": 220.5, "start": cw.iso(tip), "alert_af": -114}   # -110 on Novig costs about -113 to take
def ev(pin_u, pin_o, nv_u, pin_pt=220.5):
    return [{"away_team": "A", "home_team": "B", "commence_time": cw.iso(tip), "bookmakers": [
        {"key": "pinnacle", "markets": [{"key": "totals", "outcomes": [{"name": "Over", "point": pin_pt, "price": pin_o}, {"name": "Under", "point": pin_pt, "price": pin_u}]}]},
        {"key": "novig", "markets": [{"key": "totals", "outcomes": [{"name": "Over", "point": 220.5, "price": -110}, {"name": "Under", "point": 220.5, "price": nv_u}]}]}]}]
seq = [ev(-105, -105, -110), ev(-125, +105, -110), ev(-125, +105, -125)]
cw.sm.http_get = lambda path, params: (seq.pop(0), 4000000)
st = {"open": {}, "against": [], "last": {}, "counts": {}, "credits_by_day": {}}
cr = {"used": 0, "remaining": None}
cw.poll_once([sig], st, cr, now)                        # fair 0.50 vs novig -110 (0.524): no event
assert not st["open"]
cw.poll_once([sig], st, cr, now + timedelta(seconds=45))  # Pinnacle under to -125: fair ~0.545 > 0.524 -> STALE opens
e = st["open"]["NBA|A @ B|tot|Under|220.5|novig"]; assert e["kind"] == "STALE" and e["edge_open_pts"] > 0 and e["bid_live_current_rules"]
cw.poll_once([sig], st, cr, now + timedelta(seconds=90))  # novig follows to -125 -> closes venue_moved, 45 s
assert not st["open"]
r = [json.loads(l) for l in open(cw.EVENTS)]
assert r[0]["ended"] == "venue_moved" and r[0]["duration_s"] == 45, r
# against: Pinnacle under falls from -125 to +105
seq2 = [ev(+105, -125, -125)]
cw.sm.http_get = lambda path, params: (seq2.pop(0), 4000000)
cw.poll_once([sig], st, cr, now + timedelta(seconds=135))
assert st["against"] and st["against"][0]["drop_pts"] > 0.5
cw.sweep_tips(st, tip + timedelta(minutes=1))
assert json.loads(open(cw.EVENTS).read().splitlines()[-1])["type"] == "against"
assert cr["used"] == 12
print("catch window: OK")
# a manual bet whose game is no longer on the board is dropped, not polled all day
st2 = {"open": {}, "against": [], "last": {}, "counts": {}, "credits_by_day": {}}
man = dict(sig, id="NBA|C @ D|tot|Under|200.5", src="manual", game="C @ D", start=None)
cw.sm.http_get = lambda path, params: ([], 4000000)
cw.poll_once([man], st2, cr, now)
assert st2["starts"][man["id"]] == "gone"
print("catch window manual drop: OK")
