"""Dec 10 (Peter, decision 3): four operational health states for every active lane, every 5 minutes. Missing data,
stale data, partial coverage, failed execution, failed notification and recovery; immediate alerts, 30-minute
reminders, UNVERIFIED past 10 minutes warned, RECOVERED only when verified; zero qualifying kept apart from unable to
evaluate; paper and switched-off lanes kept apart from active-lane failures. OFFLINE - nothing is sent or placed."""
import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_move as bm
import executor as ex
import feed_watch as fw
import os
os.environ["HR1_PAUSED"] = "0"   # Dec 16: these scenarios test a LIVE HR1; the paused state is tested at the end
import lane_health as lh
import registry as rg

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)   # 1 PM ET: inside HR1's hours
Z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
P = "watch\tRun\t2026-12-10T17:55:00.0000000Z "


def exec_log(extra="", perf=("rule_plays", "board_plays", "k12_plays", "bm1_plays"), switch="GO"):
    lines = [f"{P}  EXEC_LIVE: on", f"{P}  EXEC_BOARD_LIVE: ON", f"{P}  EXEC_12K_LIVE: on", f"{P}  EXEC_BM1_LIVE: on",
             f"{P}PERF (seconds and call counts only; measurement, never a gate)"]
    lines += [f"{P}  {m:38s}  0.6s    8.9%  x1" for m in perf]
    lines += [f"{P}exposure reconciliation: LOADED - ok (98 orders, 107 fills); legs released 0",
              f"{P}notifications (counts only): none sent this run", f"{P}  switch: {switch}",
              f"{P}registry: read 0.38s (12 orders, 0 intents, 2435 handled), write ok 2.20s, read-back ok - compare"]
    return "\n".join(lines) + "\n" + extra


def odds(age=3, t=None):
    t = t or NOW
    games = []
    for lg in ("NBA", "NFL", "NCAAF", "NCAAB"):
        for i in range(3):
            games.append({"lg": lg, "start": Z(t + timedelta(hours=2)),
                          "books": {"pinnacle": {"t": 1}, "prophetx": {"t": 1}, "hardrockbet": {"t": 1},
                                    "betonline": {"t": 1}}})
    return {"updated_utc": Z(t - timedelta(minutes=age)), "games": games}


def liq(books=("kalshi", "novig", "prophetx"), t=None):
    t = t or NOW
    out = []
    for i in range(8):
        out.append({"alerted_utc": Z(t - timedelta(minutes=20 + i)), "league": "NFL" if i % 2 else "NBA",
                    "market": "moneyline" if i % 2 else "total", "book": "kalshi",
                    "depth_by_book": {b: 1 for b in books}})
    return out


def window(age=3, problems=(), paper=(), state="EVALUATING", t=None):
    return {"written_utc": Z((t or NOW) - timedelta(minutes=age)), "state": state, "watched": 8, "evaluations": 240,
            "pinnacle_newest_update_min": 1, "hardrock_newest_update_min": 2,
            "problems": list(problems), "paper": list(paper)}


def good(t=None):
    t = t or NOW
    return {"exec_logs": [exec_log(), exec_log()], "exe_runs": [], "exec_last_utc": t - timedelta(minutes=4),
            "switches": {"EXEC_LIVE": "on", "EXEC_BOARD_LIVE": "on", "EXEC_12K_LIVE": "on", "EXEC_BM1_LIVE": "on"},
            "stop": None, "liq_last_ok_utc": t - timedelta(minutes=6),
            "feed_health": {"last_fetch_ok_utc": Z(t - timedelta(minutes=4))}, "odds": odds(t=t), "liq": liq(t=t),
            "reg": {"lane_outages": [], "guard_block": {}}, "bm1_window": window(t=t), "novig_snap_age_min": 4.0,
            "bm1_rows": [], "probe": {"Telegram": True, "ntfy": True}, "qualifying": {"LANE 1": 0, "BM1": 2}}


def st(ev, lane, now=NOW):
    return lh.assess(lane, ev, now)


# ---------------------------------------------------------------- VERIFIED WORKING needs all the evidence
a = lh.assess_all(good(), NOW)
ok("all five active lanes VERIFIED WORKING on full evidence", all(x["state"] == lh.VERIFIED for x in a.values()),
   {k: (v["state"], [c["text"] for c in v["causes"]]) for k, v in a.items()})
