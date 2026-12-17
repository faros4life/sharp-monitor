"""Dec 16 (Peter: "We need every qualifying trigger accounted for"; open since Dec 14). The BM1 no-silent-no-plays check,
extended to Lane 1, Board V4, 12K and HR1. Daily: every qualifying trigger whose game started 30+ minutes ago (within 72h,
and after decision logging began) must carry an outcome:

  Lane 1 / Board V4 / 12K  a decision line the executor wrote at decision time (health/lane_decisions.json: placed,
                           rested, refused, skip, held, not_live, would_place), or an order in the private registry
  HR1 (manual only)        the alert's own record of what happened to it: pushed to Peter, or a verify status / reason

A trigger with neither is UNEXPLAINED - a defect until explained - and goes to Telegram. Qualifying = the same rules the
lane-health counts use (lane_watch.qualifying_today). Game, bet and outcome only; no money."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

OUT = "health/lane_unexplained.json"
DECISIONS = "health/lane_decisions.json"
GRACE_MIN = 30
LOOKBACK_H = 72


def iso(x):
    try:
        d = datetime.fromisoformat(str(x or "").replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _load(path, key=None):
    try:
        d = json.load(open(path))
    except (OSError, ValueError):
        return None
    return d.get(key) if (key and isinstance(d, dict)) else d


def triggers():
    """[(lane, alert_utc, game, bet, start_utc)] - every qualifying trigger the lanes saw, by the lane-health rules."""
    import agree_rules as ar
    out = []
    al = _load("alerts.json", "alerts") or []
    for a in al:
        if a.get("sent_to_phone") and ar.phase1(a, True)[0]:
            out.append(("rules", a.get("alert_utc"), a.get("game"), a.get("bet"), a.get("start_utc")))
        if ar.hr1(a)[0]:
            out.append(("hr1", a.get("alert_utc"), a.get("game"), a.get("bet"), a.get("start_utc"), a))
    try:
        import executor as ex
        import board_build as bb
        feed = {f"{a.get('key')}|{a.get('alerted_utc')}": a for a in bb.load()}
        calls = (_load("board/calls.json") or {}).get("calls") or {}
        for k, e in calls.items():
            x = feed.get(k)
            if e.get("call") == "PLAY" and x and ex.board_v4(x)[0]:
                out.append(("board", x.get("alerted_utc"), x.get("game"), None, x.get("start_utc")))
        import k12_signal as K
        for t in K.triggers():
            x = t["x"]
            out.append(("12k", x.get("alerted_utc"), x.get("game"), None, x.get("start_utc")))
    except Exception as e:
        print(f"lane decision check: Board/12K triggers unreadable ({type(e).__name__}) - those lanes NOT judged")
    try:   # Dec 16: BM1 flags handed to the bot (its own decision file, keyed like bm1_decision_check)
        import bm1_decision_check as bdc
        for line in open("board_move_plays.jsonl"):
            r = json.loads(line) if line.strip() else {}
            if r.get("status") == "to_bot":
                out.append(("bm1", r.get("utc"), r.get("game"), r.get("bet"), r.get("start_utc"), bdc.flag_key(r)))
    except (OSError, ValueError) as e:
        print(f"lane decision check: BM1 flags unreadable ({type(e).__name__}) - BM1 NOT judged")
    return out


def unexplained(trigs, decisions, order_keys, now, since):
    """Triggers judged (started GRACE_MIN+ ago, within LOOKBACK_H, at/after `since`) with no outcome on record."""
    by = {}
    for d in decisions.values():
        by.setdefault((d.get("lane"), d.get("game")), []).append(d)
    okeys = [str(k).lower() for k in order_keys]
    bad, seen, judged = [], set(), 0
    for t in trigs:
        lane, at, game, bet, start = t[:5]
        st, a_t = iso(start), iso(at)
        if not st or not a_t or st > now - timedelta(minutes=GRACE_MIN) or st < now - timedelta(hours=LOOKBACK_H):
            continue
        if a_t < since:
            continue
        key = (lane, at, game)
        if key in seen:
            continue
        seen.add(key)
        judged += 1
        if lane == "bm1":
            k = t[5]
            if k in (BM1_ITEMS or {}) or any(str(k).lower() in o for o in okeys):
                continue
        elif lane == "hr1":
            a = t[5]
            if a.get("hr1_pushed") or a.get("hr1_verify_status") or a.get("hr1_verify_why") or a.get("hr1_would_flag"):
                continue
            # Dec 17: HR1 has been paused since Dec 15 (Peter) - its triggers are explained by the pause, not missed
            if (os.environ.get("HR1_PAUSED") or "1") != "0":
                continue
        else:
            ds = by.get((lane, game)) or []
            # 12K's play alert time is its trigger time (k12_trigger_utc) - matched on the game for 12K, exact time else
            if any(d.get("alert_utc") == at for d in ds) or (lane == "12k" and ds):
                continue
            g = str(game or "").lower()
            if g and any(g in o for o in okeys):
                continue
        bad.append({"lane": lane, "alert_utc": at, "game": game, "bet": bet, "start_utc": start})
    return bad, judged


BM1_ITEMS = {}    # health/bm1_decisions.json items, loaded by snapshot()
WINDOW_MIN = 15   # an executor run every ~5 min: a qualifying trigger with no outcome 15 min after its alert is missed


CYCLE_LAG_S = 180   # the alert must be committed before a run can see it: a run counts only if it STARTED 3+ min after it


def due(a_t, now, runs, window_min=WINDOW_MIN):
    """A trigger is due once ONE executor run that started CYCLE_LAG_S+ after it has COMPLETED (it had its chance and left
    no outcome) - or window_min after the alert if no such run is known. Dropped/cancelled runs never count."""
    if a_t <= now - timedelta(minutes=window_min):
        return True
    for r in runs or []:
        c = iso(r.get("createdAt") or r.get("created_at"))
        if (r.get("status") == "completed" and r.get("conclusion") == "success" and c
                and c >= a_t + timedelta(seconds=CYCLE_LAG_S)):
            return True
    return False


def pregame_missed(trigs, decisions, order_keys, now, since, window_min=WINDOW_MIN, runs=None):
    """Dec 16 (Peter: alert immediately, before the game): qualifying triggers whose game has NOT started, due (see due()),
    with no order and no recorded outcome. Same evidence rules as the 2-hourly audit (unexplained)."""
    pre = []
    for t in trigs:
        st, a_t = iso(t[4]), iso(t[1])
        if st and a_t and st > now and due(a_t, now, runs, window_min):
            # unexplained() judges started games only - present this one as if it had started, keeping its key
            pre.append(t[:4] + (iso_str(now - timedelta(minutes=GRACE_MIN + 1)),) + t[5:])
    bad, _ = unexplained(pre, decisions, order_keys, now, since)
    starts = {(t[0], t[1], t[2]): t[4] for t in trigs}
    return [dict(b, start_utc=starts.get((b["lane"], b["alert_utc"], b["game"]))) for b in bad]


def iso_str(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def snapshot(now):
    """(triggers, decisions, order keys, since) from the live records, or None when any store is unreadable."""
    import registry
    dec, why = registry.read_json(DECISIONS)
    rows = registry.rows()
    if rows is None or (dec is None and why != "http 404"):
        return None
    items = (dec or {}).get("items") or {}
    bdec, bwhy = registry.read_json("health/bm1_decisions.json")
    if bdec is None and bwhy != "http 404":
        return None
    BM1_ITEMS.clear()
    BM1_ITEMS.update((bdec or {}).get("items") or {})
    first = min((iso(d.get("utc")) for d in items.values() if iso(d.get("utc"))), default=None)
    since = max(first or now, now - timedelta(hours=LOOKBACK_H))
    return triggers(), items, [json.dumps(o).lower() for o in rows], since


def main():
    import registry
    now = datetime.now(timezone.utc)
    if os.environ.get("LDC_TEST") == "1":   # Dec 16: prove the Telegram path end to end, reporting the delivery verdict
        import executor as ex
        t, n = ex.tg_push("TEST - missed-trigger alerts", "TEST: the missed-trigger / no-outcome alert path. No real problem.")
        print(f"lane decision check TEST: Telegram delivered {t}, ntfy delivered {n}")
        return 0 if t else 1
    snap = snapshot(now)
    if snap is None:
        print("lane decision check: store unreadable - nothing judged")
        return 1
    trigs, items, okeys, since = snap
    bad, judged = unexplained(trigs, items, okeys, now, since)
    prev, _w = registry.read_json(OUT)
    told = set((prev or {}).get("told") or [])
    kid = lambda b: f"{b['lane']}|{b['alert_utc']}|{b['game']}"
    new = [b for b in bad if kid(b) not in told]
    print(f"lane decision check: {len(items)} lane + {len(BM1_ITEMS)} BM1 decisions on record (since {since:%Y-%m-%d %H:%M}Z), {judged} triggers judged, "
          f"{len(bad)} unexplained ({len(new)} new)")
    if new:
        try:
            import executor as ex
            nm = {"rules": "LANE 1", "board": "BOARD V4", "12k": "12K", "hr1": "HR1", "bm1": "BM1"}
            _d = ex.tg_push(f"{len(new)} TRIGGER(S) WITH NO RECORDED OUTCOME",
                       f"{len(new)} TRIGGER(S) WITH NO RECORDED OUTCOME - no order and no reason on record:\n"
                       + "\n".join(f"{nm.get(b['lane'], b['lane'])}: {b['game']}" + (f" | {b['bet']}" if b.get('bet') else "")
                                   for b in new[:10]) + "\nA defect until explained.")
            print(f"lane decision check: alert delivered Telegram {_d[0]}, ntfy {_d[1]}")
        except Exception as e:
            print(f"lane decision check: notify failed ({type(e).__name__})")
    registry.put_json(OUT, {"unexplained": bad, "told": sorted(told | {kid(b) for b in bad}),
                            "checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}, "lane unexplained triggers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
