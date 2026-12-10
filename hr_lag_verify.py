#!/usr/bin/env python3
"""VALUE LAB VERIFICATION PACKAGE - the Hard Rock lag test  (Dec 5, 2026)

Muse's package (relayed by Peter, outside review concurring): research approved, live NOT approved; verify before any
live step. This file answers items 1-7 on ONE game population: the cached games (newest 300 per league, as every
lead_bet run today) that the Bets Board covered (any board alert on the game), SPREADS only - the market of the
+0.204 / n481 headline. Free: history cache and ESPN results only. No OddsPapi billable call.

PART=tick  (second-level ticks, as the headline)
  base60       Pinnacle move + Hard Rock still behind 60 s later. NO exchange-lead condition (needs only some exchange
               quoting 15 s before, so the population matches).
  lead{D}      + exchange >= 0.5 pts ahead 15 s before the move; Hard Rock read and priced D s after (15..300).
               lead60 = the headline definition.
  Board split ("+Board" = Bets Board money on the same side within the 24 h before the move) is applied to every
  variant, so baseline / +lead / +Board / all three come from the same games.
  Diagnostics on lead60: lead age (how long before the move the leading exchange's quote had last changed), Hard Rock
  quote age at the bet, duplicate exposure (alt lines on the same game and direction), timestamps used.
PART=snap  (what a polling monitor sees)
  snap{D}      5-minute grid, no lead, price D s after the snapshot
  snaplead180  5-minute grid WITH the lead seen at snapshot resolution, price 180 s later
  prod{D}      the REAL production cadence (gaps between the monitor's successful polls, measured from its own
               feed_health history), 9:00-24:00 ET only, no lead, price D s later; prodlead180 with the lead.
Counts and units only.
"""
import json
import os
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc
import lead_bet as lb

PART = (os.environ.get("VER_PART", "") or "tick").strip().lower()
DELAYS = (15, 30, 60, 120, 180, 300)
# Real production cadence, measured Dec 5 from 123 successful odds polls in the monitor's feed_health history
# (Dec 4 17:20 - Dec 5 16:30 UTC): median 9.8 min, p25 5.2, p75 10.0, max 10.3. Runs fire every ~5 minutes, but a sport
# is skipped when its last poll is a few seconds under 5 minutes old, so about half the runs poll nothing.
PROD_GAPS = os.environ.get("VER_PROD_GAPS", "") or "5.1,5.2,5.2,5.2,5.3,9.8,9.9,10.0,10.0,10.1"
_MK = None


def variants():
    if PART == "fast":
        # Dec 5 (Peter: "I think we have something"): the Board is what carries it, not the lead. Can a targeted poller
        # that watches only Board games catch it? Snapshots every 60 / 120 s, no lead, price 60 s after the snapshot.
        return [("fast60", dict(SNAP_S=60, FOLLOW_S=60, SNAP_LEAD=False, SNAP_GAPS=[], SNAP_PATH=False)),
                ("fast120", dict(SNAP_S=120, FOLLOW_S=60, SNAP_LEAD=False, SNAP_GAPS=[], SNAP_PATH=False)),
                ("fast60lead", dict(SNAP_S=60, FOLLOW_S=60, SNAP_LEAD=True, SNAP_GAPS=[], SNAP_PATH=False))]
    if PART in ("pathbreak", "mlspread", "nhlpl", "bm1gate", "livecmp"):
        # Dec 5 (Peter: "show me broken down the numbers"): the 1-minute watcher only, by league x market
        return [("path60", dict(SNAP_S=60, FOLLOW_S=60, SNAP_LEAD=False, SNAP_GAPS=[], SNAP_PATH=True))]
    if PART in ("path", "pathall"):
        # Dec 5: snapshots with the move measured from its start (what a 60-s watcher, or the fixed 5-min monitor, can do)
        P = dict(SNAP_GAPS=[], SNAP_PATH=True)
        return [("path60", dict(SNAP_S=60, FOLLOW_S=60, SNAP_LEAD=False, **P)),
                ("path60lead", dict(SNAP_S=60, FOLLOW_S=60, SNAP_LEAD=True, **P)),
                ("path60lead180", dict(SNAP_S=60, FOLLOW_S=180, SNAP_LEAD=True, **P)),
                ("path300", dict(SNAP_S=300, FOLLOW_S=180, SNAP_LEAD=False, **P)),
                ("path300lead", dict(SNAP_S=300, FOLLOW_S=180, SNAP_LEAD=True, **P))]
    if PART == "causal":
        # Dec 5: the look-ahead check - same tick definitions, move declared at the first tick that reaches 1.5 pts
        return [("base60", dict(LEAD_MIN_PTS=-1e9, FOLLOW_S=60, SNAP_S=0, CAUSAL=False)),
                ("lead60", dict(LEAD_MIN_PTS=0.5, FOLLOW_S=60, SNAP_S=0, CAUSAL=False)),
                ("base60c", dict(LEAD_MIN_PTS=-1e9, FOLLOW_S=60, SNAP_S=0, CAUSAL=True)),
                ("lead60c", dict(LEAD_MIN_PTS=0.5, FOLLOW_S=60, SNAP_S=0, CAUSAL=True)),
                ("lead180c", dict(LEAD_MIN_PTS=0.5, FOLLOW_S=180, SNAP_S=0, CAUSAL=True))]
    if PART == "tick":
        out = [("base60", dict(LEAD_MIN_PTS=-1e9, FOLLOW_S=60, SNAP_S=0, CAUSAL=False))]
        out += [(f"lead{d}", dict(LEAD_MIN_PTS=0.5, FOLLOW_S=d, SNAP_S=0, CAUSAL=False)) for d in DELAYS]
        return out
    out = [(f"snap{d}", dict(SNAP_S=300, FOLLOW_S=d, SNAP_LEAD=False, SNAP_GAPS=[], SNAP_PATH=False)) for d in DELAYS]
    out += [("snaplead180", dict(SNAP_S=300, FOLLOW_S=180, SNAP_LEAD=True, SNAP_GAPS=[], SNAP_PATH=False))]
    gaps = [float(x) for x in PROD_GAPS.split(",")]
    out += [(f"prod{d}", dict(SNAP_S=300, FOLLOW_S=d, SNAP_LEAD=False, SNAP_GAPS=gaps, SNAP_PATH=False)) for d in (60, 180, 300)]
    out += [("prodlead180", dict(SNAP_S=300, FOLLOW_S=180, SNAP_LEAD=True, SNAP_GAPS=gaps, SNAP_PATH=False))]
    return out


def _winit(mk):
    global _MK
    _MK = mk
    lb._winit(mk)


