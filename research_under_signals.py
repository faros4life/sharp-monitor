#!/usr/bin/env python3
"""CBB UNDERS WITH A SIGNAL (Dec 14, 2026; Peter: "look at it with signal or edge"). NCAAB 2024-25 R2 history.
Pre-registered family (fixed before reading results), all bet the UNDER at Hard Rock's main total & price, one per game,
graded on finals (1 unit), econ CLV vs Pinnacle's last pre-game no-vig at the same number:
  S1 drop-from-open : Pinnacle's total is >= X below its first stored value of the day, at 120 min before tip (X=1.5,2.5,3.5)
  S2 HR-high        : at 120 min, Hard Rock's total is >= Y points ABOVE Pinnacle's (Y=1.0,1.5,2.0)
  S3 both           : S1 (X>=2.5) and S2 (Y>=1.0)
  S4 late-drop      : Pinnacle total falls >= 1.5 in the final 120->30 min window; bet at 30 min
The 2025-26 season stays LOCKED (one look only for the best cell). Counts and units only."""
import gzip, json, math, os, statistics as st
from datetime import timedelta
import research_hr1hist as H


def main():
    import boto3, finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    b = os.environ["R2_BUCKET"]
    ev, day = {}, H.FROM
    while day <= H.TO:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=b, Key=f"research/oddsapi/v1/basketball_ncaab/{os.environ.get('STORE_MK', 'totals+spreads')}/g10/{day.isoformat()}.json.gz")["Body"].read()).decode())
            for s in d.get("snaps") or []:
                t = H.T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    cells = {}
    for eid, x in ev.items():
        start = H.T(x["st"])
        sn = sorted((t, e) for t, e in x["s"].items() if t < start)
        pins = [(t, H.tot(e, "pinnacle")) for t, e in sn if H.tot(e, "pinnacle")]
        if len(pins) < 2:
            continue
        open_pin = pins[0][1][0]
        close = pins[-1][1]
        at = lambda m: next(((t, e) for t, e in reversed(sn) if start - t >= timedelta(minutes=m)), None)
        s120, s30 = at(120), at(30)
        def place(snap):
            if not snap:
                return None
            h, p = H.tot(snap[1], "hardrockbet"), H.tot(snap[1], "pinnacle")
            return (h, p) if h and p else None
        def bet(name, snap):
            hp = place(snap)
            if not hp:
                return
            (hpt, _, hud), _p = hp
            key = (name, hpt)
            cp = None
            if close[0] == hpt:
                o, u = 1 / close[1], 1 / close[2]
                cp = u / (o + u)
            cells.setdefault(name, []).append({"t": snap[0], "eid": eid, "pt": hpt, "dec": hud, "close_p": cp,
                                               "game": f"{x['a']} vs {x['h']}", "st": x["st"]})
        p120 = place(s120)
        if p120:
            (hpt, _, _), (ppt, _, _) = p120
            drop = open_pin - ppt
            gap = hpt - ppt
            for X in (1.5, 2.5, 3.5):
                if drop >= X:
                    bet(f"S1 drop-from-open >= {X}", s120)
            for Y in (1.0, 1.5, 2.0):
                if gap >= Y:
                    bet(f"S2 HR-high >= {Y}", s120)
            if drop >= 2.5 and gap >= 1.0:
                bet("S3 drop>=2.5 and HR-high>=1", s120)
            p30 = place(s30)
            if p30 and ppt - p30[1][0] >= 1.5:
                bet("S4 late drop >= 1.5 (120->30m)", s30)
    print("CBB UNDERS WITH A SIGNAL | NCAAB 2024-11-15..2025-04-07 | under at Hard Rock | 2025-26 LOCKED")
    for name in sorted(cells):
        rs = cells[name]
        for q in rs:
            q["res"] = finals.result({"league": "NCAAB", "game": q["game"], "start": q["st"], "type": "totals", "side": "Under", "line": q["pt"]})
        rs = sorted([q for q in rs if q["res"] in ("W", "L", "P")], key=lambda q: q["t"])
        if not rs:
            print(f"  {name}: n 0"); continue
        u = [(q["dec"] - 1) if q["res"] == "W" else (-1.0 if q["res"] == "L" else 0.0) for q in rs]
        n, w, l = len(rs), sum(q["res"] == "W" for q in rs), sum(q["res"] == "L" for q in rs)
        roi, se, h = sum(u) / n, st.pstdev(u) / math.sqrt(n), n // 2
        clv = [q["dec"] * q["close_p"] - 1 for q in rs if q["close_p"]]
        wk = max(1.0, ((rs[-1]["t"] - rs[0]["t"]).days + 1) / 7)
        print(f"  {name:32s}: n {n} {w}-{l} win {100 * w / max(1, w + l):.1f}% ROI {100 * roi:+.1f}% [95% {100 * (roi - 1.96 * se):+.1f}.."
              f"{100 * (roi + 1.96 * se):+.1f}] halves {100 * sum(u[:h]) / max(1, h):+.1f}%/{100 * sum(u[h:]) / max(1, n - h):+.1f}% | "
              f"econ CLV {100 * st.mean(clv) if clv else float('nan'):+.2f}% ({len(clv)}/{n}) | {n / wk:.1f}/wk")
    print(f"  {len(cells)} cells -> Bonferroni bar p < {0.05 / max(1, len(cells)):.4f}")


if __name__ == "__main__":
    main()
