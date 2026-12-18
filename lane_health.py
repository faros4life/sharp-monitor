#!/usr/bin/env python3
"""LANE HEALTH - four operational states for every active lane, checked every 5 minutes (Peter, Dec 10 2026, 12:29 PM).

  VERIFIED WORKING  positive evidence of ALL of: fresh data, adequate market coverage, successful trigger evaluation, a
                    functioning execution path and a functioning notification path. A green workflow run alone is never
                    evidence. "0 qualifying" from a VERIFIED WORKING lane is a REAL ZERO.
  DEGRADED          the lane still evaluates, but a book, market or path it uses is missing or stale.
  FAILED            the lane cannot evaluate its triggers or cannot execute them: UNABLE TO EVALUATE.
  UNVERIFIED        the evidence is not in yet (startup) or could not be read. Allowed for 10 minutes; after that an active
                    lane that is still UNVERIFIED is a warning - never a silent state.
Not active, never alerted and never mixed into active-lane failures: OFF (a switch you flipped, your STOP brake, or outside
the lane's hours) and PAPER ONLY (registered paper tests and paused markets).

Alerts (alert_step): DEGRADED or FAILED alert IMMEDIATELY, naming lane, book, market, cause and the last time the lane was
verified working; a change of cause alerts again; a problem that persists is re-sent every 30 minutes (deduplicated in
between); RECOVERED only when the lane is VERIFIED WORKING again (actual functionality confirmed), never merely because
the problem stopped showing. Monitoring only: nothing here changes a strategy, price, size, limit or order.
Public log: states, counts and minutes only - no stakes, balances or bets.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import lane_watch as lw

ET = ZoneInfo("America/New_York")
VERIFIED, DEGRADED, FAILED, UNVERIFIED, OFF, PAPER = (
    "VERIFIED WORKING", "DEGRADED", "FAILED", "UNVERIFIED", "OFF", "PAPER ONLY")
BLOCKED = "BLOCKED"   # Dec 17 (Peter): execution unavailable - positions unreadable, so no live order on ANY venue
NOVIG_POS_MAX_MIN = 15   # executor.SNAP_MAX_MIN: an older Novig positions snapshot is unreadable to the executor
ACTIVE_LANES = ("LANE 1", "HR1", "BOARD V4", "12K", "BM1")
PAPER_LANES = {   # registered paper tests: listed, never checked as live lanes, never alerted
    "SLOW-HR Type P (reg 11) + DOG BAND +100 to +299 (reg 12)": "paper only - no live order path",
    "LANE 2 low-limit (reg 8)": "paper / dry run - no live order path",
    "BM1 NHL totals": "paper only since Dec 10 (paused for live and manual)",
}
EXEC_STALE_MIN = 15            # no completed executor run for this long = cannot execute
LIQ_STALE_MIN = 30             # no successful liquidity-feed run for this long = Board / 12K cannot evaluate
FEED_STALE_MIN = 20            # the sharp feed's last successful upstream fetch older than this = Lane 1 / HR1 blind
BM1_WINDOW_UNVERIFIED_MIN = 12  # the watcher's newest 5-minute window older than this = not verified
BM1_WINDOW_FAIL_MIN = 20       # ... older than this = the watcher is not reporting
NOVIG_SNAP_MIN = 30            # the home runner's Novig snapshot older than this = Novig orders cannot be confirmed
UNVERIFIED_WARN_MIN = 10
REMIND_MIN = 30
HR1_HOURS_ET = (6, 24)         # HR1 pushes 6 AM - midnight ET (Peter, Dec 8)
PERF_MARK = {"LANE 1": "rule_plays", "BOARD V4": "board_plays", "12K": "k12_plays", "BM1": "bm1_plays"}
K12_V3_MIN_HIST = 8   # executor.K12_V3_MIN_PAST
UNAVAIL = {"12K": "12k unavailable", "BM1": "bm1 unavailable", "BOARD V4": "board unavailable", "LANE 1": "rules unavailable"}
SWITCH = {"LANE 1": "EXEC_LIVE", "BOARD V4": "EXEC_BOARD_LIVE", "12K": "EXEC_12K_LIVE", "BM1": "EXEC_BM1_LIVE"}
NOVIG_LANES = ("LANE 1", "BOARD V4", "12K", "BM1")   # lanes whose orders can route to Novig (the home runner)


def C(sev, text, book=None, market=None, code=None):
    """One cause. sev: fail | degr | unver."""
    return {"sev": sev, "text": text, "book": book, "market": market, "code": code or text.split(":")[0][:40]}


def _age(now, t):
    t = lw.tp(t) if isinstance(t, str) else t
    return None if t is None else (now - t).total_seconds() / 60.0


# ----------------------------------------------------------------------------------------------- shared evidence
def exec_causes(lane, ev, now):
    """Execution-path causes for a bot lane, from the executor's own newest COMPLETED runs (never their conclusion)."""
    out = []
    logs = ev.get("exec_logs")
    last = ev.get("exec_last_utc")
    a = _age(now, last)
    if a is None:
        out.append(C("unver", "no completed executor run could be read", code="exec unread"))
    elif a > EXEC_STALE_MIN:
        out.append(C("fail", f"no completed executor run for {a:.0f} min - plays cannot be placed", code="exec gap"))
    if not logs or not logs[0]:
        out.append(C("unver", "the newest executor log could not be read", code="exec log"))
        return out
    new = logs[0]
    if not re.search(rf"\s{re.escape(PERF_MARK[lane])}\s+\d+\.\d+s", new) or UNAVAIL[lane] in new:
        out.append(C("fail", f"the executor did not evaluate {lane} in its newest run", code="exec eval"))
    if lane == "12K":
        # Dec 17 (Peter): v3 failed closed for three days on "fewer than 8 earlier prints" while this said VERIFIED
        # WORKING. Short or vanishing ranking history now fails the lane.
        def _hist(txt):
            m_ = re.search(r"12K v3 history: (\d+) NFL first prints; (\d+) trigger\(s\) refused for short history", txt or "")
            return (int(m_.group(1)), int(m_.group(2))) if m_ else None
        h0 = _hist(new)
        h1 = _hist(logs[1] if len(logs) > 1 else "")
        if h0 and h0[1] > 0:
            out.append(C("fail", f"12K v3 refused {h0[1]} NFL trigger(s) for short ranking history ({h0[0]} prints)",
                         code="k12 history"))
        elif h0 and h0[0] < K12_V3_MIN_HIST:
            out.append(C("fail", f"12K v3 ranking history is only {h0[0]} NFL first prints (needs {K12_V3_MIN_HIST})",
                         code="k12 history"))
        elif h0 and h1 and h0[0] < h1[0] * 0.8:
            out.append(C("fail", f"12K v3 ranking history fell from {h1[0]} to {h0[0]} NFL first prints in one run",
                         code="k12 history"))
    both = sorted(set(lw.eval_errors(logs[0])) & set(lw.eval_errors(logs[1] if len(logs) > 1 else "")))
    if both:
        out.append(C("fail", "trigger-evaluation error in the two newest executor runs: " + ", ".join(both),
                     code="exec error"))
    if "exposure reconciliation: FAILED" in new:
        out.append(C("fail", "the executor cannot read its venue exposure (it fails closed - no orders)",
                     code="exposure"))
    m = re.search(r"registry: (read [^\n]*|UNREADABLE[^\n]*|no REGISTRY_TOKEN[^\n]*)", new)
    rl = m.group(1) if m else ""
    if any(x in rl for x in ("write FAILED", "UNREADABLE", "LOST UPDATE", "no REGISTRY_TOKEN")):
        out.append(C("fail", "the order registry cannot be written and read back - duplicate protection cannot be "
                             "confirmed (the bot fails closed)", code="registry io"))
    elif "read-back FAILED" in rl and not ("STALE READ" in rl and "present 1s later" in rl):
        # Dec 10 (2:51 PM false alarm on four lanes): a STALE READ means the probe was absent on the first read and
        # PRESENT one second later - the write is confirmed, it is read-after-write consistency, not a lost write.
        # The read-back is a diagnostic (registry.selftest), not an order gate. Only a read-back that never shows
        # the write (LOST UPDATE / UNREADABLE, above) or one this code does not recognise degrades the lane.
        out.append(C("degr", "the order registry read-back was not clean (" + rl.split("read-back FAILED", 1)[1][:80].strip()
                     + ")", code="registry readback"))
    return out


