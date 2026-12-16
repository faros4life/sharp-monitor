#!/usr/bin/env python3
"""Pro-systems test #8 (registration research/REGISTRATION_2026-12-15_pro_systems.md): NBA fatigue. 0 Odds API credits.

Spot (frozen): HOME team on the 2nd night of a back-to-back, VISITOR did not play the previous day. Bet the VISITOR against
the spread. Sub-cell reported, not separately chosen: the home team travelled EAST into the game (yesterday's venue in an
earlier time zone than today's).
Line: ESPN scoreboard odds (the line ESPN shows for the game, close to the closing number) at a standard -110; Pinnacle
closing lines are not stored for every NBA game, so this is an ATS test at a typical retail price, stated as such.
Discovery = 2025-26 regular season, validation = 2026-27 to date (read once). Grading = ESPN final scores.
Counts and units only.
"""
import json
import math
import random
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

WINDOWS = {"DISC": (date(2025, 10, 21), date(2026, 4, 12)), "VAL": (date(2026, 10, 20), date.today() - timedelta(days=1))}
DEC = 1 + 100 / 110
# UTC offset (standard time) of each team's home arena, by ESPN abbreviation
TZ = {"ATL": -5, "BOS": -5, "BKN": -5, "CHA": -5, "CHI": -6, "CLE": -5, "DAL": -6, "DEN": -7, "DET": -5, "GS": -8,
      "HOU": -6, "IND": -5, "LAC": -8, "LAL": -8, "MEM": -6, "MIA": -5, "MIL": -6, "MIN": -6, "NO": -6, "NY": -5,
      "OKC": -6, "ORL": -5, "PHI": -5, "PHX": -7, "POR": -8, "SAC": -8, "SA": -6, "TOR": -5, "UTAH": -7, "WSH": -5}


def board(day):
    u = ("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?"
         + urllib.parse.urlencode({"dates": day.strftime("%Y%m%d"), "limit": "100"}))
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
                return json.loads(r.read()).get("events", [])
        except Exception:
            pass
    return None


DIAG = {"events": 0, "not_done": 0, "not_regular": 0, "no_scoreboard_odds": 0, "core_odds": 0, "no_odds": 0}


def core_spread(ev):
    """Fallback when the scoreboard carries no odds for a finished game: ESPN core odds (first provider)."""
    try:
        eid = ev["id"]
        cid = (ev.get("competitions") or [{}])[0].get("id", eid)
        u = f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{eid}/competitions/{cid}/odds"
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
            items = json.loads(r.read()).get("items") or []
        for o in items:
            if o.get("spread") is not None:
                return o
    except Exception:
        pass
    return None


def parse(ev, want_odds=False):
    DIAG["events"] += 1
    comp = (ev.get("competitions") or [{}])[0]
    if not (comp.get("status") or {}).get("type", {}).get("completed"):
        DIAG["not_done"] += 1
        return None
    if (ev.get("season") or {}).get("type") not in (2, None):       # regular season only
        DIAG["not_regular"] += 1
        return None
    side = {}
    for c in comp.get("competitors", []):
        try:
            side[c["homeAway"]] = (c["team"]["abbreviation"], int(float(c["score"])))
        except Exception:
            return None
    if "home" not in side or "away" not in side:
        return None
    sp = None
    odds = comp.get("odds") or []
    if not odds:
        DIAG["no_scoreboard_odds"] += 1
        if want_odds:
            o = core_spread(ev)
            if o:
                DIAG["core_odds"] += 1
                odds = [o]
    for o in odds:
        try:
            s = float(o.get("spread"))                # home team's spread (negative = home favored)
        except (TypeError, ValueError):
            continue
        det = str(o.get("details") or "")
        fav = det.split(" ")[0] if det else None
        hf = (o.get("homeTeamOdds") or {}).get("favorite")
        if hf is True or fav == side["home"][0]:
            s = -abs(s)                               # home spread: negative when the home team is favoured
        elif hf is False or fav == side["away"][0]:
            s = abs(s)
        else:
            DIAG["sign_unknown"] = DIAG.get("sign_unknown", 0) + 1
            continue
        sp = s
        break
    if sp is None and want_odds:
        DIAG["no_odds"] += 1
    return {"ev": ev, "home": side["home"][0], "away": side["away"][0], "hs": side["home"][1], "as": side["away"][1], "spread": sp}


