#!/usr/bin/env python3
"""ACCUMULATION capture probe - ONE-OFF, measurement only (Peter, Dec 11 11:55 AM: "Estimate daily and monthly storage
requirements before deployment"; "Investigate historical and prospective trade prints from Kalshi, Novig and ProphetX").

Changes nothing and stores nothing. It is NOT the collector and is not scheduled.
1. STORAGE - runs the liquidity monitor's own book readers once (kalshi_rows / novig_rows / px_rows, the same calls a
   live run makes), with the two network functions (get, px_call) wrapped so every raw response is copied into memory.
   It then measures, per exchange: calls, raw bytes, gzip bytes of the JSONL the collector would write (each line =
   exchange, url, capture time in UTC, raw response), price levels per side, and the CPU time the copy costs. The live
   monitor run is untouched; this probe makes one extra round of the same free read calls.
2. TRADE PRINTS - asks each exchange, read-only, whether executed trades are published:
   Kalshi  GET /markets/trades for one open market and one market settled about a week ago (how far back it goes).
   Novig   the catalog's own market fields (volume / open interest / last trade, if present) and a few candidate
           public trade paths - status codes and field NAMES only.
   ProphetX candidate trade / matched-bet paths - status codes and field NAMES only.
Counts, bytes and field names only in the log. No prices, sizes or dollar amounts are printed."""
import gzip
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import liquidity_monitor as lm

CAP = []          # (exchange, url, capture_utc, raw_obj)
CPU = {"tee": 0.0}
_get, _px = lm.get, lm.px_call


def _ex(url):
    return "kalshi" if "kalshi" in url else "novig" if "novig" in url else "prophetx" if "prophetx" in url else \
        "polymarket" if "polymarket" in url else "other"


def tee_get(url, params=None, tries=3):
    out = _get(url, params, tries)
    t = time.process_time()
    CAP.append((_ex(url), url + ("?" + urllib.parse.urlencode(params) if params else ""),
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), out))
    CPU["tee"] += time.process_time() - t
    return out


def tee_px(path, body=None):
    out = _px(path, body)
    t = time.process_time()
    if body is None or "login" not in path:      # never keep the login exchange
        CAP.append(("prophetx", lm.PX_BASE + path, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), out))
    CPU["tee"] += time.process_time() - t
    return out