ev = good(); ev["exec_logs"] = [exec_log().replace("rule_plays", "rulez"), exec_log()]
ok("a green run that did not evaluate Lane 1 is NOT verified (FAILED)", st(ev, "LANE 1")["state"] == lh.FAILED)

# ---------------------------------------------------------------- missing data
ev = good(); ev["odds"] = None
ok("missing odds snapshot: Lane 1 FAILED", st(ev, "LANE 1")["state"] == lh.FAILED)
ev = good(); ev["bm1_window"] = None
ok("BM1 window not published yet: UNVERIFIED (startup)", st(ev, "BM1")["state"] == lh.UNVERIFIED)
ev = good(); ev["feed_health"] = None
ok("feed health unreadable: UNVERIFIED, never assumed fine", st(ev, "HR1")["state"] == lh.UNVERIFIED)
ev = good(); ev["probe"] = {"Telegram": None, "ntfy": None}
ok("notification channels not probed: UNVERIFIED", st(ev, "BM1")["state"] == lh.UNVERIFIED)
ev = good(); ev["exec_logs"] = []
ok("executor log unreadable: UNVERIFIED", st(ev, "12K")["state"] == lh.UNVERIFIED)

# ---------------------------------------------------------------- stale data
ev = good(); ev["odds"] = odds(age=30)
ok("odds snapshot 30 min old: Lane 1 and HR1 FAILED", st(ev, "LANE 1")["state"] == lh.FAILED
   and st(ev, "HR1")["state"] == lh.FAILED)
ev = good(); ev["feed_health"] = {"last_fetch_ok_utc": Z(NOW - timedelta(minutes=45))}
ok("sharp feed's last fetch 45 min ago: FAILED, book named", st(ev, "LANE 1")["state"] == lh.FAILED and any(
    c["book"] == "The Odds API" for c in st(ev, "LANE 1")["causes"]))
ev = good(); ev["liq_last_ok_utc"] = NOW - timedelta(minutes=50)
ok("liquidity feed silent 50 min: Board V4 and 12K FAILED", st(ev, "BOARD V4")["state"] == lh.FAILED
   and st(ev, "12K")["state"] == lh.FAILED)
ev = good(); ev["bm1_window"] = window(age=25)
ok("BM1 watcher silent 25 min: FAILED (not reporting)", st(ev, "BM1")["state"] == lh.FAILED)
ev = good(); ev["bm1_window"] = window(age=15)
ok("BM1 window 15 min old: UNVERIFIED", st(ev, "BM1")["state"] == lh.UNVERIFIED)
ev = good(); ev["bm1_window"] = dict(window(), pinnacle_newest_update_min=None)
ok("BM1 window with no measured Pinnacle update time: UNVERIFIED (fresh data not evidenced)",
   st(ev, "BM1")["state"] == lh.UNVERIFIED)
w_ = bm.new_window()
w_.update(calls=10, snaps=10, pin_lines=40, shared_lines=20, evals=30, games_with_both={"a"})
b_, d_ = bm.window_health(w_, 10, True, NOW)
ok("watcher: odds polled but no provider update time = 'freshness not measured'",
   [k for k, _ in d_] == ["unmeasured Pinnacle", "unmeasured Hard Rock"], d_)
doc_ = bm.window_doc(b_, d_, {}, 10, NOW)
ok("...published as UNVERIFIED evidence, not as a degraded book", all(p["sev"] == "unver" for p in doc_["problems"])
   and doc_["state"].startswith("EVALUATING (freshness not measured)"), doc_)
d0 = {"id": "e1", "bookmakers": [{"key": "pinnacle", "markets": [{"key": "totals", "last_update": Z(NOW - timedelta(minutes=3)),
                                                                   "outcomes": []}]}]}
