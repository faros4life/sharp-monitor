"""Dec 10 (Peter, item 6): BM1 operational reliability - feed freshness, market coverage, trigger evaluations,
execution latency and notification delivery; immediate alerts; zero qualifying triggers kept apart from an inability to
evaluate them. OFFLINE - nothing is sent, polled or placed."""
import inspect
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_move as bm
import lane_watch as lw

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
Z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")


def resp(eid, pin_lu, hr_lu, hr=True, ml=False):
    """One Odds API event-odds response: Pinnacle and (optionally) Hard Rock, a total and maybe a moneyline."""
    def book(key, lu, over, under, home, away):
        mk = [{"key": "totals", "outcomes": [{"name": "Over", "point": 6.0, "price": over},
                                              {"name": "Under", "point": 6.0, "price": under}]}]
        if ml:
            mk.append({"key": "h2h", "outcomes": [{"name": "B Team", "price": home}, {"name": "A Team", "price": away}]})
        return {"key": key, "last_update": Z(lu), "markets": mk}
    bks = [book("pinnacle", pin_lu, 1.90, 1.95, 1.80, 2.10)]
    if hr:
        bks.append(book(bm.HR, hr_lu, 1.91, 1.91, 1.83, 2.05))
    return {"id": eid, "home_team": "B Team", "away_team": "A Team", "bookmakers": bks}


def fill(n_games, lg="NHL", hr=True, ml=True, pin_age=2, hr_age=5, errors=0, hist=True):
    w = bm.new_window()
    for i in range(n_games):
        d = resp(f"e{i}", NOW - timedelta(minutes=pin_age), NOW - timedelta(minutes=hr_age), hr=hr, ml=ml)
        snap = bm.parse_event(d)
        pk = set(snap.get("pinnacle") or {})
        hk = set(snap.get(bm.HR) or {})
        w["calls"] += 1
        w["snaps"] += 1
        w["pin_lines"] += len(pk)
        w["shared_lines"] += len(pk & hk)
        if pk and hk:
            w["games_with_both"].add(f"e{i}")
        h = {k: [(NOW - timedelta(minutes=3), 50.0)] for k in pk} if hist else {}
        bm.window_note(w, d, lg, snap, h, NOW, f"e{i}")
    w["calls"] += errors
    w["errors"] += errors
    return w


# ---------------------------------------------------------------- a healthy window
w = fill(12)
blk, deg = bm.window_health(w, 12, True, NOW)
ok("healthy window: nothing blocking, nothing degraded", blk == [] and deg == [], (blk, deg))
s = bm.window_summary(w, NOW)
ok("evaluations counted (total + moneyline, both books, with history)", s["evaluations"] == 24, s["evaluations"])
ok("provider freshness reported in minutes", s["pinnacle_newest_update_min"] == 2 and s["hardrock_newest_update_min"] == 5, s)
ok("coverage per live market", s["coverage"] == {"NHL moneyline": "12/12 games both books",
                                                 "NHL total": "12/12 games both books"}, s["coverage"])
ok("the summary is plain JSON (counts only, no prices)", json.dumps(s) and "price" not in json.dumps(s))

# ---------------------------------------------------------------- unable to evaluate vs a real zero
ok("nothing to watch is a REAL ZERO, not a problem", bm.window_health(bm.new_window(), 0, True, NOW) == ([], []))
b, _ = bm.window_health(bm.new_window(), 0, False, NOW)
ok("an unreadable Bets Board is blocking even with nothing watched", [k for k, _ in b] == ["board"], b)
b, _ = bm.window_health(bm.new_window(), 5, True, NOW)
ok("watching games but no odds calls = blocking", [k for k, _ in b] == ["calls"], b)
w = bm.new_window(); w.update(calls=6, errors=6)
b, _ = bm.window_health(w, 5, True, NOW)
ok("every odds call failing = blocking", [k for k, _ in b] == ["calls"] and "6 of 6" in b[0][1], b)
w = bm.new_window(); w.update(calls=6, errors=1)
b, _ = bm.window_health(w, 5, True, NOW)
ok("Pinnacle absent = blocking", [k for k, _ in b] == ["pinnacle"], b)
b, d = bm.window_health(fill(12, hr=False), 12, True, NOW)
ok("Hard Rock absent on every line = blocking", [k for k, _ in b] == ["hardrock"], b)

