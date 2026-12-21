#!/usr/bin/env python3
"""FEED WATCH - independent heartbeat for live-feed integrity (Peter, Nov 26 2026: "Implement feed-failure, quota and
outage warnings immediately. Use an independent heartbeat so warnings work even when the feed itself fails. Include
recovery notifications.")

Why: The Odds API quota ran out at 6:00 AM ET on Nov 26 and the alert feed failed 57 runs in a row over 4 h 40 min
with no warning to anyone. A failing feed cannot report its own failure, so this job watches from outside: it runs on
its own schedule AND after every liquidity-monitor run (a separate feed), reads GitHub's run history, and alerts
Telegram + ntfy through executor.tg_push.

Checks (active hours 9 AM - midnight ET for gaps; failures and quota always):
  FEED_FAIL      latest sharp-monitor run failed (2+ in a row)    cause QUOTA when its log shows HTTP 401/429
  FEED_GAP       no successful sharp-monitor run for GAP_FEED_MIN
  LIQ_GAP        no successful liquidity-monitor run for GAP_LIQ_MIN (Dogs' feed)
  EXEC_GAP       no completed executor run for GAP_EXEC_MIN
  QUOTA_50/70/80 The Odds API credits used crossed 50 / 70 / 80 % of ODDS_QUOTA (credits_left from odds_screen.json)
Each condition alerts ONCE when it starts and sends a RECOVERED message when it clears. State: feed_watch_state.json in
the Actions cache. TEST=1 sends one test warning and one test recovery through both channels and reports delivery.
Log: counts only.
"""
import json
import re
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

REPO = os.environ.get("GITHUB_REPOSITORY") or "faros4life/sharp-monitor"
STATE = os.environ.get("FW_STATE") or "fw_state/feed_watch_state.json"
GAP_FEED_MIN = int(os.environ.get("GAP_FEED_MIN") or "15")
GAP_LIQ_MIN = int(os.environ.get("GAP_LIQ_MIN") or "25")
GAP_EXEC_MIN = int(os.environ.get("GAP_EXEC_MIN") or "25")
QUOTA = int(os.environ.get("ODDS_QUOTA") or "5000000")
ET_OFF = timedelta(hours=-5)


def tp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None


def runs(wf, n=6):
    out = subprocess.run(["gh", "run", "list", "-R", REPO, "-w", wf, "-L", str(n), "--json",
                          "databaseId,createdAt,updatedAt,status,conclusion"], capture_output=True, text=True,
                         timeout=60)
    if out.returncode:
        raise RuntimeError(f"gh run list {wf} failed")
    return json.loads(out.stdout or "[]")


def log_has(run_id, needles):
    out = subprocess.run(["gh", "run", "view", "-R", REPO, str(run_id), "--log-failed"], capture_output=True,
                         text=True, timeout=90)
    t = out.stdout or ""
    return any(n in t for n in needles)


def active(now):
    return 9 <= (now + ET_OFF).hour <= 23


