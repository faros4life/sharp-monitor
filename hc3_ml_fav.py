#!/usr/bin/env python3
"""HC70 / HC3 - MISPRICED MONEYLINE FAVORITES. REGISTERED TEST (Dec 10, 2026; Muse pre-registered it on Peter's order:
"find a sustainable, low-volume strategy capable of approaching a 70% win rate"). PAPER ONLY - reads stored history.

RULES, fixed by the registration (not tuned here):
  * Universe: stored games (the replay's own history cache, frcache) whose Pinnacle no-vig moneyline probability on
    the favourite is 65-75% at decision time. Observed Pinnacle prices only; both sides' last tick within 24 h.
  * Decision time: the EARLIEST stored snapshot (any Pinnacle or venue tick time) at least 2 h before the start at
    which the game is in band. One decision per game.
  * Play: the favourite, only when the best executable after-fee price across our venues (Hard Rock, Novig, ProphetX,
    Kalshi, Polymarket US) implies a win probability at least 2.0 points BELOW the Pinnacle no-vig probability at that
    same snapshot. A quote older than 24 h, or one whose history size (limit) is 0, is not executable.
  * Fees: venue schedules from clv_std.net_dec, taker. EXCEPTION, stated: Novig pre-game takers are priced at the
    MEASURED coefficient 0.03 x p(1-p) (four of four main-wallet taker fills, Dec 7-9, fit it to the cent) instead
    of the repo's 0.0, because the registration demands executable after-fee prices. The repo model is unchanged.
  * Chronology: development = start on or before Nov 30 2026 ET; validation = Dec 1 onward. Halves = the full sample
    split at its median start. Intervals: Bonferroni across the 3 HC tests, 98.33% (z = 2.394).
  * Verdict on VALIDATION: games >= 30, win rate >= 65%, ROI > 0, economic CLV >= 0, both halves ROI > -2%.
    n < 30 -> INSUFFICIENT SAMPLE.
Economic CLV = Pinnacle no-vig close (1 minute before start) x after-fee decimal - 1. Log: counts and units only.
"""
import csv
import io
import json
import math
import os
import statistics as st
import time
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import fair_replay as fr
import hist_cache as hc
import lead_lag as ll

BAND = (0.65, 0.75)
EDGE_PTS = 0.02
LEAD = timedelta(hours=2)
STALE = timedelta(hours=24)
Z = 2.394                      # two-sided 98.33%
NOVIG_TAKER_MEASURED = 0.03
VEN = list(fr.VENUES)
SPLIT = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)   # Dec 1 00:00 ET
BUDGET_S = float(os.environ.get("LO_BUDGET_MIN", "") or "100") * 60
_MK = None


