#!/usr/bin/env python3
"""LANE WATCH - can each live lane actually EVALUATE its triggers right now? (Peter, Dec 9, 2026:
"The system must distinguish between ZERO QUALIFYING TRIGGERS and UNABLE TO EVALUATE TRIGGERS.")

WHY THIS EXISTS. On Dec 8-9 the BM1 watcher ran "successfully" every minute for ~32 hours while the odds feed returned no
Hard Rock prices under the key it asked for. Every run was green, feed_watch saw nothing wrong (it reads run conclusions
and the alert feed's own fetch), and BM1 reported zero flags - indistinguishable from a quiet board. A lane that cannot
see a required book does not fail; it just never fires. This module checks the DATA each live lane needs, lane by lane,
and says which of three states it is in:

  OK        inputs present and fresh - "0 qualifying" from this lane is a real zero
  UNABLE    a required input is missing or stale - zero from this lane means NOTHING until it clears
  OFF       the lane's switch is off (reported, never alerted)

Checks (all thresholds fixed here, none tuned on outcomes):
  sharp feed  (LANE 1, HR1)   odds_screen.json age; for games starting within SHARP_HORIZON_H whose market at least two
                              books quote, the share each REQUIRED book quotes. Below SHARP_MIN_SHARE on >= SHARP_MIN_GAMES
                              games = that book is missing. Too few games soon = "not judged" (no alert either way).
  liquidity   (BOARD V4, 12K) a required exchange (Kalshi / Novig / ProphetX) absent from depth_by_book on EVERY one of
                              >= LIQ_MIN_ALERTS recent alerts = that book's read is failing. A book missing reads as $0, so
                              12K's three-book condition silently fails and Board V4's second-book check cannot pass.
  BM1 watcher (BM1)           board_move_status.json older than BM1_STALE_MIN; or the last 5-minute window saw
                              >= BM1_MIN_PIN Pinnacle lines and 0 lines Hard Rock also quotes (the Dec 8-9 failure).
  registry    (all live)      an OPEN lane outage (end missing) or a guard_block in the private registry.
  executor    (all live)      a notification that FAILED / HTTP not ok / NOT CONFIGURED in recent executor runs, or a
                              trigger-evaluation error ("unreadable", Traceback) in the latest runs.
Alerting is feed_watch's: once when a condition starts, RECOVERED when it clears. A lane condition must be seen on TWO
consecutive checks before it alerts (one 5-minute blip is not an outage). Pure functions below; I/O only in collect().
Units and counts only - no stakes, balances or bets.
"""
import json
from collections import Counter
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

SHARP_HORIZON_H = 6
SHARP_MIN_GAMES = 2
SHARP_MIN_SHARE = 0.5
SHARP_STALE_MIN = 20
LIQ_HOURS = 6
LIQ_MIN_ALERTS = 6
LIQ_BOOKS = ("kalshi", "novig", "prophetx")
K12_HOURS = 72
K12_MIN_ALERTS = 3
BM1_STALE_MIN = 50
BM1_MIN_PIN = 10

# What each live lane needs. Lane 1: ProphetX-priced totals in NBA / NFL / NCAAF, judged against Pinnacle (agree_rules
# PHASE1). HR1: Hard Rock-priced NCAAB totals (unders only since Dec 7), judged against Pinnacle. The two liquidity lanes
# read the exchange order books. BM1 has its own watcher.
LANES = {
    "LANE 1": {"switch": "EXEC_LIVE", "sharp": [(lg, "t", ("pinnacle", "prophetx")) for lg in ("NBA", "NFL", "NCAAF")]},
    "HR1": {"switch": None, "sharp": [("NCAAB", "t", ("pinnacle", "hardrockbet"))]},
    "BOARD V4": {"switch": "EXEC_BOARD_LIVE", "liq": {"leagues": None, "market": None}},
    "12K": {"switch": "EXEC_12K_LIVE", "liq": {"leagues": ("NFL",), "market": "moneyline"}},
    "BM1": {"switch": "EXEC_BM1_LIVE", "bm1": True},
}
LANE_KEY = {"LANE 1": ("rules",), "BOARD V4": ("board",), "12K": ("12k",), "BM1": ("bm1",), "HR1": ()}


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def _mins(now, t):
    return round((now - t).total_seconds() / 60)


