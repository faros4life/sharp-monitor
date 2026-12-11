#!/usr/bin/env python3
"""12K SIGNAL STUDY - is there information in the 12K print, and how could it be captured? (Peter, Dec 11 11:26 AM:
"i know there is a edge in the thinking we just need to find it figure out how its an edge").

PRE-REGISTERED Dec 11, 2026, before any result of this script was seen. Research only, paper only, no live change.

UNIVERSE (fixed): the registered 12K trigger, unchanged - NFL moneyline print with $12k+ this-side depth on EACH of
Kalshi, Novig and ProphetX (executor.k12_qualifies), first qualifying print per matchup, first side only. HEADLINE =
the live 4-48h lead band. Prints outside it (under 4h, 48h+) are shown once, labelled EXPLORATORY, and carry no
verdict. The $12k threshold and the bands are NOT varied.

Q1 INFORMATION - at the trigger T, Pinnacle's no-vig chance for the 12K side (moneyline, and the main spread). Actual
   wins vs expected wins (the sum of those chances), z = (W - E) / sqrt(sum p(1-p)). If the 12K side does not beat
   Pinnacle's own number, the print carries no information Pinnacle lacks and Q3 cannot find an edge.
Q2 SPEED - Pinnacle's no-vig chance for the 12K side at T+5m, T+15m, T+60m and the close (start - 1m), same market and
   line, minus the chance at T, in probability points (+ = moved TOWARD the 12K side). If the market moves toward the
   print, the edge is being first; the lag in Q3 shows how much of it is left.
Q3 CAPTURE - four ways of betting the same triggers, each graded at a price that was actually quoted, after fees, with
   Novig takers charged the MEASURED 0.03 x p(1-p) (Peter, Dec 11: Novig fee counts in research and grading):
   E1  moneyline TAKEN at the best exchange 2 minutes after T (Kalshi, Novig, ProphetX, Polymarket US)
   E2  Pinnacle's main spread TAKEN at the best exchange 2 minutes after T
   E3  a resting bid at Pinnacle's no-vig fair at T, moneyline and spread - counted ONLY where Novig or Kalshi later
       offered that side at fair or better before T-30 (fill evidence; no queue model, a fill is never assumed)
   E4  the current live rule - k12_fair_bt.py, already run (Dec 10); not repeated here
Q4 SIZE (added Dec 11 11:28 AM, still before any result: Peter, "is 12k the right number" / "adjust 12k to different
   numbers depending on what is size on that exchange"). The $12k bar sits below the 25th percentile of this-side
   depth on all three books (Kalshi's figure is full-book depth in the millions), so it selects 244 of 276 NFL
   moneyline entries. Q4 re-runs Q1 and E1/E2 at FIXED bars set by each book's OWN size, with no bar chosen after
   seeing results:
     REL p50 / p75 / p90 - this-side depth at or above that book's own 50th / 75th / 90th percentile on EACH of
       Kalshi, Novig and ProphetX (percentiles of every stored NFL moneyline entry, printed in the log; full-sample
       percentiles, so the bars themselves use the whole period - descriptive, not a tradeable rule)
     ABS $25k / $50k / $100k on EACH of Novig and ProphetX (Kalshi always clears these)
   Read as a DOSE-RESPONSE: if bigger money carries information, Q1's edge over Pinnacle should rise with the bar.
   A single good cell without that pattern is noise, and no cell becomes a rule from this run.
Q5 PERSISTENCE (added Dec 11 11:31 AM, before any result of this script was read: Peter, "maybe if we look for it
   posting more than 1 day"). The 12K money STILL POSTED a fixed time after it was first seen - 6h, 12h, 24h (24h is
   Peter's idea; 6h and 12h are the dose-response). Causal: the decision time is first_seen + N hours, the money must
   not have been pulled before then, and the game must start at least 1h later. Q1 and E1/E2 are read AT THAT TIME.
   First such print per matchup, first side only. Expect very small n (16 entries reach 24h before the per-matchup
   dedupe) - reported for direction only.
VERDICT on ROI only (Peter, Dec 9). 95% intervals, both chronological halves. n per cell is small (NFL only), so the
best possible outcome here is a candidate for FORWARD PAPER tracking, never a live change.
Counts and units only in the log."""
import json
import math
import os
import statistics as st
from collections import Counter
from datetime import timedelta

