#!/usr/bin/env python3
"""EXECUTION TIMING (Peter, Dec 17: "Determine whether waiting, taking immediately or resting at fair improves results.
No future information in decisions."). Research only - places nothing, changes nothing.

For every graded sharp alert since the minute-odds archive began (Dec 7), from the archived odds the monitor already
paid for (minstore, 0 credits):
  - the alert book's price at the alert's exact line, and Pinnacle's no-vig fair, at the alert and +1/+5/+15/+30/+60 min
    (the first snapshot at or after each mark, within 5 minutes)
  - TAKE NOW      bet at the alert price (the logged after-fee price)
  - WAIT k        bet at the alert book's price at +k only if the exact line is still offered; otherwise no bet
  - REST AT FAIR  a bid at Pinnacle's no-vig fair AT THE ALERT (known then), filled at the first snapshot within 60 min
                  where the alert book offers that price or better at the exact line; never filled -> no bet
Each decision uses only prices at or before its own time. Grading uses the alert's own settled result.
Prices after the venue's fee (exchange_lag.eff). Units and counts only in the log."""
import glob
import gzip
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import exchange_lag as EL

SPORT_KEY = {"NBA": "basketball_nba", "NCAAB": "basketball_ncaab", "NFL": "americanfootball_nfl",
             "NCAAF": "americanfootball_ncaaf", "NHL": "icehockey_nhl"}
MK = {"spr": "spreads", "rl": "spreads", "tot": "totals", "ml": "h2h"}
BOOK = {"novig": "novig", "prophetx": "prophetx", "kalshi": "kalshi", "hardrockbet": "hardrockbet"}
OFFS = (0, 1, 5, 15, 30, 60)
TOL = timedelta(minutes=5)


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def dec(am):
    am = float(am)
    return 1 + (am / 100 if am > 0 else 100 / -am)


def toks(s):
    return {w for w in re.findall(r"[a-z]+", str(s or "").lower()) if len(w) > 2}


def load(dirpath, sport_key):
    snaps = []
    for f in glob.glob(os.path.join(dirpath, "**", f"{sport_key}-*.json.gz"), recursive=True):
        try:
            d = json.load(gzip.open(f, "rt"))
        except Exception:
            continue
        t = T(d.get("recv_utc"))
        if t:
            snaps.append((t, d.get("events") or []))
    snaps.sort(key=lambda s: s[0])
    return snaps


def find_event(events, a):
    want = toks(a.get("game"))
    for e in events:
        if len(want & (toks(e.get("home_team")) | toks(e.get("away_team")))) >= 2:
            return e
    return None


def outcome(e, book, mk, side_name, point, kind):
    """(decimal price, point) for our side in `book`, or None."""
    for b in e.get("bookmakers") or []:
        if b.get("key") != book:
            continue
        for m in b.get("markets") or []:
            if m.get("key") != mk:
                continue
            for o in m.get("outcomes") or []:
                if kind == "tot":
                    if str(o.get("name", "")).lower() != side_name:
                        continue
                elif not (toks(o.get("name")) & toks(side_name)):
                    continue
                if o.get("price") is None:
                    continue
                return dec(o["price"]), o.get("point")
    return None


def fair(e, mk, side_name, point, kind):
    """Pinnacle no-vig probability for our side at OUR line, or None if Pinnacle is not at our line."""
    for b in e.get("bookmakers") or []:
        if b.get("key") != "pinnacle":
            continue
        for m in b.get("markets") or []:
            if m.get("key") != mk:
                continue
            os_ = [o for o in m.get("outcomes") or [] if o.get("price") is not None]
            if len(os_) != 2:
                return None
            mine = [o for o in os_ if (str(o.get("name", "")).lower() == side_name if kind == "tot"
                                       else bool(toks(o.get("name")) & toks(side_name)))]
            if len(mine) != 1:
                return None
            if point is not None and mine[0].get("point") is not None and abs(float(mine[0]["point"]) - float(point)) > 1e-9:
                return None
            p = [1 / dec(o["price"]) for o in os_]
            return (1 / dec(mine[0]["price"])) / sum(p)
    return None