def notify_causes(ev, logs=None):
    """The notification path: an active probe of each channel (no message sent) plus delivery results in the logs."""
    out = []
    pr = ev.get("probe") or {}
    down = [ch for ch in ("Telegram", "ntfy") if pr.get(ch) is False]
    unk = [ch for ch in ("Telegram", "ntfy") if pr.get(ch) is None]
    if len(down) == 2:
        out.append(C("fail", "Telegram and ntfy both unreachable - alerts cannot reach your phone", book="Telegram+ntfy",
                     code="notify down"))
    elif down:
        out.append(C("degr", f"{down[0]} unreachable - alerts arrive on the other channel only", book=down[0],
                     code=f"notify {down[0]}"))
    if unk and not down:
        out.append(C("unver", f"{'/'.join(unk)} not probed", code="notify unprobed"))
    bad = lw.notify_problems((logs or [""])[0]) if logs else {}
    if bad:
        out.append(C("degr", "notifications did not deliver in the newest executor run: "
                     + ", ".join(f"{k} x{v}" for k, v in sorted(bad.items())), code="notify delivery"))
    return out


def novig_causes(ev, now):
    a = ev.get("novig_snap_age_min")
    if a is None:
        return [C("unver", "the Novig home-runner snapshot could not be read", book="Novig", code="novig unread")]
    if a > NOVIG_SNAP_MIN:
        return [C("degr", f"Novig home runner silent: its snapshot is {a:.0f} min old - Novig orders and bids cannot be "
                          f"confirmed (other venues unaffected)", book="Novig", code="novig runner")]
    return []


