#!/usr/bin/env python3
"""RESPECTED MONEY - DOES THE MARKET CONFIRM IT, AND CAN WE SEE IT COMING?
(Dec 5, 2026; Peter: "a signal a tell to go play with the sharp" -> "Yes thinking like that will find the edge.")

Everything we have tested about the board's money asked how MUCH or how OFTEN. Both are dead: size has no signal at
any level from $5k to $1M, repetition makes results slightly worse, and 8,300 mined rules produced one survivor a
tenth the size of the fee. What none of it asked is the question that defines sharp money in the first place:

    DID THE MARKET RESPECT IT?

Money that Pinnacle subsequently follows was sharp. Money Pinnacle ignores was not. We can label every board alert
that way, because we hold Pinnacle's own tick history beside it.

STEP 1 - LABEL.  For each graded board alert, read Pinnacle's no-vig probability on the SAME market and number at
the alert minute, and again CONFIRM_MIN minutes later. "Respected" = Pinnacle moved at least MOVE_PTS points toward
the alerted side. "Opposed" = it moved that far the other way. "Ignored" = neither.
Then simply: do respected alerts win? That is the "play with the sharp" question, answered directly.

STEP 2 - PREDICT.  Step 1 is not tradeable on its own: by the time Pinnacle has confirmed, the price is gone. So if
respected money does win, we ask what separates it AT ALERT TIME - book, market, price, lead time, depth, how many
books surged - using only fields known when the alert fired. Those are reported discovery/holdout split on Nov 12,
threshold and rule chosen on the first half only, judged on the second, the same bar everything since Dec 4 has had
to clear.

HONEST LIMITS, so a null is readable.
  * Observed Pinnacle only: Pinnacle must quote the alert's exact number. No half-point walking anywhere here; the
    Dec 4 replay showed that basis biased high.
  * Our tick history saves a price only when it CHANGES, so "Pinnacle did not move" can mean it truly held, or that
    no tick landed. Both are counted as ignored, which makes the respected group conservative - a real effect shows
    up smaller than it is, never larger.
  * The board feed logs one alert per game/market/side, so this measures first money, not accumulation.

Reads the replay's own history cache (free) plus the board's graded feed. Counts and units only.
"""
import bisect
import json
import re
import os
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc

CONFIRM_MIN = float(os.environ.get("RM_CONFIRM_MIN", "") or "30")
MOVE_PTS = float(os.environ.get("RM_MOVE_PTS", "") or "0.5")
FEED = os.environ.get("RM_FEED", "") or "liquidity/alerts.json"
_MK = None

