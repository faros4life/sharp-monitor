#!/usr/bin/env python3
"""REST REPLICATION - does the resting bid at Pinnacle's fair price win outside the NFL sample it was found in?
(Peter, Dec 12 12:01 AM: "We need to find the edge ... Find the most effective and profitable one".)

PRE-REGISTERED Dec 12, 2026, committed before any run of this script. Research only, paper only, no live change, no
paid data (OddsPapi /historical-odds is a free path). Counts and units only in the log.

WHY: the 12K study (Dec 11) found one promising leg - a resting bid on the money's side of Pinnacle's main spread at
Pinnacle's no-vig fair, counted only with fill evidence: NFL 32 bets, 21-11, +31.8%. The EDGE SCAN (Dec 12) found
that the money alerts by themselves carry no information beyond the price. So either the resting method captures
something real, or the NFL result is luck - or the fill-evidence count is optimistic. This study separates the three.

UNIVERSE, per league - NBA, NHL, NCAAF are the TEST; NFL is run as the REFERENCE (it must reproduce the Dec 11
numbers, or the code is wrong and nothing here counts):
  U1  the 12K v2 trigger: moneyline money alert with $25k+ this-side money on EACH of Novig and ProphetX
  U2  broad: any moneyline money alert
  First qualifying alert per game, first side only (as k12_signal.triggers); kept if it falls 4-48h before the start.
CAPTURE, at the alert time T (same code as k12_signal.study):
  spread TAKEN at the best after-fee exchange price at T+2m (Novig takers at the measured 0.03 x p(1-p))
  spread REST at Pinnacle's no-vig fair, money's side, fill evidence only (Novig or Kalshi offered that side at fair
    or better between T+2m and 30 minutes before the start)
  moneyline TAKEN and moneyline REST, the same way
CONTROL: the same resting rule on the OTHER side of the same market (fair = 1 / (1 - p), fill evidence on the other
outcome). In a fair market both sides cannot win. If the other side's resting bid also shows a profit, the
fill-evidence count is optimistic and the NFL result is not evidence of an edge.
VERDICT (fixed), on ROI only, pooled over NBA + NHL + NCAAF, U2:
  REPLICATED  money-side spread REST ROI > 0 in at least 2 of the 3 leagues AND pooled ROI > 0 AND pooled money-side
              ROI above the pooled other-side (control) ROI
  METHOD OPTIMISTIC  the other-side control ROI is > 0 pooled
  NOT REPLICATED  otherwise
U1 is reported beside it (small n outside the NFL).

ADDENDUM, pre-registered Dec 12 8:10 AM ET before any run of it (Peter: "We don't want to give it 2 cents to get more
fills?"): with REP_BID_CENTS set (e.g. "0,1,2"), the money side's spread resting bid is ALSO tested at fair minus 1c and
2c - the bid price p + c/100 (worse for us), counted only with fill evidence at that price, graded at that price on
Peter's sizing (risk $100 at plus money, to win $100 at minus). Reported: fills, record, ROI and halves per offset,
and the EXTRA fills alone (those filled at -c but not at fair). Paper only; the live rule stays zero tolerance."""
import json
import os
import statistics as st
from collections import Counter
from datetime import timedelta

import clv_ledger as cl
import executor as ex
import fair_replay as fr
import hist_cache as hc
import k12_signal as ks
import model_lab as ml
import respected as rm

LEAGUES = [x.strip().upper() for x in (os.environ.get("REP_LEAGUES") or "NFL,NBA,NHL,NCAAF").split(",") if x.strip()]
# Dec 12 (Peter: add NHL to the 12K v2 engine, paper first): REP_SINCE limits triggers to alerts at or after that UTC
# time, so the same code becomes the NHL PAPER TRACKER - forward only, nothing from the backtest window counted again.
REP_SINCE = (os.environ.get("REP_SINCE") or "").strip()
BID_CENTS = [int(c) for c in (os.environ.get("REP_BID_CENTS") or "").split(",") if c.strip()]
HEAD = ("4-12h", "12-24h", "24-48h")


def u1(x):
    return all(ex.k12_book_depth(x, b) >= 25000 for b in ("novig", "prophetx"))


