#!/usr/bin/env python3
"""12K v2 NHL PAPER GRADER (Peter, Dec 17 2:00 PM: pause live NHL, "Continue detecting every qualifying trigger,
simulating realistic resting fills and recording prices, fees, results and economic CLV").

Reads the paper bids the executor records (health/k12_nhl_paper.json - one per play, first decision only, every
production rule applied) and grades each one. Writes health/k12_nhl_paper_graded.json. Places, sizes and cancels
nothing. No paid data: prices come from the minute odds archive the feed watcher already collects (release
"odds-minutes" in the private registry repo); results from ESPN via k12v2_pnl.grade. Log: counts only.

FILL SIMULATION (the same fill-evidence rule the 12K rest research used): the paper bid rests at its recorded
after-fee price from the decision until 30 min before the start. It counts as FILLED at the first minute in which
Novig or Kalshi quoted OUR side at OUR exact line at that price or better AFTER the production fee model
(live_ledger.net_dec). Never filled -> "no fill" (no exposure, no result). Kalshi's fee is in net_dec; Novig's
pre-game fee is zero there, as in production.
CLOSE: Pinnacle no-vig probability of our side at our line, last minute snapshot before the start.
ECON CLV: bid decimal x close probability - 1, filled bids only.
A bid whose window is not yet fully covered by the archive stays "pending data" - never guessed."""
import gzip
import io
import json
import os
import subprocess
import sys
import tarfile
from datetime import datetime, timedelta, timezone

import k12v2_pnl as KP
import live_ledger as ll
import liquidity_monitor as lm
import registry

SRC, TAG, IN, OUT = "faros4life/novig-runner", "odds-minutes", "health/k12_nhl_paper.json", "health/k12_nhl_paper_graded.json"
SPORT = "icehockey_nhl"
TMP = "k12p_tmp"


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def dec(am):
    am = float(am)
    return 1 + (am / 100 if am > 0 else 100 / -am)


def gh(*a):
    env = dict(os.environ, GH_TOKEN=os.environ.get("REGISTRY_TOKEN", ""))
    r = subprocess.run(["gh", *a], env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"gh {a[0]} failed ({r.returncode})")
    return r


def snapshots(t0, t1):
    """[(recv_utc, events)] for NHL between t0 and t1 from the archive, plus the last time the archive covers."""
    os.makedirs(TMP, exist_ok=True)
    gh("release", "download", TAG, "-R", SRC, "-p", "manifest.json", "-D", TMP, "--clobber")
    m = json.load(open(os.path.join(TMP, "manifest.json")))
    covered = max((T(p["to"]) for p in m["parts"] if T(p.get("to"))), default=None)
    out = []
    for p in sorted(m["parts"], key=lambda x: x["name"]):
        if T(p["to"]) < t0 or T(p["from"]) > t1:
            continue
        gh("release", "download", TAG, "-R", SRC, "-p", p["name"], "-D", TMP, "--clobber")
        fp = os.path.join(TMP, p["name"])
        with tarfile.open(fp) as tf:
            for mem in tf:
                nm = os.path.basename(mem.name)
                if not (mem.isfile() and nm.startswith(SPORT + "-")):
                    continue
                try:
                    d = json.load(gzip.open(io.BytesIO(tf.extractfile(mem).read())))
                except Exception:
                    continue
                t = T(d.get("recv_utc"))
                if t and t0 <= t <= t1:
                    out.append((t, d.get("events") or []))
        os.remove(fp)
    out.sort(key=lambda x: x[0])
    return out, covered


def find_event(events, game):
    teams = [x.strip() for x in str(game or "").replace(" @ ", " vs ").split(" vs ") if x.strip()]
    tk = lambda v: lm.toks(str(v or ""), "NHL")
    for e in events:
        names = [e.get("home_team"), e.get("away_team")]
        if len(teams) == 2 and all(any(tk(t) & tk(n) for n in names) for t in teams):
            return e
    return None


def side_name(e, side):
    tk = lambda v: lm.toks(str(v or ""), "NHL")
    c = [n for n in (e.get("home_team"), e.get("away_team")) if tk(n) & tk(side)]
    return c[0] if len(c) == 1 else None


def spread_quote(e, book, name, line):
    for b in e.get("bookmakers") or []:
        if b.get("key") != book:
            continue
        for mk in b.get("markets") or []:
            if mk.get("key") != "spreads":
                continue
            for o in mk.get("outcomes") or []:
                if o.get("name") == name and o.get("point") is not None and abs(float(o["point"]) - line) < 1e-9:
                    return o.get("price")
    return None


