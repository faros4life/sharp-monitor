#!/usr/bin/env python3
"""TWIN registration Dec 20, Stage 0 (no outcomes read): does the data for diagnostics 4-5 and H2 exist?
R2 NFL odds stores, Kalshi NFL executed-trade season files, Novig public daily trade files (earliest day). Counts only."""
import os, urllib.request
from collections import defaultdict
import boto3
cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
bk = os.environ["R2_BUCKET"]
def ls(prefix):
    out, tok = [], None
    while True:
        kw = {"Bucket": bk, "Prefix": prefix}
        if tok: kw["ContinuationToken"] = tok
        r = cl.list_objects_v2(**kw)
        out += [o["Key"] for o in r.get("Contents", [])]
        if not r.get("IsTruncated"): return out
        tok = r["NextContinuationToken"]
agg = defaultdict(list)
for k in ls("research/oddsapi/v1/americanfootball_nfl/"):
    p = k.split("/")
    if len(p) >= 6 and p[4] != "alts": agg["/".join(p[4:-1])].append(p[-1][:10])
for k in sorted(agg):
    d = sorted(agg[k]); print(f"R2 NFL odds {k}: {len(d)} days {d[0]} .. {d[-1]}")
s10 = sorted(ls("research/oddsapi/snap10/americanfootball_nfl/"))
print("R2 NFL snap10:", len(s10), "snapshots", (s10[0].split('/')[-1][:13] + " .. " + s10[-1].split('/')[-1][:13]) if s10 else "")
ks = [k for k in ls("research/kalshi_season/") if "NFL" in k.upper()]
for k in ks: print("Kalshi season file:", k.split("/")[-1])
for day in ("2025-09-07", "2025-10-05", "2025-11-02", "2025-12-07", "2026-01-04", "2026-02-08", "2026-09-13", "2026-10-25", "2026-12-14"):
    res = []
    for f in ("trades.csv", "markets.csv"):
        try:
            r = urllib.request.urlopen(urllib.request.Request(f"https://data.novig.com/reporting/trade-data/{day}/{f}", method="HEAD"), timeout=30)
            res.append(f"{f} {r.status} {r.headers.get('Content-Length')}B")
        except Exception as e:
            res.append(f"{f} {getattr(e, 'code', type(e).__name__)}")
    print("Novig", day, "|", " | ".join(res))