def _last_change(series, when):
    """Time of the last recorded change at or before `when` (the history keeps a price only when it CHANGES)."""
    t = [x[0] for x in series]
    import bisect
    i = bisect.bisect_right(t, when) - 1
    return t[i] if i >= 0 else None


# ------------------------------------------------------------------ Dec 7: BM1 price-gate backtest (PART=bm1gate)
# Muse's pre-registration (Dec 7, for Peter): the SAME BM1 signals, three fill rules on the BOT books.
#   A  alert price or better: take the best bot-book after-fee price quoted AT THE FLAG. No fair gate.
#   B  Pinnacle fair or better (the live rule): take the first bot-book price within 15 min of the flag that is at or
#      better than Pinnacle's no-vig fair AT THE FLAG, after fees. Novig resting-bid fills are NOT in the history (it
#      keeps quotes, not trades), so they are reported as unavailable, never simulated.
#   C  filled under A, not under B's taker.
# Execution identical for both: flag = the watcher's minute + 60 s (the research basis); takes down to 5 min before
# the start (Dec 7, Peter - as live; a Novig bid needs 10 min); A at or above Hard Rock's alert price; totals never worse than -130 after fees (CAP_LINE); a quote
# older than 24 h is not a quote (lead_lag.nv_series); one play per game-direction; 10 a day (ET); no opposite side of a
# market already played (conflict). Size: to win 1u; ROI = net / risked.
BM1G_WIN = timedelta(minutes=15)
BM1G_TAKE_LEAD = timedelta(minutes=5)    # Dec 7 (Peter): BM1 takes down to 5 minutes before the start, as live
BM1G_BID_LEAD = timedelta(minutes=10)
BM1G_CAP_AM = -130
BM1G_STALE = timedelta(hours=24)


def bm1g_first_at_fair(points, fair_dec):
    """points: [(t, net_dec, venue)] in time order (best bot book at each change). The first at or above fair, else None."""
    if not fair_dec:
        return None
    return next((x for x in points if x[1] >= fair_dec - 1e-9), None)


def bm1g_units(result, net):
    """(net units, units risked) for a to-win-1u play at after-fee decimal `net`."""
    risk = 1.0 / (net - 1.0)
    return (1.0 if result == "W" else 0.0 if result == "P" else -risk), risk


def _bm1_gate(r, h):
    """Bot-book prices for one BM1 row: zone, Pinnacle fair at the flag, A's fill, B's taker fill, bid eligibility."""
    import clv_std as cs
    mid, oid, lg = r["mid"], r["oid"], r["league"]
    flag = cl.tp(r["move_utc"]) + timedelta(seconds=60)
    start = cl.tp(r["start_utc"])
    _s, typ, _hc, outs = _MK[mid]
    names = {v: k for k, v in outs.items()}
    a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
    lead = start - flag
    zone = "take" if lead >= BM1G_TAKE_LEAD else "late"   # Dec 7: one rule set down to 5 minutes, as live
    g = {"zone": zone, "flag_utc": cl.iso(flag), "fair_dec": None, "A": None, "B": None, "bid_ok": False,
         "edge_flag": None, "a_age_min": None, "lead_min": round(lead.total_seconds() / 60, 1)}
    oc = ((cl.book_markets(h, "pinnacle") or {}).get(mid) or {}).get("outcomes") or {}
    qa = fr.Ser(fr.series(oc.get(a) or {})).at(flag)
    qb = fr.Ser(fr.series(oc.get(b) or {})).at(flag)
    if qa and qb and flag - min(qa[0], qb[0]) <= BM1G_STALE:
        ia, ib = 1 / qa[1], 1 / qb[1]
        fp = (ia if oid == a else ib) / (ia + ib)
        g["fair_dec"] = round(1 / fp, 4)
    sers = {}
    for v in lb.VEN:
        bk = cl.book_markets(h, v) or {}
        if mid in bk:
            sr = fr.series(((bk.get(mid) or {}).get("outcomes") or {}).get(oid) or {})
            if sr:
                sers[v] = fr.Ser(sr)

    def best(t):
        out = None
        for v, sr in sers.items():
            q = sr.at(t)
            if not q or t - q[0] > BM1G_STALE:
                continue
            try:
                net = cs.net_dec(fr.VENUES[v], q[1], maker=False, league=lg)
            except Exception:
                continue
            if not net or net <= 1:
                continue
            if typ == "totals" and cl.dec_to_am(net) < BM1G_CAP_AM:
                continue
            if out is None or net > out[1]:
                out = (t, net, v, (t - q[0]).total_seconds() / 60)
        return out
    # Dec 7 (Peter, 8:16/8:23 AM): A is "alert price or better" - the ALERT price is Hard Rock's own price at the bet
    # (entry_dec_after_fee; Hard Rock carries no fee). A bot-book quote below it is not an A fill.
    alert = r.get("entry_dec_after_fee")
    g["alert_dec"] = round(alert, 4) if alert else None
    g["A_below_alert"] = False
    if zone == "take":
        end = min(flag + BM1G_WIN, start - BM1G_TAKE_LEAD)
        x = best(flag)
        if x and alert and x[1] < alert - 1e-9:
            g["A_below_alert"] = True
            x = None
        if x:
            g["A"] = {"net": round(x[1], 4), "venue": x[2]}
            g["a_age_min"] = round(x[3], 1)
            if g["fair_dec"]:
                g["edge_flag"] = round(100 * (x[1] / g["fair_dec"] - 1), 2)
        ts = sorted({flag} | {p[0] for sr in sers.values() for p in sr.s if flag < p[0] <= end})
        pts = [y for y in (best(t) for t in ts) if y]
        y = bm1g_first_at_fair(pts, g["fair_dec"])
        if y:
            g["B"] = {"net": round(y[1], 4), "venue": y[2], "delay_s": round((y[0] - flag).total_seconds())}
    # a Novig bid could have rested: the flag is >= 10 min out, fair is known and Novig lists this market at all
    g["bid_ok"] = bool(lead >= BM1G_BID_LEAD and g["fair_dec"] and "novig.us" in sers)
    return g


