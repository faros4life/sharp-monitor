"""Dec 18 (Peter, 2:34 PM): STEAM NFL OVERS - independent paper strategy. Reproduces the verified 13-5 record from the real
alert history with the frozen rule, and pins the capture, notification, duplicate and switch behaviour. No network."""
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
for k in list(os.environ):
    if k.startswith("STEAM_"):
        os.environ.pop(k)
import steam_paper as sp
import clv_obs_audit as oa
import clv_ledger as cl
import sharp_archive   # Dec 24: the 45-day cut had dropped two of these games from alerts.json

# 1. Historical reproduction: first qualifying signal per game+market (any venue, alert order), both pricing flags,
#    pregame, NFL totals OVER, graded at the alert's after-fee price. Peter's verified record: 13-5, +35.56%.
al = sorted([a for a in sharp_archive.merged(oa.load("alerts.json")) if (a.get("alert_utc") or "") >= "2026-11-03"], key=lambda a: a["alert_utc"])
seen, rows = set(), []
for a in al:
    if not (a.get("pricing_bettable") is True and a.get("executable_book") is True):
        continue
    if a["alert_utc"] >= (a.get("start_utc") or "9"):
        continue
    k = sp.gm_key(a)
    if k in seen:
        continue
    seen.add(k)
    if sp.is_nfl_over(a) and a.get("result") in ("W", "L", "P") and a["alert_utc"] < "2026-12-18":
        rows.append(a)
w = sum(a["result"] == "W" for a in rows); l = sum(a["result"] == "L" for a in rows)
u = sum((cl.am_to_dec(a["price_after_fee"]) - 1) if a["result"] == "W" else (-1 if a["result"] == "L" else 0) for a in rows)
assert (w, l, len(rows)) == (13, 5, 18), (w, l, len(rows))
assert abs(100 * u / len(rows) - 35.56) < 0.1, 100 * u / len(rows)
print(f"reproduced: {w}-{l}, ROI {100 * u / len(rows):+.2f}% on {len(rows)} games")

# 2. Classification, lead window
assert sp.is_nfl_over({"sport": "NFL", "kind": "tot", "bet": "Over 44.5 (-110)"})
assert not sp.is_nfl_over({"sport": "NFL", "kind": "tot", "bet": "Under 44.5"})
assert not sp.is_nfl_over({"sport": "NCAAF", "kind": "tot", "bet": "Over 44.5"})
assert not sp.is_nfl_over({"sport": "NFL", "kind": "spr", "bet": "Bills -3"})

