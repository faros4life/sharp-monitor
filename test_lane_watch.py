import os
#!/usr/bin/env python3
"""Lane watch (Dec 9, Peter items 6-8): every failure class is simulated and must be DETECTED, alert only after two
checks in a row, and report RECOVERED when it clears. A healthy lane with nothing qualifying must read OK, not UNABLE.
Pure, synthetic inputs, no network."""
from datetime import datetime, timedelta, timezone
import copy
import feed_watch as fw
import lane_watch as lw

NOW = datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc)
ISO = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


def game(lg, hrs, books=("pinnacle", "hardrockbet", "prophetx", "novig", "kalshi"), mk="t"):
    return {"lg": lg, "start": ISO(NOW + timedelta(hours=hrs)), "books": {b: {mk: {"Over": [220.5, -110]}} for b in books}}


def odds(drop=(), age_min=2):
    gs = [game(lg, h) for lg in ("NBA", "NFL", "NCAAB", "NCAAF") for h in (1, 2, 3)]
    for g in gs:
        for b in drop:
            g["books"].pop(b, None)
    return {"updated_utc": ISO(NOW - timedelta(minutes=age_min)), "games": gs}


def _partial_pin():
    o = odds()
    ncaab = [g for g in o["games"] if g["lg"] == "NCAAB"]
    for g in ncaab[:2]:
        g["books"].pop("pinnacle", None)          # two of three soon games have no Pinnacle total
    o["games"].append(game("NCAAB", 20))          # a later game Pinnacle does post
    return o


def liq(drop=(), n=8):
    rows = []
    for i in range(n):
        for lg, mk in (("NBA", "total"), ("NFL", "moneyline")):
            rows.append({"alerted_utc": ISO(NOW - timedelta(minutes=20 + i)), "league": lg, "market": mk, "book": "kalshi",
                         "depth_by_book": {b: {"this_side": 20000} for b in ("Kalshi", "Novig", "ProphetX") if b.lower() not in drop}})
    return rows


def bm1(age_min=5, pin=60, both=12):
    return {"updated_utc": ISO(NOW - timedelta(minutes=age_min)), "watching": 4,
            "last_5min": {"pinnacle_lines": pin, "lines_both_books": both, "games_both_books": 2}}


SW = "\n".join(f"run\texec\t2026-12-09T22:55:00Z   {k}: {v}" for k, v in
               (("EXEC_LIVE", "on"), ("EXEC_BOARD_LIVE", "on"), ("EXEC_12K_LIVE", "on"), ("EXEC_BM1_LIVE", "on"),
                ("EXEC_DOGS_LIVE", "off")))
LOG_OK = SW + "\nrun\texec\t2026-12-09T22:56:00Z notifications (counts only): telegram delivered 1; ntfy delivered 1\n"
REG = {"guard_block": {}, "lane_outages": [{"lane": "all", "start": "2026-12-09T05:26:08Z", "end": "2026-12-09T07:47:06Z",
                                             "alerted": True, "why": "guard"}]}
Q0 = {"LANE 1": 0, "HR1": 0, "BOARD V4": 0, "12K": 0, "BM1": 0}


def files(o=None, l=None, b=None):
    return {"odds_screen.json": o if o is not None else odds(), "liquidity/alerts.json": l if l is not None else liq(),
            "liquidity-extra/alerts.json": [], "board_move_status.json": b if b is not None else bm1(), "_qualifying": Q0}


def run(f, prev, logs=(LOG_OK, LOG_OK), reg=REG):
    """One feed_watch-style check: (messages sent, new state)."""
    alertable, seen, status = lw.step(NOW, prev.get("_lane_seen"), logs, reg, f)
    started, cleared = fw.transitions(prev, alertable)
    msgs = [lw.warning_text(k, v, NOW)[0] for k, v in started.items()] + [lw.recovered_text(k, prev[k], NOW)[0] for k in cleared]
    return msgs, dict(alertable, _lane_seen=seen), status