import clv_ledger as cl
import exchange_lag as el
import executor as ex
import fair_replay as fr
import hist_cache as hc
import last50_report as L
import model_lab as ml
import respected as rm

LAG = timedelta(minutes=2)
if float(os.environ.get("K12_MEM_CAP_GB") or 0) > 0:      # Dec 11: a hard ceiling, so a huge game is skipped, not fatal
    import resource
    _c = int(float(os.environ["K12_MEM_CAP_GB"]) * 2**30)
    resource.setrlimit(resource.RLIMIT_AS, (_c, _c))
SPREAD_LAG = timedelta(minutes=10)
NOVIG_TAKER_MEASURED = 0.03
BOOKS = ["pinnacle", "kalshi", "novig.us", "prophetx", "polymarket.us"]
EXCH = ("novig.us", "prophetx", "kalshi", "polymarket.us")
MOVE = (("+5m", 5), ("+15m", 15), ("+60m", 60))


def band(lead_min):
    h = lead_min / 60
    return "under 4h" if h < 4 else "4-12h" if h < 12 else "12-24h" if h < 24 else "24-48h" if h < 48 else "48h+"


def feed():
    rows = L.with_archive(json.load(open("liquidity/alerts.json"))["alerts"])
    rows = [x for x in rows if isinstance(x, dict) and not x.get("artifact") and not x.get("close_suspect")
            and ex.iso_t(x.get("alerted_utc")) and str(x.get("book") or "").strip().lower() not in ex.DOGS_NOT_BETTABLE]
    rows.sort(key=lambda x: ex.iso_t(x.get("alerted_utc")))
    return rows


def nfl_ml(rows):
    return [x for x in rows if str(x.get("league") or "").upper() == "NFL" and x.get("market") == "moneyline"
            and x.get("price_american") is not None]


def pct_bars(rows):
    bars = {}
    for b in ex.K12_TRIGGER_BOOKS:
        v = sorted(ex.k12_book_depth(x, b) for x in nfl_ml(rows))
        bars[b] = {q: v[int(q / 100 * (len(v) - 1))] for q in (50, 75, 90)}
    return bars


def triggers(rows=None, pred=None):
    rows = feed() if rows is None else rows
    pred = pred or ex.k12_qualifies
    taken, out = [], []
    for x in rows:
        if str(x.get("league") or "").upper() != "NFL" or not pred(x):
            continue
        if any(ex.k12_same_game(x, t) for t in taken):
            continue
        at, s0 = ex.iso_t(x.get("alerted_utc")), ex.iso_t(x.get("start_utc"))
        if not at or not s0 or s0 <= at:
            continue
        taken.append(x)
        out.append({"x": x, "at": at, "start": s0, "band": band((s0 - at).total_seconds() / 60)})
    return out


def p_at(pm, mkmap, sid, typ, mid, side, when):
    """Pinnacle no-vig for one market at one time - the same reading ml.cands makes, for that market only (Dec 11
    speed: cands rebuilt every market of the game for each of the four move times)."""
    _, _, _, outs = mkmap[mid]
    nmo = {v: k for k, v in outs.items()}
    a, b = nmo.get("1"), nmo.get("2")
    tw = cl.two_way(pm, mid, when)
    if a not in tw or b not in tw or when - min(tw[a][1], tw[b][1]) > timedelta(hours=24):
        return None
    pa = cl.novig_p(tw[a][0], tw[b][0])
    return pa if side == "1" else 1 - pa


def best_take(h, mid, oid, t):
    """Best executable after-fee decimal at t (last tick <= t, under 24h old), Novig at the measured taker fee."""
    best = None
    for bk in EXCH:
        mk = (cl.book_markets(h, bk) or {}).get(mid) or {}
        lt = cl.last_tick((((mk.get("outcomes") or {}).get(oid) or {}).get("players") or {}).get("0"), t)
        if not lt or t - lt[0] > timedelta(hours=24):
            continue
        try:
            raw = float(lt[1].get("price"))
        except (TypeError, ValueError):
            continue
        if raw <= 1:
            continue
        dec = el.eff(bk, raw, coef=NOVIG_TAKER_MEASURED) if bk == "novig.us" else el.eff(bk, raw)
        if best is None or dec > best[0]:
            try:
                size = float(lt[1].get("limit")) if lt[1].get("limit") is not None else None
            except (TypeError, ValueError):
                size = None
            best = (dec, bk, size)
    return best