def execution_block(ev, now=None):
    """Dec 17 (Peter: "Fix lane health so it reports BLOCKED when execution is unavailable"). Reasons every live order is
    blocked on every venue, or [] when execution is available. Novig's positions come from the home runner's snapshot
    (the cloud read is geo-blocked by design), so a failed or stale snapshot means the executor is blind - the exact
    12:21 PM Dec 17 outage that lane health missed. Order-status reads are included: recovery is declared only when
    BOTH position and order-status reads succeed. Evidence that could not be read is NOT a block (it is UNVERIFIED)."""
    out = []
    age, ok = ev.get("novig_snap_age_min"), ev.get("novig_snap_ok")
    if age is not None:
        if ok is False:
            out.append(f"Novig positions unreadable ({str(ev.get('novig_snap_err') or 'home runner read failed')[:90]})")
        elif age > NOVIG_POS_MAX_MIN:
            out.append(f"Novig positions snapshot {age:.0f} min old (limit {NOVIG_POS_MAX_MIN})")
    oo = ev.get("novig_oo")
    if isinstance(oo, dict) and oo.get("asked") and (oo.get("answered") or 0) < oo["asked"]:
        out.append(f"Novig order-status reads failing ({oo.get('answered') or 0} of {oo['asked']} answered)")
    for v in ev.get("exec_blind") or []:
        if v != "Novig":
            out.append(f"{v} positions unreadable in the latest executor run")
    return out


def registry_causes(lane, ev):
    reg = ev.get("reg")
    if reg is None:
        return [C("unver", "the private order registry could not be read by the monitor", code="registry unread")]
    return [C("fail", r, code="outage") for r in lw.registry_reasons(reg, lw.LANE_KEY.get(lane, ()))]


