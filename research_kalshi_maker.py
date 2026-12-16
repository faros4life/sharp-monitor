#!/usr/bin/env python3
"""Kalshi MAKER verification (Peter, Dec 16 10:41 ET: "GO immediately ... suspect a calculation or contract
interpretation issue until independently verified"). 0 Odds API credits; public Kalshi data; no orders.

MODE=pull   NBA + NCAAB spread/total markets (2025-26 and 2026): every PRE-GAME trade with its own time, taker side,
            price and size (max_ts = true start; any trade stamped at/after start is dropped). Sharded, resumable.
MODE=verify everything below from those trades:
  1. direction  - Kalshi docs: taker_side 'yes' = buy-yes or sell-no (long YES) at yes_price; the maker holds the other
                  side at 1 - yes_price. ROI is on capital at risk: the price paid for the side held + fee.
  2. reconcile  - 20 trades (10 maker wins, 10 maker losses), re-fetched one by one from Kalshi by trade_id with the
                  market's own settlement, printed side by side with our stored copy.
  3. fair value - Pinnacle no-vig at the trade time (latest snapshot <= trade, <= 6h old) and at the close, at Kalshi's
                  exact strike: exact when Pinnacle is on that number, else a normal margin/total model around
                  Pinnacle's line (sd: NBA margin 12, total 18; NCAAB margin 11, total 15) - labelled.
  4. simulation - one resting order of OURS per market and side: sell YES at fair + X (or buy YES at fair - X),
                  X = 5 / 10 / 15c, posted at the first fair snapshot >= 1h before tip, live until tip. Filled ONLY by
                  taker volume that traded THROUGH our price (strictly worse for the taker), in time order, never
                  more than our size. Maker fee 0.0175 p(1-p). Settled on Kalshi's result. Sized at $100 / $300 /
                  $500 of capital at risk per opportunity.
  5. exclusions - in-game trades, trades with no fair within 6h, markets with no Pinnacle match.
  6. report     - both seasons, halves, economic CLV vs Pinnacle close, max drawdown, dollars at each size.
Counts, percentages and per-size dollar results of a SIMULATION only; nothing about Peter's accounts."""
import gzip
import io
import json
import math
import os
import time
from datetime import datetime, timezone

import research_kalshi_season as KS
import research_money as RM

SHARD, NSHARD = int(os.environ.get("KM_SHARD", "0")), int(os.environ.get("KM_NSHARD", "1"))
BUDGET_S = float(os.environ.get("KM_BUDGET_S", str(5.3 * 3600)))
LEAGUES = ("NBA", "NCAAB")
SD = {("NBA", "spread"): 12.0, ("NBA", "total"): 18.0, ("NCAAB", "spread"): 11.0, ("NCAAB", "total"): 15.0}
MAKER = 0.0175


def iso(v):
    return KS.iso(v)


def todo_markets(cl, bk):
    ev = RM.selections(RM.load_markets(cl, bk), RM.load_starts(cl, bk))
    out = []
    for key, e in ev.items():
        if key[1] not in LEAGUES or not e.get("start") or not e.get("teams"):
            continue
        for m in e["mk"]:
            if m["kind"] in ("spread", "total") and m.get("result") in ("yes", "no"):
                out.append({"t": m["t"], "per": key[0], "lg": key[1], "ev": key[2], "kind": m["kind"], "label": m.get("label"),
                            "title": m.get("title"), "strike": m.get("strike"), "result": m["result"], "start": e["start"],
                            "teams": list(e["teams"])})
    out.sort(key=lambda m: m["t"])
    return out


