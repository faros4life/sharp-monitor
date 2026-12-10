#!/usr/bin/env python3
"""THE LONE-OFFER TRAP - REGISTERED TEST (Dec 9, 2026; Muse registered it, Peter approved: "Have him run it").
Registration file: lone-offer-fade-test-registration-2026-12-09.md (Muse). PAPER / MEASUREMENT ONLY.

Origin: Rider at Georgetown, total 146.5. Pinnacle fair Over -101 / Under +101; Novig alone offered Under +106 (~+2.5%)
while every other book sat at or below fair on that side. Peter's read: a lone book begging you to take a side is
informed money fishing.

HYPOTHESIS: when exactly ONE venue offers a side at >= +2.0% vs Pinnacle no-vig fair (observed, exact line), the
offered side underperforms and the opposite side may carry the value.

RULES, fixed by the registration (not tuned here):
  * Universe: spreads and totals in the replay's own history cache where Pinnacle posts the EXACT line (same market id)
    at signal time. Observed only - no converted / walked rows anywhere (Dec 4 rule). No paid data.
  * Signal: at one sighting (any tick time, pre-game), ONE venue's after-fee price on a side has price-inclusive edge
    fair*net-1 >= +2.0%, AND every other venue quoting that side is at or below fair (fair*net <= 1). The first
    sighting per game + market (exact-line market id) + side is the signal; repeats are ignored.
    Interpretation (stated, not tuned): at least one other venue must be quoting the side - with no other quote there
    is no "lone" comparison. Those sightings are counted in the funnel, not graded.
  * TAKE: the offered side at the offered after-fee price. FADE: the opposite side at the best after-fee price any
    venue shows at signal time. Both flat 1.00u. A quote whose history size (limit) is 0 is ungettable: excluded from
    that arm and counted.
  * Metrics: units/play per arm with 95% CI (primary); mean price-inclusive CLV vs Pinnacle's close (secondary).
  * PASS BAR per arm: n >= 100, mean u/play > 0, 95% CI not entirely below 0, mean CLV > 0. Fail on any = dead.
    Splits are data only. A game-clustered CI and a one-per-game-direction figure are printed BESIDE the registered
    numbers (CLAUDE.md, Dec 5) - they do not change the verdict line.

Quotes older than 24 h at the sighting are ignored (same rule as lead_lag.nv_series). Reads the cache only (free).
Log: counts and units. Per-row CSV goes by private email when GMAIL_* is set.
"""
import csv
import io
import json
import os
import statistics as st
import time
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import fair_replay as fr
import hist_cache as hc
import lead_lag as ll

