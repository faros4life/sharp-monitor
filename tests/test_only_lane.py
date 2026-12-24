"""Dec 24 (Peter: "i want to make sure this is the only thing on"): with every switch ON, only the lane named in LIVE_ONLY_LANE
can reach a venue; a missing or empty file stops all of them."""
import glob, os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
for k in ("EXEC_LIVE", "EXEC_BOARD_LIVE", "EXEC_12K_LIVE", "EXEC_BM1_LIVE", "EXEC_R1_LIVE", "EXEC_DOGS_LIVE", "EXEC_NCS_LIVE", "EXEC_NOVIG_SUBMIT"):
    os.environ[k] = "on"
os.environ.pop("EXEC_ONLY_LANE", None)
import book_live, executor as ex, px_live
f = 0
def ok(n, c, x=""):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
SENT = []
for m, n in ((px_live, "place"), (book_live, "kalshi_place"), (book_live, "pmus_place"), (book_live, "novig_place")):
    setattr(m, n, lambda *a, _n=n, **k: SENT.append(_n) or {"status": "error", "reason": "test"})
ex.tg = ex.push = lambda *a, **k: True; ex.tg_push = lambda *a, **k: (True, True); ex.push_manual = lambda *a, **k: True
ex.refusal_first = lambda *a, **k: False
ok("the committed file names MISPRICE", open("LIVE_ONLY_LANE").read().strip() == "misprice" and ex.only_lane() == "misprice")
def R(src, book="novig"):
    return {"play": {"source": src, "sport": "NBA", "game": "A Cats @ B Dogs", "bet": "Under 200.5 (-110)", "play_key": f"{src}|k", "start_utc": "2030-01-01T00:00:00Z"},
            "live": {"go": True, "lane": src, "book": book, "risk": 220.0, "line": 200.5, "shown": -110, "px": {"buy": [], "thr": -110}, "ids": {}},
            "entry": {"price_after_fee": -110, "book_key": "novig"}, "books": {}, "verdict": "WOULD PLACE"}
others = [l for l in ex.LANE_NAME if l != "misprice"] + ["muse"]
for l in others:
    for bk in ("prophetx", "novig", "kalshi"):
        a, b, c = ex.live_order(R(l, bk)), ex.live_order_other(R(l, bk)), ex.rest_bid(R(l, bk))
        ok(f"{l} on {bk}: refused at all three senders", all(x.get("status") == "refused" and "LOCKED" in x["reason"] for x in (a, b, c)), (a, b, c))
ok("nothing reached a venue", SENT == [], SENT)
x = R("board"); x["live"]["lane"] = "misprice"; ok("another lane cannot borrow the name", "LOCKED" in (ex.only_lane_why(x) or ""))
ok("MISPRICE itself is not locked", ex.only_lane_why(R("misprice")) is None or "misprice" not in ex.LANE_NAME)
ok("lanes_live lists nothing else", ex.lanes_live() <= {"misprice"}, ex.lanes_live())
real = os.path.join(ROOT, "LIVE_ONLY_LANE"); txt = open(real).read(); od = ex.os.path.dirname
ex.os.path.dirname = lambda p: "/nonexistent"
try: ok("file missing: NO lane may bet", ex.only_lane() == "none" and ex.only_lane_why(R("misprice")) and ex.only_lane_why(R("rules")))
finally: ex.os.path.dirname = od
yml = "".join(open(p).read() for p in glob.glob(".github/workflows/*.yml")); ok("no workflow can bypass the lock", "EXEC_ONLY_LANE" not in yml)
s = open("executor.py").read(); senders = {}
for m in re.finditer(r"(px_live\.place|book_live\.(?:novig|kalshi|pmus)_place)\(", s):
    if s[s.rfind("\n", 0, m.start()) + 1:m.start()].strip().startswith(("res =", "return")):
        senders[re.findall(r"^def (\w+)\(", s[:m.start()], re.M)[-1]] = 1
ok("only these three functions send orders", set(senders) == {"live_order", "live_order_other", "rest_bid"}, senders)
sys.exit(1 if f else 0)
