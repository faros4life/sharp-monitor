#!/usr/bin/env python3
"""Money research (registration research/REGISTRATION_2026-12-15_money_research.md), STAGE 0/1 collector.
Kalshi EXECUTED trades for every game market of a series in a window, aggregated to 15-minute taker-dollar buckets per
side. Public data, no key, no orders. Saved to R2 research/kalshi_season/<series>_<from>_<to>.jsonl.gz; a .partial copy
is saved every 15 minutes (Peter: "save data every 15 min") and the run resumes from it. Counts and bytes only in the log.
Per market line: {t: ticker, ev: event suffix, s: series, lg, kind, label, strike, start, close, result, vol,
                  b: [[bucket_epoch, yes_taker_$, no_taker_$, last_yes_price_0_1, trades], ...]}
Spread/total events: only the 3 highest-volume strikes (the main line lives there). ML: every market."""
import gzip
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

B = "https://api.elections.kalshi.com/trade-api/v2"
SLEEP = float(os.environ.get("KS_SLEEP", "0.07"))
TOP_STRIKES = 3
BUCKET = 900
SAVE_EVERY = 900
BUDGET_S = float(os.environ.get("KS_BUDGET_S", str(5.4 * 3600)))


def get(path, **q):
    q = {k: v for k, v in q.items() if v is not None}
    u = f"{B}{path}?{urllib.parse.urlencode(q)}"
    for i in range(6):
        try:
            r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research/1.0"}), timeout=30)
            time.sleep(SLEEP)
            return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 * (i + 1) if e.code == 429 else 1 + i)
        except Exception:
            time.sleep(1 + i)
    FAILS[0] += 1   # Dec 16: a read that failed after every retry - callers must not read it as "no data"
    _TL.n = getattr(_TL, "n", 0) + 1   # per thread, so a parallel caller can attribute its own failures
    return None


FAILS = [0]
_TL = __import__("threading").local()


def iso(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def paged(path, key, **q):
    cur = None
    while True:
        d = get(path, cursor=cur, **q) or {}
        for x in d.get(key) or []:
            yield x
        cur = d.get("cursor")
        if not cur or not d.get(key):
            return


def kind_of(series):
    for k in ("SSPREAD", "GAME", "SPREAD", "TOTAL", "MATCH"):
        if series.endswith(k):
            return {"GAME": "moneyline", "MATCH": "moneyline", "SPREAD": "spread", "SSPREAD": "set_spread", "TOTAL": "total"}[k]
    return "other"


def suffix(ev):
    return ev.split("-", 1)[1] if ev and "-" in ev else ev


def markets(series, f, t):
    lo, hi = iso(f + "T00:00:00Z"), iso(t + "T23:59:59Z") + 3 * 86400
    seen = {}
    for path in ("/historical/markets", "/markets"):
        for m in paged(path, "markets", series_ticker=series, limit=1000):
            c = iso(m.get("close_time") or m.get("expiration_time"))
            if c and lo <= c <= hi and m.get("ticker") not in seen:
                seen[m["ticker"]] = m
    ms = list(seen.values())
    if kind_of(series) in ("spread", "total", "set_spread"):
        by = {}
        for m in ms:
            by.setdefault(m.get("event_ticker"), []).append(m)
        ms = [m for v in by.values() for m in sorted(v, key=lambda m: -float(m.get("volume") or m.get("volume_fp") or 0))[:TOP_STRIKES]]
    return ms


def trades(tk):
    out = []
    for path in ("/markets/trades", "/historical/trades"):
        for x in paged(path, "trades", ticker=tk, limit=1000):
            out.append(x)
        if out:
            return out
    return out


def px(x, side):
    for k in (f"{side}_price_dollars", f"{side}_price"):
        v = x.get(k)
        if v is not None:
            v = float(v)
            return v / 100 if v > 1 else v
    return None


def agg(tr):
    b = {}
    for x in tr:
        ts = iso(x.get("created_time"))
        n = float(x.get("count_fp") or x.get("count") or 0)
        side = x.get("taker_side")
        if ts is None or not n or side not in ("yes", "no"):
            continue
        k = int(ts // BUCKET * BUCKET)
        r = b.setdefault(k, [k, 0.0, 0.0, None, 0, 0])
        p = px(x, side)
        if p is None:
            continue
        r[1 if side == "yes" else 2] += n * p
        r[4] += 1
        if ts >= r[5]:
            r[5], r[3] = ts, px(x, "yes")
    return [[k, round(v[1], 2), round(v[2], 2), v[3], v[4]] for k, v in sorted(b.items())]


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bk = os.environ["R2_BUCKET"]
    f, t, lg = os.environ["KS_FROM"], os.environ["KS_TO"], os.environ.get("KS_LEAGUE", "")
    t0, last = time.time(), time.time()
    for series in [s for s in os.environ["KS_SERIES"].split(",") if s]:
        key = f"research/kalshi_season/{series}_{f}_{t}.jsonl.gz"
        try:
            cl.head_object(Bucket=bk, Key=key)
            print(f"{series}: already stored - reused")
            continue
        except Exception:
            pass
        rows, done = [], set()
        try:
            raw = gzip.decompress(cl.get_object(Bucket=bk, Key=key + ".partial")["Body"].read()).decode().splitlines()
            rows = [json.loads(l) for l in raw if l]
            done = {r["t"] for r in rows}
            print(f"{series}: resuming from partial ({len(rows)} markets)")
        except Exception:
            pass
        ms = markets(series, f, t)
        print(f"{series}: {len(ms)} markets in window")
        def save(k):
            buf = io.BytesIO()
            with gzip.GzipFile(fileobj=buf, mode="wb") as g:
                for r in rows:
                    g.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
            cl.put_object(Bucket=bk, Key=k, Body=buf.getvalue())
        cut = False
        for m in ms:
            if m["ticker"] in done:
                continue
            if time.time() - t0 > BUDGET_S:
                cut = True
                break
            tr = trades(m["ticker"])
            rows.append({"t": m["ticker"], "ev": suffix(m.get("event_ticker")), "s": series, "lg": lg, "kind": kind_of(series),
                         "title": m.get("title"), "label": m.get("yes_sub_title"), "strike": m.get("floor_strike"),
                         "start": m.get("occurrence_datetime") or m.get("expected_expiration_time"),
                         "close": m.get("close_time"), "result": m.get("result"),
                         "vol": m.get("volume_fp") or m.get("volume"), "b": agg(tr)})
            if time.time() - last > SAVE_EVERY:
                save(key + ".partial")
                last = time.time()
        if cut:
            save(key + ".partial")
            print(f"{series}: time budget hit, partial saved ({len(rows)} of {len(ms)}) - re-run resumes")
            return
        save(key)
        try:
            cl.delete_object(Bucket=bk, Key=key + ".partial")
        except Exception:
            pass
        nt = sum(sum(x[4] for x in r["b"]) for r in rows)
        print(f"{series}: stored {len(rows)} markets, {nt} trades, {sum(1 for r in rows if r['b'])} with trades")


if __name__ == "__main__":
    main()
