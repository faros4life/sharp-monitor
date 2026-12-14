"""Dec 14 (Peter: "Anything manual goes there"): every manual alert copies to the Manual Alerts chat; manual_chat sends
only to that chat and never raises."""
import os, sys, json
os.environ.update(TELEGRAM_BOT_TOKEN="tok", TELEGRAM_CHAT_ID="main", TELEGRAM_MANUAL_CHAT_ID="manual")
import manual_chat, urllib.request
sent = []
class R:
    def read(s): return b'{"ok": true}'
def fake(req, timeout=0):
    sent.append(json.loads(req.data)["chat_id"]); return R()
urllib.request.urlopen = fake
fails = 0
def ok(n, c):
    global fails
    print(("PASS  " if c else "FAIL  ") + n); fails += (not c)
ok("send goes to the manual chat only", manual_chat.send("x") and sent == ["manual"])
def boom(*a, **k): raise OSError("down")
urllib.request.urlopen = boom
ok("a network failure returns False, never raises", manual_chat.send("x") is False)
sm, bm = open("sharp_monitor.py").read(), open("board_move.py").read()
i = sm.index('headline=f"\\U0001F6A8 HR1 BET NOW')
ok("HR1 BET NOW copies to the manual chat", "manual_chat.send(" in sm[i:i + 1500])
ok("sharp_monitor copies HR1 only - HR edge/misprice stay out (Peter Dec 14: no edge, -17.5% ROI)", sm.count("manual_chat.send(") == 1)
ok("BM1 manual push copies to the manual chat", bm.count("manual_chat.send(") == 1)
ok("12K manual play copies to the manual chat", "manual_chat.send(" in open("feed_watch.py").read())
ok("HR edge scanner does NOT copy to the manual chat", "manual_chat.send(" not in open("hr_scanner.py").read())
ok("sharp-monitor workflow can read the registry", "REGISTRY_TOKEN" in open(".github/workflows/sharp-monitor.yml").read())
print(f"{8 - fails} passed, {fails} failed")
sys.exit(1 if fails else 0)
