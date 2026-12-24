#!/usr/bin/env python3
"""EXCHANGE vs PINNACLE PRICE SCREEN - PAPER TEST (Dec 23, 2026; Peter: "go" on the plan sent Dec 22, 9:59 PM).

Rules fixed before any result is read (forward only, from FORWARD_FROM):
  - Every sharp-monitor run, every game in odds_screen.json (the feed's own 5-minute read - no extra API credits):
    each EXCHANGE price (Kalshi, Novig, ProphetX, Polymarket US) on spreads and totals is compared to Pinnacle's
    no-vig fair price AT THE SAME LINE (exact line only; both Pinnacle sides required).
  - fair = Pinnacle side's implied probability / sum of both sides. EV = fair x after-fee decimal - 1.
  - SIGNAL: EV >= +2.0% after fees, game not started, price within -1000..+1000 (junk alternate quotes excluded).
  - ONE signal per game + market: the first qualifying price seen (any exchange, any side). Later ones are not signals.
  - Recorded at the signal: lead to start (0-4h / 4-12h / 12-24h / 24h+), exchange, line, price raw and after fee,
    Pinnacle fair, EV, and the money available at the price or better (book_check readers, read-only).
  - SECOND READING ~5 minutes later (next run): the same exchange's price at the same line, and its EV then.
  - Graded from ESPN finals (free): flat 1u at the after-fee signal price. Moneylines are not in the screen file.
PAPER ONLY: no Telegram, no order, no paid data. Passing (50+ plays, both halves up, low end of the range above zero)
is decided by the scorecard; only then could it join MISPRICE, with Peter's approval.
Output: private registry paper/ev_screen.json (and Muse's drop-box copy muse_transfers/ev_screen.json). Log: counts only.
"""
import json
import sys
from datetime import datetime, timedelta, timezone

import exec_evidence as ee
import sharp_monitor as sm

FORWARD_FROM = "2026-12-23T13:30:00Z"
EXCH = {"kalshi": "kalshi", "novig": "novig", "prophetx": "prophetx", "polymarket_us": "polymarket_us"}
MIN_EV = 0.02
OUT, COPY = "paper/ev_screen.json", "muse_transfers/ev_screen.json"


def ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


def imp(am):
    am = float(am)
    return 100 / (am + 100) if am > 0 else -am / (-am + 100)


def dec(am):
    am = float(am)
    return 1 + am / 100 if am > 0 else 1 + 100 / abs(am)


def sane(p):
    return p is not None and -1000 <= float(p) <= 1000 and abs(float(p)) >= 100


def quotes(g):
    """[(market, side, line, book, raw, net, fair, ev)] for one screen game - exact-line exchange quotes vs Pinnacle."""
    books = g.get("books") or {}
    pin = books.get("pinnacle") or {}
    out = []
    for mk, key in (("spread", "s"), ("total", "t")):
        pm = pin.get(key) or {}
        if len(pm) != 2:
            continue
        sides = list(pm)
        for side in sides:
            other = sides[1 - sides.index(side)]
            try:
                (pl, pp), (ol, op) = pm[side], pm[other]
            except Exception:
                continue
            if not (sane(pp) and sane(op)):
                continue
            if mk == "spread" and abs(float(pl) + float(ol)) > 1e-9:
                continue
            if mk == "total" and abs(float(pl) - float(ol)) > 1e-9:
                continue
            fair = imp(pp) / (imp(pp) + imp(op))
            for b, bk in EXCH.items():
                q = ((books.get(b) or {}).get(key) or {}).get(side)
                if not q or len(q) < 2 or q[0] is None or abs(float(q[0]) - float(pl)) > 1e-9 or not sane(q[1]):
                    continue
                net = sm.net(float(q[1]), bk, g.get("lg"))
                ev = fair * dec(net) - 1
                out.append((mk, side, float(pl), b, int(q[1]), round(net, 1), round(fair, 4), round(ev, 4)))
    return out


def bet_text(mk, side, line, raw):
    return f"{side} {line:g} ({raw:+d})" if mk == "total" else f"{side} {line:+g} ({raw:+d})"


