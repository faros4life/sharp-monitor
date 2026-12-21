"""Dec 14 (Peter: "Let's fix this" / "Make sure we add the backup to odds screen").

The Odds API returned ZERO Pinnacle lines on every sport from ~7:40 AM ET Dec 14 (pin-probe, both
bookmakers=pinnacle and regions=eu). BM1 and 12K are defined on Pinnacle, so they stopped.

Backup: the SAME book, Pinnacle, read from OddsPapi's delayed feed "pinnacle+30" on the FREE
/historical-odds endpoint (our plan is refused "pinnacle" real time - RESTRICTED_ACCESS). Probe at
8:45 AM ET: MNF, NHL and NBA fixtures each carried thousands of ticks, newest 2-3 minutes old.

Used ONLY when the main feed has no Pinnacle on a game. Returns an Odds-API-shaped bookmaker entry
(key "pinnacle") so every existing reader works unchanged. Never raises: None means no backup.
Logs counts only.
"""
import collections
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.oddspapi.io/v4"
BOOK = "pinnacle+30"
FX_FILE = "oddspapi/fixtures.json"
MK_FILE = "clv/markets.json"
SPORT_ID = {"NFL": 14, "NCAAF": 14, "NHL": 15, "NBA": 11}
LEAGUES = set(SPORT_ID)
FRESH_MIN = 20          # Dec 14 (stale-feed guard): a line with no tick in 20 min is NOT served - a frozen feed must read as missing, never as a live price
CACHE_S = 45            # one fetch per fixture per 45 s, however many readers ask
STATS = collections.Counter()
LAST_ERR = [None]
_cache = {}
_fx = None
_mk = None
_last_call = [0.0]
# Dec 14 1:10 PM (FEED_GAP): with Pinnacle down everywhere, the odds screen asked the backup for every game on every
# monitor pass at ~1 call / 3 s and the sharp-monitor run grew from ~5 to ~10 min. The backup must never slow the feed:
BUDGET_S = float(os.environ.get("PIN_BACKUP_BUDGET_S") or 20)   # total seconds per process spent fetching
_spent = [0.0]
_frozen = [False]      # set when a fetched fixture has NO fresh tick: the backup itself is down -> stop for this process


def _key():
    return (os.environ.get("ODDSPAPI_KEY") or "").strip()


def _t(v):
    if v is None:
        return None
    try:
        x = float(v)
        return datetime.fromtimestamp(x / 1000 if x > 1e11 else x, timezone.utc)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except Exception:
            return None


def _num(v):
    try:
        x = float(v)
        return x if x > 1.0 else None
    except (TypeError, ValueError):
        return None


def _toks(s, lg):
    try:
        import liquidity_monitor as lm
        return lm.toks(str(s or ""), lg)
    except Exception:
        return {w for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(w) > 2}


def _load():
    global _fx, _mk
    if _fx is None:
        try:
            _fx = json.load(open(FX_FILE)).get("fixtures") or {}
        except Exception:
            _fx = {}
    if _mk is None:
        try:
            _mk = json.load(open(MK_FILE)).get("m") or {}
        except Exception:
            _mk = {}


def fixture(lg, home, away, start):
    """(fixture id, participant-1 name, participant-2 name) for exactly one matching game, else None."""
    _load()
    st = _t(start)
    if not st:
        return None
    th, ta = _toks(home, lg), _toks(away, lg)
    hits = []
    for fid, f in _fx.items():
        if f.get("lg") != lg:
            continue
        fs = _t(f.get("start"))
        if not fs or abs((fs - st).total_seconds()) > 3 * 3600:
            continue
        a, b = _toks(f.get("n1") or f.get("p1"), lg), _toks(f.get("n2") or f.get("p2"), lg)
        if (th & a and ta & b) or (th & b and ta & a):
            hits.append((fid, f.get("n1"), f.get("n2")))
    return hits[0] if len(hits) == 1 else None


def fetch(fid):
    """OddsPapi markets dict for one fixture (pinnacle+30), cached CACHE_S. None on any failure."""
    c = _cache.get(fid)
    if c and time.time() - c[0] < CACHE_S:
        return c[1]
    if _frozen[0] or _spent[0] >= BUDGET_S:
        STATS["skipped (budget/frozen)"] += 1
        return None
    if not _key():
        STATS["no key"] += 1
        return None
    q = urllib.parse.urlencode({"fixtureId": fid, "bookmakers": BOOK, "apiKey": _key()})
    req = urllib.request.Request(f"{BASE}/historical-odds?{q}",
                                 headers={"Accept": "application/json", "User-Agent": "sharp-monitor-clv"})
    t0 = time.time()
    try:
        return _fetch(fid, req)
    finally:
        _spent[0] += time.time() - t0


def _fetch(fid, req):
    for attempt in range(2):
        gap = 3.2 - (time.time() - _last_call[0])      # the endpoint rate-limits at ~1 call / 3 s
        if gap > 0:
            time.sleep(gap)
        _last_call[0] = time.time()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode())
            m = ((((d or {}).get("bookmakers") or {}).get(BOOK) or {}).get("markets")) or {}
            _cache[fid] = (time.time(), m)
            STATS["fetched"] += 1
            return m
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode()[:300]
            except Exception:
                pass
            if e.code == 429 and attempt < 1:
                w = re.search(r"wait ([0-9.]+)", body)
                time.sleep(min(4.0, float(w.group(1)) + 0.5 if w else 3.0))
                continue
            STATS[f"http {e.code}"] += 1
            LAST_ERR[0] = f"http {e.code}: {body[:160]}"   # provider's own error text, for the log
            return None
        except Exception as e:
            STATS[type(e).__name__] += 1
            return None
    return None