# ----------------------------------------------------------------------------------------------- data + coverage
def sharp_causes(lane, ev, now):
    out = []
    fh = ev.get("feed_health")
    a = _age(now, (fh or {}).get("last_fetch_ok_utc")) if isinstance(fh, dict) else None
    if fh is None:
        out.append(C("unver", "the sharp feed's health record could not be read", code="feed unread"))
    elif a is None or a > FEED_STALE_MIN:
        out.append(C("fail", "sharp feed stale: last successful upstream fetch "
                     + (f"{a:.0f} min ago" if a is not None else "never recorded"), book="The Odds API", code="feed stale"))
    odds = ev.get("odds")
    need = lw.LANES[lane]["sharp"]
    if not isinstance(odds, dict) or lw.tp(odds.get("updated_utc")) is None:
        out.append(C("fail", "odds snapshot unreadable", code="odds unread"))
        return out
    oa = _age(now, odds.get("updated_utc"))
    if oa > lw.SHARP_STALE_MIN:
        out.append(C("fail", f"odds snapshot {oa:.0f} min old", code="odds stale"))
        return out
    missing, judged = [], 0
    for lg, mk, books in need:
        r, j = lw.sharp_reasons(odds, now, [(lg, mk, books)])
        if not any("not judged" in x for x in j):
            judged += 1            # a league with no games soon has nothing to cover: not a coverage gap
        for x in r:
            b = x.split(" ", 1)[0]
            missing.append(C("degr", x, book=b, market=f"{lg} totals", code=f"cov {lg} {b}"))
    if missing and judged and len({m["market"] for m in missing}) >= judged:
        for m in missing:
            m["sev"] = "fail"      # every judged league is missing a required book: the lane cannot evaluate
    return out + missing


def liq_causes(lane, ev, now):
    out = []
    a = _age(now, ev.get("liq_last_ok_utc"))
    if a is None:
        out.append(C("unver", "liquidity-feed runs could not be read", code="liq unread"))
    elif a > LIQ_STALE_MIN:
        out.append(C("fail", f"no successful liquidity-feed run for {a:.0f} min - exchange money cannot be read",
                     book="Kalshi/Novig/ProphetX", code="liq stale"))
    req = lw.LANES[lane]["liq"]
    r, _ = lw.liq_reasons(ev.get("liq") or [], now)
    if lane == "12K":
        r2, _ = lw.liq_reasons(ev.get("liq") or [], now, req["leagues"], req["market"], lw.K12_HOURS, lw.K12_MIN_ALERTS)
        r = r + [x for x in r2 if x not in r]
    for x in r:
        b = x.split(" ", 1)[0]
        # 12K needs all three books; Board V4 needs a second book - one book gone degrades it, all gone fails it
        sev = "fail" if (lane == "12K" or len(r) >= len(lw.LIQ_BOOKS)) else "degr"
        out.append(C(sev, x, book=b, market=("NFL moneyline" if lane == "12K" else "exchange books"), code=f"liq {b}"))
    return out


def bm1_causes(ev, now):
    """From the watcher's newest 5-minute window (published to the private registry every window)."""
    w = ev.get("bm1_window")
    if not isinstance(w, dict):
        return [C("unver", "the BM1 watcher has not published a 5-minute window yet", code="bm1 window")], []
    a = _age(now, w.get("written_utc"))
    if a is None or a > BM1_WINDOW_FAIL_MIN:
        return [C("fail", f"the BM1 watcher is not reporting (newest window "
                          f"{'unknown' if a is None else f'{a:.0f} min'} old) - triggers are not being evaluated",
                  code="bm1 silent")], []
    if a > BM1_WINDOW_UNVERIFIED_MIN:
        return [C("unver", f"the BM1 watcher's newest window is {a:.0f} min old", code="bm1 window")], []
    out = [C(p.get("sev") if p.get("sev") in ("fail", "unver") else "degr", p.get("text") or "", book=p.get("book"),
             market=p.get("market"), code=p.get("code")) for p in (w.get("problems") or []) if isinstance(p, dict)]
    if w.get("watched") and (w.get("pinnacle_newest_update_min") is None or w.get("hardrock_newest_update_min") is None) \
            and not any(c["code"].startswith("unmeasured") for c in out):
        out.append(C("unver", "price freshness not measured in the newest window", code="unmeasured freshness"))
    paper = [p.get("text") for p in (w.get("paper") or []) if isinstance(p, dict)]
    return out, paper


def bm1_exec_extra(ev, now):
    out = []
    for k, v in lw.bm1_exec_check(now, ev.get("bm1_rows") or [], ev.get("exe_runs") or []).items():
        out.append(C("fail" if k == "BM1_NOT_ACTED" else "degr", v, code=k.lower()))
    return out


