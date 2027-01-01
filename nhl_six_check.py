#!/usr/bin/env python3
"""Dec 31 (Peter: "Ok fix it"): past MISPRICE hockey totals on 6 - the alert's estimated fair against Pinnacle's own price on 6 at
the alert (historical alternate lines, ~20 credits a game). Read-only: prints rows, writes nothing, changes no alert."""
import json
import sys
from datetime import timedelta

import exec_evidence as ee
import last50_report as L
import toa

S = "icehockey_nhl"


def novig(mk, side, pt):
    o = {x["name"]: x["price"] for x in mk if x.get("point") == pt}
    return (1 / o[side]) / sum(1 / v for v in o.values()) if len(o) == 2 else None


def main():
    rows = [a for a in L.sharp_alerts() if a.get("sport") == "NHL" and a.get("kind") == "tot" and ee.is_misprice(a) and a.get("point") == 6]
    for a in sorted(rows, key=lambda a: a["alert_utc"]):
        try:
            t = ee.ts(a["alert_utc"]) + timedelta(minutes=float(sys.argv[1]) if len(sys.argv) > 1 else 0)
            evs = toa._get(f"/historical/sports/{S}/events", {"date": toa._iso(t)})["data"]
            e = next(x for x in evs if f"{x['away_team']} @ {x['home_team']}" == a["game"] and abs((ee.ts(x["commence_time"]) - ee.ts(a["start_utc"])).total_seconds()) < 7200)
            d = toa._get(f"/historical/sports/{S}/events/{e['id']}/odds", {"date": toa._iso(t), "bookmakers": "pinnacle", "markets": "totals,alternate_totals", "oddsFormat": "decimal"})
            M = {m["key"]: m["outcomes"] for b in d["data"]["bookmakers"] for m in b["markets"]}
            side, net = a["bet"].split()[0], ee._dec(a["price_after_fee"])
            main_pt = M["totals"][0]["point"]
            mk = M["totals"] + [x for x in M.get("alternate_totals", []) if x["point"] != main_pt]
            f = {p: novig(mk, side, p) for p in (5.5, 6, 6.5)}
            print("ROW", json.dumps({"t": a["alert_utc"], "g": a["game"], "side": side, "main": main_pt, "said": a["edge_pct"], "said_fair": round((1 + a["edge_pct"] / 100) / net, 4),
                                     "fair": {str(k): v and round(v, 4) for k, v in f.items()}, "real": f[6] and round(100 * (f[6] * net - 1), 1), "r": a.get("result"), "net": a["price_after_fee"], "snap": d.get("timestamp")}))
        except Exception as x:
            print("ROW", json.dumps({"t": a["alert_utc"], "g": a["game"], "err": type(x).__name__}))
    print("ROW credits", toa.METER["credits"])


if __name__ == "__main__":
    main()