# ---------------------------------------------------------------- degraded coverage and staleness
w = fill(6, ml=True)
w["cov"]["NHL moneyline"][1].clear()   # Hard Rock quotes the totals but not the moneylines (the Dec 7-9 outage shape)
b, d = bm.window_health(w, 6, True, NOW)
ok("one market missing at Hard Rock = degraded, the rest still evaluated", b == [] and
   [k for k, _ in d] == ["cov NHL moneyline"], (b, d))
b, d = bm.window_health(fill(12, pin_age=75), 12, True, NOW)
ok("Pinnacle's newest update 75 min old = blocking (stale)", [k for k, _ in b] == ["stale Pinnacle"], b)
b, d = bm.window_health(fill(12, hr_age=150), 12, True, NOW)
ok("Hard Rock's newest update 150 min old = degraded", b == [] and [k for k, _ in d] == ["stale Hard Rock"], (b, d))
b, d = bm.window_health(fill(12, pin_age=40, hr_age=100), 12, True, NOW)
ok("inside both freshness limits = fine", b == [] and d == [], (b, d))

# ---------------------------------------------------------------- the alert rhythm
et = NOW - timedelta(hours=5)
st = {}
bad = [("hardrock", "Hard Rock missing: 0 of 40 Pinnacle lines have a Hard Rock price")]
m1, st = bm.health_step(st, bad, [], et)
ok("one bad window: no alert (a blip)", m1 is None, m1)
m2, st = bm.health_step(st, bad, [], et)
ok("two in a row: BM1 CAN'T EVALUATE, problem first", m2 and m2[0] == "BM1 CAN'T EVALUATE"
   and m2[1].startswith("BM1 CANNOT EVALUATE its triggers: Hard Rock missing"), m2)
m3, st = bm.health_step(st, bad, [], et)
ok("still bad: not repeated", m3 is None, m3)
m4, st = bm.health_step(st, [], [], et)
ok("cleared: one RECOVERED", m4 and m4[0] == "BM1 RECOVERED" and "hardrock" in m4[1], m4)
m5, st = bm.health_step(st, [], [], et)
ok("healthy after recovery: silent", m5 is None, m5)
dg = [("cov NHL moneyline", "Hard Rock missing on NHL moneyline: 0 of 6 games Pinnacle quotes")]
_, st2 = bm.health_step({}, [], dg, et)
m6, st2 = bm.health_step(st2, [], dg, et)
ok("degraded-only alert is titled DEGRADED", m6 and m6[0] == "BM1 COVERAGE DEGRADED", m6)
_, st3 = bm.health_step({}, bad, [], et)
m7, st3 = bm.health_step(st3, [], [], et)
ok("a problem that clears before it is confirmed sends nothing", m7 is None, m7)

# ---------------------------------------------------------------- the watcher loop is wired to it
src = open("board_move.py").read()
loop = src[src.find("    seen = new_window()"):src.find("        still = {gkey(r) for r in rows")]
ok("every odds call is counted before it is made, every failure counted",
   loop.find('seen["calls"] += 1') < loop.find("d, cost = odds_get(") < loop.find('seen["errors"] += 1'))
ok("each response is noted before the trigger check", 0 < loop.find("window_note(seen, d, lg, snap, h, now, eid)")
   < loop.find("found = check(ev, lg, snap, h, alerts, now, played)"))
ok("the health check is judged against the games watched DURING the window",
   "window_health(seen, prev_watching, board_read_ok, now)" in loop and loop.find("window_health(") < loop.find(
       "prev_watching = len(events)"))
ok("each window is published for the 5-minute lane-health monitor (which alerts; the watcher no longer does)",
   'put_json("health/bm1_window.json", doc' in loop and "_hs.notify(" not in loop)
ok("the health lands in the status file", "LAST_WIN.update(ws, problems=" in loop)
ok("monitoring cannot stop the watcher", 'print(f"  health note skipped: {type(e).__name__}"' in loop)
ok("the Board matcher is not shadowed by the new flag", "board_ok = " not in src)

# ---------------------------------------------------------------- the 5-minute lane watch
r, j = lw.bm1_reasons({"updated_utc": Z(NOW - timedelta(minutes=10)), "last_5min": {
    "state": "UNABLE TO EVALUATE", "problems": ["Pinnacle missing: 0 lines in 40 odds responses"],
    "pinnacle_lines": 0, "lines_both_books": 0, "evaluations": 0, "watched": 8}}, NOW)
