#!/usr/bin/env python3
"""STEAM PAPER LANE (Peter, Dec 17 2026: "Build STEAM as a separate paper-only lane using the existing infrastructure").

PAPER ONLY. Nothing here places, sizes or cancels an order, and nothing reaches a venue. Every live switch defaults OFF.

Rules - exactly the historical reproduction Muse is verifying (steam_reproduction_20261217.csv: 62/53/93/55):
  signal     the existing STEAM (reg 6) sharp alert, unchanged (sharp_monitor.detect -> alerts.json)
  qualifies  pregame (alert before the start), pricing_bettable = true AND executable_book = true
  first      first qualifying signal per game + market, in alert order, ANY venue - later ones (same or opposite side)
             are recorded as "not first" and never counted, so there are no duplicate or opposing positions
  price      the alert's own venue, line and after-fee price; the fee applied ONCE (clv_basis.sharp_entry)
  strategy   HR UNDERS (split at -110 or better / worse), HR OVERS, HR SPREADS, PX SPREADS; any other venue/market
             is recorded as "other" (it still claims the game+market for the first-signal rule)
  rotation   the STEAM parent lane's status in the newest rotation/forward pick on or before the alert
             (hybrid_qualify = selected); every trigger is recorded either way and reported separately
Recorded per trigger: detection time, alert time, start, league, game, bet, venue, line, raw and after-fee price,
the venue's and Pinnacle's quote age, every other venue's price at the alert (exchange alternatives), the rotation
status, and whether another lane's bot order already exists on the game (cross-lane conflict). Venue limits are not
in the feed and are recorded as unknown - never guessed.
Graded from the alert's own settlement (result) and paper/clv_certified.json (certified economic CLV, single fee).
Store: the PRIVATE registry, health/steam_paper.json. Log: counts and units only.

Switches (repo variables, all default OFF): STEAM_HR_UNDERS_LIVE, STEAM_HR_OVERS_LIVE, STEAM_HR_SPREADS_LIVE,
STEAM_PX_SPREADS_LIVE, STEAM_HR_UNDERS_110_LIVE (Dec 18: HR Unders at -110 or better only) - no live order path exists
for any of them. STEAM_HR_NOTIFY (default OFF): when ON, a Hard Rock trigger of a strategy whose switch is ON sends one
manual-play note to the Manual Alerts chat (+ Telegram/ntfy), claimed in the store before sending so it is never sent
twice, with a failure notice if Manual Alerts does not confirm; see send_gate. ProphetX
automated execution is NOT wired: it needs an executor lane and Peter's approval.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

import clv_basis as cb
import clv_ledger as cl

STORE = "health/steam_paper.json"
FORWARD_FROM = os.environ.get("STEAM_FORWARD_FROM") or "2026-12-18T02:00:00Z"
STRATS = ("HR UNDERS", "HR OVERS", "HR SPREADS", "PX SPREADS")
SWITCH = {s: "STEAM_" + s.replace(" ", "_") + "_LIVE" for s in STRATS}
# Dec 18 (Peter: "HR Unders -110 or better has its own enforceable price gate and independent activation switch"):
BAND_SWITCH = "STEAM_HR_UNDERS_110_LIVE"
BAND_FLOOR = -110            # Hard Rock after-fee American price must be -110 or better (Hard Rock has no fee)
MAX_ALERT_AGE_MIN = 30       # a manual note older than this is not sent (the line has likely moved); recorded instead
MIN_TO_START_MIN = 5
EXIT25_PATH = "rotation/exit25.json"   # Dec 18: written daily by rotation_lanes.py (25-game exit state per lane)
EXIT25_MAX_AGE_H = 30                  # older than this -> unknown -> nothing sent (fail closed)
CHECKPOINTS = (10, 25, 50)
# Dec 18, 2:34 PM (Peter): "Build NFL Overs as an independent STEAM strategy immediately, ready for this weekend" - NFL
# pregame totals OVERS, any venue, the same first-signal-per-game+market rule and both pricing flags; executable after-fee
# prices, depth and Pinnacle fair captured; the 4-12 h window tracked apart; real-time notes labelled PAPER ONLY; its own
# live switch, default OFF (no order path exists). Historical record reproduced: 13-5, +35.6% (18 games).
NFL_OVERS = "NFL OVERS"
NFL_OVERS_SWITCH = "STEAM_NFL_OVERS_LIVE"
NFL_OVERS_NOTIFY = "STEAM_NFL_OVERS_NOTIFY"     # default ON (paper notes); "off" silences them
DEPTH_MAX_AGE_MIN = 90             # Dec 18 (Peter): STEAM review checkpoints, settled games per strategy
PARENT = "STEAM (reg 6)"


def on(name):
    return (os.environ.get(name) or "off").strip().lower() == "on"


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def strategy(x):
    bk, kind, bet = x.get("book_key"), x.get("kind"), str(x.get("bet") or "").lower()
    if bk == "hardrockbet" and kind == "tot":
        return "HR UNDERS" if bet.startswith("under") else "HR OVERS"
    if bk == "hardrockbet" and kind == "spr":
        return "HR SPREADS"
    if bk == "prophetx" and kind == "spr":
        return "PX SPREADS"
    return "other"


def sid(x):
    return f"sharp|{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}|{x.get('book_key')}"


def is_nfl_over(x):
    return (str(x.get("sport") or x.get("league") or "").upper() == "NFL" and (x.get("kind") or x.get("market")) == "tot"
            and str(x.get("bet") or "").strip().lower().startswith("over"))


def _toks(s):
    import re as _re
    return {t for t in _re.sub(r"[^a-z0-9 ]", " ", str(s or "").lower()).split() if len(t) > 2}


def screen_capture(rec, screen):
    """Pinnacle no-vig fair and every venue's totals OVER at the moment of recording, from odds_screen.json (refreshed every
    minute), with each venue's AFTER-FEE price. Returns a dict; 'why' says when the game is not on the screen."""
    g = None
    for x in (screen or {}).get("games") or []:
        if str(x.get("lg") or "").upper() == "NFL" and len(_toks(f"{x.get('away')} {x.get('home')}") & _toks(rec.get("game"))) >= 2:
            g = x
            break
    if not g:
        return {"why": "game not on the odds screen"}
    out = {"screen_utc": (screen or {}).get("updated_utc"), "venues": {}}
    fair = ((g.get("fair") or {}).get("t") or {}).get("Over")
    out["pinnacle_fair_over"] = {"line": fair[0], "price": fair[1]} if fair else None
    for b, q in (g.get("books") or {}).items():
        ov = ((q or {}).get("t") or {}).get("Over")
        if not ov:
            continue
        try:
            af = cb.after_fee_from_quote(ov[1], b, cl.am_to_dec, league="NFL")
        except Exception:
            af = None
        out["venues"][b] = {"line": ov[0], "price": ov[1], "after_fee_dec": round(af, 4) if af else None}
    return out


