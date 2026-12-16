#!/usr/bin/env python3
"""MONEY RESEARCH ENGINE - registration research/REGISTRATION_2026-12-15_money_research.md (+ amendment 1).
Research only: reads Kalshi executed-trade buckets (research_kalshi_season.py) and Odds API snapshots; places nothing.

MODE=snap     compute qualifying occurrences from executed money, then fetch the Odds API snapshots they need
              (10-min grid at/after the signal, +30/+60 min for Pinnacle confirmation, and the pre-start close) into the
              R2 cache research/oddsapi/snap10/<sport>/<YYYYmmddTHHMM>.json.gz. Budget-guarded (oddsapi_hist.Budget).
MODE=analyze  every registered test, both periods, walk-forward, frozen-rule validation, scorecards. Counts/units only.
Periods: DISCOVERY = 2025-26 season files; VALIDATION = 2026-10-22..2026-12-14 files (read for frozen rules only).
"""
import bisect
import gzip
import json
import math
import os
import random
import statistics as st
from datetime import datetime, timedelta, timezone

import liquidity_monitor as LM

SPORT = {"NFL": "americanfootball_nfl", "NCAAF": "americanfootball_ncaaf", "NBA": "basketball_nba",
         "NHL": "icehockey_nhl", "NCAAB": "basketball_ncaab"}
DISC = ("2025-08-20_2026-06-30", "2025-09-01_2026-02-15")
VAL = "2026-10-22_2026-12-14"
BUCKET, GAP, MIN_HIST = 900, 3600, 200
TIERS = (0.80, 0.90, 0.95)
EXCH = ("novig", "prophetx", "kalshi", "polymarket_us")
FEE_WIN = {"prophetx": 0.02}
FEE_P = {"kalshi": 0.07, "polymarket_us": 0.06}
ML_MIN_DEC = 1 / 0.6           # -150


def after_fee(dec, book):
    if not dec or dec <= 1.0:
        return None
    if book in FEE_WIN:
        return 1 + (dec - 1) * (1 - FEE_WIN[book])
    if book in FEE_P:
        p = 1 / dec
        return 1 / (p + FEE_P[book] * p * (1 - p))
    return dec


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def r2():
    import boto3
    return boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto"), os.environ["R2_BUCKET"]


def load_markets(cl, bk):
    out = []
    keys = []
    tok = None
    while True:
        kw = {"Bucket": bk, "Prefix": "research/kalshi_season/"}
        if tok:
            kw["ContinuationToken"] = tok
        r = cl.list_objects_v2(**kw)
        keys += [o["Key"] for o in r.get("Contents") or [] if o["Key"].endswith(".jsonl.gz")]
        tok = r.get("NextContinuationToken")
        if not tok:
            break
    for k in keys:
        per = "VAL" if VAL in k else ("DISC" if any(d in k for d in DISC) else None)
        if not per:
            continue
        for l in gzip.decompress(cl.get_object(Bucket=bk, Key=k)["Body"].read()).decode().splitlines():
            if l:
                m = json.loads(l)
                m["per"] = per
                out.append(m)
    print(f"kalshi files {len(keys)}; markets {len(out)} (DISC {sum(m['per'] == 'DISC' for m in out)}, VAL {sum(m['per'] == 'VAL' for m in out)})")
    return out


def selections(ms, starts=None):
    """-> {(per, lg, ev): {"teams", "start", "sels": {sel: {bucket: dollars}}, "ml_res": {0/1: W/L}, "kalshi": {...}}}.
    sel: ML0/ML1 (team index), SP0/SP1 (team side of spread money), OVER/UNDER. Teams from the moneyline markets."""
    ev = {}
    for m in ms:
        e = ev.setdefault((m["per"], m["lg"], m["ev"]), {"mk": [], "teams": None, "start": None})
        e["mk"].append(m)
    for key, e in ev.items():
        lg = key[1]
        mls = [m for m in e["mk"] if m["kind"] == "moneyline"]
        if lg == "TENNIS":     # no reliable match start: H11 only, with a conservative cutoff (expiry - 8h), labelled
            names = sorted({m.get("label") for m in mls if m.get("label")})
            e["teams"] = tuple(names[:2]) if len(names) == 2 else None
            exp = [T(m.get("start")) for m in e["mk"] if m.get("start")]
            exp = max([x for x in exp if x] or [0]) or None
            e["start"] = (exp - 8 * 3600) if exp else None
            e["tennis_cutoff"] = True
        for m in mls:
            t = LM.split_teams((m.get("title") or "").replace(" Winner?", "").replace("?", "").split(": ", 1)[-1])
            if t and t[0] and t[1]:
                e["teams"] = tuple(t)
                break
        if not e["teams"]:                         # 2026 titles read "Phoenix wins": take the two markets' labels
            names = sorted({m.get("label") for m in mls if m.get("label")})
            e["teams"] = tuple(names[:2]) if len(names) == 2 else None
        exp = [T(m.get("start")) for m in e["mk"] if m.get("start")]
        exp = max([x for x in exp if x] or [0]) or None    # Kalshi 'start' here is the market EXPIRY
        e["start"] = true_start(starts or {}, lg, e["teams"], exp) if e["teams"] else None
        sels, res, last = {}, {}, {}
        if not e["teams"] or not e["start"]:
            e["sels"] = {}
            continue
        for m in e["mk"]:
            if m["kind"] == "total":
                a, b = "OVER", "UNDER"
            elif m["kind"] in ("moneyline", "spread", "set_spread"):
                i = LM.team_side(m.get("label") or "", e["teams"], None if lg != "TENNIS" else "TENNIS")
                if i is None:
                    continue
                p = "ML" if m["kind"] == "moneyline" else ("SP" if m["kind"] == "spread" else "SS")
                a, b = f"{p}{i}", f"{p}{1 - i}"
                if m["kind"] == "moneyline" and m.get("result") in ("yes", "no"):
                    res[i] = "W" if m["result"] == "yes" else "L"
                    res[1 - i] = "L" if m["result"] == "yes" else "W"
            else:
                continue
            for k, yd, nd, lp, n in m["b"]:
                if k + BUCKET > e["start"]:
                    continue                        # pre-game money only
                sels.setdefault(a, {})[k] = sels.setdefault(a, {}).get(k, 0) + yd
                sels.setdefault(b, {})[k] = sels.setdefault(b, {}).get(k, 0) + nd
                if m["kind"] == "moneyline" and lp is not None:
                    last[(a, k)] = lp
        e["sels"], e["ml_res"], e["kpx"] = sels, res, last
    return ev