def mode_pull():
    cl, bk = RM.r2()
    todo = [m for i, m in enumerate(todo_markets(cl, bk)) if i % NSHARD == SHARD]
    key = f"research/kalshi_maker/shard{SHARD}of{NSHARD}.jsonl.gz"
    rows, done = [], set()
    try:
        rows = [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key=key + ".partial")["Body"].read()).decode().splitlines() if l]
        done = {r["t"] for r in rows}
    except Exception:
        pass
    print(f"shard {SHARD}/{NSHARD}: {len(todo)} markets, {len(done)} already pulled", flush=True)

    def save(k):
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as g:
            for r in rows:
                g.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
        cl.put_object(Bucket=bk, Key=k, Body=buf.getvalue())
    t0 = last = time.time()
    for m in todo:
        if m["t"] in done:
            continue
        if time.time() - t0 > BUDGET_S:
            save(key + ".partial")
            print(f"time budget hit: partial saved ({len(rows)}/{len(todo)}) - re-run resumes")
            return
        tr, dropped = [], 0
        for path in ("/markets/trades", "/historical/trades"):
            for x in KS.paged(path, "trades", ticker=m["t"], limit=1000, max_ts=int(m["start"])):
                ts = iso(x.get("created_time"))
                side = x.get("taker_side")
                c = float(x.get("count_fp") or x.get("count") or 0)
                yp = KS.px(x, "yes")
                if ts is None or side not in ("yes", "no") or not c or yp is None or x.get("ticker") not in (None, m["t"]):
                    continue
                if ts >= m["start"]:
                    dropped += 1
                    continue
                tr.append([round(ts), side[0], round(yp, 4), c, x.get("trade_id")])
            if tr:
                break
        rows.append(dict(m, trades=sorted(tr), ingame_dropped=dropped))
        if time.time() - last > KS.SAVE_EVERY:
            save(key + ".partial")
            last = time.time()
            print(f"  {len(rows)}/{len(todo)}", flush=True)
    save(key)
    try:
        cl.delete_object(Bucket=bk, Key=key + ".partial")
    except Exception:
        pass
    print(f"DONE shard {SHARD}/{NSHARD}: {len(rows)} markets, {sum(len(r['trades']) for r in rows)} pre-game trades")


# ---------------------------------------------------------------------------------------------------- verify
def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def phinv(p):
    lo, hi = -8.0, 8.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if phi(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def novig(x, mk, name):
    m = ((x.get("b") or {}).get("pinnacle") or {}).get(mk)
    if not m:
        return None
    os_ = [o for o in m.get("o") or [] if o[1] is not None and o[2]]
    me = [o for o in os_ if o[0] == name]
    if not me:
        return None
    pt = float(me[0][1])
    other = [o for o in os_ if o[0] != name and (abs(float(o[1]) + pt) < 1e-9 if mk == "spreads" else float(o[1]) == pt)]
    if not other:
        return None
    a, b = 1 / float(me[0][2]), 1 / float(other[0][2])
    return pt, a / (a + b)


def fair_yes(m, x, names):
    """Pinnacle fair for the Kalshi YES at its exact strike, (prob, 'exact'|'model'), or None."""
    k = m.get("strike")
    if k is None:
        return None
    k = float(k)
    sd = SD[(m["lg"], m["kind"])]
    if m["kind"] == "total":
        nv = novig(x, "totals", "Over")
        if not nv:
            return None
        L, q = nv
        if abs(L - k) < 1e-9:
            return q, "exact"
        mu = L + sd * phinv(q)
        return 1 - phi((k - mu) / sd), "model"
    import liquidity_monitor as LM
    i = LM.team_side(m.get("label") or "", tuple(m["teams"]), m["lg"])
    if i is None or i not in names:
        return None
    nv = novig(x, "spreads", names[i])
    if not nv:
        return None
    pt, q = nv                      # team line pt (e.g. -7.5), q = P(team covers pt) = P(margin > -pt)
    if abs(-pt - k) < 1e-9:
        return q, "exact"
    mu = -pt + sd * phinv(q)
    return 1 - phi((k - mu) / sd), "model"


def load_trades(cl, bk):
    rows = []
    for i in range(3):
        k = f"research/kalshi_maker/shard{i}of3.jsonl.gz"
        try:
            rows += [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key=k)["Body"].read()).decode().splitlines() if l]
        except Exception:
            print(f"MISSING {k}")
    return rows


def g10_index(cl, bk):
    """Pinnacle 10-min history for NCAAB: totals 2025-26, spreads 2026 -> list of (t, event-dict)."""
    import research_pin_early as P
    from datetime import date
    out = []
    for tag, d0, d1 in (("totals", date(2025, 11, 15), date(2026, 4, 6)), ("spreads", date(2026, 10, 23), date(2026, 12, 14))):
        for eid, x in P.load(cl, bk, "basketball_ncaab", tag, d0, d1).items():
            for t, e in x["s"].items():
                out.append((t.timestamp(), dict(e, st=x["st"], a=x["a"], h=x["h"], _eid=eid)))
    print(f"g10 NCAAB snapshot-events: {len(out)}")
    return out