def fill_evidence(h, mid, oid, fair_dec, t0, end):
    for bk in ("novig.us", "kalshi"):
        ticks = (((cl.book_markets(h, bk) or {}).get(mid) or {}).get("outcomes") or {}).get(oid) or {}
        for tk in (ticks.get("players") or {}).get("0") or []:
            tt = cl.tp(tk.get("createdAt"))
            try:
                pr = float(tk.get("price"))
            except (TypeError, ValueError):
                continue
            if tt and t0 < tt <= end and el.eff(bk, pr) >= fair_dec - 1e-9:
                return bk
    return None


def study(t, fx_by_lg, mkmap):
    x = t["x"]
    hit = rm.fixture_for(x, fx_by_lg)
    if not hit:
        return None, "no OddsPapi fixture"
    fid, f = hit
    side = rm.side_of(x, f)
    if side not in ("1", "2"):
        return None, "side matches neither team"
    h = hc.get_hist(fid, BOOKS, t["start"])
    if isinstance(h, dict) and h.get("_error"):
        return None, "history error"
    pm = cl.book_markets(h, "pinnacle")
    if not pm:
        return None, "no Pinnacle history"
    sid, T, close_t = fr.SID["NFL"], t["at"], t["start"] - timedelta(minutes=1)
    base = {"fixture": fid, "side": side, "n1": f.get("n1"), "n2": f.get("n2"),
            "start_utc": cl.iso(t["start"]), "league": "NFL"}
    g = {"t": cl.iso(T), "band": t["band"], "fixture": fid, "side": side}
    for typ, key in (("moneyline", "ml"), ("spreads", "spr")):
        m = ml.main_of(ml.cands(pm, mkmap, sid, typ, T))
        if not m:
            continue
        p = m["pa"] if side == "1" else 1 - m["pa"]
        oid = m["a"] if side == "1" else m["b"]
        line = None if typ == "moneyline" else (m["line"] if side == "1" else -m["line"])
        res = fr.settle(dict(base, market=typ, line=line))
        if res not in ("W", "L", "P"):
            continue
        mv = {lab: p_at(pm, mkmap, sid, typ, m["mid"], side, T + timedelta(minutes=mins)) for lab, mins in MOVE}
        mv["close"] = p_at(pm, mkmap, sid, typ, m["mid"], side, close_t)
        tk = best_take(h, m["mid"], oid, T + LAG)
        fair = 1 / p
        fe = fill_evidence(h, m["mid"], oid, fair, T + LAG, t["start"] - timedelta(minutes=30))
        g[key] = {"p": p, "res": res, "mv": {k: (None if v is None else v - p) for k, v in mv.items()},
                  "pclose": mv["close"], "take": tk, "fair": fair, "rest_fill": fe}
    if "ml" not in g and "spr" not in g:
        return None, "no settled Pinnacle market at the trigger"
    return g, None


def u(res, dec):
    return 0.0 if res == "P" else (dec - 1 if res == "W" else -1.0)


def line_(rows, lab):
    """rows: list of (t, res, dec, pclose)."""
    if not rows:
        print(f"  {lab:46s} n 0")
        return
    rows = sorted(rows)
    us = [u(r, d) for _, r, d, _ in rows]
    n, mu = len(us), st.mean(us)
    se = st.stdev(us) / n ** .5 if n > 1 else float("nan")
    w = sum(r == "W" for _, r, _, _ in rows)
    lo = sum(r == "L" for _, r, _, _ in rows)
    ec = [100 * (pc * d - 1) for _, _, d, pc in rows if pc]
    hh = n // 2
    print(f"  {lab:46s} n {n:3d}  {w}-{lo}  {sum(us):+6.2f}u  ROI {100 * mu:+6.1f}% "
          f"[{100 * (mu - 1.96 * se):+.0f}, {100 * (mu + 1.96 * se):+.0f}]"
          + (f" | halves {st.mean(us[:hh]):+.3f} / {st.mean(us[hh:]):+.3f}" if n >= 10 else "")
          + (f" | avg price {st.mean(d for _, _, d, _ in rows):.3f}" )
          + (f" | econ CLV {st.mean(ec):+.2f}% (n{len(ec)})" if ec else ""))


