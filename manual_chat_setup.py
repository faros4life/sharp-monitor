"""Dec 14 (Peter: "Manual alert chat"). One-off: find the Telegram group titled "Manual Alerts" that Peter created and
added the alert bot to, store its chat id in the PRIVATE registry (health/manual_chat.json), and post a confirmation
there. Logs print counts only - never the chat id or the token."""
import json, os, sys, urllib.request
import registry
tok = os.environ["TELEGRAM_BOT_TOKEN"].strip()
def call(method, payload=None):
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/{method}",
                                 data=json.dumps(payload or {}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
ups = call("getUpdates", {"allowed_updates": ["message", "my_chat_member"]}).get("result") or []
chats = {}
for u in ups:
    for k in ("message", "my_chat_member", "edited_message"):
        c = ((u.get(k) or {}).get("chat") or {})
        if c.get("type") in ("group", "supergroup") and "manual" in (c.get("title") or "").lower():
            chats[c["id"]] = c.get("title")
print(f"updates: {len(ups)}  matching groups: {len(chats)}")
if len(chats) != 1:
    print("NEED exactly one group titled 'Manual Alerts' with the bot in it and a recent message"); sys.exit(1)
cid = next(iter(chats))
ok = call("sendMessage", {"chat_id": cid, "text": "✅ Manual Alerts connected. Only MANUAL PLAY alerts come here."}).get("ok")
print(f"confirmation sent: {bool(ok)}")
saved = registry.put_json("health/manual_chat.json", {"chat_id": cid}, message="manual alert chat")
print(f"saved: {bool(saved)}")
sys.exit(0 if ok and saved else 1)
