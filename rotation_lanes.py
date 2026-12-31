#!/usr/bin/env python3
"""ROTATION PHASE 2 (Peter, Dec 16 10:12 ET: "GO on Phase 2"), registration research/REGISTRATION_2026-12-16_rotation.md
amendment R2. Pool = every lane / trigger family the weekly review grades - live, paused and failed versions alike (no
survivorship) - from last50_report's own rows (ROTATION_EXPORT), alert basis, graded at the alert price after fees (Peter
Nov 23: the bot always gets the alert price or better). Live-fill records are shown separately and never rotated.

Locked designs (unchanged from phase 1):
  HYBRID   Monday re-pick; eligible only with >= 50 distinct games known inside the last 12 weeks; picked when ROI > 0
           over its last 50 games; daily exit: a bet is skipped when the lane's last 25 known games are negative.
  W30      the phase-1 winner: re-pick every 4 weeks, lookback 12 weeks, ROI > 0 AND economic CLV > 0 (>= 10 measured),
           >= 20 games.
  ALL-ON   the same lanes left continuously active (baseline).
A bet is known at its actual settlement time, else start + the measured max settle lag + 1h (known_time.py). One bet per play key however many picked lanes hold it.
Forward paper: FORWARD_FROM onward is reported apart, and each Monday's picks are written to rotation/forward/.
Counts and units only - no dollars. Economic CLV in these rows is already a percentage."""
import json
import math
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone

# Dec 16 (Peter): superseded by known_time.py - actual settlement times; GAME_H / NO_LEAD below are no longer used.
GAME_H = {"NFL": 4.0, "NCAAF": 4.5, "NBA": 3.0, "NCAAB": 3.0, "WNBA": 3.0, "NHL": 3.5, "MLB": 4.0}
NO_LEAD = timedelta(days=3)


def known_at(p, t):
    """Dec 16 (Peter): actual settlement time where the play carries one; else start + the longest settle lag measured
    for its league + 1 h (known_time.py); no start and no settlement -> never known, so never in a prior."""
    import known_time as KT
    try:
        start = t + timedelta(minutes=max(0.0, float(p.get("lead_min"))))
    except (TypeError, ValueError):
        start = None
    return KT.known_at(p.get("settled_utc"), start, p.get("league"))
FORWARD_FROM = "2026-12-21"            # first Monday after registration: forward paper picks are made from here


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def mondays(t0, t1):
    d = (t0 - timedelta(days=t0.weekday())).replace(hour=13, minute=0, second=0, microsecond=0)   # 8 AM ET
    while d <= t1:
        yield d
        d += timedelta(days=7)


def stats(ps):
    ps = sorted(ps, key=lambda p: p["t"])
    if not ps:
        return "n 0"
    u = [p["units"] for p in ps]
    n, h = len(u), len(u) // 2
    roi = sum(u) / n
    random.seed(4)
    byg = {}
    for p in ps:
        byg.setdefault(p["game"], []).append(p["units"])
    gl = list(byg.values())
    bs = sorted(sum(sum(g) for g in s) / sum(len(g) for g in s) for s in ([gl[random.randrange(len(gl))] for _ in gl] for _ in range(400)))
    cum = peak = dd = 0.0
    for x in u:
        cum += x
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    clv = [p["clv"] for p in ps if p.get("clv") is not None]
    wk = max(1.0, (ps[-1]["t"] - ps[0]["t"]).total_seconds() / 604800)
    return (f"n {n} | games {len(byg)} | units {sum(u):+.2f} | ROI {100 * roi:+.1f}% [95% {100 * bs[10]:+.1f}..{100 * bs[389]:+.1f}] | "
            f"halves {100 * sum(u[:h]) / max(1, h):+.1f}%/{100 * sum(u[h:]) / max(1, n - h):+.1f}% | econCLV "
            f"{(sum(clv) / len(clv)) if clv else float('nan'):+.2f}% (cov {len(clv)}/{n}) | maxDD {dd:.1f}u | {n / wk:.1f}/wk")


# Dec 17 (Peter: "Confirm forward tracking uses executable prices"): these records log the venue's RAW price, so each play is
# re-priced at its own venue's fee (exchange_lag.eff) for selection AND grading; a play with no venue price is dropped.
# The sharp feed, Board V4, BM1, 12K and misprice records already carry after-fee prices.
RAW_PRICED = ("LIQ", "SOLO", "PULL_FADE", "ML_STAY", "BOARD V4 (reg 7) - shadow", "BOARD v2")


