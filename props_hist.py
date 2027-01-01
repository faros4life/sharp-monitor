#!/usr/bin/env python3
"""NBA PLAYER PROPS vs PINNACLE (Jan 1, 2027; Peter: "Do it"). Read-only research: no order, no alert.

Rule, fixed Jan 1 before any result was read:
  look     2h00m before tip: points, rebounds, assists, threes, PRA. A price at Novig, ProphetX or Hard Rock on the same player,
           number and side as Pinnacle (both Pinnacle sides quoted) worth >= +2% after fees against Pinnacle's no-vig.
  bet      the SAME book, number and side 10 minutes later, whatever its price then, if still offered. One bet per player + stat
           (the highest value at the look). 1 unit. A player who did not play is void.
  discover 2026-27 season to Dec 31, 2026.  check once: 2025-26 regular season (locked until discovery is reported).
  pass     ROI after fees > 0 in both, per book. Nothing here goes live without Peter's yes.
MODE probe = a few games, coverage counts only. MODE pull = download once into R2, budget-gated. MODE test = grade."""
import collections
import gzip
import json
import math
import os
import statistics as st
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import oddsapi_hist as oh
import sharp_monitor as sm

S = "basketball_nba"
MK = "player_points,player_rebounds,player_assists,player_threes,player_points_rebounds_assists"
BK = "pinnacle,novig,prophetx,hardrockbet,kalshi"
BOOKS = ("novig", "prophetx", "hardrockbet", "kalshi")
STAT = {"player_points": ("PTS",), "player_rebounds": ("REB",), "player_assists": ("AST",), "player_threes": ("3PT",),
        "player_points_rebounds_assists": ("PTS", "REB", "AST")}
ROOT = "research/oddsapi/v1/basketball_nba/props"
ts = lambda v: datetime.fromisoformat(str(v).replace("Z", "+00:00"))
iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
SPENT = [0]


def get(path, **q):
    q["apiKey"] = os.environ["ODDS_API_KEY"]
    for n in range(5):
        try:
            with urllib.request.urlopen(f"https://api.the-odds-api.com/v4{path}?{urllib.parse.urlencode(q)}", timeout=40) as r:
                SPENT[0] += int(r.headers.get("x-requests-last") or 0)
                left = int(float(r.headers.get("x-requests-remaining") or 0))
                if left < oh.RESERVE + 1_500_000:          # the month's live feed comes first
                    raise SystemExit("STOP: budget floor")
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (404, 422):
                return None
            time.sleep(2 + 3 * n)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(2 + 3 * n)
    return None


def games(day):
    """[(event id, start, away, home)] starting on this US day."""
    a = datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc)
    d = get(f"/historical/sports/{S}/events", date=iso(a), commenceTimeFrom=iso(a), commenceTimeTo=iso(a + timedelta(hours=17)))
    return [(e["id"], e["commence_time"], e["away_team"], e["home_team"]) for e in (d or {}).get("data") or []]


def snap(eid, when):
    d = get(f"/historical/sports/{S}/events/{eid}/odds", date=iso(when), bookmakers=BK, markets=MK, oddsFormat="american")
    if not d or not d.get("data"):
        return None
    out = {"t": d.get("timestamp"), "q": {}}
    for b in d["data"].get("bookmakers") or []:
        for m in b["markets"]:
            for o in m["outcomes"]:
                if o.get("point") is not None and o.get("description"):
                    out["q"].setdefault(f"{m['key']}|{o['description']}|{o['name']}|{o['point']}", {})[b["key"]] = o["price"]
    return out


def signals(sn, lo=.02):
    """{(market, player): (value, side, number, book, price, fair)} - the best price per player + stat and book set."""
    best = {}
    for k, b in sn["q"].items():
        m, who, side, pt = k.split("|")
        opp = sn["q"].get(f"{m}|{who}|{'Under' if side == 'Over' else 'Over'}|{pt}") or {}
        if "pinnacle" not in b or "pinnacle" not in opp:
            continue
        x, y = 1 / dec(b["pinnacle"]), 1 / dec(opp["pinnacle"])
        for bk in BOOKS:
            if bk in b and abs(b[bk]) >= 100:
                v = x / (x + y) * dec(sm.net(b[bk], bk)) - 1
                if v >= lo and v > best.get((m, who), (-9,))[0]:
                    best[(m, who)] = (round(v, 4), side, float(pt), bk, b[bk], round(x / (x + y), 4))
    return best