def q1(G, key, lab):
    xs = [g[key] for g in G if key in g and g[key]["res"] in ("W", "L")]
    if not xs:
        print(f"  {lab}: n 0")
        return
    W = sum(x["res"] == "W" for x in xs)
    E = sum(x["p"] for x in xs)
    sd = math.sqrt(sum(x["p"] * (1 - x["p"]) for x in xs))
    print(f"  {lab}: n {len(xs)}  won {W}  expected {E:.1f} (Pinnacle no-vig at T)  diff {W - E:+.1f}  z {(W - E) / sd:+.2f}"
          f"  | win {100 * W / len(xs):.1f}% vs fair {100 * E / len(xs):.1f}%")


def q2(G, key, lab):
    print(f"  {lab}:")
    for k in ("+5m", "+15m", "+60m", "close"):
        v = [g[key]["mv"][k] for g in G if key in g and g[key]["mv"].get(k) is not None]
        if not v:
            continue
        se = st.stdev(v) / len(v) ** .5 if len(v) > 1 else float("nan")
        print(f"    {k:6s} n {len(v):3d}  mean move {100 * st.mean(v):+.2f} pts [{100 * (st.mean(v) - 1.96 * se):+.2f}, "
              f"{100 * (st.mean(v) + 1.96 * se):+.2f}]  toward the 12K side {sum(x > 1e-9 for x in v)}, away "
              f"{sum(x < -1e-9 for x in v)}")


_MEMO = {}
_HIST = {"fid": None, "h": None}
_get_hist = hc.get_hist


def _hist_once(fid, books, start=None):
    """Dec 11 (speed): the same game is studied under several bars; read its history once, keep only the newest."""
    if _HIST["fid"] != fid:
        _HIST["fid"], _HIST["h"] = fid, None
        _HIST["h"] = _get_hist(fid, books, start)
    return _HIST["h"]


hc.get_hist = _hist_once


def _row(lab, t, g):
    x = t["x"]
    r = {"level": lab, "key": str(x.get("key") or x.get("game")), "game": x.get("game"), "start": cl.iso(t["start"]),
         "t": g["t"], "band": g["band"], "side": g.get("side"), "fixture": g.get("fixture"),
         "depth": {b: ex.k12_book_depth(x, b) for b in ex.K12_TRIGGER_BOOKS}}
    for k in ("ml", "spr"):
        if k in g:
            v = g[k]
            r[k] = {"p": round(v["p"], 4), "res": v["res"], "fair": round(v["fair"], 4),
                    "take": [round(v["take"][0], 4), v["take"][1], v["take"][2]] if v["take"] else None,
                    "rest_fill": v["rest_fill"], "pclose": None if v["pclose"] is None else round(v["pclose"], 4),
                    "mv_close": None if v["mv"].get("close") is None else round(v["mv"]["close"], 4)}
    print("ROW " + json.dumps(r, separators=(",", ":")))


def evaluate(T, fx_by_lg, mkmap, lab="12K"):
    G, miss = [], Counter()
    for t in sorted(T, key=lambda t: (t["start"], str(t["x"].get("game") or ""))):
        k = (str(t["x"].get("key") or t["x"].get("game")), str(t["x"].get("side_label") or t["x"].get("side")),
             cl.iso(t["at"]))
        if k not in _MEMO:
            try:
                _MEMO[k] = study(t, fx_by_lg, mkmap)
            except MemoryError:
                _HIST["fid"], _HIST["h"] = None, None
                _MEMO[k] = (None, "memory ceiling hit (skipped, counted)")
            if len(_MEMO) % 10 == 0:
                print(f"  ... {len(_MEMO)} triggers studied")
        g, why = _MEMO[k]
        g = dict(g) if g else g
        if g:
            _row(lab, t, g)
        if g is None:
            miss[why] += 1
            continue
        G.append(g)
    G.sort(key=lambda g: g["t"])
    return G, miss


