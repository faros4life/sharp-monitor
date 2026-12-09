#!/usr/bin/env python3
"""EARLY BOARD - one history replay, paper only (Dec 9, 2026).

Muse proposed it; Peter relayed the recommendation to run the reduced version (9:07 AM ET). Registration, as amended
before the run: the quality filter (poster's beat-close tier) is DROPPED because board calls carry no poster - they
are anonymous exchange money. The hypothesis is the early-and-unmoved slice alone. Fail on any element and it is
dead; a substitute filter would be a new registration, not a slice of this one.

FIXED BEFORE ANY RESULT WAS SEEN (nothing below is tuned):
  Population  every frozen Bets Board call (board/calls.json) tagged PLAY or LEAN with a W/L/P result, joined to its
              own liquidity alert by the exact key|alerted_utc (board_build.backfill_results' join). Leagues with a
              Pinnacle score path: NBA, NFL, NCAAF, NCAAB, NHL. Artifact / close_suspect alerts excluded.
  Early       posted LEAD_H (2) hours or more before the fixture's listed start.
  Unmoved     Pinnacle's no-vig win chance for the call's side AT THE CALL'S OWN NUMBER, read at the call time, is
              within UNMOVED_PTS (1.5 points, pin_moves.PIN_MIN, the repo's existing definition of a move) of
              Pinnacle's first verified read at that number. Both reads must be verified same-line (clv_std).
  Entry       the call's own recorded price at its own venue, after that venue's taker fee (clv_std.net_dec).
  CLV         (Pinnacle no-vig close x entry decimal - 1) x 100; close VERIFIED same-line and no older than 60 min
              (lane2_search's standard). Observed rows only - no converted closes.
  Units       1u flat at the entry decimal, the call's own result.
  Dedupe      first qualifying call per fixture + market + side (games counted once).
  Intervals   95% bootstrap, resampled by fixture (B=4000, seed 7).
  PASS        n >= 100 AND mean CLV > 0 AND the units-per-play 95% interval does not cross below zero
              (Muse's pre-registered wording: "CI on units not crossing below zero"). The amended note's wording
              ("CI not entirely below zero") is weaker; the result is printed under both so the difference is visible.
              n < 100 after the joins is INSUFFICIENT DATA, not a pass and not a fail.

Read-only: reads the repo, the restored OddsPapi history cache and the cached fixtures. No API key is passed, so no
credits are spent. Nothing is written, sent, ordered or switched. Prints counts, units and percentages only.
"""
import collections
import gzip
import json
import os
import random
import sys
from datetime import timedelta

sys.path.insert(0, os.getcwd())

CALLS = "board/calls.json"
FEEDS = ("liquidity/alerts.json", "liquidity-extra/alerts.json")
LEAGUES = ("NBA", "NFL", "NCAAF", "NCAAB", "NHL")
LEAD_H = 2.0
UNMOVED_PTS = 1.5
CLOSE_AGE_CAP = 60
N_MIN = 100
B_BOOT, SEED = 4000, 7
BOOK = {"kalshi": "kalshi", "novig": "novig.us", "prophetx": "prophetx"}   # "polymarket" here is GLOBAL: not bettable from
# the US, clv_std refuses to price it (CLAUDE.md) - those calls are excluded and counted, never priced as Polymarket US
MAX_OPEN_STEPS = 600


def am_dec(a):
    a = float(a)
    return 1 + (a / 100 if a > 0 else 100 / -a)


def units(res, dec):
    return (dec - 1) if res == "W" else (-1.0 if res == "L" else 0.0)


def bet_text(a):
    sd, ln, mk = a.get("side"), a.get("line"), a.get("market")
    if mk == "total" and sd in ("OVER", "UNDER") and ln is not None:
        return f"{'Over' if sd == 'OVER' else 'Under'} {ln:g}"
    if mk == "moneyline" and sd:
        return f"{sd} ML"
    return None


def unmoved(p_open, p_now, pts=UNMOVED_PTS):
    return abs(p_now - p_open) * 100 < pts