def occurrences(ev):
    """Causal rolling percentiles per (lg, market family) over all earlier non-zero buckets; occurrences per selection."""
    fam = lambda s: "ML" if s.startswith("ML") else ("SP" if s.startswith("SP") else ("SS" if s.startswith("SS") else "TOT"))
    stream = []
    for key, e in ev.items():
        if e.get("tennis_cutoff"):
            continue                       # tennis: H11 only (no reliable match start)
        for s, bs in (e.get("sels") or {}).items():
            for k, d in bs.items():
                if d > 0:
                    stream.append((k, key, s, d))
    stream.sort(key=lambda x: x[0])
    hist, occ, last_occ = {}, [], {}
    for k, key, s, d in stream:
        h = hist.setdefault((key[1], fam(s)), [])
        if len(h) >= MIN_HIST:
            r = bisect.bisect_right(h, d) / len(h)
            tier = max([t for t in TIERS if r >= t] or [0])
            if tier:
                lk = (key, s)
                if lk not in last_occ or k - last_occ[lk] >= GAP:
                    last_occ[lk] = k
                    occ.append({"key": key, "sel": s, "t": k + BUCKET, "usd": d, "tier": tier, "rank": r,
                                "thr80": h[int(0.8 * len(h))]})
        bisect.insort(h, d)
    by = {}
    for o in occ:
        by.setdefault((o["key"], o["sel"]), []).append(o)
    for v in by.values():
        v.sort(key=lambda o: o["t"])
        days = []
        for i, o in enumerate(v):
            o["n"] = i + 1
            d = datetime.fromtimestamp(o["t"], timezone.utc).astimezone(LM.ET if hasattr(LM, "ET") else timezone.utc).date()
            if d not in days:
                days.append(d)
            o["days"] = len(days)
            o["gap_h"] = None if i == 0 else (o["t"] - v[i - 1]["t"]) / 3600
            o["span_h"] = (o["t"] - v[0]["t"]) / 3600
            o["prev_usd"] = v[i - 1]["usd"] if i else None
    print(f"occurrences: {len(occ)} on {len(by)} selections")
    return occ, by


def grid_up(t, step=600):
    return int(math.ceil(t / step) * step)


def snap_key(sport, t):
    return f"research/oddsapi/snap10/{sport}/{datetime.fromtimestamp(t, timezone.utc).strftime('%Y%m%dT%H%M')}.json.gz"


