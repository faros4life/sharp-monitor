"""Dec 10 (Peter, priority 1): BM1 reconstruction on the live feed - replay of archived minutes through the watcher's
own trigger code. OFFLINE: a synthetic archive, nothing downloaded."""
import gzip
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bm1_reconstruct as rc
import board_move as bm

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


T0 = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
Z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
START = T0 + timedelta(hours=6)


def ev(t, pin_over, hr_over, hr_key="hardrockbet"):
    def bk(key, o, u):
        return {"key": key, "markets": [{"key": "totals", "last_update": Z(t), "outcomes": [
            {"name": "Over", "price": o, "point": 230.5}, {"name": "Under", "price": u, "point": 230.5}]}]}
    po = 1 / pin_over
    pu = 1 / (1 - pin_over) if pin_over < 1 else 2
    return {"id": "ev1", "commence_time": Z(START), "home_team": "Boston Celtics", "away_team": "Miami Heat",
            "bookmakers": [bk("pinnacle", round(1 / pin_over * 0.98, 3), round(1 / (1 - pin_over) * 0.98, 3)),
                           bk(hr_key, round(1 / hr_over * 0.96, 3), round(1 / (1 - hr_over) * 0.96, 3))]}


d = tempfile.mkdtemp()
cwd = os.getcwd()
os.chdir(d)
try:
    os.makedirs("art/1/odds_minutes")
    for m in range(0, 40):
        t = T0 + timedelta(minutes=m)
        p = 0.50 if m < 30 else 0.53          # Pinnacle Over 50% -> 53% at minute 30; Hard Rock stays at 50%
        doc = {"sport": "bm1_basketball_nba_ev1", "recv_utc": Z(t), "events": [ev(t, p, 0.50)]}
        with gzip.open(f"art/1/odds_minutes/bm1_basketball_nba_ev1-{Z(t).replace(':', '')}.json.gz", "wt") as fh:
            json.dump(doc, fh)
    runs = [("1", T0 - timedelta(minutes=1), T0 + timedelta(minutes=45))]
    alerts = [{"league": "NBA", "market": "total", "side": "OVER", "game": "Miami Heat @ Boston Celtics",
               "start_utc": Z(START), "alerted_utc": Z(T0 - timedelta(hours=2)), "book": "kalshi", "key": "k1"}]
    trig, index, closes, ev_teams = rc.replay(runs, rc.Board(alerts))
    ok("the archived minutes reproduce the live trigger (Pinnacle +3 pts, Hard Rock behind, Board money same side)",
       len(trig) == 1 and trig[0]["side"] == "OVER" and trig[0]["utc"] == Z(T0 + timedelta(minutes=30)), trig)
    ok("...one flag per game-direction", sum(1 for x in trig if x["gd"] == ["ev1", "total", "OVER"]) == 1)
    ok("the archive index records Hard Rock present", all(x[3]["hr"] for x in index["ev1"]))
    ok("the live feed's last pre-game Pinnacle is kept as the close", ("ev1", "total", 230.5) in closes)
    trig2, *_ = rc.replay(runs, rc.Board([dict(alerts[0], alerted_utc=Z(T0 + timedelta(hours=1)))]))
    ok("a Board alert that came AFTER the minute is not used (no look-ahead)", trig2 == [], trig2)
    trig3, *_ = rc.replay(runs, rc.Board([dict(alerts[0], side="UNDER")]))
    # the archive before Dec 9 15:22 UTC carries Hard Rock as "hardrockbet_fl"
    os.makedirs("art/2/odds_minutes")
    for m in range(0, 40):
        t = T0 + timedelta(minutes=m)
        doc = {"sport": "bm1_basketball_nba_ev1", "recv_utc": Z(t), "events": [ev(t, 0.50 if m < 30 else 0.53, 0.50,
                                                                                  "hardrockbet_fl")]}
        with gzip.open(f"art/2/odds_minutes/bm1_basketball_nba_ev1-{Z(t).replace(':', '')}.json.gz", "wt") as fh:
            json.dump(doc, fh)
    trig4, *_ = rc.replay([("2", runs[0][1], runs[0][2])], rc.Board(alerts))
    ok("Hard Rock archived under the old key 'hardrockbet_fl' is read (instrument fix)", len(trig4) == 1, trig4)
    ok("Board money on the other side: no trigger", trig3 == [], trig3)
    ok("canonical game key ignores name spelling", rc.gkey("NBA", "Miami Heat @ Boston Celtics", "total", "OVER")
       == rc.bt_key({"lg": "NBA", "market": "totals", "side": "Over", "n1": "Boston Celtics", "n2": "Miami Heat"}))
    b, bo, lo = rc.compare([{"lg": "NBA", "market": "totals", "side": "Over", "n1": "Boston Celtics", "n2": "Miami Heat",
                             "start": Z(START), "move_utc": Z(T0 + timedelta(minutes=27))}], trig)
    ok("backtest vs live: matched as BOTH", len(b) == 1 and not bo and not lo, (b, bo, lo))
    r = rc.miss_reason(rc.bt_key({"lg": "NBA", "market": "totals", "side": "Over", "n1": "Boston Celtics",
                                  "n2": "Miami Heat"}),
                       {"move_utc": Z(datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)), "start": Z(START), "lg": "NBA"},
                       index, runs, ev_teams, {})
    ok("a backtest trigger while no watcher ran: 'watcher not running'", r == "watcher not running at that minute", r)
    r2 = rc.miss_reason(("NBA", frozenset(["BOS", "MIA"]), "total", "OVER"),
                        {"move_utc": Z(datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc)), "start": Z(START), "lg": "NBA"},
                        index, [("x", datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc),
                                 datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc))], ev_teams, {})
    ok("a game not polled near the trigger is named as such (not blamed on Hard Rock)", "not polled" in r2, r2)
finally:
    os.chdir(cwd)
    shutil.rmtree(d, ignore_errors=True)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
