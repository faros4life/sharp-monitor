#!/usr/bin/env python3
"""ODDS API HISTORY STORE (Dec 14, 2026; Peter: "GO ... use the available credits efficiently, protect the 1M reserve and
live feed, and reuse all downloaded data"; "make sure you save data every 15 min").

Downloads The Odds API historical snapshots ONCE into Cloudflare R2 (private), for every research project to reuse:
    research/oddsapi/v1/<sport_key>/<markets>/<YYYY-MM-DD>.json.gz      one ET day, every snapshot on the grid
A day already in R2 is never downloaded again. Progress is flushed to R2 at least every 15 minutes (a .partial object),
and a run resumes from it, so a stopped run loses at most 15 minutes of calls.

Measured Dec 14 (research_coverage.py): snapshots every 5 minutes; cost 10 credits per market per snapshot for up to 10
bookmakers (one region). Spreads + totals; h2h only for tennis moneylines (Peter, Dec 15: "I don't mind moneylines especially dogs").

BUDGET GATE (fail closed): before every call, the account's remaining credits must stay above
    RESERVE (1,000,000)  +  LIVE_PER_DAY x days until the cycle resets
and the run stops at its own cap. Logs print counts only.

env: OH_SPORT (odds api key), OH_FROM / OH_TO (ET dates, inclusive), OH_GRID_MIN (default 5), OH_MARKETS
     (default "totals,spreads"), OH_START_ET / OH_END_ET (hours, default 9 / 24.5), OH_RUN_CAP (credits, default 150000),
     OH_RESET (cycle reset date, default 2026-12-26), OH_LIVE_PER_DAY (default 40000), OH_MAX_MIN (wall minutes, default 330)
"""
import gzip
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
API = "https://api.the-odds-api.com/v4"
BOOKS = "pinnacle,hardrockbet,novig,kalshi,prophetx,polymarket_us,circasports,fanduel,draftkings,betmgm"
RESERVE = 1_000_000
PREFIX = "research/oddsapi/v1"


def env(k, d):
    return (os.environ.get(k) or "").strip() or d


def r2():
    import boto3
    from botocore.config import Config
    c = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                     aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto",
                     config=Config(retries={"max_attempts": 5, "mode": "standard"}))
    return c, os.environ["R2_BUCKET"]


def r2_get(cl, bucket, key):
    try:
        o = cl.get_object(Bucket=bucket, Key=key)
        return json.loads(gzip.decompress(o["Body"].read()).decode())
    except Exception:
        return None


def r2_has(cl, bucket, key):
    try:
        cl.head_object(Bucket=bucket, Key=key)
        return True
    except Exception:
        return False


def r2_put(cl, bucket, key, obj):
    buf = gzip.compress(json.dumps(obj, separators=(",", ":")).encode())
    cl.put_object(Bucket=bucket, Key=key, Body=buf, ContentType="application/json", ContentEncoding="gzip")
    return len(buf)


def compact(data):
    """Keep only what research reads: per event, per bookmaker, per market: last_update + [name, point, price]."""
    out = []
    for e in data or []:
        bks = {}
        for b in e.get("bookmakers") or []:
            ms = {}
            for m in b.get("markets") or []:
                ms[m["key"]] = {"lu": m.get("last_update"),
                                "o": [[o.get("name"), o.get("point"), o.get("price")] for o in m.get("outcomes") or []]}
            if ms:
                bks[b["key"]] = ms
        out.append({"id": e.get("id"), "h": e.get("home_team"), "a": e.get("away_team"), "st": e.get("commence_time"),
                    "b": bks})
    return out


class Budget:
    def __init__(self):
        self.cap = int(env("OH_RUN_CAP", "150000"))
        self.spent = 0
        self.remaining = None
        reset = date.fromisoformat(env("OH_RESET", "2026-12-26"))
        days = max(0, (reset - datetime.now(ET).date()).days)
        self.floor = RESERVE + int(env("OH_LIVE_PER_DAY", "40000")) * days
        # Dec 15: parallel research jobs share one approved total - an absolute account floor caps them together
        self.floor = max(self.floor, int(env("OH_FLOOR_ABS", "0") or 0))

    def ok(self, next_cost):
        if self.spent + next_cost > self.cap:
            return False, f"run cap {self.cap} reached"
        if self.remaining is not None and self.remaining - next_cost < self.floor:
            return False, f"protected floor {self.floor} (1M reserve + live feed) reached"
        return True, ""


