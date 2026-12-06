#!/usr/bin/env python3
"""TENNIS, SOCCER, MMA - the big-gap test on the sports we pay for and never used  (Dec 5, 2026)

Peter: "Add tennis soccer and mma. For these since we pay". The only consistent positive so far is the big gap after a
Pinnacle move (lead_bet.py: the slow venue still 5+ points behind wins). This file runs that SAME test, unchanged
(lead_bet.game), on tennis (ATP/WTA singles), soccer (the big European leagues, the two UEFA club cups, MLS) and UFC.

RESEARCH ONLY. executor.py bans these sports for live play; nothing here touches that.

Phases (OS_PHASE):
  setup  BILLABLE, capped (about 41 OddsPapi requests): /sports to confirm ids, weekly /fixtures per sport from REPLAY_FROM,
         one /markets call. Writes oddspapi/fixtures_other.json and clv/markets_other.json (public reference data only).
  run    History is free. For the OS_PER most recent fixtures per sport: Pinnacle + Hard Rock first, the exchanges only
         if Pinnacle has the game. Prints VENUE COVERAGE per sport, then the big-gap test for BOTH targets (Hard Rock,
         best lagging exchange after its fee), graded by OddsPapi /scores (final score; /settlements answers 500) - BILLABLE, one per fixture
         that produced a bet, cached, capped at OS_SETTLE_MAX.
Counts and units only. No stakes, no balances.
"""
import itertools
import json
import os
import statistics as st
import time
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc
import lead_bet as lb

SPORTS = {"SOCCER": 10, "TENNIS": 12, "MMA": 20}
FXFILE = "oddspapi/fixtures_other.json"
MKFILE = "clv/markets_other.json"
PER = int(os.environ.get("OS_PER", "") or "300")
SETTLE_MAX = int(os.environ.get("OS_SETTLE_MAX", "") or "600")
BUDGET_MIN = float(os.environ.get("OS_BUDGET_MIN", "") or "120")
HR = "hardrockbet"
VEN = [v for v in fr.VENUES if v != HR]
# Dec 6 (Peter: "Can we find a place for tennis and mma?" -> "Go"): OS_SPORTS limits a run to named sports, and OS_LB
# picks the trigger. "path60" = BM1's research trigger exactly as hr_lag_verify's pathbreak ran it: 1-minute snapshots,
# a Pinnacle move of >= 1.5 pts measured from its 30-minute low/high, causal, the venue still >= 1.5 behind, the price
# taken 60 s later, pre-match only. Unset = the original big-gap tick test, unchanged.
ONLY = [x.strip().upper() for x in (os.environ.get("OS_SPORTS") or "").split(",") if x.strip()]
LB_MODE = (os.environ.get("OS_LB") or "").strip().lower()
if LB_MODE == "path60":
    lb.SNAP_S, lb.FOLLOW_S, lb.SNAP_PATH, lb.SNAP_LEAD, lb.SNAP_GAPS = 60.0, 60.0, True, False, []


# ------------------------------------------------------------------ which competitions count
SOCCER_KEEP = (("england", "premier league"), ("spain", "laliga"), ("spain", "la liga"), ("italy", "serie a"),
               ("germany", "bundesliga"), ("france", "ligue 1"), ("", "uefa champions league"),
               ("", "uefa europa league"), ("usa", "mls"), ("usa", "major league soccer"))


def keep(lg, f):
    """True for the competitions the venues actually list. Name rules, printed with counts in setup so they can be
    checked before any run uses them."""
    cat, tn = str(f.get("categoryName") or "").lower(), str(f.get("tournamentName") or "").lower()
    if lg == "TENNIS":
        # main tours only: WTA 125K is a lower tier (Dec 5 setup: 1,009 of the 2,282 kept rows were 125K)
        return (("atp" in cat or "wta" in cat) and "challenger" not in cat and "itf" not in cat and "125" not in cat
                and "doubles" not in tn and "doubles" not in cat)
    if lg == "MMA":
        return "ufc" in cat or "ufc" in tn
    if lg == "SOCCER":
        if "women" in tn or "u19" in tn or "u21" in tn or "youth" in tn:
            return False
        for c, t in SOCCER_KEEP:
            if (not c or c in cat) and (tn == t or tn.startswith(t + ",")):
                return True
    return False