def triggers_persist(rows, hrs):
    taken, out = [], []
    for x in rows:
        if str(x.get("league") or "").upper() != "NFL" or not ex.k12_qualifies(x):
            continue
        fs, s0 = ex.iso_t(x.get("first_seen_utc")), ex.iso_t(x.get("start_utc"))
        if not fs or not s0:
            continue
        T = fs + timedelta(hours=hrs)
        pu = ex.iso_t(x.get("pulled_utc")) if x.get("pulled") else None
        if s0 - T < timedelta(hours=1) or (pu and pu < T):
            continue
        if any(ex.k12_same_game(x, t) for t in taken):
            continue
        taken.append(x)
        out.append({"x": x, "at": T, "start": s0, "band": band((s0 - T).total_seconds() / 60)})
    return out


def q5(rows, fx_by_lg, mkmap):
    print("\n===== Q5 PERSISTENCE - 12K money still posted N hours after first seen (decision at that time) =====")
    for hrs in (6, 12, 24):
        G, miss = evaluate(triggers_persist(rows, hrs), fx_by_lg, mkmap, f"persist {hrs}h")
        print(f"-- still posted {hrs}h after first seen: evaluable {len(G)} (not evaluable {dict(miss)}); "
              f"bands {dict(Counter(g['band'] for g in G))}")
        q1(G, "ml", "   Q1 moneyline")
        q1(G, "spr", "   Q1 main spread")
        q2(G, "ml", "   Q2 moneyline move")
        line_([(g["t"], g["ml"]["res"], g["ml"]["take"][0], g["ml"]["pclose"]) for g in G if "ml" in g and g["ml"]["take"]],
              "   E1 moneyline TAKEN at T+2m")
        line_([(g["t"], g["spr"]["res"], g["spr"]["take"][0], g["spr"]["pclose"]) for g in G if "spr" in g and g["spr"]["take"]],
              "   E2 main spread TAKEN at T+2m")


def q4(rows, fx_by_lg, mkmap):
    bars = pct_bars(rows)
    print("\n===== Q4 SIZE - fixed bars by each book's own size (dose-response; no cell is a rule) =====")
    print("  book percentiles of this-side depth, all stored NFL moneyline entries (units: thousands): "
          + "; ".join(f"{b} p50 {v[50] / 1e3:,.0f} p75 {v[75] / 1e3:,.0f} p90 {v[90] / 1e3:,.0f}" for b, v in bars.items()))
    levels = [("12K as registered", ex.k12_qualifies)]
    for q in (50, 75, 90):
        levels.append((f"REL p{q} on all three books",
                       lambda x, q=q: x.get("market") == "moneyline" and x.get("price_american") is not None
                       and all(ex.k12_book_depth(x, b) >= bars[b][q] for b in ex.K12_TRIGGER_BOOKS)))
    for a in (25000, 50000, 100000):
        levels.append((f"ABS {a // 1000}k on Novig and ProphetX",
                       lambda x, a=a: x.get("market") == "moneyline" and x.get("price_american") is not None
                       and all(ex.k12_book_depth(x, b) >= a for b in ("novig", "prophetx"))))
    for lab, pred in levels:
        G, _ = evaluate(triggers(rows, pred), fx_by_lg, mkmap, lab)
        H = [g for g in G if g["band"] in ("4-12h", "12-24h", "24-48h")]
        print(f"-- {lab}: first prints 4-48h evaluable {len(H)}")
        q1(H, "ml", "   Q1 moneyline")
        q1(H, "spr", "   Q1 main spread")
        line_([(g["t"], g["ml"]["res"], g["ml"]["take"][0], g["ml"]["pclose"]) for g in H if "ml" in g and g["ml"]["take"]],
              "   E1 moneyline TAKEN at T+2m")
        line_([(g["t"], g["spr"]["res"], g["spr"]["take"][0], g["spr"]["pclose"]) for g in H if "spr" in g and g["spr"]["take"]],
              "   E2 main spread TAKEN at T+2m")


PARTS = {x.strip() for x in (__import__("os").environ.get("K12_PARTS") or "core,size,persist").split(",") if x.strip()}