def evaluate(now, feed, liq, exe, credits_left, quota=QUOTA, quota_cause=None, health=None):
    """{condition: detail} currently TRUE. Pure given its inputs (run lists newest first).

    `health` is sharp_monitor's feed_health block out of alerts.json. Nov 26: every check below it
    reads RUN CONCLUSIONS, which caught the Nov 26 outage only because those runs honestly failed. A
    run that exits 0 having fetched nothing is invisible to all of them, and that is the case Peter
    named first - a rewritten alerts.json is not proof of fresh data. FEED_STALE reads the last
    successful UPSTREAM fetch instead, so it fires behind a green run and a freshly written file."""
    bad = {}
    if health is not None:
        last = tp(health["last_fetch_ok_utc"]) if health.get("last_fetch_ok_utc") else None
        # Dec 6: the monitor stops polling at midnight ET by design (its runs then record "no poll attempted"), so
        # an ungated FEED_STALE fired every night at ~12:12 AM and "recovered" when polling resumed. Gated to active
        # hours like FEED_GAP; a feed that fails to resume is caught at the start of the window.
        if not active(now):
            pass
        elif last is None:
            bad["FEED_STALE"] = "the feed has never recorded a successful upstream fetch"
        elif (now - last) > timedelta(minutes=GAP_FEED_MIN):
            bad["FEED_STALE"] = (f"last SUCCESSFUL upstream fetch was "
                                 f"{round((now - last).total_seconds() / 60)} min ago "
                                 f"(state {health.get('state')}) - runs may still be green")
        if health.get("quota_exhausted"):
            cl = health.get("credits_remaining")
            bad["QUOTA_OUT"] = ("The Odds API credits exhausted - the feed has stopped fetching"
                                + (f" ({cl:,} left)" if isinstance(cl, (int, float)) else " (balance unavailable)"))
        elif health.get("state") == "PARTIAL":
            bad["FEED_PARTIAL"] = ("upstream fetch stopped short - "
                                   + (health.get("reason") or "not all due sports were fetched"))
        elif health.get("state") == "NO_EVENTS":
            bad["FEED_EMPTY"] = ("upstream fetch succeeded but returned NO events - "
                                 "not the same as a quiet board with nothing qualifying")
    done = [r for r in feed if r.get("status") == "completed"]
    fails = 0
    for r in done:
        if r.get("conclusion") == "failure":
            fails += 1
        else:
            break
    if fails >= 2:
        bad["FEED_FAIL"] = f"alert feed failed {fails} runs in a row" + (
            " - The Odds API refused the key (quota or key: HTTP 401/429)" if quota_cause else "")
    ok = [tp(r["createdAt"]) for r in done if r.get("conclusion") == "success"]
    if active(now):
        if not ok or (now - max(ok)) > timedelta(minutes=GAP_FEED_MIN):
            mins = round((now - max(ok)).total_seconds() / 60) if ok else None
            bad["FEED_GAP"] = f"no successful alert-feed run for {mins} min"
        lok = [tp(r["createdAt"]) for r in liq if r.get("conclusion") == "success"]
        if not lok or (now - max(lok)) > timedelta(minutes=GAP_LIQ_MIN):
            bad["LIQ_GAP"] = (f"no successful liquidity-feed run for "
                              f"{round((now - max(lok)).total_seconds() / 60) if lok else '?'} min (Dogs' feed)")
        eok = [tp(r["createdAt"]) for r in exe if r.get("status") == "completed"]
        if not eok or (now - max(eok)) > timedelta(minutes=GAP_EXEC_MIN):
            bad["EXEC_GAP"] = (f"no completed executor run for "
                               f"{round((now - max(eok)).total_seconds() / 60) if eok else '?'} min")
    if isinstance(credits_left, (int, float)) and quota:
        used = 1 - credits_left / quota
        for lvl in (80, 70, 50):
            if used >= lvl / 100:
                bad[f"QUOTA_{lvl}"] = (f"The Odds API: {100 * used:.0f}% of the monthly quota used "
                                       f"({credits_left:,.0f} credits left of {quota:,})")
                break
    import paid_data
    if paid_data.paid_off():   # Dec 21 (Peter): the paid alert feed is off ON PURPOSE - its silence is not an outage
        bad = {k: v for k, v in bad.items() if not (k.startswith("FEED_") or k.startswith("QUOTA_"))}
    return bad


def transitions(prev, now_bad):
    """(started, cleared): conditions to alert and to report as recovered."""
    prev = {k: v for k, v in (prev or {}).items() if not str(k).startswith("_")}   # Dec 9: "_" keys are bookkeeping
    started = {k: v for k, v in now_bad.items() if k not in prev}
    cleared = [k for k in prev if k not in now_bad]
    # A quota LEVEL stepping up (50 -> 70) is not a recovery of the lower level. Nov 26: this used to
    # int() the suffix of anything starting with QUOTA_, so the new QUOTA_OUT condition crashed the
    # whole monitor on its first transition - a watchdog that dies on an unexpected key is worse than
    # one that misses, so only numeric levels are laddered and every other key passes through.
    def _lvl(k):
        tail = k.split("_", 1)[1] if "_" in k else ""
        return int(tail) if tail.isdigit() else None
    levels = [v for v in (_lvl(k) for k in now_bad if k.startswith("QUOTA_")) if v is not None]
    hi = max(levels or [0])
    cleared = [k for k in cleared
               if not (k.startswith("QUOTA_") and (_lvl(k) is not None) and _lvl(k) < hi)]
    return started, cleared


