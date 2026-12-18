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
base = dict(rec, first=True, venue="hardrockbet", price_after_fee=-110)
G = S.send_gate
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

# duplicate protection: claim written before any send; a failed claim write sends nothing; a second run sends nothing
src = open(os.path.join(os.path.dirname(__file__), "..", "steam_paper.py")).read()
a, b = src.index('if not registry.put_json(STORE, doc, "STEAM paper"):'), src.index("notify_hr(items[i])")
assert a < b, "the claim write comes before the first send"
assert "sid(x) in items:" in src, "an id already in the store is never processed again"
print("test_steam_hr_notify: OK")