def _one(item):
    s, fid, f = item
    try:
        # livecmp needs only the two books BM1's trigger reads (Pinnacle moves, Hard Rock lags) - free /historical-odds
        h = hc.get_hist(fid, ["pinnacle", lb.HR] if PART == "livecmp" else ["pinnacle"] + lb.VEN + [lb.HR], s)
        if isinstance(h, dict) and h.get("_error"):
            return []
        out = []
        lb.TARGET = "hr"
        for name, cfg in variants():
            for k, v in cfg.items():
                setattr(lb, k, v)
            b, _ = lb.game(fid, f, f["lg"], h, _MK, s)
            if PART == "nhlpl":
                # Dec 5 (Peter: "NHL money lines if we take the spread for the play?"): the same team's Hard Rock puck
                # line (-1.5 / +1.5) at the same moment the moneyline play fired
                hrb = cl.book_markets(h, lb.HR) or {}
                alts = []
                for r in b:
                    if r["league"] != "NHL" or r["market"] != "moneyline":
                        continue
                    bet_t = cl.tp(r["move_utc"]) + timedelta(seconds=cfg["FOLLOW_S"])
                    for mid2, (s2, typ2, hc2, outs2) in _MK.items():
                        if typ2 != "spreads" or abs(abs(hc2) - 1.5) > 1e-9 or mid2 not in hrb:
                            continue
                        oid2 = next((o for o, nm in outs2.items() if str(nm) == str(r["side"])), None)
                        if oid2 is None:
                            continue
                        q = fr.series(((hrb.get(mid2) or {}).get("outcomes") or {}).get(oid2) or {})
                        t_ = [x[0] for x in q]
                        import bisect as _b
                        i_ = _b.bisect_right(t_, bet_t) - 1
                        if i_ < 0:
                            continue
                        ln = hc2 if str(r["side"]) == "1" else -hc2
                        a = dict(r, market="spreads", line=ln, entry_dec_after_fee=q[i_][1], mid=mid2, oid=oid2,
                                 variant=f"nhl_pl{ln:+.1f}", clv_pct=None)
                        alts.append(a)
                out += alts
            for r in b:
                r["variant"] = name
                if name == "lead60":
                    # item 5 / item 6 diagnostics, read from the same history
                    mk = _MK[r["mid"]]
                    ser = {}

                    def S(book, oid, _mid=r["mid"]):
                        k = (id(book), oid)
                        if k not in ser:
                            ser[k] = fr.series(((book.get(_mid) or {}).get("outcomes") or {}).get(oid) or {})
                        return ser[k]
                    trig = cl.tp(r["trig_utc"])
                    bet_t = cl.tp(r["move_utc"]) + timedelta(seconds=60)
                    lbk = cl.book_markets(h, r["leader"]) or {}
                    lc = [_last_change(S(lbk, o), trig - timedelta(seconds=15)) for o in mk[3]]
                    lc = [x for x in lc if x]
                    r["lead_age_s"] = (trig - timedelta(seconds=15) - max(lc)).total_seconds() if lc else None
                    hbk = cl.book_markets(h, lb.HR) or {}
                    hc_ = [_last_change(S(hbk, o), bet_t) for o in mk[3]]
                    hc_ = [x for x in hc_ if x]
                    r["hr_age_s"] = (bet_t - max(hc_)).total_seconds() if hc_ else None
                    pbk = cl.book_markets(h, "pinnacle") or {}
                    pc = [_last_change(S(pbk, o), trig) for o in mk[3]]
                    pc = [x for x in pc if x]
                    r["pin_age_s"] = (trig - max(pc)).total_seconds() if pc else None
            if PART == "bm1gate":
                for r in b:
                    if (r["market"] == "totals" and r["league"] in ("NBA", "NFL", "NHL")) or \
                            (r["market"] == "moneyline" and r["league"] == "NHL"):
                        r["g"] = _bm1_gate(r, h)
            if PART == "mlspread":
                b += [y for y in (_ml_to_spread(r, h, f) for r in b if r["market"] == "moneyline") if y]
            out += b
        return out
    except Exception as e:
        return [{"variant": "_error", "err": type(e).__name__}]


def _ml_to_spread(r, h, f):
    """Dec 5 (Peter, via Muse): the SAME moneyline-triggered play, bet instead at Hard Rock's spread on the same team at
    the same moment (move + FOLLOW_S). Hard Rock's spread = its MAIN line at that moment: the number whose two prices are
    closest to even (what the 12K lane bets: the main spread, not an alt). Same team = same side id ("1"/"2").
    CLV vs Pinnacle's no-vig close on that exact number when Pinnacle has it, else None. Inherits the ML row's Board flag
    via trig_market, so the population is identical."""
    sid = fr.SID[r["league"]]
    bt = cl.tp(r["move_utc"]) + timedelta(seconds=lb.FOLLOW_S)
    hbk = cl.book_markets(h, lb.HR) or {}
    best = None
    for mid, (s_, typ, hcap, outs) in _MK.items():
        if s_ != sid or typ != "spreads" or hcap is None or mid not in hbk:
            continue
        names = {v: k for k, v in outs.items()}
        a, b = names.get("1"), names.get("2")
        if not a or not b:
            continue
        oc = (hbk.get(mid) or {}).get("outcomes") or {}
        qa, qb = fr.Ser(fr.series(oc.get(a) or {})).at(bt), fr.Ser(fr.series(oc.get(b) or {})).at(bt)
        if not qa or not qb:
            continue
        gap = abs(1 / qa[1] - 1 / qb[1])
        if best is None or gap < best[0]:
            best = (gap, mid, hcap, a, b, qa, qb)
    if best is None:
        return None
    _, mid, hcap, a, b, qa, qb = best
    side = r["side"]
    oid, q = (a, qa) if side == "1" else (b, qb)
    net = cs_net(q[1], r["league"])
    cf = None
    pin = cl.book_markets(h, "pinnacle") or {}
    if mid in pin:
        oc = (pin.get(mid) or {}).get("outcomes") or {}
        start = cl.tp(r["start_utc"])
        pa = fr.Ser(fr.series(oc.get(a) or {})).at(start - timedelta(minutes=1))
        pb = fr.Ser(fr.series(oc.get(b) or {})).at(start - timedelta(minutes=1))
        if pa and pb:
            i2, j2 = 1 / pa[1], 1 / pb[1]
            cf = i2 / (i2 + j2) if side == "1" else j2 / (i2 + j2)
    y = dict(r)
    y.update(market="spreads", trig_market="moneyline", mid=mid, oid=oid,
             line=hcap if side == "1" else -hcap, entry_dec_after_fee=round(net, 4),
             entry_am_after_fee=round(cl.dec_to_am(net)), close_fair=None if cf is None else round(cf, 4),
             clv_pct=None if cf is None else round(100 * (cf * net - 1), 2), edge_at_bet=None,
             variant=r["variant"] + "_ml2spr", pair=(r["fixture"], r["mid"], side))
    return y


def cs_net(dec, lg):
    import clv_std as cs
    return cs.net_dec(fr.VENUES[lb.HR], dec, maker=False, league=lg)


LIVECMP_FROM = datetime.fromisoformat(os.environ.get("LIVECMP_FROM", "") or "2026-12-06T05:53:00+00:00")   # BM1 start


def _bm1_pop(r):
    return r.get("board") == "same" and ((r["market"] == "totals" and r["league"] in ("NBA", "NFL", "NHL"))
                                         or (r["market"] == "moneyline" and r["league"] == "NHL"))