print("1. healthy inputs, nothing qualifying: every live lane OK, DOGS-style OFF lanes untouched")
msgs, st, status = run(files(), {})
ck("all live lanes evaluate", {k: v["state"] for k, v in status.items()},
   {"LANE 1": "OK", "HR1": "OK", "BOARD V4": "OK", "12K": "OK", "BM1": "OK"})
ck("zero qualifying reads as a real zero, not a failure", "0 = a real zero" in lw.summary(status)[0], True)
ck("nothing sent", msgs, [])

print("2. each failure is detected, alerts on the SECOND check, and recovers")
cases = [
    ("sharp feed stale (30 min)", files(o=odds(age_min=30)), {"LANE_UNABLE:LANE 1", "LANE_UNABLE:HR1"}),
    ("Hard Rock gone from the odds feed", files(o=odds(drop=("hardrockbet",))), {"LANE_UNABLE:HR1"}),
    ("Pinnacle gone from the odds feed", files(o=odds(drop=("pinnacle",))), {"LANE_UNABLE:LANE 1", "LANE_UNABLE:HR1"}),
    ("Pinnacle missing 2 of 3 soon NCAAB games but posting others: NOT an outage", files(o=_partial_pin()), set()),
    ("ProphetX gone from the odds feed", files(o=odds(drop=("prophetx",))), {"LANE_UNABLE:LANE 1"}),
    ("ProphetX gone from the order-book reads", files(l=liq(drop=("prophetx",))), {"LANE_UNABLE:BOARD V4", "LANE_UNABLE:12K"}),
    ("Novig gone from the order-book reads", files(l=liq(drop=("novig",))), {"LANE_UNABLE:BOARD V4", "LANE_UNABLE:12K"}),
    ("BM1 sees Pinnacle but no Hard Rock (the Dec 8-9 failure)", files(b=bm1(pin=400, both=0)), {"LANE_UNABLE:BM1"}),
    ("BM1 watcher status stale (90 min)", files(b=bm1(age_min=90)), {"LANE_UNABLE:BM1"}),
]
for name, f, want in cases:
    m1, s1, _ = run(f, {})
    m2, s2, stt = run(f, s1)
    m3, s3, _ = run(files(), s2)
    ck(f"{name}: first sighting sends nothing (debounce)", m1, [])
    ck(f"{name}: detected on the second check", {k for k in s2 if not k.startswith("_")}, want)
    ck(f"{name}: one warning per affected lane", sorted(m2), sorted(f"LANE CAN'T EVALUATE: {k.split(':', 1)[1]}" for k in want))
    ck(f"{name}: recovery reported", sorted(m3), sorted(f"LANE RECOVERED: {k.split(':', 1)[1]}" for k in want))

print("3. a one-check blip never alerts")
m1, s1, _ = run(files(b=bm1(pin=400, both=0)), {})
m2, s2, _ = run(files(), s1)
ck("blip: no warning, no recovery", (m1, m2), ([], []))

print("4. registry and executor failures")
reg_open = {"guard_block": {}, "lane_outages": [{"lane": "12k", "start": "2026-12-09T22:00:00Z", "alerted": False,
                                                  "why": "store unreadable"}]}
m1, s1, _ = run(files(), {}, reg=reg_open)
m2, s2, _ = run(files(), s1, reg=reg_open)
ck("open, un-announced 12K outage -> 12K UNABLE", m2, ["LANE CAN'T EVALUATE: 12K"])
reg_alerted = {"guard_block": {}, "lane_outages": [dict(reg_open["lane_outages"][0], alerted=True)]}
m1, s1, stt = run(files(), {}, reg=reg_alerted)
m2, s2, stt = run(files(), s1, reg=reg_alerted)
ck("an outage the executor already announced (LANE BLOCKED) is shown, not announced twice", (stt["12K"]["state"], m2), ("UNABLE", []))
m1, s1, stt = run(files(), {}, reg=None)
m2, s2, stt = run(files(), s1, reg=None)
ck("registry unreadable -> every bot lane UNABLE (HR1 is manual, unaffected)",
   sorted(m2), sorted(f"LANE CAN'T EVALUATE: {l}" for l in ("LANE 1", "BOARD V4", "12K", "BM1")))