def _last(ticks, now):
    best = None
    for t in ticks or []:
        ct = _t(t.get("createdAt"))
        if ct and ct <= now and (best is None or ct > best[0]):
            best = (ct, t)
    return best


def _two(m, now):
    """{outcome label: (decimal, tick time, limit)} - last tick per outcome, fresh and priced only."""
    out = {}
    for oid, o in (m.get("outcomes") or {}).items():
        lt = _last((o.get("players") or {}).get("0"), now)
        if not lt or (now - lt[0]).total_seconds() / 60 > FRESH_MIN:
            continue
        px = _num(lt[1].get("price"))
        if px:
            out[oid] = (px, lt[0], _num(lt[1].get("limit")) or 0.0)
    return out


def _am(dec):
    return int(round((dec - 1) * 100)) if dec >= 2 else int(round(-100 / (dec - 1)))


def bookmaker(lg, home, away, start, fmt="decimal", alts=False, now=None):
    """Odds-API-shaped {"key": "pinnacle", ...} built from OddsPapi pinnacle+30, or None.
    markets: h2h, spreads (main), totals (main) and, with alts=True, alternate_totals (every fresh total)."""
    try:
        if lg not in LEAGUES:
            return None
        now = now or datetime.now(timezone.utc)
        fx = fixture(lg, home, away, start)
        if not fx:
            STATS["no fixture"] += 1
            return None
        fid, n1, n2 = fx
        pm = fetch(fid)
        if not pm:
            return None
        sid = SPORT_ID[lg]
        t1_home = bool(_toks(n1, lg) & _toks(home, lg))
        team = {"1": home if t1_home else away, "2": away if t1_home else home}
        px = (lambda d: round(d, 4)) if fmt == "decimal" else _am
        tot, spr, ml, newest = [], [], None, None
        for mid, m in pm.items():
            meta = _mk.get(str(mid))
            if not meta or meta[0] != sid:
                continue
            typ, hcap, outs = meta[1], float(meta[2] or 0), meta[3]
            two = _two(m, now)
            lab = {outs.get(k): v for k, v in two.items() if outs.get(k)}
            if typ == "totals" and "Over" in lab and "Under" in lab:
                tot.append((hcap, lab["Over"], lab["Under"]))
            elif typ == "spreads" and "1" in lab and "2" in lab:
                spr.append((hcap, lab["1"], lab["2"]))
            elif typ == "moneyline" and "1" in lab and "2" in lab:
                ml = (lab["1"], lab["2"])
            for v in lab.values():
                newest = v[1] if newest is None or v[1] > newest else newest

        def main(c):   # Pinnacle's main line carries its biggest limit; ties: the most even price
            return max(c, key=lambda x: (min(x[1][2], x[2][2]), -abs(1 / x[1][0] - 1 / x[2][0])))
        mkts = []
        lu = lambda a, b: max(a[1], b[1]).strftime("%Y-%m-%dT%H:%M:%SZ")
        if ml:
            mkts.append({"key": "h2h", "last_update": lu(*ml), "outcomes": [
                {"name": team["1"], "price": px(ml[0][0])}, {"name": team["2"], "price": px(ml[1][0])}]})
        if spr:
            h, a, b = main(spr)
            mkts.append({"key": "spreads", "last_update": lu(a, b), "outcomes": [
                {"name": team["1"], "price": px(a[0]), "point": h}, {"name": team["2"], "price": px(b[0]), "point": -h}]})
        if tot:
            h, o, u = main(tot)
            mkts.append({"key": "totals", "last_update": lu(o, u), "outcomes": [
                {"name": "Over", "price": px(o[0]), "point": h}, {"name": "Under", "price": px(u[0]), "point": h}]})
            if alts:
                mkts.append({"key": "alternate_totals", "last_update": newest.strftime("%Y-%m-%dT%H:%M:%SZ"),
                             "outcomes": [x for h2, o2, u2 in sorted(tot) if h2 != h for x in (
                                 {"name": "Over", "price": px(o2[0]), "point": h2},
                                 {"name": "Under", "price": px(u2[0]), "point": h2})]})
        if not mkts:
            STATS["no fresh lines"] += 1
            if newest is None:
                _frozen[0] = True      # nothing fresh on a whole fixture: treat the backup as down for this run
            return None
        STATS["served"] += 1
        return {"key": "pinnacle", "title": "Pinnacle (backup: OddsPapi +30)", "backup": True,
                "last_update": newest.strftime("%Y-%m-%dT%H:%M:%SZ"), "markets": mkts}
    except Exception as e:      # a backup must never break the reader
        STATS[f"error {type(e).__name__}"] += 1
        return None


def fill(event, lg, fmt="decimal", alts=False, now=None):
    """Append the backup to an Odds-API event in place when it has no Pinnacle. True when added."""
    if not isinstance(event, dict) or any(b.get("key") == "pinnacle" for b in event.get("bookmakers") or []):
        return False
    bk = bookmaker(lg, event.get("home_team"), event.get("away_team"), event.get("commence_time"), fmt=fmt, alts=alts, now=now)
    if bk:
        event.setdefault("bookmakers", []).append(bk)
        return True
    return False


def summary():
    return ", ".join(f"{k} {v}" for k, v in sorted(STATS.items())) or "not used"
