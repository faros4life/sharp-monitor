"""Dec 21 (Peter): PAID_DATA_OFF and TELEGRAM_OFF switch files - the committed files are present, the switches read
them, and with them on: no Telegram request is made by any sender, the sharp feed skips cleanly, and the watchdogs do
not report the planned silence of the paid feed as an outage (other gaps still reported). No network."""
import os, sys, urllib.request
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
# Dec 21 2:42 PM: The Odds API restored for Lane 1 paper tracking (Peter) - the repo file is gone; the switch itself is
# still tested with a temporary flag file.
import tempfile
_pf = tempfile.NamedTemporaryFile(delete=False, dir=os.environ.get("TMPDIR") or None); _pf.close()
ok("TELEGRAM_OFF committed", os.path.exists(os.path.join(ROOT, "TELEGRAM_OFF")))
os.environ["PAID_DATA_FLAG"] = _pf.name
os.environ["TELEGRAM_OFF_FLAG"] = os.path.join(ROOT, "TELEGRAM_OFF")
os.environ.update(TELEGRAM_BOT_TOKEN="t", TELEGRAM_CHAT_ID="c")
import paid_data
ok("switches on", paid_data.paid_off() and paid_data.telegram_off())
calls = []
urllib.request.urlopen = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(RuntimeError("no network"))
import executor, board_alerts, px_live, sharp_monitor, manual_chat
for name, fn in (("executor.tg", lambda: executor.tg("x")), ("board_alerts.tg", lambda: board_alerts.tg("x")),
                 ("px_live.tg_mirror", lambda: px_live.tg_mirror("x")), ("sharp_monitor.tg_mirror", lambda: sharp_monitor.tg_mirror("x")),
                 ("manual_chat.send", lambda: manual_chat.send("x"))):
    try:
        r = fn()
    except Exception:
        r = "raised"
    ok(f"{name} sends nothing", not calls and r in (None, False))
src = open("deadman.py").read()
ok("dead-man Telegram gated", "not paid_data.telegram_off()" in src)
r = sharp_monitor.run()
ok("sharp feed skips cleanly with paid data off", r is None and not calls)
import feed_watch
from datetime import datetime, timezone
now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
old = [{"status": "completed", "conclusion": "failure", "createdAt": "2026-12-20T10:00:00Z"}] * 3
bad = feed_watch.evaluate(now, old, [], [], 10, quota=100000, health={"last_fetch_ok_utc": "2026-12-20T10:00:00Z"})
ok("paid feed silence not an outage", not any(k.startswith(("FEED_", "QUOTA_")) for k in bad))
ok("other gaps still reported", "LIQ_GAP" in bad and "EXEC_GAP" in bad)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