def livecmp_match(x, fx, toks):
    """(fixture, market, side) for one live BM1 flag, or None. Same league, start within 3 h, both teams' words."""
    import liquidity_monitor as lmm
    lg = x.get("league")
    st = cl.tp(x.get("start_utc"))
    teams = lmm.split_teams(x.get("game") or "") or []
    if not st or len(teams) != 2:
        return None
    tw = [toks(t, lg) for t in teams]
    for fid, f in fx.items():
        fs = cl.tp(f.get("start"))
        if f.get("lg") != lg or not fs or abs((fs - st).total_seconds()) > 3 * 3600:
            continue
        nw = [toks(f.get("n1") or "", lg), toks(f.get("n2") or "", lg)]
        if not all(any(a & b for b in nw) for a in tw):
            continue
        mkt = "totals" if x.get("market") == "total" else "moneyline" if x.get("market") == "moneyline" else None
        if mkt == "totals":
            sd = "Over" if str(x.get("side")).upper() == "OVER" else "Under"
        elif mkt == "moneyline":
            s_ = toks(str(x.get("side") or ""), lg)
            sd = "1" if s_ & nw[0] else "2" if s_ & nw[1] else None
        else:
            sd = None
        return (fid, mkt, sd) if mkt and sd else None
    return None


def livecmp_report(rows, fx, pop):
    """Item 1 (Dec 10): backtest flags vs live flags, same games, one per game-direction. Public info only: games,
    sides and times - no prices."""
    import liquidity_monitor as lmm
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    toks = lmm.toks
    fmt = lambda t: cl.tp(t).astimezone(et).strftime("%a %-I:%M %p") if t else "?"
    bt = {}
    for r in sorted((r for r in rows if _bm1_pop(r)), key=lambda r: r["move_utc"]):
        bt.setdefault((r["fixture"], r["market"], str(r["side"])), r)
    live = [json.loads(l) for l in open(os.environ.get("BM_PLAYS", "") or "board_move_plays.jsonl") if l.strip()]
    games = {fid for _, fid, _ in pop}
    lmap, unmapped, notrep = {}, [], []
    for x in live:
        k = livecmp_match(x, fx, toks)
        if k is None:
            unmapped.append(x)
        elif k[0] not in games:
            notrep.append(x)            # not finished yet, or outside the replayed window
        else:
            lmap.setdefault(k, x)
    name = lambda fid: f"{(fx.get(fid) or {}).get('lg')} {(fx.get(fid) or {}).get('n2')} @ {(fx.get(fid) or {}).get('n1')}"
    side = lambda k: k[2] if k[1] == "totals" else ((fx.get(k[0]) or {}).get("n1") if k[2] == "1" else (fx.get(k[0]) or {}).get("n2"))
    dump = os.environ.get("LIVECMP_DUMP", "")
    if dump:   # Dec 10 (Peter, priority 1): the backtest flags for bm1_reconstruct.py - same run, no second fetch
        json.dump([dict({k: v for k, v in r.items() if isinstance(v, (str, int, float, bool, type(None)))},
                        n1=(fx.get(r["fixture"]) or {}).get("n1"), n2=(fx.get(r["fixture"]) or {}).get("n2"),
                        lg=(fx.get(r["fixture"]) or {}).get("lg"), start=(fx.get(r["fixture"]) or {}).get("start"))
                   for r in bt.values()], open(dump, "w"))
        print(f"  backtest flags written for the reconstruction: {len(bt)}")
    both = sorted(set(bt) & set(lmap), key=lambda k: bt[k]["move_utc"])
    bonly = sorted(set(bt) - set(lmap), key=lambda k: bt[k]["move_utc"])
    lonly = sorted(set(lmap) - set(bt), key=lambda k: str(lmap[k].get("utc")))
    print("\nLIVE vs BACKTEST - BM1 trigger (Dec 10, item 1): same rule, OddsPapi history vs the live watcher's feed")
    print(f"  games watched with Board money in a BM1 market since BM1 started: {len(games)}; finished and replayed")
    print(f"  backtest flags (Board same side, one per game-direction, pre-game): {len(bt)}")
    print(f"  live flags in board_move_plays.jsonl: {len(live)} ({len(lmap)} on replayed games, {len(notrep)} on games "
          f"not replayed (unfinished), {len(unmapped)} not matched to a game)")
    print(f"  BOTH flagged: {len(both)} | backtest only (live missed): {len(bonly)} | live only (backtest would not): {len(lonly)}")
    if both:
        lag = [(cl.tp(lmap[k]["utc"]) - (cl.tp(bt[k]["move_utc"]) + timedelta(seconds=60))).total_seconds() / 60 for k in both]
        print(f"  timing on the BOTH flags: live minus backtest bet time, minutes: median {sorted(lag)[len(lag) // 2]:+.1f}, "
              f"min {min(lag):+.1f}, max {max(lag):+.1f}")
    for title, ks, src in (("BOTH", both, "b"), ("BACKTEST ONLY", bonly, "b"), ("LIVE ONLY", lonly, "l")):
        print(f"  {title}:")
        for k in ks:
            t_b = fmt(cl.iso(cl.tp(bt[k]["move_utc"]) + timedelta(seconds=60))) if k in bt else "-"
            t_l = fmt(lmap[k].get("utc")) if k in lmap else "-"
            print(f"    {name(k[0])} | {k[1]} {side(k)} | backtest {t_b} | live {t_l}"
                  + (f" | live status {lmap[k].get('status')}" if k in lmap else ""))
    for x in unmapped:
        print(f"  live flag not matched to a replayed game: {x.get('league')} {x.get('game')} {x.get('market')} "
              f"{x.get('side')} ({fmt(x.get('utc'))})")


