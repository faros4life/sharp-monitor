#!/usr/bin/env python3
"""NHL TOTAL GAP - PAPER TEST (Dec 29, 2026; Peter: "Yes" to starting NHL paper tracking).

Rules fixed before any forward result is read (forward only, from FORWARD_FROM), the same as the Dec 28 replay:
  - NHL totals only, in odds_screen.json (the feed's own read - no extra credits), 4 to 12 hours before the start.
  - An EXCHANGE (Kalshi, Novig, ProphetX, Polymarket US) shows a DIFFERENT total from Pinnacle's.
  - fair = Pinnacle no-vig at its number, moved to the exchange's number with the odds screen's own NHL table (Poisson).
  - SIGNAL: fair x after-fee decimal - 1 >= +2.0%. ONE per game: the first read that qualifies, best price on that read.
  - Recorded: price raw and after fee, both lines, lead, money available, and the same price about 5 minutes later.
  - Graded from ESPN finals: flat 1u at the after-fee price.
  - JUDGED AT 100 GRADED PLAYS, not before: ROI and its likely range, both halves. The replay's 98-66 (+12.1%) is the reason
    for the test and is never added to this record.
PAPER ONLY: no Telegram, no order, no paid data. Output: private registry paper/nhl_gap.json. Log: counts only.
"""
import json
import math
import sys
from datetime import datetime, timedelta, timezone

import ev_screen as e
import sharp_monitor as sm

FORWARD_FROM = "2026-12-30T02:00:00Z"
LEAD, MIN_EV, JUDGE_AT = (4, 12), 0.02, 100
OUT = "paper/nhl_gap.json"


def moved(line, to):
    """Probability between two NHL totals, as odds/index.html does it: half of each whole number crossed, Poisson at Pinnacle's."""
    lam, v, x = max(line, .5), 0.0, min(line, to)
    while x < max(line, to) - 1e-9:
        k = x + .5 if abs(x + .5 - round(x + .5)) < 1e-9 else x
        v += math.exp(-lam) * lam ** round(k) / math.factorial(round(k)) / 2
        x += .5
    return v


def quotes(g):
    """[(side, line, pin_line, book, raw, net, fair, ev)] - exchange totals at a number Pinnacle is not on, best first."""
    books = g.get("books") or {}
    pin, out = (books.get("pinnacle") or {}).get("t") or {}, []
    try:
        (ol, op), (ul, up) = pin["Over"], pin["Under"]
        ol, ul = float(ol), float(ul)
    except (KeyError, TypeError, ValueError):
        return out
    if g.get("lg") != "NHL" or ol != ul or not (e.sane(op) and e.sane(up)):
        return out
    for side, p in (("Over", op), ("Under", up)):
        f0 = e.imp(p) / (e.imp(op) + e.imp(up))
        for b, bk in e.EXCH.items():
            q = ((books.get(b) or {}).get("t") or {}).get(side)
            if not q or len(q) < 2 or q[0] is None or not e.sane(q[1]) or float(q[0]) == ol:
                continue
            to = float(q[0])
            better = to < ol if side == "Over" else to > ol
            fair = min(max(f0 + (1 if better else -1) * moved(ol, to), .01), .99)
            net = sm.net(float(q[1]), bk, "NHL")
            out.append((side, to, ol, b, int(q[1]), round(net, 1), round(fair, 4), round(fair * e.dec(net) - 1, 4)))
    return sorted(out, key=lambda x: -x[7])


def key(g, st):
    return f"NHL|{g.get('away')} @ {g.get('home')}|{st.date()}|total"


def scan(screen, store, now):
    sig, new = store.setdefault("signals", {}), []
    for g in screen.get("games") or []:
        st = e.ts(g.get("start"))
        lead = (st - now).total_seconds() / 3600 if st else -1
        if g.get("lg") != "NHL" or not LEAD[0] <= lead < LEAD[1] or key(g, st) in sig:
            continue
        q = next(iter(quotes(g)), None)
        if not q or q[7] < MIN_EV:
            continue
        side, line, pl, b, raw, net, fair, ev = q
        r = {"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "league": "NHL", "game": f"{g.get('away')} @ {g.get('home')}",
             "start_utc": g.get("start"), "market": "total", "side": side, "line": line, "pin_line": pl, "book": b, "price": raw,
             "price_after_fee": net, "fair": fair, "ev": ev, "lead_h": round(lead, 2), "second": None, "result": None}
        sig[key(g, st)] = r
        new.append(r)
    return new


def second_reading(screen, store, now):
    by, n = {key(g, e.ts(g.get("start")) or now): g for g in screen.get("games") or [] if g.get("lg") == "NHL"}, 0
    for k, r in store.get("signals", {}).items():
        if r.get("second") is not None or now - e.ts(r["t"]) < timedelta(minutes=4):
            continue
        x = next((q for q in quotes(by.get(k) or {}) if (q[0], q[1], q[3]) == (r["side"], r["line"], r["book"])), None)
        r["second"] = {"price": x[4] if x else None, "ev": x[7] if x else None,
                       "minutes_after": round((now - e.ts(r["t"])).total_seconds() / 60, 1)}
        n += 1
    return n


def main():
    import registry
    now = datetime.now(timezone.utc)
    if now < e.ts(FORWARD_FROM):
        print("nhl-gap: before the registered start - nothing recorded")
        return 0
    try:
        screen = json.load(open("odds_screen.json"))
    except Exception as ex:
        print(f"nhl-gap: odds_screen.json unreadable ({type(ex).__name__})")
        return 1
    up = e.ts(screen.get("updated_utc"))
    if not up or now - up > timedelta(minutes=30):
        print("nhl-gap: odds screen older than 30 min - nothing judged on stale prices")
        return 0
    store, why = registry.read_json(OUT)
    if not isinstance(store, dict):
        if why != "http 404":
            print(f"nhl-gap: store unreadable ({why}) - nothing written")
            return 1
        store = {"spec": __doc__.split("PAPER ONLY")[0].strip(), "forward_from": FORWARD_FROM}
    fresh = "signals" not in store
    new = scan(screen, store, up)
    for r in new:
        r["depth_at_signal"] = e.depth(r)
    sec, gr = second_reading(screen, store, up), e.grade(store)
    done = [r for r in store["signals"].values() if r.get("result")]
    store["judge"] = {"at": JUDGE_AT, "graded": len(done), "ready": len(done) >= JUDGE_AT}
    ok = True
    if new or sec or gr or fresh:             # nothing changed: no save, one less writer
        store["updated_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        ok = registry.put_json(OUT, store, message="nhl gap paper")
    print(f"nhl-gap: {len(new)} new, {sec} second readings, {gr} graded; {len(done)} of {JUDGE_AT} graded, "
          f"{len(store['signals'])} recorded; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