def depth_capture(rec, feed, now_dt):
    """This-side exchange depth from the newest liquidity read of the same NFL game's totals in the last 90 minutes (the
    Bets Board feed, which carries depth_by_book). None when no recent read exists - never assumed."""
    best = None
    for a in feed or []:
        if str(a.get("league") or a.get("sport") or "").upper() != "NFL" or "total" not in str(a.get("game") or "").lower():
            continue
        if len(_toks(a.get("game")) & _toks(rec.get("game"))) < 2:
            continue
        t = T(a.get("alerted_utc") or a.get("first_seen_utc"))
        if not t or (now_dt - t).total_seconds() > DEPTH_MAX_AGE_MIN * 60 or t > now_dt:
            continue
        if best is None or t > best[0]:
            best = (t, a)
    if not best:
        return {"why": f"no exchange depth read for this game's total in the last {DEPTH_MAX_AGE_MIN} min"}
    t, a = best
    al = T(rec.get("alert_utc"))
    age = abs((al - t).total_seconds()) if al else None
    return {"read_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "line": a.get("line"), "age_from_signal_s": age,
            "freshness": depth_bucket(age), "timing": depth_timing(t, al),
            "this_side_usd": {b: (d or {}).get("this_side") for b, d in (a.get("depth_by_book") or {}).items()}}


