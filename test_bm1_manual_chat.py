"""Dec 14 (Peter: "Manual alert chat"): every BM1 MANUAL PLAY also goes to TELEGRAM_MANUAL_CHAT_ID; nothing else does."""
import os, sys, json
os.environ.update(TELEGRAM_BOT_TOKEN="tok", TELEGRAM_CHAT_ID="main", TELEGRAM_MANUAL_CHAT_ID="manual")
import executor as ex
sent = []
class R:
    def __init__(s, b): s.b = b
    def read(s): return s.b
def fake(req, timeout=0):
    if "telegram" in req.full_url:
        sent.append(json.loads(req.data)["chat_id"]); return R(b'{"ok": true}')
    return R(b"")
ex.urllib.request.urlopen = fake
fails = 0
def ok(n, c):
    global fails
    print(("PASS  " if c else "FAIL  ") + n); fails += (not c)
ok("push_manual goes to the manual chat", ex.push_manual("T", "b") and sent == ["manual"])
sent.clear(); ex.tg("x")
ok("an ordinary Telegram message stays in the main chat", sent == ["main"])
sent.clear(); ex.push("T", "b")
ok("an ordinary push never reaches the manual chat", "manual" not in sent)
os.environ.pop("TELEGRAM_MANUAL_CHAT_ID"); sent.clear()
import registry; registry.read_json = lambda path, timeout=15: (None, "unreadable")
ok("unset manual chat: nothing sent, no error", ex.push_manual("T", "b") is False and sent == [])
src = open("executor.py").read()
ok("bm1_alert calls push_manual only for kind manual",
   'if kind == "manual":   # Dec 14' in src and src.count("push_manual(") == 2)
registry.read_json = lambda path, timeout=15: ({"chat_id": -100123}, None)
sent.clear()
ok("registry-linked chat is used when the secret is unset", ex.push_manual("T", "b") and sent == ["-100123"])
ok("workflow passes the secret", "secrets.TELEGRAM_MANUAL_CHAT_ID" in open(".github/workflows/executor-dry-run.yml").read())
print(f"{7 - fails} passed, {fails} failed")
sys.exit(1 if fails else 0)