# ----------------------------------------------------------------------------------------------- pure checks
def sharp_reasons(odds, now, need, horizon_h=SHARP_HORIZON_H, min_games=SHARP_MIN_GAMES, min_share=SHARP_MIN_SHARE):
    """(reasons, judged) for a sharp-feed lane. reasons: why it cannot evaluate; judged: what was checked, for the log."""
    import paid_data
    if paid_data.paid_off():   # Dec 21 (Peter): paid odds feed off on purpose; these lanes are off with it
        return [], ["paid data off (Peter, Dec 21) - sharp feed intentionally stopped, not judged"]
    if not isinstance(odds, dict):
        return ["odds snapshot unreadable"], []
    up = tp(odds.get("updated_utc"))
    if up is None:
        return ["odds snapshot has no update time"], []
    if now - up > timedelta(minutes=SHARP_STALE_MIN):
        return [f"odds snapshot is {_mins(now, up)} min old"], []
    out, judged = [], []
    games = odds.get("games") or []
    for lg, mk, books in need:
        soon = []
        for g in games:
            st = tp(g.get("start"))
            if g.get("lg") != lg or not st or not (now < st <= now + timedelta(hours=horizon_h)):
                continue
            quoting = {b for b, q in (g.get("books") or {}).items() if isinstance(q, dict) and q.get(mk)}
            if len(quoting) >= 2:           # the market exists: at least two books hang it
                soon.append(quoting)
        if len(soon) < min_games:
            judged.append(f"{lg} not judged ({len(soon)} game(s) within {horizon_h}h)")
            continue
        for b in books:
            have = sum(1 for q in soon if b in q)
            judged.append(f"{lg} {b} {have}/{len(soon)}")
            if have < min_share * len(soon):
                # Dec 13 (Peter: "We need to keep working even if no Pinnacle"): Pinnacle simply not posting some games'
                # totals (late tips, small games) is not an outage. It is an outage only when Pinnacle quotes NO total
                # for this league anywhere in the feed - the Dec 8-9 shape.
                if b == "pinnacle" and any(isinstance(g.get("books"), dict) and isinstance(g["books"].get(b), dict)
                                           and g["books"][b].get(mk) for g in games if g.get("lg") == lg):
                    judged.append(f"{lg} {b} partial coverage - not an outage (quotes elsewhere in the feed)")
                    continue
                out.append(f"{b} quotes {have} of {len(soon)} {lg} {'totals' if mk == 't' else mk} starting within "
                           f"{horizon_h}h that other books hang")
    return out, judged


def _lists_game(x, b):
    """Does exchange b list this game at all? The odds service's quotes at alert time (prices_by_book) say which books
    hang it. No quotes stored = unknown, judged as before."""
    pb = (x or {}).get("prices_by_book")
    if not isinstance(pb, dict) or not pb:
        return True
    return any(str(k).strip().lower() == b for k in pb)


def liq_reasons(alerts, now, leagues=None, market=None, hours=LIQ_HOURS, min_alerts=LIQ_MIN_ALERTS, books=LIQ_BOOKS):
    """(reasons, judged) for a liquidity lane: a required exchange absent from depth_by_book on EVERY recent alert
    that exchange could have shown.

    Dec 11 (false FAILED on 12K and DEGRADED on Board V4 from 12:04 PM, while the monitor read ProphetX 11 of 11 games
    every run): the latest six alerts were NHL / NCAAF games and lines ProphetX does not hang - Florida-Detroit and
    Pittsburgh-Tampa Bay are not on ProphetX at all. A book is now judged only on alerts for games it LISTS (the odds
    service's quotes at alert time); the newest min_alerts of those must all lack it. On Dec 11 that read 2 of 6 with
    ProphetX depth - working - instead of 0 of 6. Fewer than min_alerts listed alerts = not judged for that book. A real
    broken read still shows: games the book lists, with no depth from it.""" 
    rec = []
    for x in alerts or []:
        t = tp((x or {}).get("alerted_utc"))
        if not t or now - t > timedelta(hours=hours) or t > now:
            continue
        if leagues and x.get("league") not in leagues:
            continue
        if market and x.get("market") != market:
            continue
        if x.get("book") in ("polymarket", "polymarket.global"):
            continue
        rec.append(x)
    scope = f"{'/'.join(leagues) + ' ' if leagues else ''}{market + ' ' if market else ''}alerts"
    if len(rec) < min_alerts:
        return [], [f"not judged ({len(rec)} {scope} in {hours}h)"]
    rec = sorted(rec, key=lambda x: x["alerted_utc"], reverse=True)
    out, judged = [], []
    for b in books:
        # Judge the MOST RECENT min_alerts reads only: requiring a book to be absent from every alert in a long window
        # would take that whole window to notice a break (72h for 12K). The newest few reads show it within a few alerts.
        mine = [x for x in rec if _lists_game(x, b)][:min_alerts]
        if len(mine) < min_alerts:
            judged.append(f"{b} not judged ({len(mine)} {scope} for games it lists in {hours}h)")
            continue
        have = sum(1 for x in mine if any(str(k).strip().lower() == b for k in (x.get("depth_by_book") or {})))
        judged.append(f"{b} {have}/{len(mine)}")
        if have == 0:
            out.append(f"{b} missing from the order-book read on the latest {len(mine)} {scope} for games it lists")
    return out, judged