def needed_snaps(ev, occ):
    need = set()
    for o in occ:
        lg = o["key"][1]
        if lg not in SPORT or (os.environ.get("SNAP_ORDER") == "B" and o["key"][0] != "VAL"):
            continue
        g = grid_up(o["t"])
        for dt in (0, 1800, 3600):
            if g + dt < ev[o["key"]]["start"]:
                need.add((SPORT[lg], g + dt))
    for key, e in ev.items():
        if key[1] in SPORT and e.get("sels"):
            need.add((SPORT[key[1]], int((e["start"] - 300) // 600 * 600)))
    return need


def mode_snap():
    import oddsapi_hist as OH
    cl, bk = r2()
    ev = selections(load_markets(cl, bk), load_starts(cl, bk))
    occ, _ = occurrences(ev)
    need = sorted(needed_snaps(ev, occ), key=lambda x: (0 if x[1] >= T("2026-10-22T00:00:00Z") else 1, x[1]))
    if os.environ.get("SNAP_SPORTS"):      # Dec 15: parallel helper jobs take disjoint sports, newest first
        keep = set(os.environ["SNAP_SPORTS"].split(","))
        need = [n for n in need if n[0] in keep]
    if os.environ.get("SNAP_ORDER") == "desc":
        need = sorted(need, key=lambda x: -x[1])
    bud = OH.Budget()
    have = fetched = 0
    print(f"snapshots needed {len(need)} (x30 credits each if all missing)")
    for sport, t in need:
        k = snap_key(sport, t)
        if OH.r2_has(cl, bk, k):
            have += 1
            continue
        ok, why = bud.ok(30)
        if not ok:
            print("STOP:", why)
            break
        body = OH.fetch(sport, datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "h2h,spreads,totals", bud)
        OH.r2_put(cl, bk, k, {"ts": body.get("timestamp"), "data": OH.compact(body.get("data"))})
        fetched += 1
        if fetched % 500 == 0:
            print(f"  fetched {fetched}, credits this run {bud.spent}, remaining {bud.remaining}")
    print(f"SNAP DONE: cached {have}, fetched {fetched}, credits this run {bud.spent}, account remaining {bud.remaining}, floor {bud.floor}")


# ----------------------------------------------------------------------------------------------------- analysis
_SNAP = {}
_HAVE = None          # Dec 16: set of snapshot keys that exist in R2 (listed once) - a missing key costs no GET
_SNAPDIR = "/tmp/snapcache"
_SNAP_MAX = 400       # Dec 16: bounded parsed-snapshot cache; the unbounded one ran the runner out of memory


def snap_index(cl, bk, sports):
    """List existing snapshot keys once, then download them all to local disk in parallel (bytes, not parsed)."""
    global _HAVE
    from concurrent.futures import ThreadPoolExecutor
    _HAVE = set()
    for sp in sports:
        tok = None
        while True:
            kw = {"Bucket": bk, "Prefix": f"research/oddsapi/snap10/{sp}/"}
            if tok:
                kw["ContinuationToken"] = tok
            r = cl.list_objects_v2(**kw)
            _HAVE.update(o["Key"] for o in r.get("Contents", []))
            if not r.get("IsTruncated"):
                break
            tok = r["NextContinuationToken"]
    os.makedirs(_SNAPDIR, exist_ok=True)
    todo = [k for k in _HAVE if not os.path.exists(os.path.join(_SNAPDIR, k.replace("/", "_")))]
    print(f"snapshots in R2: {len(_HAVE)}; downloading {len(todo)} to disk", flush=True)

    def get(k):
        try:
            b = cl.get_object(Bucket=bk, Key=k)["Body"].read()
            with open(os.path.join(_SNAPDIR, k.replace("/", "_")), "wb") as f:
                f.write(b)
        except Exception:
            pass
    done = 0
    with ThreadPoolExecutor(32) as ex:
        for _ in ex.map(get, todo):
            done += 1
            if done % 2000 == 0:
                print(f"  downloaded {done}/{len(todo)}", flush=True)


def snap(cl, bk, sport, t):
    k = snap_key(sport, t)
    if _HAVE is not None and k not in _HAVE:
        return None
    if k not in _SNAP:
        if len(_SNAP) >= _SNAP_MAX:
            _SNAP.pop(next(iter(_SNAP)))
        try:
            fp = os.path.join(_SNAPDIR, k.replace("/", "_"))
            raw = open(fp, "rb").read() if os.path.exists(fp) else cl.get_object(Bucket=bk, Key=k)["Body"].read()
            _SNAP[k] = json.loads(gzip.decompress(raw))
        except Exception:
            _SNAP[k] = None
    return _SNAP[k]


_MATCH = {}


def match_at(cl, bk, sport, t, e, lg):
    """(event, names) in the snapshot at t, cached by snapshot KEY (not id(): the bounded cache reuses ids)."""
    k = snap_key(sport, t)
    if _HAVE is not None and k not in _HAVE:
        return None, None
    mk = (k, e.get("teams"), e.get("start"), lg)
    if mk not in _MATCH:
        _MATCH[mk] = _match_event(snap(cl, bk, sport, t), e, lg) if snap(cl, bk, sport, t) else (None, None)
    return _MATCH[mk]


def match_event(sn, e, lg):
    if not sn:
        return None, None
    return _match_event(sn, e, lg)


def _match_event(sn, e, lg):
    best = None
    for x in sn.get("data") or []:
        st0 = T(x.get("st"))
        if st0 is None or abs(st0 - e["start"]) > 12 * 3600:
            continue
        i0 = LM.team_side(e["teams"][0], (x["a"], x["h"]), lg)
        i1 = LM.team_side(e["teams"][1], (x["a"], x["h"]), lg)
        if i0 is not None and i1 is not None and i0 != i1:
            best = (x, {0: (x["a"], x["h"])[i0], 1: (x["a"], x["h"])[i1]})
            break
    return best or (None, None)


def quote(x, book, mk, name, point=None):
    """(point, decimal) for `name` in book/market, main line (first listed), or None."""
    m = ((x.get("b") or {}).get(book) or {}).get(mk)
    if not m:
        return None
    for o in m.get("o") or []:
        if o[0] == name and o[2]:
            if point is None or o[1] == point:
                return (o[1], float(o[2]))
    return None


def fair(x, mk, name, point):
    """Pinnacle no-vig probability of `name` at `point` (same line), or None."""
    m = ((x.get("b") or {}).get("pinnacle") or {}).get(mk)
    if not m:
        return None
    os_ = m.get("o") or []
    me = [o for o in os_ if o[0] == name and (point is None or o[1] == point)]
    if not me:
        return None
    if mk == "totals":
        other = [o for o in os_ if o[0] != name and o[1] == point]
    elif mk == "spreads":
        other = [o for o in os_ if o[0] != name and o[1] is not None and point is not None and abs(o[1] + point) < 1e-9]
    else:
        other = [o for o in os_ if o[0] != name]
    if not other or not me[0][2] or not other[0][2]:
        return None
    a, b = 1 / float(me[0][2]), 1 / float(other[0][2])
    return a / (a + b)


def pin_line(x, mk, name):
    q = quote(x, "pinnacle", mk, name)
    return q[0] if q else None


def bet_specs(sel):
    """Registered bet(s) for a money selection: (hypothesis tag, market, side) - H1 same market; H2 ML<->spread."""
    if sel.startswith("ML"):
        i = int(sel[2])
        return [("SAME", "h2h", i), ("ML2SP", "spreads", i)]
    if sel.startswith("SP"):
        i = int(sel[2])
        return [("SAME", "spreads", i), ("SP2ML", "h2h", i)]
    if sel in ("OVER", "UNDER"):
        return [("SAME", "totals", sel)]
    return []


def price_bet(x, names, mk, side):
    """Best exchange (after fee) and Hard Rock quotes, Pinnacle fair at the venue's own line. Moneyline -150 or longer."""
    name = ("Over" if side == "OVER" else "Under") if mk == "totals" else names[side]
    out = {}
    for venue in ("EXCH", "HR"):
        books = EXCH if venue == "EXCH" else ("hardrockbet",)
        best = None
        for b in books:
            q = quote(x, b, mk, name)
            if not q:
                continue
            d = after_fee(q[1], b)
            if d is None or (mk == "h2h" and d < ML_MIN_DEC):
                continue
            if best is None or d > best[1]:
                best = (q[0], d, b)
        if best:
            fp = fair(x, mk, name, best[0])
            out[venue] = {"point": best[0], "dec": best[1], "book": best[2], "fair": fp, "name": name}
    return out


def grade(lg, x, names, mk, side, point, ev_res):
    import finals
    if mk == "h2h" and lg != "TENNIS":
        r = ev_res.get(side) if isinstance(side, int) else None
        if r:
            return r
    a, h = x["a"], x["h"]
    if mk == "totals":
        return finals.result({"league": lg, "game": f"{a} vs {h}", "start": x["st"], "type": "totals",
                              "side": "Over" if side == "OVER" else "Under", "line": point})
    nm = names[side]
    s1 = "1" if nm == a else "2"
    if mk == "spreads":
        p1 = point if s1 == "1" else -point
        return finals.result({"league": lg, "game": f"{a} vs {h}", "start": x["st"], "type": "spreads", "side": s1, "line": p1})
    return finals.result({"league": lg, "game": f"{a} vs {h}", "start": x["st"], "type": "moneyline", "side": s1, "line": 0})


def U(r):
    return None if r["res"] not in ("W", "L", "P") else ((r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0))


def card(rs, label, k_tests=1):
    rs = sorted([r for r in rs if U(r) is not None], key=lambda r: r["t"])
    if not rs:
        return f"{label}: n 0"
    u = [U(r) for r in rs]
    n = len(u)
    games = {r["game"] for r in rs}
    days = {datetime.fromtimestamp(r["t"], timezone.utc).date() for r in rs}
    w, l, p = sum(r["res"] == "W" for r in rs), sum(r["res"] == "L" for r in rs), sum(r["res"] == "P" for r in rs)
    roi = sum(u) / n
    h = n // 2
    # game-clustered bootstrap
    byg = {}
    for r, x in zip(rs, u):
        byg.setdefault(r["game"], []).append(x)
    gl = list(byg.values())
    random.seed(7)
    bs = []
    for _ in range(400):
        smp = [gl[random.randrange(len(gl))] for _ in gl]
        tot, cnt = sum(sum(g) for g in smp), sum(len(g) for g in smp)
        bs.append(tot / cnt)
    bs.sort()
    lo, hi = bs[int(0.025 * len(bs))], bs[int(0.975 * len(bs))]
    sd = st.pstdev(bs) or 1e-9
    pval = 0.5 * math.erfc((roi / sd) / math.sqrt(2))      # one-sided, game-clustered SE
    clv = [r["clv"] for r in rs if r.get("clv") is not None]
    ch = len(clv) // 2
    cum = peak = dd = 0.0
    streak = ls = 0
    for x in u:
        cum += x
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
        streak = streak + 1 if x < 0 else 0
        ls = max(ls, streak)
    top3 = sorted(u, reverse=True)[3:] if n > 3 else u
    wk = max(1.0, (rs[-1]["t"] - rs[0]["t"]) / 604800)
    return (f"{label}: n {n} | games {len(games)} | days {len(days)} | {w}-{l}-{p} | units {sum(u):+.2f} | ROI {100 * roi:+.1f}% "
            f"[95% {100 * lo:+.1f}..{100 * hi:+.1f}] p {pval:.2g} (Holm bar {0.05 / max(1, k_tests):.1g} at k={k_tests}) | halves {100 * sum(u[:h]) / max(1, h):+.1f}%/"
            f"{100 * sum(u[h:]) / max(1, n - h):+.1f}% | last50 {100 * sum(u[-50:]) / min(50, n):+.1f}% | econCLV "
            f"{(100 * st.mean(clv)) if clv else float('nan'):+.2f}% (halves {(100 * st.mean(clv[:ch])) if ch else float('nan'):+.2f}/"
            f"{(100 * st.mean(clv[ch:])) if clv[ch:] else float('nan'):+.2f}, cov {len(clv)}/{n}) | maxDD {dd:.1f}u | "
            f"longest L {ls} | ex-top3 {100 * sum(top3) / max(1, len(top3)):+.1f}% | {n / wk:.1f}/wk")


def mode_analyze():
    cl, bk = r2()
    ms = load_markets(cl, bk)
    ev = selections(ms, load_starts(cl, bk))
    occ, by = occurrences(ev)
    # Stage 0 coverage
    cov = {}
    occ_keys = {o["key"] for o in occ}            # O(n): the per-event scan was O(events x occurrences)
    for key, e in ev.items():
        c = cov.setdefault((key[0], key[1]), [0, 0, 0])
        c[0] += 1
        c[1] += bool(e.get("sels"))
        c[2] += key in occ_keys
    print("STAGE 0 COVERAGE (period, league): events / with pre-game executed money / with a qualifying occurrence")
    for k in sorted(cov):
        print(f"  {k}: {cov[k][0]} / {cov[k][1]} / {cov[k][2]}{'  THIN' if cov[k][2] < 50 else ''}")
    snap_index(cl, bk, sorted(set(SPORT.values())))
    rows = []
    occ = sorted(occ, key=lambda o: o["t"])          # time order keeps the bounded snapshot cache warm
    for oi, o in enumerate(occ):
        if oi % 20000 == 0:
            print(f"  rows: occurrence {oi}/{len(occ)}, bet rows {len(rows)}, parsed cache {len(_SNAP)}", flush=True)
        key = o["key"]
        lg, e = key[1], ev[key]
        for tag, mk, side in bet_specs(o["sel"]):
            base = {"per": key[0], "lg": lg, "sel": o["sel"], "tag": tag, "mk": mk, "t": o["t"], "n": o["n"], "days": o["days"],
                    "tier": o["tier"], "usd": o["usd"], "gap": o["gap_h"], "lead_h": (e["start"] - o["t"]) / 3600,
                    "game": f"{key[0]}|{key[2]}"}
            if lg == "TENNIS":
                if mk != "h2h":
                    continue
                kp = e.get("kpx") or {}
                lp = kp.get((f"ML{side}", o["t"] - BUCKET))
                if lp is None and kp.get((f"ML{1 - side}", o["t"] - BUCKET)) is not None:
                    lp = 1 - kp[(f"ML{1 - side}", o["t"] - BUCKET)]
                if lp is None or not (0.02 < lp < 0.98):
                    continue
                dec = after_fee(1 / lp, "kalshi")
                if dec is None or dec < ML_MIN_DEC:
                    continue
                rows.append(dict(base, venue="EXCH", dec=dec, res=(e.get("ml_res") or {}).get(side), clv=None, hrlag=None, pin=None))
                continue
            sp = SPORT[lg]
            x, names = match_at(cl, bk, sp, grid_up(o["t"]), e, lg)
            if not x:
                continue
            q = price_bet(x, names, mk, side)
            xc, _ = match_at(cl, bk, sp, int((e["start"] - 300) // 600 * 600), e, lg)
            later = {dt: match_at(cl, bk, sp, grid_up(o["t"]) + dt, e, lg)[0] for dt in (1800, 3600)}
            for venue, b in q.items():
                cf = fair(xc, mk, b["name"], b["point"]) if xc else None
                pin_now = fair(x, mk, b["name"], b["point"])
                pin_mv, xpc = None, None
                for dt in (1800, 3600):
                    xl = later.get(dt)
                    if not xl:
                        continue
                    f2 = fair(xl, mk, b["name"], b["point"])
                    l0, l2 = pin_line(x, mk, b["name"]), pin_line(xl, mk, b["name"])
                    moved = False
                    if l0 is not None and l2 is not None:
                        if mk == "spreads":
                            moved = l2 - l0 <= -0.5
                        elif mk == "totals":
                            moved = (l2 - l0 >= 0.5) if b["name"] == "Over" else (l2 - l0 <= -0.5)
                    if moved or (f2 is not None and pin_now is not None and f2 - pin_now >= 0.02):
                        pin_mv, xpc = dt, xl
                        break
                rows.append(dict(base, venue=venue, dec=b["dec"], book=b["book"], point=b["point"],
                                 hrlag=(None if b["fair"] is None else b["dec"] * b["fair"] - 1) if venue == "HR" else None,
                                 pin=pin_mv, clv=(b["dec"] * cf - 1) if cf else None, x=x, names=names, side=side,
                                 prev_usd=o.get("prev_usd"), opp=opp_before(by, o)))
                # H5: bet AT the Pinnacle-confirmation snapshot (never the earlier price), Hard Rock only
                if venue == "HR" and xpc is not None:
                    q2 = price_bet(xpc, names, mk, side).get("HR")
                    if q2:
                        cf2 = fair(xc, mk, q2["name"], q2["point"]) if xc else None
                        rows.append(dict(base, tag=tag + "_PC", t=grid_up(o["t"]) + pin_mv, venue="HR", dec=q2["dec"],
                                         book=q2["book"], point=q2["point"],
                                         hrlag=None if q2["fair"] is None else q2["dec"] * q2["fair"] - 1, pin=pin_mv,
                                         clv=(q2["dec"] * cf2 - 1) if cf2 else None, x=xpc, names=names, side=side,
                                         prev_usd=o.get("prev_usd"), opp=opp_before(by, o)))
    # grade
    for r in rows:
        if r["lg"] == "TENNIS" or r.get("res"):
            continue
        try:
            r["res"] = grade(r["lg"], r["x"], r["names"], r["mk"], r["side"], r.get("point"),
                             ev[(r["per"], r["lg"], r["game"].split("|", 1)[1])].get("ml_res") or {})
        except Exception:
            r["res"] = None
    print(f"bet rows {len(rows)}, graded {sum(1 for r in rows if r.get('res') in ('W', 'L', 'P'))}")
    report(rows, occ)
    if os.environ.get("MODE") not in ("rotation", "hybrid"):
        h11(ev, cl, bk)


def opp_before(by, o):
    """H9: a qualifying occurrence on the OTHER side of the same market before this one."""
    s = o["sel"]
    other = {"OVER": "UNDER", "UNDER": "OVER"}.get(s) or (s[:2] + str(1 - int(s[2])))
    return any(x["t"] <= o["t"] for x in by.get((o["key"], other), []))


def first_per(rs, keyf):
    seen, out = set(), []
    for r in sorted(rs, key=lambda r: r["t"]):
        k = (r["game"], r["sel"], r["tag"], r["venue"], keyf(r))
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


H11_STATS = {"hits": 0, "priced": 0, "no_trade": 0, "read_failed": 0}


_H11_CACHE = {}


def h11_prefetch(jobs, workers=8):
    """Dec 16 (Peter: "When things are slow fix it"): the exact-entry lookups are independent API reads, one per
    (event, side, time) - run them 8 at a time, each once (the 2-day / 3-day / any tags often share an entry time).
    A lookup whose reads failed after every retry is counted apart from 'no trade', never merged into it."""
    import research_kalshi_season as KS
    from concurrent.futures import ThreadPoolExecutor
    todo = [j for j in dict.fromkeys(jobs) if j not in _H11_CACHE]
    print(f"H11 exact entry: {len(todo)} distinct lookups, {workers} at a time", flush=True)

    def one(j):
        key, side, t0, e = j[0], j[1], j[2], EVREF[j[0]]
        f0 = getattr(KS._TL, "n", 0)
        p = h11_entry(e, side, t0)
        return j, p, getattr(KS._TL, "n", 0) > f0
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        for j, p, failed in ex.map(one, todo):
            _H11_CACHE[j] = (p, failed)
            done += 1
            if done % 250 == 0:
                print(f"  H11 lookups {done}/{len(todo)}", flush=True)


EVREF = {}


def h11_entry(e, side, t0):
    """First executable price for our side at or after t0: a taker BUY of YES on our team's moneyline market (the ask it
    lifted), else a taker BUY of NO on the other team's market (its no price). None if nothing traded within 2h."""
    import research_kalshi_season as KS
    end = min(e["start"], t0 + 7200) if e.get("start") else t0 + 7200
    if end <= t0:
        return None
    best = None
    for m in e["mk"]:
        if m["kind"] != "moneyline":
            continue
        i = LM.team_side(m.get("label") or "", e["teams"], None if m.get("lg") != "TENNIS" else "TENNIS") if e.get("teams") else None
        if i is None:
            continue
        want = "yes" if i == side else "no"
        # Dec 16 (speed): nested windows from t0 (10 min, 1 h, then the full 2 h). The earliest qualifying trade of the
        # full window is in the first window that holds any, so the answer is unchanged; busy markets no longer page
        # through two hours of trades for a print that came in the first minutes.
        for w_end in sorted({min(end, t0 + 600), min(end, t0 + 3600), end}):
            mb = None
            for path in ("/markets/trades", "/historical/trades"):
                got = False
                for x in KS.paged(path, "trades", ticker=m["t"], limit=1000, min_ts=int(t0), max_ts=int(w_end)):
                    got = True
                    ts = KS.iso(x.get("created_time"))
                    if ts is None or ts < t0 or ts >= w_end or x.get("taker_side") != want:
                        continue
                    p = KS.px(x, want)
                    if p is not None and (mb is None or ts < mb[0]):
                        mb = (ts, p)
                if got:
                    break
            if mb is not None:
                if best is None or mb[0] < best[0]:
                    best = mb
                break
    return None if best is None else best[1]


def mode_h11():
    cl, bk = r2()
    ev = selections(load_markets(cl, bk), load_starts(cl, bk))
    snap_index(cl, bk, sorted(set(SPORT.values())))
    h11(ev, cl, bk)
    print(f"H11 exact pricing: {H11_STATS}")


def h11_hits(ks):
    """[(tag, burst time)] for one selection's qualifying bursts: the first burst of the day that completes 2 / 3
    consecutive qualifying ET days, and of the 3rd qualifying day (any). Unchanged rule, factored out Dec 16."""
    days = {}
    for k in sorted(ks):
        days.setdefault(datetime.fromtimestamp(k, timezone.utc).astimezone(LM.ET).date(), k)
    ds = sorted(days)
    out = []
    for need, consec, tag in ((2, True, "2 days in a row"), (3, True, "3 days in a row"), (3, False, "3+ days (any)")):
        for i in range(len(ds)):
            if consec:
                if i >= need - 1 and all((ds[i - j] - ds[i - j - 1]).days == 1 for j in range(need - 1)):
                    out.append((tag, days[ds[i]]))
                    break
            elif i >= need - 1:
                out.append((tag, days[ds[i]]))
                break
    return out


def h11(ev, cl, bk):
    """AMENDMENT 2 (Peter, Dec 15 21:37 ET, registered before any analysis output was read): "Money that appears top 1/3
    3 days in a row, tennis and all leagues". Executed Kalshi money; a qualifying day = an ET day with at least one 15-min
    burst at/above the rolling 2/3 rank of EARLIER bursts in the same league+market family (>= 200 earlier). Bet at the
    first qualifying burst of the 3rd CONSECUTIVE qualifying day (also reported: 2 in a row; 3+ days not consecutive),
    moneyline only, at Kalshi's own traded price after the taker fee, -150 or longer; graded on Kalshi's settlement;
    econ CLV vs Pinnacle's same-market close where a close snapshot exists. Tennis uses a conservative cutoff
    (market expiry - 8h) because no match start exists - labelled."""
    stream = []
    for key, e in ev.items():
        for s, bs in (e.get("sels") or {}).items():
            if not s.startswith("ML"):
                continue
            for k, d in bs.items():
                if d > 0:
                    stream.append((k, key, s, d))
    stream.sort(key=lambda x: x[0])
    hist, qual = {}, {}
    for k, key, s, d in stream:
        h = hist.setdefault(key[1], [])
        if len(h) >= MIN_HIST and bisect.bisect_right(h, d) / len(h) >= 2 / 3:
            qual.setdefault((key, s), []).append(k)
        bisect.insort(h, d)
    rows = []
    if os.environ.get("MODE") == "h11":
        jobs = []
        for (key, s), ks in qual.items():
            EVREF[key] = ev[key]
            jobs += [(key, int(s[2]), k + BUCKET + 60) for _tag, k in h11_hits(ks)]
        h11_prefetch(jobs)
    for (key, s), ks in qual.items():
        e = ev[key]
        side = int(s[2])
        for tag, k in h11_hits(ks):
            if os.environ.get("MODE") == "h11":
                # Dec 16 (Peter): exact trade prices and timestamps. The 15-min bucket's LAST print can be a sweep's
                # extreme, so the entry is the first REAL taker-buy of our side after the burst bucket closes + 60s
                # (within 2h, before the start): YES lifted on our team's market, or NO lifted on the other team's.
                j = (key, side, k + BUCKET + 60)
                if j not in _H11_CACHE:
                    EVREF[key] = e
                    h11_prefetch([j], workers=1)
                lp, failed = _H11_CACHE[j]
                H11_STATS["hits"] += 1
                H11_STATS["priced" if lp is not None else ("read_failed" if failed else "no_trade")] += 1
            else:
                kp = e.get("kpx") or {}
                lp = kp.get((s, k))
                if lp is None and kp.get((f"ML{1 - side}", k)) is not None:
                    lp = 1 - kp[(f"ML{1 - side}", k)]
            if lp is None or not (0.02 < lp < 0.98):
                continue
            dec = after_fee(1 / lp, "kalshi")
            if dec is None or dec < ML_MIN_DEC:
                continue
            res = (e.get("ml_res") or {}).get(side)
            clv = None
            if key[1] in SPORT and not e.get("tennis_cutoff"):
                xc, names = match_at(cl, bk, SPORT[key[1]], int((e["start"] - 300) // 600 * 600), e, key[1])
                if xc:
                    cf = fair(xc, "h2h", names[side], None)
                    clv = dec * cf - 1 if cf else None
            rows.append({"per": key[0], "lg": key[1], "tag": tag, "t": k + BUCKET, "game": f"{key[0]}|{key[2]}",
                         "sel": s, "dec": dec, "res": res, "clv": clv})
    print("\nH11 (AMENDMENT 2) MONEY IN ITS LEAGUE'S TOP THIRD ON CONSECUTIVE DAYS - Kalshi moneyline, Kalshi price after fee, -150 or longer"
          + (" - EXACT: first real taker-buy of our side >= 60s after the burst" if os.environ.get("MODE") == "h11" else ""))
    for tag in ("2 days in a row", "3 days in a row", "3+ days (any)"):
        for lg in ("NFL", "NCAAF", "NBA", "NHL", "NCAAB", "TENNIS"):
            for per, lab in (("DISC", "2025-26"), ("VAL", "2026 validation")):
                rs = [r for r in rows if r["tag"] == tag and r["lg"] == lg and r["per"] == per]
                if rs:
                    print("   " + card(rs, f"{tag:16s} {lg:6s} {lab}{' (tennis: expiry-8h cutoff)' if lg == 'TENNIS' else ''}", 36))


ROT_REBAL = (1, 2, 4)                                                  # re-pick every 1 week, 2 weeks, ~1 month
ROT_LOOK = (("wk", 4), ("wk", 8), ("wk", 12), ("g", 25), ("g", 50))    # rolling weeks, or rolling distinct games
ROT_SEL = ("ROI", "ROI+CLV")                                           # ROI > 0; or ROI > 0 AND econ CLV > 0 (>= 10 measured)
ROT_MIN_GAMES = 20
GAME_H = {"NFL": 4.0, "NCAAF": 4.5, "NBA": 3.0, "NCAAB": 3.0, "NHL": 3.5, "TENNIS": 4.0}


def known_t(r):
    """Dec 16 (Peter, audit item 3): a bet's result is known after its GAME ends - bet time + lead to start + game
    length + 1h - never a fixed 6h after placement (a bet 3 days early is not graded 6h later)."""
    # Dec 16 (Peter: actual settlement where available, no estimated game lengths): known_time.py
    import known_time as KT
    start = (r["t"] + max(0.0, float(r["lead_h"])) * 3600) if r.get("lead_h") is not None else None
    return KT.known_epoch(r.get("settled"), start, r.get("lg"))


def rotation(rows, cells):
    """Registration research/REGISTRATION_2026-12-16_rotation.md (frozen before any result). The test is of the
    RE-PICKING METHOD. Every re-pick uses only bets graded before it; picked rules are played blind until the next
    re-pick; a period may pick nothing; one bet per game + market + side however many picked rules hold it. Design
    chosen on 2025-26 ROI alone; PASS only if the same design is positive on 2026 (read once)."""
    import bisect as _b
    g = sorted([dict(r, wk=int(r["t"] // 604800)) for r in rows if U(r) is not None], key=lambda r: r["t"])
    byname = {}
    for name, f in cells.items():
        rs = first_per([r for r in g if f(r)], lambda r: name)
        if rs:
            byname[name] = sorted(rs, key=known_t)                      # ordered by when each result became known
    known = {n: [known_t(r) for r in rs] for n, rs in byname.items()}
    tl = {n: [r["t"] for r in rs] for n, rs in byname.items()}
    ids = {n: {id(r) for r in rs} for n, rs in byname.items()}
    weeks = sorted({r["wk"] for r in g})
    print(f"\nROTATION: {len(cells)} rules, {len(byname)} with graded bets, {len(weeks)} active weeks, "
          f"{len(ROT_REBAL) * len(ROT_LOOK) * len(ROT_SEL)} designs")
    roi = lambda rs: sum(U(r) for r in rs) / len(rs) if rs else float("nan")

    def window(name, cut, look):
        """Bets of a rule known before `cut`, inside the lookback."""
        end = _b.bisect_left(known[name], cut)
        if look[0] == "wk":
            lo = weeks[max(0, _b.bisect_left(weeks, int(cut // 604800)) - look[1])]
            return byname[name][_b.bisect_left(known[name], lo * 604800):end]     # known inside the lookback
        out, gm = [], []
        for r in reversed(byname[name][:end]):
            if r["game"] not in gm:
                if len(gm) >= look[1]:
                    break
                gm.append(r["game"])
            out.append(r)
        return out

    def eligible(name, cut, look, sel):
        w = window(name, cut, look)
        if len({r["game"] for r in w}) < (ROT_MIN_GAMES if look[0] == "wk" else look[1]) or roi(w) <= 0:
            return False
        if sel == "ROI+CLV":
            c = [r["clv"] for r in w if r.get("clv") is not None]
            return len(c) >= 10 and sum(c) / len(c) > 0
        return True

    def run(rb, look, sel, early_exit=False):
        played, seen, prev, turn, npk, now = [], set(), set(), [], [], []
        for i in range(1, len(weeks), rb):
            cut = weeks[i] * 604800
            picks = {n for n in byname if eligible(n, cut, look, sel)}
            npk.append(len(picks))
            if prev or picks:
                turn.append(len(picks ^ prev) / max(1, len(picks | prev)))
            prev = picks
            if i + rb >= len(weeks):
                now = sorted(picks)
            nxt = set(weeks[i:i + rb])
            cand = sorted((r for n in picks for r in byname[n] if r["wk"] in nxt), key=lambda r: r["t"])
            for r in cand:
                k = (r["game"], r["mk"], r.get("side"), r["sel"])
                if k in seen:
                    continue
                if early_exit:                       # daily deterioration check: rule's last 25 games known before this bet
                    names = [n for n in picks if id(r) in ids[n]]
                    if all(roi(window(n, r["t"], ("g", 25))) < 0 for n in names):
                        continue
                seen.add(k)
                played.append(r)
        return played, now, (sum(npk) / max(1, len(npk))), (sum(turn) / max(1, len(turn)))

    if os.environ.get("MODE") == "hybrid":
        return hybrid(byname, known, weeks, roi, window)
    results = []
    for rb in ROT_REBAL:
        for look in ROT_LOOK:
            for sel in ROT_SEL:
                pl, now, avg_pk, to = run(rb, look, sel)
                d_ = [r for r in pl if r["per"] == "DISC"]
                v_ = [r for r in pl if r["per"] == "VAL"]
                results.append((rb, look, sel, d_, v_, now, avg_pk, to))
                print(f"  every {rb}w | look {look[1]:>2}{'wk' if look[0] == 'wk' else 'g '} | {sel:7s} | 2025-26 n {len(d_):>5} ROI {100 * roi(d_):+6.1f}% | "
                      f"2026 n {len(v_):>5} ROI {100 * roi(v_):+6.1f}% | avg rules picked {avg_pk:5.1f} | turnover {100 * to:3.0f}%", flush=True)
    K = len(results)
    best = max(results, key=lambda x: roi(x[3]) if x[3] else -9)
    rb, look, sel, d_, v_, now, avg_pk, to = best
    lab = f"every {rb}w, lookback {look[1]} {'weeks' if look[0] == 'wk' else 'games'}, {sel}"
    print(f"\nCHOSEN ON 2025-26 ALONE: {lab}")
    print("  " + card(d_, "2025-26 (selection season)", K))
    print("  " + card(v_, "2026 (validation, read once)", 1))
    print(f"  VERDICT: {'PASS - positive on 2026' if v_ and sum(U(r) for r in v_) > 0 else 'FAIL - not positive on 2026'}")
    for lg in ("NFL", "NCAAF", "NBA", "NHL", "NCAAB"):
        print("    " + card([r for r in v_ if r["lg"] == lg], f"2026 {lg}", 1))
    pl, _, _, _ = run(rb, look, sel, early_exit=True)
    print("  EARLY EXIT (tested separately, same design + drop a rule the day its last 25 games turn negative):")
    print("    " + card([r for r in pl if r["per"] == "DISC"], "2025-26", 1))
    print("    " + card([r for r in pl if r["per"] == "VAL"], "2026", 1))
    # baselines
    static, allon, seen1, seen2 = [], [], set(), set()
    for n, rs in byname.items():
        d = [r for r in rs if r["per"] == "DISC"]
        h = len(d) // 2
        keep = len({r["game"] for r in d}) >= 40 and roi(d) > 0 and roi(d[:h]) > 0 and roi(d[h:]) > 0
        for r in rs:
            if r["per"] != "VAL":
                continue
            k = (r["game"], r["mk"], r.get("side"), r["sel"])
            if keep and k not in seen1:
                seen1.add(k)
                static.append(r)
            if k not in seen2:
                seen2.add(k)
                allon.append(r)
    print("  BASELINES on 2026:")
    print("    " + card(static, "KEEP SAME RULES (positive all 2025-26, both halves)", 1))
    print("    " + card(allon, "EVERY RULE ALWAYS ON", 1))
    print(f"  Rules the chosen design would play TODAY ({len(now)}): " + ("; ".join(now[:40]) if now else "none qualify"))
    hybrid(byname, known, weeks, roi, window)


def hybrid(byname, known, weeks, roi, window):
    """Peter's HYBRID (Dec 16 09:54-09:57 ET), registered before it ran, kept separate from the 30-design result.
    Re-pick every Monday (weekly). Eligible: >= 50 distinct games known inside the last 12 CALENDAR weeks, and ROI > 0
    over its last 50 of them. A rule with < 50 games in 12 weeks is ineligible (still tracked on paper). Daily
    monitoring: a picked rule's bet is skipped the day its last 25 known games are negative. One bet per game+market+side."""
    import bisect as _b
    ids = {n: {id(r) for r in rs} for n, rs in byname.items()}

    def last_games(name, cut, n, max_age):
        out, gm = [], []
        for r in reversed(byname[name][:_b.bisect_left(known[name], cut)]):
            if r["t"] < cut - max_age:
                break
            if r["game"] not in gm:
                if len(gm) >= n:
                    break
                gm.append(r["game"])
            out.append(r)
        return out, len(gm)
    played, seen, npk, now, eligible_n = [], set(), [], [], []
    for i in range(1, len(weeks)):
        cut = weeks[i] * 604800 + 4 * 86400                  # epoch weeks start Thursday; Monday 00:00 UTC = +4 days
        picks, elig = set(), 0
        for n in byname:
            w, ng = last_games(n, cut, 50, 12 * 604800)
            if ng >= 50:
                elig += 1
                if roi(w) > 0:
                    picks.add(n)
        npk.append(len(picks))
        eligible_n.append(elig)
        if i == len(weeks) - 1:
            now = sorted(picks)
        cand = sorted((r for n in picks for r in byname[n] if cut <= r["t"] < cut + 604800), key=lambda r: r["t"])
        for r in cand:
            k = (r["game"], r["mk"], r.get("side"), r["sel"])
            if k in seen:
                continue
            names = [n for n in picks if id(r) in ids[n]]
            if all(roi(last_games(n, r["t"], 25, 10 ** 12)[0]) < 0 for n in names):
                continue
            seen.add(k)
            played.append(r)
    print("\nHYBRID (Peter): Monday re-pick, last 50 games inside 12 weeks, ROI > 0, daily 25-game deterioration exit")
    print(f"  avg rules eligible {sum(eligible_n) / max(1, len(eligible_n)):.1f}, avg picked {sum(npk) / max(1, len(npk)):.1f}")
    print("  " + card([r for r in played if r["per"] == "DISC"], "2025-26", 1))
    print("  " + card([r for r in played if r["per"] == "VAL"], "2026 (second look at 2026 - not clean)", 1))
    for lg in ("NFL", "NCAAF", "NBA", "NHL", "NCAAB"):
        print("    " + card([r for r in played if r["per"] == "VAL" and r["lg"] == lg], f"2026 {lg}", 1))
    print(f"  Rules the hybrid would play TODAY ({len(now)}): " + ("; ".join(now[:40]) if now else "none qualify"))


def report(rows, occ):
    prev = {}
    for r in sorted(rows, key=lambda r: r["t"]):
        k = (r["game"], r["sel"], r["tag"], r["venue"])
        r["prev_dec"] = prev.get(k)
        prev[k] = r["dec"]
    D = [r for r in rows if r["per"] == "DISC"]
    V = [r for r in rows if r["per"] == "VAL"]
    cells = {}

    def cell(name, f):
        cells[name] = f
    mkt = lambda r: {"h2h": "ML", "spreads": "SPREAD", "totals": "OVER" if r["sel"] == "OVER" else ("UNDER" if r["sel"] == "UNDER" else "TOT")}[r["mk"]]
    favdog = lambda r: "DOG" if r["dec"] >= 2.0 else "FAV"
    # Registered cells (H1, H2, H4, H5, H6, H8, size curve, timing); each cell = one bet per game/selection/venue
    for venue in ("EXCH", "HR"):
        for lg in ("NFL", "NCAAF", "NBA", "NHL", "NCAAB", "TENNIS"):
            for tag in ("SAME", "ML2SP", "SP2ML"):
                for k in (1, 2, 3, 4):
                    cell(f"H1 {venue} {lg} {tag} occurrence#{k}{'+' if k == 4 else ''}",
                         lambda r, venue=venue, lg=lg, tag=tag, k=k: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and (r["n"] == k if k < 4 else r["n"] >= 4))
                cell(f"H6 {venue} {lg} {tag} money returns at a WORSE price (2+)",
                     lambda r, venue=venue, lg=lg, tag=tag: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and r["n"] >= 2 and r.get("prev_dec") and r["dec"] < r["prev_dec"])
                for dd in (2, 3):
                    cell(f"H1 {venue} {lg} {tag} days>={dd}",
                         lambda r, venue=venue, lg=lg, tag=tag, dd=dd: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and r["days"] >= dd)
                cell(f"H7 {venue} {lg} {tag} rising money (2+, bigger than last)",
                     lambda r, venue=venue, lg=lg, tag=tag: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and r["n"] >= 2 and (r.get("prev_usd") or 1e18) < r["usd"])
                cell(f"H9 {venue} {lg} {tag} first money, NO opposing money",
                     lambda r, venue=venue, lg=lg, tag=tag: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and r["n"] == 1 and not r.get("opp"))
                for tier in TIERS:
                    cell(f"SIZE {venue} {lg} {tag} tier>={int(tier * 100)}",
                         lambda r, venue=venue, lg=lg, tag=tag, tier=tier: r["venue"] == venue and r["lg"] == lg and r["tag"] == tag and r["n"] == 1 and r["tier"] >= tier)
            if venue == "HR":
                for tag in ("SAME", "ML2SP"):
                    cell(f"H4 HR {lg} {tag} repeat(2+) + HR>=fair",
                         lambda r, lg=lg, tag=tag: r["venue"] == "HR" and r["lg"] == lg and r["tag"] == tag and r["n"] >= 2 and (r.get("hrlag") or -1) >= 0)
                    cell(f"H5 HR {lg} {tag} money -> Pinnacle confirms (<=60m) -> bet HR then if >=fair",
                         lambda r, lg=lg, tag=tag: r["venue"] == "HR" and r["lg"] == lg and r["tag"] == tag + "_PC" and (r.get("hrlag") or -1) >= 0)
                    cell(f"H9 HR {lg} {tag} repeat(2+) + HR>=fair, NO opposing money",
                         lambda r, lg=lg, tag=tag: r["venue"] == "HR" and r["lg"] == lg and r["tag"] == tag and r["n"] >= 2 and (r.get("hrlag") or -1) >= 0 and not r.get("opp"))
                    cell(f"C  HR {lg} {tag} money + HR>=fair+2%",
                         lambda r, lg=lg, tag=tag: r["venue"] == "HR" and r["lg"] == lg and r["tag"] == tag and r["n"] == 1 and (r.get("hrlag") or -1) >= 0.02)
    K = len(cells)
    if os.environ.get("MODE") in ("rotation", "hybrid"):
        return rotation(rows, cells)
    print(f"\nREGISTERED CELLS COMPUTED: {K} (Holm over all of them)")
    # Discovery + walk-forward
    weeks = sorted({int(r["t"] // 604800) for r in D})
    picked_wf, frozen = [], []
    for name, f in cells.items():
        rs = first_per([r for r in D if f(r)], lambda r: name)
        if len(rs) < 40:
            continue
        for w in weeks:
            prior = [r for r in rs if known_t(r) < w * 604800 and U(r) is not None]   # Dec 16: known before the week
            if len({r["game"] for r in prior}) >= 40 and sum(U(r) for r in prior) > 0:
                picked_wf += [dict(r, cell=name) for r in rs if int(r["t"] // 604800) == w]
        g = [r for r in rs if U(r) is not None]
        if len({r["game"] for r in g}) >= 40 and sum(U(r) for r in g) > 0:
            h = len(g) // 2
            if sum(U(r) for r in g[:h]) > 0 and sum(U(r) for r in g[h:]) > 0:
                frozen.append(name)
    print(card(picked_wf, "WALK-FORWARD (all cells, discovery, out-of-sample weeks)", K))
    print(f"\nFROZEN at end of discovery (>=40 games, positive overall and in both halves): {len(frozen)} cells")
    res = []
    for name in frozen:
        f = cells[name]
        d = first_per([r for r in D if f(r)], lambda r: name)
        v = first_per([r for r in V if f(r)], lambda r: name)
        wf = [r for r in picked_wf if r["cell"] == name]
        res.append((name, d, v, wf))
    res.sort(key=lambda z: -(sum(U(r) for r in z[2] if U(r) is not None) / max(1, sum(1 for r in z[2] if U(r) is not None))))
    for name, d, v, wf in res:
        print(f"\n### {name}")
        print("   " + card(d, "DISCOVERY 2025-26", K))
        print("   " + card(wf, "walk-forward    ", K))
        print("   " + card(v, "VALIDATION 2026 (frozen rule, read once)", K))
    # descriptive: money-size curve and lead/follow
    print("\nMONEY-SIZE CURVE (discovery, first occurrence, SAME market, exchange price): ROI by tier")
    for lg in ("NFL", "NCAAF", "NBA", "NHL", "NCAAB", "TENNIS"):
        parts = []
        for lo, hi in ((0.8, 0.9), (0.9, 0.95), (0.95, 1.01)):
            rs = [r for r in first_per([r for r in D if r["lg"] == lg and r["tag"] == "SAME" and r["venue"] == "EXCH" and r["n"] == 1], lambda r: 0) if lo <= r["tier"] < hi and U(r) is not None]
            parts.append(f"P{int(lo * 100)}-{int(min(hi, 1) * 100)}: n{len(rs)} {100 * sum(U(r) for r in rs) / max(1, len(rs)):+.1f}%")
        print(f"  {lg}: " + " | ".join(parts))
    lead = [r for r in D if r["venue"] == "HR" and r["tag"] == "SAME"]
    print(f"\nH10 LEAD/FOLLOW (discovery): Pinnacle moved toward the money within 30m: {sum(1 for r in lead if r.get('pin') == 1800)}, "
          f"30-60m: {sum(1 for r in lead if r.get('pin') == 3600)}, not within 60m: {sum(1 for r in lead if not r.get('pin'))}")


EVENTS_KEY = "research/oddsapi/events_index/{sport}.json.gz"


def mode_events():
    """Dec 15 fix: real game start times. Kalshi's stored 'start' is the market EXPIRY (about the game's end), which let
    in-game trading count as pre-game money. One Odds API historical events call per sport per day (1 credit each)."""
    import oddsapi_hist as OH
    import urllib.parse
    import urllib.request
    cl, bk = r2()
    bud = OH.Budget()
    days = []
    for a, b in (("2025-08-20", "2026-06-30"), ("2026-10-20", "2026-12-15")):
        d = datetime.fromisoformat(a)
        while d <= datetime.fromisoformat(b):
            days.append(d)
            d += timedelta(days=1)
    for sport in SPORT.values():
        key = EVENTS_KEY.format(sport=sport)
        try:
            idx = json.loads(gzip.decompress(cl.get_object(Bucket=bk, Key=key)["Body"].read()))
        except Exception:
            idx = {}
        for d in days:
            ds = d.strftime("%Y-%m-%d")
            if ds in idx:
                continue
            ok, why = bud.ok(1)
            if not ok:
                print("STOP:", why)
                break
            q = urllib.parse.urlencode({"apiKey": os.environ["ODDS_API_KEY"], "date": ds + "T10:00:00Z"})
            try:
                with urllib.request.urlopen(f"{OH.API}/historical/sports/{sport}/events?{q}", timeout=60) as r:
                    bud.spent += int(float(r.headers.get("x-requests-last") or 0))
                    body = json.loads(r.read().decode())
                idx[ds] = [[e.get("home_team"), e.get("away_team"), e.get("commence_time")] for e in body.get("data") or []]
            except Exception as e:
                idx[ds] = []
        cl.put_object(Bucket=bk, Key=key, Body=gzip.compress(json.dumps(idx).encode()))
        print(f"{sport}: {len(idx)} days indexed, {sum(len(v) for v in idx.values())} event rows")
    print(f"EVENTS DONE: credits this run {bud.spent}, account remaining {bud.remaining}")


def load_starts(cl, bk):
    out = {}
    for lg, sport in SPORT.items():
        try:
            idx = json.loads(gzip.decompress(cl.get_object(Bucket=bk, Key=EVENTS_KEY.format(sport=sport))["Body"].read()))
        except Exception:
            idx = {}
        seen = {}
        for rows in idx.values():
            for h, a, c in rows:
                if h and a and c:
                    seen[(h, a, c)] = (h, a, T(c))
        out[lg] = list(seen.values())
    print("start index:", {k: len(v) for k, v in out.items()})
    return out


def true_start(starts, lg, teams, expiry):
    """Odds API commence time for this Kalshi event: both teams match and it starts 0-8h before the market expiry."""
    best = None
    for h, a, c in starts.get(lg, []):
        if c is None or expiry is None or not (0 <= expiry - c <= 8 * 3600):
            continue
        i0, i1 = LM.team_side(teams[0], (a, h), lg), LM.team_side(teams[1], (a, h), lg)
        if i0 is not None and i1 is not None and i0 != i1:
            if best is None or c > best:
                best = c
    return best


def mode_debug():
    """Reader check (Dec 15): what start/close times do the stored markets carry vs their trade buckets?"""
    cl, bk = r2()
    for key in ("research/kalshi_season/KXNBAGAME_2026-10-22_2026-12-14.jsonl.gz",
                "research/kalshi_season/KXNBAGAME_2025-08-20_2026-06-30.jsonl.gz",
                "research/kalshi_season/KXNFLGAME_2025-09-01_2026-02-15.jsonl.gz"):
        ms = [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key=key)["Body"].read()).decode().splitlines() if l][:4]
        for m in ms:
            b = m.get("b") or []
            iso = lambda e: datetime.fromtimestamp(e, timezone.utc).strftime("%m-%d %H:%M") if e else None
            print("DEBUG", key.split("/")[-1][:30], m["t"], "| start", m.get("start"), "| close", m.get("close"),
                  "| buckets", len(b), "first", iso(b[0][0]) if b else None, "last", iso(b[-1][0]) if b else None,
                  "| title", (m.get("title") or "")[:50])


if __name__ == "__main__":
    {"snap": mode_snap, "analyze": mode_analyze, "rotation": mode_analyze, "hybrid": mode_analyze, "h11": mode_h11, "debug": mode_debug, "events": mode_events}[os.environ.get("MODE", "analyze")]()