# ----------------------------------------------------------------------------------------------- one lane
def assess(lane, ev, now):
    """{state, causes, paper, why_off}. Pure given the evidence dict."""
    res = {"lane": lane, "causes": [], "paper": []}
    sw = ev.get("switches")
    if lane in SWITCH:
        if sw is None:
            res["causes"].append(C("unver", "the lane switches could not be read from the executor log", code="switch"))
        elif sw.get(SWITCH[lane]) not in (None, "on"):
            return dict(res, state=OFF, why_off=f"switch {SWITCH[lane]} is {sw.get(SWITCH[lane])} (yours)")
        stop = ev.get("stop")
        if stop == "user":
            return dict(res, state=OFF, why_off="your STOP brake is on")
        if stop in ("auto", "unknown"):
            res["causes"].append(C("fail", f"the bot is paused ({stop} STOP) - no orders can go out", code="stop"))
    if lane == "HR1" and os.environ.get("HR1_PAUSED", "1") != "0":
        # Dec 16: HR1 was paused Dec 15 (sharp_monitor HR1_PAUSED, default on) but this still reported it VERIFIED WORKING
        return dict(res, state=OFF, why_off="paused since Dec 15 (Peter) - BET NOW pushes off; would-flags still recorded")
    if lane == "HR1":
        h = now.astimezone(ET).hour
        if not (HR1_HOURS_ET[0] <= h < HR1_HOURS_ET[1]):
            return dict(res, state=OFF, why_off="outside HR1's push hours (6 AM - midnight ET)")
    if lane in SWITCH:
        blk = execution_block(ev, now)
        if blk:   # Dec 17: no live order can go out on any venue - nothing else about the lane matters until it clears
            return dict(res, state=BLOCKED, causes=[C("fail", t, code="blocked") for t in blk])
    cs = res["causes"]
    if lane in ("LANE 1", "HR1"):
        cs += sharp_causes(lane, ev, now)
    elif lane in ("BOARD V4", "12K"):
        cs += liq_causes(lane, ev, now)
    elif lane == "BM1":
        c, paper = bm1_causes(ev, now)
        cs += c
        res["paper"] = paper
        cs += bm1_exec_extra(ev, now)
    if lane in SWITCH:
        cs += exec_causes(lane, ev, now)
        cs += registry_causes(lane, ev)
    if lane in NOVIG_LANES:
        cs += novig_causes(ev, now)
    cs += notify_causes(ev, ev.get("exec_logs") if lane in SWITCH else None)
    sevs = {c["sev"] for c in cs}
    state = FAILED if "fail" in sevs else DEGRADED if "degr" in sevs else UNVERIFIED if "unver" in sevs else VERIFIED
    return dict(res, state=state)


def assess_all(ev, now):
    return {ln: assess(ln, ev, now) for ln in ACTIVE_LANES}


# ----------------------------------------------------------------------------------------------- alert policy
def _sig(a):
    return a["state"] + "|" + "|".join(sorted(c["code"] for c in a["causes"] if c["sev"] != "unver" or
                                              a["state"] == UNVERIFIED))


def _et(t):
    return t.astimezone(ET).strftime("%-I:%M %p ET") if t else "never (since monitoring began)"


def _causes_text(a):
    lines = []
    for c in sorted(a["causes"], key=lambda c: {"fail": 0, "degr": 1, "unver": 2}[c["sev"]]):
        where = " | ".join(x for x in (f"book: {c['book']}" if c.get("book") else "",
                                       f"market: {c['market']}" if c.get("market") else "") if x)
        lines.append(f"- {c['text']}" + (f" ({where})" if where else ""))
    return "\n".join(lines)


def problem_text(lane, a, last_ok, now, kind):
    """kind: NEW | CHANGED | REMINDER. Most important first: lane and state, then each cause."""
    unable = a["state"] == FAILED
    head = {"NEW": "", "CHANGED": "CHANGED - ", "REMINDER": "STILL "}[kind]
    title = f"{head}{a['state']}: {lane}" + (" - UNABLE TO EVALUATE" if unable else "")
    since = a.get("_since")
    lines = [title, _causes_text(a),
             f"Last verified working: {_et(last_ok)}" + (f" ({(now - last_ok).total_seconds() / 60:.0f} min ago)"
                                                         if last_ok else ""),
             (f"Problem open since {_et(since)} ({(now - since).total_seconds() / 60:.0f} min)." if since and kind != "NEW"
              else "")]
    if unable:
        lines.append(f"Zero {lane} plays mean NOTHING until this clears.")
    elif a["state"] == UNVERIFIED:
        lines.append(f"{lane} has not been confirmed working - zero plays cannot be trusted yet.")
    else:
        lines.append("The rest of the lane is still evaluated.")
    return title, "\n".join(x for x in lines if x)