def store():
    cl, bucket = oh.r2()
    return cl, bucket


def days(a, b):
    d = date.fromisoformat(a)
    while d <= date.fromisoformat(b):
        yield d
        d += timedelta(1)


def probe():
    for day in ("2025-11-12", "2026-01-14", "2026-03-18", "2026-10-28", "2026-11-18", "2026-12-16"):
        g = games(date.fromisoformat(day))
        have, both, sig = collections.Counter(), collections.Counter(), collections.Counter()
        for e in g[:2]:
            s0, s1 = snap(e[0], ts(e[1]) - timedelta(minutes=120)), None
            for k, b in ((s0 or {}).get("q") or {}).items():
                for x in b:
                    have[x] += 1
                    both[x] += "pinnacle" in b
            for v in signals(s0).values() if s0 else ():
                sig[v[3]] += 1
        print("ROW", day, "games", len(g), "prices", dict(have), "with Pinnacle", dict(both), "2%+", dict(sig), "credits", SPENT[0])


def pull():
    cl, bucket = store()
    for day in days(os.environ["PH_FROM"], os.environ["PH_TO"]):
        key = f"{ROOT}/{day}.json.gz"
        if oh.r2_has(cl, bucket, key):
            continue
        g = games(day)
        if not g:
            continue

        def one(e):
            t = ts(e[1])
            return {"id": e[0], "start": e[1], "away": e[2], "home": e[3], "look": snap(e[0], t - timedelta(minutes=120)), "bet": snap(e[0], t - timedelta(minutes=110))}
        with ThreadPoolExecutor(6) as p:
            rows = list(p.map(one, g))
        cl.put_object(Bucket=bucket, Key=key, Body=gzip.compress(json.dumps(rows).encode()))
        print("ROW", day, "games", len(rows), "with both looks", sum(bool(r["look"] and r["bet"]) for r in rows), "credits", SPENT[0], flush=True)


def norm(n):
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower().replace(".", "").replace("'", "").replace("-", " ")
    w = [x for x in n.split() if x not in ("jr", "sr", "ii", "iii", "iv")]
    return " ".join(w)