def card(rs, label):
    rs = [r for r in rs if r["res"] in ("W", "L", "P")]
    if not rs:
        return f"   {label}: n 0"
    u = [(DEC - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    n, h = len(u), len(u) // 2
    w, l, p = (sum(r["res"] == k for r in rs) for k in "WLP")
    roi = sum(u) / n
    random.seed(3)
    bs = sorted(sum(u[random.randrange(n)] for _ in range(n)) / n for _ in range(400))
    sd = (sum((b - sum(bs) / 400) ** 2 for b in bs) / 400) ** 0.5 or 1e-9
    pv = 0.5 * math.erfc((roi / sd) / math.sqrt(2))
    wk = max(1.0, (rs[-1]["d"] - rs[0]["d"]).days / 7)
    return (f"   {label}: n {n} | {w}-{l}-{p} | cover {100 * w / max(1, w + l):.1f}% | units {sum(u):+.2f} | ROI {100 * roi:+.1f}% "
            f"[95% {100 * bs[10]:+.1f}..{100 * bs[389]:+.1f}] p {pv:.2g} | halves {100 * sum(u[:h]) / max(1, h):+.1f}%/"
            f"{100 * sum(u[h:]) / max(1, n - h):+.1f}% | {n / wk:.1f}/wk")


def main():
    out = {}
    for per, (d0, d1) in WINDOWS.items():
        last = {}            # team -> (date, venue tz)
        rows, days, miss = [], 0, 0
        d = d0
        while d <= d1:
            evs = board(d)
            days += 1
            if evs is None:
                miss += 1
            games = [g for g in (parse(e) for e in evs or []) if g]
            for g in games:
                hl, al = last.get(g["home"]), last.get(g["away"])
                if hl is not None and (d - hl[0]).days == 1 and (al is None or (d - al[0]).days >= 2) and g["spread"] is None:
                    g2 = parse(g["ev"], want_odds=True)
                    if g2:
                        g["spread"] = g2["spread"]
            for g in games:
                h, a = g["home"], g["away"]
                hl, al = last.get(h), last.get(a)
                b2b_home = hl is not None and (d - hl[0]).days == 1
                vis_rested = al is None or (d - al[0]).days >= 2
                if b2b_home and vis_rested and g["spread"] is not None:
                    margin = (g["as"] - g["hs"]) - g["spread"]        # visitor covers if away margin beats the home line
                    res = "W" if margin > 0 else ("L" if margin < 0 else "P")
                    east = hl[1] is not None and TZ.get(h) is not None and TZ[h] > hl[1]
                    rows.append({"d": d, "res": res, "east": east, "spread": g["spread"]})
            for g in games:
                last[g["home"]] = (d, TZ.get(g["home"]))
                last[g["away"]] = (d, TZ.get(g["home"]))
            d += timedelta(days=1)
        out[per] = rows
        print(f"{per}: {days} days ({miss} unreadable), spots {len(rows)}, reader counts {DIAG}")
    print("\n#8 NBA FATIGUE: home on 2nd night of back-to-back vs rested visitor -> VISITOR ATS at -110 (ESPN line)")
    print("Holm bar 0.025 (k=2: all spots, travelled-east sub-cell). DISCOVERY = 2025-26, VALIDATION = 2026-27 to date.")
    for lab, f in (("ALL SPOTS", lambda r: True), ("HOME TRAVELLED EAST", lambda r: r["east"])):
        print(f" {lab}")
        for per in ("DISC", "VAL"):
            print(card([r for r in out[per] if f(r)], per))


if __name__ == "__main__":
    main()