def side_of(a):
    bet = str(a.get("bet") or "")
    if a.get("kind") == "tot":
        return "under" if bet.lower().startswith("under") else "over"
    return re.sub(r"\s*[+-]?\d+(\.\d+)?\s*(\(.*)?$", "", bet).strip() or a.get("side") or ""


def units(dnet, res):
    return {"W": dnet - 1, "L": -1.0, "P": 0.0}.get(res)


def main(dirpath, since="2026-12-07"):
    A = json.load(open("alerts.json")).get("alerts") or []
    A = [a for a in A if str(a.get("alert_utc") or "") >= since and a.get("result") in ("W", "L", "P")
         and a.get("book_key") in BOOK and a.get("kind") in MK and a.get("sport") in SPORT_KEY]
    snaps = {}
    S = {"TAKE NOW": [], **{f"WAIT {k}": [] for k in OFFS[1:]}, "REST AT FAIR": []}
    drift = {k: [] for k in OFFS[1:]}
    joined = 0
    for a in A:
        sk = SPORT_KEY[a["sport"]]
        if sk not in snaps:
            snaps[sk] = load(dirpath, sk)
        t0 = T(a["alert_utc"])
        st = T(a.get("start_utc"))
        mk, kind, book = MK[a["kind"]], a["kind"], BOOK[a["book_key"]]
        side, pt = side_of(a), a.get("point")
        path = {}
        for k in OFFS:
            tk = t0 + timedelta(minutes=k)
            if st and tk >= st:
                continue
            sn = next(((t, ev) for t, ev in snaps[sk] if tk <= t <= tk + TOL), None)
            if not sn:
                continue
            e = find_event(sn[1], a)
            if not e:
                continue
            o = outcome(e, book, mk, side, pt, kind)
            f = fair(e, mk, side, pt, kind)
            same = o and (pt is None or (o[1] is not None and abs(float(o[1]) - float(pt)) < 1e-9))
            path[k] = {"net": EL.eff(book if book != "novig" else "novig.us", o[0]) if same else None, "fair": f}
        if 0 not in path:
            continue
        joined += 1
        res = a["result"]
        S["TAKE NOW"].append(units(dec(a["price_after_fee"]), res))
        for k in OFFS[1:]:
            if k in path and path[k]["net"] is not None:
                S[f"WAIT {k}"].append(units(path[k]["net"], res))
            if k in path and path[0]["fair"] is not None and path[k]["fair"] is not None:
                drift[k].append(100 * (path[k]["fair"] - path[0]["fair"]))   # + = Pinnacle moves further our way
        f0 = path[0]["fair"]
        if f0:
            bid = 1 / f0           # decimal at fair, known at the alert
            got = next((path[k] for k in OFFS if k in path and path[k]["net"] is not None and path[k]["net"] >= bid), None)
            if got:
                S["REST AT FAIR"].append(units(bid, res))
    print(f"EXECUTION TIMING - graded sharp alerts since {since} on Novig/ProphetX/Kalshi/Hard Rock: {len(A)}; "
          f"joined to the minute archive at the alert: {joined}")
    base = len(S["TAKE NOW"])
    for name, xs in S.items():
        xs = [x for x in xs if x is not None]
        if xs:
            h = len(xs) // 2
            print(f"  {name:13s} bets {len(xs):4d} ({100 * len(xs) / max(1, base):.0f}% of alerts) | ROI {100 * sum(xs) / len(xs):+.1f}% "
                  f"| units {sum(xs):+.1f} | halves {100 * sum(xs[:h]) / max(1, h):+.1f}/{100 * sum(xs[h:]) / max(1, len(xs) - h):+.1f}")
        else:
            print(f"  {name:13s} bets 0")
    print("  PINNACLE FAIR DRIFT after the alert (no-vig points, + = toward our side):")
    for k, v in drift.items():
        if v:
            print(f"    +{k:>2} min: n {len(v)} | mean {sum(v) / len(v):+.2f} | moved our way {sum(1 for x in v if x > 0)}/{len(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "odds_restore"))