def exec_units(p):
    import exchange_lag as EL
    if p.get("am") is None or not p.get("venue") or p.get("units") is None:
        return None
    am = float(p["am"])
    d = 1 + (am / 100 if am > 0 else 100 / -am)
    v = str(p["venue"]).lower()
    v = "novig.us" if v == "novig" else v
    try:
        net = EL.eff(v, d, when=p.get("ts"))
    except Exception:
        return None
    u = float(p["units"])
    return 0.0 if u == 0 else ((net - 1) if u > 0 else -1.0)


_STOP = {"points", "total", "new", "game", "state", "city", "the", "and", "winner", "spread", "wins", "over", "under", "not", "los",
         "san", "saint", "university", "college", "york", "north", "south", "east", "west", "central", "team", "northern",
         "southern", "eastern", "western"}
_MK = {"spr": "spr", "spread": "spr", "spreads": "spr", "tot": "tot", "total": "tot", "totals": "tot", "ml": "ml",
       "moneyline": "ml", "h2h": "ml"}


def real_game(p):
    """(date, market, team words) of the REAL bet behind a play's key - the same game and market under two lanes' key
    formats counts once (Dec 17, Muse: 901 keys held 106 repeats of a game+market and 10 over/under pairs)."""
    k = str(p.get("game") or "")
    d = re.search(r"(\d{4}-\d{2}-\d{2})", k)
    mk = next((_MK[t.lower()] for t in re.findall(r"'([A-Za-z0-9]+)'", k) if t.lower() in _MK), "?")
    words = frozenset(t for t in re.findall(r"'([a-z]{3,})'", k) if t not in _STOP and t not in _MK)
    return (d.group(1) if d else str(p.get("t"))[:10]), mk, words


def same_real(a, b):
    return a[0] == b[0] and a[1] == b[1] and len(a[2] & b[2]) >= 2


