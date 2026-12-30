#!/usr/bin/env python3
"""BM1 AT THE EXCHANGES' OWN NUMBER (Dec 30, 2026). Peter: "Let's fix it and move it to bot"; "Exchange price at the alert";
"Let's see the data make the smartest play"; "Make it 200" (a play; was $100); "Share them" (daily limits with the MISPRICE bot).

A BM1 trigger (board_move.py, rules unchanged) is a Hard Rock number. The exchanges are often on another main number, and the
old bot rule - Hard Rock's exact number or nothing - passed on most plays. The moment BM1 flags, the watcher calls signal():
one read of ProphetX and Novig for that game, and the bet is
  1  Hard Rock's own number when an exchange has it, at the best price after fees; else
  2  the exchange number that is best for the bet (lowest for an Over, highest for an Under), then the best price.
That is the Dec 30 re-grade's rule (41-31, +4.8% on these two venues; 95% range -17% to +26%: NOT proven).
Every market is recorded and graded at that number and price (paper/bm1_exchange.json, results in ..._graded.json).
LIVE markets are NFL totals only: 22-11-2 at Hard Rock's price this season, 7-4 on the no-lag rows, break-even last season.
Last season's core test lost 25.5% on NBA totals and 19.5% on NHL totals; NHL moneylines are 12-9, -7.9% this season.
HARD ROCK BEST (Dec 30, Peter: "But if it's the best price I can do manual"): in a live market, when Hard Rock has the SAME
number at a better price than either exchange after fees, or no exchange has a price, he bets it by hand and the bot does not.
From HR_FROM only: he has no Hard Rock in California until then.
misprice_live.py turns a live-market signal into a bet, or - bot switch off - into one Telegram. Log: counts only."""
import json
import sys
from datetime import datetime, timedelta, timezone

OUT, GRADED = "paper/bm1_exchange.json", "paper/bm1_exchange_graded.json"
BOOKS = ("prophetx", "novig")
LIVE = {("NFL", "total")}
KIND = {"total": "tot", "moneyline": "ml"}


HR_FROM = "2027-01-01T05:00:00Z"      # Jan 1, midnight ET


def hr_best(row, q):
    """Is Hard Rock the bet? The same number only: prices on two different numbers are not compared."""
    if q is None:
        return True
    same = row["market"] != "total" or q[0] == float(row["line"])
    return same and dec(row["hr_price"]) > dec(q[2]) + 1e-9


def dec(a):
    return 1 + (a / 100 if a > 0 else 100 / -a)


def quotes(row, ev):
    """[(line, raw American, after-fee American, book)] for the flag's side in one event's odds (American format)."""
    import sharp_monitor as sm
    out, tot = [], row["market"] == "total"
    for b in (ev or {}).get("bookmakers") or []:
        if b.get("key") not in BOOKS:
            continue
        for m in b.get("markets") or []:
            if m.get("key") != ("totals" if tot else "h2h"):
                continue
            for o in m.get("outcomes") or []:
                if (str(o.get("name")).upper() if tot else o.get("name")) != row["side"]:
                    continue
                try:
                    p, ln = float(o["price"]), float(o["point"]) if tot else None
                except (KeyError, TypeError, ValueError):
                    continue
                if 100 <= abs(p) <= 1000:
                    out.append((ln, int(round(p)), sm.net(p, b["key"], row["league"]), b["key"]))
    return out


def pick(row, qs):
    """The one quote to bet, or None."""
    same = [q for q in qs if row["market"] != "total" or q[0] == float(row["line"])]
    if same:
        return max(same, key=lambda q: dec(q[2]))
    s = 1 if row["side"] == "OVER" else -1
    return min(qs, key=lambda q: (s * q[0], -dec(q[2]))) if qs else None


