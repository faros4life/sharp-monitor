"""Nov 30: an evicted state cache is rebuilt from alerts.json; the HR1 push record must survive it."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("ODDS_API_KEY", "x")
import sharp_monitor as sm

row = {"start_utc": "2026-11-28T21:00:00Z", "game": "Delaware Blue Hens @ Stony Brook Seawolves", "sport": "CBB",
       "bet": "Stony Brook Seawolves -5.5 (-110)", "book": "Hard Rock", "book_key": "hardrockbet", "kind": "spreads",
       "alert_utc": "2026-11-28T13:10:30Z", "price": -110, "point": -5.5, "sent_to_phone": True,
       "hr1_pushed": True, "hr1_verified": False, "hr1_verify_status": "unverified", "hr1_verify_why": "no other book"}
plain = dict(row, game="A @ B", bet="B -3.5 (-110)", point=-3.5, hr1_pushed=False,
             hr1_verified=None, hr1_verify_status=None, hr1_verify_why=None)

with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "alerts.json")
    json.dump({"alerts": [row, plain], "all_alerts": []}, open(p, "w"))
    os.environ["ALERTS_FILE"] = p
    st = {"log": [], "sent": []}
    sm.restore_state(st)
    by = {e["game"]: e for e in st["log"]}
    e = by[row["game"]]
    assert e.get("hr1") is True, e
    assert e["hr1_verify_status"] == "unverified" and e["hr1_verified"] is False and e["hr1_verify_why"]
    q = by["A @ B"]
    assert "hr1" not in q and "hr1_verify_status" not in q and "hr1_verified" not in q, q
print("test_restore_hr1: ok")