bad_log = SW + "\nx\ty\tz notifications (counts only): telegram FAILED 1; ntfy delivered 1\n"
m1, s1, _ = run(files(), {}, logs=(bad_log, LOG_OK))
m2, s2, _ = run(files(), s1, logs=(bad_log, LOG_OK))
ck("a Telegram delivery failure alerts", m2, ["ALERT DELIVERY FAILING"])
m3, _, _ = run(files(), s2)
ck("delivery recovery reported", m3, ["RECOVERED: NOTIFY_FAIL"])
tb = LOG_OK + "x\ty\tz liquidity feed unreadable (12k): ValueError\n"
m1, s1, _ = run(files(), {}, logs=(tb, LOG_OK))
m2, s2, _ = run(files(), s1, logs=(tb, LOG_OK))
ck("one run with an evaluation error does not alert", m2, [])
m1, s1, _ = run(files(), {}, logs=(tb, tb))
m2, s2, _ = run(files(), s1, logs=(tb, tb))
ck("two runs in a row with an evaluation error alert", m2, ["TRIGGER EVALUATION ERROR"])

print("5. switches")
off = SW.replace("EXEC_12K_LIVE: on", "EXEC_12K_LIVE: off")
_, _, stt = run(files(l=liq(drop=("prophetx",))), {}, logs=(off + "\n", LOG_OK))
ck("a lane switched OFF reads OFF and never alerts", (stt["12K"]["state"], stt["BOARD V4"]["state"]), ("OFF", "UNABLE"))
ck("switches read from a raw Actions log line", lw.switches("run\tx\t2026-12-09T00:00:00Z   EXEC_BM1_LIVE: on\n"), {"EXEC_BM1_LIVE": "on"})

print("6. not judged is not a failure")
quiet = {"updated_utc": ISO(NOW - timedelta(minutes=2)), "games": [game("NBA", 30)]}
_, _, stt = run(files(o=quiet, l=liq(n=1)), {})
ck("no games soon and a quiet order book: lanes stay OK (not judged)", (stt["LANE 1"]["state"], stt["BOARD V4"]["state"]), ("OK", "OK"))
ck("the bookkeeping key never reads as a recovered condition", fw.transitions({"_lane_seen": ["x"]}, {}), ({}, []))

print("7. 12K manual play (Peter, Dec 9: 'do what is smart')")
MISS = {"alerted_utc": "2026-12-09T05:25:02Z", "game": "Minnesota vs New England", "side": "Minnesota", "league": "NFL",
        "teams": ["Minnesota", "New England"], "start_utc": "2026-12-11T01:15:00Z"}
OD = {"games": [{"lg": "NFL", "away": "Minnesota Vikings", "home": "New England Patriots", "start": "2026-12-11T01:15:00Z",
                 "books": {"novig": {"s": {"Minnesota Vikings": [-4.5, -102]}}, "prophetx": {"s": {"Minnesota Vikings": [-4.5, -101]}}},
                 "fair": {"s": {"Minnesota Vikings": [-4.5, -102]}}}]}
sel = lambda rows, now: [MISS]
m, k = lw.k12_manual(NOW, OD, [], [], [], k12_select=sel)
ck("a 12K trigger with no Pinnacle fair sends one WAITING message (v2 wording, Dec 12)", [t for t, _ in m],
   ["12K v2 NFL - WAITING FOR PINNACLE"])
_T2 = dict(MISS, depth_by_book={"kalshi": {"this_side": 3400000}, "novig": {"this_side": 130000},
                                "prophetx": {"this_side": 50000}}, market="moneyline")
_m3 = lw.k12_manual(NOW, OD, [], [], [], k12_select=lambda rows, now: [_T2])[0]
ck("an NFL trigger names its tier in the title and body (Dec 12: 'You need to say t1-2-3')",
   (_m3[0][0], "12K v2 NFL T2:" in _m3[0][1], "(tier T2)" in _m3[0][1]), ("12K v2 NFL T2 - WAITING FOR PINNACLE", True, True))
