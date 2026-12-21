#!/usr/bin/env python3
"""H2 (REGISTRATION_2026-12-20_twin.md) stage 0: data shapes only. R2 Kalshi season files; one Novig day's trade and
market files (header + row counts + market-type counts). No outcomes read. Counts and column names only."""
import collections, csv, io, os, urllib.request
import boto3
cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
bk = os.environ["R2_BUCKET"]
r = cl.list_objects_v2(Bucket=bk, Prefix="research/kalshi_season/")
for o in r.get("Contents", []):
    print("R2", o["Key"].split("/")[-1], o["Size"])
for day in ("2026-09-14", "2026-11-02"):
    for f in ("markets.csv", "trades.csv"):
        try:
            raw = urllib.request.urlopen(f"https://data.novig.com/reporting/trade-data/{day}/{f}", timeout=120).read().decode()
        except Exception as e:
            print("Novig", day, f, "FAILED", type(e).__name__); continue
        rows = list(csv.DictReader(io.StringIO(raw)))
        print("Novig", day, f, len(rows), "rows; columns:", list(rows[0].keys()) if rows else [])
        if f == "markets.csv" and rows:
            for k in rows[0]:
                vals = collections.Counter(r[k] for r in rows)
                if len(vals) < 40:
                    print("   ", k, dict(vals.most_common(12)))
            nfl = [r for r in rows if "NFL" in " ".join(r.values()).upper()]
            print("    NFL-looking rows", len(nfl), "sample:", {k: v for k, v in (nfl[0] if nfl else {}).items() if "id" not in k.lower()})
        if f == "trades.csv" and rows:
            print("    sample row (no ids):", {k: v for k, v in rows[0].items() if "id" not in k.lower()})
