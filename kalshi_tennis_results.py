#!/usr/bin/env python3
"""Dec 15 research: tennis match winners from Kalshi's own settled match markets (ESPN's tennis feed proved unreliable:
both players flagged as losers, set scores missing). Public market data, no key, no orders.
Saves research/kalshi/tennis_results/<from>_<to>.json in R2: one row per settled player market
{series, event, player (yes_sub_title), title, result yes/no, close}. Counts only in the log."""
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

B = "https://api.elections.kalshi.com/trade-api/v2"


def get(path, **q):
    for i in range(4):
        try:
            u = f"{B}{path}?{urllib.parse.urlencode({k: v for k, v in q.items() if v is not None})}"
            return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research"}), timeout=30).read())
        except Exception as e:
            time.sleep(2 + 3 * i)
            err = e
    raise err


def ts(d):
    return int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp())


def main():
    f, t = os.environ["KT_FROM"], os.environ["KT_TO"]
    ser = get("/series", category="Sports").get("series") or []
    ten = [s for s in ser if s.get("ticker") in ("KXATPMATCH", "KXWTAMATCH")]   # singles match-winner series only
    print("match series found:", [s["ticker"] for s in ten])
    for path in ("/markets", "/historical/markets"):   # Kalshi moves old settled markets to /historical (probe both)
        for st in ("settled", None):
            try:
                d = get(path, series_ticker="KXATPMATCH", status=st, limit=3)
                ms = d.get("markets") or []
                print(f"probe {path} status={st}: {len(ms)}", [(m.get("ticker"), m.get("close_time"), m.get("result")) for m in ms])
            except Exception as e:
                print(f"probe {path} status={st}: ERROR {str(e)[:80]}")
    rows = []
    PATH = os.environ.get("KT_PATH", "/historical/markets")
    for s in ten:
        cur, n = None, 0
        while True:
            try:
                d = get(PATH, series_ticker=s["ticker"], min_close_ts=ts(f), max_close_ts=ts(t) + 3 * 86400,
                        limit=1000, cursor=cur)
            except Exception as e:
                print(f"  {s['ticker']} {PATH}: ERROR {str(e)[:100]}")
                break
            for m in d.get("markets") or []:
                if m.get("result") not in ("yes", "no"):
                    continue
                rows.append({"series": s["ticker"], "event": m.get("event_ticker"), "player": m.get("yes_sub_title"),
                             "title": m.get("title"), "result": m.get("result"), "close": m.get("close_time")})
                n += 1
            cur = d.get("cursor")
            if not cur or not d.get("markets"):
                break
        print(f"  {s['ticker']} via {PATH}: {n} settled markets")
    print("total", len(rows), "sample", rows[:3])
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    cl.put_object(Bucket=os.environ["R2_BUCKET"], Key=f"research/kalshi/tennis_results/{f}_{t}.json", Body=json.dumps(rows).encode())
    print("saved")


if __name__ == "__main__":
    main()