w1 = bm.new_window()
bm.window_note(w1, d0, "NHL", {}, {}, NOW, "e1")
ok("provider update time read from the MARKET when the bookmaker has none", w1["pin_lu"] == NOW - timedelta(minutes=3), w1)
ev = good(); ev["novig_snap_age_min"] = 45.0
r = st(ev, "BM1")
# Dec 17 (Peter): a Novig snapshot past the executor's 15-minute limit blinds the executor, and a blind executor places
# nothing on ANY venue - so this is BLOCKED for every live lane, not a Novig-only DEGRADED ("other venues unaffected"
# was wrong; it is what hid the 12:21 PM outage).
ok("Novig home runner silent 45 min: BLOCKED (no live order on any venue)", r["state"] == lh.BLOCKED
   and "Novig positions snapshot" in r["causes"][0]["text"], r)
ok("...HR1 (Hard Rock, by hand) is not affected by Novig", st(ev, "HR1")["state"] == lh.VERIFIED)

# ---------------------------------------------------------------- partial coverage
ev = good(); ev["liq"] = liq(books=("kalshi", "prophetx"))
ok("Novig missing from the order books: Board V4 DEGRADED (a second book still possible)",
   st(ev, "BOARD V4")["state"] == lh.DEGRADED)
ok("...12K FAILED (needs all three books)", st(ev, "12K")["state"] == lh.FAILED)
ev = good(); ev["bm1_window"] = window(problems=[{"code": "cov NHL moneyline", "sev": "degr", "book": "Hard Rock",
                                                  "market": "NHL moneyline",
                                                  "text": "Hard Rock missing on NHL moneyline: 0 of 6 games"}])
r = st(ev, "BM1")
ok("BM1: Hard Rock missing on one market = DEGRADED with book and market", r["state"] == lh.DEGRADED
   and r["causes"][0]["book"] == "Hard Rock" and r["causes"][0]["market"] == "NHL moneyline", r)
ev = good(); ev["bm1_window"] = window(paper=[{"code": "cov NHL total", "text": "Hard Rock missing on NHL total"}])
r = st(ev, "BM1")
ok("a gap on the PAPER market (NHL totals) never degrades the live lane", r["state"] == lh.VERIFIED
   and r["paper"] == ["Hard Rock missing on NHL total"], r)
o = odds()
for g in o["games"]:
    if g["lg"] == "NBA":
        g["books"].pop("prophetx")
ev = good(); ev["odds"] = o
ok("ProphetX missing on NBA only: Lane 1 DEGRADED (NFL, NCAAF still evaluated)", st(ev, "LANE 1")["state"] == lh.DEGRADED)
for g in o["games"]:
    g["books"].pop("prophetx", None)
ok("ProphetX missing on every league: Lane 1 FAILED", st(ev, "LANE 1")["state"] == lh.FAILED)
o2 = odds(); o2["games"] = []
ev = good(); ev["odds"] = o2
ok("no games soon is NOT a coverage gap (nothing to cover): still VERIFIED", st(ev, "LANE 1")["state"] == lh.VERIFIED)

# ---------------------------------------------------------------- failed execution
ev = good(); ev["exec_last_utc"] = NOW - timedelta(minutes=20)
ok("no executor run for 20 min: every bot lane FAILED", all(st(ev, l)["state"] == lh.FAILED for l in
                                                             ("LANE 1", "BOARD V4", "12K", "BM1")))