def recovered_text(lane, prob, now):
    since = lw.tp(prob.get("since"))
    dur = f" after {(now - since).total_seconds() / 60:.0f} min" if since else ""
    title = f"RECOVERED: {lane} verified working"
    return title, (f"{title} at {_et(now)}{dur}: fresh data, market coverage, trigger evaluation, execution and "
                   f"notification paths all confirmed.\nWas: {prob.get('state')} - {prob.get('summary')}")


def ev_readable(assessed):
    """Restore only on positive evidence: no lane left UNVERIFIED for the Novig snapshot being unreadable."""
    return not any(c.get("code") == "novig unread" for a in assessed.values() for c in a.get("causes") or [])


def alert_step(state, assessed, now):
    """(messages, new state). state = {"last_ok": {lane: iso}, "open": {lane: {...}}, "unver_since": {lane: iso}}.
    Pure: every decision about what to send lives here."""
    st = {"last_ok": dict((state or {}).get("last_ok") or {}), "open": dict((state or {}).get("open") or {}),
          "unver_since": dict((state or {}).get("unver_since") or {})}
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
    msgs = []
    # Dec 17 (Peter): ONE message when execution becomes blocked and ONE when it is restored - not one per lane, no
    # reminders. Restored only when position AND order-status reads are confirmed again (no block, evidence readable).
    st["block"] = (state or {}).get("block")
    blocked = {ln: a for ln, a in assessed.items() if a["state"] == BLOCKED}
    if blocked and not st["block"]:
        why = next(iter(blocked.values()))["causes"]
        msgs.append(("EXECUTION BLOCKED",
                     "EXECUTION BLOCKED: no live orders on ANY venue for " + ", ".join(blocked) + ".\n"
                     + "\n".join(f"- {c['text']}" for c in why)
                     + "\nExposure cannot be verified, so every order path is held (takes, resting bids, re-posts, "
                       "remainders). Cancels still work. You will get one message when it is restored."))
        st["block"] = {"since": iso(now), "why": "; ".join(c["text"] for c in why)[:300], "lanes": sorted(blocked)}
    elif not blocked and st["block"] and ev_readable(assessed):
        since = lw.tp(st["block"].get("since"))
        msgs.append(("EXECUTION RESTORED",
                     f"EXECUTION RESTORED at {_et(now)}" + (f" after {(now - since).total_seconds() / 60:.0f} min" if since else "")
                     + ": Novig position and order-status reads confirmed; live orders can go out again on every venue."
                     + f"\nWas: {st['block'].get('why')}"))
        st["block"] = None
    for lane, a in assessed.items():
        prob = st["open"].get(lane)
        if a["state"] == BLOCKED:   # reported once above, never per lane
            st["unver_since"].pop(lane, None)
            st["open"].pop(lane, None)
            continue
        last_ok = lw.tp(st["last_ok"].get(lane))
        if a["state"] == VERIFIED:
            st["last_ok"][lane] = iso(now)
            st["unver_since"].pop(lane, None)
            if prob:
                msgs.append(recovered_text(lane, prob, now))
                st["open"].pop(lane, None)
            continue
        if a["state"] in (OFF, PAPER):
            st["unver_since"].pop(lane, None)
            st["open"].pop(lane, None)          # a lane you switched off is no longer an active-lane problem
            continue
        if a["state"] == UNVERIFIED:
            us = lw.tp(st["unver_since"].get(lane)) or now
            st["unver_since"][lane] = iso(us)
            if not prob and (now - us).total_seconds() / 60 <= UNVERIFIED_WARN_MIN:
                continue                         # startup grace: up to 10 minutes, silently
            a = dict(a, _since=lw.tp((prob or {}).get("since")) or us)
        else:
            st["unver_since"].pop(lane, None)
            a = dict(a, _since=lw.tp((prob or {}).get("since")) or now)
        sig = _sig(a)
        if not prob:
            kind = "NEW"
        elif prob.get("sig") != sig:
            kind = "CHANGED"
        elif (now - (lw.tp(prob.get("last_sent")) or now)).total_seconds() / 60 >= REMIND_MIN - 0.5:
            kind = "REMINDER"
        else:
            continue                             # deduplicated: already told, not yet 30 minutes
        msgs.append(problem_text(lane, a, last_ok, now, kind))
        st["open"][lane] = {"state": a["state"], "sig": sig, "since": iso(a["_since"]), "last_sent": iso(now),
                            "summary": "; ".join(c["text"] for c in a["causes"])[:300]}
    return msgs, st