def pin_fair(e, name, line):
    me, other = None, None
    for b in e.get("bookmakers") or []:
        if b.get("key") != "pinnacle":
            continue
        for mk in b.get("markets") or []:
            if mk.get("key") != "spreads":
                continue
            for o in mk.get("outcomes") or []:
                if o.get("point") is None:
                    continue
                if o.get("name") == name and abs(float(o["point"]) - line) < 1e-9:
                    me = o.get("price")
                elif o.get("name") != name and abs(float(o["point"]) + line) < 1e-9:
                    other = o.get("price")
    if me is None or other is None:
        return None
    a, b = 1 / dec(me), 1 / dec(other)
    return a / (a + b)


def main():
    st, why = registry.read_json(IN)
    if st is None:
        print(f"K12 NHL PAPER: no paper bids yet ({why})")
        return 0
    items = st.get("items") or {}
    prev, _ = registry.read_json(OUT)
    done = {k: v for k, v in ((prev or {}).get("bids") or {}).items() if v.get("state") in ("graded", "no fill", "capped")}
    todo = {k: v for k, v in items.items() if k not in done}
    now = datetime.now(timezone.utc)
    ts = [T(v.get("decided_utc")) for v in todo.values() if T(v.get("decided_utc"))]
    snaps, covered = ([], None)
    if ts:
        snaps, covered = snapshots(min(ts), max(T(v.get("start_utc")) or now for v in todo.values()))
    out = dict(done)
    for k, v in todo.items():
        r = dict(v)
        if str(v.get("status", "")).startswith("capped"):
            r["state"] = "capped"
            out[k] = r
            continue
        start, t0, t1 = T(v.get("start_utc")), T(v.get("decided_utc")), T(v.get("expires_utc"))
        if not (start and t0 and t1) or not covered or covered < start or now < start + timedelta(hours=4):
            r["state"] = "pending data"
            out[k] = r
            continue
        m = KP.BET_RE.match(str(v.get("bet") or ""))
        line = float(v.get("line")) if v.get("line") is not None else (float(m.group("line")) if m else None)
        bid = dec(v["bid_am_after_fee"])
        fill = None
        close = None
        for t, evs in snaps:
            e = find_event(evs, v.get("game"))
            if not e:
                continue
            nm = side_name(e, m.group("side") if m else "")
            if not nm:
                continue
            if t <= start:
                f = pin_fair(e, nm, line)
                if f:
                    close = (t, f)
            if fill is None and t0 <= t <= t1:
                for bk in ("novig", "kalshi"):
                    q = spread_quote(e, bk, nm, line)
                    if q is not None and ll.net_dec(bk, dec(q)) >= bid - 1e-9:
                        fill = (t, bk, q)
                        break
        r["fill_utc"], r["fill_book"], r["fill_quote_am"] = (fill[0].strftime("%Y-%m-%dT%H:%M:%SZ"), fill[1], fill[2]) if fill else (None, None, None)
        r["close_fair_p"] = round(close[1], 5) if close else None
        r["close_utc"] = close[0].strftime("%Y-%m-%dT%H:%M:%SZ") if close else None
        if not fill:
            r["state"] = "no fill"
        else:
            res = KP.grade({"bet": v.get("bet"), "game": v.get("game"), "league": "NHL", "start_utc": v.get("start_utc"),
                            "key": k})
            if res not in ("W", "L", "P"):
                r["state"] = "pending data"
                out[k] = r
                continue
            r["result"] = res
            r["units_per_1_risked"] = round(bid - 1, 4) if res == "W" else (-1.0 if res == "L" else 0.0)
            r["econ_clv"] = round(bid * close[1] - 1, 4) if close else None
            r["state"] = "graded"
        out[k] = r
    g = [x for x in out.values() if x.get("state") == "graded"]
    clv = [x["econ_clv"] for x in g if x.get("econ_clv") is not None]
    summ = {"paper_bids": len(items), "graded": len(g), "no_fill": sum(x.get("state") == "no fill" for x in out.values()),
            "pending": sum(x.get("state") == "pending data" for x in out.values()),
            "capped": sum(x.get("state") == "capped" for x in out.values()),
            "W": sum(x["result"] == "W" for x in g), "L": sum(x["result"] == "L" for x in g),
            "roi_pct": round(100 * sum(x["units_per_1_risked"] for x in g) / len(g), 1) if g else None,
            "econ_clv_pct": round(100 * sum(clv) / len(clv), 2) if clv else None, "econ_clv_n": len(clv),
            "archive_covers_to": covered.strftime("%Y-%m-%dT%H:%M:%SZ") if covered else None}
    registry.put_json(OUT, {"summary": summ, "bids": out, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
                      "12K NHL paper grades")
    print("K12 NHL PAPER: " + ", ".join(f"{k} {v}" for k, v in summ.items() if k != "archive_covers_to"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