def warn_text(k, v, now_et, still=False):
    if str(k).startswith("MISSED:"):   # Dec 16: most important first - the play
        lane = {"rules": "LANE 1", "board": "BOARD V4", "12k": "12K", "hr1": "HR1", "bm1": "BM1"}.get(k[7:].split("|")[0], "LANE")
        return f"MISSED TRIGGER: {lane}", f"MISSED TRIGGER ({lane}): {v}.\nChecked {now_et:%-I:%M %p} ET by the feed watch."
    if k == "MISSED_CHECK_BLIND":
        return "MISSED-TRIGGER CHECK BLIND", f"MISSED-TRIGGER CHECK BLIND: {v}.\nChecked {now_et:%-I:%M %p} ET."
    if str(k).startswith("WF_"):   # Dec 16: most important first - which job, what is wrong
        kind, _, name = k.partition(":")
        word = {"WF_FAIL": "FAILING", "WF_STALE": "NOT RUNNING", "WF_STUCK": "STUCK", "WF_UNREADABLE": "UNWATCHED",
                "WF_WATCH_ERROR": "UNWATCHED"}.get(kind, "PROBLEM")
        job = (name.split("/")[-1].rsplit(".", 1)[0] if name else "all jobs").upper()
        head = f"{'STILL ' if still else ''}{word}: {job}"
        return head, f"{head}\n{v}.\nChecked {now_et:%-I:%M %p} ET by the job watch. Repeats every 6 h until it clears."
    if k.startswith("LANE_UNABLE:") or k in ("NOTIFY_FAIL", "TRIGGER_EVAL_ERROR"):
        import lane_watch as lw
        return lw.warning_text(k, v, now_et)
    if k == "BM1_NOT_ACTED":   # Dec 10 (Peter: most important first)
        return "BM1 PLAY MAY BE MISSED", f"BM1 PLAY MAY BE MISSED: {v}.\nChecked {now_et:%-I:%M %p} ET by the feed watch."
    if k == "BM1_NOTICE_FAIL":
        return "BM1 NOTICE NOT DELIVERED", f"BM1 NOTICE NOT DELIVERED: {v}.\nChecked {now_et:%-I:%M %p} ET by the feed watch."
    return f"FEED WARNING: {k}", f"FEED WARNING ({k}): {v}.\nChecked {now_et:%-I:%M %p} ET by the independent feed watch."


def recover_text(k, was, now_et):
    if str(k).startswith("MISSED:"):
        return "TRIGGER ACCOUNTED FOR", f"TRIGGER ACCOUNTED FOR as of {now_et:%-I:%M %p} ET (was: {was})."
    if str(k).startswith("WF_"):
        job = (k.partition(":")[2].split("/")[-1].rsplit(".", 1)[0] or "jobs").upper()
        return f"RECOVERED: {job}", f"RECOVERED: {job} as of {now_et:%-I:%M %p} ET (was: {was})."
    if k.startswith("LANE_UNABLE:") or k in ("NOTIFY_FAIL", "TRIGGER_EVAL_ERROR"):
        import lane_watch as lw
        return lw.recovered_text(k, was, now_et)
    if k == "BM1_NOT_ACTED":
        return ("BM1 CLEARED", f"BM1 CLEARED as of {now_et:%-I:%M %p} ET: an executor run has completed since the flag, or "
                               f"the flag passed its 60-minute window (was: {was}).")
    return f"FEED RECOVERED: {k}", f"RECOVERED ({k}): back to normal as of {now_et:%-I:%M %p} ET (was: {was})."


def exec_logs(exe, n=2):
    """Logs of the newest n COMPLETED executor runs, newest first (for delivery and evaluation checks)."""
    out = []
    for r in [r for r in exe if r.get("status") == "completed"][:n]:
        p = subprocess.run(["gh", "run", "view", "-R", REPO, str(r["databaseId"]), "--log"], capture_output=True,
                           text=True, timeout=120)
        out.append(p.stdout or "")
    return out


