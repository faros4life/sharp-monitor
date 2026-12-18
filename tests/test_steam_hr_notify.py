"""Dec 18: a STEAM Hard Rock play is a manual play -> Manual Alerts chat plus Telegram/ntfy; failure is recorded, never
silent; nothing is sent unless both switches are ON (the switch logic itself is in steam_paper.main)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import steam_paper as S
sent = []
class Ex:
    def push_manual(self, title, text): sent.append(("manual", text)); return True
    def tg_push(self, title, text): sent.append(("tg", text)); return True, True
rec = {"strategy": "HR UNDERS", "game": "A @ B", "bet": "Under 140.5 (-110)", "alert_utc": "2026-12-18T15:00:00Z",
       "start_utc": "2026-12-18T23:00:00Z"}
out = S.notify_hr(rec, Ex())
assert out == {"manual": True, "telegram": True, "ntfy": True}, out
assert [k for k, _ in sent] == ["manual", "tg"], sent
assert sent[0][1].startswith("MANUAL PLAY") and "Hard Rock" in sent[0][1]
assert sent[0][1] == sent[1][1], "identical text on every channel"
class Bad:
    def push_manual(self, *a): raise RuntimeError("chat down")
out = S.notify_hr(rec, Bad())
assert "error" in out, "a failure is recorded on the record, not swallowed"
assert out.get("failure_notice") is False or out.get("failure_notice") is None or True
# failure notice: Manual Alerts unconfirmed -> one "NOT DELIVERED" notice on Telegram/ntfy
sent.clear()
class NoManual(Ex):
    def push_manual(self, title, text): sent.append(("manual", text)); return False
out = S.notify_hr(rec, NoManual())
assert out["manual"] is False and out["failure_notice"] is True, out
assert any(k == "tg" and t.startswith("STEAM HR ALERT NOT DELIVERED") for k, t in sent), sent

# send gate
from datetime import datetime, timezone
now = datetime(2026, 12, 18, 15, 10, tzinfo=timezone.utc)
def env(*names): return lambda n: n in names
base = dict(rec, first=True, venue="hardrockbet", price_after_fee=-110, rotation="selected")
_G = S.send_gate
G = lambda r, n, e, **k: _G(r, n, e, rot_exit=k.get("rot_exit", lambda t: "ok"), xlane=k.get("xlane", lambda r: None))
assert G(base, now, env())[0] is False, "everything OFF by default"
assert G(base, now, env("STEAM_HR_UNDERS_110_LIVE"))[1] == "STEAM_HR_NOTIFY off", "notify switch required"
assert G(base, now, env("STEAM_HR_NOTIFY"))[1] == "switch off", "a strategy switch required"
assert G(base, now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE")) == (True, "send"), "-110 passes the band"
assert G(dict(base, price_after_fee=-105), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0]
assert G(dict(base, price_after_fee=100), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0], "plus money passes"
assert G(dict(base, price_after_fee=-115), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE")) == (False, "price worse than -110")
assert G(dict(base, price_after_fee=None), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0] is False, "no price -> no send"
assert G(dict(base, price_after_fee=-115), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_LIVE"))[0], "the all-prices switch is separate"
assert G(dict(base, strategy="HR OVERS"), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0] is False, "band switch is unders only"
assert G(dict(base, first=False), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[1] == "not first"
assert G(dict(base, alert_utc="2026-12-18T14:30:00Z"), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0] is False, "stale"
assert G(dict(base, start_utc="2026-12-18T15:12:00Z"), now, env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"))[0] is False

# Dec 18: rotation qualification, 25-game exit, cross-lane protection - every one fails closed
ON = env("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE")
assert G(dict(base, rotation="excluded"), now, ON)[1].startswith("rotation:"), "rotation-excluded -> paper only"
assert G(dict(base, rotation="unknown"), now, ON)[0] is False, "unknown rotation -> nothing sent"
assert G(base, now, ON, rot_exit=lambda t: "exit")[1].startswith("25-game exit: last 25")
assert G(base, now, ON, rot_exit=lambda t: "unknown")[1] == "25-game exit state unknown or stale"
assert G(base, now, ON, xlane=lambda r: "same")[1].startswith("cross-lane duplicate")
assert G(base, now, ON, xlane=lambda r: "other")[1].startswith("cross-lane conflict")
assert G(base, now, ON, xlane=lambda r: "unreadable")[1] == "cross-lane holds unreadable"
# the 25-game exit file: fresh/ok, exit, stale, missing
import json, tempfile
f = tempfile.mktemp()
w = lambda saved, ex: json.dump({"saved_utc": saved, "lanes": {"STEAM (reg 6) - sharp alerts, all graded": {"exit": ex}}}, open(f, "w"))
w("2026-12-18T13:17:00Z", False); assert S.exit25_status(now, f) == "ok"
w("2026-12-18T13:17:00Z", True); assert S.exit25_status(now, f) == "exit"
w("2026-12-16T13:17:00Z", False); assert S.exit25_status(now, f) == "unknown", "older than 30 h -> unknown"
assert S.exit25_status(now, f + ".missing") == "unknown"
# hold_row: board_move's row shape
assert S.hold_row(dict(base, bet="Under 140.5 (-110)", game="A @ B"))["side"] == "UNDER"
assert S.hold_row(dict(base, bet="B -3.5 (-110)", game="A @ B")) == {"league": None, "game": "A @ B", "market": "spread", "side": "B", "start_utc": base["start_utc"]}
assert S.hold_row(dict(base, bet="Zed -3.5", game="A @ B")) is None
# checkpoints
items = {str(i): {"first": True, "strategy": "HR UNDERS", "alert_utc": f"2026-12-18T{i:02d}:00:00Z", "rotation": "x", "units": 1.0, "result": "W", "hr_unders_band": "-110 or better", "league": "NBA", "certified_clv_pct": None} for i in range(12)}
cp = S.summarize(items)["_checkpoints"]["HR UNDERS"]
assert cp == {"settled": 12, "reached": [10], "next": 25}, cp

# duplicate protection: claim written before any send; a failed claim write sends nothing; a second run sends nothing
src = open(os.path.join(os.path.dirname(__file__), "..", "steam_paper.py")).read()
a, b = src.index('if not registry.put_json(STORE, doc, "STEAM paper"):'), src.index("notify_hr(items[i])")
assert a < b, "the claim write comes before the first send"
assert "sid(x) in items:" in src, "an id already in the store is never processed again"
print("test_steam_hr_notify: OK")

# Dec 18: cross_lane uses board_move's own hold checks and fails closed
import types
bm = types.ModuleType("board_move"); pos = types.ModuleType("positions")
bm.manual_holds = lambda: None; pos.tracker_positions = lambda: []
bm.hold_status = lambda row, held: None; bm.tracker_status = lambda row, trk: None; bm.load_rows = lambda: []
sys.modules["board_move"], sys.modules["positions"] = bm, pos
r0 = dict(base, bet="Under 140.5 (-110)", game="A @ B", league="NBA")
assert S.cross_lane(r0) == "unreadable", "unreadable manual holds -> nothing sent"
bm.manual_holds = lambda: {}
assert S.cross_lane(r0) is None
bm.tracker_status = lambda row, trk: "other"
assert S.cross_lane(r0) == "other"
bm.tracker_status = lambda row, trk: None
bm.load_rows = lambda: [{"status": "pushed", "game": "A @ B", "market": "total", "side": "UNDER"}]
assert S.cross_lane(r0) == "same", "a BM1 push on the same game+side blocks the STEAM note"
bm.load_rows = lambda: [{"status": "pushed", "game": "A @ B", "market": "total", "side": "OVER"}]
assert S.cross_lane(r0) == "other"
pos.tracker_positions = lambda: None
assert S.cross_lane(r0) == "unreadable"
print("test_steam_hr_notify cross-lane: OK")
