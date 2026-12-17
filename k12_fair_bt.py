#!/usr/bin/env python3
"""12K - THE EXACT LIVE RULE, both execution paths (Peter, Dec 10 4:20 PM: "We cannot call this an exact live-rule
backtest when most qualifying opportunities could not be evaluated under the current configuration").

Selection is the executor's own code (k12_qualifies, k12_same_game, k12_spread_play): NFL moneyline print with $12k+
this-side depth on EACH of Kalshi, Novig and ProphetX, first qualifying print per matchup, first side only, lead 4-48h.
No look-ahead: the spread entry is chosen only from feed rows that existed by the trigger + EXEC_LAG.

PATH A - a spread entry existed: the bet is that entry (direct, or the mirrored complement), at its venue's AFTER-FEE
  price, graded from the entry's own result (mirrored = inverted).
PATH B - no spread entry (the Dec 9 Pinnacle-fair rule): Pinnacle's MAIN spread at the trigger (largest limit, from the
  OddsPapi history), the team's no-vig fair at that line. The bot TAKES only where an executable exchange (Kalshi,
  Novig, ProphetX, Polymarket US) shows that exact line at an after-fee price at or better than fair, ZERO tolerance,
  read EXEC_LAG after the trigger. Otherwise it RESTS a bid at fair - a fill is never assumed: rested plays are counted
  and shown separately, labelled IF FILLED, and never enter the headline.
Graded on ESPN finals (fair_replay.settle). Economic CLV = Pinnacle no-vig close at that line x entry - 1; market-movement
CLV = close fair / fair at the trigger - 1 (Path B only, where a fair at the trigger exists).
History: the stored copy (frstore) first; missing games are fetched (non-billable /historical-odds) and saved after.
Counts and units only in the log."""
import json
import os
import statistics as st
import sys
from collections import Counter
from datetime import timedelta

import clv_ledger as cl
import clv_std as cs
import executor as ex
import fair_replay as fr
import hist_cache as hc
import last50_report as L
import model_lab as ml
import respected as rm

EXEC_LAG = timedelta(minutes=int(os.environ.get("K12_EXEC_LAG_MIN", "") or "2"))
SPREAD_LAG = timedelta(minutes=10)
BOOKS = ["pinnacle", "kalshi", "novig.us", "prophetx", "polymarket.us"]
VEN = {"kalshi": "kalshi", "novig": "novig", "prophetx": "prophetx", "polymarket_us": "polymarket_us",
       "polymarket.us": "polymarket_us"}


def am2dec(am):
    am = float(am)
    return 1 + (am / 100 if am > 0 else 100 / -am)


def triggers():
    rows = L.with_archive(json.load(open("liquidity/alerts.json"))["alerts"])
    rows = [x for x in rows if isinstance(x, dict) and not x.get("artifact") and not x.get("close_suspect")
            and ex.iso_t(x.get("alerted_utc")) and str(x.get("book") or "").strip().lower() not in ex.DOGS_NOT_BETTABLE]
    rows.sort(key=lambda x: ex.iso_t(x.get("alerted_utc")))
    nfl = [x for x in rows if str(x.get("league") or "").upper() == "NFL"]
    taken, out, why = [], [], Counter()
    for x in nfl:
        if not ex.k12_qualifies(x):
            continue
        if any(ex.k12_same_game(x, t) for t in taken):
            why["repeat print (first side stays)"] += 1
            continue
        at, s0 = ex.iso_t(x.get("alerted_utc")), ex.iso_t(x.get("start_utc"))
        if not at or not s0 or s0 <= at:
            why["time unreadable"] += 1
            continue
        lead = (s0 - at).total_seconds() / 60
        # Dec 16 (12K v3 keep/skip, Muse item 6): the live v3 test, ranked against the EARLIER first prints only (causal)
        v3ok, v3why, _r = ex.k12_v3_ranks(x, list(taken))
        v3 = "unrankable" if "fewer than" in v3why else ("keep" if v3ok else "skip")
        taken.append(x)
        if not (ex.K12_LEAD_LO <= lead < ex.K12_LEAD_HI):
            why["first print outside 4-48h"] += 1
            continue
        seen = [r for r in nfl if ex.iso_t(r.get("alerted_utc")) <= at + SPREAD_LAG]
        spr, note = ex.k12_spread_play(seen, x)
        out.append({"x": x, "at": at, "start": s0, "lead": lead, "spr": spr, "note": note,
                    "band": "4-12h" if lead < 720 else ("12-24h" if lead < 1440 else "24-48h"), "v3": v3})
    return out, why, len(taken)