def main():
    mk_all = json.load(open(cl.MKFILE))["m"]
    # Dec 5 (Peter: "We just care roi"): pathall = the watcher versions on ALL markets - spreads were the only market tested
    mk = mk_all if PART in ("pathall", "pathbreak", "mlspread", "nhlpl", "bm1gate", "livecmp") else {k: v for k, v in mk_all.items() if v[1] == "spreads"}
    import respected as rm
    bidx, bst = rm.board_index()
    covered = {k[0] for k in bidx}
    fx = fr.fixtures()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start"))
                  and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER and hc.have(fid, "pinnacle"))
    keep = []
    for lg in fr.LEAGUES:
        keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:300]
    pop = sorted((x for x in keep if x[1] in covered), key=lambda x: x[0])
    if PART == "livecmp":
        # Dec 10 (Peter: "CAN WE FIX 1-3" / "GO", item 1): the backtest's own trigger, run on OddsPapi's history for the
        # games the live BM1 watcher has watched (Board money in a BM1 market, from BM1's start), to see whether the
        # live feed (The Odds API polls) flags the same plays at the same time. No cache requirement: the two books
        # are fetched on the free /historical-odds path.
        b1 = fr.bm1_board_fids(fx)
        pop = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                     if fid in b1 and f.get("lg") in ("NBA", "NFL", "NHL") and cl.tp(f.get("start"))
                     and LIVECMP_FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    if 0 < per < 300 and PART != "livecmp":
        pop = [x for lg in fr.LEAGUES for x in [y for y in pop if y[2]["lg"] == lg][:per]]
    print(f"VERIFY part={PART}: population = cached games (newest 300/league) that the Bets Board covered, "
          f"{'ALL markets' if PART == 'pathall' else 'SPREADS only'}")
    print(f"  games: {len(pop)} (" + ", ".join(f"{lg} {sum(1 for x in pop if x[2]['lg'] == lg)}" for lg in fr.LEAGUES)
          + f"); board alerts indexed {bst.get('indexed', 0)}")
    print(f"  variants: {[n for n, _ in variants()]}", flush=True)

    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    rows, done, pending, width = [], 0, list(pop), max(1, min(3, os.cpu_count() or 2))
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(mk,))
        futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
        left = [] if width > 1 else pending[1:]
        for fu in as_completed(futs):
            try:
                rows += fu.result()
            except Exception:
                if width > 1:
                    left.append(futs[fu])
                continue
            done += 1
            if done % 200 == 0:
                print(f"  {done} games, {len(rows)} rows", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            width = max(1, width // 2)
        pending = left
    errs = Counter(r["err"] for r in rows if r.get("variant") == "_error")
    rows = [r for r in rows if r.get("variant") != "_error"]
    if errs:
        print(f"  game errors: {dict(errs)}")

    for r in rows:
        r["result"] = fr.settle(r)
        sd = str(r["side"]).upper()
        t1 = cl.tp(r["move_utc"])
        tm = r.get("trig_market") or r["market"]    # mlspread: the Board flag of the ML trigger, not of the spread
        ts = bidx.get((r["fixture"], tm, sd)) or []
        osd = {"1": "2", "2": "1"}.get(sd)
        to = bidx.get((r["fixture"], tm, osd)) or []
        r["board"] = ("same" if any(t1 - timedelta(hours=24) <= t <= t1 for t in ts)
                      else "other" if any(t1 - timedelta(hours=24) <= t <= t1 for t in to) else "none")
    if PART == "livecmp":
        livecmp_report(rows, fx, pop)
        return
    g = [r for r in rows if r.get("result") in ("W", "L", "P")]
    print(f"rows {len(rows)}, graded {len(g)}, ungraded {len(rows) - len(g)}")
    if not g:
        return
    cut = sorted(x["start_utc"] for x in g)[len(g) // 2]
    base_clv = [x["clv_pct"] for x in g if x["variant"] in ("base60", "snap180", "fast60", "path60") and x.get("clv_pct") is not None]
    off = st.mean(base_clv) if base_clv else 0.0
    print(f"chronological split at game start {cut[:16]}Z (median of graded rows); venue-adjusted economic CLV = economic CLV minus "
          f"Hard Rock's mean economic CLV in this population's baseline ({off:+.2f}%)")

    def U(x):
        return (x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0)

    def line(xs, label, full=False):
        if len(xs) < 20:
            print(f"  {label:34s} n {len(xs):4d} - too few")
            return
        u = [U(x) for x in xs]
        m, se = st.mean(u), (st.stdev(u) / len(u) ** .5 if len(u) > 1 else 0)
        cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
        A = [x for x in xs if x["start_utc"] < cut]
        B = [x for x in xs if x["start_utc"] >= cut]

        def half(z):
            if not z:
                return "   -   "
            c = [x["clv_pct"] for x in z if x.get("clv_pct") is not None]
            return f"{st.mean([U(x) for x in z]):+.3f}/{(st.mean(c) - off) if c else float('nan'):+.2f}% n{len(z)}"
        games = len({x["fixture"] for x in xs})
        wins = sum(1 for x in xs if x["result"] == "W")
        dec = sum(1 for x in xs if x["result"] in ("W", "L"))
        print(f"  {label:34s} n {len(xs):4d} games {games:4d}  win {100 * wins / dec if dec else 0:4.1f}%  "
              f"ROI {100 * m:+5.1f}% [{100 * (m - 1.96 * se):+.1f},{100 * (m + 1.96 * se):+.1f}]  {sum(u):+6.1f}u  "
              f"economic CLV {st.mean(cv) if cv else float('nan'):+.2f}% venue-adjusted economic CLV {(st.mean(cv) - off) if cv else float('nan'):+.2f}%  "
              f"beat close {100 * sum(1 for c in cv if c > 0) / len(cv) if cv else 0:4.1f}%")
        if full:
            print(f"  {'':34s} halves (ROI u/play / venue-adjusted economic CLV): 1st {half(A)} | 2nd {half(B)}")

    def dedupe(xs):
        """One bet per game and direction (alt spreads on the same game and side are the same exposure)."""
        seen, out = set(), []
        for x in sorted(xs, key=lambda z: z["move_utc"]):
            k = (x["fixture"], x["side"])
            if k not in seen:
                seen.add(k)
                out.append(x)
        return out

    V = defaultdict(list)
    for x in g:
        V[x["variant"]].append(x)

    if PART == "tick":
        hd = [x for x in V["lead60"] if x["board"] == "same"]
        _ = hd
        print("\n" + "=" * 110 + "\nITEM 1 - THE HEADLINE (lead60 + Board same side, spreads): every bet")
        line(hd, "all", full=True)
        for lg in fr.LEAGUES:
            line([x for x in hd if x["league"] == lg], f"  {lg}", full=True)
        print("  duplicate exposure: one bet per game and direction")
        line(dedupe(hd), "deduped", full=True)
        per_game = Counter((x["fixture"], x["side"]) for x in hd)
        print(f"  bets per game-direction: {dict(sorted(Counter(per_game.values()).items()))}")

        print("\nITEMS 2-3 - SIGNAL ISOLATION, same games, spreads, Hard Rock read and priced 60 s after the move")
        print("  (both halves shown: ROI per play / venue-adjusted economic CLV)")
        for lab, xs in (("1 baseline: move + stale HR", V["base60"]),
                        ("2 baseline + exchange lead", V["lead60"]),
                        ("3 baseline + Board", [x for x in V["base60"] if x["board"] == "same"]),
                        ("4 all three (headline)", [x for x in V["lead60"] if x["board"] == "same"]),
                        ("  baseline, Board OTHER side", [x for x in V["base60"] if x["board"] == "other"]),
                        ("  baseline, no Board", [x for x in V["base60"] if x["board"] == "none"])):
            line(xs, lab, full=True)
            line(dedupe(xs), "    deduped", full=True)

        print("\nITEM 4 - EXECUTION DELAY (exchange lead + Board, spreads): Hard Rock read and priced D seconds after")
        for d in DELAYS:
            line([x for x in V[f"lead{d}"] if x["board"] == "same"], f"delay {d:3d}s", full=True)
        print("  same, without the Board condition")
        for d in DELAYS:
            line(V[f"lead{d}"], f"delay {d:3d}s, no Board filter")

        print("\nITEM 5 - IS THE EXCHANGE LEAD REAL? lead age = how long before the move the leading exchange's quote "
              "had last CHANGED")
        la = [x for x in hd if x.get("lead_age_s") is not None]
        if la:
            qs = sorted(x["lead_age_s"] for x in la)
            print(f"  lead age seconds: median {qs[len(qs) // 2]:.0f}, p10 {qs[len(qs) // 10]:.0f}, "
                  f"p90 {qs[9 * len(qs) // 10]:.0f}  (n {len(qs)})")
        for lo, hi, lab in ((0, 15, "changed < 15 s before (latency-risk zone)"), (15, 60, "15-60 s"),
                            (60, 600, "1-10 min"), (600, 1e12, "> 10 min (stale exchange quote)")):
            line([x for x in la if lo <= x["lead_age_s"] < hi], f"  {lab}")
        pa = sorted(x["pin_age_s"] for x in hd if x.get("pin_age_s") is not None)
        if pa:
            print(f"  Pinnacle's previous recorded change before the move: median {pa[len(pa) // 2]:.0f} s before")
        print("  by leading exchange")
        for v in lb.VEN:
            line([x for x in hd if x["leader"] == v], f"  led by {v}")

        print("\nITEM 6 - STALE / UNAVAILABLE HARD ROCK PRICES: Hard Rock quote age at the bet (last recorded change)")
        ha = [x for x in hd if x.get("hr_age_s") is not None]
        if ha:
            qs = sorted(x["hr_age_s"] for x in ha)
            print(f"  HR quote age at bet: median {qs[len(qs) // 2] / 60:.1f} min, p90 {qs[9 * len(qs) // 10] / 60:.1f} min")
        for lo, hi, lab in ((0, 300, "HR changed < 5 min before bet"), (300, 3600, "5-60 min"),
                            (3600, 6 * 3600, "1-6 h"), (6 * 3600, 1e12, "> 6 h (possibly stale/unavailable)")):
            line([x for x in ha if lo <= x["hr_age_s"] < hi], f"  {lab}")
        print("  timestamps used (code audit): trigger, move end and Hard Rock price all at or before the bet time; Board "
              "alert at or before the move; fair at bet = Pinnacle at the bet time; close = Pinnacle 1 min before start "
              "(economic CLV only); grading = final score only.")
    elif PART == "nhlpl":
        print("\n" + "=" * 110 + "\nNHL: Board money + Pinnacle move plays on the MONEYLINE vs the SAME team's Hard Rock PUCK LINE")
        ml = [x for x in V["path60"] if x["league"] == "NHL" and x["market"] == "moneyline" and x["board"] == "same"]
        line(ml, "moneyline (the play as tested)", full=True)
        keys = {(x["fixture"], x["side"]) for x in ml}
        for ln in ("-1.5", "+1.5"):
            xs = [x for x in V.get(f"nhl_pl{ln}", []) if (x["fixture"], x["side"]) in keys]   # board tag is the ML play's
            line(xs, f"same team, puck line {ln}", full=True)
        fav = [x for x in ml if x["entry_dec_after_fee"] < 2.0]
        dog = [x for x in ml if x["entry_dec_after_fee"] >= 2.0]
        line(fav, "  moneyline plays on the favorite")
        line(dog, "  moneyline plays on the underdog")
        print("  (puck line rows exist only where Hard Rock posted that line at the bet moment)")
    elif PART == "pathbreak":
        bs = [x for x in V["path60"] if x["board"] == "same"]
        print("\n" + "=" * 110 + "\n1-MINUTE WATCHER, Board money SAME side, pre-game, Hard Rock - by league and market")
        print("each cut twice: every bet, then ONE bet per game-direction (alt lines and repeat triggers removed)")
        for m_ in (None, "spreads", "totals", "moneyline"):
            for lg in (None,) + tuple(fr.LEAGUES):
                xs = [x for x in bs if (m_ is None or x["market"] == m_) and (lg is None or x["league"] == lg)]
                if not xs:
                    continue
                lab = f"{lg or 'ALL'} {m_ or 'all markets'}"
                line(xs, lab, full=True)
                line(dedupe(xs), f"  {lab}, one per game-dir", full=True)
        print("\nTOTALS by side")
        for sd in ("Over", "Under"):
            xs = [x for x in bs if x["market"] == "totals" and x["side"] == sd]
            line(xs, f"totals {sd}", full=True)
            line(dedupe(xs), f"  totals {sd}, one per game-dir", full=True)
        # Dec 7 (Peter: "do you think we make it alert price or better?"): BM1's frozen population - totals in NBA, NFL,
        # NHL and NHL moneylines, Board same side, one per game-direction - split by Hard Rock's after-fee price against
        # Pinnacle's no-vig fair AT THE BET (edge_at_bet = fair prob x HR net decimal - 1). The pilot pushes only edge
        # >= 0 ("fair or better"); the +24.5% basis was graded at Hard Rock's price whatever the edge.
        bm = dedupe([x for x in bs if (x["market"] == "totals" and x["league"] in ("NBA", "NFL", "NHL"))
                     or (x["market"] == "moneyline" and x["league"] == "NHL")])
        print("\nBM1 POPULATION by Hard Rock price vs Pinnacle fair at the bet (one per game-dir)")
        line(bm, "BM1 all", full=True)
        have = [x for x in bm if x.get("edge_at_bet") is not None]
        print(f"  with fair at the bet: {len(have)} of {len(bm)}")
        line([x for x in have if x["edge_at_bet"] >= 0], "HR at fair or better (edge >= 0)", full=True)
        line([x for x in have if x["edge_at_bet"] < 0], "HR below fair (edge < 0)", full=True)
        for lo, hi in ((-99, -4), (-4, -2), (-2, 0), (0, 2), (2, 99)):
            line([x for x in have if lo <= x["edge_at_bet"] < hi], f"  edge {lo:+d}..{hi:+d}%")
        for m_ in ("totals", "moneyline"):
            line([x for x in have if x["market"] == m_ and x["edge_at_bet"] >= 0], f"{m_}: at fair or better")
            line([x for x in have if x["market"] == m_ and x["edge_at_bet"] < 0], f"{m_}: below fair")
        print("\nBoard OTHER side and no Board, for contrast (one per game-dir)")
        for lab, b_ in (("OTHER", "other"), ("none", "none")):
            for m_ in ("spreads", "totals", "moneyline"):
                line(dedupe([x for x in V["path60"] if x["board"] == b_ and x["market"] == m_]), f"Board {lab}, {m_}")
    elif PART == "bm1gate":
        bm1g_report(V, dedupe)
    elif PART == "mlspread":
        ml = [x for x in V["path60"] if x["board"] == "same" and x["market"] == "moneyline"]
        sp = [x for x in V["path60_ml2spr"] if x["board"] == "same"]
        have = {x["pair"] for x in sp}
        mlp = [x for x in ml if (x["fixture"], x["mid"], x["side"]) in have]
        print("\n" + "=" * 110 + "\nML-TRIGGERED PLAYS taken at Hard Rock's MAIN SPREAD (same team, same moment) vs taken as ML")
        print(f"  ML-triggered Board-same plays graded {len(ml)}; with a graded HR main spread at the bet time {len(sp)}")
        print(f"  HR spread line taken: {dict(sorted(Counter(x['line'] for x in sp).items()))}")
        for lg in (None,) + tuple(fr.LEAGUES):
            a_ = [x for x in mlp if lg is None or x["league"] == lg]
            b_ = [x for x in sp if lg is None or x["league"] == lg]
            if not a_ and not b_:
                continue
            lab = lg or "ALL"
            line(dedupe(a_), f"{lab} as MONEYLINE (identical plays), one per game-dir", full=True)
            line(dedupe(b_), f"{lab} as HR SPREAD, one per game-dir", full=True)
        line(dedupe(ml), "ALL as MONEYLINE, full ML population (reference)", full=True)
        fav = [x for x in sp if x["line"] is not None and x["line"] < 0]
        dog = [x for x in sp if x["line"] is not None and x["line"] > 0]
        line(dedupe(fav), "HR SPREAD, trigger on the favourite (laying)", full=True)
        line(dedupe(dog), "HR SPREAD, trigger on the underdog (getting)", full=True)
    else:
        print("\n" + "=" * 110 + "\nITEMS 3-4 - SNAPSHOT VERSIONS (spreads, same games); Board split on each")
        for name in [n for n, _ in variants()]:
            xs = V[name]
            print(f"  -- {name}")
            line(xs, "all", full=True)
            line([x for x in xs if x["board"] == "same"], "Board SAME side", full=True)
            line(dedupe([x for x in xs if x["board"] == "same"]), "Board SAME side, deduped", full=True)
            line([x for x in xs if x["board"] == "other"], "Board OTHER side")
            # Dec 5: snapshot mode is pre-game only; tick mode can trigger on a move that completes AFTER the start.
            # In-play, Hard Rock suspends markets on scoring plays, so a "stale" in-play Hard Rock price may not exist.
            bs = [x for x in xs if x["board"] == "same"]
            line([x for x in bs if x["move_utc"] < x["start_utc"]], "Board SAME, move done BEFORE start", full=True)
            line([x for x in bs if x["move_utc"] >= x["start_utc"]], "Board SAME, move done AFTER start (in-play)", full=True)
            line([x for x in xs if x["move_utc"] < x["start_utc"]], "all, pre-game only", full=True)
            if PART == "pathall":
                for m_ in ("spreads", "totals", "moneyline"):
                    line([x for x in bs if x["market"] == m_], f"Board SAME, {m_}", full=True)
        print("  ITEM 7 = prod* rows: real poll gaps " + PROD_GAPS + " min, 9:00-24:00 ET, price D s after the poll")

FWD_FROM = "2026-12-06T05:53"       # the pilot's frozen terms (Dec 6 00:53 ET): flags after this are the forward cohort


def bm1g_execute(cands, pick):
    """Apply the shared execution guards in flag order: conflict (the other side of a market already played) and the
    10-a-day ET cap. cands: deduped BM1 rows; pick(row) -> fill dict or None. Returns (plays, cap_blocked, conflicts)."""
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    plays, per_day, sides, capped, confl = [], Counter(), {}, 0, 0
    for r in sorted(cands, key=lambda z: z["g"]["flag_utc"]):
        f = pick(r)
        if not f:
            continue
        mk = (r["fixture"], r["market"])
        if mk in sides and sides[mk] != r["side"]:
            confl += 1
            continue
        day = cl.tp(r["g"]["flag_utc"]).astimezone(et).date()
        if per_day[day] >= 10:
            capped += 1
            continue
        per_day[day] += 1
        sides[mk] = r["side"]
        plays.append(dict(r, fill=f))
    return plays, capped, confl


def bm1g_line(label, ps, denom=None):
    if not ps:
        print(f"  {label:40s} n    0")
        return
    u = [bm1g_units(x["result"], x["fill"]["net"]) for x in ps]
    net, risk = sum(a for a, _ in u), sum(b for _, b in u)
    roi = net / risk if risk else 0.0
    n = len(ps)
    rk = [b for _, b in u]
    se = (st.stdev([a - roi * b for a, b in u]) / (st.mean(rk) * n ** .5)) if n > 1 else float("nan")
    w = sum(1 for x in ps if x["result"] == "W")
    lo = sum(1 for x in ps if x["result"] == "L")
    pu = n - w - lo
    cv = [100 * (x["close_fair"] * x["fill"]["net"] - 1) for x in ps if x.get("close_fair") is not None]
    cse = st.stdev(cv) / len(cv) ** .5 if len(cv) > 1 else float("nan")
    fill = f" fill {100 * n / denom:5.1f}% of {denom}" if denom else ""
    print(f"  {label:40s} n {n:4d} games {len({x['fixture'] for x in ps}):4d}{fill}  {w}-{lo}-{pu} "
          f"win {100 * w / (w + lo) if w + lo else 0:4.1f}%  net {net:+6.2f}u on {risk:6.2f}u risked  "
          f"ROI {100 * roi:+5.1f}% [{100 * (roi - 1.96 * se):+.1f},{100 * (roi + 1.96 * se):+.1f}]  "
          + (f"economic CLV {st.mean(cv):+.2f}% (se {cse:.2f}) beat close {100 * sum(1 for c in cv if c > 0) / len(cv):4.1f}% "
             f"on {len(cv)} observed, {n - len(cv)} excluded" if cv else f"economic CLV n/a, {n} excluded"))


def bm1g_block(name, ps, denom):
    print(f"\n-- RULE {name}")
    bm1g_line("all", ps, denom)
    if len(ps) >= 2:
        srt = sorted(ps, key=lambda z: z["g"]["flag_utc"])
        h = len(srt) // 2
        bm1g_line(f"1st half (flags to {srt[h - 1]['g']['flag_utc'][:10]})", srt[:h])
        bm1g_line(f"2nd half (flags from {srt[h]['g']['flag_utc'][:10]})", srt[h:])
    for lg, m_ in (("NBA", "totals"), ("NFL", "totals"), ("NHL", "totals"), ("NHL", "moneyline")):
        bm1g_line(f"{lg} {m_}", [x for x in ps if x["league"] == lg and x["market"] == m_])
    # Dec 7 (Peter: "is there a reason not to play those"): the last hour before the start, apart
    bm1g_line("60+ min before the start", [x for x in ps if (x["g"].get("lead_min") or 0) >= 60])
    bm1g_line("5-60 min before the start", [x for x in ps if 5 <= (x["g"].get("lead_min") or 0) < 60])
    bm1g_line("all totals", [x for x in ps if x["market"] == "totals"])
    bm1g_line("all moneylines", [x for x in ps if x["market"] == "moneyline"])
    bm1g_line("research cohort (before Dec 6 pilot)", [x for x in ps if x["g"]["flag_utc"] < FWD_FROM])
    bm1g_line("forward cohort (pilot period)", [x for x in ps if x["g"]["flag_utc"] >= FWD_FROM])
    print(f"  taker fills {len(ps)} | bid fills: UNAVAILABLE (the history keeps quotes, not trades)")
    print(f"  fill venues: {dict(Counter(x['fill']['venue'] for x in ps).most_common())}")


def bm1g_report(V, dedupe):
    bs = [x for x in V["path60"] if x["board"] == "same"]
    bm = dedupe([x for x in bs if x.get("g")])
    print("\n" + "=" * 110 + "\nBM1 PRICE-GATE BACKTEST, PRE-REGISTERED (Muse for Peter, Dec 7): A alert price | B Pinnacle "
          "fair | C = A not B")
    print("signals: the 1-minute watcher (path60), Board money same side, pre-game, NBA/NFL/NHL totals + NHL moneylines, "
          "one per game-direction - the research basis's own population, identical for every rule")
    zc = Counter(x["g"]["zone"] for x in bm)
    print(f"  BM1 flags {len(bm)} ({len({x['fixture'] for x in bm})} games): >=5 min out (the live rules apply) "
          f"{zc['take']}, <5 min {zc['late']}")
    tk = [x for x in bm if x["g"]["zone"] == "take"]
    print(f"  of the {len(tk)} take-zone flags: Pinnacle fair at the flag {sum(1 for x in tk if x['g']['fair_dec'])}, "
          f"a bot-book quote at the flag (within -130 on totals) {sum(1 for x in tk if x['g']['A'])}")
    print(f"  forward cohort: {sum(1 for x in bm if x['g']['flag_utc'] >= FWD_FROM)} flags after {FWD_FROM}Z "
          f"(the live log has 5 BM1 flags since Dec 6; history may not hold their bot-book quotes)")
    denom = len(tk)
    A, ca, fa = bm1g_execute(tk, lambda r: r["g"]["A"])
    B, cb, fb = bm1g_execute(tk, lambda r: r["g"]["B"])
    bkeys = {(x["fixture"], x["side"]) for x in B}
    C = [x for x in A if (x["fixture"], x["side"]) not in bkeys]
    print(f"  guards: daily cap blocked A {ca}, B {cb}; conflict blocked A {fa}, B {fb}. Fill % = fills / {denom} "
          f"take-zone flags (the guard-passed flags the taker rules can act on)")
    print(f"  A: best bot-book quote at the flag BELOW the Hard Rock alert price (not an A fill): "
          f"{sum(1 for x in tk if x['g'].get('A_below_alert'))} of {len(tk)}")
    bm1g_block("A - alert price or better (best bot book at the flag, at or above Hard Rock's alert price)", A, denom)
    bm1g_block("B - Pinnacle fair or better, taker within 15 min", B, denom)
    dl = sorted(x["fill"]["delay_s"] for x in B)
    if dl:
        print(f"  B taker delay after the flag: at the flag {sum(1 for d in dl if d == 0)}, later {sum(1 for d in dl if d > 0)}"
              f" (median of later {st.median([d for d in dl if d > 0]) / 60 if any(d > 0 for d in dl) else 0:.1f} min)")
    bmiss = [x for x in bm if x["g"]["zone"] != "late" and not x["g"]["B"]]
    print(f"  B misses that a Novig bid at fair could have rested on: {sum(1 for x in bmiss if x['g']['bid_ok'])} of "
          f"{len(bmiss)} (fills UNAVAILABLE)")
    # Dec 7 (Peter: "separate immediately available prices from later bid fills"; "do not assume a Novig bid was filled
    # because the market touched our price"). The live bot decides ONCE at the flag and then only BIDS on Novig, so B's
    # later takes are hypothetical: on Novig a resting bid at fair might have caught them, elsewhere the bot would not.
    B_now = [x for x in B if x["fill"]["delay_s"] == 0]
    B_nov = [x for x in B if x["fill"]["delay_s"] > 0 and x["fill"]["venue"] == "novig.us"]
    B_oth = [x for x in B if x["fill"]["delay_s"] > 0 and x["fill"]["venue"] != "novig.us"]
    bm1g_block("B1 - fair or better AT THE FLAG (what the live bot can take)", B_now, denom)
    bm1g_block("B2 - fair reached LATER on Novig (hypothetical: only a resting bid at fair could catch it)", B_nov, denom)
    bm1g_block("B3 - fair reached LATER on another venue (the live bot would NOT take it)", B_oth, denom)
    bm1g_block("C - the incremental set: filled under A, NOT under B's taker", C, denom)
    ed = [x["g"]["edge_flag"] for x in C if x["g"].get("edge_flag") is not None]
    if ed:
        print(f"  C price vs Pinnacle fair at the flag: median {st.median(ed):+.2f}%, worst {min(ed):+.2f}% (n {len(ed)})")
    akeys = {(x["fixture"], x["side"]) for x in A}
    print(f"  B fills that A did not take (no bot quote at the flag, fair reached later): "
          f"{sum(1 for x in B if (x['fixture'], x['side']) not in akeys)}")
    ag = [x["g"]["a_age_min"] for x in A if x["g"].get("a_age_min") is not None]
    if ag:
        print(f"  A quote age at the flag (minutes since the price last changed): median {st.median(ag):.0f}, "
              f"> 60 min {sum(1 for a in ag if a > 60)} of {len(ag)} - a quote in the history is not proof of size")
    print("\nDECISION READ (registered): C judged on net units, ROI and economic CLV with its n. No gate change follows from this "
          "test alone - a live change needs Peter's explicit yes.")



if __name__ == "__main__":
    main()