def bm1_reasons(status, now, stale_min=BM1_STALE_MIN, min_pin=BM1_MIN_PIN):
    if not isinstance(status, dict):
        return ["BM1 watcher status unreadable"], []
    up = tp(status.get("updated_utc"))
    if up is None or now - up > timedelta(minutes=stale_min):
        return [f"BM1 watcher status {'missing' if up is None else str(_mins(now, up)) + ' min old'}"], []
    lw = status.get("last_5min")
    if not isinstance(lw, dict):
        return [], ["last window not reported yet"]
    pin, both = int(lw.get("pinnacle_lines") or 0), int(lw.get("lines_both_books") or 0)
    if "state" in lw:
        # Dec 10: the watcher now judges every 5-minute window itself and alerts at once (two windows in a row), so
        # its verdict is shown here and NOT alerted a second time (conditions() skips "watcher reported" reasons).
        judged = [f"watcher: {lw.get('state')} - trigger evaluations {lw.get('evaluations')}, Pinnacle lines {pin}, "
                  f"both books {both}, games watched {lw.get('watched')}"]
        if lw.get("state") == "UNABLE TO EVALUATE":
            return ["watcher reported: " + "; ".join(lw.get("problems") or ["unable to evaluate"])], judged
        return [], judged
    judged = [f"Pinnacle lines {pin}, both books {both}"]
    if pin >= min_pin and both == 0:
        return [f"Hard Rock missing: 0 of {pin} Pinnacle lines have a Hard Rock price"], judged
    return [], judged


def registry_reasons(reg, lane_keys):
    """Open outages and guard blocks from the private registry that stop this lane."""
    if not isinstance(reg, dict):
        return ["order registry unreadable"]
    out = []
    gb = reg.get("guard_block") or {}
    if gb:
        out.append(f"guard block {next(iter(gb))[:40]}")
    for o in reg.get("lane_outages") or []:
        if isinstance(o, dict) and not o.get("end"):
            ln = str(o.get("lane") or "")
            if ln == "all" or ln in lane_keys:
                out.append(f"lane outage open since {o.get('start')} ({str(o.get('why') or '')[:60]})")
    return out


NOTE = re.compile(r"notifications \(counts only\): (.*)")


def notify_problems(log_text):
    """Channel/state pairs that did not deliver, from the executor's 'notifications (counts only)' lines."""
    bad = {}
    for m in NOTE.finditer(log_text or ""):
        for part in m.group(1).split(";"):
            p = part.strip()
            for st in ("FAILED", "HTTP not ok", "NOT CONFIGURED"):
                if st in p:
                    ch = p.split(" ", 1)[0]
                    bad[f"{ch} {st}"] = bad.get(f"{ch} {st}", 0) + 1
    return bad


EVAL_ERR = ("Traceback (most recent call last)", "feed unreadable", "unreadable (12k)", "liquidity feed unreadable",
            # Dec 10 (Peter, item 6 - execution failures): a fresh BM1 flag the executor could not price, or the BM1
            # path itself failing, in BOTH of the two newest runs. Each was a LOG line nobody was told about.
            "FRESH flag(s) not priced", "bm1 unavailable", "bm1 re-posts unavailable")


def eval_errors(log_text):
    return sorted({n for n in EVAL_ERR if n in (log_text or "")})


def switches(log_text):
    """{EXEC_X: 'on'|'off'} from the executor's printed env (the first value seen wins)."""
    out = {}
    # Raw Actions logs prefix every line with job, step and a timestamp, so the match is not anchored to the line start;
    # only on/off values count (the workflow also echoes masked values like "EXEC_UNIT: ***").
    for m in re.finditer(r"\s(EXEC_[A-Z0-9_]+):\s+(on|off|ON|OFF)\s*$", log_text or "", re.M):
        out.setdefault(m.group(1), m.group(2).strip().lower())
    return out