# ------------------------------------------------------------------ setup (billable, capped)
def setup():
    now = datetime.now(timezone.utc)
    sp = cl.api("/sports", True)
    if isinstance(sp, list):
        got = {str(x.get("sportName") or x.get("slug")).lower(): x.get("sportId") for x in sp}
        print("sports check:", {k: got.get(k) for k in ("soccer", "football", "tennis", "mma", "mixed martial arts")})
    out, cats, calls = {}, {}, 1
    for lg, sid in SPORTS.items():
        d0 = fr.FROM.date()
        while d0 < now.date():
            d1 = min(d0 + timedelta(days=7), now.date())
            d = cl.api("/fixtures", True, sportId=sid, **{"from": d0.isoformat(), "to": d1.isoformat()})
            calls += 1
            rows = d if isinstance(d, list) else []
            if isinstance(d, dict) and d.get("_error"):
                print(f"  {lg} {d0}: error {d['_error']}")
            for f in rows:
                k = (lg, f.get("categoryName"), f.get("tournamentName") if lg != "TENNIS" else "")
                ok = keep(lg, f)
                cats.setdefault(k, [0, 0])[0 if ok else 1] += 1
                if not ok or not f.get("fixtureId") or f.get("statusId") == 3:
                    continue
                out[f["fixtureId"]] = {"lg": lg, "start": f.get("startTime"), "status": f.get("statusId"),
                                       "cat": f.get("categoryName"), "tourn": f.get("tournamentName"),
                                       "n1": f.get("participant1Name"), "n2": f.get("participant2Name")}
            d0 = d1
    for lg in SPORTS:
        kept = sorted(((v[0], k) for k, v in cats.items() if k[0] == lg and v[0]), reverse=True)
        dropped = sorted(((v[1], k) for k, v in cats.items() if k[0] == lg and v[1]), reverse=True)
        print(f"\n{lg}: kept {sum(1 for f in out.values() if f['lg'] == lg)} fixtures")
        for n, k in kept[:12]:
            print(f"   kept    {n:5d}  {k[1]} | {k[2]}")
        for n, k in dropped[:10]:
            print(f"   dropped {n:5d}  {k[1]} | {k[2]}")
    json.dump({"fixtures": out, "note": "tennis/soccer/MMA fixtures for the big-gap research test (Dec 5)"},
              open(FXFILE, "w"), separators=(",", ":"))
    calls += markets(now)
    print(f"\nbillable OddsPapi requests this run: {calls}")


def markets(now):
    """One billable /markets call. Every period is stored with its label, and the period the test uses is picked per sport
    and printed. Dec 5 smoke: soccer's "result" period is NOT the 90-minute market (Pinnacle came back empty on every
    soccer game once the cache kept only those ids) - soccer's full-time markets carry their own period label."""
    d = cl.api("/markets", True)
    m, per, shape = {}, {}, {}
    for x in d if isinstance(d, list) else []:
        if x.get("sportId") in SPORTS.values() and x.get("marketType") in ("moneyline", "spreads", "totals") \
                and not x.get("playerProp"):
            outs = {str(o["outcomeId"]): o.get("outcomeName") for o in x.get("outcomes") or []}
            m[str(x["marketId"])] = [x["sportId"], x["marketType"], float(x.get("handicap") or 0), outs]
            per[str(x["marketId"])] = str(x.get("period"))
            k = (x["sportId"], str(x.get("period")), x["marketType"], len(outs))
            shape[k] = shape.get(k, 0) + 1
    pick = pick_periods(m, per)
    os.makedirs("clv", exist_ok=True)
    json.dump({"fetched": cl.iso(now), "note": "OddsPapi market ids, tennis/soccer/MMA: public reference data",
               "m": m, "period": per, "pick": pick}, open(MKFILE, "w"), separators=(",", ":"))
    print("\nmarkets (sportId, period, type, outcomes): count   [* = period the test uses]")
    for k in sorted(shape):
        print(f"   {'*' if pick.get(str(k[0])) == k[1] else ' '} {k}: {shape[k]}")
    print(f"period picked per sport: {pick}")
    return 1


def pick_periods(m, per):
    """Soccer: the 90-minute "fulltime" markets when they exist (markets run 47526569363: fulltime spreads 49, totals 68;
    "result" is extra-time-inclusive). Tennis and MMA: "result" (no regulation/overtime split)."""
    pick = {str(sid): "result" for sid in SPORTS.values()}
    if any(v[0] == 10 and per.get(k) == "fulltime" for k, v in m.items()):
        pick["10"] = "fulltime"
    return pick


