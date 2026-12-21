#!/usr/bin/env python3
"""FREE PINNACLE REFERENCE (Dec 21, 2026; Peter: "everything that cost 0 keep" after paid data was switched off).

Pinnacle's main spread and total for upcoming games, from OddsPapi's FREE-ACCOUNT key only (ODDSPAPI_FREE_KEY). The paid
key is never read here. Two kinds of call, both $0:
  /historical-odds   free path on every plan (credit_gate.FREE_PATHS) - one per game, at most every REFRESH_MIN minutes
  /fixtures          counts against the free account's own monthly allowance (no money): at most once per league per
                     FX_EVERY_H hours, only when the cached schedule does not reach FX_AHEAD_H hours ahead
Writes registry pin/pin_screen.json in the odds_screen.json shape (games[].books.pinnacle.s / .t), which
standing_depth.py uses for the Pinnacle-distance field when the paid odds screen is off. Monitoring only.
Public log: counts only.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pin_backup as pb

FREE = (os.environ.get("ODDSPAPI_FREE_KEY") or "").strip()
TOURN = {"NFL": 31, "NBA": 132, "NHL": 234, "NCAAB": 648}     # clv_ledger.TOURN + NCAAB_VERIFIED_TID
pb.SPORT_ID.update({"NCAAB": 11})
pb.LEAGUES = set(pb.SPORT_ID)
pb.BOOK = os.environ.get("PIN_FREE_BOOK", "") or "pinnacle"   # the free account's Pinnacle history slug
pb._key = lambda: FREE                                         # free key only, never the paid key
pb.FRESH_MIN = 180   # a reference line for tomorrow's game may not tick every 20 min; 3h-old is still Pinnacle's number
AHEAD_H = 30
REFRESH_MIN = 30
FX_AHEAD_H = 36
FX_EVERY_H = 20
BUDGET_S = float(os.environ.get("PIN_FREE_BUDGET_S", "") or "420")
STATE = "pin/state.json"
OUT = "pin/pin_screen.json"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def tp(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


def refresh_fixtures(st, now, calls):
    """Top up the fixture cache per league from the free key, only when it does not reach FX_AHEAD_H ahead."""
    fx = st.setdefault("fixtures", {})
    last = st.setdefault("fx_last", {})
    for lg, tid in TOURN.items():
        ahead = max((tp(f.get("start")) for f in fx.values() if f.get("lg") == lg and tp(f.get("start"))), default=None)
        if ahead and ahead >= now + timedelta(hours=FX_AHEAD_H):
            continue
        lt = tp(last.get(lg))
        if lt and now - lt < timedelta(hours=FX_EVERY_H):
            continue
        try:
            q = {"tournamentId": tid, "from": now.strftime("%Y-%m-%d"), "to": (now + timedelta(days=3)).strftime("%Y-%m-%d"),
                 "apiKey": FREE}
            import urllib.parse, urllib.request
            with urllib.request.urlopen(f"{pb.BASE}/fixtures?{urllib.parse.urlencode(q)}", timeout=30) as r:
                d = json.loads(r.read().decode())
        except Exception as ex:
            print(f"fixtures {lg}: failed ({type(ex).__name__})")
            continue
        calls["fixtures"] += 1
        last[lg] = iso(now)
        for f in d if isinstance(d, list) else []:
            fid = f.get("fixtureId")
            if not fid:
                continue
            fx[str(fid)] = {"lg": lg, "start": f.get("startTime") or f.get("trueStartTime"),
                            "n1": f.get("participant1Name"), "n2": f.get("participant2Name"),
                            "p1": f.get("participant1Name"), "p2": f.get("participant2Name")}
    for k in [k for k, f in fx.items() if (tp(f.get("start")) or now) < now - timedelta(days=1)]:
        fx.pop(k)


def screen_entry(lg, f, bk):
    """odds_screen.json-shaped game from a pin_backup Odds-API-style bookmaker (American prices)."""
    s, t = {}, {}
    for m in bk.get("markets") or []:
        if m["key"] == "spreads":
            for o in m["outcomes"]:
                s[o["name"]] = [o["point"], o["price"]]
        elif m["key"] == "totals":
            for o in m["outcomes"]:
                t[o["name"]] = [o["point"], o["price"]]
    return {"lg": lg, "away": f.get("n1"), "home": f.get("n2"), "start": f.get("start"),
            "books": {"pinnacle": {"s": s, "t": t, "last_update": bk.get("last_update"), "source": "OddsPapi free key"}}}


def main():
    import registry
    if not FREE:
        print("no free key - nothing read")
        return 0
    now = datetime.now(timezone.utc)
    st, why = registry.read_json(STATE)
    if not isinstance(st, dict):
        if why != "http 404":
            print(f"state unreadable ({why}) - nothing written")
            return 1
        st = {}
    if not st.get("fixtures"):
        try:
            st["fixtures"] = dict(json.load(open("oddspapi/fixtures.json")).get("fixtures") or {})
        except Exception:
            st["fixtures"] = {}
    calls = {"fixtures": 0, "odds": 0}
    refresh_fixtures(st, now, calls)
    pb._fx = st["fixtures"]
    pb._mk = None
    pb._load()
    pb.BUDGET_S = BUDGET_S
    out, _ = registry.read_json(OUT)
    games = {g["fid"]: g for g in (out or {}).get("games", [])} if isinstance(out, dict) else {}
    got = st.setdefault("got", {})
    todo = sorted(((fid, f) for fid, f in st["fixtures"].items() if f.get("lg") in pb.LEAGUES
                   and now < (tp(f.get("start")) or now) <= now + timedelta(hours=AHEAD_H)),
                  key=lambda x: x[1]["start"])
    # which Pinnacle slug does the free account serve? (Nov 3: "pinnacle"; the paid plan's is "pinnacle+30")
    if todo and not os.environ.get("PIN_FREE_BOOK"):
        for slug in ("pinnacle", "pinnacle+30"):
            pb.BOOK = slug
            pb._cache.clear()
            calls["odds"] += 1
            if pb.fetch(todo[0][0]) is not None:
                break
            print(f"slug {slug}: {pb.LAST_ERR[0]}")
    t0 = time.time()
    for fid, f in todo:
        lt = tp(got.get(fid))
        if lt and now - lt < timedelta(minutes=REFRESH_MIN):
            continue
        if time.time() - t0 > BUDGET_S:
            break
        pb._frozen[0] = False   # one fixture with no fresh line must not stop the rest
        bk = pb.bookmaker(f["lg"], f.get("n2"), f.get("n1"), f.get("start"), fmt="american", now=now)
        calls["odds"] += 1
        got[fid] = iso(now)
        if bk:
            games[fid] = dict(screen_entry(f["lg"], f, bk), fid=fid)
    live = {fid for fid, f in st["fixtures"].items() if (tp(f.get("start")) or now) > now}
    games = {k: g for k, g in games.items() if k in live}
    st["got"] = {k: v for k, v in got.items() if k in live}
    doc = {"updated_utc": iso(now), "source": "OddsPapi free key (Pinnacle), $0", "games": list(games.values())}
    ok = registry.put_json(OUT, doc, message="free pinnacle screen") and registry.put_json(STATE, st, message="free pinnacle state")
    print(f"pin-free: {len(todo)} games in the next {AHEAD_H}h, {calls['odds']} free odds reads, "
          f"{calls['fixtures']} free-account fixture calls, {len(games)} games with Pinnacle lines; "
          f"slug {pb.BOOK}; backup stats {dict(pb.STATS)}; last error {pb.LAST_ERR[0]}; write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