def registry_doc():
    """The private order registry (open lane outages, guard block). None = unreadable, which the lane watch reports."""
    import registry as rg
    d, _why = rg.read_json(rg.PATH)
    return d


def send(title, text):
    import executor as ex
    ex.tg_push(title, text)
    return dict(ex.NOTIFY)


LOG_CACHE = {}   # run id -> log text: a finished run's log never changes, so each is downloaded once per loop job


def ran(r):
    """A run that actually executed (a run dropped from the concurrency queue completes as 'cancelled' with no log)."""
    return r.get("status") == "completed" and r.get("conclusion") not in ("cancelled", "skipped")


def exec_logs_ran(exe, n=2):
    """Logs of the newest n executor runs that actually ran, newest first."""
    out = []
    for r in [r for r in exe if ran(r)][:n]:
        rid = r["databaseId"]
        if rid not in LOG_CACHE:
            p = subprocess.run(["gh", "run", "view", "-R", REPO, str(rid), "--log"], capture_output=True, text=True,
                               timeout=120)
            if p.returncode:
                out.append("")
                continue
            LOG_CACHE[rid] = p.stdout or ""
        out.append(LOG_CACHE[rid])
    return out


def parse_stop(log_text):
    """The executor's brake as its newest run logged it: None (GO / no command), 'user', 'auto' or 'unknown'."""
    import re
    if not log_text:
        return None
    if "switch state unreadable" in log_text:
        return "unknown"
    m = re.search(r"switch: (GO|STOP|no command)(?: \[(\w+)\])?", log_text)
    if not m or m.group(1) != "STOP":
        return None
    return m.group(2) if m.group(2) in ("user", "auto", "unknown") else "unknown"


def probe_channels(timeout=10):
    """Dec 10 (Peter: VERIFIED WORKING needs a functioning notification path). Each channel is probed WITHOUT sending a
    message: Telegram getChat on the bot's own chat, ntfy a 1-minute poll of the topic. True / False / None (not set).
    Two attempts each, so one dropped packet is not an outage. Nothing about the token or topic is printed."""
    import urllib.request
    out = {}
    tok, chat, topic = (os.environ.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NTFY_TOPIC"))

    def ok(url, check):
        for _ in range(2):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sharp-monitor"}),
                                            timeout=timeout) as r:
                    if r.status == 200 and check(r.read()):
                        return True
            except Exception:
                pass
        return False
    out["Telegram"] = ok(f"https://api.telegram.org/bot{tok}/getChat?chat_id={chat}",
                         lambda b: bool(json.loads(b or b"{}").get("ok"))) if (tok and chat) else None
    out["ntfy"] = ok(f"https://ntfy.sh/{topic}/json?poll=1&since=1m", lambda b: True) if topic else None
    return out


def exec_blind(logs):
    """Venues the latest executor run that READ positions could not read ([] = all read; None = no recent read)."""
    for l in logs or []:
        if not l:
            continue
        m = re.search(r"positions blind: ([^-\n]+) - exposure unverifiable", l)
        if m:
            return [x.strip() for x in m.group(1).split(",") if x.strip()]
        if "venue positions read" in l:
            return []
    return None