def espn(u):
    for n in range(4):
        try:
            with urllib.request.urlopen(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/{u}", timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(1 + 2 * n)
    return {}


def boxes(day, rows):
    """{(away, home): {player: {PTS, REB, AST, 3PT}}} from ESPN, finished games only."""
    out = {}
    for d in (day, day + timedelta(1)):
        for ev in espn(f"scoreboard?dates={d:%Y%m%d}&limit=50").get("events") or []:
            if not ((ev.get("status") or {}).get("type") or {}).get("completed"):
                continue
            c = {x["homeAway"]: x["team"]["displayName"].replace("LA Clippers", "Los Angeles Clippers") for x in ev["competitions"][0]["competitors"]}
            k = (c["away"], c["home"])
            if k in out or not any((r["away"], r["home"]) == k and abs((ts(r["start"]) - ts(ev["date"])).total_seconds()) < 14400 for r in rows):
                continue
            P = {}
            for t in (espn(f"summary?event={ev['id']}").get("boxscore") or {}).get("players") or []:
                for s in t["statistics"]:
                    L = s.get("names") or s.get("labels")
                    for a in s["athletes"]:
                        if a.get("didNotPlay") or not a.get("stats"):
                            continue
                        v = dict(zip(L, a["stats"]))
                        P[norm(a["athlete"]["displayName"])] = {"PTS": int(v["PTS"]), "REB": int(v["REB"]), "AST": int(v["AST"]), "3PT": int(v["3PT"].split("-")[0])}
            out[k] = P
    return out


def line(nm, v):
    if len(v) < 2:
        return print("ROW", nm, len(v))
    u, by = [x["u"] for x in v], collections.defaultdict(list)
    for x in v:
        by[x["g"]].append(x["u"])
    m = st.mean(u)
    se = math.sqrt(sum(sum(y - m for y in g) ** 2 for g in by.values())) / len(u)     # one game = one cluster
    print("ROW", f"{nm:34} {sum(x['r'] == 'W' for x in v)}-{sum(x['r'] == 'L' for x in v)}-{sum(x['r'] == 'P' for x in v)}  ROI {100 * m:+.1f}%  +/-{196 * se:.1f}  value said {100 * st.mean(x['v'] for x in v):+.1f}%  price kept {100 * st.mean(x['kept'] for x in v):.0f}%  games {len(by)}")


def test():
    cl, bucket = store()
    B, void, nomatch, gone = [], 0, 0, 0
    for day in days(os.environ["PH_FROM"], os.environ["PH_TO"]):
        rows = oh.r2_get(cl, bucket, f"{ROOT}/{day}.json.gz")
        if not rows:
            continue
        box = boxes(day, rows)
        for r in rows:
            P = box.get((r["away"], r["home"]))
            if not P or not r["look"] or not r["bet"]:
                nomatch += 1
                continue
            for (m, who), (v, side, pt, bk, am, fair) in signals(r["look"]).items():
                q = r["bet"]["q"]
                now = (q.get(f"{m}|{who}|{side}|{pt}") or {}).get(bk)
                if now is None:
                    gone += 1
                    continue
                s = P.get(norm(who))
                if s is None:
                    void += 1
                    continue
                x = sum(s[k] for k in STAT[m])
                w = None if x == pt else (x > pt) == (side == "Over")
                n = sm.net(now, bk)
                pn, po = (q.get(f"{m}|{who}|{side}|{pt}") or {}).get("pinnacle"), (q.get(f"{m}|{who}|{'Under' if side == 'Over' else 'Over'}|{pt}") or {}).get("pinnacle")
                v2 = None if not pn or not po else (1 / dec(pn)) / (1 / dec(pn) + 1 / dec(po)) * dec(n) - 1
                B.append({"d": str(day), "g": r["id"], "m": m, "side": side, "bk": bk, "v": v, "v2": v2, "kept": dec(now) >= dec(am) - 1e-9, "am": now, "r": "P" if w is None else "W" if w else "L", "u": 0 if w is None else dec(n) - 1 if w else -1.0})
    print("ROW bets", len(B), "player did not play / not matched", void, "offer gone in 10 min", gone, "games unread", nomatch)
    line("ALL", B)
    for b in BOOKS:
        line(b, [x for x in B if x["bk"] == b])
    line("still 2%+ when bet", [x for x in B if x["v2"] is not None and x["v2"] >= .02])
    for b in BOOKS:
        line(f"  still 2%+ {b}", [x for x in B if x["bk"] == b and x["v2"] is not None and x["v2"] >= .02])
    line("no longer 2% when bet", [x for x in B if x["v2"] is not None and x["v2"] < .02])
    for s in ("Over", "Under"):
        line(s, [x for x in B if x["side"] == s])
    for m in STAT:
        line(m, [x for x in B if x["m"] == m])
    for lo, hi in ((.02, .03), (.03, .05), (.05, .1), (.1, 9)):
        line(f"value {lo:.0%} to {hi:.0%}", [x for x in B if lo <= x["v"] < hi])
    line("price plus money", [x for x in B if x["am"] > 0]); line("price minus", [x for x in B if x["am"] < 0])
    ds = sorted({x["d"] for x in B}); h = ds[len(ds) // 2] if ds else ""
    line("first half of dates", [x for x in B if x["d"] < h]); line("second half of dates", [x for x in B if x["d"] >= h])


if __name__ == "__main__":
    {"probe": probe, "pull": pull, "test": test}[os.environ.get("PH_MODE", "probe")]()
    print("ROW credits this run", SPENT[0])
