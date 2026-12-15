#!/usr/bin/env python3
"""12K v2 cumulative result for the $1,000 loss pause (Peter, FINAL APPROVAL Dec 11 2026 4:26 PM: "Automatic pause at
$1,000 cumulative loss").

Hourly. Reads the bot's own order rows from the private registry (the store keeps 4 days), keeps every 12K v2 order leg
it has ever seen in health/k12v2_orders.json (private), refreshes each leg's fill, grades finished games from ESPN at
the leg's own line (fair_replay.settle, the research grader), and writes health/k12v2_pnl.json:
    {"pnl": <cumulative $ result of all graded legs>, "graded_legs", "open_legs", "since", "updated_utc"}
executor.k12v2_loss_ok() refuses every new v2 order when pnl <= -$1,000, and ALSO when this file is missing, unreadable
or older than 3 hours - a broken grader can only stop v2, never let it run past the stop.

Fills: a TAKE leg counts what the venue filled (executor._acct_fill). A REST leg counts its reconciled fill
(executor.reconciled_amount, the same reconciliation the daily stop uses); where that is unknown, a LOSING leg counts
its full ask and a WINNING leg counts nothing - the side that pauses earlier, never later.
The dollar figures live only in the private registry. The log prints counts only."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import executor as ex
import fair_replay as fr
import liquidity_monitor as lm
import registry

STATE, OUT = "health/k12v2_orders.json", "health/k12v2_pnl.json"
BET_RE = re.compile(r"^(?P<side>.+?) (?P<line>[+-]\d+(?:\.\d+)?) \((?P<am>[+-]\d+)\)$")


def legs_of(row):
    for kind, lo in [("take", row.get("live_order") or {}), ("rest", row.get("live_rest") or {})] + \
            [("take", x or {}) for x in (row.get("live_more") or [])]:
        if lo.get("status") == "placed" and lo.get("order_id"):
            yield kind, lo


def filled(kind, lo):
    """(filled stake or None if unknown, asked stake)."""
    asked = float(lo.get("asked_stake") or lo.get("stake") or 0) or None
    try:
        if kind == "take":
            f = ex._acct_fill(lo)
            return (None if f is None else float(f)), asked
        use, _ = ex.reconciled_amount(lo, float(asked or 0), True)
        return (None if use is None else float(use)), asked
    except Exception:
        return None, asked


def dec_of(lo, am_txt):
    for k in ("am", "shown", "price_american"):
        try:
            a = int(lo.get(k))
            return 1 + (a / 100.0 if a > 0 else 100.0 / abs(a))
        except (TypeError, ValueError):
            continue
    a = int(am_txt)
    return 1 + (a / 100.0 if a > 0 else 100.0 / abs(a))


KALSHI_SHORT = {"Los Angeles C": "Los Angeles Chargers", "Los Angeles R": "Los Angeles Rams", "New York G": "New York Giants",
                "New York J": "New York Jets", "New York R": "New York Rangers", "New York I": "New York Islanders"}


def _full(name):
    """Kalshi's one-letter city suffixes are ambiguous on a day both city teams play (LA Chargers + Rams, Dec 13)."""
    for k, v in KALSHI_SHORT.items():
        if name.strip() == k:
            return v
    return name


def row_bet_game(row):
    """(bet text, game) for a ledger row. Dec 15 defect: the registry stores ledger rows, which carry NO "bet"/"game"
    text, so every v2 leg had bet=None, grade() returned None and the $1,000 stop graded 0 of 9 legs (blind).
    Built from the row's own key ('NHL|Columbus vs New York R|side|New York R') and its alert line/price."""
    bet, game = row.get("bet"), row.get("game")
    parts = [x for x in str(row.get("key") or "").split("|") if x]
    if parts and parts[0].lower() in ("12k", "rules", "board", "r1", "lane2", "bm1"):
        parts = parts[1:]
    if not game and len(parts) >= 2:
        game = " vs ".join(_full(t) for t in re.split(r" @ | vs\.? | at ", parts[1]))
    if not bet and len(parts) >= 4 and parts[2] == "side":
        try:
            bet = f"{_full(parts[3])} {float(row.get('alert_line')):+g} ({int(round(float(row.get('alert_price_after_fee')))):+d})"
        except (TypeError, ValueError):
            bet = None
    return bet, game


def grade(leg):
    m = BET_RE.match(str(leg.get("bet") or ""))
    g = str(leg.get("game") or "")
    teams = [t.strip() for t in re.split(r" @ | vs\.? | at ", g) if t.strip()]
    if not m or len(teams) != 2:
        return None
    side = m.group("side")
    lg = str(leg.get("league") or "NFL").upper()   # Dec 12: NHL legs grade as NHL
    tk = lambda v: lm.toks(str(v or ""), lg)
    mine = [t for t in teams if tk(t) & tk(side)]
    if len(mine) != 1:
        return None
    other = [t for t in teams if t != mine[0]][0]
    r = {"fixture": leg.get("key"), "market": "spreads", "side": "1", "n1": mine[0], "n2": other,
         "line": float(m.group("line")), "start_utc": leg.get("start_utc"), "league": lg}
    return fr.settle(r)