def depth_timing(read_t, alert_t):
    """Dec 18 (Peter): keep pre-signal and post-signal depth apart. A read at or before the alert is "pre-signal", a later
    read "post-signal"; None when either time is missing - never guessed."""
    if read_t is None or alert_t is None:
        return None
    return "pre-signal" if read_t <= alert_t else "post-signal"


def depth_bucket(age_s):
    """Dec 18 (Peter): depth read within 60 s of the signal / 1-5 min / older than 5 min (indicative only)."""
    if age_s is None:
        return "unknown"
    if age_s <= 60:
        return "within 60s"
    if age_s <= 300:
        return "1-5 min"
    return "older than 5 min (indicative only)"


def notify_nfl_over(rec, ex=None):
    """PAPER ONLY note (Peter asked for real-time notes for this strategy). Telegram + ntfy pair; never the Manual Alerts
    chat (nothing to place). The result is stored on the record; a failure is never silent."""
    sc, dp = rec.get("screen") or {}, rec.get("depth") or {}
    fair = sc.get("pinnacle_fair_over")
    best = max(((b, v) for b, v in (sc.get("venues") or {}).items() if v.get("after_fee_dec") and b != "pinnacle"),
               key=lambda bv: (-(bv[1].get("line") or 0), bv[1]["after_fee_dec"]), default=None)
    text = (f"PAPER ONLY - NO BET - STEAM NFL OVERS\n{rec['game']}\n{rec['bet']} at {rec.get('venue')}"
            f" (after fee {rec.get('price_after_fee')})"
            + (f"\nPinnacle fair: Over {fair['line']:g} {int(fair['price']):+d}" if fair else "\nPinnacle fair: not on screen")
            + (f"\nBest executable: {best[0]} Over {best[1]['line']:g} {int(best[1]['price']):+d}" if best else "")
            + (f"\nDepth (this side, {dp.get('timing') or 'timing unknown'} read, {dp.get('freshness')}): "
               + ", ".join(f"{b} ${v:,.0f}" for b, v in (dp.get('this_side_usd') or {}).items() if v)
               if dp.get("this_side_usd") else "\nDepth: " + (dp.get("why") or "unknown"))
            + f"\nLead {rec.get('lead_h')} h" + (" (4-12 h window)" if rec.get("window_4_12h") else "")
            + (f"\nOther lanes: {rec.get('cross_lane')}" if rec.get("cross_lane") else ""))
    try:
        if ex is None:
            import executor as ex
        t, n = ex.tg_push("STEAM NFL OVERS - PAPER ONLY", text)
        out = {"telegram": bool(t), "ntfy": bool(n)}
        print(f"STEAM NFL OVERS note: telegram {'delivered' if t else 'NOT DELIVERED'}, ntfy {'delivered' if n else 'NOT DELIVERED'}")
        if not (t and n):    # Dec 18 (Peter: confirm it reaches both): a channel that failed is reported on the other
            try:
                ex.tg_push("STEAM NFL OVERS NOTE NOT DELIVERED",
                           f"STEAM NFL OVERS paper note not delivered to {'Telegram' if not t else 'ntfy'}: {rec.get('game')} - {rec.get('bet')}")
            except Exception:
                pass
        return out
    except Exception as e:
        print("STEAM NFL OVERS note NOT DELIVERED")
        return {"error": str(e)[:80]}


