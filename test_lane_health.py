#!/usr/bin/env python3
"""Per-lane LANE BLOCKED / LANE RECOVERED alerts (ntfy only) and the weekly uptime line (Dec 7). Real registry code
against a fake GitHub contents store; no network, no orders. Replays the week DOGS was refused by its kill bar and
the Dec 6 duplicate-check outage."""
import base64
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import registry
import executor as ex
import lane_uptime as lu

OK, BAD = [], []


def ck(name, got, want=True):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + name + ("" if got == want else f": got {got!r} want {want!r}"))


def T(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class Store:
    def __init__(self, data=None):
        self.data, self.sha, self.n, self.writable = json.loads(json.dumps(data or {})), "s0", 0, True

    def fetch(self):
        return json.loads(json.dumps(self.data)), self.sha

    def call(self, method, url, body=None, timeout=20):
        if method != "PUT":
            return 200, {}
        if not self.writable:
            return 500, {}
        if body.get("sha") != self.sha:
            return 409, {}
        self.data = json.loads(base64.b64decode(body["content"]).decode())
        self.n += 1
        self.sha = f"s{self.n}"
        return 200, {}


def use(st):
    registry._fetch, registry._call, registry.enabled = st.fetch, st.call, (lambda: True)
    return st


SENT, TGS = [], []
ex.push = lambda title, body, mirror=True: (SENT.append((title, body, mirror)) or True)
ex.tg = lambda text: (TGS.append(text) or True)
ex.lanes_live = lambda: {"rules", "board", "dogs", "12k", "bm1"}
KILL = {"blocked": False, "why": "ok"}
ex.dogs_kill_state = lambda now=None: KILL
STORE_OK = {"v": True}
ex.dogs_store_ok = lambda: STORE_OK["v"]
GUARD = {"v": {}}
registry.guard_block_state = lambda: GUARD["v"]


def run(now, results=None, held=False):
    ex.LANE_OBS.clear()
    ex.DOGS_HELD.clear()
    if held:
        ex.DOGS_HELD["dogs|x"] = {"play_key": "dogs|x"}
    ex.lane_observe_results(results or [])
    return ex.lane_health_step(now)


def R(source, go=False, why=()):
    return {"play": {"source": source, "play_key": source + "|k"}, "live": {"go": go, "why": list(why)}}


st = use(Store())
print("1. THE DOGS KILL-BAR WEEK: caught by the every-run check, no play needed")
KILL.update(blocked=True, why="DOGS kill bar: 1 live order(s) still unread or ungraded 72h after the start - fail closed")
SENT.clear()
ck("first run that sees it: block opened, nothing sent yet (could be a blip)", (run(T("2026-11-30T15:00:00Z")), SENT), (0, []))
ck("...recorded with its start", st.data["lane_blocks"]["dogs"]["since"], "2026-11-30T15:00:00Z")
ck("9 min later: still quiet", run(T("2026-11-30T15:09:00Z")), 0)
ck("10 min later: ONE 'LANE BLOCKED: DOGS' on ntfy", (run(T("2026-11-30T15:10:00Z")), SENT[-1][0] if SENT else None), (1, "LANE BLOCKED: DOGS"))
ck("...says why, since when, and which lanes still bet", all(x in SENT[-1][1] for x in ("kill bar", "10:00 AM ET", "Lane 1", "12K")))
ck("...ntfy only - never mirrored to Telegram", (SENT[-1][2], TGS), (False, []))
ck("hours later: no repeat", (run(T("2026-12-02T15:00:00Z")), len(SENT)), (0, 1))
KILL.update(blocked=False, why="ok")
ck("check passes again: ONE 'LANE RECOVERED: DOGS'", (run(T("2026-12-07T12:31:00Z")), SENT[-1][0]), (1, "LANE RECOVERED: DOGS"))
ck("...with the full outage", "10:00 AM ET to 7:31 AM ET" in SENT[-1][1] and "h " in SENT[-1][1])
ck("block closed and kept for the uptime report", ("dogs" in st.data["lane_blocks"], st.data["lane_outages"][-1]["lane"]), (False, "dogs"))
ck("next run: silent", (run(T("2026-12-07T12:36:00Z")), len(SENT)), (0, 2))

print("\n2. DOGS DUPLICATE-CHECK OUTAGE (Dec 6 6:59-11:25 PM)")
STORE_OK["v"] = False
run(T("2026-12-07T00:00:00Z"), held=True)
run(T("2026-12-07T00:12:00Z"), held=True)
ck("held trigger for 12 min: LANE BLOCKED naming the record", SENT[-1][0] == "LANE BLOCKED: DOGS" and "duplicate-check" in SENT[-1][1])
STORE_OK["v"] = True
run(T("2026-12-07T04:25:00Z"))
ck("record back: LANE RECOVERED, 4 h 25 min", SENT[-1][0] == "LANE RECOVERED: DOGS" and "4 h 25 min" in SENT[-1][1])

print("\n3. A ONE-PASS BLIP STAYS QUIET")
n0 = len(SENT)
STORE_OK["v"] = False
run(T("2026-12-08T01:00:00Z"), held=True)
STORE_OK["v"] = True
run(T("2026-12-08T01:01:30Z"))
ck("blocked 90 seconds and recovered on the recheck: no notice at all", len(SENT), n0)
ck("...but still recorded for the uptime report", st.data["lane_outages"][-1]["start"], "2026-12-08T01:00:00Z")

print("\n4. LANE-WIDE REFUSALS FROM PLAYS, AND WHAT IS NOT AN OUTAGE")
n0 = len(SENT)
run(T("2026-12-08T15:00:00Z"), [R("board", why=["board exposure unknown this run (ledger unreadable) - fail closed"])])
run(T("2026-12-08T15:11:00Z"))
ck("Board ledger unreadable for 11 min: LANE BLOCKED: Board", SENT[-1][0], "LANE BLOCKED: Board")
ex.BOARD["known"] = True
run(T("2026-12-08T15:16:00Z"))
ck("ledger readable again: LANE RECOVERED: Board", SENT[-1][0], "LANE RECOVERED: Board")
ex.BOARD["known"] = False
n0 = len(SENT)
run(T("2026-12-08T16:00:00Z"), [R("board", why=["board play cap: 10 already submitted or resting today (ET), cap 10"]),
                                R("dogs", why=["DOGS daily risk limit: ... would exceed $2,400"]),
                                R("rules", why=["no live book has the alert number or better"])])
run(T("2026-12-08T16:30:00Z"))
ck("play cap, daily risk, price: rules, not outages - nothing opened, nothing sent",
   (len(SENT), sorted(st.data.get("lane_blocks", {}))), (n0, []))
run(T("2026-12-08T17:00:00Z"), [R("12k", why=["12K exposure unknown this run (ledger unreadable) - fail closed"])])
run(T("2026-12-08T17:20:00Z"), [R("12k", go=True)])
ck("a 12K play going live clears its block (no notice: it never reached 10 min)",
   ("12k" in st.data["lane_blocks"], len(SENT)), (False, n0))

print("\n5. ALL LANES (the Nov 28 guard) is recorded, not double-alerted")
n0 = len(SENT)
GUARD["v"] = {"key": "intent:abc", "since": "2026-12-09T14:00:00Z"}
run(T("2026-12-09T14:30:00Z"))
ck("guard block mirrored as ALL LANES, no extra notice (BOT BLOCKED already went out)",
   (st.data["lane_blocks"]["all"]["since"], len(SENT)), ("2026-12-09T14:00:00Z", n0))
GUARD["v"] = {}
run(T("2026-12-09T15:00:00Z"))
ck("guard cleared: ALL LANES outage closed, no extra notice", (st.data["lane_outages"][-1]["lane"], len(SENT)), ("all", n0))

print("\n6. SWITCHED OFF IS NOT AN OUTAGE; A FAILED WRITE SENDS NOTHING")
run(T("2026-12-10T15:00:00Z"), [R("bm1", why=["BM1 exposure unknown this run (ledger unreadable) - fail closed"])])
ex.lanes_live = lambda: {"rules", "board", "dogs", "12k"}
n0 = len(SENT)
run(T("2026-12-10T15:30:00Z"))
ck("BM1 switched off while blocked: closed silently", ("bm1" in st.data["lane_blocks"], len(SENT)), (False, n0))
ex.lanes_live = lambda: {"rules", "board", "dogs", "12k", "bm1"}
run(T("2026-12-10T16:00:00Z"), [R("bm1", why=["BM1 exposure unknown this run (ledger unreadable) - fail closed"])])
st.writable = False
n0 = len(SENT)
run(T("2026-12-10T16:20:00Z"))
ck("registry write fails: no notice (it goes out once the block is recorded)", len(SENT), n0)
st.writable = True
run(T("2026-12-10T16:25:00Z"))
ck("...and exactly once on the next run", (len(SENT) - n0, SENT[-1][0]), (1, "LANE BLOCKED: BM1"))

print("\n7. WEEKLY UPTIME LINE")
outs = [{"lane": "dogs", "start": "2026-11-30T15:00:00Z", "end": "2026-12-07T12:31:00Z", "why": "kill bar"},
        {"lane": "all", "start": "2026-12-03T14:00:00Z", "end": "2026-12-03T15:00:00Z", "why": "intent"},
        {"lane": "board", "start": "2026-12-04T07:00:00Z", "end": "2026-12-04T08:00:00Z", "why": "ledger"}]   # 2-3 AM ET
lines, detail = lu.week_report(outs, {}, ["rules", "dogs", "board"],
                               datetime(2026, 11, 30, tzinfo=lu.ET), T("2026-12-08T12:43:00Z"))
ck("Lane 1 loses only the 60-min ALL LANES block: 99.0%", lines[0], "Lane 1 99.0% (60 min down)")
ck("DOGS down the whole week from Mon 10 AM: 1.0% up", lines[1].startswith("DOGS 1.0%"))
ck("a block outside betting hours (2-3 AM ET) costs nothing", lines[2], "Board 99.0% (60 min down)")
ck("each outage is listed", len(detail), 2)
os.environ.pop("EXEC_LIVE", None)
ck("global live switch off: no lanes reported", lu.live_lanes(), [])
os.environ.update(EXEC_LIVE="on", EXEC_DOGS_LIVE="on", EXEC_BOARD_LIVE="off")
ck("lanes follow the executor's own switches", lu.live_lanes(), ["rules", "dogs"])

print("\n8. NOTHING HERE GATES AN ORDER")
src = open("executor.py").read()
body = src.split("def lane_health_step(now):")[1].split("\ndef ")[0]
ck("the step only reads state, writes the registry record and pushes notices",
   all(x not in body for x in ("live_order(", "refuse(", "r[\"live\"]", "GUARD.update")))
ck("it runs at the end of a pass, after every order decision", "lane_health_step(now)" in src.split("def after_run():")[1])

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
