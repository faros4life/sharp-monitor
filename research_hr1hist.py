#!/usr/bin/env python3
"""HR1 HISTORY REPLAY - NCAAB 2024-25 (Dec 14, 2026; Peter: "cbb should be priority", "do cbb now").
APPROXIMATION of HR1's live FLAG rule (agree_rules.hr1 + hr1_flag + sharp_monitor's totals trigger), on The Odds API
10-minute history (R2 store, Nov 15 2024 - Apr 7 2025). Zero credits.

  trigger   Pinnacle's main NCAAB total moves DOWN >= 1.5 points from its first stored value that day (the monitor's
            "base") and the best retail UNDER is at a HIGHER number than Pinnacle's new total (the old number)
  HR1       the best retail offer (highest number, then best price) is Hard Rock; Hard Rock's under priced -110..-101;
            >= 180 min before tip; total not in 145-155; unders only; first trigger per game
  grade     ESPN finals at Hard Rock's number and price, 1 unit risked; econ CLV vs Pinnacle's last pre-game no-vig at
            Hard Rock's number when Pinnacle closed on that same number (else unknown)
NOT replicated (history lacks it): the Top-25 tag by date (run on ALL games, and on the subset where neither team is in
the final 2025 AP Top 25 below as a rough proxy), the monitor's exact base/poll timing and its confirm-book check.
Counts and units only.
"""
import gzip
import json
import math
import os
import statistics as st
from datetime import date, datetime, timedelta

FROM, TO = (date.fromisoformat(os.environ["BC_FROM"]) if os.environ.get("BC_FROM_ON") else date(2024, 11, 15)), (date.fromisoformat(os.environ["BC_TO"]) if os.environ.get("BC_FROM_ON") else date(2025, 4, 7))   # Dec 15: locked-season window via env
RETAIL = ("hardrockbet", "novig", "prophetx", "kalshi", "polymarket_us")
AP25 = ["Auburn", "Duke", "Houston", "Florida", "Alabama", "Tennessee", "Michigan State", "Texas Tech", "St. John's",
        "Iowa State", "Wisconsin", "Clemson", "Kentucky", "Texas A&M", "Purdue", "Arizona", "Maryland", "Missouri",
        "Louisville", "Saint Mary's", "Michigan", "Memphis", "BYU", "Marquette", "Oregon", "Gonzaga", "Kansas",
        "Mississippi State", "Ole Miss", "Illinois", "UCLA", "Creighton", "Connecticut", "UConn", "Baylor", "Oklahoma",
        "Arkansas", "Cincinnati", "Pittsburgh", "Utah State", "Drake", "Vanderbilt", "Georgia", "West Virginia"]


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def tot(e, book):
    m = ((e.get("b") or {}).get(book) or {}).get("totals")
    if not m:
        return None
    d = {x[0]: (float(x[1]), float(x[2])) for x in m.get("o") or [] if x[1] is not None and x[2]}
    if "Over" not in d or "Under" not in d or d["Over"][0] != d["Under"][0]:
        return None
    return d["Over"][0], d["Over"][1], d["Under"][1]


def am(dec):
    return (dec - 1) * 100 if dec >= 2 else -100 / (dec - 1)


def top25(name):
    n = str(name).lower()
    return any(n.startswith(t.lower() + " ") or n == t.lower() for t in AP25)