def fetch(sport, ts, markets, bud):
    q = urllib.parse.urlencode({"apiKey": os.environ["ODDS_API_KEY"], "date": ts, "bookmakers": BOOKS,
                                "markets": markets, "oddsFormat": "decimal"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(f"{API}/historical/sports/{sport}/odds?{q}", timeout=60) as r:
                c = int(float(r.headers.get("x-requests-last") or 0))
                rem = r.headers.get("x-requests-remaining")
                body = json.loads(r.read().decode())
            bud.spent += c
            if rem is not None:
                bud.remaining = int(float(rem))
            return body
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(5 * (attempt + 1))
                continue
            if e.code == 422:          # no data for that time (off-season / before coverage)
                return {"data": [], "timestamp": ts}
            raise
        except Exception:
            if attempt < 3:
                time.sleep(5 * (attempt + 1))
                continue
            raise


def grid(day, step_min, start_h, end_h):
    t = datetime(day.year, day.month, day.day, tzinfo=ET) + timedelta(hours=start_h)
    end = datetime(day.year, day.month, day.day, tzinfo=ET) + timedelta(hours=end_h)
    while t <= end:
        yield t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        t += timedelta(minutes=step_min)


def main():
    sport = env("OH_SPORT", "basketball_nba")
    markets = env("OH_MARKETS", "totals,spreads")
    step = int(env("OH_GRID_MIN", "5"))
    d0, d1 = date.fromisoformat(env("OH_FROM", "")), date.fromisoformat(env("OH_TO", ""))
    sh, eh = float(env("OH_START_ET", "9")), float(env("OH_END_ET", "24.5"))
    t_end = time.time() + 60 * int(env("OH_MAX_MIN", "330"))
    mk_tag = markets.replace(",", "+")
    cl, bucket = r2()
    bud = Budget()
    stats = {"days_done": 0, "days_skipped_existing": 0, "snapshots": 0, "empty_snapshots": 0, "bytes": 0}
    stop = ""
    day = d0
    while day <= d1 and not stop:
        dows = env("OH_DOW", "")
        if dows and str(day.weekday()) not in dows.split(","):     # e.g. NFL game days only
            day += timedelta(days=1)
            continue
        key = f"{PREFIX}/{sport}/{mk_tag}/g{step}/{day.isoformat()}.json.gz"
        if r2_has(cl, bucket, key):
            stats["days_skipped_existing"] += 1
            day += timedelta(days=1)
            continue
        part = r2_get(cl, bucket, key + ".partial") or {"sport": sport, "markets": markets, "day": day.isoformat(),
                                                         "grid_min": step, "books": BOOKS, "snaps": []}
        have = {s["req"] for s in part["snaps"]}
        last_flush = time.time()
        empty_run = 0
        for ts in grid(day, step, sh, eh):
            if ts in have:
                continue
            ok, why = bud.ok(10 * len(markets.split(",")))
            if not ok or time.time() > t_end:
                stop = why or "wall-time limit"
                break
            body = fetch(sport, ts, markets, bud)
            data = compact(body.get("data"))
            part["snaps"].append({"req": ts, "ts": body.get("timestamp"), "ev": data})
            stats["snapshots"] += 1
            if not data:
                stats["empty_snapshots"] += 1
                empty_run += 1
            else:
                empty_run = 0
            if time.time() - last_flush >= 900:      # Peter: save every 15 min
                stats["bytes"] = r2_put(cl, bucket, key + ".partial", part)
                last_flush = time.time()
        if stop:
            r2_put(cl, bucket, key + ".partial", part)
            break
        part["complete"] = True
        stats["bytes"] += r2_put(cl, bucket, key, part)
        try:
            cl.delete_object(Bucket=bucket, Key=key + ".partial")
        except Exception:
            pass
        stats["days_done"] += 1
        day += timedelta(days=1)
    print(f"{sport} {markets} {d0}..{d1} grid {step}m: {stats}; credits spent {bud.spent}; account remaining "
          f"{bud.remaining}; floor {bud.floor}; stop: {stop or 'finished'}")
    if stop and "floor" in stop:
        sys.exit(2)


if __name__ == "__main__":
    main()