def notify_hr(rec, ex=None):
    """Dec 18: a STEAM Hard Rock play is a MANUAL play, so under Peter's Dec 14 rule it goes to the Manual Alerts chat
    (executor.push_manual) as well as the usual Telegram + ntfy pair. Never silent: the delivery result is stored on the
    record and printed (counts only). Returns {"manual": bool, "telegram": bool, "ntfy": bool} or {"error": text}."""
    try:
        if ex is None:
            import executor as ex
        text = (f"MANUAL PLAY - STEAM {rec['strategy']}\n{rec['game']}\n{rec['bet']} at Hard Rock\n"
                f"alert {rec['alert_utc']} (start {rec.get('start_utc') or '?'})")
        m = bool(ex.push_manual("STEAM HR", text))
        t, n = ex.tg_push("STEAM HR", text)
        out = {"manual": m, "telegram": bool(t), "ntfy": bool(n)}
    except Exception as e:
        out = {"error": str(e)[:80]}
    if not out.get("manual"):          # failure notification: Manual Alerts did not confirm delivery
        try:
            if ex is None:
                import executor as ex
            ft, fn = ex.tg_push("STEAM HR NOT DELIVERED",
                                f"STEAM HR ALERT NOT DELIVERED to Manual Alerts ({out.get('error') or 'no confirmation'})"
                                f"\n{rec.get('game')} - {rec.get('bet')} at Hard Rock")
            out["failure_notice"] = bool(ft or fn)
        except Exception as e2:
            out["failure_notice"] = False
            out["failure_notice_error"] = str(e2)[:80]
    print(f"STEAM HR notify: {'delivered' if out.get('manual') or out.get('telegram') else 'NOT DELIVERED'}")
    return out


def exit25_status(at_dt, path=EXIT25_PATH):
    """'ok' / 'exit' / 'unknown' for the STEAM parent lane under the rotation's 25-game daily exit (its last 25 known
    games negative -> skip that day). Unknown when the daily file is missing, unreadable or older than 30 h."""
    try:
        d = json.load(open(path))
        t = T(d.get("saved_utc"))
        if t is None or (at_dt - t).total_seconds() > EXIT25_MAX_AGE_H * 3600:
            return "unknown"
        st = [v for k, v in (d.get("lanes") or {}).items() if str(k).startswith(PARENT)]
        if not st:
            return "unknown"
        return "exit" if st[0].get("exit") else "ok"
    except Exception:
        return "unknown"


def hold_row(rec):
    """The record in board_move's row shape, for its manual-hold and tracker checks (one definition, not a copy)."""
    bet, game = str(rec.get("bet") or ""), str(rec.get("game") or "")
    if " @ " not in game:
        return None
    if bet.lower().startswith(("over", "under")):
        return {"league": rec.get("league"), "game": game, "market": "total",
                "side": "OVER" if bet.lower().startswith("over") else "UNDER", "start_utc": rec.get("start_utc")}
    away, home = game.split(" @ ", 1)
    side = away if bet.startswith(away) else home if bet.startswith(home) else None
    if side is None:
        return None
    return {"league": rec.get("league"), "game": game, "market": "spread", "side": side, "start_utc": rec.get("start_utc")}


def cross_lane(rec):
    """Dec 18 (Peter: "Add cross-lane duplicate and conflicting-position protection"). 'same' / 'other' / None, or
    'unreadable'. Uses the checks BM1's manual pushes use: Peter's manual-bet holds and the open bets of both trackers
    (Muse's export + Claude's tracker, which carries every exchange's open positions incl. bot fills), plus BM1 pushes
    already sent for the game. Anything unreadable -> 'unreadable' (fail closed: nothing sent)."""
    row = hold_row(rec)
    if row is None:
        return "unreadable"
    try:
        import board_move as bm
        import positions
        held = bm.manual_holds()
        trk = positions.tracker_positions()
        if held is None or trk is None:
            return "unreadable"
        hs = bm.hold_status(row, held) or bm.tracker_status(row, trk)
        if hs:
            return hs
        for r in bm.load_rows():
            if r.get("status") == "pushed" and r.get("game") == row["game"] and \
                    ("total" if r.get("market") == "total" else "spread") == row["market"]:
                return "same" if r.get("side") == row["side"] else "other"
        return None
    except Exception:
        return "unreadable"