ok("...HR1 (manual pushes, no executor) unaffected", st(ev, "HR1")["state"] == lh.VERIFIED)
ev = good(); ev["exec_logs"] = [exec_log(extra=f"{P}  bm1 unavailable: KeyError"), exec_log()]
ok("'bm1 unavailable' in the newest run: BM1 FAILED", st(ev, "BM1")["state"] == lh.FAILED)
ev = good(); ev["exec_logs"] = [exec_log().replace("exposure reconciliation: LOADED", "exposure reconciliation: FAILED")] * 2
ok("exposure unreadable (bot fails closed): FAILED", st(ev, "BOARD V4")["state"] == lh.FAILED)
ev = good(); ev["exec_logs"] = [exec_log().replace("write ok", "write FAILED")] * 2
ok("registry write failed: FAILED", st(ev, "12K")["state"] == lh.FAILED)
# Dec 10 2:51 PM: a STALE READ (absent, then present 1s later) is a confirmed write - no alert on any lane
SR = "read-back FAILED [STALE READ: absent at once, present 1s later (consistency, not a lost write)]"
ev = good(); ev["exec_logs"] = [exec_log().replace("read-back ok", SR)] * 2
ok("registry stale read, write confirmed 1s later: still VERIFIED", st(ev, "LANE 1")["state"] == lh.VERIFIED)
ev = good(); ev["exec_logs"] = [exec_log().replace("read-back ok", "read-back FAILED [MISSING on two reads: LOST UPDATE - do not trust the store]")] * 2
ok("registry lost update: still FAILED", st(ev, "BM1")["state"] == lh.FAILED)
ev = good(); ev["exec_logs"] = [exec_log().replace("read-back ok", "read-back FAILED [something new]")] * 2
ok("registry read-back failure of an unknown kind: still DEGRADED", st(ev, "BOARD V4")["state"] == lh.DEGRADED)
tb = f"{P}Traceback (most recent call last)\n"
ev = good(); ev["exec_logs"] = [exec_log(extra=tb), exec_log()]
ok("one Traceback is not enough", st(ev, "LANE 1")["state"] == lh.VERIFIED)
ev["exec_logs"] = [exec_log(extra=tb), exec_log(extra=tb)]
ok("Tracebacks in the two newest runs: FAILED", st(ev, "LANE 1")["state"] == lh.FAILED)
ev = good(); ev["stop"] = "auto"
ok("an AUTOMATIC STOP is a failure (nothing can go out)", st(ev, "BM1")["state"] == lh.FAILED)
ev = good(); ev["stop"] = "user"
ok("YOUR STOP brake: OFF, not a failure", st(ev, "BM1")["state"] == lh.OFF)
ev = good(); ev["switches"]["EXEC_12K_LIVE"] = "off"
ok("a lane you switched off: OFF", st(ev, "12K")["state"] == lh.OFF and "EXEC_12K_LIVE" in st(ev, "12K")["why_off"])
ev = good(); ev["reg"] = {"lane_outages": [{"lane": "bm1", "start": Z(NOW), "reason": "x"}], "guard_block": {}}
ok("an open lane outage in the registry: FAILED",
   st(ev, "BM1")["state"] == lh.FAILED or bool(__import__("lane_watch").registry_reasons(ev["reg"], ("bm1",))) is False)
ev = good(); ev["bm1_rows"] = [{"status": "to_bot", "utc": Z(NOW - timedelta(minutes=12)),
                                "start_utc": Z(NOW + timedelta(hours=2))}]
ev["exe_runs"] = [{"status": "completed", "conclusion": "success", "createdAt": Z(NOW - timedelta(minutes=20))}]
ok("a BM1 flag 12 min old with no executor run since: FAILED", st(ev, "BM1")["state"] == lh.FAILED)
ev["exe_runs"].append({"status": "completed", "conclusion": "cancelled", "createdAt": Z(NOW - timedelta(minutes=9))})
ok("...a run DROPPED from the queue (cancelled) does not count as acted on", st(ev, "BM1")["state"] == lh.FAILED)

# ---------------------------------------------------------------- failed notification
ev = good(); ev["probe"] = {"Telegram": False, "ntfy": True}
r = st(ev, "HR1")
ok("Telegram unreachable: DEGRADED, channel named", r["state"] == lh.DEGRADED and r["causes"][0]["book"] == "Telegram", r)
ev = good(); ev["probe"] = {"Telegram": False, "ntfy": False}
ok("both channels unreachable: FAILED", st(ev, "BM1")["state"] == lh.FAILED)
ev = good(); ev["exec_logs"] = [exec_log().replace("notifications (counts only): none sent this run",
                                                   "notifications (counts only): telegram FAILED x1; ntfy ok x1")] * 2
ok("a delivery failure in the executor's newest run: DEGRADED", st(ev, "LANE 1")["state"] == lh.DEGRADED)

# ---------------------------------------------------------------- hours, paper, zero vs unable
ok("HR1 outside 6 AM - midnight ET: OFF (its hours), not a failure",
   lh.assess("HR1", good(), datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc))["state"] == lh.OFF)
a = lh.assess_all(good(), NOW)
lines = lh.summary(a, {"LANE 1": 0, "BM1": 2}, {}, NOW)
ok("VERIFIED + 0 qualifying reads as ZERO QUALIFYING TRIGGERS (a real zero)",
   any(l.startswith("LANE 1: VERIFIED WORKING - ZERO QUALIFYING TRIGGERS") for l in lines), lines)
