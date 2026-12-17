#!/usr/bin/env python3
"""Dec 17 (Peter): lane health reports BLOCKED when execution is unavailable, sends ONE message when blocked and ONE
when restored (only after Novig position AND order-status reads succeed), never per lane, never reminders."""
import sys
from datetime import datetime, timedelta, timezone

import lane_health as lh

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


NOW = datetime(2026, 12, 17, 20, 0, tzinfo=timezone.utc)
base = {"switches": {"EXEC_LIVE": "on", "EXEC_BOARD_LIVE": "on", "EXEC_12K_LIVE": "off", "EXEC_BM1_LIVE": "on"},
        "stop": None, "novig_snap_age_min": 2.0, "novig_snap_ok": True, "novig_oo": {"asked": 10, "answered": 10},
        "exec_blind": []}
ck("healthy evidence -> no block", lh.execution_block(base), [])
bad = dict(base, novig_snap_ok=False, novig_snap_err="read key not ready")
ck("fresh snapshot that FAILED is a block (the 12:21 PM case)", bool(lh.execution_block(bad)), True)
ck("stale snapshot is a block", bool(lh.execution_block(dict(base, novig_snap_age_min=20.0))), True)
ck("order-status reads failing is a block", bool(lh.execution_block(dict(base, novig_oo={"asked": 11, "answered": 0}))), True)
ck("another venue blind in the executor is a block", bool(lh.execution_block(dict(base, exec_blind=["ProphetX"]))), True)
ck("unreadable evidence is not a block (UNVERIFIED instead)", lh.execution_block(dict(base, novig_snap_age_min=None, novig_snap_ok=None)), [])

a = {ln: lh.assess(ln, bad, NOW) for ln in ("LANE 1", "BOARD V4", "BM1", "12K")}
ck("live lanes report BLOCKED", [a[l]["state"] for l in ("LANE 1", "BOARD V4", "BM1")], ["BLOCKED"] * 3)
ck("a switched-off lane stays OFF", a["12K"]["state"], "OFF")

m1, s1 = lh.alert_step({}, a, NOW)
ck("ONE message when blocked", [t for t, _ in m1], ["EXECUTION BLOCKED"])
m2, s2 = lh.alert_step(s1, a, NOW + timedelta(minutes=35))
ck("no repeat or reminder while still blocked", m2, [])
good = {ln: lh.assess(ln, base, NOW) for ln in ("LANE 1", "BOARD V4", "BM1", "12K")}
ck("evidence of recovery clears BLOCKED", any(x["state"] == "BLOCKED" for x in good.values()), False)
m3, s3 = lh.alert_step(s2, good, NOW + timedelta(minutes=40))
ck("ONE message when restored", [t for t, _ in m3][:1], ["EXECUTION RESTORED"])
ck("restore names both reads", "position and order-status reads confirmed" in m3[0][1], True)
unread = {ln: lh.assess(ln, dict(base, novig_snap_age_min=None, novig_snap_ok=None), NOW) for ln in ("LANE 1",)}
m4, s4 = lh.alert_step(s2, unread, NOW + timedelta(minutes=40))
ck("no RESTORED while the evidence is unreadable", any(t == "EXECUTION RESTORED" for t, _ in m4), False)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