def storage():
    lm.get, lm.px_call = tee_get, tee_px
    n = lm.now_utc()
    today = n.astimezone(lm.ET).date()
    days = {today, today + timedelta(days=1)}
    t0 = time.time()
    rows = {}
    for b, fn in (("kalshi", lambda: lm.kalshi_rows(days)), ("novig", lambda: lm.novig_rows(days, n)),
                  ("prophetx", lambda: lm.px_rows(days, n))):
        try:
            rows[b] = fn()
        except Exception as x:
            print(f"{b}: reader failed ({type(x).__name__}) - not measured")
    lm.get, lm.px_call = _get, _px
    wall = time.time() - t0
    t = time.process_time()
    by = defaultdict(lambda: {"calls": 0, "raw": 0, "gz": 0, "books": 0, "levels": []})
    for ex_, url, ts, obj in CAP:
        line = (json.dumps({"ex": ex_, "url": url, "cap_utc": ts, "raw": obj}, separators=(",", ":")) + "\n").encode()
        d = by[ex_]
        d["calls"] += 1
        d["raw"] += len(line)
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as g:
            g.write(line)
        if "/orderbook" in url or url.endswith("/book") or "/book?" in url:
            d["books"] += 1
            for side in _sides(ex_, obj):
                d["levels"].append(side)
    # whole-run gzip (what a run file would really be: one stream compresses far better than per line)
    allbuf = io.BytesIO()
    with gzip.GzipFile(fileobj=allbuf, mode="wb", compresslevel=6) as g:
        for ex_, url, ts, obj in CAP:
            g.write((json.dumps({"ex": ex_, "url": url, "cap_utc": ts, "raw": obj}, separators=(",", ":")) + "\n").encode())
    per_ex_gz = {}
    for ex_ in by:
        b2 = io.BytesIO()
        with gzip.GzipFile(fileobj=b2, mode="wb", compresslevel=6) as g:
            for e2, url, ts, obj in CAP:
                if e2 == ex_:
                    g.write((json.dumps({"ex": e2, "url": url, "cap_utc": ts, "raw": obj}, separators=(",", ":")) + "\n").encode())
        per_ex_gz[ex_] = len(b2.getvalue())
    enc_cpu = time.process_time() - t
    tot_raw = sum(d["raw"] for d in by.values())
    tot_gz = len(allbuf.getvalue())
    print("== STORAGE (one round of the monitor's own reads) ==")
    print(f"  readers took {wall:.0f}s wall; copying responses cost {CPU['tee'] * 1000:.0f} ms CPU; encoding + gzip "
          f"{enc_cpu * 1000:.0f} ms CPU")
    for ex_, d in sorted(by.items()):
        lv = d["levels"]
        print(f"  {ex_:9s} calls {d['calls']:4d}  order books {d['books']:4d}  raw {d['raw'] / 1e6:6.2f} MB  gzip "
              f"{per_ex_gz[ex_] / 1e6:5.2f} MB  | price levels per side: median {sorted(lv)[len(lv) // 2] if lv else 0}, "
              f"max {max(lv) if lv else 0}")
    print(f"  ALL       raw {tot_raw / 1e6:.2f} MB  gzip {tot_gz / 1e6:.2f} MB per run "
          f"(main-line rows read: { {b: len(r) for b, r in rows.items()} })")
    for label, runs in (("every 10 min (the monitor's own cadence, 144 runs/day)", 144),):
        day = tot_gz * runs
        print(f"  at {label}: {day / 1e6:.0f} MB/day, {day * 30.4 / 1e9:.2f} GB/month compressed "
              f"(raw {tot_raw * runs / 1e9:.2f} GB/day) - upper bound: today's card, both days of games read every run")
    return CAP


def _sides(ex_, obj):
    """Price levels per side, for the level-count statistic only."""
    out = []
    try:
        if ex_ == "kalshi":
            for c in (obj.get("orderbook_fp") or {}, obj.get("orderbook") or {}):
                for k in ("yes", "no", "yes_dollars", "no_dollars"):
                    if isinstance(c.get(k), list):
                        out.append(len(c[k]))
        elif ex_ == "novig":
            for k, v in (obj or {}).items():
                if isinstance(v, list):
                    out.append(len(v))
    except Exception:
        pass
    return out