def send_gate(rec, now_dt, env_on=None, rot_exit=None, xlane=None):
    """Why a Hard Rock trigger is (not) sent as a manual note. Returns (send: bool, reason). Pure. Every gate must pass:
    first signal on the game+market; Hard Rock; STEAM_HR_NOTIFY ON; the strategy's own switch ON - for HR UNDERS either
    STEAM_HR_UNDERS_LIVE (every price) or STEAM_HR_UNDERS_110_LIVE with the after-fee price -110 or better; still fresh
    (alert <= 30 min old, >= 5 min to start)."""
    on_ = env_on or on
    if not rec.get("first"):
        return False, "not first"
    if rec.get("venue") != "hardrockbet":
        return False, "not Hard Rock"
    if not on_("STEAM_HR_NOTIFY"):
        return False, "STEAM_HR_NOTIFY off"
    s = rec.get("strategy")
    if s == "HR UNDERS":
        paf = rec.get("price_after_fee")
        band_ok = paf is not None and float(paf) >= BAND_FLOOR
        if not (on_(SWITCH[s]) or (on_(BAND_SWITCH) and band_ok)):
            return False, ("price worse than -110" if on_(BAND_SWITCH) else "switch off")
    elif s not in SWITCH or not on_(SWITCH[s]):
        return False, "switch off"
    al, st = T(rec.get("alert_utc")), T(rec.get("start_utc"))
    if not al or not st:
        return False, "no time"
    if (now_dt - al).total_seconds() > MAX_ALERT_AGE_MIN * 60:
        return False, "stale (alert older than 30 min)"
    if (st - now_dt).total_seconds() < MIN_TO_START_MIN * 60:
        return False, "too close to start"
    # Dec 18 (Peter: "Enforce rotation qualification and the 25-game exit before any live STEAM notification")
    if rec.get("rotation") != "selected":
        return False, f"rotation: STEAM {rec.get('rotation') or 'unknown'} in the newest pick"
    ex25 = rot_exit(now_dt) if rot_exit else exit25_status(now_dt)
    if ex25 != "ok":
        return False, ("25-game exit: last 25 known games negative" if ex25 == "exit"
                       else "25-game exit state unknown or stale")
    xl = xlane(rec) if xlane else cross_lane(rec)
    if xl == "same":
        return False, "cross-lane duplicate: already held or pushed"
    if xl == "other":
        return False, "cross-lane conflict: opposite side held or pushed"
    if xl == "unreadable":
        return False, "cross-lane holds unreadable"
    return True, "send"


def gm_key(x):
    return f"{x.get('game')}|{str(x.get('start_utc'))[:10]}|{x.get('kind')}"


def rotation_status(at, fdir="rotation/forward"):
    """'selected' / 'excluded' / 'unknown' for the STEAM parent in the newest pick dated on or before `at`."""
    best = None
    try:
        for f in os.listdir(fdir):
            m = re.match(r"(?:picks|partial)_(\d{4}-\d{2}-\d{2})\.json$", f)
            if m and m.group(1) <= str(at)[:10] and (best is None or m.group(1) > best[0]):
                best = (m.group(1), os.path.join(fdir, f))
        if not best:
            return "unknown", None
        d = json.load(open(best[1]))
        sel = any(str(n).startswith(PARENT) for n in d.get("hybrid_qualify") or [])
        return ("selected" if sel else "excluded"), best[0]
    except Exception:
        return "unknown", None


def bot_games(reg):
    out = set()
    for r in (reg or {}).get("orders") or []:
        p = [x for x in str(r.get("key") or "").split("|") if x]
        if len(p) >= 3:
            out.add(p[2].lower())
    return out


