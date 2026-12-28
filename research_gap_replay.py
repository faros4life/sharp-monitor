#!/usr/bin/env python3
"""OFF-LINE GAP replay (Dec 28, 2026; Peter: "Test it" - Vegas @ Minnesota Under 6.5 on Novig vs Pinnacle's 6).
Does an exchange price that beats Pinnacle's fair AFTER the half-point conversion (the odds screen's "≈" number) win?
Rules fixed before any result is read:
  - every saved odds_screen.json in git history, each judged at its own updated_utc, game not started
  - exchanges only (Kalshi, Novig, ProphetX, Polymarket US); spreads + totals; NHL puck line excluded (no conversion table)
  - OFF-LINE only: the exchange's number differs from Pinnacle's number at that read
  - fair = Pinnacle no-vig at its number, moved with the odds screen's own table (odds/index.html nmass / hpv / fairAt)
  - SIGNAL: fair x after-fee decimal - 1 >= +2.0%; first per game + market. Second pass: first inside 4-12h before start (the bot's window)
  - flat 1u at the after-fee price, graded from ESPN finals. Research only: no orders, no messages, no paid data."""
import json, math, sys
from datetime import timedelta
import ev_screen as e
import research_ev_replay as rr
import sharp_monitor as sm

NFL_M = {1: .035, 2: .035, 3: .15, 4: .05, 5: .035, 6: .055, 7: .09, 8: .03, 9: .02, 10: .055, 11: .025, 12: .02, 13: .025, 14: .045, 16: .02, 17: .035, 21: .03}
CFB_M = {1: .03, 2: .03, 3: .08, 4: .035, 6: .035, 7: .06, 10: .045, 14: .045, 17: .03, 21: .03}
NFL_T = {37: .04, 40: .035, 41: .045, 43: .035, 44: .04, 47: .04, 51: .035, 54: .03}


def nmass(lg, mk, k, line):
    if mk == "spread":
        k = int(math.floor(abs(k) + .5))
        return NFL_M.get(k, .015) if lg == "NFL" else CFB_M.get(k, .025) if lg == "NCAAF" else (.03 if k <= 12 else .025)
    k = int(math.floor(k + .5))
    if lg == "NHL":
        lam = max(line, .5)
        return math.exp(-lam) * lam ** k / math.factorial(k)
    return NFL_T.get(k, .025) if lg == "NFL" else .02 if lg == "NCAAF" else .022


def hpv(lg, mk, a, b):
    lo, hi, v = min(a, b), max(a, b), 0.0
    x = lo
    while x < hi - 1e-9:
        nx = x + .5
        v += nmass(lg, mk, nx if abs(nx - math.floor(nx + .5)) < 1e-9 else x, a) / 2
        x = nx
    return v


def quotes(g):
    books, out, lg = g.get("books") or {}, [], g.get("lg")
    pin = books.get("pinnacle") or {}
    for mk, key in (("spread", "s"), ("total", "t")):
        pm = pin.get(key) or {}
        if len(pm) != 2 or (mk == "spread" and lg == "NHL"):
            continue
        sides = list(pm)
        for side in sides:
            other = sides[1 - sides.index(side)]
            try:
                (pl, pp), (ol, op) = pm[side], pm[other]
                pl, ol = float(pl), float(ol)
            except Exception:
                continue
            if not (e.sane(pp) and e.sane(op)) or abs(pl + ol if mk == "spread" else pl - ol) > 1e-9:
                continue
            f0 = e.imp(pp) / (e.imp(pp) + e.imp(op))
            for b, bk in e.EXCH.items():
                q = ((books.get(b) or {}).get(key) or {}).get(side)
                if not q or len(q) < 2 or q[0] is None or not e.sane(q[1]):
                    continue
                pt = float(q[0])
                if abs(pt - pl) < 1e-9:
                    continue
                better = (pt < pl if side == "Over" else pt > pl)
                v = hpv(lg, mk, pl, pt)
                fair = min(max(f0 + (v if better else -v), .01), .99)
                net = sm.net(float(q[1]), bk, lg)
                out.append((mk, side, pt, b, int(q[1]), round(net, 1), round(fair, 4), round(fair * e.dec(net) - 1, 4)))
                PIN[(id(g), mk, side, b)] = pl
    return out


PIN = {}


def replay(repo, window=None):
    """window (lo, hi) hours: only reads with that lead count. Returns first signal per game + market."""
    seen, sig, runs, n, last = {}, [], {}, 0, None
    for s in rr.snapshots(repo):
        up = e.ts((s or {}).get("updated_utc"))
        if not up or (last and up <= last):
            continue
        last = up; n += 1
        for g in s.get("games") or []:
            st = e.ts(g.get("start"))
            if not st or st <= up:
                continue
            lead = (st - up).total_seconds() / 3600
            game = f"{g.get('away')} @ {g.get('home')}"
            PIN.clear()
            qs = sorted(quotes(g), key=lambda x: -x[7])
            for mk in ("spread", "total"):
                gk = f"{g.get('lg')}|{game}|{st.date()}|{mk}"
                r = seen.get(gk)
                if r is not None:
                    if r["second"] is None and up - e.ts(r["t"]) >= timedelta(minutes=4):
                        x = next((q for q in qs if (q[0], q[1], q[2], q[3]) == (mk, r["side"], r["line"], r["book"])), None)
                        r["second"] = {"price": x[4] if x else None, "ev": x[7] if x else None}
                    continue
                if window and not window[0] <= lead < window[1]:
                    continue
                q = next((q for q in qs if q[0] == mk), None)
                if not q or q[7] < e.MIN_EV:
                    continue
                _, side, line, b, raw, net, fair, ev = q
                pl = PIN[(id(g), mk, side, b)]
                r = {"t": up.strftime("%Y-%m-%dT%H:%M:%SZ"), "league": g.get("lg"), "game": game, "start_utc": g.get("start"),
                     "day": str(g.get("start"))[:10], "market": mk, "side": side, "line": line, "pin_line": pl, "book": b, "price": raw,
                     "price_after_fee": net, "fair": fair, "ev": ev, "lead_h": round(lead, 2),
                     "better": (line < pl if side == "Over" else line > pl), "second": None, "result": None}
                seen[gk] = r; sig.append(r)
    print(f"snapshots {n}, signals {len(sig)}")
    return sig


def grade(sig):
    import finals
    for r in sig:
        res = finals.result_named(r["league"], r["game"], r["start_utc"], r["market"], r["side"], r["line"])
        if res in ("W", "L", "P"):
            r["result"] = res
            r["units"] = e.dec(r["price_after_fee"]) - 1 if res == "W" else (-1.0 if res == "L" else 0.0)


def main():
    import registry
    a, w = replay(sys.argv[1]), replay(sys.argv[1], (4, 12))
    grade(a); grade(w)
    ok = registry.put_json("paper/ev_gap_replay.json", {"spec": __doc__, "all": a, "bot_window": w}, message="off-line gap replay")
    print(f"graded {sum(1 for r in a if r['result'])} of {len(a)}; bot window {sum(1 for r in w if r['result'])} of {len(w)}; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