def _winit(mk):
    """Dec 11: the first run (48657470981) lost its runner after 50 min with uncapped workers. Same per-worker memory
    cap as lone_offer.py, so one heavy game raises MemoryError (counted in the funnel) instead of starving the runner."""
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("LO_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def net(v, dec, lg):
    if v == "novig.us":
        return cs.net_dec(fr.VENUES[v], dec, maker=False, league=lg, coef=NOVIG_TAKER_MEASURED)
    return cs.net_dec(fr.VENUES[v], dec, maker=False, league=lg)


def game(fid, f, lg, h, mkmap, start):
    sid = fr.SID[lg]
    pin = cl.book_markets(h, "pinnacle")
    books = {v: cl.book_markets(h, v) for v in VEN}
    memo = {}

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or typ != "moneyline" or mid not in pin:
            continue
        names = {v: k for k, v in outs.items()}
        a, b = names.get("1"), names.get("2")
        if not a or not b:
            return None, "ML not two-sided"
        pp = ll.nv_series(pin, mid, outs, "moneyline", ser)
        if not pp:
            return None, "no Pinnacle no-vig ML"
        ps = ll.S(pp)
        times = {x[0] for x in pp}
        for v, bk in books.items():
            if bk and mid in bk:
                for oid in (a, b):
                    times |= {x[0] for x in ser(bk, mid, oid).s}
        for t in sorted(x for x in times if x <= start - LEAD):
            pa = ps.at(t)
            if pa is None:
                continue
            p1 = pa / 100
            fav, pf = (a, p1) if p1 >= 0.5 else (b, 1 - p1)
            if not BAND[0] <= pf <= BAND[1]:
                continue
            # decision snapshot found: one decision per game
            best = None
            for v, bk in books.items():
                if not bk or mid not in bk:
                    continue
                x = ser(bk, mid, fav).at(t)
                if not x or t - x[0] > STALE or (x[2] is not None and x[2] <= 0):
                    continue
                nd = net(v, x[1], lg)
                if nd and (best is None or nd > best[0]):
                    best = (nd, v, x[2], x[1])
            cpa = ps.at(start - timedelta(minutes=1))
            cfav = None if cpa is None else (cpa / 100 if fav == a else 1 - cpa / 100)
            side = "1" if fav == a else "2"
            row = {"fixture": fid, "league": lg, "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(start),
                   "decision_utc": cl.iso(t), "mins_to_start": round((start - t).total_seconds() / 60),
                   "market": "moneyline", "side": side, "line": None, "fair": round(pf, 4),
                   "close_fair": None if cfav is None else round(cfav, 4)}
            if best is None:
                return dict(row, play=False, why="no executable venue quote"), "in band, no quote"
            nd, v, lim, raw = best
            edge_pts = pf - 1 / nd
            row.update(venue=v, raw_dec=round(raw, 4), entry_dec_after_fee=round(nd, 4),
                       entry_am_after_fee=round(cl.dec_to_am(nd)), implied_after_fee=round(1 / nd, 4),
                       edge_pts=round(100 * edge_pts, 2), limit=lim,
                       clv_pct=None if cfav is None else round(100 * (cfav * nd - 1), 2))
            ok = edge_pts >= EDGE_PTS - 1e-12
            return dict(row, play=ok, why="" if ok else "edge < 2.0 pts"), ("PLAY" if ok else "in band, no edge")
        return None, "never in band >= 2h before start"
    return None, "no Pinnacle ML market"


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return None, "no Pinnacle file"
        h = hc.get_hist(fid, ["pinnacle"] + VEN, s)
        if isinstance(h, dict) and h.get("_error"):
            return None, "history error"
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception as e:
        return None, f"error {type(e).__name__}"


def wilson(k, n, z=Z):
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - w, c + w


def units(x):
    r = x["result"]
    return (x["entry_dec_after_fee"] - 1) if r == "W" else (0.0 if r == "P" else -1.0)


def summary(xs, label, pool=None):
    """pool = every in-band game of the same period. Dec 11: the weekly rate divided by the span between the FIRST and
    LAST PLAY, so 3 plays in 10 days read 2.1/week over a 13-week sample. The span is now the period's in-band games."""
    xs = sorted(xs, key=lambda z: z["start_utc"])
    n = len(xs)
    if n == 0:
        return [f"  {label}: n 0"], None
    u = [units(x) for x in xs]
    w = sum(1 for x in xs if x["result"] == "W")
    dec = [x for x in xs if x["result"] in ("W", "L")]
    wr = w / len(dec) if dec else float("nan")
    lo, hi = wilson(w, len(dec))
    m = st.mean(u)
    se = st.stdev(u) / n ** .5 if n > 1 else float("nan")
    cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
    cvm = st.mean(cv) if cv else None
    cvse = st.stdev(cv) / len(cv) ** .5 if len(cv) > 1 else float("nan")
    exp_w = sum(x["fair"] for x in dec)
    peak = cum = dd = 0.0
    streak = best = 0
    for ui in u:
        cum += ui
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
        streak = streak + 1 if ui < 0 else 0
        best = max(best, streak)
    avg_odds = st.mean(x["entry_dec_after_fee"] for x in xs)
    lims = [x["limit"] for x in xs if x.get("limit") is not None]
    span = sorted(x["start_utc"] for x in (pool or xs))
    t0, t1 = span[0], span[-1]
    wk = max(1.0, (cl.tp(t1) - cl.tp(t0)).total_seconds() / 604800)
    s = {"n": n, "wr": wr, "roi": m, "clv": cvm, "lo": m - Z * se, "hi": m + Z * se}
    out = [f"  {label}: games {n} (W {w}, L {len(dec) - w}, P {n - len(dec)})",
           f"     win rate {100 * wr:.1f}% [98.33% {100 * lo:.1f}, {100 * hi:.1f}]   expected wins (sum Pinnacle no-vig) "
           f"{exp_w:.1f} vs actual {w}",
           f"     avg after-fee odds {avg_odds:.3f} ({cl.dec_to_am(avg_odds):+.0f})   ROI {100 * m:+.2f}% "
           f"[98.33% {100 * (m - Z * se):+.2f}, {100 * (m + Z * se):+.2f}]   total {sum(u):+.2f}u",
           f"     economic CLV {cvm if cvm is not None else float('nan'):+.2f}% "
           f"[98.33% {(cvm or 0) - Z * cvse:+.2f}, {(cvm or 0) + Z * cvse:+.2f}] (n {len(cv)})",
           f"     max drawdown {dd:.2f}u flat   longest losing streak {best}   avg weekly opportunities {n / wk:.1f} "
           f"({t0[:10]} to {t1[:10]})",
           "     liquidity at $3,000: " + (f"median stored size (OddsPapi 'limit') {st.median(lims):,.0f}; "
                                          f"share >= 3,000: {sum(1 for l_ in lims if l_ >= 3000)}/{len(lims)}"
                                          if lims else "not measurable from stored data")]
    return out, s


def main():
    t_start = time.time()
    mk = json.load(open(cl.MKFILE))["m"]
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    todo = [x for x in todo if hc.have(x[1], "pinnacle")]
    todo.sort(key=lambda x: x[0], reverse=True)
    out = [f"HC70 / HC3 - MISPRICED ML FAVORITES (registered Dec 10). Stored games from {fr.FROM:%Y-%m-%d} with a "
           f"Pinnacle file: {len(todo)}"]
    for lg in fr.LEAGUES:
        out.append(f"  {lg:6s} {sum(1 for x in todo if x[2].get('lg') == lg)} games")
    print("\n".join(out), flush=True)
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    rows, tags, done, stopped = [], {}, 0, 0
    exe = ProcessPoolExecutor(max(1, min(3, os.cpu_count() or 2)), mp_context=mp.get_context("spawn"),
                              initializer=_winit, initargs=(mk,))
    futs = {exe.submit(_one, it): it for it in todo}
    for fu in as_completed(futs):
        try:
            r, tg = fu.result()
        except Exception:
            r, tg = None, "worker lost"
        k = (futs[fu][2].get("lg"), tg)
        tags[k] = tags.get(k, 0) + 1
        if r:
            rows.append(r)
        done += 1
        if done % 300 == 0:
            print(f"  {done} games", flush=True)
        if time.time() - t_start > BUDGET_S:
            stopped = len(todo) - done
            break
    exe.shutdown(wait=False, cancel_futures=True)
    out.append(f"games processed {done} of {len(todo)}" + (f"  (TIME BUDGET STOP: {stopped} not read)" if stopped else ""))
    out.append("FUNNEL per league: " + "; ".join(
        f"{lg} " + ", ".join(f"{t}: {n}" for (l_, t), n in sorted(tags.items()) if l_ == lg) for lg in fr.LEAGUES))
    for r in rows:
        r["result"] = fr.settle(r)
    inband = [r for r in rows if r["result"] in ("W", "L", "P")]
    plays = [r for r in inband if r["play"]]
    out.append(f"in band {len(rows)} (graded {len(inband)}); plays {sum(1 for r in rows if r['play'])} (graded {len(plays)})")
    out.append("\nCALIBRATION - every in-band game at decision time (expected = mean Pinnacle no-vig, actual = favourite win rate)")
    for lo_, hi_ in ((0.65, 0.675), (0.675, 0.70), (0.70, 0.725), (0.725, 0.7501)):
        xs = [r for r in inband if lo_ <= r["fair"] < hi_ and r["result"] in ("W", "L")]
        if xs:
            w = sum(1 for r in xs if r["result"] == "W")
            l_, h_ = wilson(w, len(xs))
            out.append(f"  {100 * lo_:.1f}-{100 * min(hi_, .75):.1f}%: n {len(xs):4d}  expected {100 * st.mean(r['fair'] for r in xs):.1f}%  "
                       f"actual {100 * w / len(xs):.1f}% [98.33% {100 * l_:.1f}, {100 * h_:.1f}]  "
                       f"(expected wins {sum(r['fair'] for r in xs):.1f} vs {w})")
        else:
            out.append(f"  {100 * lo_:.1f}-{100 * min(hi_, .75):.1f}%: n 0")
    eds = sorted(r["edge_pts"] for r in rows if r.get("edge_pts") is not None)
    if eds:
        q = lambda p: eds[min(len(eds) - 1, int(p * len(eds)))]
        out.append(f"\nEDGE DISTRIBUTION (descriptive only; best after-fee venue vs Pinnacle no-vig, points): n {len(eds)}  "
                   f"p10 {q(.1):+.2f}  p25 {q(.25):+.2f}  median {q(.5):+.2f}  p75 {q(.75):+.2f}  p90 {q(.9):+.2f}  "
                   f">= +2.0: {sum(1 for e in eds if e >= 2.0)}")
    dev = [r for r in plays if cl.tp(r["start_utc"]) < SPLIT]
    val = [r for r in plays if cl.tp(r["start_utc"]) >= SPLIT]
    out.append("\nREGISTERED RESULT (flat 1.00u, decision-time after-fee prices)")
    pool_of = {"FULL": rows, "DEVELOPMENT (start <= Nov 30)": [r for r in rows if cl.tp(r["start_utc"]) < SPLIT],
               "VALIDATION (Dec 1 on, untouched)": [r for r in rows if cl.tp(r["start_utc"]) >= SPLIT]}
    for xs, lab in ((plays, "FULL"), (dev, "DEVELOPMENT (start <= Nov 30)"), (val, "VALIDATION (Dec 1 on, untouched)")):
        o, _ = summary(xs, lab, pool_of[lab])
        out += o
    halves = []
    if plays:
        ps_ = sorted(plays, key=lambda z: z["start_utc"])
        mid = ps_[len(ps_) // 2]["start_utc"]
        for xs, lab in (([x for x in ps_ if x["start_utc"] < mid], f"FIRST HALF (< {mid[:10]})"),
                        ([x for x in ps_ if x["start_utc"] >= mid], "SECOND HALF")):
            o, s = summary(xs, lab, [r for r in rows if (r["start_utc"] < mid) == lab.startswith("FIRST")])
            out += o
            halves.append(s)
        for xs, lab in ((dev, "DEV"), (val, "VAL")):
            if len(xs) >= 2:
                m_ = sorted(xs, key=lambda z: z["start_utc"])[len(xs) // 2]["start_utc"]
                for ys, l2 in (([x for x in xs if x["start_utc"] < m_], f"{lab} first half"),
                               ([x for x in xs if x["start_utc"] >= m_], f"{lab} second half")):
                    u = [units(y) for y in ys]
                    cv = [y["clv_pct"] for y in ys if y.get("clv_pct") is not None]
                    out.append(f"  {l2}: games {len(ys)}  ROI {100 * st.mean(u):+.2f}%  economic CLV "
                               f"{st.mean(cv) if cv else float('nan'):+.2f}%")
    _, sv = summary(val, "v")
    fails = []
    if not sv or sv["n"] < 30:
        verdict = f"INSUFFICIENT SAMPLE (validation games {sv['n'] if sv else 0} < 30) - keep paper-collecting"
    else:
        if sv["wr"] < 0.65:
            fails.append(f"win rate {100 * sv['wr']:.1f}% < 65%")
        if not sv["roi"] > 0:
            fails.append(f"ROI {100 * sv['roi']:+.2f}% not > 0")
        if sv["clv"] is None or sv["clv"] < 0:
            fails.append(f"economic CLV {sv['clv'] if sv['clv'] is not None else float('nan'):+.2f}% < 0")
        for i, h_ in enumerate(halves):
            if not h_ or h_["roi"] <= -0.02:
                fails.append(f"half {i + 1} ROI {100 * h_['roi'] if h_ else float('nan'):+.2f}% not > -2%")
        verdict = "QUALIFIES" if not fails else "DOES NOT QUALIFY - " + "; ".join(fails)
    out.append(f"\nVERDICT (validation sample): {verdict}")
    out.append("\nPROVENANCE: Pinnacle = OddsPapi history 'pinnacle+30' (observed ticks, no-vig from both sides). Venue "
               "prices = OddsPapi history for Hard Rock, Novig, ProphetX, Kalshi, Polymarket US - the standing quote at "
               "the decision snapshot (last change at or before it, under 24 h old, size not 0). Universe = games in the "
               "replay's permanent store (frcache), which since Dec 7 downloads only games with Bets Board money in a "
               "BM1 market - so the stored universe is NOT every game; stated, not corrected.")
    text = "\n".join(out)
    print(text, flush=True)
    if os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD") and rows:
        buf = io.StringIO()
        keys = sorted({k for r in rows for k in r})
        w = csv.DictWriter(buf, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
        try:
            fr.send(f"Bets VALUE LAB - HC3 ML FAVORITES TEST {now:%Y-%m-%d %H:%M}",
                    text + "\n\nPer-game CSV attached (gzip). Units only; no stakes.\n", buf.getvalue(), "hc3_rows.csv.gz")
            print("emailed: report + per-game CSV")
        except Exception as e:
            print(f"email failed: {type(e).__name__}")


if __name__ == "__main__":
    main()