def collect_evidence(now, feed, liq, exe, logs):
    """Everything lane_health.assess reads. Each piece that cannot be read is None (UNVERIFIED), never a guess."""
    import lane_watch as lw
    import registry as rg
    ev = {"exec_logs": logs, "exe_runs": exe}
    ok_runs = [tp(r["createdAt"]) for r in exe if ran(r) and r.get("conclusion") == "success"]
    ev["exec_last_utc"] = max(ok_runs) if ok_runs else None
    ev["switches"] = lw.switches(logs[0]) if logs and logs[0] else None
    ev["stop"] = parse_stop(logs[0] if logs else "")
    lok = [tp(r["createdAt"]) for r in liq if r.get("conclusion") == "success"]
    ev["liq_last_ok_utc"] = max(lok) if lok else None
    try:
        ev["feed_health"] = (json.load(open("alerts.json")) or {}).get("feed_health")
    except (OSError, ValueError):
        ev["feed_health"] = None
    ev["odds"] = lw._load("odds_screen.json")
    ev["liq"] = (lw._load("liquidity/alerts.json", "alerts") or []) + (lw._load("liquidity-extra/alerts.json", "alerts") or [])
    ev["reg"] = registry_doc()
    w, _why = rg.read_json("health/bm1_window.json")
    ev["bm1_window"] = w
    snap, _why = rg.read_json("snapshot/novig_positions.json")
    t = tp((snap or {}).get("snapshot_utc")) if isinstance(snap, dict) else None
    ev["novig_snap_age_min"] = (now - t).total_seconds() / 60 if t else None
    # Dec 17: whether the read SUCCEEDED, not just when it was written (a fresh file can say ok:false - 12:21 PM outage)
    ev["novig_snap_ok"] = snap.get("ok") if isinstance(snap, dict) else None
    ev["novig_snap_err"] = snap.get("error") if isinstance(snap, dict) else None
    oo, _why = rg.read_json("snapshot/novig_open_orders.json")
    ev["novig_oo"] = ({"asked": oo.get("asked"), "answered": oo.get("answered")} if isinstance(oo, dict) else None)
    ev["exec_blind"] = exec_blind(logs)
    try:
        ev["bm1_rows"] = [json.loads(x) for x in open("board_move_plays.jsonl") if x.strip()]
    except (OSError, ValueError):
        ev["bm1_rows"] = []
    ev["probe"] = probe_channels()
    try:
        trigs = lw.qualifying_triggers(now)
        ev["qualifying"] = {lane: len(v) for lane, v in trigs.items()}
    except Exception:
        trigs, ev["qualifying"] = {}, {}
    # Dec 18 (Peter): qualified-but-not-placed kept apart from zero qualifying. Reporting only; an unreadable store = None,
    # which the summary prints as "placed/skipped unknown", never as a zero.
    try:
        dec, why_d = rg.read_json("health/lane_decisions.json")
        dec = ((dec or {}).get("items") or {}) if (dec is not None or why_d == "http 404") else None
        bdec, why_b = rg.read_json("health/bm1_decisions.json")
        bdec = ((bdec or {}).get("items") or {}) if (bdec is not None or why_b == "http 404") else None
        orders = (ev["reg"] or {}).get("orders") if isinstance(ev["reg"], dict) else None
        ev["qual_outcomes"] = lw.qualifying_outcomes(trigs, dec, bdec, orders)
    except Exception:
        ev["qual_outcomes"] = {}
    return ev