def main():
    import boto3
    import finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    ev = {}
    day = FROM
    while day <= TO:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=f"research/oddsapi/v1/basketball_ncaab/{os.environ.get('STORE_MK', 'totals+spreads')}/g10/{day.isoformat()}.json.gz")["Body"].read()).decode())
            for s in d.get("snaps") or []:
                t = T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})
                    x["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    rows = []
    for eid, x in ev.items():
        start = T(x["st"])
        snaps = sorted((t, e) for t, e in x["s"].items() if t < start)
        base = None
        pin_close = next((tot(e, "pinnacle") for _, e in reversed(snaps) if tot(e, "pinnacle")), None)
        for t, e in snaps:
            p = tot(e, "pinnacle")
            if not p:
                continue
            if base is None:
                base = p[0]
                continue
            new = p[0]
            if base - new < 1.5:
                continue
            offers = [(tot(e, b), b) for b in RETAIL if tot(e, b)]
            offers = [(q[0], q[2], b) for q, b in offers]          # (number, under decimal, book)
            offers = [o for o in offers if o[1] and o[1] > 1.01]   # Dec 15: drop junk quotes (decimal 1.0 crashed the 2025-26 run)
            if not offers:
                continue
            pt, dec, bk = max(offers, key=lambda o: (o[0], o[1]))
            if not pt > new:
                continue
            lead = (start - t).total_seconds() / 60
            a = am(dec)
            ok = bk == "hardrockbet" and -110 <= a <= -101 and lead >= 180 and not (145 <= pt <= 155)
            cp = None
            if pin_close and pin_close[0] == pt:
                o, u = 1 / pin_close[1], 1 / pin_close[2]
                cp = u / (o + u)
            res = finals.result({"league": "NCAAB", "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "totals",
                                 "side": "Under", "line": pt})
            rows.append({"t": t, "eid": eid, "pt": pt, "dec": dec, "book": bk, "lead": lead, "hr1": ok, "res": res,
                         "close_p": cp, "t25": top25(x["h"]) or top25(x["a"]), "drop": base - new})
            break        # first trigger per game (unders)
    graded = [r for r in rows if r["res"] in ("W", "L", "P")]

    def S(rs):
        if not rs:
            return "n 0"
        rs = sorted(rs, key=lambda r: r["t"])
        u = [(r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
        n, w = len(rs), sum(r["res"] == "W" for r in rs)
        l = sum(r["res"] == "L" for r in rs)
        roi = sum(u) / n
        se = st.pstdev(u) / math.sqrt(n) if n > 1 else float("nan")
        h = n // 2
        clv = [r["dec"] * r["close_p"] - 1 for r in rs if r["close_p"]]
        wk = max(1.0, ((rs[-1]["t"] - rs[0]["t"]).days + 1) / 7)
        return (f"n {n} {w}-{l} win {100 * w / max(1, w + l):.1f}% units {sum(u):+.2f} ROI {100 * roi:+.1f}% "
                f"[95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves {100 * sum(u[:h]) / max(1, h):+.1f}%/"
                f"{100 * sum(u[h:]) / max(1, n - h):+.1f}% | econ CLV {100 * st.mean(clv) if clv else float('nan'):+.2f}% ({len(clv)}/{n}) | {n / wk:.1f}/wk")
    print(f"HR1 HISTORY REPLAY (APPROXIMATION) | NCAAB {FROM}..{TO} | 10-min Odds API history | unders")
    print(f"  games {len(ev)}, Pinnacle-drop triggers {len(rows)}, graded {len(graded)}")
    print(f"  HR1 rule, ALL games            : {S([r for r in graded if r['hr1']])}")
    print(f"  HR1 rule, non-Top-25 proxy     : {S([r for r in graded if r['hr1'] and not r['t25']])}")
    print(f"  every trigger (any book/price) : {S(graded)}")
    print(f"  Hard Rock best, any price/lead : {S([r for r in graded if r['book'] == 'hardrockbet'])}")
    for lo, hi in ((1.5, 2.5), (2.5, 4.0), (4.0, 99)):
        print(f"  HR1, Pinnacle drop {lo}-{hi} pts : {S([r for r in graded if r['hr1'] and lo <= r['drop'] < hi])}")
    print(f"  HR1, Pinnacle drop >= 2.5 pts (LIVE RULE) : {S([r for r in graded if r['hr1'] and r['drop'] >= 2.48])}")
    # Dec 15 (Peter: "we are fluid. Pro style system"): WALK-FORWARD band choice, fixed before this run.
    # Each week, bet only the HR1 drop bands whose TRAILING record (strictly earlier weeks) is ROI > 0 on >= 20 plays.
    # Two pre-named lookbacks: last 6 weeks, and season to date. Bands: 1.5-2.5, 2.5-4, 4+. Week 1-2 bet nothing.
    from datetime import timedelta as _td
    BANDS = ((1.5, 2.5), (2.5, 4.0), (4.0, 99))
    hr = sorted([r for r in graded if r["hr1"]], key=lambda r: r["t"])
    def U(r):
        return (r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0)
    def wk(r):
        return (r["t"].date() - _td(days=r["t"].weekday())).isoformat()
    weeks = sorted({wk(r) for r in hr})
    for name, look in (("last 6 weeks", 6), ("season to date", 999)):
        picked, log = [], []
        for i, w in enumerate(weeks):
            # Dec 16: only bets KNOWN before this week began (known_time.py: start + measured max NCAAB lag + 1h)
            _w0 = datetime.fromisoformat(w + "T00:00:00+00:00")
            prior = [r for r in hr if wk(r) in weeks[max(0, i - look):i]
                     and __import__("known_time").known_at(None, r["t"] + _td(minutes=r["lead"]), "NCAAB") <= _w0]
            on = []
            for lo, hi in BANDS:
                b = [U(r) for r in prior if lo <= r["drop"] < hi]
                if len(b) >= 20 and sum(b) > 0:
                    on.append((lo, hi))
            now = [r for r in hr if wk(r) == w and any(lo <= r["drop"] < hi for lo, hi in on)]
            picked += now
            log.append(f"{w}:{'+'.join(f'{lo:g}' for lo, _ in on) or '-'}({len(now)})")
        print(f"  WALK-FORWARD HR1 bands, lookback {name:14s}: {S(picked)}")
        print(f"     weekly bands chosen: {' '.join(log)}")


if __name__ == "__main__":
    main()