def http(url, headers=None):
    req = urllib.request.Request(url, headers=dict({"User-Agent": "capture-probe/1.0", "Accept": "application/json"},
                                                    **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
            try:
                return r.status, json.loads(body.decode())
            except ValueError:
                return r.status, None
    except urllib.error.HTTPError as x:
        return x.code, None
    except Exception as x:
        return type(x).__name__, None


def keys_of(obj, depth=0):
    if isinstance(obj, dict):
        return sorted(obj.keys())[:25]
    if isinstance(obj, list) and obj:
        return ["[list]"] + keys_of(obj[0], depth + 1)
    return []


def trades(cap):
    print("\n== TRADE PRINTS (read-only probes; status codes and field names only) ==")
    # Kalshi: one open market from this round, one settled market from the alert history (about a week old)
    open_tk = next((u.split("/markets/")[1].split("/")[0] for e, u, _, o in cap if e == "kalshi" and "/orderbook" in u),
                   None)
    hist = json.load(open("liquidity/alerts.json"))["alerts"]
    wk = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    old_tk = next((a["ref"]["market_ticker"] for a in hist if a.get("book") == "kalshi" and isinstance(a.get("ref"), dict)
                   and a["ref"].get("market_ticker") and str(a.get("alerted_utc"))[:10] <= wk), None)
    for lab, tk in (("open market", open_tk), ("settled ~1 week ago", old_tk)):
        if not tk:
            print(f"  Kalshi {lab}: no ticker found")
            continue
        st_, d = http(f"{lm.KALSHI}/markets/trades?ticker={tk}&limit=1000")
        tr = (d or {}).get("trades") or []
        ts = sorted(x.get("created_time") for x in tr if x.get("created_time"))
        print(f"  Kalshi /markets/trades ({lab}): HTTP {st_}, trades returned {len(tr)}, cursor "
              f"{'yes' if (d or {}).get('cursor') else 'no'}, first {ts[0][:16] if ts else '-'}, last "
              f"{ts[-1][:16] if ts else '-'} | fields {keys_of(tr)}")
    # Novig: what the catalog market itself carries, then candidate trade paths
    nmk = next((o for e, u, _, o in cap if e == "novig" and "/catalog/markets" in u and isinstance(o, dict)
                and isinstance(o.get("items"), list) and o["items"]), None)
    if nmk:
        m0 = nmk["items"][0]
        print(f"  Novig catalog market fields: {keys_of(m0)}")
        mid = m0.get("marketId") or m0.get("id")
        for p in (f"/v3/public/catalog/markets/{mid}/trades", f"/v3/public/markets/{mid}/trades",
                  f"/v3/public/trades?marketId={mid}", f"/v3/public/catalog/markets/{mid}/history",
                  f"/v3/public/catalog/markets/{mid}"):
            st_, d = http(lm.NOVIG + p)
            print(f"  Novig {p.replace(str(mid), '<id>')}: HTTP {st_} | fields {keys_of(d)}")
        # follow-up (Dec 11): the catalog trades path answered 200 - how many prints, which fields, how far back
        old = next((a["ref"].get("market_id") for a in hist if a.get("book") == "novig" and isinstance(a.get("ref"), dict)
                    and a["ref"].get("market_id") and str(a.get("alerted_utc"))[:10] <= wk), None)
        busy = sorted(((m.get("volume") or 0, m.get("marketId")) for m in nmk["items"] if m.get("marketId")), reverse=True)
        for lab, m_ in (("busiest open market", busy[0][1] if busy else None), ("settled ~1 week ago", old)):
            if not m_:
                print(f"  Novig trades ({lab}): no market id")
                continue
            st_, d = http(f"{lm.NOVIG}/v3/public/catalog/markets/{m_}/trades?limit=1000")
            it = (d or {}).get("items") or []
            tsf = next((k for k in ("createdAt", "ts", "timestamp", "created_at", "time") if it and k in it[0]), None)
            ts = sorted(str(x.get(tsf)) for x in it if tsf and x.get(tsf) is not None)
            print(f"  Novig catalog trades ({lab}): HTTP {st_}, prints {len(it)}, next page "
                  f"{'yes' if (d or {}).get('next') else 'no'}, first {ts[0][:19] if ts else '-'}, last "
                  f"{ts[-1][:19] if ts else '-'} | fields {keys_of(it)}")
    else:
        print("  Novig: no catalog market in this round to probe")
    # ProphetX: candidate public/partner paths (read-only GETs)
    if lm._PXT.get("token"):
        hdr = {"Authorization": f"Bearer {lm._PXT['token']}"}
        for p in ("/mm/get_matched_bets", "/mm/get_trades", "/v2/mm/get_matched_bets", "/mm/get_market_trades",
                  "/mm/get_sport_events"):
            st_, d = http(lm.PX_BASE + p, hdr)
            print(f"  ProphetX {p}: HTTP {st_} | fields {keys_of(d)}")
    else:
        print("  ProphetX: no session token (login did not run) - not probed")


if __name__ == "__main__":
    c = storage()
    trades(c)