def lane_status(now, odds, liq, bm1, reg, sw, qualifying=None):
    """{lane: {state, reasons, judged, qualifying}}. Pure."""
    res = {}
    for lane, req in LANES.items():
        s = req.get("switch")
        if s and sw.get(s) not in (None, "on"):
            res[lane] = {"state": "OFF", "reasons": [], "judged": [f"{s} {sw.get(s)}"],
                         "qualifying": (qualifying or {}).get(lane)}
            continue
        reasons, judged = [], []
        if req.get("sharp"):
            r, j = sharp_reasons(odds, now, req["sharp"])
            reasons += r
            judged += j
        if req.get("liq"):
            r, j = liq_reasons(liq, now)          # a broken book read shows first across every league
            if lane == "12K":                      # ... and 12K also needs all three on its own NFL moneyline prints
                r2, j2 = liq_reasons(liq, now, req["liq"]["leagues"], req["liq"]["market"], K12_HOURS, K12_MIN_ALERTS)
                r, j = r + [x for x in r2 if x not in r], j + j2
            reasons += r
            judged += j
        if req.get("bm1"):
            r, j = bm1_reasons(bm1, now)
            reasons += r
            judged += j
        if lane != "HR1":   # HR1 is placed by hand; the bot's registry does not gate it
            reasons += registry_reasons(reg, LANE_KEY.get(lane, ()))
        res[lane] = {"state": "UNABLE" if reasons else "OK", "reasons": reasons, "judged": judged,
                     "qualifying": (qualifying or {}).get(lane)}
    return res


def conditions(status, notify_bad=None, eval_bad=None, reg=None):
    """feed_watch-style {condition: detail} for everything that should alert."""
    out = {}
    for lane, st in status.items():
        if st["state"] != "UNABLE":
            continue
        rs = st["reasons"]
        # An outage the executor already announced (LANE BLOCKED, alerted=True) is not announced twice.
        if rs and all(r.startswith("lane outage open") for r in rs) and _outages_alerted(reg):
            continue
        if rs and all(r.startswith("watcher reported") for r in rs):
            continue          # Dec 10: the BM1 watcher already alerted this itself, minutes earlier
        out[f"LANE_UNABLE:{lane}"] = "; ".join(rs)
    if notify_bad:
        out["NOTIFY_FAIL"] = ", ".join(f"{k} x{v}" for k, v in sorted(notify_bad.items()))
    if eval_bad:
        out["TRIGGER_EVAL_ERROR"] = ", ".join(eval_bad)
    return out


def _outages_alerted(reg):
    opens = [o for o in ((reg or {}).get("lane_outages") or []) if isinstance(o, dict) and not o.get("end")]
    return bool(opens) and all(o.get("alerted") for o in opens)


def confirm(prev_seen, now_conds):
    """Two-in-a-row debounce: only conditions also present on the previous check may alert. Returns (alertable, seen)."""
    seen = sorted(now_conds)
    return {k: v for k, v in now_conds.items() if k in set(prev_seen or [])}, seen


def summary(status):
    """One line per lane for the log and the status file. Counts only."""
    out = []
    for lane, st in status.items():
        q = st.get("qualifying")
        qs = "" if q is None else f" | qualifying today {q}"
        if st["state"] == "OK":
            out.append(f"{lane}: OK - evaluating{qs}" + (" (0 = a real zero)" if q == 0 else ""))
        elif st["state"] == "OFF":
            out.append(f"{lane}: OFF")
        else:
            out.append(f"{lane}: UNABLE TO EVALUATE - " + "; ".join(st["reasons"]) + qs)
    return out


def warning_text(cond, detail, now_et):
    lane = cond.split(":", 1)[1] if ":" in cond else cond
    if cond.startswith("LANE_UNABLE:"):
        return (f"LANE CAN'T EVALUATE: {lane}", f"{lane} CANNOT EVALUATE its triggers: {detail}.\nZero plays from {lane} "
                f"mean nothing until this clears. Checked {now_et:%-I:%M %p} ET by the lane watch.")
    if cond == "NOTIFY_FAIL":
        return ("ALERT DELIVERY FAILING", f"Bot notifications did not deliver in recent executor runs: {detail}. "
                f"Live-play messages may be missing. Checked {now_et:%-I:%M %p} ET.")
    return ("TRIGGER EVALUATION ERROR", f"The executor hit an error while evaluating triggers: {detail}. "
            f"Checked {now_et:%-I:%M %p} ET.")


def recovered_text(cond, was, now_et):
    lane = cond.split(":", 1)[1] if ":" in cond else cond
    return (f"LANE RECOVERED: {lane}" if cond.startswith("LANE_UNABLE:") else f"RECOVERED: {cond}",
            f"RECOVERED ({lane}): evaluating again as of {now_et:%-I:%M %p} ET (was: {was}).")


# ----------------------------------------------------------------------------------------------- I/O
def _load(path, key=None):
    try:
        d = json.load(open(path))
    except (OSError, ValueError):
        return None
    if key and isinstance(d, dict):
        return d.get(key)
    return d