def trig(rows, lg, pred):
    taken, out = [], []
    for x in rows:
        if str(x.get("league") or "").upper() != lg or x.get("market") != "moneyline" or x.get("price_american") is None:
            continue
        if REP_SINCE and str(x.get("alerted_utc") or "") < REP_SINCE:
            continue
        if not pred(x) or any(ex.k12_same_game(x, t) for t in taken):
            continue
        at, s0 = ex.iso_t(x.get("alerted_utc")), ex.iso_t(x.get("start_utc"))
        if not at or not s0 or s0 <= at:
            continue
        taken.append(x)                  # first qualifying print per game, as k12_signal.triggers - THEN the band
        b = ks.band((s0 - at).total_seconds() / 60)
        if b in HEAD:
            out.append({"x": x, "at": at, "start": s0, "band": b})
    return out


def study(t, fx_by_lg, mkmap, lg):
    x = t["x"]
    hit = rm.fixture_for(x, fx_by_lg)
    if not hit:
        return None, "no OddsPapi fixture"
    fid, f = hit
    side = rm.side_of(x, f)
    if side not in ("1", "2"):
        return None, "side matches neither team"
    h = hc.get_hist(fid, ks.BOOKS, t["start"])
    if isinstance(h, dict) and h.get("_error"):
        return None, "history error"
    pm = cl.book_markets(h, "pinnacle")
    if not pm:
        return None, "no Pinnacle history"
    sid, T, end = fr.SID[lg], t["at"], t["start"] - timedelta(minutes=30)
    base = {"fixture": fid, "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(t["start"]), "league": lg}
    g = {"t": cl.iso(T), "band": t["band"], "fixture": fid, "side": side, "game": x.get("game")}
    other = "2" if side == "1" else "1"
    seen = Counter()   # Dec 12: split the two reasons a game is not evaluable (they have opposite fixes)
    for typ, key in (("moneyline", "ml"), ("spreads", "spr")):
        m = ml.main_of(ml.cands(pm, mkmap, sid, typ, T))
        if not m:
            seen["no market"] += 1
            continue
        seen["market"] += 1
        legs = {}
        for who, sd in (("money", side), ("other", other)):
            p = m["pa"] if sd == "1" else 1 - m["pa"]
            oid = m["a"] if sd == "1" else m["b"]
            line = None if typ == "moneyline" else (m["line"] if sd == "1" else -m["line"])
            res = fr.settle(dict(base, side=sd, market=typ, line=line))
            if res not in ("W", "L", "P") or not 0 < p < 1:
                seen["unsettled" if res not in ("W", "L", "P") else "bad price"] += 1
                continue
            fair = 1 / p
            pc = ks.p_at(pm, mkmap, sid, typ, m["mid"], sd, t["start"] - timedelta(minutes=1))   # Dec 12: close, for econ CLV
            if who == "money" and typ == "spreads" and BID_CENTS:   # Dec 12 addendum: bids c cents worse than fair
                g["bid_cents"] = {}
                for c in BID_CENTS:
                    pb = p + c / 100.0
                    if 0 < pb < 1:
                        g["bid_cents"][c] = {"dec": 1 / pb, "res": res,
                                             "fill": bool(ks.fill_evidence(h, m["mid"], oid, 1 / pb, T + ks.LAG, end))}
            legs[who] = {"p": p, "res": res, "fair": fair, "pclose": pc,
                         "take": ks.best_take(h, m["mid"], oid, T + ks.LAG) if who == "money" else None,
                         "rest_fill": ks.fill_evidence(h, m["mid"], oid, fair, T + ks.LAG, end)}
        if legs:
            g[key] = legs
    if "ml" not in g and "spr" not in g:
        if not seen["market"]:
            return None, "no Pinnacle main market at the trigger"
        return None, "Pinnacle market found but the result lookup failed" if seen["unsettled"] else "unusable price"
    return g, None


_MEMO = {}


def evaluate(T, fx_by_lg, mkmap, lg, lab):
    G, miss = [], Counter()
    for t in T:
        k = (str(t["x"].get("key") or t["x"].get("game")), cl.iso(t["at"]))
        if k not in _MEMO:
            try:
                _MEMO[k] = study(t, fx_by_lg, mkmap, lg)
            except MemoryError:
                ks._HIST["fid"], ks._HIST["h"] = None, None
                _MEMO[k] = (None, "memory ceiling hit (skipped, counted)")
            if len(_MEMO) % 25 == 0:
                print(f"  ... {lg}: {len(_MEMO)} triggers studied", flush=True)
        g, why = _MEMO[k]
        if g is None:
            miss[why] += 1
            continue
        G.append(g)
        r = {"lg": lg, "u": lab, "t": g["t"], "band": g["band"], "game": g.get("game"), "fixture": g["fixture"]}
        for key in ("ml", "spr"):
            for who, v in (g.get(key) or {}).items():
                r[f"{key}_{who}"] = {"p": round(v["p"], 4), "res": v["res"], "fair": round(v["fair"], 4),
                                     "pclose": None if v.get("pclose") is None else round(v["pclose"], 4),
                                     "take": [round(v["take"][0], 4), v["take"][1], v["take"][2]] if v["take"] else None,
                                     "rest_fill": v["rest_fill"]}
        if g.get("bid_cents"):
            r["bid_cents"] = {str(c): {"dec": round(v["dec"], 4), "fill": v["fill"]} for c, v in g["bid_cents"].items()}
        print("REPROW " + json.dumps(r, separators=(",", ":")))
    return G, miss


def line(xs, lab):
    """xs: list of (res, dec)."""
    xs = [(r, d) for r, d in xs if r in ("W", "L", "P") and d]
    if not xs:
        print(f"    {lab:44s} n   0")
        return None
    us = [0.0 if r == "P" else (d - 1 if r == "W" else -1.0) for r, d in xs]
    n, mu = len(us), st.mean(us)
    se = st.stdev(us) / n ** .5 if n > 1 else float("nan")
    w, lo = sum(r == "W" for r, _ in xs), sum(r == "L" for r, _ in xs)
    print(f"    {lab:44s} n {n:3d}  {w}-{lo}  {sum(us):+6.2f}u  ROI {100 * mu:+6.1f}% "
          f"[{100 * (mu - 1.96 * se):+.0f}, {100 * (mu + 1.96 * se):+.0f}]")
    return us


def peter_stake(d):
    return 100.0 if d >= 2.0 else 100.0 / (d - 1)


def bid_report(G):
    """Dec 12 addendum: resting bids at fair minus c cents, on Peter's sizing."""
    if not BID_CENTS:
        return
    for c in BID_CENTS:
        rows, extra = [], []
        for g in sorted(G, key=lambda g: g["t"]):
            v = (g.get("bid_cents") or {}).get(c)
            if not v or not v["fill"]:
                continue
            rows.append((v["res"], v["dec"]))
            v0 = (g.get("bid_cents") or {}).get(0)
            if c and not (v0 and v0["fill"]):
                extra.append((v["res"], v["dec"]))
        for lab, xs in ((f"spread REST at fair - {c}c", rows), (f"  ...EXTRA fills only (not filled at fair)", extra if c else [])):
            if not xs:
                if c or lab.startswith("spread"):
                    print(f"    {lab:44s} n   0")
                continue
            stk = [peter_stake(d) for _, d in xs]
            pnl = [0.0 if r == "P" else (s * (d - 1) if r == "W" else -s) for (r, d), s in zip(xs, stk)]
            hh = len(xs) // 2
            roi = lambda a, b: 100 * sum(a) / sum(b) if sum(b) else float("nan")
            w, lo = sum(r == "W" for r, _ in xs), sum(r == "L" for r, _ in xs)
            print(f"    {lab:44s} n {len(xs):3d}  {w}-{lo}  ROI {roi(pnl, stk):+6.1f}% (Peter sizing)"
                  + (f" | halves {roi(pnl[:hh], stk[:hh]):+.1f}% / {roi(pnl[hh:], stk[hh:]):+.1f}%" if len(xs) >= 10 else ""))


def report(G, lab):
    bid_report(G)
    out = {}
    for key, nm in (("spr", "spread"), ("ml", "moneyline")):
        mo = [g[key]["money"] for g in G if key in g and "money" in g[key]]
        ot = [g[key]["other"] for g in G if key in g and "other" in g[key]]
        if mo:
            W = sum(v["res"] == "W" for v in mo if v["res"] != "P")
            E = sum(v["p"] for v in mo if v["res"] != "P")
            print(f"    {nm}: money side won {W} vs Pinnacle expected {E:.1f} (n {sum(v['res'] != 'P' for v in mo)})")
        out[f"{key}_take"] = line([(v["res"], v["take"][0]) for v in mo if v["take"]], f"{nm} TAKEN, money side")
        out[f"{key}_rest"] = line([(v["res"], v["fair"]) for v in mo if v["rest_fill"]], f"{nm} REST at fair, money side")
        out[f"{key}_ctrl"] = line([(v["res"], v["fair"]) for v in ot if v["rest_fill"]], f"{nm} REST at fair, OTHER side (control)")
        print(f"      fill evidence: money side {sum(1 for v in mo if v['rest_fill'])}/{len(mo)}, "
              f"other side {sum(1 for v in ot if v['rest_fill'])}/{len(ot)}")
    return out


def extra_rows():
    """Dec 12 (Peter: "Run cbb"): college basketball money alerts are kept apart, in liquidity-extra/ (the main money
    monitor runs NFL, NCAAF, NBA and NHL only), so ks.feed() has none. Same filters as ks.feed()."""
    try:
        xr = json.load(open("liquidity-extra/alerts.json"))["alerts"]
    except Exception:
        return []
    return [x for x in xr if isinstance(x, dict) and str(x.get("league") or "").upper() == "NCAAB"
            and not x.get("artifact") and not x.get("close_suspect") and ex.iso_t(x.get("alerted_utc"))
            and str(x.get("book") or "").strip().lower() not in ex.DOGS_NOT_BETTABLE]


def main():
    rows = ks.feed()
    if "NCAAB" in LEAGUES:
        rows = sorted(rows + extra_rows(), key=lambda x: ex.iso_t(x.get("alerted_utc")))
    fx = fr.fixtures()
    mkmap = json.load(open(cl.MKFILE))["m"]
    sids = {fr.SID[lg] for lg in LEAGUES}
    hc.KEEP_MIDS = {str(mid) for mid, (s_, t_, _, _) in mkmap.items() if s_ in sids and t_ in ("moneyline", "spreads")}
    pooled = {"U1": {}, "U2": {}}
    for lg in LEAGUES:
        fx_by_lg = {lg: [(k, v) for k, v in fx.items() if v.get("lg") == lg]}
        for lab, pred in (("U2", lambda x: True), ("U1", u1)):
            T = trig(rows, lg, pred)
            G, miss = evaluate(T, fx_by_lg, mkmap, lg, lab)
            print(f"\n== {lg} {lab} ({'broad: any moneyline money alert' if lab == 'U2' else '$25k+ on Novig AND ProphetX'}):"
                  f" triggers {len(T)}, evaluable {len(G)}; not evaluable {dict(miss)}", flush=True)
            r = report(G, lab)
            if lg != "NFL":
                for k, v in r.items():
                    pooled[lab].setdefault(k, []).append((lg, v or []))
    print("\n===== VERDICT (pre-registered: NBA + NHL + NCAAF, U2, spread REST) =====")
    for lab in ("U2", "U1"):
        P = pooled[lab]
        if not P:
            continue
        rest = P.get("spr_rest", [])
        ctrl = P.get("spr_ctrl", [])
        pos = sum(1 for _, v in rest if v and st.mean(v) > 0)
        allr = [u for _, v in rest for u in v]
        allc = [u for _, v in ctrl for u in v]
        mr = st.mean(allr) if allr else float("nan")
        mc = st.mean(allc) if allc else float("nan")
        print(f"  {lab}: money-side spread REST positive in {pos} of {len(rest)} leagues; pooled n {len(allr)} ROI "
              f"{100 * mr:+.1f}% | control (other side) pooled n {len(allc)} ROI {100 * mc:+.1f}%")
        if lab == "U2":
            v = ("METHOD OPTIMISTIC" if allc and mc > 0 else
                 "REPLICATED" if pos >= 2 and allr and mr > 0 and (not allc or mr > mc) else "NOT REPLICATED")
            print(f"  VERDICT: {v}")


if __name__ == "__main__":
    main()