ck("it lists every book's spread for the trigger team, Pinnacle fair and the v2 $100 unit",
   all(x in m[0][1] for x in ("ProphetX -4.5 -101", "Novig -4.5 -102", "Pinnacle fair: -4.5 -102", "unit: $100",
                              "bids at Pinnacle fair on its own")), True)
ck("no old v1 wording", any(x in m[0][1] for x in ("$12k+", "$200 to win", "yours if you want it")), False)
_nhl = dict(MISS, league="NHL", game="Boston vs Carolina", side="Carolina", teams=["Boston", "Carolina"])
# Dec 18: 12K v2 NHL is paper only by default - no note at all (Peter: no notifications for paper-only strategies)
ck("Dec 18: NHL paper only (default) -> no WAITING note", lw.k12_manual(NOW, {"games": []}, [], [], [], k12_select=lambda rows, now: [_nhl])[0], [])
os.environ["EXEC_12K_NHL_PAPER"] = "off"   # re-armed NHL: the note's wording is pinned below
_m2 = lw.k12_manual(NOW, {"games": []}, [], [], [], k12_select=lambda rows, now: [_nhl])[0]
os.environ.pop("EXEC_12K_NHL_PAPER", None)
ck("an NHL miss is labelled NHL and says puck line (Dec 12: it said NFL)",
   (_m2[0][0], "puck line" in _m2[0][1], "NFL" in _m2[0][1]), ("12K v2 NHL - WAITING FOR PINNACLE", True, False))
ck("never repeated for the same trigger", lw.k12_manual(NOW, OD, [], [], k, k12_select=sel)[0], [])
same = [{"game": "Minnesota Vikings @ New England Patriots", "bet": "Minnesota Vikings -4.5", "book": "Hard Rock"}]
ck("a same-side hold is named in the message", "You already hold: Minnesota Vikings -4.5 (Hard Rock)" in
   lw.k12_manual(NOW, OD, [], same, [], k12_select=sel)[0][0][1], True)
opp = [{"game": "Minnesota Vikings @ New England Patriots", "bet": "New England Patriots +4.5", "book": "Hard Rock"}]
ck("holding the OTHER side sends nothing (the bot would skip it too)", lw.k12_manual(NOW, OD, [], opp, [], k12_select=sel)[0], [])
ck("a game not on the odds screen still alerts, saying so", "not on the odds screen yet" in
   lw.k12_manual(NOW, {"games": []}, [], [], [], k12_select=sel)[0][0][1], True)

print("8. 12K v2 loss tracker freshness (Dec 12: 5 hours stale, every 12K order refused, nothing alerted)")
_t = lambda h: (NOW - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
ck("fresh tracker: no reason", lw.k12_pnl_reasons(NOW, {"updated_utc": _t(0.5)}), [])
ck("2.5h old: a reason naming the age and the refusal",
   bool(lw.k12_pnl_reasons(NOW, {"updated_utc": _t(2.5)})) and "2.5h old" in lw.k12_pnl_reasons(NOW, {"updated_utc": _t(2.5)})[0], True)
ck("unreadable: a reason", bool(lw.k12_pnl_reasons(NOW, "unreadable")), True)
ck("not checked (no token): no reason", lw.k12_pnl_reasons(NOW, None), [])
_files = {"odds_screen.json": None, "liquidity/alerts.json": [], "liquidity-extra/alerts.json": [],
          "board_move_status.json": None, "_qualifying": {}, "_k12pnl": {"updated_utc": _t(4)}}
_st, _c = lw.collect(NOW, [], {}, files=_files)
ck("collect: a stale tracker makes 12K UNABLE and raises LANE_UNABLE:12K",
   (_st["12K"]["state"], any(k == "LANE_UNABLE:12K" and "loss tracker" in v for k, v in _c.items())), ("UNABLE", True))

print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
raise SystemExit(1 if BAD else 0)