def main():
    now = datetime.now(timezone.utc)
    # Dec 12 (Peter, 1:53 PM - Denver -2.5 refused "12K v2 loss ledger stale"): GitHub's hourly cron for this job fired
    # once between 12:53 and 18:27 UTC, the file aged past 3h, and the executor (correctly) refused every v2 order. The
    # job now also runs after every executor run; K12PNL_MIN_AGE_MIN makes those runs grade only when the result is at
    # least that many minutes old, so it refreshes about every 40 min instead of on every run. The 3h refusal is unchanged.
    _min = float(os.environ.get("K12PNL_MIN_AGE_MIN") or 0)
    if _min > 0:
        cur, _w = registry.read_json(OUT)
        try:
            age = (now - datetime.fromisoformat(str((cur or {}).get("updated_utc")).replace("Z", "+00:00"))).total_seconds() / 60
        except Exception:
            age = None
        if age is not None and age < _min:
            print(f"K12V2 PNL: result is {age:.0f} min old (under {_min:.0f}) - fresh, nothing to do")
            return 0
    try:
        ex.VENUE["idx"], ex.VENUE["why"] = ex.nvr.load_venue()
    except Exception:
        pass
    data = registry.load() or {}
    rows = data.get("orders") or []
    st, why = registry.read_json(STATE)
    if st is None and why and "404" not in str(why) and "missing" not in str(why):
        print(f"K12V2 PNL: state unreadable ({why}) - nothing written, the executor will refuse when the file ages")
        return 1
    legs = (st or {}).get("legs") or {}
    seen = 0
    for row in rows:
        if row.get("source") != "12k" or not row.get("k12_v2"):
            continue
        for kind, lo in legs_of(row):
            oid = str(lo["order_id"])
            f, asked = filled(kind, lo)
            _bet, _game = row_bet_game(row)
            _m = BET_RE.match(str(_bet or ""))
            cur = legs.get(oid) or {}
            cur.update({"key": row.get("key"), "league": ex.k12_league(row.get("key") or "") or "NFL",
                        "game": _game or cur.get("game"), "bet": _bet or cur.get("bet"),
                        "start_utc": row.get("start_utc"), "tier": row.get("k12_tier"), "kind": kind,
                        "book": lo.get("book"), "asked": asked, "filled": f if f is not None else cur.get("filled"),
                        "am": lo.get("am") or lo.get("shown") or (_m.group("am") if _m else None)})
            legs[oid] = cur
            seen += 1
    graded = pend = 0
    for oid, leg in legs.items():
        st_t = ex.iso_t(leg.get("start_utc"))
        if leg.get("result") in ("W", "L", "P") or not st_t or now < st_t + timedelta(hours=4):
            continue
        try:
            leg["result"] = grade(leg)
        except Exception:
            leg["result"] = None
    pnl = 0.0
    byl = {"NFL": 0.0, "NHL": 0.0}   # Dec 12: each league has its own $1,000 stop
    byk = {}                         # Dec 12 (Peter): take and resting fills tracked separately, per league
    for leg in legs.values():
        res = leg.get("result")
        if res not in ("W", "L", "P"):
            pend += 1
            continue
        graded += 1
        f, asked = leg.get("filled"), leg.get("asked") or 0
        d = 0.0
        if res == "L":
            d = -float(f if f is not None else asked)
        elif res == "W" and f:
            try:
                d = float(f) * (dec_of(leg, leg.get("am")) - 1)
            except Exception:
                d = 0.0
        pnl += d
        lg = str(leg.get("league") or "NFL").upper()
        byl[lg] = byl.get(lg, 0.0) + d
        kk = f"{lg} {leg.get('kind') or '?'}"
        b = byk.setdefault(kk, {"legs": 0, "W": 0, "L": 0, "P": 0, "pnl": 0.0, "risk": 0.0})
        b["legs"] += 1
        b[res] += 1
        b["pnl"] = round(b["pnl"] + d, 2)
        b["risk"] = round(b["risk"] + float(f if f is not None else asked or 0), 2)
    registry.put_json(STATE, {"legs": legs, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}, "12K v2 order legs")
    registry.put_json(OUT, {"pnl": round(pnl, 2), "pnl_by_league": {k: round(v, 2) for k, v in byl.items()},
                            "by_league_leg": byk,
                            "graded_legs": graded, "open_legs": pend, "since": ex.K12_V2_START,
                            "stop": -ex.K12_V2_LOSS_STOP, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
                      "12K v2 cumulative result")
    hit = [k for k, v in byl.items() if v <= -ex.K12_V2_LOSS_STOP]
    print(f"K12V2 PNL: legs known {len(legs)} (rows this run {seen}), graded {graded}, open {pend}; "
          f"loss stop {'REACHED for ' + ', '.join(hit) + ' - that league refuses new orders' if hit else 'not reached'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
