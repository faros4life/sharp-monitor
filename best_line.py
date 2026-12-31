#!/usr/bin/env python3
"""BEST CHOICE for a play Peter bets by hand (Dec 31, 2026; Peter: "when you tell me to manual play tell me the best choice to
take", "I want you to always take the best value").

One read of one game (2 Odds API credits), alternates included: the same side at numbers near the play (totals within 2, spreads
within 1), at every book he can bet, after fees, each against Pinnacle's no-vig price AT THAT SAME NUMBER. The highest value wins.
Nothing better than Pinnacle's fair = say so. Places nothing. Any failure returns "" and the alert goes out as it always did."""
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import book_check as bc
import liquidity_monitor as lm
import sharp_monitor as sm

NAME = {"prophetx": "ProphetX", "novig": "Novig", "kalshi": "Kalshi", "polymarket_us": "Polymarket US", "hardrockbet": "Hard Rock"}
SPAN = {"total": 2.0, "spread": 1.0}
MAX_AGE_S = 600          # an older quote is not a price he can count on
TIMEOUT_S = 6            # the alert never waits longer than this
MIN_LIMIT = 100          # an exchange offer with less than this behind it is not a bet


def books(now):
    import bm1_signal       # Hard Rock only from the date he is back in Florida
    return [b for b in NAME if b != "hardrockbet" or sm.iso(now) >= bm1_signal.HR_FROM]


def _dec(am):
    return 1 + (am / 100 if am > 0 else 100 / -am)


def event_id(a, screen):
    for g in (screen or {}).get("games") or []:
        if f"{g.get('away')} @ {g.get('home')}" == a.get("game") and str(g.get("start"))[:10] == str(a.get("start_utc"))[:10]:
            return g.get("id")
    return None


def fetch(sport, eid, mt):
    key = os.environ.get("ODDS_API_KEY", "")
    mk = "totals,alternate_totals" if mt == "total" else "spreads,alternate_spreads"
    q = urllib.parse.urlencode({"bookmakers": ",".join([*NAME, "pinnacle"]), "markets": mk, "oddsFormat": "american",
                                "includeBetLimits": "true", "apiKey": key})
    with urllib.request.urlopen(f"https://api.the-odds-api.com/v4/sports/{sport}/events/{eid}/odds?{q}", timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode())


def ladder(ev, now):
    """{book: {(outcome name, number): (american, limit)}} from quotes read in the last MAX_AGE_S, best price per number."""
    out = {}
    for bk in ev.get("bookmakers") or []:
        for m in bk.get("markets") or []:
            t = m.get("last_update") or bk.get("last_update")
            if t and (now - datetime.fromisoformat(t.replace("Z", "+00:00"))).total_seconds() > MAX_AGE_S:
                continue
            for o in m.get("outcomes") or []:
                if o.get("point") is None or not o.get("price"):
                    continue
                k, d = (o["name"], float(o["point"])), out.setdefault(bk["key"], {})
                if k not in d or _dec(o["price"]) > _dec(d[k][0]):
                    d[k] = (o["price"], o.get("bet_limit"))
    return out


def choices(ev, mt, name, other, line, allowed, now):
    """[(value %, book, number, american shown, limit)] best first. `other` = the opposite outcome's name."""
    L = ladder(ev, now)
    pin, out = L.get("pinnacle") or {}, []
    for b in allowed:
        for (n, pt), (am, lim) in (L.get(b) or {}).items():
            if n != name or abs(pt - line) > SPAN[mt] + 1e-9 or (lim is not None and lim < MIN_LIMIT):
                continue
            p, q = pin.get((name, pt)), pin.get((other, pt if mt == "total" else -pt))
            if not p or not q:
                continue                    # no fair price at that number: never guessed
            a, c = 1 / _dec(p[0]), 1 / _dec(q[0])
            out.append((round(100 * (a / (a + c) * _dec(sm.net(am, b)) - 1), 2), b, pt, am, lim))
    return sorted(out, key=lambda x: (-x[0], x[1]))


def text(a, screen=None, now=None):
    """The BEST CHOICE block for one alert (sport, game, bet, start_utc), or "" when it cannot be read."""
    now = now or datetime.now(timezone.utc)
    try:
        if not os.environ.get("ODDS_API_KEY"):
            return ""
        teams = lm.split_teams(a["game"])
        mt, sd, line, _ = bc.parse_bet(a["bet"], teams, a["sport"])
        sport = next((k for k, c in sm.SPORTS.items() if c["label"] == a["sport"]), None)
        if screen is None:
            screen = json.load(open("odds_screen.json"))
        eid = event_id(a, screen)
        if mt not in SPAN or sd is None or not sport or not eid:
            return ""
        name, other = (("Over", "Under") if sd == "OVER" else ("Under", "Over")) if mt == "total" else (teams[sd], teams[1 - sd])
        c = choices(fetch(sport, eid, mt), mt, name, other, line, books(now), now)
        if not c:
            return "BEST CHOICE: no book you can use has a price near this number right now"
        v, b, pt, am, lim = c[0]
        play = f"{name} {pt:g}" if mt == "total" else f"{name} {pt:+g}"
        price = f"{am:+.0f}" if b == "hardrockbet" else f"{100 / _dec(am):.1f}% ({am:+.0f})"
        if v <= 0:
            return f"BEST CHOICE: PASS - nothing beats fair right now\nClosest: {play} on {NAME[b]} at {price}, value {v:+.1f}% after fee"
        return f"BEST CHOICE: {play} on {NAME[b]}\nTake it at {price} or better, value {v:+.1f}% after fee"
    except Exception as ex:
        print(f"best choice not read ({type(ex).__name__}) - the alert goes without it")
        return ""


def add(note, a, screen=None):
    """`note` with the block under its first line."""
    t = text(a, screen)
    head, _, rest = note.partition("\n")
    return f"{head}\n{t}\n\n{rest}" if t else note


if __name__ == "__main__":      # BL_BET='Under 158.5 (-110)' BL_GAME='A @ B' BL_SPORT=NCAAB: print it, send nothing
    s = json.load(open("odds_screen.json"))
    g = next(x for x in s["games"] if os.environ["BL_GAME"].lower() in f"{x['away']} @ {x['home']}".lower())
    x = {"game": f"{g['away']} @ {g['home']}", "bet": os.environ["BL_BET"], "sport": g["lg"], "start_utc": g["start"]}
    n = datetime.now(timezone.utc)
    tm = lm.split_teams(x["game"])
    mt, sd, ln, _ = bc.parse_bet(x["bet"], tm, x["sport"])
    nm, ot = (("Over", "Under") if sd == "OVER" else ("Under", "Over")) if mt == "total" else (tm[sd], tm[1 - sd])
    ev = fetch(next(k for k, c in sm.SPORTS.items() if c["label"] == g["lg"]), g["id"], mt)
    for c in choices(ev, mt, nm, ot, ln, books(n), n):
        print("QUOTE", *c)
    print("QUOTE", text(x, s).replace("\n", " | "))