def main():
    rows = feed()
    T = triggers(rows)
    fx = fr.fixtures()
    fx_by_lg = {"NFL": [(k, v) for k, v in fx.items() if v.get("lg") == "NFL"]}
    mkmap = json.load(open(cl.MKFILE))["m"]
    # Dec 11 (memory + speed): only the NFL moneyline and spread markets are read from each game's history - the
    # study uses nothing else, and the full files (every alternate total, prop and tick) are what sank three runners.
    hc.KEEP_MIDS = {str(mid) for mid, (s_, t_, _, _) in mkmap.items() if s_ == fr.SID["NFL"] and t_ in ("moneyline", "spreads")}
    if "core" in PARTS:
        G, miss = evaluate(T, fx_by_lg, mkmap)
        head = [g for g in G if g["band"] in ("4-12h", "12-24h", "24-48h")]
        expl = [g for g in G if g not in head]
        print(f"12K SIGNAL STUDY (pre-registered Dec 11): {len(T)} first prints; evaluable {len(G)} "
              f"(4-48h headline {len(head)}, outside it {len(expl)}); not evaluable {dict(miss)}")
        print(f"  bands: {dict(Counter(g['band'] for g in G))} | history cache hits {hc.STATS.get('hit')}, "
              f"downloads {hc.STATS.get('miss')}")
        for nm, S in (("HEADLINE 4-48h", head), ("EXPLORATORY - outside 4-48h (no verdict)", expl)):
            print(f"\n===== {nm} =====")
            print("Q1 INFORMATION - does the 12K side beat Pinnacle's own number at the trigger?")
            q1(S, "ml", "moneyline")
            q1(S, "spr", "main spread")
            print("Q2 SPEED - Pinnacle's no-vig move for the 12K side after the trigger (+ = toward it)")
            q2(S, "ml", "moneyline")
            q2(S, "spr", "main spread")
            print("Q3 CAPTURE - executable, after fees (Novig taker 0.03 x p(1-p))")
            for key, nmk in (("ml", "moneyline"), ("spr", "main spread")):
                xs = [g for g in S if key in g]
                line_([(g["t"], g[key]["res"], g[key]["take"][0], g[key]["pclose"]) for g in xs if g[key]["take"]],
                      f"E{1 if key == 'ml' else 2} {nmk} TAKEN at T+2m")
                line_([(g["t"], g[key]["res"], g[key]["fair"], g[key]["pclose"]) for g in xs if g[key]["rest_fill"]],
                      f"E3 {nmk} rest at fair, FILL EVIDENCED")
                print(f"     {nmk}: no exchange quote at T+2m {sum(1 for g in xs if not g[key]['take'])}; "
                      f"rested without fill evidence {sum(1 for g in xs if not g[key]['rest_fill'])}")
            if nm.startswith("HEADLINE"):
                for b_ in ("4-12h", "12-24h", "24-48h"):
                    xs = [g for g in S if g["band"] == b_ and "ml" in g and g["ml"]["take"]]
                    line_([(g["t"], g["ml"]["res"], g["ml"]["take"][0], g["ml"]["pclose"]) for g in xs],
                          f"  E1 moneyline taken, band {b_}")
                fav = [g for g in S if "ml" in g and g["ml"]["take"] and g["ml"]["p"] >= 0.5]
                dog = [g for g in S if "ml" in g and g["ml"]["take"] and g["ml"]["p"] < 0.5]
                line_([(g["t"], g["ml"]["res"], g["ml"]["take"][0], g["ml"]["pclose"]) for g in fav],
                      "  E1 moneyline taken, 12K side FAVOURITE (descriptive)")
                line_([(g["t"], g["ml"]["res"], g["ml"]["take"][0], g["ml"]["pclose"]) for g in dog],
                      "  E1 moneyline taken, 12K side UNDERDOG (descriptive)")
                print("  E1 venues:", dict(Counter(g["ml"]["take"][1] for g in S if "ml" in g and g["ml"]["take"])))
    if "size" in PARTS:
        q4(rows, fx_by_lg, mkmap)
    if "persist" in PARTS:
        q5(rows, fx_by_lg, mkmap)


if __name__ == "__main__":
    main()
