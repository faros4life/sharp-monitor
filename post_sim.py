#!/usr/bin/env python3
"""TEST 2 - DOES POSTING A BID AT FAIR BEAT TAKING THE PRICE?  (Dec 4, 2026; Peter: "we only can post novig with bot"
+ "and kalshi" - so this simulates NOVIG and KALSHI only, the two venues the bot can rest an order on.)

Every band in the Dec 4 replay lost about the fee and the spread. Taking a price pays the spread; posting a bid earns
it. The question is whether the fills a resting bid actually GETS are worth having, or whether only the bad ones fill -
adverse selection, which is how most posting strategies die.

THE SIMULATION, and its limits, stated plainly.
  * At each Pinnacle tick we compute Pinnacle's observed no-vig fair for a market the venue also quotes at the SAME
    number (observed only - no half-point conversion anywhere in this file).
  * We post a bid at fair + EDGE_PCT, i.e. a price better than fair for us, and leave it up for LIFE_MIN minutes.
  * A FILL is counted when the venue's own quote on that side later reaches our price or better inside that window:
    someone took the other side at our number. This is the optimistic read - a real exchange queue might not fill us -
    so the fill COUNT here is an upper bound and is labelled as such.
  * Fees: maker, through clv_std.net_dec(maker=True). Novig is free pre-game on both sides; Kalshi's maker schedule
    is the conservative 0.0175 x M coefficient already in the repo.
  * Graded W/L/P with the same ESPN settle the replay uses, so the units are comparable to the replay's tables.

ADVERSE SELECTION IS THE POINT. A posted bid fills when the market moves AGAINST it. The headline is therefore not
"did we fill" but units/play ON THE FILLS, and the Pinnacle fair at the game start is reported beside it: if our fills
systematically sit on the wrong side of the closing fair, posting is losing money slowly instead of fast.

Reads the replay's own history cache (free). Counts and units only; no stakes, no balances, no keys.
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

POST = ["novig.us", "kalshi"]                 # Peter, Dec 4: the bot can only post on these two
EDGE = [float(x) for x in (os.environ.get("PS_EDGES") or "0,0.5,1,2").split(",")]   # % better than fair
LIFE_MIN = float(os.environ.get("PS_LIFE_MIN", "") or "30")
MAX_GAMES = int(os.environ.get("PS_MAX", "") or "100000")
MIN_LEAD = timedelta(minutes=float(os.environ.get("PS_MIN_LEAD", "") or "30"))   # stop posting this close to start
_MK = None


def am_of(dec):
    return cl.dec_to_am(dec)


def game(fid, f, lg, h, mkmap, start):
    sid = fr.SID[lg]
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return []
    memo = {}

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    out = []
    for venue in POST:
        vb = cl.book_markets(h, venue)
        if not vb:
            continue
        for mid, (s, typ, hcap, outs) in mkmap.items():
            if s != sid or typ == "moneyline" or mid not in pin or mid not in vb:
                continue
            names = {v: k for k, v in outs.items()}
            a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
            if not a or not b:
                continue
            pa, pb = ser(pin, mid, a), ser(pin, mid, b)
            if not pa.s or not pb.s:
                continue
            for oid, side in ((a, "Over" if typ == "totals" else "1"), (b, "Under" if typ == "totals" else "2")):
                vs = ser(vb, mid, oid)
                if not vs.s:
                    continue
                vt = [x[0] for x in vs.s]
                done = set()
                for t, _p, _l in (x for x in pa.s if x[0] < start - MIN_LEAD):
                    qa, qb = pa.at(t), pb.at(t)
                    if not qa or not qb or t - min(qa[0], qb[0]) > timedelta(hours=24):
                        continue
                    ia, ib = 1 / qa[1], 1 / qb[1]
                    fp = ia / (ia + ib)
                    if side in ("Under", "2"):
                        fp = 1 - fp
                    if not (.02 < fp < .98):
                        continue
                    for e in EDGE:
                        # our bid: a decimal price whose implied probability is fp minus the edge we want
                        want = fp * (1 - e / 100) if e else fp
                        bid = 1 / want
                        key = (mid, oid, round(bid, 3))
                        if key in done:
                            continue
                        done.add(key)
                        i = bisect.bisect_right(vt, t)
                        hit = None
                        while i < len(vs.s) and vs.s[i][0] <= t + timedelta(minutes=LIFE_MIN):
                            if vs.s[i][1] >= bid:          # someone offered our price or better
                                hit = vs.s[i]
                                break
                            i += 1
                        if not hit:
                            continue
                        net = cs.net_dec(fr.VENUES[venue], bid, maker=True, league=lg)
                        fline = hcap if (typ == "totals" or side == "1") else -hcap
                        # Pinnacle's fair at the start, same number: did our fill end up on the right side?
                        qa2, qb2 = pa.at(start - timedelta(minutes=1)), pb.at(start - timedelta(minutes=1))
                        cf = None
                        if qa2 and qb2:
                            i2, j2 = 1 / qa2[1], 1 / qb2[1]
                            cf = i2 / (i2 + j2)
                            if side in ("Under", "2"):
                                cf = 1 - cf
                        out.append({"fixture": fid, "league": lg, "venue": venue, "market": typ, "side": side,
                                    "line": fline, "edge_asked": e, "post_utc": cl.iso(t),
                                    "fill_utc": cl.iso(hit[0]), "bid_dec": round(bid, 4), "net_dec": round(net, 4),
                                    "entry_am_after_fee": round(am_of(net)), "fair_at_post": round(fp, 4),
                                    "close_fair": None if cf is None else round(cf, 4),
                                    "clv_pct": None if cf is None else round(100 * (cf * net - 1), 2),
                                    "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(start),
                                    "entry_dec_after_fee": round(net, 4)})
    return out


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"] + POST, s)
        if isinstance(h, dict) and h.get("_error"):
            return []
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception:
        return []


def main():
    global _MK
    _MK = json.load(open(cl.MKFILE))["m"]
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    if per > 0:
        keep = []
        for lg in fr.LEAGUES:
            keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:per]
        todo = sorted(keep, key=lambda x: x[0])
    todo = todo[:MAX_GAMES]
    print(f"post-sim: {len(todo)} games, venues {POST}, edges asked {EDGE}%, bid life {LIFE_MIN:g} min, "
          f"stop posting {MIN_LEAD.seconds // 60} min before start", flush=True)
    import multiprocessing as mp
    rows, done = [], 0
    with mp.get_context("fork").Pool(max(1, (os.cpu_count() or 2)), maxtasksperchild=20) as pool:
        for rs in pool.imap_unordered(_one, todo, chunksize=4):
            rows += rs
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {len(rows)} simulated fills", flush=True)
    print(f"simulated fills: {len(rows)} (UPPER BOUND - a real queue may not fill)")
    for r in rows:
        r["result"] = fr.settle(r)
    g = [r for r in rows if r.get("result") in ("W", "L", "P")]
    print(f"graded: {len(g)}")

    def line(xs, label):
        if len(xs) < 30:
            print(f"  {label:34s} n {len(xs):5d} - too few")
            return
        u = [(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in xs]
        m, se = st.mean(u), st.stdev(u) / len(u) ** .5
        cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
        print(f"  {label:34s} n {len(xs):5d}  u/play {m:+.3f} [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}]  "
              f"total {sum(u):+.1f}u  CLV {st.mean(cv):+.2f}% (n {len(cv)})")

    for e in EDGE:
        print(f"\nBID AT FAIR {('+' + str(e) + '%') if e else '(exactly fair)'}:")
        xs = [x for x in g if x["edge_asked"] == e]
        line(xs, "all")
        for v in POST:
            line([x for x in xs if x["venue"] == v], v)
        for lg in fr.LEAGUES:
            line([x for x in xs if x["league"] == lg], lg)
        if xs:
            mid = sorted(x["start_utc"] for x in xs)[len(xs) // 2]
            line([x for x in xs if x["start_utc"] < mid], "first half of the era")
            line([x for x in xs if x["start_utc"] >= mid], "second half")


if __name__ == "__main__":
    main()