# 3. End to end through main(): capture, one PAPER ONLY note per trigger, never twice, first signal only
now = datetime.now(timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
def A(game, bet, book, paf, lead_h, mins_ago=3):
    return {"alert_utc": iso(now - timedelta(minutes=mins_ago)), "start_utc": iso(now + timedelta(hours=lead_h)),
            "sport": "NFL", "game": game, "bet": bet, "book_key": book, "kind": "tot", "price": paf, "price_after_fee": paf,
            "pricing_bettable": True, "executable_book": True, "point": 44.5}
alerts = [A("Buffalo Bills @ New England Patriots", "Over 44.5 (-110)", "prophetx", -112, 8),
          A("Buffalo Bills @ New England Patriots", "Over 45 (-105)", "novig", -105, 8, 2),          # same game+market: not first
          A("Seattle Seahawks @ Philadelphia Eagles", "Over 39.5 (-108)", "kalshi", -112, 30)]
store, sent = {}, []
class Reg:
    @staticmethod
    def read_json(p, timeout=15):
        return (json.loads(json.dumps(store[p])) if p in store else None, None if p in store else "http 404")
    @staticmethod
    def put_json(p, obj, msg="", tries=3):
        store[p] = json.loads(json.dumps(obj)); return True
class Ex:
    @staticmethod
    def tg_push(t, x): sent.append((t, x)); return True, True
    @staticmethod
    def push_manual(t, x): raise AssertionError("an NFL Overs paper note must never go to Manual Alerts")
class BB:
    @staticmethod
    def load():
        return [{"league": "NFL", "game": "Buffalo vs New England: Total Points", "alerted_utc": iso(now - timedelta(minutes=20)),
                 "line": 44.5, "depth_by_book": {"kalshi": {"this_side": 52000}, "novig": {"this_side": 31000}}}]
sys.modules["registry"], sys.modules["executor"], sys.modules["board_build"] = Reg, Ex, BB
sp.cross_lane = lambda rec: None
d = tempfile.mkdtemp(); cwd = os.getcwd(); os.chdir(d)
os.makedirs("rotation/forward"); os.makedirs("paper")
json.dump({"alerts": alerts}, open("alerts.json", "w")); json.dump({"certified": {}}, open("paper/clv_certified.json", "w"))
json.dump({"updated_utc": iso(now), "games": [{"lg": "NFL", "away": "Buffalo Bills", "home": "New England Patriots",
           "fair": {"t": {"Over": [44.5, -104]}},
           "books": {"prophetx": {"t": {"Over": [44.5, -110]}}, "novig": {"t": {"Over": [45.0, -105]}},
                     "pinnacle": {"t": {"Over": [44.5, -108]}}}}]}, open("odds_screen.json", "w"))
sp.FORWARD_FROM = iso(now - timedelta(days=1))
try:
    assert sp.main() == 0
    items = store[sp.STORE]["items"]
    nf = [r for r in items.values() if r.get("nfl_overs")]
    assert len(nf) == 3 and sum(1 for r in nf if r["first"]) == 2, "repeat on the same game+market is not first"
    b = next(r for r in nf if r["first"] and "Buffalo" in r["game"])
    assert b["screen"]["pinnacle_fair_over"] == {"line": 44.5, "price": -104}
    assert b["screen"]["venues"]["prophetx"]["after_fee_dec"], "executable after-fee price captured"
    assert b["depth"]["this_side_usd"] == {"kalshi": 52000, "novig": 31000}
    assert b["depth"]["freshness"] == "older than 5 min (indicative only)", b["depth"]
    assert b["depth"]["timing"] == "pre-signal", "read 20 min before a 3-min-old alert is pre-signal"
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    assert sp.depth_timing(t0, t0) == "pre-signal" and sp.depth_timing(t0 + timedelta(seconds=1), t0) == "post-signal"
    assert sp.depth_timing(t0, None) is None and sp.depth_timing(None, t0) is None
    assert sp.depth_bucket(45) == "within 60s" and sp.depth_bucket(200) == "1-5 min" and sp.depth_bucket(301).startswith("older")
    assert sp.depth_bucket(None) == "unknown"
    assert b["window_4_12h"] is True and next(r for r in nf if "Seattle" in r["game"])["window_4_12h"] is False
    assert all(t == "STEAM NFL OVERS - PAPER ONLY" and x.startswith("PAPER ONLY - NO BET") for t, x in sent), sent
    assert len(sent) == 2, "one note per FIRST signal (the Novig repeat sends nothing)"
    assert "Pinnacle fair: Over 44.5 -104" in sent[0][1] and "Depth (this side, pre-signal read, older than 5 min (indicative only))" in sent[0][1]
    assert sp.main() == 0 and len(sent) == 2, "a re-run never re-sends"
    summ = store[sp.STORE]["summary"]
    assert summ["NFL OVERS"]["pending"] == 2 and "window_4_12h" in summ["NFL OVERS"]
    dfr = summ["NFL OVERS"]["depth_freshness"]
    assert dfr == {"pre-signal": {"within 60s": 0, "1-5 min": 0, "older than 5 min (indicative only)": 1},
                   "post-signal": {"within 60s": 0, "1-5 min": 0, "older than 5 min (indicative only)": 0},
                   "no depth read": 1}, dfr
    # post-signal reads are kept apart; a record stored before "timing" existed gets it from its own times
    post = {"alert_utc": "2026-12-18T12:00:00Z", "depth": {"read_utc": "2026-12-18T12:00:40Z", "freshness": "within 60s",
                                                           "timing": "post-signal"}}
    legacy = {"alert_utc": "2026-12-18T12:00:00Z", "depth": {"read_utc": "2026-12-18T11:58:00Z", "freshness": "1-5 min"}}
    nodt = {"alert_utc": None, "depth": {"read_utc": "2026-12-18T11:58:00Z", "freshness": "unknown"}}
    s2 = sp.depth_freshness_summary([post, legacy, nodt, {"depth": {"why": "x"}}])
    assert s2["post-signal"]["within 60s"] == 1 and s2["pre-signal"]["1-5 min"] == 1, s2
    assert s2["no depth read"] == 1 and s2["timing unknown"] == 1, s2
    # one channel failing is reported on the other
    class Half:
        @staticmethod
        def tg_push(t, x): sent2.append((t, x)); return (True, False)
    sent2 = []
    res = sp.notify_nfl_over(b, Half())
    assert res == {"telegram": True, "ntfy": False} and sent2[-1][0] == "STEAM NFL OVERS NOTE NOT DELIVERED", sent2
    assert summ["_checkpoints"]["NFL OVERS"]["next"] == 10
    assert store[sp.STORE]["switches"]["STEAM_NFL_OVERS_LIVE"] is False, "live switch exists, default OFF"
    # no depth read -> said so, never assumed
    assert "no exchange depth read" in sp.depth_capture({"game": "Seattle Seahawks @ Philadelphia Eagles"}, BB.load(), now)["why"]
    # notes can be silenced; a conflict is named in the note
    os.environ["STEAM_NFL_OVERS_NOTIFY"] = "off"
    alerts.append(A("Dallas Cowboys @ Los Angeles Chargers", "Over 48.5 (-110)", "prophetx", -112, 6, 1))
    json.dump({"alerts": alerts}, open("alerts.json", "w"))
    sp.main(); assert len(sent) == 2
    os.environ.pop("STEAM_NFL_OVERS_NOTIFY")
    sp.cross_lane = lambda rec: "other"
    alerts.append(A("Denver Broncos @ Kansas City Chiefs", "Over 41.5 (-110)", "novig", -110, 9, 1))
    json.dump({"alerts": alerts}, open("alerts.json", "w"))
    sp.main(); assert len(sent) == 3 and "CONFLICT" in sent[-1][1], sent[-1]
    # records stored before NFL OVERS existed are classified on the next run, without a note
    old = {"id": "sharp|x", "gm": "old|x|tot", "game": "A @ B", "league": "NFL", "market": "tot", "bet": "Over 40.5 (-110)", "first": True, "strategy": "other",
           "rotation": "excluded", "alert_utc": iso(now - timedelta(hours=20)), "start_utc": iso(now - timedelta(hours=14))}
    store[sp.STORE]["items"]["sharp|x"] = old
    n0 = len(sent); sp.main()
    r = store[sp.STORE]["items"]["sharp|x"]
    assert r["nfl_overs"] is True and r["window_4_12h"] is True and len(sent) == n0
finally:
    os.chdir(cwd)
print("test_steam_nfl_overs: OK")
