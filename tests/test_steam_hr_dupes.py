"""Dec 18: STEAM Hard Rock manual notes - claimed in the store before sending; a failed claim sends nothing; a re-run
never re-sends; the -110 band switch sends only -110 or better. End to end through steam_paper.main. No network."""
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
for k in list(os.environ):
    if k.startswith("STEAM_"):
        os.environ.pop(k)
import steam_paper as sp

now = datetime.now(timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
def A(game, bet, paf):
    return {"alert_utc": iso(now - timedelta(minutes=5)), "start_utc": iso(now + timedelta(hours=3)), "sport": "NBA",
            "game": game, "bet": bet, "book_key": "hardrockbet", "kind": "tot", "price": paf, "price_after_fee": paf,
            "pricing_bettable": True, "executable_book": True, "point": 220.5}
alerts = [A("A @ B", "Under 220.5 (-110)", -110), A("C @ D", "Under 210.5 (-115)", -115)]
store, sent, fail_writes = {}, [], [0]
class Reg:
    @staticmethod
    def read_json(p, timeout=15):
        return (json.loads(json.dumps(store[p])) if p in store else None, None if p in store else "http 404")
    @staticmethod
    def put_json(p, obj, msg="", tries=3):
        if fail_writes[0]:
            fail_writes[0] -= 1
            return False
        store[p] = json.loads(json.dumps(obj)); return True
class Ex:
    @staticmethod
    def push_manual(t, x): sent.append(x); return True
    @staticmethod
    def tg_push(t, x): return True, True
sys.modules["registry"] = Reg
sys.modules["executor"] = Ex
d = tempfile.mkdtemp(); cwd = os.getcwd(); os.chdir(d)
os.makedirs("rotation/forward"); os.makedirs("paper")
json.dump({"alerts": alerts}, open("alerts.json", "w")); json.dump({"certified": {}}, open("paper/clv_certified.json", "w"))
sp.FORWARD_FROM = iso(now - timedelta(days=1))
os.environ.update(STEAM_HR_NOTIFY="on", STEAM_HR_UNDERS_110_LIVE="on")
try:
    fail_writes[0] = 1
    assert sp.main() == 1 and sent == [], "claim write failed -> nothing sent"
    assert sp.main() == 0 and len(sent) == 1 and "A @ B" in sent[0], ("one note, -110 only", sent)
    it = {r["game"]: r for r in store[sp.STORE]["items"].values()}
    assert it["A @ B"]["notify"]["state"] == "sent" and it["A @ B"]["notify"]["result"]["manual"] is True
    assert it["C @ D"]["notify"] == {"state": "not sent", "why": "price worse than -110"}
    assert sp.main() == 0 and len(sent) == 1, "a re-run never re-sends"
    assert store[sp.STORE]["switches"]["STEAM_HR_UNDERS_110_LIVE"] is True
finally:
    os.chdir(cwd)
    for k in ("STEAM_HR_NOTIFY", "STEAM_HR_UNDERS_110_LIVE"):
        os.environ.pop(k, None)
print("test_steam_hr_dupes: OK")