def qualifying_triggers(now):
    """{lane: [trigger dict]} - every qualifying trigger per lane since midnight ET, from the same files the lanes read. A
    lane whose inputs cannot be read is ABSENT (unknown), never an empty list. Each trigger: lane key, alert time, game,
    bet, and (BM1) its flag key and status - what qualifying_outcomes() needs to find the trigger's outcome."""
    from zoneinfo import ZoneInfo
    day = now.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    et = lambda s: (tp(s).astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d") if tp(s) else "")
    q = {}
    try:
        import agree_rules as ar
        al = _load("alerts.json", "alerts") or []
        l1 = [{"lane": "rules", "alert_utc": a.get("alert_utc"), "game": a.get("game"), "bet": a.get("bet")}
              for a in al if et(a.get("alert_utc")) == day and a.get("sent_to_phone") and ar.phase1(a, True)[0]]
        hr = [{"lane": "hr1", "alert_utc": a.get("alert_utc"), "game": a.get("game"), "bet": a.get("bet")}
              for a in al if et(a.get("alert_utc")) == day and ar.hr1(a)[0]]
        q["LANE 1"], q["HR1"] = l1, hr
    except Exception:
        pass
    try:
        import executor as ex
        import board_build as bb
        feed = {f"{a.get('key')}|{a.get('alerted_utc')}": a for a in bb.load()}
        calls = (_load("board/calls.json") or {}).get("calls") or {}
        q["BOARD V4"] = [{"lane": "board", "alert_utc": feed[k].get("alerted_utc"), "game": feed[k].get("game"), "bet": None}
                         for k, e in calls.items() if e.get("call") == "PLAY" and et(e.get("at")) == day
                         and feed.get(k) and ex.board_v4(feed[k])[0]]
        rows = _load(ex.DOGS_FEED, "alerts") or []
        sel, _ = ex.k12_select(rows, now, ex.k12_load_odds())
        q["12K"] = [{"lane": "12k", "alert_utc": p.get("k12_trigger_utc"), "game": p.get("game"), "bet": p.get("bet")}
                    for p in sel if et(p.get("k12_trigger_utc")) == day]
    except Exception:
        pass
    try:
        out = []
        for line in open("board_move_plays.jsonl"):
            r = json.loads(line)
            # Dec 10: by the FLAG's own time ("utc") - board_utc is when the Board money came, often the day before - and
            # only live-eligible flags: a paused market's flag (Peter, Dec 10: NHL totals) is paper, not a live trigger
            if r.get("status") != "paused_paper" and et(r.get("utc") or r.get("board_utc")) == day:
                side = r.get("side") if r.get("market") == "total" else str(r.get("bet") or "").split(" ML")[0]
                out.append({"lane": "bm1", "alert_utc": r.get("utc"), "game": r.get("game"), "bet": r.get("bet"),
                            "status": r.get("status"),
                            "flag_key": f"{r.get('league')}|{r.get('game')}|{'total' if r.get('market') == 'total' else 'side'}|{side}"})
        q["BM1"] = out
    except (OSError, ValueError):
        pass
    return q


def qualifying_today(now):
    """Qualifying triggers per lane since midnight ET, from the same files the lanes read. Best effort: None = unknown."""
    return {lane: len(v) for lane, v in qualifying_triggers(now).items()}


PLACED_KINDS = ("placed", "rested")


def qualifying_outcomes(trigs, decisions, bm1_items, orders):
    """Dec 18 (Peter: "Correct lane_health so qualified-but-skipped triggers are distinguished from zero qualifying
    triggers"). REPORTING ONLY. {lane: {"placed": P, "not_placed": S, "no_outcome": U, "top_reason": str|None}}, or
    {lane: None} where the outcome store that lane needs is unreadable - placed/skipped UNKNOWN, never a zero.

    Same evidence rules as lane_decision_check: the executor's decision line for the trigger (health/lane_decisions.json:
    placed / rested = placed, anything else = qualified but not placed, with its reason), else an order in the private
    registry naming the game (placed). BM1: a flag never handed to the bot is not placed (its status is the reason); a
    to_bot flag is placed when an order carries its flag key, not placed when health/bm1_decisions.json has its line.
    HR1 is a manual lane with no bot outcome - always unknown. decisions / bm1_items / orders: None = unreadable."""
    okeys = None if orders is None else [json.dumps(o).lower() for o in orders]
    by = {}
    for d in (decisions or {}).values():
        if isinstance(d, dict):
            by.setdefault((d.get("lane"), d.get("game")), []).append(d)
    res = {}
    for lane, ts in (trigs or {}).items():
        if ts is None or lane == "HR1":
            res[lane] = None
            continue
        need_dec = lane != "BM1"
        if okeys is None or (need_dec and decisions is None) or (lane == "BM1" and bm1_items is None):
            res[lane] = None
            continue
        P = S = U = 0
        why = Counter()
        for t in ts:
            g = str(t.get("game") or "").lower()
            if lane == "BM1":
                k = str(t.get("flag_key") or "")
                if t.get("status") != "to_bot":
                    S += 1
                    why[f"not handed to the bot: {str(t.get('status') or '?').replace('_', ' ')}"] += 1
                elif k and any(k.lower() in o for o in okeys):
                    P += 1
                elif k in (bm1_items or {}):
                    S += 1
                    it = bm1_items[k] or {}
                    why[f"{it.get('kind')}: {str(it.get('why') or '')[:60]}".rstrip(": ")] += 1
                else:
                    U += 1
                continue
            ds = by.get((t.get("lane"), t.get("game"))) or []
            if t.get("lane") != "12k":   # 12K's decision is keyed by the play, not the trigger time - matched on the game
                ds = [d for d in ds if d.get("alert_utc") == t.get("alert_utc")]
            if any(d.get("kind") in PLACED_KINDS for d in ds):
                P += 1
            elif g and any(g in o for o in okeys):
                P += 1
            elif ds:
                S += 1
                d = max(ds, key=lambda d: str(d.get("utc") or ""))
                why[f"{d.get('kind')}: {str(d.get('why') or '')[:60]}".rstrip(": ")] += 1
            else:
                U += 1
        top = why.most_common(1)[0][0] if why else None
        # public Actions log: counts only - any dollar figure in a stored reason is masked
        res[lane] = {"placed": P, "not_placed": S, "no_outcome": U,
                     "top_reason": re.sub(r"\$\s?[\d,]+(?:\.\d+)?", "$-", top) if top else None}
    return res


def qualifying_text(q, oc):
    """The lane's qualifying phrase. ZERO QUALIFYING TRIGGERS only for a true 0; placed/skipped printed only when known."""
    if q is None:
        return "qualifying count unknown"
    if q == 0:
        return "ZERO QUALIFYING TRIGGERS today (a real zero)"
    if not oc:
        return f"{q} qualifying today: placed/skipped unknown"
    t = f"{q} qualifying today: {oc['placed']} placed, {oc['not_placed']} qualified but not placed"
    if oc.get("top_reason"):
        t += f" (top reason: {oc['top_reason']})"
    if oc.get("no_outcome"):
        t += f", {oc['no_outcome']} with no recorded outcome yet"
    return t


BM1_ACT_MIN = 8          # a to_bot flag this old with no executor run completed since it = not acted on
BM1_ACT_WINDOW_MIN = 60  # flags older than this are past their 15-minute pricing window; not re-alerted


def bm1_exec_check(now, rows, exe):
    """Dec 10 (Peter, item 6): {condition: detail} for BM1 execution failures the executor itself cannot report.
    BM1_NOT_ACTED: a flag handed to the bot BM1_ACT_MIN+ minutes ago, game not started, and no executor run created at
    or after the flag has completed (the executor's own refusals and errors already reach the phone; this is the
    case where it never ran). BM1_NOTICE_FAIL: a flag whose phone notice failed in the last 6 hours. Pure."""
    out, late, fails = {}, [], 0
    done = [tp(r.get("createdAt")) for r in (exe or []) if r.get("status") == "completed" and tp(r.get("createdAt"))
            and r.get("conclusion") not in ("cancelled", "skipped")]   # a run dropped from the queue never ran
    for r in rows or []:
        t, st = tp(r.get("utc")), tp(r.get("start_utc"))
        if not t:
            continue
        if str(r.get("noted") or "").startswith("failed") and now - t <= timedelta(hours=6):
            fails += 1
        if r.get("status") != "to_bot" or not st or st <= now:
            continue
        age = (now - t).total_seconds() / 60
        if BM1_ACT_MIN <= age <= BM1_ACT_WINDOW_MIN and not any(c >= t - timedelta(seconds=30) for c in done):
            late.append(round(age))
    if late:
        out["BM1_NOT_ACTED"] = (f"{len(late)} BM1 flag(s) handed to the bot {max(late)} min ago and no executor run has "
                                f"completed since - the play may be missed")
    if fails:
        out["BM1_NOTICE_FAIL"] = f"{fails} BM1 flag notice(s) failed to reach the phone in the last 6 hours"
    return out


# ----------------------------------------------------------------------------------------------- 12K manual plays
# Peter, Dec 9 ("do what is smart"): a 12K trigger that fires inside its band but has no spread print to price from is
# not bet by the bot (pricing it another way would be a strategy change, frozen that morning). Instead Peter gets ONE
# "12K MANUAL PLAY" message per trigger with every book's current spread for that team and Pinnacle's fair, so no
# qualifying 12K trigger goes unseen. Skipped when he already holds the OTHER side (the bot would skip it too).
def _toks(s):
    import liquidity_monitor as lm
    return lm.toks(str(s or ""), "NFL")


def _same(a_teams, b_teams):
    return all(any(_toks(t) & _toks(u) for u in b_teams) for t in a_teams)


def k12_manual(now, odds, rows, holds, sent, k12_select=None):
    """([(title, body)], sent keys to store). Pure given k12_select (the executor's, injected in tests)."""
    if k12_select is None:
        import executor as ex
        ex.k12_select(rows, now, odds)   # Dec 9: with the odds screen, so a trigger the bot prices at fair is NOT a miss
        misses = list(ex.K12_MISSES)
    else:
        misses = k12_select(rows, now)
    keys, msgs = list(sent or []), []
    for x in misses:
        k = f"{x.get('alerted_utc')}|{x.get('game')}"
        if k in keys or x.get("k12_fair_why") == "below tier 1":   # Dec 12: below the v2 bar is not a play at all
            continue
        teams = [t for t in (x.get("teams") or []) if t] or [x.get("side")]
        side = x.get("side") or ""
        st = tp(x.get("start_utc"))
        g = next((g for g in ((odds or {}).get("games") or []) if g.get("lg") == (x.get("league") or "NFL")
                  and _same(teams, [g.get("away"), g.get("home")])
                  and st and tp(g.get("start")) and abs((tp(g["start"]) - st).total_seconds()) < 6 * 3600), None)
        held, opposite = [], False
        for h in holds or []:
            hg = [p.strip() for p in re.split(r"\s+(?:@|at|vs\.?|v)\s+", str(h.get("game") or ""), flags=re.I) if p.strip()]
            if len(hg) == 2 and _same(teams, hg):
                if _toks(side) & _toks(h.get("bet")):
                    held.append(f"{h.get('bet')} ({h.get('book')})")
                else:
                    opposite = True
        keys.append(k)
        if opposite:
            continue
        name = side
        quotes = []
        if g:
            name = next((t for t in (g.get("away"), g.get("home")) if _toks(t) & _toks(side)), side)
            for b, lab in (("prophetx", "ProphetX"), ("novig", "Novig"), ("kalshi", "Kalshi"),
                           ("polymarket_us", "Polymarket US"), ("hardrockbet", "Hard Rock")):
                q = (((g.get("books") or {}).get(b) or {}).get("s") or {}).get(name)
                if q:
                    quotes.append(f"{lab} {q[0]:+g} {int(q[1]):+d}")
            fair = (((g.get("fair") or {}).get("s") or {}).get(name))
        else:
            fair = None
        when = st.astimezone(ET).strftime("%a %-I:%M %p ET") if st else "start unknown"
        # Dec 12 (Peter, 3:35 PM: "Why didn't it bid", on an NHL game this said was "NFL", "$12k+" and "$200"). The v2
        # wording: the league is the row's own, the trigger and $100 unit are v2's, and a missing Pinnacle quote is a
        # WAIT, not a manual play - k12_select re-reads every run and the bot bids at fair once Pinnacle posts.
        lg = str(x.get("league") or "NFL").upper()
        # Dec 18 (Peter: no notifications for paused or paper-only strategies; "11k nhl is off no more telegram"):
        # 12K v2 NHL is paper only while EXEC_12K_NHL_PAPER is on (the executor's own switch, default on), so its
        # "waiting for Pinnacle" note is not sent. The executor still records the paper bid; the key above is kept so
        # nothing is re-sent if NHL is re-armed.
        if lg == "NHL" and (os.environ.get("EXEC_12K_NHL_PAPER") or "on").strip().lower() != "off":
            continue
        # Dec 12 (Peter, 5:11 PM: "You need to say t1-2-3"): the NFL tier on every 12K message, as the bot's own tags do
        tier = None
        if lg == "NFL":
            try:
                import executor as _ex
                tier = _ex.k12_tier(x)[0]
            except Exception:
                tier = None
        lgt = f"{lg} T{tier}" if tier else lg
        trig = ("an NHL moneyline money alert" if lg == "NHL"
                else "$25k+ of moneyline money on each of Kalshi, Novig and ProphetX"
                + (f" (tier T{tier})" if tier else ""))
        mkt = "puck line" if lg == "NHL" else "spread"
        ver = "v3" if x.get("k12_v3") else "v2"   # Dec 14: v3 is live for NFL
        if x.get("k12_v3"):
            try:
                import executor as _ex3
                trig += f"; v3 top-third money: {_ex3.k12_v3_label(x.get('k12_v3_ranks'))}"
            except Exception:
                pass
        body = (f"12K {ver} {lgt}: {name} ({x.get('game')}, {when}) - {trig}. NO BID YET: "
                f"{x.get('k12_fair_why') or 'no Pinnacle fair'}. The bot keeps checking and bids at Pinnacle fair on its own "
                f"once Pinnacle posts the {mkt} (until 30 min before start) - nothing to do.\n{mkt.capitalize()} now: "
                + (" | ".join(quotes) if quotes else "not on the odds screen yet")
                + (f"\nPinnacle fair: {fair[0]:+g} {int(fair[1]):+d}" if fair else "")
                + f"\n12K {ver} unit: $100 (risk $100 at plus money, to win $100 at minus money)."
                + (f"\nYou already hold: {'; '.join(held)}." if held else ""))
        msgs.append((f"12K {ver} {lgt} - WAITING FOR PINNACLE", body))
    return msgs, keys[-60:]


K12_PNL_STALE_H = 2.0   # the executor refuses at 3h; warn an hour before (two-in-a-row debounce adds one check)


def _read_k12pnl():
    """health/k12v2_pnl.json from the private registry, or "unreadable". None without a registry token (tests, local
    runs): no check rather than a false alarm."""
    if not (os.environ.get("REGISTRY_TOKEN") or "").strip():
        return None
    try:
        import registry as rg
        d, _why = rg.read_json("health/k12v2_pnl.json")
        return d if isinstance(d, dict) else "unreadable"
    except Exception:
        return "unreadable"


def k12_pnl_reasons(now, doc):
    """Reasons the 12K v2 loss tracker would make the executor refuse every 12K order. Pure."""
    if doc is None:
        return []
    t = tp(doc.get("updated_utc")) if isinstance(doc, dict) else None
    if t is None:
        return ["12K v2 loss tracker unreadable - the bot refuses every 12K order until it is read"]
    age = (now - t).total_seconds() / 3600
    if age > K12_PNL_STALE_H:
        return [f"12K v2 loss tracker {age:.1f}h old - the bot refuses every 12K order at 3h until it refreshes"]
    return []


def collect(now, exec_logs=(), reg=None, files=None):
    """Read every input and return (status, conditions). exec_logs: the latest COMPLETED executor run logs, newest
    first. files: optional {name: parsed object} overrides, used by the simulations and tests."""
    f = files or {}
    get = lambda name, key=None: f[name] if name in f else _load(name, key)
    liq = (get("liquidity/alerts.json", "alerts") or []) + (get("liquidity-extra/alerts.json", "alerts") or [])
    logs = list(exec_logs or [])
    status = lane_status(now, get("odds_screen.json"), liq, get("board_move_status.json"), reg,
                         switches(logs[0] if logs else ""), f.get("_qualifying") if "_qualifying" in f else qualifying_today(now))
    # Dec 12 (Peter, 4:04 PM "Fix everything"): the 12K v2 loss tracker went 5 hours stale (GitHub skipped its hourly
    # job), the executor correctly refused every 12K order (Denver -2.5), and NOTHING alerted - the lane looked OK here.
    # The lane is now UNABLE when the tracker the executor gates on is unreadable or past K12_PNL_STALE_H.
    if "12K" in status and status["12K"]["state"] != "OFF":
        r_ = k12_pnl_reasons(now, f["_k12pnl"] if "_k12pnl" in f else _read_k12pnl())
        if r_:
            status["12K"]["reasons"] += r_
            status["12K"]["state"] = "UNABLE"
    lat = [int(x) for x in re.findall(r"BM1 flag-to-order: (-?\d+)s", "\n".join(logs[:2]))]
    if lat and "BM1" in status:   # Dec 10 (Peter, item 6): shown with the lane, measurement only
        status["BM1"]["judged"].append(f"flag-to-order {', '.join(f'{x}s' for x in lat)} (last two executor runs)")
    # Delivery: any failure in the newest run. Evaluation errors: only when BOTH of the two newest runs show one
    # (a single handled IMAP traceback is a known one-off; two in a row is not).
    nb = notify_problems(logs[0]) if logs else {}
    ev = sorted(set(eval_errors(logs[0])) & set(eval_errors(logs[1]))) if len(logs) >= 2 else []
    return status, conditions(status, nb, ev, reg)


def step(now, prev_seen, exec_logs=(), reg=None, files=None):
    """One check: (alertable conditions after the two-in-a-row debounce, seen list to store, status)."""
    status, conds = collect(now, exec_logs, reg, files)
    alertable, seen = confirm(prev_seen, conds)
    return alertable, seen, status