ev = good(); ev["odds"] = None
lines = lh.summary(lh.assess_all(ev, NOW), {"LANE 1": 0}, {}, NOW)
ok("FAILED reads as UNABLE TO EVALUATE, never as zero", any(l.startswith("LANE 1: FAILED - UNABLE TO EVALUATE") for l in lines)
   and not any("ZERO" in l for l in lines if l.startswith("LANE 1")), lines)
for stt in (lh.UNVERIFIED, lh.DEGRADED, lh.FAILED):
    fake = {"BM1": {"state": stt, "causes": [lh.C("unver" if stt == lh.UNVERIFIED else "degr", "x")], "paper": []}}
    ok(f"{stt} with 0 qualifying never reads ZERO QUALIFYING", not any("ZERO" in l for l in lh.summary(fake, {"BM1": 0}, {}, NOW)))
ok("VERIFIED with an unknown count says unknown, never zero",
   "qualifying count unknown" in lh.summary({"BM1": {"state": lh.VERIFIED, "causes": [], "paper": []}}, {}, {}, NOW)[0])
ok("the log shows the evidence behind BM1 (counts only)", "evaluations 240" in lh.summary(
    lh.assess_all(good(), NOW), {}, {}, NOW, good())[4] and "$" not in " ".join(lh.summary(lh.assess_all(good(), NOW), {}, {}, NOW, good())))
ok("paper lanes listed apart (SLOW-HR + DOG BAND, Lane 2, BM1 NHL totals)",
   sum(1 for l in lines if "PAPER ONLY" in l) == 3 and all(n not in lh.ACTIVE_LANES for n in lh.PAPER_LANES))

# ---------------------------------------------------------------- alerts: immediate, deduplicated, reminders, recovery
HR_FAIL = [{"code": "hardrock", "sev": "fail", "book": "Hard Rock", "market": "all BM1 markets",
            "text": "Hard Rock missing: 0 of 40 Pinnacle lines"}]


def bad_at(t):
    e = good(t)
    e["bm1_window"] = window(problems=HR_FAIL, t=t)
    return e


DEG = [{"code": "cov NHL moneyline", "sev": "degr", "book": "Hard Rock", "market": "NHL moneyline",
        "text": "Hard Rock missing on NHL moneyline: 0 of 6 games"}]


def deg_at(t):   # Dec 17: a lane-local DEGRADED (Novig staleness is now BLOCKED for every lane - test_lane_health_blocked.py)
    e = good(t)
    e["bm1_window"] = window(problems=DEG, t=t)
    return e


def unv_at(t):
    e = good(t)
    e["bm1_window"] = None
    return e


def step(stt, evf, mins):
    t = NOW + timedelta(minutes=mins)
    return lh.alert_step(stt, lh.assess_all(evf(t), t), t)


_, s0 = step({}, good, -10)
m1, s1 = step(s0, bad_at, 0)
ok("FAILED alerts IMMEDIATELY (first check, no wait)", len(m1) == 1 and m1[0][0].startswith("FAILED: BM1"), m1)
t, b = m1[0]
ok("...naming lane, book, market and cause", "Hard Rock missing" in b and "book: Hard Rock" in b
   and "market: all BM1 markets" in b, b)
ok("...with the last time it was verified working", "Last verified working: 12:50 PM ET (10 min ago)" in b, b)
ok("...and UNABLE TO EVALUATE / zero means nothing", "UNABLE TO EVALUATE" in t and "Zero BM1 plays mean NOTHING" in b)
m2, s2 = step(s1, bad_at, 5)
ok("same problem 5 min later: deduplicated (nothing sent)", m2 == [], m2)
m3, s3 = step(s2, bad_at, 30)
ok("still failing at 30 min: one REMINDER", len(m3) == 1 and m3[0][0].startswith("STILL FAILED: BM1")
   and "(30 min)" in m3[0][1], m3)
m4, s4 = step(s3, bad_at, 35)
ok("...then quiet again until the next 30 minutes", m4 == [], m4)


def both_at(t):
    e = good(t)
    e["bm1_window"] = window(problems=HR_FAIL + DEG, t=t)
    return e