def check_once(now, prev):
    """One full check. Returns the new state (also written to STATE). FW_DRY=1: prints what it would send and writes
    nothing (no state, no heartbeat) - the dispatch-only lane-health-check workflow, for evidence on demand."""
    dry = os.environ.get("FW_DRY") == "1"
    send_ = (lambda t, b: print(f"  [dry run - not sent] {t}")) if dry else send
    try:
        feed, liq, exe = runs("sharp-monitor.yml", 6), runs("liquidity-monitor.yml", 6), runs("executor-dry-run.yml", 6)
    except Exception as e:
        send("FEED WATCH: cannot read GitHub run history", f"feed-watch could not read run history ({type(e).__name__})."
             " Feed and lane health are UNKNOWN until this clears.")
        print("run history unreadable - warned")
        return prev
    cause = None
    last = next((r for r in feed if r.get("status") == "completed"), None)
    if last and last.get("conclusion") == "failure":
        try:
            cause = log_has(last["databaseId"], ("HTTP Error 401", "HTTP Error 429"))
        except Exception:
            cause = None
    try:
        credits_left = (json.load(open("odds_screen.json")) or {}).get("credits_left")
    except (OSError, ValueError):
        credits_left = None
    try:   # Nov 26: the feed's own account of whether the UPSTREAM fetch worked
        health = (json.load(open("alerts.json")) or {}).get("feed_health")
    except (OSError, ValueError):
        health = None
    if health is None:
        print("feed_health missing from alerts.json - staleness cannot be checked this run")
    bad = evaluate(now, feed, liq, exe, credits_left, QUOTA, cause, health)
    hst, k12_sent = prev.get("_health") or {}, prev.get("_k12_sent") or []
    # Dec 10 (Peter, decision 3): LANE HEALTH - four states for every active lane, every 5 minutes; immediate alerts on
    # DEGRADED / FAILED, reminders every 30 minutes, UNVERIFIED past 10 minutes warned, RECOVERED only when verified.
    try:
        import lane_health as lh
        logs = exec_logs_ran(exe)
        ev = collect_evidence(now, feed, liq, exe, logs)
        assessed = lh.assess_all(ev, now)
        msgs, hst = lh.alert_step(hst, assessed, now)
        for t, b in msgs:
            send_(t, b)
        for line in lh.summary(assessed, ev.get("qualifying"), hst, now, ev):
            print("  lane " + line)
        if msgs:
            print(f"  lane health messages sent: {len(msgs)}")
        doc = {"checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "run_id": os.environ.get("GITHUB_RUN_ID"),
               "lanes": {ln: {"state": a["state"], "last_verified_utc": (hst.get("last_ok") or {}).get(ln),
                              "causes": [c["text"] for c in a["causes"]], "why_off": a.get("why_off"),
                              "paper": a.get("paper") or []} for ln, a in assessed.items()},
               "paper_lanes": lh.PAPER_LANES}
        os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
        json.dump(doc, open(os.path.join(os.path.dirname(STATE) or ".", "lane_status.json"), "w"), indent=1)
        try:   # the heartbeat the executor checks: a silent monitor is itself an alert (every lane UNVERIFIED)
            import registry as rg
            if not dry and not rg.put_json("health/lane_health.json", doc, "lane health"):
                print("  lane health heartbeat NOT written (registry write failed)")
        except Exception as e:
            print(f"  lane health heartbeat NOT written ({type(e).__name__})")
        try:   # Dec 9: 12K triggers the bot cannot price -> one MANUAL PLAY message each (Peter: "do what is smart")
            import executor as ex
            import lane_watch as lw
            hd, _w = __import__("registry").read_json("holds/tracker_pending.json")
            kmsgs, k12_sent = lw.k12_manual(now, lw._load("odds_screen.json"), lw._load(ex.DOGS_FEED, "alerts") or [],
                                            (hd or {}).get("rows") or [], prev.get("_k12_sent"))
            for t, b in kmsgs:
                send_(t, b)
                try:   # Dec 14 (Peter: "Anything manual goes there"): copy to the Manual Alerts chat
                    import manual_chat
                    manual_chat.send(f"{t}\n{b}")
                except Exception:
                    pass
            if kmsgs:
                print(f"  12K manual-play message(s) sent: {len(kmsgs)}")
        except Exception as e:
            bad["K12_MANUAL_ERROR"] = f"the 12K manual-play check could not run ({type(e).__name__})"
    except Exception as e:
        bad["LANE_HEALTH_ERROR"] = (f"the lane-health check could not run ({type(e).__name__}) - every lane is "
                                    f"UNVERIFIED until it does")
    # Dec 16 (Peter): PREGAME missed-trigger check, every loop (5 min). A qualifying Lane 1 / Board V4 / 12K / HR1 trigger
    # 15+ min old whose game has not started, with no order and no recorded outcome, alerts once (RECOVERED when it gets one).
    try:
        import lane_decision_check as ldc
        snap = ldc.snapshot(now)
        if snap is None:
            bad["MISSED_CHECK_BLIND"] = "decision records unreadable - missed triggers cannot be checked"
        else:
            for b in ldc.pregame_missed(*snap[:3], now, snap[3], runs=exe):
                bad[f"MISSED:{b['lane']}|{b['alert_utc']}|{b['game']}"] = (
                    f"{b['game']}" + (f" | {b['bet']}" if b.get("bet") else "")
                    + f" - alert {round((now - tp(b['alert_utc'])).total_seconds() / 60)} min ago, no order and no recorded"
                    f" outcome" + (f"; starts {(tp(b['start_utc']) + ET_OFF):%-I:%M %p} ET" if b.get("start_utc") else ""))
    except Exception as e:
        bad["MISSED_CHECK_BLIND"] = f"the missed-trigger check could not run ({type(e).__name__})"
    # Dec 16 (Peter: "I should never discover another five-day outage myself"): every scheduled job in both repos.
    # Checked every WW_EVERY_MIN; between checks the open WF_* conditions carry forward so they never "recover" falsely.
    ww_at = tp(prev.get("_ww_at"))
    if ww_at is None or now - ww_at >= timedelta(minutes=int(os.environ.get("WW_EVERY_MIN") or "15")):
        try:
            import workflow_watch as ww
            bad.update(ww.check(now, ww.repos_from_env()))
            ww_at = now
        except Exception as e:
            bad["WF_WATCH_ERROR"] = f"the all-jobs watch could not run ({type(e).__name__}) - jobs are UNWATCHED"
    else:
        bad.update({k: v for k, v in prev.items() if str(k).startswith(("WF_FAIL:", "WF_STALE:", "WF_STUCK:",
                                                                          "WF_UNREADABLE:", "WF_WATCH_ERROR"))})
    started, cleared = transitions(prev, bad)
    # Dec 10: the old two-state lane conditions are superseded by lane health - closed silently, never "recovered"
    cleared = [k for k in cleared if not (str(k).startswith("LANE_UNABLE:") or k in ("NOTIFY_FAIL", "TRIGGER_EVAL_ERROR",
                                                                                      "BM1_NOT_ACTED", "BM1_NOTICE_FAIL"))]
    for k, v in started.items():
        send_(*warn_text(k, v, now + ET_OFF))
    for k in cleared:
        send_(*recover_text(k, prev[k], now + ET_OFF))
    # Dec 16: a job outage that stays open is re-sent every WW_REMIND_H hours (active hours) until it clears
    sent = {k: v for k, v in (prev.get("_ww_sent") or {}).items() if k in bad}
    for k in started:
        if str(k).startswith("WF_"):
            sent[k] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    remind_h = float(os.environ.get("WW_REMIND_H") or "6")
    for k, v in bad.items():
        if str(k).startswith("WF_") and k not in started and active(now):
            last = tp(sent.get(k))
            if last is None or now - last >= timedelta(hours=remind_h):
                send_(*warn_text(k, v, now + ET_OFF, still=True))
                sent[k] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    state = dict(bad, _health=hst, _k12_sent=k12_sent or [], _ww_sent=sent,
                 _ww_at=ww_at.strftime("%Y-%m-%dT%H:%M:%SZ") if ww_at else None)
    if not dry:
        os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
        json.dump(state, open(STATE, "w"))
    print(f"feed watch: open conditions {sorted(bad)} | new {len(started)} | recovered {len(cleared)} | "
          f"credits_left known {credits_left is not None}")
    return state