def main(path):
    recs = json.load(open(path))
    lanes, fills = {}, {}
    for r in recs:
        ps = []
        for p in r["plays"]:
            t = T(p.get("ts"))
            if t is None:
                continue
            if r["basis"] != "fill" and r["label"].startswith(RAW_PRICED):
                u = exec_units(p)
                if u is None:
                    continue          # Dec 17 (Peter): no verified executable price -> not in the rotation at all
                p = dict(p, units=u)
            ps.append(dict(p, t=t, known=known_at(p, t), clv=(None if p.get("clv") is None else float(p["clv"]))))
        ps.sort(key=lambda p: p["t"])
        (fills if r["basis"] == "fill" else lanes)[r["label"]] = ps
    allp = [p for v in lanes.values() for p in v]
    if not allp:
        print("no graded plays")
        return
    t0, t1 = min(p["t"] for p in allp), max(p["t"] for p in allp)
    print(f"PHASE 2 POOL: {len(lanes)} lane/trigger records (alert basis, live + paused + failed), {len(allp)} graded plays, "
          f"{t0:%Y-%m-%d} .. {t1:%Y-%m-%d}; {len(fills)} live-fill records shown apart")

    def last_games(ps, cut, n, max_age):
        out, gm = [], []
        for p in reversed([p for p in ps if p["known"] <= cut]):
            if max_age and p["t"] < cut - max_age:
                break
            if p["game"] not in gm:
                if len(gm) >= n:
                    break
                gm.append(p["game"])
            out.append(p)
        return out, len(gm)

    roi = lambda ps: sum(p["units"] for p in ps) / len(ps) if ps else float("nan")

    def hybrid_pick(cut):
        pick, thin, drop = [], [], []
        for lab, ps in lanes.items():
            w, ng = last_games(ps, cut, 50, timedelta(weeks=12))
            if ng < 50:
                thin.append((lab, ng))
            elif roi(w) > 0:
                pick.append((lab, roi(w)))
            else:
                drop.append((lab, roi(w)))
        return pick, thin, drop

    def w30_pick(cut):
        pick = []
        for lab, ps in lanes.items():
            w = [p for p in ps if p["known"] <= cut and p["t"] >= cut - timedelta(weeks=12)]
            if len({p["game"] for p in w}) >= 20 and roi(w) > 0:
                c = [p["clv"] for p in w if p.get("clv") is not None]
                if len(c) >= 10 and sum(c) / len(c) > 0:
                    pick.append((lab, roi(w)))
        return pick

    def play(picker, step_weeks, exit25):
        seen, out, seen_real = set(), [], {}
        cuts = list(mondays(t0, t1))[::step_weeks]
        for i, cut in enumerate(cuts):
            end = cuts[i + 1] if i + 1 < len(cuts) else t1 + timedelta(days=1)
            names = [x[0] for x in picker(cut)]
            for lab in names:
                for p in lanes[lab]:
                    if not (cut <= p["t"] < end):
                        continue
                    if exit25 and roi(last_games(lanes[lab], p["t"], 25, None)[0] or [{"units": 0.0}]) < 0:
                        continue
                    if p["game"] in seen:
                        continue
                    rg = real_game(p)
                    if any(same_real(rg, x) for x in seen_real.get(rg[0], [])):
                        continue      # Dec 17: one bet per real game and market - the first selected side stays
                    seen.add(p["game"])
                    seen_real.setdefault(rg[0], []).append(rg)
                    out.append(dict(p, lane=lab))
        return out

    hyb = play(lambda c: hybrid_pick(c)[0], 1, True)
    w30 = play(w30_pick, 4, False)
    seen, allon, seen_r = set(), [], {}
    for lab, ps in lanes.items():
        for p in ps:
            rg = real_game(p)
            if p["game"] not in seen and not any(same_real(rg, x) for x in seen_r.get(rg[0], [])):
                seen.add(p["game"])
                seen_r.setdefault(rg[0], []).append(rg)
                allon.append(dict(p, lane=lab))
    fwd = T(FORWARD_FROM + "T00:00:00Z")
    for name, ps in (("HYBRID (Peter: Monday, 50 games in 12 weeks, ROI>0, 25-game daily exit)", hyb),
                     ("W30 (phase-1 winner: every 4w, 12 weeks, ROI>0 + CLV>0)", w30),
                     ("ALL-ON (same lanes always active)", allon)):
        print(f"\n{name}")
        print("  history : " + stats([p for p in ps if p["t"] < fwd]))
        print("  FORWARD : " + stats([p for p in ps if p["t"] >= fwd]) + f"  (paper, from {FORWARD_FROM})")
        lanes_used = {}
        for p in ps:
            lanes_used[p["lane"]] = lanes_used.get(p["lane"], 0) + 1
        print("  plays by lane: " + "; ".join(f"{k} {v}" for k, v in sorted(lanes_used.items(), key=lambda x: -x[1])[:12]))
    # FORWARD (audit item 4): graded ONLY from the picks saved on each Monday, never re-derived from later data.
    fdir = "rotation/forward"
    saved = sorted(f for f in (os.listdir(fdir) if os.path.isdir(fdir) else []) if f.startswith("picks_") and f.endswith(".json"))
    print("\nFORWARD PAPER - graded from the SAVED Monday picks only:")
    if not saved:
        print("  no saved picks yet (first Monday pick: " + FORWARD_FROM + ")")
    for i, f in enumerate(saved):
        sp = json.load(open(os.path.join(fdir, f)))
        w0 = T(sp["date"] + "T00:00:00Z")
        w1 = T(saved[i + 1][6:16] + "T00:00:00Z") if i + 1 < len(saved) else w0 + timedelta(days=7)
        for tag, key in (("HYBRID", "hybrid_qualify"), ("W30", "w30")):
            seen_f, got = set(), []
            for lab in sp.get(key) or []:
                for p in lanes.get(lab, []):
                    # Dec 17: the forward grade applies the same 25-game daily exit as the backtest
                    if tag == "HYBRID" and roi(last_games(lanes.get(lab, []), p["t"], 25, None)[0] or [{"units": 0.0}]) < 0:
                        continue
                    if w0 <= p["t"] < w1 and p["game"] not in seen_f:
                        seen_f.add(p["game"])
                        got.append(dict(p, lane=lab))
            print(f"  week of {sp['date']} {tag}: picks {len(sp.get(key) or [])} | " + stats(got))
    # Dec 17 (Peter: "Start rotation forward tracking immediately ... Track this partial week separately"): a mid-week
    # pick saved by hand (ROTATION_PARTIAL=1) is graded from its own date to the next Monday, never pooled with the weeks.
    parts = sorted(f for f in (os.listdir(fdir) if os.path.isdir(fdir) else []) if f.startswith("partial_") and f.endswith(".json"))
    for f in parts:
        sp = json.load(open(os.path.join(fdir, f)))
        w0 = T(sp["saved_utc"])
        w1 = T(sp["until"] + "T00:00:00Z")
        for tag, key in (("HYBRID", "hybrid_qualify"), ("W30", "w30")):
            seen_f, got = set(), []
            for lab in sp.get(key) or []:
                for p in lanes.get(lab, []):
                    # Dec 17: the forward grade applies the same 25-game daily exit as the backtest
                    if tag == "HYBRID" and roi(last_games(lanes.get(lab, []), p["t"], 25, None)[0] or [{"units": 0.0}]) < 0:
                        continue
                    if w0 <= p["t"] < w1 and p["game"] not in seen_f:
                        seen_f.add(p["game"])
                        got.append(dict(p, lane=lab))
            print(f"  PARTIAL WEEK {sp['date']} -> {sp['until']} {tag}: picks {len(sp.get(key) or [])} | " + stats(got))
    now = datetime.now(timezone.utc)
    pick, thin, drop = hybrid_pick(now)
    print(f"\nTODAY ({now:%Y-%m-%d}) - HYBRID")
    print("  QUALIFY : " + ("; ".join(f"{l} ({100 * r:+.1f}% last 50)" for l, r in sorted(pick, key=lambda x: -x[1])) or "none"))
    print("  DROPPED : " + ("; ".join(f"{l} ({100 * r:+.1f}% last 50)" for l, r in sorted(drop, key=lambda x: x[1])) or "none"))
    print("  NOT ENOUGH HISTORY (< 50 games in 12 weeks; tracked on paper): "
          + ("; ".join(f"{l} ({n})" for l, n in sorted(thin, key=lambda x: -x[1])) or "none"))
    wp = w30_pick(now)
    print("  W30 would pick: " + ("; ".join(f"{l} ({100 * r:+.1f}%)" for l, r in wp) or "none"))
    print("\nLIVE FILLS (not rotated; real money record):")
    for lab, ps in fills.items():
        if ps:
            print(f"  {lab}: " + stats(ps))
    # Dec 18 (Peter: "Enforce rotation qualification and the 25-game exit before any live STEAM notification"): the
    # daily 25-game exit state of every lane, by the same last_games() the forward grade uses. Read by steam_paper.py;
    # a file older than 30 h is treated as unknown there (fail closed). Units only.
    if os.environ.get("ROTATION_WRITE_EXIT") == "1":
        ex = {}
        for lab, ps in lanes.items():
            w, ng = last_games(ps, now, 25, None)
            r = roi(w) if w else None
            ex[lab] = {"games": ng, "roi_last25": None if r is None else round(r, 4), "exit": bool(r is not None and r < 0)}
        json.dump({"saved_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "rule": "skip a lane the day its last 25 known "
                   "games are negative (registration Amendment R1)", "lanes": ex}, open("rotation/exit25.json", "w"), indent=1)
        print(f"25-game exit state written: {sum(v['exit'] for v in ex.values())} of {len(ex)} lanes in exit")
    out_f = f"rotation/forward/picks_{now:%Y-%m-%d}.json"
    if os.environ.get("ROTATION_WRITE_PICKS") == "1" and now.weekday() == 0 and os.path.exists(out_f):
        print(f"forward picks for {now:%Y-%m-%d} already saved - never overwritten")
    elif os.environ.get("ROTATION_WRITE_PICKS") == "1" and now.weekday() == 0 and f"{now:%Y-%m-%d}" >= FORWARD_FROM:
        os.makedirs("rotation/forward", exist_ok=True)
        json.dump({"date": f"{now:%Y-%m-%d}", "hybrid_qualify": [l for l, _ in pick], "hybrid_dropped": [l for l, _ in drop],
                   "hybrid_thin": [l for l, _ in thin], "w30": [l for l, _ in wp]},
                  open(out_f, "x"), indent=1)          # "x": fails rather than overwrite
        print("forward picks written")
    if os.environ.get("ROTATION_PARTIAL") == "1" and f"{now:%Y-%m-%d}" < FORWARD_FROM:
        out_p = f"rotation/forward/partial_{now:%Y-%m-%d}.json"
        if os.path.exists(out_p):
            print(f"partial-week picks for {now:%Y-%m-%d} already saved - never overwritten")
        else:
            os.makedirs("rotation/forward", exist_ok=True)
            json.dump({"date": f"{now:%Y-%m-%d}", "saved_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "until": FORWARD_FROM,
                       "partial": True, "hybrid_qualify": [l for l, _ in pick], "hybrid_dropped": [l for l, _ in drop],
                       "hybrid_thin": [l for l, _ in thin], "w30": [l for l, _ in wp]}, open(out_p, "x"), indent=1)
            print("partial-week picks written (graded apart, from now to the first Monday)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rotation_input.json")