# ------------------------------------------------------------------ grading (billable, cached, capped)
# Dec 5: /settlements answered 500 INTERNAL_ERROR on all 14 calls (smokes + probe run 47527349209). /scores works and is
# graded here: soccer on the "fulltime" (90-minute) score - the period of the markets tested - tennis on sets ("result").
_SPENT = [0]
_ERRS = []


def scores(fid):
    p = os.path.join(hc.DIR, f"{fid}__scores.json")
    try:
        return json.load(open(p))
    except Exception:
        pass
    if _SPENT[0] >= SETTLE_MAX:
        return None
    try:
        d = cl.api("/scores", True, fixtureId=fid)
    except cl.GateRefused:
        _SPENT[0] = SETTLE_MAX
        return None
    _SPENT[0] += 1
    if not isinstance(d, dict) or d.get("_error"):
        if len(_ERRS) < 3:
            _ERRS.append(d.get("_error") if isinstance(d, dict) else type(d).__name__)
        return None
    os.makedirs(hc.DIR, exist_ok=True)
    json.dump(d, open(p, "w"), separators=(",", ":"))
    return d


def grade(r, sc):
    """Units for one bet from the final score, or None. Quarter lines (soccer Asian handicap/totals such as 2.25 or -0.75)
    are two half stakes on the neighbouring lines, as books settle them."""
    per = (((sc or {}).get("scores") or {}).get("periods") or {})
    p = per.get("fulltime" if r["league"] == "SOCCER" else "result") or {}
    a, b = p.get("participant1Score"), p.get("participant2Score")
    if a is None or b is None:
        return None
    net, L = r["entry_dec_after_fee"], r.get("line") or 0.0
    if r["market"] == "totals":
        def diff(x):
            return (a + b - x) * (1 if r["side"] == "Over" else -1)
    else:
        my, op = (a, b) if r["side"] == "1" else (b, a)

        def diff(x):
            return my - op + (x if r["market"] == "spreads" else 0)
    q = round(L * 4)
    lines = [L - .25, L + .25] if abs(L * 4 - q) < 1e-9 and q % 2 else [L]
    u = [(net - 1) if diff(x) > 1e-9 else (-1.0 if diff(x) < -1e-9 else 0.0) for x in lines]
    return sum(u) / len(u)


def _skel(x, depth=0):
    """Shape of an API answer: keys, and numbers/short labels (public scores and results only)."""
    if isinstance(x, dict):
        return {k: _skel(v, depth + 1) for k, v in list(x.items())[:6]} if depth < 5 else "{...}"
    if isinstance(x, list):
        return [_skel(x[0], depth + 1), f"...{len(x)}"] if x else []
    return x if isinstance(x, (int, float)) or (isinstance(x, str) and len(x) < 30) else type(x).__name__


def probe():
    """Dec 5 smoke: /settlements answered 500 INTERNAL_ERROR on all 10 calls. Billable, 4 requests: settlements and scores
    for one soccer and one tennis fixture about two weeks old, printed as shapes."""
    fx = json.load(open(FXFILE))["fixtures"]
    now = datetime.now(timezone.utc)
    for lg in ("SOCCER", "TENNIS"):
        xs = sorted((cl.tp(f["start"]), fid) for fid, f in fx.items() if f["lg"] == lg and cl.tp(f.get("start"))
                    and cl.tp(f["start"]) < now - timedelta(days=14))
        fid = xs[-1][1]
        for path in ("/settlements", "/scores"):
            time.sleep(2.0)
            d = cl.api(path, True, fixtureId=fid)
            if isinstance(d, dict) and d.get("_error"):
                print(f"{lg} {path}: error {d['_error']}")
            else:
                print(f"{lg} {path}: {json.dumps(_skel(d))[:1500]}")