def dedupe(rows):
    """First qualifying call per fixture + market + side (rows carry fid, mk, side, t0)."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["t0"]):
        k = (r["fid"], r["mk"], r["side"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def boot_ci(rows, key, B=B_BOOT, seed=SEED):
    """(mean, lo, hi) of rows[key], resampling whole fixtures."""
    by = collections.defaultdict(list)
    for r in rows:
        by[r["fid"]].append(r[key])
    fids = list(by)
    if not fids:
        return None, None, None
    n = sum(len(v) for v in by.values())
    mean = sum(sum(v) for v in by.values()) / n
    rnd = random.Random(seed)
    ms = []
    for _ in range(B):
        s = c = 0
        for _ in fids:
            v = by[fids[rnd.randrange(len(fids))]]
            s += sum(v)
            c += len(v)
        ms.append(s / c)
    ms.sort()
    return mean, ms[int(0.025 * B)], ms[int(0.975 * B) - 1]


def verdict(n, clv_mean, u_lo, u_hi):
    """(registered, amended-wording) verdict strings."""
    if n < N_MIN:
        return "INSUFFICIENT DATA", "INSUFFICIENT DATA"
    reg = "PASS" if (clv_mean is not None and clv_mean > 0 and u_lo is not None and u_lo >= 0) else "FAIL"
    amd = "PASS" if (clv_mean is not None and clv_mean > 0 and u_hi is not None and u_hi > 0) else "FAIL"
    return reg, amd


def tick_times(pm, mids, until):
    ts = set()
    for mid in mids:
        for o in ((pm.get(str(mid)) or {}).get("outcomes") or {}).values():
            for t in ((o.get("players") or {}).get("0") or []):
                ct = cl.tp(t.get("createdAt"))
                if ct and ct <= until:
                    ts.add(ct)
    return sorted(ts)


def our_mids(mkmap, pm, lg, mk, line):
    sid = cl.SCORE_SPORT[lg]
    if mk == "moneyline":
        return [cl.ML_MARKET[sid]]
    return [mid for mid, (s, t, hcap, _o) in mkmap.items()
            if s == sid and t == "totals" and mid in pm and line is not None and abs(float(hcap) - float(line)) < 1e-9]


def opening_read(b, f, pm, mkmap, lg, mids, t0):
    """Pinnacle's first verified same-line read at our number: close_for only changes at a tick, so walking the
    tick times in order finds it exactly."""
    for i, ts in enumerate(tick_times(pm, mids, t0)):
        if i >= MAX_OPEN_STEPS:
            break
        r, _ = cl.close_for(b, f, pm, mkmap, ts, lg)
        if r and cs.close_verified(r.get("how")):
            return r, ts
    return None, None


def build():
    C = json.load(open(CALLS)).get("calls") or {}
    idx = {}
    for fn in FEEDS:
        try:
            d = json.load(open(fn))
        except Exception:
            continue
        for x in (d.get("alerts") if isinstance(d, dict) else d) or []:
            if isinstance(x, dict):
                idx.setdefault(f"{x.get('key') or ''}|{x.get('alerted_utc') or ''}", x)
    st = {"billable": {}}
    prev = cl.tb.dec(json.load(open(cl.STATE)))
    st["fixtures"] = dict(prev.get("fixtures") or {})
    for k in ("fx_last", "tid", "tname"):
        if prev.get(k) is not None:
            st[k] = prev[k]
    mkmap = json.load(open("clv/markets.json"))["m"]
    F = collections.Counter()
    rows, byfid = [], collections.defaultdict(list)
    for k, e in C.items():
        if e.get("call") not in ("PLAY", "LEAN") or e.get("result") not in ("W", "L", "P"):
            continue
        F["graded PLAY/LEAN calls"] += 1
        a = idx.get(k)
        if not a:
            F["x no alert match"] += 1
            continue
        if a.get("artifact") or a.get("close_suspect"):
            F["x artifact/suspect alert"] += 1
            continue
        lg, mk = a.get("league"), a.get("market")
        if lg not in LEAGUES or mk not in ("moneyline", "total"):
            F["x league/market without a Pinnacle path"] += 1
            continue
        if (e.get("book") or "") not in BOOK:
            F["x venue not priceable (" + str(e.get("book")) + ")"] += 1
            continue
        bt = bet_text(a)
        if not bt or e.get("price") is None:
            F["x bet/price unreadable"] += 1
            continue
        b = {"bet": bt, "league": lg, "game": (a.get("game") or "").split(":")[0],
             "game_start": a.get("start_utc"), "book": a.get("book")}
        tms = nn.teams_of(a)
        if tms:
            b["teams"] = tms
        fid = cl.find_fixture(st, b)
        if not fid:
            F["x no fixture matched"] += 1
            continue
        r = {"fid": fid, "a": a, "e": e, "b": b, "lg": lg, "mk": mk, "t0": cl.tp(e["at"]),
             "side": (a.get("side") or "").upper(), "res": e["result"], "call": e["call"]}
        byfid[fid].append(r)
    for fid, rs in byfid.items():
        f = st["fixtures"][fid]
        start = cl.tp(f.get("start"))
        for r in rs:
            r["lead_h"] = (start - r["t0"]).total_seconds() / 3600 if start and r["t0"] else None
        early = [r for r in rs if r["lead_h"] is not None and r["lead_h"] >= LEAD_H]
        F["x posted under 2h (or no start)"] += len(rs) - len(early)
        if not early:
            continue
        p = hc._path(fid, "pinnacle")
        if not os.path.exists(p):
            F["x no Pinnacle history cached"] += len(early)
            continue
        try:
            pm = cl.book_markets({"bookmakers": {"pinnacle": json.load(gzip.open(p, "rt"))}}, "pinnacle")
        except Exception:
            F["x Pinnacle history unreadable"] += len(early)
            continue
        for r in early:
            b, lg, t0 = r["b"], r["lg"], r["t0"]
            c, _ = cl.close_for(b, f, pm, mkmap, start, lg)
            if not c or not cs.close_verified(c.get("how")) or (c.get("age_min") or 0) > CLOSE_AGE_CAP:
                F["x no verified same-line Pinnacle close"] += 1
                continue
            p0, _ = cl.close_for(b, f, pm, mkmap, t0, lg)
            if not p0 or not cs.close_verified(p0.get("how")):
                F["x no same-line Pinnacle read at call time"] += 1
                continue
            po, t_open = opening_read(b, f, pm, mkmap, lg, our_mids(mkmap, pm, lg, r["mk"], r["a"].get("line")), t0)
            if not po:
                F["x no Pinnacle opening read at our number"] += 1
                continue
            nd = cs.net_dec(BOOK[r["e"]["book"]], am_dec(r["e"]["price"]), league=lg)
            if not nd:
                F["x fee model has no price"] += 1
                continue
            r.update(p_open=po["p"], p_call=p0["p"], move_pts=round((p0["p"] - po["p"]) * 100, 3),
                     unmoved=unmoved(po["p"], p0["p"]), nd=nd, clv=100 * (c["p"] * nd - 1), u=units(r["res"], nd),
                     beat=c["p"] * nd > 1, open_lead_h=(start - t_open).total_seconds() / 3600)
            rows.append(r)
            F["usable (early, Pinnacle open/call/close read)"] += 1
    return rows, F


def summary(tag, rows):
    n = len(rows)
    if not n:
        return f"{tag}: n=0", None
    w = sum(r["res"] == "W" for r in rows)
    lo_ = sum(r["res"] == "L" for r in rows)
    pu = n - w - lo_
    cm, clo, chi = boot_ci(rows, "clv")
    um, ulo, uhi = boot_ci(rows, "u")
    beat = sum(r["beat"] for r in rows)
    games = len({r["fid"] for r in rows})
    txt = (f"{tag}: n={n} ({games} games) {w}-{lo_}-{pu} | CLV {cm:+.2f}% [{clo:+.2f}, {chi:+.2f}] beat close {beat}/{n} | "
           f"units {sum(r['u'] for r in rows):+.2f}u = {um:+.3f}/play [{ulo:+.3f}, {uhi:+.3f}]")
    return txt, (n, cm, ulo, uhi)


def main():
    rows, F = build()
    print("EARLY BOARD - history replay (paper only; registration in the docstring)")
    print("FUNNEL:")
    for k, v in F.most_common():
        print(f"  {k}: {v}")
    early = dedupe(rows)
    reg = [r for r in early if r["unmoved"]]
    moved = [r for r in early if not r["unmoved"]]
    print(f"after games-once dedupe: {len(early)} early calls ({len(reg)} unmoved, {len(moved)} moved)")
    txt, s = summary("REGISTERED - early AND Pinnacle unmoved", reg)
    print(txt)
    by = collections.Counter((r["call"], r["mk"]) for r in reg)
    print("  mix: " + ", ".join(f"{c} {m} {n}" for (c, m), n in sorted(by.items())))
    if s:
        v_reg, v_amd = verdict(s[0], s[1], s[2], s[3])
    else:
        v_reg = v_amd = "INSUFFICIENT DATA"
    print(f"VERDICT (registered bar: n>=100, CLV>0, units CI not crossing below zero): {v_reg}")
    print(f"  (amended note's wording, units CI not entirely below zero: {v_amd})")
    print("CONTEXT ONLY - not tests, not registrations:")
    print("  " + summary("early, Pinnacle MOVED before the call", moved)[0])
    print("  " + summary("early, all", early)[0])


if __name__ == "__main__":
    import clv_ledger as cl    # noqa: E402
    import clv_std as cs       # noqa: E402
    import hist_cache as hc    # noqa: E402
    import nba_names as nn     # noqa: E402
    main()
