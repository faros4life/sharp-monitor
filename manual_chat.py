"""Dec 14 (Peter: "Hr1 BM1. And all hr manual order go there" / "Anything manual goes there"): copy a MANUAL play to
the Manual Alerts Telegram chat. Chat id from TELEGRAM_MANUAL_CHAT_ID, else the private registry (linked once by
manual-chat-setup). Same bot token as the main chat. Never raises; True only when Telegram confirmed delivery."""
import json, os, urllib.request


def chat_id():
    c = (os.environ.get("TELEGRAM_MANUAL_CHAT_ID") or "").strip()
    if c:
        return c
    try:
        import registry
        d, _ = registry.read_json("health/manual_chat.json")
        return str((d or {}).get("chat_id") or "").strip()
    except Exception:
        return ""


def send(text):
    tok, chat = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(), chat_id()
    if not tok or not chat:
        print("manual chat: not configured", flush=True)
        return False
    import paid_data
    if paid_data.telegram_off():   # Dec 21 (Peter: "turn all telegram off") - logged, not sent
        print("TELEGRAM OFF: message not sent")
        return False
    try:
        import tg_format
        rich, plain = tg_format.decorate(text)
    except Exception:
        rich = plain = text
    for payload in ({"chat_id": chat, "text": rich[:3500], "parse_mode": "HTML"}, {"chat_id": chat, "text": plain[:3500]}):
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=json.dumps(payload).encode(),
                                         method="POST", headers={"Content-Type": "application/json"})
            if (json.loads(urllib.request.urlopen(req, timeout=15).read().decode()) or {}).get("ok"):
                return True
        except Exception:
            pass
    print("manual chat: send failed", flush=True)
    return False