def path_a(t):
    spr, note = t["spr"], t["note"]
    res = spr.get("result")
    if note == "mirrored":
        res = {"W": "L", "L": "W", "P": "P"}.get(res)
    if res not in ("W", "L", "P"):
        return None
    bk = VEN.get(str(spr.get("book") or "").strip().lower())
    d = am2dec(spr.get("price_american"))
    d = cs.net_dec(bk, d, maker=False, league="NFL") if bk else d
    g = {"path": "A spread print", "res": res, "dec": d, "econ": None, "mm": None, "econ_src": None}
    # Dec 16 (Peter: economic CLV on the kept fills): Pinnacle's no-vig close on the SAME line the print was bet at.
    # VERIFIED only when Pinnacle quoted that exact line at the close; otherwise it is left out (never modelled here).
    try:
        if FXREF:
            x = t["x"]
            hit = rm.fixture_for(x, FXREF["fx"])
            if hit:
                fid, f = hit
                side = rm.side_of(x, f)
                ln = spr.get("line")
                if side in ("1", "2") and ln is not None:
                    # mirrored = "NOT <team> wins by over L": the bet is <team> -L, exactly as executor.k12_spread_play
                    # prices it (line = -abs(L)). Dec 17: negating the stored line instead flipped it to +L, which looked
                    # up the wrong alternate and produced the +42% CLV on Carolina vs Green Bay.
                    line = float(ln) if note != "mirrored" else -abs(float(ln))
                    h = hc.get_hist(fid, ["pinnacle"], t["start"])   # Pinnacle only: all books per game blew the runner's memory
                    pm = cl.book_markets(h, "pinnacle") if not (isinstance(h, dict) and h.get("_error")) else None
                    if pm:
                        cc = ml.cands(pm, FXREF["mkmap"], fr.SID["NFL"], "spreads", t["start"] - timedelta(minutes=1))
                        want = line if side == "1" else -line          # cands lines are team 1's handicap
                        ex_ = next((c for c in cc if abs(c["line"] - want) < 1e-9), None)
                        if ex_:
                            pc = ex_["pa"] if side == "1" else 1 - ex_["pa"]
                            g.update(econ=100 * (pc * d - 1), econ_src="verified", pclose=pc)
                        else:
                            g["econ_src"] = "no exact-line Pinnacle close"
    except Exception as e_:
        g["econ_src"] = f"close unreadable ({type(e_).__name__})"
    return g


FXREF = {}