def refresh_checkout():
    """Loop mode: the repo files (feeds, plays) as they are on main NOW, not as they were when the job started."""
    subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", "main"], capture_output=True, timeout=60)
    subprocess.run(["git", "reset", "-q", "--hard", "origin/main"], capture_output=True, timeout=60)


def main():
    if (os.environ.get("TEST") or "").strip() == "1":
        a = send("FEED WATCH TEST - warning", "TEST: feed-watch warning path. No real problem - this is a test.")
        b = send("FEED WATCH TEST - recovered", "TEST: feed-watch recovery path. No real problem - this is a test.")
        print(f"TEST sent: delivery counts {b}")
        return 0
    # Dec 10 (Peter: "Check every active lane every 5 minutes"): GitHub's 5-minute cron barely fires here (runs came every
    # ~10 minutes, only after liquidity-monitor), so the job loops: one check every 5 minutes for FW_LOOP_MIN minutes.
    # The next queued trigger (liquidity-monitor's, every 10 minutes) takes over when it ends.
    loop = float(os.environ.get("FW_LOOP_MIN") or "0")
    end = time.time() + loop * 60
    while True:
        try:
            prev = json.load(open(STATE))
        except (OSError, ValueError):
            prev = {}
        if loop:
            refresh_checkout()
        t0 = time.time()
        check_once(datetime.now(timezone.utc), prev)
        hc = os.environ.get("HC_WATCH_URL", "").strip()
        if hc:
            subprocess.run(["curl", "-fsS", "-m", "10", "--retry", "2", hc], capture_output=True)
        if not loop or time.time() + 300 > end:
            return 0
        time.sleep(max(30.0, 300 - (time.time() - t0)))

if __name__ == "__main__":
    sys.exit(main())