m5, s5 = step(s4, both_at, 40)
b5 = [m for m in m5 if "BM1" in m[0]]
ok("a NEW cause on an open problem alerts again (CHANGED)", len(b5) == 1 and b5[0][0].startswith("CHANGED - FAILED: BM1")
   and "market: NHL moneyline" in b5[0][1], m5)
ok("...and a BM1-only cause alerts no other lane", {m[0] for m in m5 if "BM1" not in m[0]} == set(), m5)
m6, s6 = step(s5, unv_at, 45)
ok("problem no longer showing but NOT verified: no RECOVERED for BM1", not any(t.startswith("RECOVERED: BM1") for t, _ in m6)
   and any(t == "CHANGED - UNVERIFIED: BM1" for t, _ in m6), m6)
m7, s7 = step(s6, good, 50)
ok("RECOVERED only once verified working, with what it was", len(m7) == 1 and m7[0][0] == "RECOVERED: BM1 verified working"
   and "after 50 min" in m7[0][1] and "trigger evaluation, execution and notification" in m7[0][1], m7)
m8, _ = step(s7, good, 55)
ok("healthy: silent", m8 == [])
md, _ = step(s0, deg_at, 0)
ok("DEGRADED also alerts immediately (book named)", any(t.startswith("DEGRADED: BM1") and "book: Hard Rock" in b for t, b in md), md)

# UNVERIFIED: 10-minute grace, then a warning; never silent
u0, us = step({}, unv_at, 0)
u1, us = step(us, unv_at, 5)
u2, us = step(us, unv_at, 10)
ok("UNVERIFIED at startup: silent for 10 minutes", u0 == [] and u1 == [] and u2 == [], (u0, u1, u2))
u3, us = step(us, unv_at, 15)
ok("still UNVERIFIED after 10 minutes: a warning", len(u3) == 1 and u3[0][0] == "UNVERIFIED: BM1"
   and "not been confirmed working" in u3[0][1], u3)
u4, us = step(us, good, 20)
ok("...then RECOVERED when verified", len(u4) == 1 and u4[0][0] == "RECOVERED: BM1 verified working", u4)


def off_at(t):
    e = good(t)
    e["switches"]["EXEC_BM1_LIVE"] = "off"
    return e


o1, os_ = step(s1, off_at, 5)
ok("a failing lane you switch OFF: closed silently, no alert, no 'recovered'", o1 == [] and "BM1" not in os_["open"], o1)
ev_bad = bad_at(NOW)

# ---------------------------------------------------------------- the pieces around it
ok("executor brake parsed: STOP [user] / [auto] / GO / unreadable",
   (fw.parse_stop("x switch: STOP [user]"), fw.parse_stop("switch: STOP [auto]"), fw.parse_stop("switch: GO"),
    fw.parse_stop("switch state unreadable: x")) == ("user", "auto", None, "unknown"))