LG_SID = fr.SID


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("RM_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def units(x):
    v = x.get("units_flat")
    if isinstance(v, (int, float)):
        return float(v)
    r = x.get("result")
    return 1.0 if r == "W" else (0.0 if r == "P" else (-1.0 if r == "L" else None))


def norm_team(s):
    # Dec 10 (independent verification, board_match_verify): OddsPapi names the Clippers "LA Clippers"; the 2-letter "la"
    # was dropped as a word, so all 44 Kalshi "Los Angeles C" alerts matched no fixture. "LA" -> "Los Angeles" first.
    s = " " + str(s or "").lower() + " "
    s = s.replace(" la ", " los angeles ")
    return " ".join(s.replace("@", " ").replace(" vs. ", " ").replace(" vs ", " ").split())


def fixture_for(alert, fx_by_lg):
    """Match a board alert to a replay fixture by league, start time and team words."""
    lg = alert.get("league")
    # Dec 10: words, not whitespace tokens - "Minnesota: Total Points" gave "minnesota:", which matched no team
    want = set(w for w in re.findall(r"[a-z0-9]+", norm_team(alert.get("game"))) if len(w) > 2)
    st_ = cl.tp(alert.get("start_utc"))
    best, score = None, 0
    for fid, f in fx_by_lg.get(lg, []):
        # Dec 5: the same two teams meet more than once and one team appears in dozens of fixtures, so a match on
        # names alone can land on the wrong game. The start time must agree within 12 hours.
        fs = cl.tp(f.get("start"))
        if not st_ or not fs or abs((fs - st_).total_seconds()) > 12 * 3600:
            continue
        w1 = set(w for w in re.findall(r"[a-z0-9]+", norm_team(f.get("n1"))) if len(w) > 2)
        w2 = set(w for w in re.findall(r"[a-z0-9]+", norm_team(f.get("n2"))) if len(w) > 2)
        # Dec 10: a word from EACH team, as the live BM1 watcher requires (board_move.board_match). Two words from ONE
        # team matched Kalshi's "Los Angeles C vs Minnesota: Total Points" (Clippers @ Timberwolves) to Lakers @ Thunder
        # - same city, same start - whenever the right fixture was missing, and the backtest flagged a BM1 trigger on a
        # game the Board never had money on.
        if not (want & w1 and want & w2):
            continue
        ov = len(want & (w1 | w2))
        if ov > score:
            best, score = (fid, f), ov
    return best if score >= 2 else None


def side_of(a, f):
    """The board names a TEAM for moneyline and spread alerts. Map it to OddsPapi's outcome "1" (participant1) or "2".
    Dec 5 bug: pin_move read every team name as "2" (only OVER/"1" counted as up), so for every alert on participant1
    Pinnacle's move was measured BACKWARDS. Totals were right; sides were not. None when the name matches neither."""
    sd = str(a.get("side") or "")
    if str(a.get("market")) == "total":
        return sd.upper() if sd.upper() in ("OVER", "UNDER") else None
    w = set(x for x in norm_team(sd).split() if len(x) > 2)
    o1 = len(w & set(x for x in norm_team(f.get("n1")).split() if len(x) > 2))
    o2 = len(w & set(x for x in norm_team(f.get("n2")).split() if len(x) > 2))
    return "1" if o1 > o2 else ("2" if o2 > o1 else None)


def board_index(feed=None):
    """(fixture id, market type, side "1"/"2"/"OVER"/"UNDER") -> sorted alert times, for every board alert that matches a
    replay fixture. Used by lead_bet to ask whether board money hit the same side before a Pinnacle move."""
    raw = json.load(open(feed or FEED))
    rows = raw if isinstance(raw, list) else (raw.get("alerts") or [])
    by_lg = defaultdict(list)
    for fid, f in fr.fixtures().items():
        if f.get("lg"):
            by_lg[f["lg"]].append((fid, f))
    idx, stats = defaultdict(list), Counter()
    for a in rows:
        t = cl.tp(a.get("alerted_utc"))
        m = fixture_for(a, by_lg) if t else None
        if not m:
            stats["no fixture"] += 1
            continue
        sd = side_of(a, m[1])
        if not sd:
            stats["side not matched"] += 1
            continue
        typ = {"total": "totals", "spread": "spreads"}.get(str(a.get("market")), str(a.get("market")))
        idx[(m[0], typ, sd)].append(t)
        stats["indexed"] += 1
    for k in idx:
        idx[k].sort()
    return idx, stats


def pin_move(h, mkmap, sid, market, line, side, t0):
    """Pinnacle's no-vig move on the alert's own number, in probability points, toward `side`."""
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return None
    typ = {"total": "totals", "spread": "spreads", "moneyline": "moneyline"}.get(str(market), str(market))
    memo = {}

    def ser(mid, oid):
        k = (mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((pin.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    for mid, (s, t_, hcap, outs) in mkmap.items():
        if s != sid or t_ != typ or mid not in pin:
            continue
        if typ != "moneyline" and line is not None and hcap is not None:
            want = float(line) if (typ == "totals" or str(side) == "1") else -float(line)   # market handicap = side 1's
            if typ == "totals":
                want = abs(want)
            if abs(float(hcap) - want) > 1e-9:
                continue
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if not a or not b:
            continue
        sa, sb = ser(mid, a), ser(mid, b)
        if not sa.s or not sb.s:
            continue

        def nv(when):
            qa, qb = sa.at(when), sb.at(when)
            if not qa or not qb or (when - min(qa[0], qb[0])) > timedelta(hours=12):
                return None
            ia, ib = 1 / qa[1], 1 / qb[1]
            return 100 * ia / (ia + ib)

        p0, p1 = nv(t0), nv(t0 + timedelta(minutes=CONFIRM_MIN))
        if p0 is None or p1 is None:
            return None
        d = p1 - p0
        return d if str(side).upper() in ("OVER", "1") else -d
    return None


def _one(item):
    fid, f, alerts = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"], cl.tp(f["start"]))
        if isinstance(h, dict) and h.get("_error"):
            return []
        out = []
        for a in alerts:
            t0 = cl.tp(a.get("alerted_utc"))
            if not t0:
                continue
            sd = side_of(a, f)
            if not sd:
                continue
            mv = pin_move(h, _MK, LG_SID[f["lg"]], a.get("market"), a.get("line"), sd, t0)
            if mv is None:
                continue
            out.append((a["_i"], mv))
        return out
    except Exception:
        return []


def main():
    mk = json.load(open(cl.MKFILE))["m"]
    raw = json.load(open(FEED))
    rows = raw if isinstance(raw, list) else (raw.get("alerts") or [])
    g = [r for r in rows if r.get("result") in ("W", "L", "P") and r.get("alerted_utc")]
    print(f"graded board alerts: {len(g)}")
    fx = fr.fixtures()
    by_lg = defaultdict(list)
    for fid, f in fx.items():
        if f.get("lg"):
            by_lg[f["lg"]].append((fid, f))
    groups, fxof = defaultdict(list), {}
    miss = 0
    for i, a in enumerate(g):
        a["_i"] = i                      # a stable id that survives the trip to a worker process
        m = fixture_for(a, by_lg)
        if not m:
            miss += 1
            continue
        fxof[m[0]] = m[1]
        groups[m[0]].append(a)           # Dec 5: keyed by fixture id - the (id, dict) tuple was unhashable
    print(f"alerts matched to a fixture: {len(g) - miss}, unmatched: {miss}, games: {len(groups)}")
    todo = [(fid, fxof[fid], al) for fid, al in groups.items()]
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    moves, done, pending, width = {}, 0, list(todo), max(1, min(3, os.cpu_count() or 2))
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(mk,))
        futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
        left = [] if width > 1 else pending[1:]
        for fu in as_completed(futs):
            try:
                for k, mv in fu.result():
                    moves[k] = mv
            except Exception:
                if width > 1:
                    left.append(futs[fu])
                continue
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {len(moves)} labelled", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            width = max(1, width // 2)
        pending = left
    print(f"alerts with a Pinnacle read: {len(moves)}  (sides now mapped to the fixture's team 1/2 - Dec 5 fix)")
    lab = []
    for a in g:
        k = a.get("_i")
        if k not in moves:
            continue
        mv = moves[k]
        a["_mv"] = mv
        a["_lab"] = "respected" if mv >= MOVE_PTS else ("opposed" if mv <= -MOVE_PTS else "ignored")
        if units(a) is not None:
            lab.append(a)
    print(f"labelled and graded: {len(lab)}")
    if not lab:
        return
    ts = sorted(a["alerted_utc"] for a in lab)
    cut = ts[len(ts) // 2]

    def rep(xs, label):
        if len(xs) < 40:
            print(f"  {label:34s} n {len(xs):5d} - too few")
            return
        u = [units(x) for x in xs]
        m, se = st.mean(u), st.stdev(u) / len(u) ** .5
        A = [units(x) for x in xs if x["alerted_utc"] < cut]
        B = [units(x) for x in xs if x["alerted_utc"] >= cut]
        both = "   <= POSITIVE IN BOTH" if A and B and st.mean(A) > 0 and st.mean(B) > 0 else ""
        print(f"  {label:34s} n {len(xs):5d}  u/play {m:+.3f} [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}]  "
              f"halves {st.mean(A) if A else 0:+.3f}/{st.mean(B) if B else 0:+.3f}{both}")

    print(f"\nSTEP 1 - DID PINNACLE RESPECT IT? (within {CONFIRM_MIN:g} min, >= {MOVE_PTS} pts)")
    print("  " + ", ".join(f"{k} {v}" for k, v in Counter(a["_lab"] for a in lab).most_common()))
    for lb in ("respected", "ignored", "opposed"):
        rep([a for a in lab if a["_lab"] == lb], lb)
    print("\n  by size of the confirming move")
    for lo, hi in ((0.5, 1), (1, 2), (2, 1e9)):
        rep([a for a in lab if lo <= a["_mv"] < hi], f"  Pinnacle moved {lo}-{hi if hi < 1e9 else '+'} pts to us")
    for lo, hi in ((-1e9, -2), (-2, -1), (-1, -0.5)):
        rep([a for a in lab if lo <= a["_mv"] < hi], f"  Pinnacle moved {abs(hi)}-{abs(lo) if lo > -1e9 else '+'} pts away")

    print("\nSTEP 2 - WHAT MARKS RESPECTED MONEY AT ALERT TIME (first half only; holdout judges)")
    D = [a for a in lab if a["alerted_utc"] < cut]
    H = [a for a in lab if a["alerted_utc"] >= cut]

    def band(v, e):
        if not isinstance(v, (int, float)):
            return "na"
        for lo, hi in zip(e, e[1:] + [1e18]):
            if lo <= v < hi:
                return f"{lo}-{hi if hi < 1e18 else '+'}"
        return "na"

    feats = {"book": lambda a: str(a.get("book")), "league": lambda a: str(a.get("league")),
             "market": lambda a: str(a.get("market")), "side": lambda a: str(a.get("side")).upper(),
             "lead": lambda a: band(a.get("lead_min"), [0, 60, 240, 720]),
             "new_money": lambda a: band(a.get("new_money"), [0, 25000, 50000, 100000, 250000]),
             "books": lambda a: str(len(a.get("surge_books") or []) if isinstance(a.get("surge_books"), list) else "na"),
             "price_rule": lambda a: str(a.get("price_rule"))}
    for name, fn in feats.items():
        vals = Counter(fn(a) for a in D)
        for v, n in vals.most_common(5):
            xs = [a for a in D if fn(a) == v]
            if len(xs) < 60:
                continue
            share = 100 * sum(1 for a in xs if a["_lab"] == "respected") / len(xs)
            hx = [a for a in H if fn(a) == v]
            hshare = 100 * sum(1 for a in hx if a["_lab"] == "respected") / len(hx) if hx else float("nan")
            print(f"  {name}={v:16s} n {len(xs):5d}  respected {share:5.1f}%  (holdout {hshare:5.1f}%, n {len(hx)})")
    base = 100 * sum(1 for a in D if a["_lab"] == "respected") / len(D)
    print(f"  baseline respected rate, first half: {base:.1f}%")

    # Dec 5 (Peter: "We need to find something with Bets board"): money in the last hour was the one thing that
    # predicted Pinnacle following. Bet it AT THE ALERT, before the move - graded at the board's own alert price.
    print("\nSTEP 3 - BET AT THE ALERT, BEFORE PINNACLE MOVES (board's own grading at the alert price)")
    allg = [a for a in g if units(a) is not None]
    lastH = [a for a in allg if isinstance(a.get("lead_min"), (int, float)) and 0 <= a["lead_min"] < 60]
    rep(allg, "all graded board alerts")
    rep(lastH, "last hour before the game")
    for lg in ("NBA", "NFL", "NCAAF", "NHL"):
        rep([a for a in lastH if a.get("league") == lg], f"last hour, {lg}")
    for m_ in ("total", "spread", "moneyline"):
        rep([a for a in lastH if a.get("market") == m_], f"last hour, {m_}")
    rep([a for a in lastH if str(a.get("side")).upper() == "OVER"], "last hour, OVER")
    rep([a for a in lastH if str(a.get("side")).upper() == "UNDER"], "last hour, UNDER")
    rep([a for a in lastH if a.get("league") == "NBA" and str(a.get("side")).upper() == "OVER"], "last hour, NBA OVER")
    rep([a for a in allg if str(a.get("side")).upper() == "OVER"], "any time, OVER")
    rep([a for a in allg if a.get("league") == "NBA" and str(a.get("side")).upper() == "OVER"], "any time, NBA OVER")


if __name__ == "__main__":
    main()