_TL = {}


def timeline(cl, bk, m, g10):
    """Sorted [(t, x, names)] of Pinnacle reads for this market's game, from snap10 and (NCAAB) g10. Cached per game:
    every strike of a game shares one timeline, and the g10 game is matched ONCE per stored event, not per snapshot."""
    ck = (m["per"], m["lg"], m["ev"])
    if ck in _TL:
        return _TL[ck]
    _TL[ck] = _timeline(cl, bk, m, g10)
    return _TL[ck]


def _timeline(cl, bk, m, g10):
    sp = RM.SPORT[m["lg"]]
    e = {"teams": tuple(m["teams"]), "start": m["start"]}
    out = []
    t = RM.grid_up(m["start"] - 48 * 3600)
    while t < m["start"]:
        x, names = RM.match_at(cl, bk, sp, t, e, m["lg"])
        if x:
            out.append((t, x, names))
        t += 600
    if m["lg"] == "NCAAB" and g10 is not None:
        byeid = g10.get(int(m["start"] // 86400), {})
        for eid, snaps in byeid.items():
            x0, names = RM.match_event({"data": [snaps[0][1]]}, e, m["lg"])
            if not x0:
                continue
            for ts, ev in snaps:
                if ts < m["start"]:
                    out.append((ts, ev, names))
            break
    return sorted(out, key=lambda z: z[0])


def mode_verify():
    import bisect
    import random
    cl, bk = RM.r2()
    rows = load_trades(cl, bk)
    print(f"markets {len(rows)}, pre-game trades {sum(len(r['trades']) for r in rows)}, in-game trades dropped "
          f"{sum(r.get('ingame_dropped', 0) for r in rows)}")
    RM.snap_index(cl, bk, sorted({RM.SPORT[l] for l in LEAGUES}))
    g = {}
    for ts, ev in g10_index(cl, bk):
        d_ = int(T0(ev.get("st")) // 86400) if T0(ev.get("st")) else 0
        g.setdefault(d_, {}).setdefault(ev["_eid"], []).append((ts, ev))
    for d_ in g.values():
        for v in d_.values():
            v.sort(key=lambda z: z[0])
    # --- 3. fair value at each trade and at the close
    band_stats = {}
    prepared = []
    recon_pool = []
    matched = nofair = 0
    for mi, m in enumerate(rows):
        if mi % 5000 == 0:
            print(f"  fair values: market {mi}/{len(rows)}", flush=True)
        tl = timeline(cl, bk, m, g)
        fz = [(t, fair_yes(m, x, names)) for t, x, names in tl]
        fz = [(t, f) for t, f in fz if f]
        if not fz:
            nofair += 1
            continue
        matched += 1
        ft = [t for t, _ in fz]
        close = fz[-1][1][0]
        res_yes = m["result"] == "yes"
        for ts, side, yp, c, tid in m["trades"]:
            i = bisect.bisect_right(ft, ts) - 1                      # latest read AT OR BEFORE the trade - never a future quote
            if i < 0 or ts - ft[i] > 30 * 60:
                continue
            age = ts - ft[i]
            fb = 5 if age <= 300 else (15 if age <= 900 else 30)
            f, how = fz[i][1]
            tp = yp if side == "y" else 1 - yp                       # taker's price for the side it took
            tf = f if side == "y" else 1 - f                         # fair of the taker's side
            twon = res_yes if side == "y" else not res_yes
            b = (fb, m["lg"], int(tp * 20) * 5)
            s_ = band_stats.setdefault(b, [0.0, 0.0, 0.0, 0.0])
            s_[0] += c
            s_[1] += c * tp
            s_[2] += c * tf
            s_[3] += c * twon
            if tp >= 0.70 and tid:
                recon_pool.append((m, ts, side, yp, c, tid, f, how, close, not twon))
        prepared.append((m, fz))
    print(f"markets with a Pinnacle fair {matched}, without {nofair}")
    print("\nTAKER PRICE vs PINNACLE FAIR vs RESULT (contract-weighted, pre-game). Fair = latest Pinnacle read at or before")
    print("the trade; quote age bucket <=5 / <=15 / <=30 minutes; older reads are NOT used.")
    print("  age  league band | contracts | taker paid | Pinnacle fair of that side | actual win")
    for b in sorted(band_stats):
        s_ = band_stats[b]
        if s_[0] >= 2000:
            print(f"  <={b[0]:>2}m {b[1]:5s} {b[2]:>2}-{b[2] + 5:<3}c | {s_[0]:>11,.0f} | {100 * s_[1] / s_[0]:5.1f}% | {100 * s_[2] / s_[0]:5.1f}% | {100 * s_[3] / s_[0]:5.1f}%")
    # --- 2. reconcile 20 trades against Kalshi directly
    random.seed(16)
    wins = [z for z in recon_pool if z[9]]
    loss = [z for z in recon_pool if not z[9]]
    pick = random.sample(wins, min(10, len(wins))) + random.sample(loss, min(10, len(loss)))
    print("\nRECONCILIATION - 20 taker trades at 70c+ re-fetched from Kalshi by ticker and time, matched on trade_id")
    for m, ts, side, yp, c, tid, f, how, close, mwin in pick:
        live = None
        for path in ("/markets/trades", "/historical/trades"):
            for x in KS.paged(path, "trades", ticker=m["t"], limit=1000, min_ts=int(ts) - 5, max_ts=int(ts) + 5):
                if x.get("trade_id") == tid:
                    live = x
                    break
            if live:
                break
        mk = KS.get(f"/historical/markets/{m['t']}") or KS.get(f"/markets/{m['t']}") or {}
        mk = mk.get("market") or mk
        ok = live and live.get("taker_side", "")[:1] == side and abs(KS.px(live, "yes") - yp) < 1e-6 and mk.get("result") == m["result"]
        print(f"  {'OK ' if ok else 'BAD'} {m['t'][:34]:34s} {datetime.fromtimestamp(ts, timezone.utc):%Y-%m-%d %H:%M} | taker {side} "
              f"yes {100 * yp:.0f}c x{c:g} | api: taker {(live or {}).get('taker_side')} yes {(100 * KS.px(live, 'yes')) if live else float('nan'):.0f}c | "
              f"result stored {m['result']} api {mk.get('result')} | '{(mk.get('title') or '')[:42]}' | Pinnacle fair YES {100 * f:.0f}% ({how}), "
              f"close {100 * close:.0f}% | maker {'WON' if mwin else 'LOST'}")
    # --- 4. resting-order replay. Our quote follows Pinnacle: each fair read at tr puts a quote LIVE at tr + LATENCY
    # (cancel/replace of the previous one at the same moment); a quote is withdrawn once its read is older than FRESH and
    # at tip - LATENCY. Fills ONLY from later taker trades that went THROUGH our price, in time order, at our price,
    # never beyond the capital left for that game + market family (every strike and both directions share it).
    LATENCY = 60
    sizes = (100, 300, 500)
    groups = {}
    for m, fz in prepared:
        groups.setdefault((m["per"], m["ev"], m["kind"]), []).append((m, fz))

    def replay(X, fresh, size):
        fills, quoted = [], {}
        for gk, ms in groups.items():
            ev_ = []
            for m, fz in ms:
                quotes = []                                       # (live_from, live_to, fair)
                reads = [(t, f) for t, f in fz if t < m["start"]]
                for j, (tr, (f, how)) in enumerate(reads):
                    nxt = reads[j + 1][0] + LATENCY if j + 1 < len(reads) else m["start"] - LATENCY
                    quotes.append((tr + LATENCY, min(nxt, tr + fresh, m["start"] - LATENCY), f))
                close = reads[-1][1][0] if reads else None
                if any(q[1] > q[0] for q in quotes):
                    quoted[gk] = (m["per"], m["lg"], min(q[0] for q in quotes if q[1] > q[0]))
                for ts, side, yp, c, tid in m["trades"]:
                    q = next((q for q in quotes if q[0] <= ts < q[1]), None)
                    if q:
                        ev_.append((ts, m, side, yp, c, q[2], close))
            ev_.sort(key=lambda z: z[0])
            used = 0.0
            for ts, m, side, yp, c, f, close in ev_:
                res_yes = m["result"] == "yes"
                if side == "y" and yp > f + X + 1e-9:            # taker bought YES through our ask: we sold YES at f + X
                    P, cost, win, held_close = f + X, 1 - (f + X), not res_yes, (None if close is None else 1 - close)
                elif side == "n" and yp < f - X - 1e-9:          # taker sold YES through our bid: we bought YES at f - X
                    P, cost, win, held_close = f - X, f - X, res_yes, close
                else:
                    continue
                if not (0.02 < P < 0.98) or used >= size - 1e-9:
                    continue
                n = min(c, (size - used) / cost)
                used += n * cost
                fee = MAKER * P * (1 - P) * n
                pl = (n * (1 - cost) if win else -n * cost) - fee
                fills.append({"t": ts, "per": m["per"], "lg": m["lg"], "game": gk, "stake": n * cost, "pl": pl,
                              "clv": None if held_close is None else held_close / cost - 1})
        return fills, quoted

    def line(fl, lab, quoted=None, size=None):
        fl = sorted(fl, key=lambda r: r["t"])
        if not fl:
            return f"{lab}: no fills" + (f" (games quoted {len(quoted)})" if quoted is not None else "")
        pnl = [r["pl"] for r in fl]
        cap = sum(r["stake"] for r in fl)
        cum = peak = dd = 0.0
        for x in pnl:
            cum += x
            peak = max(peak, cum)
            dd = min(dd, cum - peak)
        h = len(fl) // 2
        hc1, hc2 = sum(r["stake"] for r in fl[:h]), sum(r["stake"] for r in fl[h:])
        clv = [r["clv"] for r in fl if r["clv"] is not None]
        games = len({r["game"] for r in fl})
        wk = max(1.0, (fl[-1]["t"] - fl[0]["t"]) / 604800)
        extra = ""
        if quoted is not None and size:
            nq = max(1, len(quoted))
            committed = size * nq
            extra = (f" | games quoted {len(quoted)}, filled {games} (fill rate {100 * games / nq:.0f}% of games, "
                     f"{100 * cap / committed:.1f}% of committed $), filled ${cap / max(1, games):,.0f}/game, "
                     f"return on committed {100 * sum(pnl) / committed:+.2f}%, ${sum(pnl) / wk:+,.0f}/wk")
        return (f"{lab}: games {games} ({games / wk:.1f}/wk), fills {len(fl)}, capital ${cap:,.0f}, P&L ${sum(pnl):+,.0f}, "
                f"ROI on filled {100 * sum(pnl) / max(1, cap):+.1f}% (halves {100 * sum(pnl[:h]) / max(1, hc1):+.1f}%/{100 * sum(pnl[h:]) / max(1, hc2):+.1f}%), "
                f"econ CLV {(100 * sum(clv) / len(clv)) if clv else float('nan'):+.1f}%, maxDD ${dd:,.0f}" + extra)

    print("\nRESTING-ORDER REPLAY (latency 60s, cancel/replace on every Pinnacle read, withdrawn when the read is older than"
          " the freshness limit; trade-through fills only; capital shared across a game's strikes and both directions)")
    for fresh in (300, 900, 1800):
        for X in (0.05, 0.10, 0.15):
            for size in sizes:
                fl, qd = replay(X, fresh, size)
                for per in ("DISC", "VAL"):
                    print("  " + line([r for r in fl if r["per"] == per],
                                      f"fresh<={fresh // 60:>2}m quote fair+/-{100 * X:.0f}c ${size} {'2025-26' if per == 'DISC' else '2026   '}",
                                      {g: v for g, v in qd.items() if v[0] == per}, size))
    fl, qd = replay(0.10, 900, 300)
    print("\n  by league (fresh<=15m, fair+/-10c, $300):")
    for per in ("DISC", "VAL"):
        for lg in LEAGUES:
            print("    " + line([r for r in fl if r["per"] == per and r["lg"] == lg], f"{lg} {'2025-26' if per == 'DISC' else '2026'}",
                                 {g: v for g, v in qd.items() if v[0] == per and v[1] == lg}, 300))

def T0(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


if __name__ == "__main__":
    {"pull": mode_pull, "verify": mode_verify}[os.environ.get("MODE", "pull")]()