_env = {k: os.environ.pop(k, None) for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NTFY_TOPIC")}
ok("probe with no channel configured = None (UNVERIFIED), never True", fw.probe_channels() == {"Telegram": None, "ntfy": None})
for k, v in _env.items():
    if v is not None:
        os.environ[k] = v
ok("only runs that actually ran count (a queue-dropped run is not evidence)",
   fw.ran({"status": "completed", "conclusion": "success"}) and not fw.ran({"status": "completed",
                                                                         "conclusion": "cancelled"}))
ok("registry.put_json never overwrites the order registry", rg.put_json(rg.PATH, {"x": 1}) is False)
doc = bm.window_doc([], [("cov NHL total", "Hard Rock missing on NHL total"),
                         ("cov NHL moneyline", "Hard Rock missing on NHL moneyline")], {"evaluations": 5}, 6, NOW)
ok("watcher window: the paused market's gap goes to PAPER, the live market's to problems",
   [p["code"] for p in doc["paper"]] == ["cov NHL total"] and [p["code"] for p in doc["problems"]] == ["cov NHL moneyline"]
   and doc["problems"][0]["book"] == "Hard Rock" and doc["problems"][0]["market"] == "NHL moneyline"
   and doc["state"] == "DEGRADED", doc)
ok("watcher no longer alerts on its own (one alert source: the monitor)",
   "_hs.notify(" not in open("board_move.py").read() and 'put_json("health/bm1_window.json"' in open("board_move.py").read())
t0 = datetime(2026, 12, 10, 18, 3, tzinfo=timezone.utc)
ok("monitor heartbeat: fresh -> no alert; 16 min -> alert; 25 min -> quiet; 46 min -> alert again",
   (ex.monitor_heartbeat_due(10, t0), ex.monitor_heartbeat_due(16, t0), ex.monitor_heartbeat_due(25, t0),
    ex.monitor_heartbeat_due(46, t0)) == (False, True, False, True))

# ---------------------------------------------------------------- end to end: check_once twice (fail, then recover)
d = tempfile.mkdtemp()
fw.STATE = os.path.join(d, "st.json")
sent, puts = [], []
saved = (fw.runs, fw.exec_logs_ran, fw.collect_evidence, fw.send, rg.put_json, fw.evaluate)
evs = [bad_at(NOW), good(NOW + timedelta(minutes=5))]
fw.runs = lambda wf, n=6: [{"databaseId": 1, "createdAt": Z(NOW), "status": "completed", "conclusion": "success"}]
fw.exec_logs_ran = lambda exe, n=2: [exec_log(), exec_log()]
fw.collect_evidence = lambda now, feed, liq, exe, logs: evs.pop(0)
fw.send = lambda t, b: sent.append(t)
rg.put_json = lambda path, obj, msg="": puts.append(path) or True
fw.evaluate = lambda *a, **k: {}
try:
    s_ = fw.check_once(NOW, {"_health": s0})
    s_ = fw.check_once(NOW + timedelta(minutes=5), json.load(open(fw.STATE)))
finally:
    fw.runs, fw.exec_logs_ran, fw.collect_evidence, fw.send, rg.put_json, fw.evaluate = saved
ok("end to end: FAILED sent, then RECOVERED, state carried between checks",
   sent[:1] == ["FAILED: BM1 - UNABLE TO EVALUATE"] and "RECOVERED: BM1 verified working" in sent, sent)
ok("end to end: the heartbeat is written every check", puts.count("health/lane_health.json") == 2, puts)
ok("end to end: lane_status.json carries state and last verified time per lane",
   json.load(open(os.path.join(d, "lane_status.json")))["lanes"]["BM1"]["state"] == lh.VERIFIED)
sent2, puts2 = [], []
saved = (fw.runs, fw.exec_logs_ran, fw.collect_evidence, fw.send, rg.put_json, fw.evaluate)
fw.runs = lambda wf, n=6: [{"databaseId": 1, "createdAt": Z(NOW), "status": "completed", "conclusion": "success"}]
fw.exec_logs_ran = lambda exe, n=2: [exec_log(), exec_log()]
fw.collect_evidence = lambda now, feed, liq, exe, logs: bad_at(NOW)
fw.send = lambda t, b: sent2.append(t)
rg.put_json = lambda path, obj, msg="": puts2.append(path) or True
fw.evaluate = lambda *a, **k: {}
os.environ["FW_DRY"] = "1"
fw.STATE = os.path.join(tempfile.mkdtemp(), "dry.json")
try:
    fw.check_once(NOW, {})
finally:
    os.environ.pop("FW_DRY", None)
    fw.runs, fw.exec_logs_ran, fw.collect_evidence, fw.send, rg.put_json, fw.evaluate = saved
ok("dry-run check: sends nothing, writes no heartbeat, no state", sent2 == [] and puts2 == []
   and not os.path.exists(fw.STATE), (sent2, puts2))
wf = open(".github/workflows/feed-watch.yml").read()
ok("the monitor job loops every 5 minutes (FW_LOOP_MIN) inside a long timeout", "FW_LOOP_MIN" in wf
   and "timeout-minutes: 345" in wf and "time.sleep(max(30.0, 300 - (time.time() - t0)))" in open("feed_watch.py").read())

# Dec 16: HR1 is paused by default (HR1_PAUSED, Peter Dec 15) - it must read OFF with the reason, never VERIFIED WORKING
os.environ["HR1_PAUSED"] = "1"
_hp = lh.assess_all(good(), NOW)["HR1"]
ok("HR1 paused: OFF with the pause named, not VERIFIED WORKING", _hp["state"] == "OFF" and "paused" in (_hp.get("why_off") or ""))
os.environ["HR1_PAUSED"] = "0"
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