# ------------------------------------------------------------------ run
def line(xs, label):
    if len(xs) < 30:
        print(f"  {label:30s} n {len(xs):5d} - too few")
        return
    u = [x["u"] for x in xs]
    m, se = st.mean(u), st.stdev(u) / len(u) ** .5
    cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
    mid = sorted(x["start_utc"] for x in xs)[len(xs) // 2]
    A, B = [x["u"] for x in xs if x["start_utc"] < mid], [x["u"] for x in xs if x["start_utc"] >= mid]
    tag = ""
    if len(A) >= 100 and len(B) >= 100:
        tag = f"  halves {st.mean(A):+.3f} / {st.mean(B):+.3f}" + ("   <= POSITIVE IN BOTH" if st.mean(A) > 0 and st.mean(B) > 0 else "")
    print(f"  {label:30s} n {len(xs):5d}  u/play {m:+.3f} [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}]  "
          f"total {sum(u):+.1f}u  CLV {st.mean(cv) if cv else float('nan'):+.2f}%{tag}")


def report(g, tgt):
    print("\n" + "=" * 100)
    print(("BM1-STYLE TEST (path60: 1-min causal, pre-match) - bet " if LB_MODE == "path60" else "BIG-GAP TEST - bet ")
          + ("HARD ROCK" if tgt == "hr" else "THE BEST LAGGING EXCHANGE (after its fee)") + " behind a Pinnacle move")
    line(g, "all")
    # CLAUDE.md: count distinct games. One bet per match-direction (the first by time), as BM1 plays it.
    seen, one = set(), []
    for x in sorted(g, key=lambda x: str(x.get("trig_utc") or x.get("start_utc"))):
        k = (x["fixture"], x["market"], x["side"])
        if k not in seen:
            seen.add(k)
            one.append(x)
    line(one, "ONE per match-direction")
    print(f"  distinct matches: {len({x['fixture'] for x in g})}")
    for lg in SPORTS:
        for m_ in ("moneyline", "spreads", "totals"):
            xs = [x for x in one if x["league"] == lg and x["market"] == m_]
            if xs:
                line(xs, f"one/dir {lg} {m_}")
    print("BY SPORT")
    for lg in SPORTS:
        line([x for x in g if x["league"] == lg], lg)
    print("BY MARKET")
    for lg in SPORTS:
        for m_ in ("moneyline", "spreads", "totals"):
            xs = [x for x in g if x["league"] == lg and x["market"] == m_]
            if xs:
                line(xs, f"{lg} {m_}")
    if tgt != "hr":
        print("BY THE EXCHANGE WE BET")
        for v in VEN:
            line([x for x in g if x["venue"] == v], f"bet {v}")
    print("BY HOW FAR BEHIND")
    for lo, hi in ((1.5, 3), (3, 5), (5, 1e9)):
        line([x for x in g if lo <= x["behind_pts"] < hi], f"{lo}-{hi if hi < 1e9 else '+'} pts")
    big = [x for x in g if x["behind_pts"] >= 5]
    print("5+ POINTS BEHIND - by venue, by sport, Polymarket US excluded")
    for v in sorted({x["venue"] for x in big}):
        line([x for x in big if x["venue"] == v], f"5+ bet {v}")
    nop = [x for x in big if x["venue"] != "polymarket.us"]
    line(nop, "5+ NO Polymarket US")
    for lg in SPORTS:
        line([x for x in nop if x["league"] == lg], f"5+ no PMUS, {lg}")
    print("BY EDGE vs PINNACLE FAIR AT THE MOMENT WE BET")
    have = [x for x in g if x.get("edge_at_bet") is not None]
    for lo, hi in ((-99, 0), (0, 1), (1, 2), (2, 3), (3, 1e9)):
        line([x for x in have if lo <= x["edge_at_bet"] < hi], f"edge {lo if lo > -99 else '<'}..{hi if hi < 1e9 else '+'}%")


def run():
    t0 = time.time()
    fx = json.load(open(FXFILE))["fixtures"]
    mf = json.load(open(MKFILE))
    pick = pick_periods(mf["m"], mf["period"]) if mf.get("period") else None
    m_all = {k: v for k, v in mf["m"].items() if not pick or mf["period"].get(k) == pick.get(str(v[0]))}
    print(f"markets used: {len(m_all)} (period per sport {pick})")
    if hc.KEEP is not None:
        hc.KEEP = set(hc.KEEP) | set(m_all)    # keep these sports' markets in the cache (incl. 3-way, for coverage)
    mk2 = {k: v for k, v in m_all.items() if len(v[3]) == 2}   # the test itself is two-way only
    fr.SID.update(SPORTS)
    now = datetime.now(timezone.utc)
    todo = []
    for lg in SPORTS:
        if ONLY and lg not in ONLY:
            continue
        xs = sorted(((cl.tp(f["start"]), fid, f) for fid, f in fx.items() if f["lg"] == lg and cl.tp(f.get("start"))
                     and keep(lg, {"categoryName": f.get("cat"), "tournamentName": f.get("tourn")})
                     and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER), key=lambda x: x[0], reverse=True)
        todo.append(xs[:PER])
    # Dec 5: soccer first used the whole 120-minute budget (242 games) and tennis never started. Alternate the sports.
    todo = [x for grp in itertools.zip_longest(*todo) for x in grp if x]
    print(f"other-sports: {len(todo)} fixtures (" + ", ".join(f"{lg} {sum(1 for x in todo if x[2]['lg'] == lg)}"
                                                         for lg in SPORTS) + f"), budget {BUDGET_MIN:g} min", flush=True)
    cov = {lg: {"fixtures": 0, "pinnacle": 0, **{v: [0, 0, 0] for v in VEN + [HR]}} for lg in SPORTS}
    bets, done = [], 0
    for s, fid, f in todo:
        if (time.time() - t0) / 60 > BUDGET_MIN:
            print(f"  budget reached after {done} fixtures - grading what we have", flush=True)
            break
        lg, c = f["lg"], cov[f["lg"]]
        c["fixtures"] += 1
        done += 1
        try:
            h0 = hc.get_hist(fid, ["pinnacle", HR], s)
            pin = cl.book_markets(h0, "pinnacle") if not (isinstance(h0, dict) and h0.get("_error")) else None
            if not pin:
                continue
            c["pinnacle"] += 1
            h = hc.get_hist(fid, ["pinnacle"] + VEN + [HR], s)
            if isinstance(h, dict) and h.get("_error"):
                continue
            for v in VEN + [HR]:
                bk = cl.book_markets(h, v) or {}
                if bk:
                    c[v][0] += 1                                          # any market at all
                    if any(k in mk2 and k in pin for k in bk):
                        c[v][1] += 1                                      # a two-way market Pinnacle also has
                    if any(k in m_all and len(m_all[k][3]) == 3 for k in bk):
                        c[v][2] += 1                                      # a three-way (soccer 1X2) market
            for tgt in ("hr", "exchange"):
                lb.TARGET = tgt
                b, _ = lb.game(fid, f, lg, h, mk2, s)
                for r in b:
                    r["target"] = tgt
                bets += b
        except Exception as e:
            print(f"  fixture error ({type(e).__name__})", flush=True)
        if done % 50 == 0:
            print(f"  {done} fixtures, {len(bets)} triggers, {(time.time() - t0) / 60:.0f} min", flush=True)

    print("\nVENUE COVERAGE - fixtures with any market | a two-way market Pinnacle also has | a 3-way market")
    for lg in SPORTS:
        c = cov[lg]
        print(f"  {lg:7s} fixtures {c['fixtures']:5d}  Pinnacle {c['pinnacle']:5d}   " +
              "  ".join(f"{v} {c[v][0]}|{c[v][1]}|{c[v][2]}" for v in [HR] + VEN))

    print("history answers per book, BEFORE trimming (markets | empty):",
          {b: f"{v['markets']}|{v['empty']}" for b, v in hc.BOOK_STATS.items()})

    fids = sorted({r["fixture"] for r in bets})
    print(f"\ntriggers: {len(bets)} on {len(fids)} fixtures; grading by OddsPapi final scores (cap {SETTLE_MAX} paid calls)",
          flush=True)
    sc = {fid: scores(fid) for fid in fids}
    graded, why = [], {"no_score": 0, "no_final_in_score": 0}
    for r in bets:
        if not sc.get(r["fixture"]):
            why["no_score"] += 1
            continue
        u = grade(r, sc[r["fixture"]])
        if u is None:
            why["no_final_in_score"] += 1
            continue
        r["u"] = u
        graded.append(r)
    print(f"graded {len(graded)} of {len(bets)} ({why}); paid score calls this run: {_SPENT[0]}"
          + (f"; score errors (first {len(_ERRS)}): {_ERRS}" if _ERRS else ""))
    for tgt in ("hr", "exchange"):
        report([x for x in graded if x["target"] == tgt], tgt)


if __name__ == "__main__":
    ph = (os.environ.get("OS_PHASE") or "run").strip().lower()
    if ph == "probe":
        probe()
    elif ph == "markets":
        print(f"billable OddsPapi requests this run: {markets(datetime.now(timezone.utc))}")
    else:
        (setup if ph == "setup" else run)()