def path_b(t, fx_by_lg, mkmap):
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
    sid = fr.SID["NFL"]
    c = ml.cands(pm, mkmap, sid, "spreads", t["at"])
    m = ml.main_of(c)
    if not m:
        return None, "no Pinnacle spread at the trigger"
    p = m["pa"] if side == "1" else 1 - m["pa"]
    line = m["line"] if side == "1" else -m["line"]
    oid = m["a"] if side == "1" else m["b"]
    fair_dec = 1 / p
    exb = ml.ex_best(h, mkmap, m["mid"], oid, t["at"] + EXEC_LAG)
    cc = ml.cands(pm, mkmap, sid, "spreads", t["start"] - timedelta(minutes=1))
    pc = ml.close_p(cc, "spreads", m["line"], side == "1", "NFL")
    pc_src = ml.CLOSE_SRC[0] if pc is not None else None   # Dec 16: "exact" (verified) or "modelled" close
    r = {"fixture": fid, "market": "spreads", "side": side, "line": line, "n1": f.get("n1"), "n2": f.get("n2"),
         "start_utc": cl.iso(t["start"]), "league": "NFL"}
    res = fr.settle(r)
    if res not in ("W", "L", "P"):
        return None, "not settled"
    took = bool(exb) and exb[0] >= fair_dec - 1e-9
    d = exb[0] if took else fair_dec
    filled = None
    if not took:
        # Dec 10 (fill check): a resting bid at fair (Novig / Kalshi - the only resting venues) is evidenced as FILLED when
        # that venue later OFFERED our side at fair or better, after its fee, before the bid expires (T-30). No offer at
        # that level = no evidence of a fill, and the play stays out. Ticks are change-only, so this is the evidence we
        # have, not a queue model.
        end = t["start"] - timedelta(minutes=30)
        for bk in ("novig.us", "kalshi"):
            ticks = (((cl.book_markets(h, bk) or {}).get(m["mid"]) or {}).get("outcomes") or {}).get(oid) or {}
            for tk in (ticks.get("players") or {}).get("0") or []:
                tt = cl.tp(tk.get("createdAt"))
                try:
                    pr = float(tk.get("price"))
                except (TypeError, ValueError):
                    continue
                if tt and t["at"] + EXEC_LAG < tt <= end and ml.el.eff(bk, pr) >= fair_dec - 1e-9:
                    filled = bk if filled is None else filled
                    break
    path = "B fair - TAKEN" if took else ("B fair - RESTED, fill evidenced" if filled else "B fair - RESTED, no fill evidence")
    return {"path": path, "res": res, "dec": d,
            "venue": exb[1] if took else None, "econ": None if pc is None else 100 * (pc * d - 1),
            "mm": None if pc is None else 100 * (pc / p - 1), "line": line,
            "econ_src": {"exact": "verified", "modelled": "MODELLED"}.get(pc_src), "pclose": pc}, None


def u(g):
    return 0.0 if g["res"] == "P" else (g["dec"] - 1 if g["res"] == "W" else -1.0)


def line_(xs, lab):
    if not xs:
        print(f"  {lab:44s} n 0")
        return
    us = [u(g) for g in xs]
    n, m = len(us), st.mean(us)
    se = st.stdev(us) / n ** .5 if n > 1 else float("nan")
    w = sum(g["res"] == "W" for g in xs)
    lo = sum(g["res"] == "L" for g in xs)
    h = n // 2
    ec = [g["econ"] for g in xs if g.get("econ") is not None]
    mm = [g["mm"] for g in xs if g.get("mm") is not None]
    print(f"  {lab:44s} n {n:3d}  {w}-{lo}  {sum(us):+6.2f}u  ROI {100 * m:+6.1f}% [{100 * (m - 1.96 * se):+.0f}, "
          f"{100 * (m + 1.96 * se):+.0f}]"
          + (f" | halves {st.mean(us[:h]):+.3f} / {st.mean(us[h:]):+.3f}" if n >= 10 else "")
          + (f" | econ CLV {st.mean(ec):+.2f}% (n{len(ec)})" if ec else "")
          + (f" | mkt-move CLV {st.mean(mm):+.2f}% (n{len(mm)})" if mm else ""))