def scan(screen, store, now):
    sig, seen = store.setdefault("signals", {}), store.setdefault("games", {})
    new = []
    for g in screen.get("games") or []:
        st = ts(g.get("start"))
        if not st or st <= now:
            continue
        game = f"{g.get('away')} @ {g.get('home')}"
        for mk, side, line, b, raw, net, fair, ev in sorted(quotes(g), key=lambda x: -x[7]):
            gk = f"{g.get('lg')}|{game}|{st.date()}|{mk}"
            if gk in seen or ev < MIN_EV:
                continue
            seen[gk] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            lead = round((st - now).total_seconds() / 3600, 2)
            r = {"t": seen[gk], "league": g.get("lg"), "game": game, "start_utc": g.get("start"), "market": mk,
                 "side": side, "line": line, "book": b, "price": raw, "price_after_fee": net, "pin_fair": fair,
                 "ev": ev, "lead_h": lead, "lead_bucket": ee.bucket(lead), "second": None, "result": None}
            sig[gk] = r
            new.append(r)
    return new


def second_reading(screen, store, now):
    n = 0
    by = {f"{g.get('lg')}|{g.get('away')} @ {g.get('home')}|{(ts(g.get('start')) or now).date()}": g
          for g in screen.get("games") or []}
    for gk, r in store.get("signals", {}).items():
        if r.get("second") is not None or now - ts(r["t"]) < timedelta(minutes=4):
            continue
        g = by.get(gk.rsplit("|", 1)[0])
        later = None
        if g:
            for mk, side, line, b, raw, net, fair, ev in quotes(g):
                if (mk, side, line, b) == (r["market"], r["side"], r["line"], r["book"]):
                    later = {"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "price": raw, "price_after_fee": net, "ev": ev,
                             "minutes_after": round((now - ts(r["t"])).total_seconds() / 60, 1)}
        r["second"] = later or {"t": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "price": None,
                                "minutes_after": round((now - ts(r["t"])).total_seconds() / 60, 1),
                                "note": "price gone at that line"}
        n += 1
    return n


def depth(r):
    """Money at the signal price or better, read-only (the same readers as exec_evidence)."""
    a = {"alert_utc": r["t"], "start_utc": r["start_utc"], "sport": r["league"], "game": r["game"],
         "bet": bet_text(r["market"], r["side"], r["line"], r["price"]), "book_key": r["book"],
         "price": r["price"], "price_after_fee": r["price_after_fee"]}
    try:
        books = ee.check(a, None if r["book"] != "novig" else _novig(r))
        p = books.get(r["book"]) or {}
        return {k: p.get(k) for k in ("status", "best_price_american", "dollars_at_alert_price_or_better", "exact_line")}
    except Exception as ex:
        return {"status": f"error: {type(ex).__name__}"}


def _novig(r):
    import book_check as bc
    now = datetime.now(timezone.utc)
    evs, mks = bc.novig_catalog(int(now.timestamp() * 1000), int(ts(r["start_utc"]).timestamp() * 1000) + 6 * 3600 * 1000)
    by = {}
    for mk in mks:
        by.setdefault(mk.get("eventId"), []).append(mk)
    return {e["eventId"]: e for e in evs}, by


def grade(store):
    import finals
    n = 0
    for r in store.get("signals", {}).values():
        if r.get("result") is not None or ts(r["start_utc"]) > datetime.now(timezone.utc) - timedelta(hours=3):
            continue
        res = finals.result_named(r["league"], r["game"], r["start_utc"], r["market"], r["side"], r["line"])
        if res in ("W", "L", "P"):
            r["result"] = res
            r["units"] = round(dec(r["price_after_fee"]) - 1, 4) if res == "W" else (-1.0 if res == "L" else 0.0)
            n += 1
    return n


def main():
    import registry
    now = datetime.now(timezone.utc)
    if now < ts(FORWARD_FROM):
        print("before the registered start - nothing recorded")
        return 0
    try:
        screen = json.load(open("odds_screen.json"))
    except Exception as ex:
        print(f"odds_screen.json unreadable ({type(ex).__name__})")
        return 1
    up = ts(screen.get("updated_utc"))
    if not up or now - up > timedelta(minutes=30):
        print("odds screen older than 30 min - no signals judged on stale prices")
        return 0
    store, why = registry.read_json(OUT)
    if not isinstance(store, dict):
        if why != "http 404":
            print(f"store unreadable ({why}) - nothing written")
            return 1
        store = {"spec": __doc__.split("Output:")[0].strip(), "forward_from": FORWARD_FROM}
    new = scan(screen, store, up)
    for r in new[:15]:
        r["depth_at_signal"] = depth(r)
    sec = second_reading(screen, store, up)
    gr = grade(store)
    store["updated_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    ok = registry.put_json(OUT, store, message="ev screen") and registry.put_json(COPY, store, message="ev screen copy")
    s = store["signals"].values()
    print(f"ev-screen: {len(new)} new signal(s), {sec} second readings, {gr} graded; total {len(store['signals'])}, "
          f"settled {sum(1 for r in s if r.get('result'))}; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