def record(x, now, rot, conflict):
    e, _w = cb.sharp_entry(x, cl.am_to_dec)
    s = strategy(x)
    paf = x.get("price_after_fee")
    return {"id": sid(x), "recorded_utc": now, "alert_utc": x.get("alert_utc"), "start_utc": x.get("start_utc"),
            "league": x.get("sport"), "game": x.get("game"), "bet": x.get("bet"), "venue": x.get("book_key"),
            "market": x.get("kind"), "line": x.get("point"), "price": x.get("price"), "price_after_fee": paf,
            "entry_dec": round(e, 4) if e else None, "strategy": s,
            "hr_unders_band": ("-110 or better" if (s == "HR UNDERS" and paf is not None and float(paf) >= -110)
                               else "worse than -110" if s == "HR UNDERS" else None),
            "venue_quote_age_s": x.get("book_quote_age_s"), "pin_quote_age_s": x.get("pin_quote_age_s"),
            "alternatives": x.get("prices_at_alert"), "limit": None, "limit_note": "not in the feed - unknown",
            "rotation": rot[0], "rotation_pick": rot[1], "cross_lane_bot_order": conflict,
            "switch": SWITCH.get(s), "switch_on": on(SWITCH[s]) if s in SWITCH else False, "paper": True,
            "nfl_overs": is_nfl_over(x), "lead_h": _lead_h(x),
            "window_4_12h": (lambda h: h is not None and 4 <= h <= 12)(_lead_h(x))}


def _lead_h(x):
    st, al = T(x.get("start_utc")), T(x.get("alert_utc"))
    return round((st - al).total_seconds() / 3600, 2) if st and al else None


def grade(rec, x, cert):
    res = (x or {}).get("result")
    if res in ("W", "L", "P") and rec.get("entry_dec"):
        rec["result"] = res
        rec["units"] = round(rec["entry_dec"] - 1, 4) if res == "W" else (-1.0 if res == "L" else 0.0)
    c = cert.get(rec["id"])
    rec["certified_clv_pct"] = c.get("clv_pct") if isinstance(c, dict) else None


def stats(rows):
    u = [r["units"] for r in rows if r.get("units") is not None]
    if not u:
        return {"n": 0}
    h = len(u) // 2
    f = lambda L: round(100 * sum(L) / len(L), 1) if L else None
    cum = peak = dd = 0.0
    for v in u:
        cum += v
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    clv = [r["certified_clv_pct"] for r in rows if r.get("certified_clv_pct") is not None]
    return {"n": len(u), "W": sum(r.get("result") == "W" for r in rows), "L": sum(r.get("result") == "L" for r in rows),
            "roi": f(u), "half1": f(u[:h]), "half2": f(u[h:]), "l10": f(u[-10:]), "l25": f(u[-25:]), "l50": f(u[-50:]),
            "max_dd_u": round(dd, 2), "clv": round(sum(clv) / len(clv), 2) if clv else None, "clv_n": len(clv)}


FRESH_BUCKETS = ("within 60s", "1-5 min", "older than 5 min (indicative only)")


def depth_freshness_summary(nf):
    """{"pre-signal": {bucket: n}, "post-signal": {bucket: n}, "no depth read": n}. A record stored before "timing" existed
    gets it from its own read and alert times; a read whose timing still cannot be told is counted under "timing unknown"
    (shown only when non-zero) rather than folded into either side."""
    out = {"pre-signal": {b: 0 for b in FRESH_BUCKETS}, "post-signal": {b: 0 for b in FRESH_BUCKETS}, "no depth read": 0}
    unk = 0
    for r in nf:
        dp = r.get("depth") or {}
        if not dp.get("read_utc"):
            out["no depth read"] += 1
            continue
        tm = dp.get("timing") or depth_timing(T(dp.get("read_utc")), T(r.get("alert_utc")))
        fr = dp.get("freshness")
        if tm in ("pre-signal", "post-signal") and fr in FRESH_BUCKETS:
            out[tm][fr] += 1
        else:
            unk += 1
    if unk:
        out["timing unknown"] = unk
    return out