def main():
    T, why, nfirst = triggers()
    fx = fr.fixtures()
    fx_by_lg = {"NFL": [(k, v) for k, v in fx.items() if v.get("lg") == "NFL"]}
    mkmap = json.load(open(cl.MKFILE))["m"]
    FXREF.update(fx=fx_by_lg, mkmap=mkmap)
    G, miss = [], Counter()
    for t in T:
        if t["spr"] is not None:
            g = path_a(t)
            if g is None:
                miss["A: spread entry not graded"] += 1
                continue
        else:
            g, w = path_b(t, fx_by_lg, mkmap)
            if g is None:
                miss["B: " + w] += 1
                continue
        g.update(t=cl.iso(t["at"]), band=t["band"], v3=t["v3"])
        G.append(g)
        x = t["x"]   # Dec 11: one ROW per play, so the live rule can be compared with other methods on identical games
        print("ROW " + json.dumps({"level": "LIVE RULE", "key": str(x.get("key") or x.get("game")), "game": x.get("game"),
                                   "start": x.get("start_utc"), "t": g["t"], "band": g["band"], "path": g.get("path"),
                                   "res": g.get("res"), "dec": g.get("dec"), "venue": g.get("venue"),
                                   "pclose": g.get("pclose"), "econ": g.get("econ"), "econ_src": g.get("econ_src") or ("verified" if g.get("econ") is not None else None),
                                   "v3": t.get("v3")}, separators=(",", ":"), default=str))
    G.sort(key=lambda g: g["t"])
    print(f"12K EXACT LIVE RULE: {nfirst} qualifying first prints; in the 4-48h band {len(T)}; skipped {dict(why)}")
    print(f"  not evaluable: {dict(miss)} | history cache hits {hc.STATS.get('hit')}, downloads {hc.STATS.get('miss')}")
    head = [g for g in G if "RESTED" not in g["path"]]
    rest = [g for g in G if "RESTED" in g["path"]]
    fev = [g for g in rest if g["path"].endswith("fill evidenced")]
    print("HEADLINE - plays the bot would actually have placed (A + B taken)")
    line_(head, "all")
    for b in ("4-12h", "12-24h", "24-48h"):
        line_([g for g in head if g["band"] == b], "  band " + b)
    line_([g for g in head if g["path"].startswith("A")], "  path A - spread print")
    line_([g for g in head if g["path"].startswith("B")], "  path B - Pinnacle fair, taken at fair or better")
    line_([g for g in head if g["t"] < "2026-11-28T20"], "  before 12K went live (Nov 28)")
    line_([g for g in head if g["t"] >= "2026-11-28T20"], "  since 12K went live")
    line_([g for g in head if g["t"] >= "2026-12-09T20"], "  since the fair rule (Dec 9 3 PM)")
    print(f"NOT IN THE HEADLINE - fair-path bids that would have RESTED at fair: {len(rest)} (a fill is never assumed)")
    line_(rest, "  IF ALL FILLED at fair (hypothetical, labelled)")
    line_(fev, "  rested, FILL EVIDENCED (Novig/Kalshi offered fair+ before T-30)")
    line_([g for g in rest if g not in fev], "  rested, NO fill evidence (would not have filled)")
    print("WITH EVIDENCED FILLS - placed (A + B taken) plus rested bids with fill evidence, graded at fair")
    allp = sorted(head + fev, key=lambda g: g["t"])
    line_(allp, "all")
    for b_ in ("4-12h", "12-24h", "24-48h"):
        line_([g for g in allp if g["band"] == b_], "  band " + b_)
    line_([g for g in allp if g["t"] < "2026-11-28T20"], "  before 12K went live (Nov 28)")
    line_([g for g in allp if g["t"] >= "2026-11-28T20"], "  since 12K went live")
    print("  takes by venue:", dict(Counter(g.get("venue") for g in head if g["path"].startswith("B"))))
    print("12K v3 SPLIT (Dec 16) - the live v3 money test, causal ranks; same graded plays as above")
    for lab, gs in (("placed (A + B taken)", head), ("with evidenced fills", allp)):
        for v in ("keep", "skip", "unrankable"):
            line_([g for g in gs if g.get("v3") == v], f"  {lab:22s} v3 {v}")
    print("  v3 counts over all evaluable first prints:", dict(Counter(t["v3"] for t in T)))


if __name__ == "__main__":
    main()
