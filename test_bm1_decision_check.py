"""Dec 14: BM1 decision record + the unexplained-alert check."""
import json
from datetime import datetime, timezone
import bm1_decision_check as ck
import executor as ex
n = [0, 0]
def ok(name, c, info=""):
    n[0 if c else 1] += 1
    print(("PASS " if c else "FAIL ") + name + ("" if c else "  " + str(info)))
now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
def fl(game, bet, mk, side, start, st="to_bot"):
    return {"league": "NFL", "game": game, "bet": bet, "market": mk, "side": side, "start_utc": start, "utc": "2026-12-13T15:00:00Z", "status": st}
f1 = fl("A @ B", "Over 40 (-105)", "total", "OVER", "2026-12-13T18:00:00Z")
ok("a started flag with no order and no decision is listed", len(ck.unexplained([f1], {}, [], now)) == 1)
ok("a decision line explains it", ck.unexplained([f1], {"NFL|A @ B|total|OVER": {"kind": "none"}}, [], now) == [])
ok("an order in the registry explains it (lane prefix ok)", ck.unexplained([f1], {}, ["bm1|NFL|A @ B|total|OVER"], now) == [])
ok("not yet started is not judged", ck.unexplained([fl("C @ D", "Over 40 (-105)", "total", "OVER", "2026-12-14T20:00:00Z")], {}, [], now) == [])
ok("flags not handed to the bot are not judged", ck.unexplained([fl("A @ B", "Over 40 (-105)", "total", "OVER", "2026-12-13T18:00:00Z", st="held_same_side")], {}, [], now) == [])
ok("moneyline key uses the team", ck.flag_key({"league": "NHL", "game": "X @ Y", "market": "moneyline", "bet": "Y ML (-130)", "side": "Y"}) == "NHL|X @ Y|side|Y")
ok("old flags past the look-back are not judged", ck.unexplained([fl("E @ F", "Over 40 (-105)", "total", "OVER", "2026-12-01T18:00:00Z")], {}, [], now) == [])
saved = {}
class R:
    @staticmethod
    def enabled(): return True
    @staticmethod
    def read_json(p): return saved.get("doc"), (None if "doc" in saved else "http 404")
    @staticmethod
    def put_json(p, o, m="x", tries=3): saved["doc"] = o; saved["path"] = p; return True
_r = ex.registry; ex.registry = R
p = {"sport": "NFL", "game": "A @ B", "bet": "Over 40 (-105)", "start_utc": "2026-12-13T18:00:00Z"}
ok("decision record is written", ex.bm1_decision(p, "none", "no fill - price gate") is True and saved["path"] == "health/bm1_decisions.json")
ok("keyed like the registry, reason kept, no money fields", "NFL|A @ B|total|OVER" in saved["doc"]["items"] and set(saved["doc"]["items"]["NFL|A @ B|total|OVER"]) == {"kind", "why", "utc", "start_utc"})
class Bad(R):
    @staticmethod
    def read_json(p): return None, "http 500"
ex.registry = Bad; saved.clear()
ok("an unreadable store is never overwritten", ex.bm1_decision(p, "none", "x") is False and not saved)
class Boom(R):
    @staticmethod
    def read_json(p): raise RuntimeError("down")
ex.registry = Boom
ok("a registry failure never raises into the alert", ex.bm1_decision(p, "none", "x") is False)
ex.registry = _r
print(f"{n[0]} passed, {n[1]} failed")
raise SystemExit(1 if n[1] else 0)