def summarize(items):
    first = sorted((r for r in items.values() if r.get("first") and r["strategy"] in STRATS),
                   key=lambda r: r["alert_utc"])
    out = {}
    for s in STRATS:
        rs = [r for r in first if r["strategy"] == s]
        n_set = sum(1 for r in rs if r.get("units") is not None)
        out.setdefault("_checkpoints", {})[s] = {"settled": n_set, "reached": [c for c in CHECKPOINTS if n_set >= c],
                                                 "next": next((c for c in CHECKPOINTS if n_set < c), None)}
        out[s] = {"all": stats(rs), "rotation_selected": stats([r for r in rs if r["rotation"] == "selected"]),
                  "rotation_excluded": stats([r for r in rs if r["rotation"] != "selected"]),
                  "by_sport": {lg: stats([r for r in rs if r["league"] == lg]) for lg in sorted({r["league"] for r in rs})}}
    nf = sorted((r for r in items.values() if r.get("first") and r.get("nfl_overs")), key=lambda r: r["alert_utc"])
    n_set = sum(1 for r in nf if r.get("units") is not None)
    out.setdefault("_checkpoints", {})[NFL_OVERS] = {"settled": n_set, "reached": [c for c in CHECKPOINTS if n_set >= c],
                                                     "next": next((c for c in CHECKPOINTS if n_set < c), None)}
    out[NFL_OVERS] = {"all": stats(nf), "window_4_12h": stats([r for r in nf if r.get("window_4_12h")]),
                      "outside_4_12h": stats([r for r in nf if not r.get("window_4_12h")]),
                      "rotation_selected": stats([r for r in nf if r["rotation"] == "selected"]),
                      "rotation_excluded": stats([r for r in nf if r["rotation"] != "selected"]),
                      "pending": sum(1 for r in nf if r.get("units") is None),
                      # Dec 18 (Peter): liquidity reported by how close the depth read was to the signal
                      # Dec 18 (Peter): pre-signal and post-signal depth kept apart, never pooled
                      "depth_freshness": depth_freshness_summary(nf)}
    hu = [r for r in first if r["strategy"] == "HR UNDERS"]
    out["HR UNDERS -110 or better"] = {"all": stats([r for r in hu if r["hr_unders_band"] == "-110 or better"])}
    out["HR UNDERS worse than -110"] = {"all": stats([r for r in hu if r["hr_unders_band"] == "worse than -110"])}
    return out


