#!/usr/bin/env python3
"""TEST 1b - IS THE LEAD TRADEABLE?  (Dec 5, 2026; Peter: "Do it.")

lead_lag.py found the exchanges sitting on the side Pinnacle was about to move to 56-61% of the time, 15 seconds
before the move, in both halves of the era. That is a MEASUREMENT, not a bet. Two things have to be true before it is
an edge, and this file tests both:

  1. CAUSATION, not shared noise. A venue that simply sits near the true price will look like it "led" every time
     Pinnacle's own quote wobbles back toward truth. The REVERSE test below is the control: the same statistic with
     the roles swapped (did Pinnacle sit on the side the VENUE was about to move to?). If the reverse score is as
     high as the forward score, the 60% is mechanical and there is nothing here.
  2. MONEY. When an exchange leads and Hard Rock is still behind, bet Hard Rock at its stale number, at its real
     after-fee price, and grade it. Units/play is the answer; CLV against Pinnacle's own close is the cross-check.

THE RULES, fixed before looking (same bar as everything since Dec 4):
  * Trigger: at a Pinnacle move of >= PIN_MIN probability points inside 30 minutes, the venue was already on the
    move's side by >= LEAD_MIN_PTS points, read LEAD_S seconds before the move began.
  * Bet: Hard Rock, same market and number, taken FOLLOW_S seconds AFTER the move, and only if Hard Rock is still
    >= PIN_MIN points behind. Price is Hard Rock's own quote at that moment, after fees, taker.
  * One bet per game+market+side: the FIRST trigger only, as HR1 does. Without that one game contributes dozens of
    correlated rows and the sample lies.
  * Verdict: positive units in BOTH halves (pre/post Nov 12) at n >= 100 each, or it is noise.

Observed Pinnacle only - no half-point walking anywhere in this file.
Reads the replay's own history cache (free). Counts and units only.
"""
import bisect
import json
import os
import statistics as st
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import fair_replay as fr
import hist_cache as hc
import lead_lag as ll