ok("lane watch shows the watcher's UNABLE verdict", r and r[0].startswith("watcher reported: Pinnacle missing"), r)
c = lw.conditions({"BM1": {"state": "UNABLE", "reasons": r, "judged": j}})
ok("...without alerting it a second time", c == {}, c)
r, j = lw.bm1_reasons({"updated_utc": Z(NOW - timedelta(minutes=10)), "last_5min": {
    "state": "EVALUATING", "problems": [], "pinnacle_lines": 300, "lines_both_books": 120, "evaluations": 240,
    "watched": 9}}, NOW)
ok("evaluating: OK with the evaluation count shown", r == [] and "trigger evaluations 240" in j[0], (r, j))
r, _ = lw.bm1_reasons({"updated_utc": Z(NOW - timedelta(minutes=70)), "last_5min": {"state": "EVALUATING"}}, NOW)
ok("a dead watcher (status 70 min old) is still caught and alerted", r and "70 min old" in r[0], r)
ok("old-format status still judged (Hard Rock missing)", lw.bm1_reasons({"updated_utc": Z(NOW), "last_5min": {
    "pinnacle_lines": 40, "lines_both_books": 0}}, NOW)[0][0].startswith("Hard Rock missing"))

# ---------------------------------------------------------------- execution failures and delivery
flag = {"status": "to_bot", "utc": Z(NOW - timedelta(minutes=12)), "start_utc": Z(NOW + timedelta(hours=3))}
runs_before = [{"status": "completed", "createdAt": Z(NOW - timedelta(minutes=20))}]
c = lw.bm1_exec_check(NOW, [flag], runs_before)
ok("a to_bot flag 12 min old with no executor run since = BM1_NOT_ACTED", "BM1_NOT_ACTED" in c, c)
runs_after = runs_before + [{"status": "completed", "createdAt": Z(NOW - timedelta(minutes=11))}]
ok("an executor run completed after the flag = acted on", lw.bm1_exec_check(NOW, [flag], runs_after) == {})
ok("a run still in progress does not count as acted on", "BM1_NOT_ACTED" in lw.bm1_exec_check(
    NOW, [flag], runs_before + [{"status": "in_progress", "createdAt": Z(NOW - timedelta(minutes=11))}]))
ok("a fresh flag (4 min) is given time", lw.bm1_exec_check(NOW, [dict(flag, utc=Z(NOW - timedelta(minutes=4)))],
                                                           runs_before) == {})
ok("a started game is not alerted", lw.bm1_exec_check(NOW, [dict(flag, start_utc=Z(NOW - timedelta(minutes=1)))],
                                                       runs_before) == {})
ok("a paper (paused) flag is never 'not acted on'", lw.bm1_exec_check(NOW, [dict(flag, status="paused_paper")],
                                                                       runs_before) == {})
c = lw.bm1_exec_check(NOW, [dict(flag, status="pushed", noted="failed_URLError")], runs_after)
ok("a flag notice that failed to send = BM1_NOTICE_FAIL", "BM1_NOTICE_FAIL" in c, c)
for s_ in ("FRESH flag(s) not priced", "bm1 unavailable", "bm1 re-posts unavailable"):
    ok(f"executor log '{s_}' is an evaluation error (two runs in a row alert)", s_ in lw.EVAL_ERR)
ok("BM1 alert titles lead with what is wrong", __import__("feed_watch").warn_text(
    "BM1_NOT_ACTED", "x", NOW)[0] == "BM1 PLAY MAY BE MISSED")

# ---------------------------------------------------------------- latency
exsrc = open("executor.py").read()
ok("executor prints BM1 flag-to-order seconds for every BM1 order", 'print(f"BM1 flag-to-order: {round((_dt - _at)'
   in exsrc and "seconds only" in exsrc)
logs = ["...\nBM1 flag-to-order: 94s (order placed, sent to the home PC)\n", ""]
st_, _ = lw.collect(NOW, logs, None, files={"odds_screen.json": None, "liquidity/alerts.json": [],
                                             "liquidity-extra/alerts.json": [], "board_move_status.json": None,
                                             "_qualifying": {}})
ok("the lane watch shows the latency with BM1", any("flag-to-order 94s" in x for x in st_["BM1"]["judged"]),
   st_["BM1"]["judged"])

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