def main():
    import registry
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur, why = registry.read_json(STORE)
    if cur is None and why != "http 404":
        print(f"STEAM PAPER: store unreadable ({why}) - nothing written")
        return 1
    items = dict((cur or {}).get("items") or {})
    alerts = [x for x in ((json.load(open("alerts.json")) or {}).get("alerts") or []) if isinstance(x, dict)]
    alerts.sort(key=lambda x: str(x.get("alert_utc") or ""))
    try:
        cert = (json.load(open("paper/clv_certified.json")) or {}).get("certified") or {}
    except (OSError, ValueError):
        cert = {}
    reg, _w = registry.read_json("registry/bot_registry.json")
    bots = bot_games(reg)
    try:
        screen = json.load(open("odds_screen.json"))
    except (OSError, ValueError):
        screen = None
    feed = None
    claimed = {r["gm"] for r in items.values() if r.get("first")}
    by_id = {sid(x): x for x in alerts}
    new = {s: 0 for s in STRATS + ("other", "not first")}
    to_send, nfl_send = [], []
    for x in alerts:
        if str(x.get("alert_utc") or "") < FORWARD_FROM or sid(x) in items:
            continue
        st, al = T(x.get("start_utc")), T(x.get("alert_utc"))
        if not st or not al or al >= st:
            continue
        if not (x.get("pricing_bettable") is True and x.get("executable_book") is True):
            continue
        rec = record(x, now, rotation_status(x.get("alert_utc")), str(x.get("game") or "").lower() in bots)
        rec["gm"] = gm_key(x)
        rec["first"] = rec["gm"] not in claimed
        claimed.add(rec["gm"])
        items[rec["id"]] = rec
        new[rec["strategy"] if rec["first"] else "not first"] += 1
        if rec["nfl_overs"]:
            if feed is None:
                try:
                    import board_build as bb
                    feed = bb.load()
                except Exception:
                    feed = []
            rec["screen"] = screen_capture(rec, screen)
            rec["depth"] = depth_capture(rec, feed, T(now))
            xl = cross_lane(rec)
            rec["cross_lane"] = {"same": "duplicate: already held or pushed elsewhere",
                                 "other": "CONFLICT: the opposite side is held or pushed elsewhere",
                                 "unreadable": "other lanes' holds unreadable"}.get(xl)
            rec["live_switch"] = {NFL_OVERS_SWITCH: on(NFL_OVERS_SWITCH)}   # no order path exists
            if rec["first"] and (os.environ.get(NFL_OVERS_NOTIFY) or "on").strip().lower() != "off" \
                    and (T(now) - al).total_seconds() <= MAX_ALERT_AGE_MIN * 60:
                rec["nfl_notify"] = {"state": "claimed", "claimed_utc": now}
                nfl_send.append(rec["id"])
        if rec["venue"] == "hardrockbet" and rec["first"]:
            ok_, why_ = send_gate(rec, T(now))
            if ok_:
                rec["notify"] = {"state": "claimed", "claimed_utc": now}
                to_send.append(rec["id"])
            else:
                rec["notify"] = {"state": "not sent", "why": why_}
    for r in items.values():      # Dec 18: records written before NFL OVERS existed get its fields (no notes sent)
        if "nfl_overs" not in r:
            r["nfl_overs"] = is_nfl_over(r)
            r["lead_h"] = _lead_h(r)
            r["window_4_12h"] = r["lead_h"] is not None and 4 <= r["lead_h"] <= 12
    for i, r in items.items():
        grade(r, by_id.get(i), cert)
    summ = summarize(items)
    doc = {"items": items, "summary": summ, "forward_from": FORWARD_FROM, "updated_utc": now,
           "switches": {SWITCH[s]: on(SWITCH[s]) for s in STRATS} | {BAND_SWITCH: on(BAND_SWITCH),
                                                                   "STEAM_HR_NOTIFY": on("STEAM_HR_NOTIFY"),
                                                                   NFL_OVERS_SWITCH: on(NFL_OVERS_SWITCH)}}
    # Dec 18 duplicate protection: the claim is written BEFORE anything is sent. If that write fails nothing is sent
    # (the trigger is new again next run); once it succeeds the id is in the store and no later run can send it again.
    if not registry.put_json(STORE, doc, "STEAM paper"):
        print("STEAM PAPER: store write FAILED - nothing sent, retried next run")
        return 1
    if nfl_send:
        for i in nfl_send:
            items[i]["nfl_notify"] = dict(items[i]["nfl_notify"], state="sent", result=notify_nfl_over(items[i]))
        if not registry.put_json(STORE, doc, "STEAM paper"):
            print("STEAM PAPER: NFL Overs delivery results not saved (claims are saved; nothing will be re-sent)")
        print(f"STEAM NFL OVERS paper notes: {len(nfl_send)} sent")
    if to_send:
        for i in to_send:
            items[i]["notify"] = dict(items[i]["notify"], state="sent", result=notify_hr(items[i]))
        if not registry.put_json(STORE, doc, "STEAM paper"):
            print("STEAM PAPER: delivery results not saved (claims are saved; nothing will be re-sent)")
        print(f"STEAM HR notes: {len(to_send)} sent; Manual Alerts confirmed "
              f"{sum(1 for i in to_send if (items[i]['notify'].get('result') or {}).get('manual'))}")
    print("STEAM PAPER (paper only, all live switches " + ("OFF" if not any(doc["switches"].values()) else "SEE STORE")
          + f"): {len(items)} triggers recorded; new this run " + ", ".join(f"{k} {v}" for k, v in new.items() if v))
    for s in STRATS + (NFL_OVERS,):
        a = summ[s]["all"]
        cp = summ["_checkpoints"][s]
        print(f"  {s}: graded {a['n']}" + (f", {a['W']}-{a['L']}, ROI {a['roi']}%" if a["n"] else "")
              + f" | review checkpoints reached {cp['reached'] or 'none'}, next at {cp['next'] or '-'} settled")
    return 0


if __name__ == "__main__":
    sys.exit(main())