PIN_MIN = float(os.environ.get("LB_PIN_MIN", "") or "1.5")
LEAD_S = float(os.environ.get("LB_LEAD_S", "") or "15")
FOLLOW_S = float(os.environ.get("LB_FOLLOW_S", "") or "60")
LEAD_MIN_PTS = float(os.environ.get("LB_LEAD_PTS", "") or "0.5")
# Dec 5 (Peter: "Can you do multiple test at a time"): TARGET picks WHERE we bet once an exchange has led a
# Pinnacle move. "hr" = Hard Rock behind the move (the original test, flat: -0.002 on 4,939). "exchange" = the
# best-priced OTHER exchange still behind the move, after its own taker fee - the follow-up the lead-lag control
# pointed at: a peer-set price can sit above fair where a book's posted price almost never does.
TARGET = (os.environ.get("LB_TARGET", "") or "hr").strip().lower()
WIN = timedelta(minutes=30)
# Dec 5 (Peter: "we need to make it live if its working"): the live monitor sees Pinnacle and Hard Rock every 5
# minutes, not every second. LB_SNAP_S > 0 replays ONLY what it can see: snapshots every LB_SNAP_S seconds, a move =
# Pinnacle's fair % now vs 30 minutes ago, NO exchange-lead condition (invisible at that resolution), the venue
# behind AT the snapshot, and the price taken LB_FOLLOW_S later (push, read, place by hand).
SNAP_S = float(os.environ.get("LB_SNAP_S", "") or "0")
# Dec 5 (found while verifying): tick mode declared a move at the LAST Pinnacle tick inside the 30-minute window, so it
# only fired on moves that had NOT reverted by the end of the window - knowledge not available at the bet time. The
# bet was placed 60 s after that tick, often minutes before the window closed. LB_CAUSAL=1 declares the move at the
# FIRST tick where it reaches PIN_MIN, which is all a live system can know. Snapshot mode was always causal.
CAUSAL = not os.environ.get("LB_LOOKAHEAD")      # causal by default since Dec 5; LB_LOOKAHEAD=1 reproduces the old runs
# Dec 5: SNAP_PATH = in snapshot mode, measure the move from its starting point (the 30-minute low or high), as the
# causal tick test does, instead of "now vs exactly 30 minutes ago" (which loses at every cadence).
SNAP_PATH = bool(os.environ.get("LB_SNAP_PATH"))
# Dec 5: tick mode let a move that STARTED before kickoff complete - and be bet - AFTER it. 70% of the +20.4% headline
# bets were in-play (+26.8%, n336) vs pre-game +5.6% (n145). In-play, Hard Rock suspends on scoring plays and the
# change-only history keeps the last pre-suspension price, so those "stale" prices were very likely not bettable;
# CLV against the pre-game close means nothing for them either. Default now: the bet must be placed before the start.
INPLAY = bool(os.environ.get("LB_INPLAY"))
# Dec 5 (VALUE LAB package): SNAP_LEAD = also require the exchange lead at snapshot resolution (some exchange already
# >= LEAD_MIN_PTS ahead of Pinnacle at the snapshot that opens the 30-minute window). SNAP_GAPS = real production
# cadence: minutes between the live monitor's successful odds polls (measured from its own feed_health history),
# drawn in order per game from a seeded generator; polls only 9:00-24:00 ET as the monitor does.
SNAP_LEAD = bool(os.environ.get("LB_SNAP_LEAD"))
SNAP_GAPS = [float(x) for x in (os.environ.get("LB_SNAP_GAPS", "") or "").split(",") if x.strip()]
# Dec 10 (Peter, priority 3: "Exchange-driven price movement research"; Dec 10 ruling: Novig/Kalshi/ProphetX moves
# researched as a separate PAPER-ONLY candidate). Every test above needs PINNACLE to move first. LB_EXFIRST asks the
# question none of them asked: when an EXCHANGE moves and Pinnacle has NOT followed yet, is the stale price still
# worth taking? Rules fixed before looking:
#   * Leader: Novig, ProphetX or Kalshi (Polymarket US excluded - its mapping/staleness artifacts are documented
#     above). Its own no-vig probability moves >= EX_MIN points inside 30 minutes, declared at the FIRST tick that
#     reaches it (causal).
#   * Pinnacle not yet following: at that tick Pinnacle has moved < PIN_STILL points toward the exchange move.
#   * Bet FOLLOW_S later, pre-game only, at the target's own after-fee taker price, only if the target has also moved
#     < PIN_STILL toward it. TARGET hr = Hard Rock; exchange = the best of the OTHER two leaders (no Polymarket US).
#   * One bet per game+market+side (first trigger). Graded units at that price; economic CLV vs Pinnacle's close.
#   * Splits reported, none chosen: consensus (another leader already >= 0.75 pts the same way), did Pinnacle follow
#     within 30 minutes (LOOK-AHEAD, labelled - it explains, it cannot trigger), board money, edge vs fair at bet time.
#   * Verdict: positive units in BOTH chronological halves at n >= 100 each, after fees. Otherwise noise.
EXFIRST = bool(os.environ.get("LB_EXFIRST"))
EX_MIN = float(os.environ.get("LB_EX_MIN", "") or "1.5")
EX_LEADERS = ("novig.us", "prophetx", "kalshi")
PIN_STILL = 0.5
VEN = [v for v in fr.VENUES if v != "hardrockbet"]
HR = "hardrockbet"
_MK = None


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("LB_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def game(fid, f, lg, h, mkmap, start):
    sid = fr.SID[lg]
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return [], []
    memo = {}

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    bets, rev = [], []
    books = {v: cl.book_markets(h, v) for v in VEN + [HR]}
    ctx = {}

    def emit(pick, later, d, side, oid, key, v, lead):
        net, tvenue, behind = pick
        qa2, qb2 = ser(pin, ctx['mid'], ctx['a']).at(start - timedelta(minutes=1)), ser(pin, ctx['mid'], ctx['b']).at(start - timedelta(minutes=1))
        cf = None
        if qa2 and qb2:
            i2, j2 = 1 / qa2[1], 1 / qb2[1]
            cf = i2 / (i2 + j2)
            if side in ("Under", "2"):
                cf = 1 - cf
        # Dec 5 (Peter: "We need to find hr stale fair value"): "behind the move" is NOT the same as "better
        # than fair". Hard Rock charges no commission - its vig is inside the price - so a lagging Hard Rock
        # number can still sit BELOW fair. Measure the edge against Pinnacle's own no-vig fair AT THE MOMENT
        # WE BET, at Hard Rock's exact number, observed only, and split the result by it.
        fair_now = ps.at(later[0] + timedelta(seconds=FOLLOW_S))
        edge_now = None
        if fair_now is not None:
            fp = fair_now / 100 if d > 0 else 1 - fair_now / 100
            edge_now = round(100 * (fp * net - 1), 2)
        ctx['done'].add(key)
        fline = (None if ctx['typ'] == "moneyline" or ctx['hcap'] is None
                 else (ctx['hcap'] if (ctx['typ'] == "totals" or side == "1") else -ctx['hcap']))
        bets.append({"fixture": fid, "mid": ctx["mid"], "oid": oid,   # ids: other_sports grades by settlement
                     "league": lg, "venue": tvenue, "leader": v, "market": ctx["typ"], "side": side,
                     "line": fline, "lead_pts": round(lead, 2), "behind_pts": round(behind, 2),
                     "entry_dec_after_fee": round(net, 4), "entry_am_after_fee": round(cl.dec_to_am(net)),
                     "close_fair": None if cf is None else round(cf, 4),
                     "clv_pct": None if cf is None else round(100 * (cf * net - 1), 2),
                     "edge_at_bet": edge_now,
                     "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(start),
                     "move_utc": cl.iso(later[0]), "trig_utc": cl.iso(ctx.get("t0") or later[0])})

    for mid, (s, typ, hcap, outs) in mkmap.items():
        # Dec 5 (Peter: "Is it open to all leagues we pay for"): moneylines were skipped, and in college basketball
        # Pinnacle and the exchanges rarely share a spread or total number - so NCAAB produced ZERO rows in every timing
        # test today. Moneylines have no number to disagree on. Included unless LB_NO_ML is set.
        if s != sid or (typ == "moneyline" and os.environ.get("LB_NO_ML")) or mid not in pin:
            continue
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if not a or not b:
            continue
        pp = ll.nv_series(pin, mid, outs, typ, ser)
        if len(pp) < 2:
            continue
        ps, pt = ll.S(pp), [x[0] for x in pp]
        vs = {}
        for v, bk in books.items():
            if bk and mid in bk:
                sr = ll.nv_series(bk, mid, outs, typ, ser)
                if sr:
                    vs[v] = ll.S(sr)
        hrb = books.get(HR)
        done = set()
        ctx.update(mid=mid, a=a, b=b, typ=typ, hcap=hcap, done=done)
        if EXFIRST:
            for v in EX_LEADERS:
                lv_ = vs.get(v)
                if not lv_ or len(lv_.p) < 2:
                    continue
                for i, (t, q) in enumerate(lv_.p):
                    if t >= start:
                        break
                    j = bisect.bisect_left(lv_.t, t + WIN)
                    mv = next((lv_.p[k] for k in range(i + 1, j) if abs(lv_.p[k][1] - q) >= EX_MIN), None)
                    if not mv:
                        continue
                    tm, qm = mv
                    tb = tm + timedelta(seconds=FOLLOW_S)
                    if tb >= start:
                        continue
                    d = qm - q
                    sg = 1 if d > 0 else -1
                    p0, pm = ps.at(t), ps.at(tm)
                    if p0 is None or pm is None or (pm - p0) * sg >= PIN_STILL:
                        continue                       # Pinnacle already following: that is the tests above
                    side = ("Over" if typ == "totals" else "1") if d > 0 else ("Under" if typ == "totals" else "2")
                    oid = (a if d > 0 else b)
                    key = (mid, side)
                    if key in done:
                        continue
                    peers = 0
                    for v2 in EX_LEADERS:
                        if v2 != v and v2 in vs:
                            a0, a1 = vs[v2].at(t), vs[v2].at(tm)
                            if a0 is not None and a1 is not None and (a1 - a0) * sg >= 0.75:
                                peers += 1
                    pick = None
                    for tv in ([HR] if TARGET == "hr" else [x for x in EX_LEADERS if x != v]):
                        if tv not in vs or not books.get(tv):
                            continue
                        b0, b1 = vs[tv].at(t), vs[tv].at(tb)
                        if b0 is None or b1 is None or (b1 - b0) * sg >= PIN_STILL:
                            continue                   # the target already moved: nothing stale to take
                        tp_ = ser(books[tv], mid, oid).at(tb)
                        if not tp_:
                            continue
                        nt = cs.net_dec(fr.VENUES[tv], tp_[1], maker=False, league=lg)
                        if pick is None or nt > pick[0]:
                            pick = (nt, tv, (qm - b1) * sg)
                    if pick is None:
                        continue
                    ctx["t0"] = t
                    emit(pick, (tm, qm), d, side, oid, key, v, abs(d))
                    p30 = ps.at(tm + WIN)
                    bets[-1].update(peers=peers, pin_moved_at_trigger=round((pm - p0) * sg, 2),
                                    pin_follow_30m=None if p30 is None else round((p30 - pm) * sg, 2))
            continue
        if SNAP_S > 0:
            t0 = max(pp[0][0], start - timedelta(hours=24))
            snaps = []
            if SNAP_GAPS:
                import random
                import zoneinfo
                et = zoneinfo.ZoneInfo("America/New_York")
                rg = random.Random(f"{fid}|{mid}")
                tt = t0 + timedelta(minutes=rg.uniform(0, max(SNAP_GAPS)))
                while tt < start:
                    if 9 <= tt.astimezone(et).hour:            # the monitor polls 9:00-24:00 ET only
                        snaps.append((tt, ps.at(tt)))
                    tt += timedelta(minutes=rg.choice(SNAP_GAPS))
            else:
                ts_ = (int(t0.timestamp() // SNAP_S) + 1) * SNAP_S
                while ts_ < start.timestamp():
                    tt = datetime.fromtimestamp(ts_, timezone.utc)
                    snaps.append((tt, ps.at(tt)))
                    ts_ += SNAP_S
            stimes = [x[0] for x in snaps]
            for k in range(1, len(snaps)):
                t, p = snaps[k]
                if SNAP_PATH:
                    # the move measured from where it STARTED: the lowest (or highest) snapshot in the last 30 minutes
                    win_ = [z for z in snaps[bisect.bisect_left(stimes, t - WIN):k] if z[1] is not None]
                    if p is None or not win_:
                        continue
                    lo_, hi_ = min(win_, key=lambda z: z[1]), max(win_, key=lambda z: z[1])
                    if max(p - lo_[1], hi_[1] - p) < PIN_MIN:
                        continue
                    t_open, p0 = lo_ if (p - lo_[1]) >= (hi_[1] - p) else hi_
                else:
                    j0 = bisect.bisect_right(stimes, t - WIN) - 1      # the latest snapshot at least 30 minutes back
                    if j0 < 0:
                        continue
                    t_open, p0 = snaps[j0]
                    if p is None or p0 is None or abs(p - p0) < PIN_MIN or (t - t_open) > WIN * 2:
                        continue
                d = p - p0
                ldr, lead_v = "snapshot", 0.0
                if SNAP_LEAD:
                    best = None
                    for v_, s_ in vs.items():
                        if v_ == HR:
                            continue
                        q_ = s_.at(t_open)
                        if q_ is not None and (q_ - p0) * (1 if d > 0 else -1) >= LEAD_MIN_PTS:
                            lv = (q_ - p0) * (1 if d > 0 else -1)
                            if best is None or lv > best[1]:
                                best = (v_, lv)
                    if best is None:
                        continue
                    ldr, lead_v = best
                ctx["t0"] = t_open
                side = ("Over" if typ == "totals" else "1") if d > 0 else ("Under" if typ == "totals" else "2")
                oid = (a if d > 0 else b)
                key = (mid, side)
                if key in done:
                    continue
                pick = None
                for tv in ([HR] if TARGET == "hr" else list(VEN)):
                    if tv not in vs or not books.get(tv):
                        continue
                    tq = vs[tv].at(t)                       # what the monitor sees at the snapshot
                    if tq is None:
                        continue
                    bh = (p - tq) * (1 if d > 0 else -1)
                    if bh < PIN_MIN:
                        continue
                    tp_ = ser(books[tv], mid, oid).at(t + timedelta(seconds=FOLLOW_S))   # the price we actually get
                    if not tp_:
                        continue
                    nt = cs.net_dec(fr.VENUES[tv], tp_[1], maker=False, league=lg)
                    if pick is None or nt > pick[0]:
                        pick = (nt, tv, bh)
                if pick is None:
                    continue
                emit(pick, (t, p), d, side, oid, key, ldr, lead_v)
            continue
        for i, (t, p) in enumerate(pp):
            if t >= start:
                break
            j = bisect.bisect_left(pt, t + WIN)
            if CAUSAL:
                # the FIRST tick inside the window where the move reaches PIN_MIN - known at that moment
                later = next((pp[k] for k in range(i + 1, j) if abs(pp[k][1] - p) >= PIN_MIN), None)
            else:
                # ORIGINAL (look-ahead): the LAST tick in the 30-minute window. Declaring the move at that tick
                # uses the knowledge that Pinnacle did not tick again (or revert) before the window closed.
                later = pp[j - 1] if j and pp[j - 1][0] > t else None
            if not later:
                continue
            if not INPLAY and later[0] + timedelta(seconds=FOLLOW_S) >= start:
                continue
            d = later[1] - p
            if abs(d) < PIN_MIN:
                continue
            # REVERSE CONTROL: was Pinnacle itself already on the side the venue moved to? Same shape, roles swapped.
            for v, s_ in vs.items():
                if v == HR:
                    continue
                v0, v1 = s_.at(t), s_.at(later[0])
                if v0 is None or v1 is None or abs(v1 - v0) < PIN_MIN:
                    continue
                pq = ps.at(t - timedelta(seconds=LEAD_S))
                if pq is not None:
                    rev.append((v, (pq - v0) * (1 if (v1 - v0) > 0 else -1)))
            for v, s_ in vs.items():
                if v == HR:
                    continue
                q = s_.at(t - timedelta(seconds=LEAD_S))
                if q is None:
                    continue
                lead = (q - p) * (1 if d > 0 else -1)
                if lead < LEAD_MIN_PTS:
                    continue
                # Hard Rock, after the move: still behind, on the side Pinnacle moved to?
                side = ("Over" if typ == "totals" else "1") if d > 0 else ("Under" if typ == "totals" else "2")
                oid = (a if d > 0 else b)
                key = (mid, side)
                if key in done:            # first trigger only, as HR1 does
                    continue
                tgts = [HR] if TARGET == "hr" else [x for x in VEN if x != v]
                pick = None                # (net, venue, behind)
                for tv in tgts:
                    if tv not in vs or not books.get(tv):
                        continue
                    tq = vs[tv].at(later[0] + timedelta(seconds=FOLLOW_S))
                    if tq is None:
                        continue
                    bh = (later[1] - tq) * (1 if d > 0 else -1)
                    if bh < PIN_MIN:
                        continue
                    tp_ = ser(books[tv], mid, oid).at(later[0] + timedelta(seconds=FOLLOW_S))
                    if not tp_:
                        continue
                    nt = cs.net_dec(fr.VENUES[tv], tp_[1], maker=False, league=lg)
                    if pick is None or nt > pick[0]:
                        pick = (nt, tv, bh)
                if pick is None:
                    continue
                ctx["t0"] = t
                emit(pick, later, d, side, oid, key, v, lead)
    return bets, rev


def _one(item):
    """(bets, reverse rows, tag). Dec 5: NCAAB gave ZERO rows in every test although the replay downloaded 291 of its
    300 games - the tag says at which step each game drops out, per league, instead of guessing."""
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return [], [], "no Pinnacle file in cache"
        h = hc.get_hist(fid, ["pinnacle"] + VEN + [HR], s)
        if isinstance(h, dict) and h.get("_error"):
            return [], [], "history error"
        pin = cl.book_markets(h, "pinnacle") or {}
        sid = fr.SID[f["lg"]]
        mine = [m for m, v in _MK.items() if v[0] == sid and m in pin]
        if not mine:
            return [], [], "Pinnacle has no market from the map"
        if not any(m in (cl.book_markets(h, v) or {}) for v in VEN + [HR] for m in mine):
            return [], [], "no venue shares a market with Pinnacle"
        b, r = game(fid, f, f["lg"], h, _MK, s)
        return b, r, ("trigger" if b else "shared market, no trigger")
    except Exception as e:
        return [], [], f"error {type(e).__name__}"


def main():
    mk = json.load(open(cl.MKFILE))["m"]
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    # Dec 5: what the restored cache actually holds, per league (file checks only, no download)
    for lg in fr.LEAGUES:
        xs = [(cl.tp(f["start"]), fid) for _s, fid, f in todo if f.get("lg") == lg]
        hit = [t for t, fid in xs if hc.have(fid, "pinnacle")]
        print(f"cache: {lg:6s} Pinnacle files for {len(hit)} of {len(xs)} finished games"
              + (f", dates {min(hit):%b %d} - {max(hit):%b %d}" if hit else "")
              + (f"; newest game {max(t for t, _ in xs):%b %d}" if xs else ""))
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    # Dec 5: this file reads the cache only, so "newest N" must mean the newest N games the cache HOLDS. Picking the
    # newest N finished games picked NCAAB's Dec 3-5 games while its 300 cached games were Nov 30 - Dec 3: 0 rows.
    todo = [x for x in todo if hc.have(x[1], "pinnacle")]
    if per > 0:
        keep = []
        for lg in fr.LEAGUES:
            keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:per]
        todo = sorted(keep, key=lambda x: x[0])
    print(f"TARGET = {TARGET} ({'Hard Rock' if TARGET == 'hr' else 'best lagging exchange, after its fee'})")
    if SNAP_S > 0:
        print(f"SNAPSHOT MODE (what the live monitor can see): every {SNAP_S:g}s, move = Pinnacle fair now vs 30 min ago "
              f">= {PIN_MIN} pts, venue >= {PIN_MIN} pts behind at the snapshot, price taken {FOLLOW_S:g}s later, no lead rule")
    print(f"lead-bet: {len(todo)} games | trigger: venue >= {LEAD_MIN_PTS} pts ahead {LEAD_S:g}s before a "
          f">= {PIN_MIN} pt Pinnacle move | bet Hard Rock {FOLLOW_S:g}s after, still >= {PIN_MIN} pts behind",
          flush=True)
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    bets, rev, done, pending, width = [], [], 0, list(todo), max(1, min(3, os.cpu_count() or 2))
    tags = {}
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(mk,))
        futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
        left = [] if width > 1 else pending[1:]
        for fu in as_completed(futs):
            try:
                bb, rr, tg = fu.result()
                k = (futs[fu][2].get("lg"), tg)
                tags[k] = tags.get(k, 0) + 1
            except Exception:
                if width > 1:
                    left.append(futs[fu])
                continue
            bets += bb
            rev += rr
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {len(bets)} triggers", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            print(f"  worker pool broke; {len(left)} games re-run with {max(1, width // 2)} worker(s)", flush=True)
            width = max(1, width // 2)
        pending = left

    print("\nWHERE EACH GAME STOPS, per league (counts)")
    for lg in fr.LEAGUES:
        print(f"  {lg:6s} " + ", ".join(f"{t}: {n}" for (l_, t), n in sorted(tags.items()) if l_ == lg))
    print("\nREVERSE CONTROL - did Pinnacle sit on the side the VENUE was about to move to?")
    print("  (if this is as high as the forward lead, the 60% was shared noise, not information)")
    for v in VEN:
        xs = [x for _v, x in rev if _v == v]
        if len(xs) >= 100:
            m, se = st.mean(xs), st.stdev(xs) / len(xs) ** .5
            print(f"  {v:14s} n {len(xs):6d}  Pinnacle ahead by {m:+.2f} pts [{m - 1.96 * se:+.2f},{m + 1.96 * se:+.2f}]  "
                  f"right side {100 * sum(1 for x in xs if x > 0) / len(xs):.1f}%")
        else:
            print(f"  {v:14s} n {len(xs):6d} - too few")

    for r in bets:
        r["result"] = fr.settle(r)
    g = [r for r in bets if r.get("result") in ("W", "L", "P")]
    print(f"\ntriggers: {len(bets)}, graded: {len(g)}")
    if not g:
        return
    mid = sorted(x["start_utc"] for x in g)[len(g) // 2]

    def U(xs):
        return [(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in xs]

    def line(xs, label):
        if len(xs) < 30:
            print(f"  {label:26s} n {len(xs):5d} - too few")
            return
        u = U(xs)
        m, se = st.mean(u), st.stdev(u) / len(u) ** .5
        cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
        A, B = [x for x in xs if x["start_utc"] < mid], [x for x in xs if x["start_utc"] >= mid]
        tag = ""
        if len(A) >= 100 and len(B) >= 100:
            ua, ub = st.mean(U(A)), st.mean(U(B))
            tag = f"  halves {ua:+.3f} / {ub:+.3f}" + ("   <= POSITIVE IN BOTH" if ua > 0 and ub > 0 else "")
        print(f"  {label:26s} n {len(xs):5d}  u/play {m:+.3f} [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}]  "
              f"total {sum(u):+.1f}u  economic CLV {st.mean(cv) if cv else float('nan'):+.2f}%{tag}{games_tag(xs, u)}")

    def games_tag(xs, u):
        # Dec 5 (Muse's verification item 1): one game can carry several bets (spread, total, ML, alt lines, both
        # move directions), and those results are correlated, so the per-bet CI above is too narrow. Print the
        # distinct-game count and a game-clustered CI beside it - the per-bet figures are left exactly as they were.
        tot, cnt = {}, {}
        for x, ui in zip(xs, u):
            k = x.get("fixture")
            tot[k], cnt[k] = tot.get(k, 0.0) + ui, cnt.get(k, 0) + 1
        G, n = len(tot), len(u)
        if G < 2:
            return f"  games {G}"
        m = sum(u) / n
        se = (sum((tot[k] - m * cnt[k]) ** 2 for k in tot) * G / (G - 1)) ** .5 / n
        return f"  games {G} (clustered [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}])"

    if EXFIRST:
        print(f"\nEXCHANGE MOVES FIRST, PINNACLE NOT YET: leader {'/'.join(EX_LEADERS)} >= {EX_MIN} pts in 30 min, "
              f"Pinnacle < {PIN_STILL} pts toward it; bet " + ("Hard Rock" if TARGET == "hr" else "the best other leader")
              + f" {FOLLOW_S:g}s later if it has not moved either. Units after fees; halves split at {mid[:10]}")
        line(g, "all")
        print("  consensus (another leader >= 0.75 pts the same way at the trigger)")
        line([x for x in g if x.get("peers", 0) == 0], "   leader alone")
        line([x for x in g if x.get("peers", 0) >= 1], "   1+ other leader agrees")
        print("  did Pinnacle follow within 30 min (LOOK-AHEAD - explains the result, cannot be a trigger)")
        fl = [x for x in g if x.get("pin_follow_30m") is not None]
        line([x for x in fl if x["pin_follow_30m"] >= 1.0], "   Pinnacle followed >= 1 pt")
        line([x for x in fl if -1.0 < x["pin_follow_30m"] < 1.0], "   Pinnacle held")
        line([x for x in fl if x["pin_follow_30m"] <= -1.0], "   Pinnacle went the other way")
        if fl:
            print(f"   share of triggers Pinnacle followed >= 1 pt: {100 * sum(1 for x in fl if x['pin_follow_30m'] >= 1) / len(fl):.1f}%"
                  f" (n {len(fl)})")
        print("  size of the exchange move")
        for lo, hi in ((1.5, 3), (3, 5), (5, 1e9)):
            line([x for x in g if lo <= x["lead_pts"] < hi], f"   move {lo}-{hi if hi < 1e9 else '+'} pts")
        print("  hours before start at the bet")
        for lo, hi in ((0, 1), (1, 4), (4, 12), (12, 1e9)):
            line([x for x in g if lo <= (cl.tp(x["start_utc"]) - cl.tp(x["move_utc"])).total_seconds() / 3600 < hi],
                 f"   {lo}-{hi if hi < 1e9 else '+'}h")
    print("\nBETTING " + ("HARD ROCK" if TARGET == "hr" else "THE BEST LAGGING EXCHANGE") + " BEHIND THE MOVE")
    line(g, "all")
    if TARGET != "hr":
        print("\nBY THE EXCHANGE WE BET")
        for tv in VEN:
            line([x for x in g if x["venue"] == tv], f"bet {tv}")
    print("\nBY LEADING VENUE")
    for v in VEN:
        line([x for x in g if x["leader"] == v], v)
    print("\nBY LEAGUE")
    for lg in fr.LEAGUES:
        line([x for x in g if x["league"] == lg], lg)
    print("\nBY MARKET")
    for m_ in ("spreads", "totals", "moneyline"):
        line([x for x in g if x["market"] == m_], m_)
    # Dec 5: the 5+ bucket is the finding in both target modes, so show WHERE it comes from. Polymarket US rows are
    # suspect (the arb scan found its outcome mapping or staleness manufacturing gaps), so it is also shown without it.
    big = [x for x in g if x["behind_pts"] >= 5]
    print("\n5+ POINTS BEHIND - by venue bet, and with Polymarket US excluded")
    for tv in sorted({x["venue"] for x in big}):
        line([x for x in big if x["venue"] == tv], f"5+ behind, bet {tv}")
    line([x for x in big if x["venue"] != "polymarket.us"], "5+ behind, NO Polymarket US")
    for lg_ in fr.LEAGUES:
        line([x for x in big if x["league"] == lg_ and x["venue"] != "polymarket.us"], f"5+ no PMUS, {lg_}")
    print("\nBY HOW FAR HARD ROCK WAS BEHIND" if TARGET == "hr" else "\nBY HOW FAR THE EXCHANGE WAS BEHIND")
    for lo, hi in ((1.5, 3), (3, 5), (5, 1e9)):
        line([x for x in g if lo <= x["behind_pts"] < hi], f"{lo}-{hi if hi < 1e9 else '+'} pts")
    print("\nBY " + ("HARD ROCK'S" if TARGET == "hr" else "THE BET VENUE'S") + " EDGE vs PINNACLE FAIR AT THE MOMENT WE BET  (the stale-value question)")
    have = [x for x in g if x.get("edge_at_bet") is not None]
    print(f"  rows with a fair at bet time: {len(have)} of {len(g)}")
    for lo, hi in ((-99, -2), (-2, -1), (-1, 0), (0, 1), (1, 2), (2, 3), (3, 1e9)):
        line([x for x in have if lo <= x["edge_at_bet"] < hi],
             f"{lo if lo > -99 else '<'}{'' if lo > -99 else '-2'}..{hi if hi < 1e9 else '+'}%")
    # Dec 5: the exchange run showed 3%+ at +0.136 (n1113) with Polymarket US inside it - the venue whose 5+ bucket was
    # an artifact (+0.342, CLV +22.8%). Split it out before anyone trusts the 3%+ line.
    e3 = [x for x in have if x["edge_at_bet"] >= 3]
    for v in sorted({x["venue"] for x in e3}):
        line([x for x in e3 if x["venue"] == v], f"3%+ bet {v}")
    line([x for x in e3 if x["venue"] != "polymarket.us"], "3%+ NO Polymarket US")
    for lg in fr.LEAGUES:
        line([x for x in e3 if x["venue"] != "polymarket.us" and x["league"] == lg], f"3%+ no PMUS, {lg}")
    for m_ in ("spreads", "totals", "moneyline"):
        line([x for x in e3 if x["venue"] != "polymarket.us" and x["market"] == m_], f"3%+ no PMUS, {m_}")
    # Dec 5 (Peter: "We need to find something with Bets board"): did board money hit the SAME side before the Pinnacle
    # move that triggered the bet? Board alerts up to 24 h before the move, matched to the fixture and mapped to team 1/2.
    try:
        import respected as rm
        bidx, bst = rm.board_index()
        print(f"\nBETS BOARD BEFORE THE MOVE (board alerts: {dict(bst)})")

        def board(x, same):
            sd = str(x["side"]).upper()
            if not same:
                sd = {"1": "2", "2": "1", "OVER": "UNDER", "UNDER": "OVER"}.get(sd)
            t1 = cl.tp(x.get("move_utc"))
            ts = bidx.get((x["fixture"], x["market"], sd)) or []
            return bool(t1) and any(t1 - timedelta(hours=24) <= t <= t1 for t in ts)

        covered = {k[0] for k in bidx}
        inb = [x for x in g if x["fixture"] in covered]
        print(f"  bets on games the board covered: {len(inb)} of {len(g)}")
        for lab_, xs in (("all bets", inb), ("3%+ edge", [x for x in inb if (x.get("edge_at_bet") or -99) >= 3])):
            if TARGET != "hr":
                xs = [x for x in xs if x["venue"] != "polymarket.us"]
            same = [x for x in xs if board(x, True)]
            opp = [x for x in xs if board(x, False) and not board(x, True)]
            none_ = [x for x in xs if not board(x, True) and not board(x, False)]
            line(same, f"{lab_}: board money SAME side")
            line(opp, f"{lab_}: board money OTHER side")
            line(none_, f"{lab_}: no board money")
            if lab_ != "all bets":
                continue
            # Dec 5: the SAME-side bucket broken down, to write the rule (task #35)
            print("  board SAME side - breakdown")
            for lg in fr.LEAGUES:
                line([x for x in same if x["league"] == lg], f"   {lg}")
            for m_ in ("spreads", "totals", "moneyline"):
                line([x for x in same if x["market"] == m_], f"   {m_}")
            if TARGET != "hr":
                for v in VEN:
                    line([x for x in same if x["venue"] == v], f"   bet {v}")

            def gap(x):
                t1 = cl.tp(x.get("move_utc"))
                sd = str(x["side"]).upper()
                ts = [t for t in bidx.get((x["fixture"], x["market"], sd)) or [] if t <= t1]
                return (t1 - max(ts)).total_seconds() / 60 if ts and t1 else None
            for lo, hi in ((0, 30), (30, 120), (120, 360), (360, 1440)):
                line([x for x in same if gap(x) is not None and lo <= gap(x) < hi], f"   board {lo}-{hi} min before move")
            for lo, hi in ((-99, 0), (0, 3), (3, 1e9)):
                line([x for x in same if x.get("edge_at_bet") is not None and lo <= x["edge_at_bet"] < hi],
                     f"   edge {lo if lo > -99 else '<'}..{hi if hi < 1e9 else '+'}%")
            for lo, hi in ((1.5, 3), (3, 5), (5, 1e9)):
                line([x for x in same if lo <= x["behind_pts"] < hi], f"   behind {lo}-{hi if hi < 1e9 else '+'} pts")
    except Exception as e:
        print(f"\nBETS BOARD BEFORE THE MOVE: failed ({type(e).__name__}: {str(e)[:120]})")
    print("\nBY HOW BIG THE LEAD WAS")
    for lo, hi in ((0.5, 1), (1, 2), (2, 1e9)):
        line([x for x in g if lo <= x["lead_pts"] < hi], f"lead {lo}-{hi if hi < 1e9 else '+'} pts")


if __name__ == "__main__":
    main()