def signal(row, q, now):
    ln, raw, net, book = q
    nm = f"{'Over' if row['side'] == 'OVER' else 'Under'} {ln:g}" if row["market"] == "total" else f"{row['side']} ML"
    return {"src": "BM1", "alert_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "flag_utc": row["utc"], "game": row["game"], "sport": row["league"],
            "start_utc": row["start_utc"], "kind": KIND[row["market"]], "market": row["market"], "side": row["side"], "line": ln,
            "bet": f"{nm} ({raw:+d})", "book_key": book, "price": raw, "price_after_fee": round(net),
            "hr_bet": row["bet"], "hr_fair": row.get("fair_price"), "same_number": row["market"] != "total" or ln == float(row["line"]),
            "hr_price": row["hr_price"], "hr_best": hr_best(row, q), "live_market": (row["league"], row["market"]) in LIVE}


def record(row, now, get, sport_key, wake=None):
    """Called by the BM1 watcher the moment a play is flagged. Never raises: the watcher must not stop for this."""
    try:
        import registry
        ev, _ = get(f"/sports/{sport_key}/events/{row['event_id']}/odds",
                    {"bookmakers": ",".join(BOOKS), "markets": "totals" if row["market"] == "total" else "h2h", "oddsFormat": "american"})
        q = pick(row, quotes(row, ev))
        store, why = registry.read_json(OUT)
        if not isinstance(store, dict):
            if why != "http 404":
                print(f"  BM1 exchange: store unreadable ({why}) - not recorded", flush=True)
                return None
            store = {"spec": __doc__}
        s = signal(row, q, now) if q else {"src": "BM1", "no_price": True, "alert_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "game": row["game"],
                                           "sport": row["league"], "start_utc": row["start_utc"], "hr_bet": row["bet"], "hr_price": row["hr_price"], "hr_best": True,
                                           "side": row["side"], "bet": row["bet"], "live_market": (row["league"], row["market"]) in LIVE}
        store.setdefault("signals", {})["|".join(map(str, row["gd"]))] = s
        store["updated_utc"] = s["alert_utc"]
        ok = registry.put_json(OUT, store, message="BM1 at the exchange number")
        print(f"  BM1 exchange: {'priced' if q else 'no exchange price'}; write {'ok' if ok else 'FAILED'}", flush=True)
        if ok and s["live_market"] and wake:
            wake()
        return s
    except Exception as e:
        print(f"  BM1 exchange: failed ({type(e).__name__})", flush=True)
        return None


def live_signals():
    """Live-market signals for the bot, oldest first; [] when the store cannot be read (nothing is ever bet on a guess)."""
    import registry
    d, _ = registry.read_json(OUT)
    return sorted((s for s in ((d or {}).get("signals") or {}).values() if s.get("live_market")),
                  key=lambda s: s["alert_utc"])


def grade(now=None):
    import finals
    import registry
    now = now or datetime.now(timezone.utc)
    d, _ = registry.read_json(OUT)
    if not isinstance(d, dict):
        print("bm1 exchange: nothing recorded yet")
        return 0
    g, why = registry.read_json(GRADED)
    if not isinstance(g, dict):
        if why != "http 404":
            print(f"bm1 exchange: results unreadable ({why}) - nothing written")
            return 1
        g = {}
    res, n = g.setdefault("results", {}), 0
    for k, s in (d.get("signals") or {}).items():
        if k in res or s.get("no_price") or datetime.fromisoformat(s["start_utc"].replace("Z", "+00:00")) > now - timedelta(hours=3):
            continue
        r = finals.result_named(s["sport"], s["game"], s["start_utc"], s["market"], s["side"], s["line"])
        if r in ("W", "L", "P"):
            res[k] = {"result": r, "units": round(dec(s["price_after_fee"]) - 1, 4) if r == "W" else -1.0 if r == "L" else 0.0,
                      "market": f"{s['sport']} {s['market']}", "alert_utc": s["alert_utc"]}
            n += 1
    ok = registry.put_json(GRADED, g, message="BM1 exchange results") if n else True
    print(f"bm1 exchange: {n} newly graded, {len(res)} in all; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(grade())
