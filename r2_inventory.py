#!/usr/bin/env python3
"""List research/oddsapi/v1/<sport>/<markets>/<grid> stores in R2: file count and first/last day. Counts only."""
import os
from collections import defaultdict
import boto3
cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
bk = os.environ["R2_BUCKET"]
agg = defaultdict(list)
tok = None
while True:
    kw = {"Bucket": bk, "Prefix": "research/oddsapi/v1/"}
    if tok:
        kw["ContinuationToken"] = tok
    r = cl.list_objects_v2(**kw)
    for o in r.get("Contents", []):
        p = o["Key"].split("/")
        if len(p) >= 6 and p[4] != "alts":
            agg["/".join(p[3:-1])].append(p[-1][:10])
    if not r.get("IsTruncated"):
        break
    tok = r["NextContinuationToken"]
for k in sorted(agg):
    d = sorted(agg[k])
    print(f"{k}: {len(d)} files {d[0]} .. {d[-1]}")
