#!/usr/bin/env python3
"""CBB UNDERS BASE RATE (Dec 14, 2026; Peter: "its unders in cbb that work i know"). Every NCAAB game 2024-25 (R2
history, Nov 15 2024 - Apr 7 2025): bet the UNDER at Hard Rock's main total at fixed times before tip, no signal.
Shows whether blanket CBB unders win, by total band and lead time. Graded on ESPN finals, 1 unit risked. Units only."""
import gzip, json, math, os, statistics as st
from datetime import date, datetime, timedelta
import research_hr1hist as H


def main():
    import boto3, finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    b = os.environ["R2_BUCKET"]
    ev, day = {}, H.FROM
    while day <= H.TO:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=b, Key=f"research/oddsapi/v1/basketball_ncaab/totals+spreads/g10/{day.isoformat()}.json.gz")["Body"].read()).decode())
            for s in d.get("snaps") or []:
                t = H.T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    rows = {k: [] for k in ("open", "120m", "30m")}
    for eid, x in ev.items():
        start = H.T(x["st"])
        snaps = sorted((t, e) for t, e in x["s"].items() if t < start and H.tot(e, "hardrockbet"))
        if not snaps:
            continue
        pick = {"open": snaps[0], "120m": next((s for s in reversed(snaps) if start - s[0] >= timedelta(minutes=120)), None),
                "30m": next((s for s in reversed(snaps) if start - s[0] >= timedelta(minutes=30)), None)}
        res_cache = {}
        for k, s in pick.items():
            if not s:
                continue
            pt, _, ud = H.tot(s[1], "hardrockbet")
            if pt not in res_cache:
                res_cache[pt] = finals.result({"league": "NCAAB", "game": f"{x['a']} vs {x['h']}", "start": x["st"],
                                               "type": "totals", "side": "Under", "line": pt})
            r = res_cache[pt]
            if r in ("W", "L", "P"):
                rows[k].append({"t": s[0], "pt": pt, "dec": ud, "res": r, "t25": H.top25(x["h"]) or H.top25(x["a"])})

    def S(rs):
        if not rs:
            return "n 0"
        rs = sorted(rs, key=lambda q: q["t"])
        u = [(q["dec"] - 1) if q["res"] == "W" else (-1.0 if q["res"] == "L" else 0.0) for q in rs]
        n, w, l = len(rs), sum(q["res"] == "W" for q in rs), sum(q["res"] == "L" for q in rs)
        roi, se, h = sum(u) / n, st.pstdev(u) / math.sqrt(n), n // 2
        return (f"n {n} {w}-{l} win {100 * w / max(1, w + l):.1f}% ROI {100 * roi:+.1f}% [95% {100 * (roi - 1.96 * se):+.1f}.."
                f"{100 * (roi + 1.96 * se):+.1f}] halves {100 * sum(u[:h]) / h:+.1f}%/{100 * sum(u[h:]) / (n - h):+.1f}%")
    print("CBB UNDERS, NO SIGNAL | every game 2024-25 | Hard Rock main total")
    for k in ("open", "120m", "30m"):
        print(f"  under at {k:5s}            : {S(rows[k])}")
    r = rows["120m"]
    print(f"  120m non-Top-25 proxy      : {S([q for q in r if not q['t25']])}")
    for lo, hi in ((0, 135), (135, 145), (145, 155), (155, 999)):
        print(f"  120m total {lo}-{hi}       : {S([q for q in r if lo <= q['pt'] < hi])}")
    mid = [q for q in r if q["t"].month in (11, 12)], [q for q in r if q["t"].month in (1, 2)], [q for q in r if q["t"].month in (3, 4)]
    print(f"  120m Nov-Dec / Jan-Feb / Mar-Apr: {S(mid[0])}  ||  {S(mid[1])}  ||  {S(mid[2])}")


if __name__ == "__main__":
    main()