# ----------------------------------------------------------------------------------------------- summary lines
def evidence_line(lane, ev, now):
    """Counts and minutes behind a lane's state, for the log (never prices or money)."""
    if not ev:
        return ""
    bits = []
    a = _age(now, ev.get("exec_last_utc"))
    if lane in SWITCH and a is not None:
        bits.append(f"executor ran {a:.0f} min ago")
    if lane == "BM1" and isinstance(ev.get("bm1_window"), dict):
        w = ev["bm1_window"]
        bits.append(f"window {_age(now, w.get('written_utc')):.0f} min old: watched {w.get('watched')}, evaluations "
                    f"{w.get('evaluations')}, odds calls {w.get('odds_calls')} ({w.get('odds_errors')} failed), newest "
                    f"update Pinnacle {w.get('pinnacle_newest_update_min')} min / Hard Rock "
                    f"{w.get('hardrock_newest_update_min')} min, coverage {w.get('coverage')}")
    if lane in NOVIG_LANES and ev.get("novig_snap_age_min") is not None:
        bits.append(f"Novig runner snapshot {ev['novig_snap_age_min']:.0f} min old")
    pr = ev.get("probe") or {}
    bits.append("probes " + ", ".join(f"{k} {'ok' if v else 'FAILED' if v is False else 'not set'}" for k, v in pr.items()))
    return " | evidence: " + "; ".join(bits)


def summary(assessed, qualifying, state, now, ev=None):
    """One line per lane: the state, ZERO QUALIFYING vs UNABLE TO EVALUATE, and the last verified time.
    Dec 10 (Peter): ZERO QUALIFYING TRIGGERS only when the actual count is zero AND evaluation is verified."""
    out = []
    for lane, a in assessed.items():
        q = (qualifying or {}).get(lane)
        lo = lw.tp(((state or {}).get("last_ok") or {}).get(lane))
        if a["state"] == VERIFIED:
            # Dec 18 (Peter): "N qualifying today: P placed, S qualified but not placed (top reason)" where the outcome
            # store is readable, "placed/skipped unknown" where it is not - never a zero for an unknown
            z = lw.qualifying_text(q, ((ev or {}).get("qual_outcomes") or {}).get(lane))
            line = f"{lane}: VERIFIED WORKING - {z}"
        elif a["state"] == OFF:
            line = f"{lane}: OFF - {a.get('why_off')} (not monitored as a failure)"
        elif a["state"] == BLOCKED:
            line = f"{lane}: BLOCKED - no live orders on any venue: " + "; ".join(c["text"] for c in a["causes"])
        elif a["state"] == FAILED:
            line = f"{lane}: FAILED - UNABLE TO EVALUATE: " + "; ".join(c["text"] for c in a["causes"] if c["sev"] == "fail")
        else:
            line = f"{lane}: {a['state']} - " + "; ".join(c["text"] for c in a["causes"] if c["sev"] != "fail")
        line += f" | last verified {_et(lo) if lo else 'not yet'}"
        if a.get("paper"):
            line += " | paper capture: " + "; ".join(a["paper"])
        if a["state"] != OFF:
            line += evidence_line(lane, ev, now)
        out.append(line)
    for name, why in PAPER_LANES.items():
        out.append(f"{name}: PAPER ONLY - {why}")
    return out