EDGE_MIN = 0.02
STALE = timedelta(hours=24)
VEN = list(fr.VENUES)              # hardrockbet, novig.us, prophetx, kalshi, polymarket.us
BUDGET_S = float(os.environ.get("LO_BUDGET_MIN", "") or "75") * 60
_MK = None


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("LO_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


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

    def q(book, mid, oid, t):
        x = ser(book, mid, oid).at(t)
        return x if x and t - x[0] <= STALE else None

    rows, funnel = [], {}

    def cnt(k):
        funnel[k] = funnel.get(k, 0) + 1

    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or typ not in ("spreads", "totals") or mid not in pin:
            continue
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if not a or not b:
            continue
        live = [v for v, bk in books.items() if bk and mid in bk]
        if len(live) < 2:
            continue
        pp = ll.nv_series(pin, mid, outs, typ, ser)       # [(t, 100*p_side_a)], observed, exact line
        if not pp:
            continue
        ps = ll.S(pp)
        times = {x[0] for x in pp}
        for v in live:
            for oid in (a, b):
                times |= {x[0] for x in ser(books[v], mid, oid).s}
        done = set()
        side_of = {a: ("Over" if typ == "totals" else "1"), b: ("Under" if typ == "totals" else "2")}
        for t in sorted(x for x in times if x < start):
            if len(done) == 2:
                break
            fa = ps.at(t)
            if fa is None:
                continue
            for oid, opp in ((a, b), (b, a)):
                if oid in done:
                    continue
                fair = fa / 100 if oid == a else 1 - fa / 100
                quotes = {}
                for v in live:
                    x = q(books[v], mid, oid, t)
                    if x:
                        nt = cs.net_dec(fr.VENUES[v], x[1], maker=False, league=lg)
                        if nt:
                            quotes[v] = (nt, x[2], fair * nt - 1)
                hot = [v for v, z in quotes.items() if z[2] >= EDGE_MIN]
                if len(hot) != 1:
                    continue
                lone = hot[0]
                others = [v for v in quotes if v != lone]
                if any(quotes[v][2] > 0 for v in others):
                    continue
                done.add(oid)                                   # first sighting per game+market+side
                if not others:
                    cnt("lone venue with NO other venue quoting the side (not graded)")
                    continue
                cnt("signals")
                # close: Pinnacle no-vig at the same exact line, 1 minute before the start
                cfa = ps.at(start - timedelta(minutes=1))
                cf_side = None if cfa is None else (cfa / 100 if oid == a else 1 - cfa / 100)
                fline = None if hcap is None else (hcap if (typ == "totals" or side_of[oid] == "1") else -hcap)
                oline = None if hcap is None else (hcap if (typ == "totals" or side_of[opp] == "1") else -hcap)
                base = {"fixture": fid, "mid": mid, "league": lg, "market": typ, "n1": f.get("n1"), "n2": f.get("n2"),
                        "start_utc": cl.iso(start), "signal_utc": cl.iso(t), "lone_venue": lone,
                        "offer_side": side_of[oid], "offer_line": fline, "fair_offer_side": round(fair, 4),
                        "offer_edge_pct": round(100 * quotes[lone][2], 2), "n_other_quoting": len(others),
                        "mins_to_start": round((start - t).total_seconds() / 60)}
                nt, lim, _e = quotes[lone]
                if lim is not None and lim <= 0:
                    cnt("TAKE ungettable (size 0)")
                else:
                    rows.append(dict(base, arm="TAKE", venue=lone, side=side_of[oid], line=fline,
                                     entry_dec_after_fee=round(nt, 4), entry_am_after_fee=round(cl.dec_to_am(nt)),
                                     limit=lim, close_fair=None if cf_side is None else round(cf_side, 4),
                                     clv_pct=None if cf_side is None else round(100 * (cf_side * nt - 1), 2)))
                best = None
                for v in live:
                    x = q(books[v], mid, opp, t)
                    if not x or (x[2] is not None and x[2] <= 0):
                        continue
                    n2 = cs.net_dec(fr.VENUES[v], x[1], maker=False, league=lg)
                    if n2 and (best is None or n2 > best[0]):
                        best = (n2, v, x[2])
                if best is None:
                    cnt("FADE ungettable (no live opposite quote)")
                    continue
                cfo = None if cf_side is None else 1 - cf_side
                rows.append(dict(base, arm="FADE", venue=best[1], side=side_of[opp], line=oline,
                                 entry_dec_after_fee=round(best[0], 4), entry_am_after_fee=round(cl.dec_to_am(best[0])),
                                 limit=best[2], close_fair=None if cfo is None else round(cfo, 4),
                                 clv_pct=None if cfo is None else round(100 * (cfo * best[0] - 1), 2)))
    return rows, funnel


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return [], {}, "no Pinnacle file in cache"
        h = hc.get_hist(fid, ["pinnacle"] + VEN, s)
        if isinstance(h, dict) and h.get("_error"):
            return [], {}, "history error"
        r, fu = game(fid, f, f["lg"], h, _MK, s)
        return r, fu, ("signal" if fu.get("signals") else "no signal")
    except Exception as e:
        return [], {}, f"error {type(e).__name__}"


def U(xs):
    return [(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in xs]


def stat(xs):
    if len(xs) < 2:
        return None
    u = U(xs)
    m, se = st.mean(u), st.stdev(u) / len(u) ** .5
    cv = [x["clv_pct"] for x in xs if x.get("clv_pct") is not None]
    tot, n_ = {}, {}
    for x, ui in zip(xs, u):
        tot[x["fixture"]] = tot.get(x["fixture"], 0.0) + ui
        n_[x["fixture"]] = n_.get(x["fixture"], 0) + 1
    G = len(tot)
    cse = (sum((tot[k] - m * n_[k]) ** 2 for k in tot) * G / (G - 1)) ** .5 / len(u) if G > 1 else float("nan")
    return {"n": len(u), "m": m, "lo": m - 1.96 * se, "hi": m + 1.96 * se, "tot": sum(u), "games": G,
            "clo": m - 1.96 * cse, "chi": m + 1.96 * cse, "clv": st.mean(cv) if cv else None, "nclv": len(cv)}


def line(xs, label, out, small=30):
    s = stat(xs)
    if not s or s["n"] < small:
        out.append(f"  {label:34s} n {len(xs):5d} - too few")
        return s
    out.append(f"  {label:34s} n {s['n']:5d}  u/play {s['m']:+.3f} [{s['lo']:+.3f},{s['hi']:+.3f}]  total {s['tot']:+.1f}u  "
               f"economic CLV {s['clv'] if s['clv'] is not None else float('nan'):+.2f}% (n {s['nclv']})  games {s['games']} "
               f"(clustered [{s['clo']:+.3f},{s['chi']:+.3f}])")
    return s


def verdict(s, arm):
    if not s:
        return f"  {arm}: DEAD - no graded plays"
    fails = []
    if s["n"] < 100:
        fails.append(f"n {s['n']} < 100")
    if not s["m"] > 0:
        fails.append(f"u/play {s['m']:+.3f} not > 0")
    if s["hi"] < 0:
        fails.append("95% CI entirely below 0")
    if s["clv"] is None or not s["clv"] > 0:
        fails.append(f"mean economic CLV {s['clv'] if s['clv'] is not None else float('nan'):+.2f}% not > 0")
    v = "LIVE CANDIDATE (still needs 50 forward paper plays and Muse's rerun)" if not fails else "DEAD - " + "; ".join(fails)
    extra = ("  <= the offer IS a trap: TAKE CI entirely below 0 (a finding, not a bet)"
             if arm == "TAKE" and s["hi"] < 0 else "")
    return f"  {arm}: {v}{extra}"


def main():
    t_start = time.time()
    mk = json.load(open(cl.MKFILE))["m"]
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    todo = [x for x in todo if hc.have(x[1], "pinnacle")]
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    if per > 0:
        keep = []
        for lg in fr.LEAGUES:
            keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:per]
        todo = sorted(keep, key=lambda x: x[0])
    todo.sort(key=lambda x: x[0], reverse=True)       # newest first, so a budget stop keeps the most recent games
    out = [f"LONE-OFFER TRAP - registered test (Dec 9). Cache games from {fr.FROM:%Y-%m-%d}, "
           f"{'newest ' + str(per) + '/league' if per else 'ALL cached'}: {len(todo)} games"]
    for lg in fr.LEAGUES:
        out.append(f"  {lg:6s} {sum(1 for x in todo if x[2].get('lg') == lg)} games")
    print("\n".join(out), flush=True)
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    rows, funnel, tags, done, width = [], {}, {}, 0, max(1, min(3, os.cpu_count() or 2))
    pending, stopped = list(todo), 0
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(mk,))
        futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
        left = [] if width > 1 else pending[1:]
        for fu in as_completed(futs):
            try:
                rr, ff, tg = fu.result()
            except Exception:
                if width > 1:
                    left.append(futs[fu])
                continue
            k = (futs[fu][2].get("lg"), tg)
            tags[k] = tags.get(k, 0) + 1
            rows += rr
            for a_, b_ in ff.items():
                funnel[a_] = funnel.get(a_, 0) + b_
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {funnel.get('signals', 0)} signals", flush=True)
            if time.time() - t_start > BUDGET_S:
                break
        exe.shutdown(wait=False, cancel_futures=True)
        if time.time() - t_start > BUDGET_S:
            stopped = len(todo) - done
            break
        if left and width > 1:
            width = max(1, width // 2)
        pending = left
    out = [f"games processed {done} of {len(todo)}" + (f"  (TIME BUDGET STOP: {stopped} oldest games not read)" if stopped else "")]
    out.append("WHERE EACH GAME STOPS, per league: " + "; ".join(
        f"{lg} " + ", ".join(f"{t}: {n}" for (l_, t), n in sorted(tags.items()) if l_ == lg) for lg in fr.LEAGUES))
    for r in rows:
        r["result"] = fr.settle(r)
    take = [r for r in rows if r["arm"] == "TAKE"]
    fade = [r for r in rows if r["arm"] == "FADE"]
    gt = [r for r in take if r["result"] in ("W", "L", "P")]
    gf = [r for r in fade if r["result"] in ("W", "L", "P")]
    out.append("\nFUNNEL")
    for k_, v_ in sorted(funnel.items()):
        out.append(f"  {k_}: {v_}")
    out.append(f"  TAKE rows {len(take)}, graded {len(gt)}; FADE rows {len(fade)}, graded {len(gf)} "
               f"(ungraded = no ESPN final found)")
    out.append("\nREGISTERED RESULT (flat 1.00u, signal-time after-fee prices; economic CLV vs Pinnacle close, observed)")
    st_t = line(gt, "TAKE (offered side, offered price)", out, small=2)
    st_f = line(gf, "FADE (opposite side, best price)", out, small=2)
    out.append("\nPASS BAR (n>=100, u/play>0, 95% CI not entirely <0, economic CLV>0; each arm on its own numbers)")
    out.append(verdict(st_t, "TAKE"))
    out.append(verdict(st_f, "FADE"))

    def first_dir(xs):
        seen, keep = set(), []
        for x in sorted(xs, key=lambda z: z["signal_utc"]):
            k = (x["fixture"], x["market"], x["offer_side"])
            if k not in seen:
                seen.add(k)
                keep.append(x)
        return keep
    out.append("\nONE PER GAME-DIRECTION (first signal per fixture+market type+offered direction; beside, not instead)")
    line(first_dir(gt), "TAKE", out)
    line(first_dir(gf), "FADE", out)
    out.append("\nSPLITS - DATA ONLY, no verdict on any cell")
    for arm, xs in (("TAKE", gt), ("FADE", gf)):
        for lg in fr.LEAGUES:
            line([x for x in xs if x["league"] == lg], f"{arm} {lg}", out)
        for m_ in ("spreads", "totals"):
            line([x for x in xs if x["market"] == m_], f"{arm} {m_}", out)
        for v in VEN:
            line([x for x in xs if x["lone_venue"] == v], f"{arm} lone venue {v}", out)
        for lo, hi in ((2, 3), (3, 5), (5, 1e9)):
            line([x for x in xs if lo <= x["offer_edge_pct"] < hi], f"{arm} offer edge {lo}-{hi if hi < 1e9 else '+'}%", out)
        for lo, hi in ((0, 60), (60, 360), (360, 1e9)):
            line([x for x in xs if lo <= x["mins_to_start"] < hi], f"{arm} {lo}-{hi if hi < 1e9 else '+'} min out", out)
        if xs:
            mid_ = sorted(x["start_utc"] for x in xs)[len(xs) // 2]
            line([x for x in xs if x["start_utc"] < mid_], f"{arm} first half (< {mid_[:10]})", out)
            line([x for x in xs if x["start_utc"] >= mid_], f"{arm} second half", out)
    text = "\n".join(out)
    print(text, flush=True)
    if os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD") and rows:
        buf = io.StringIO()
        keys = list(rows[0].keys())
        w = csv.DictWriter(buf, fieldnames=keys + [k for k in {kk for r in rows for kk in r} if k not in keys])
        w.writeheader()
        w.writerows(rows)
        try:
            fr.send(f"Bets VALUE LAB - LONE-OFFER TEST {now:%Y-%m-%d %H:%M}",
                    text + "\n\nPer-row CSV attached (gzip). Units only; no stakes.\n", buf.getvalue(), "lone_offer_rows.csv.gz")
            print("emailed: report + per-row CSV")
        except Exception as e:
            print(f"email failed: {type(e).__name__}")


if __name__ == "__main__":
    main()
