#!/usr/bin/env python3
"""Jan 1, 2027 (Peter: "You need to find an edge" - CBB or NBA): do first halves, team totals and props have BOTH a Pinnacle price and a
price at a book he can bet? One live read of a few games, counts and prices only. Writes nothing, places nothing."""
import collections
import json
import os
import urllib.parse
import urllib.request

import sharp_monitor as sm

B = ["hardrockbet", "novig", "prophetx", "kalshi", "pinnacle"]
M = {"basketball_ncaab": "h2h,spreads,totals,spreads_h1,totals_h1,h2h_h1,team_totals,alternate_team_totals,team_totals_h1",
     "basketball_nba": "spreads_h1,totals_h1,spreads_q1,totals_q1,team_totals,alternate_team_totals,player_points,player_rebounds,player_assists,player_threes,player_points_rebounds_assists"}
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)


def main():
    s = json.load(open("odds_screen.json"))
    for sport, mk in M.items():
        lg = sm.SPORTS[sport]["label"]
        gs = sorted((g for g in s["games"] if g["lg"] == lg and g["start"] > s["updated_utc"]), key=lambda g: g["start"])
        have, both, good, ex, cr, out = collections.Counter(), collections.Counter(), collections.Counter(), {}, 0, []
        for g in gs[:12]:
            q = urllib.parse.urlencode({"bookmakers": ",".join(B), "markets": mk, "oddsFormat": "american", "includeBetLimits": "true", "apiKey": os.environ["ODDS_API_KEY"]})
            try:
                with urllib.request.urlopen(f"https://api.the-odds-api.com/v4/sports/{sport}/events/{g['id']}/odds?{q}", timeout=20) as r:
                    cr += int(r.headers.get("x-requests-last") or 0); ev = json.loads(r.read().decode())
            except Exception as e:
                print("ROW", lg, type(e).__name__, getattr(e, "code", "")); continue
            P = {}
            for b in ev["bookmakers"]:
                for m in b["markets"]:
                    have[(m["key"], b["key"])] += 1
                    for o in m["outcomes"]:
                        P.setdefault((m["key"], o.get("description")), {}).setdefault(b["key"], {})[(o["name"], o.get("point"))] = (o["price"], o.get("bet_limit"))
            opp = {"Over": "Under", "Under": "Over"}
            for (k, who), bb in P.items():
                pin = bb.get("pinnacle") or {}
                for (n, pt), (pa, _) in pin.items():
                    o = pin.get((opp[n], pt)) if n in opp else next((v for (n2, p2), v in pin.items() if n2 != n and (pt is None or p2 == -pt)), None)
                    if not o:
                        continue
                    f = (1 / dec(pa)) / (1 / dec(pa) + 1 / dec(o[0]))
                    for b in B[:-1]:
                        x = (bb.get(b) or {}).get((n, pt))
                        if x:
                            v = 100 * (f * dec(sm.net(x[0], b)) - 1)
                            both[(k, b)] += 1
                            if v >= 2 and (x[1] is None or x[1] >= 50):
                                good[(k, b)] += 1; out.append((round(v, 1), g["away"] + " @ " + g["home"], k, who, n, pt, b, x, pa))
        print("ROW", lg, "games", min(12, len(gs)), "credits", cr)
        for k in sorted({k for k, _ in have}):
            print("ROW  ", k, {b: (have[(k, b)], both[(k, b)], good[(k, b)]) for b in B if have[(k, b)]})
        for o in sorted(out, key=lambda o: -o[0])[:25]:
            print("ROW   +", *o)


if __name__ == "__main__":
    main()
