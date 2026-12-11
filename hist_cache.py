#!/usr/bin/env python3
"""
SHARED ODDSPAPI HISTORY CACHE (Nov 2, 2026; Peter yes 15:11 ET). Each FINISHED game's /historical-odds data is downloaded
once per bookmaker, gzip-compressed, and kept in hcache/ - restored and saved by each workflow through GitHub's Actions
cache (private to this repo's workflows; never committed, so OddsPapi data is not republished). Every test reads from it,
so re-runs and new variants take minutes instead of re-downloading at ~8 s per call.

A game counts as finished 4 h after its listed start; before that, history is fetched fresh and not stored (prices are
still moving). A bookmaker with no data for a finished game is stored as empty, so it is not asked again.
"""
import gzip
import json
import os
from datetime import datetime, timedelta, timezone

import clv_ledger as cl

DIR = os.environ.get("HCACHE_DIR", "") or "hcache"
FINAL_AFTER = timedelta(hours=4)
STATS = {"hit": 0, "miss": 0}
# Nov 3 21:00 (Peter: "if needed build tonight and run so we have the data in the morning"). OddsPapi staff: a paid plan
# may stop returning history for books it did not buy (our exchanges). Two guards:
# 1) An EMPTY exchange answer under the paid key is stored as {"_empty_by": "paid"} - never as a final "no data" - so it is
#    asked again once a free-account key exists (secret ODDSPAPI_FREE_KEY, never in a file or log).
# 2) With ODDSPAPI_FREE_KEY set, exchange books are fetched with that key (its own rate limit), Pinnacle / Hard Rock with
#    the paid key. BOOK_STATS counts, per book, answers with markets vs empty (counts only), so coverage is visible.
FREE_KEY = (os.environ.get("ODDSPAPI_FREE_KEY") or "").strip()
# Dec 3 (Peter: a second free key is coming): when ODDSPAPI_FREE_KEY2 is set, the exchange groups alternate between the
# two free keys, each on its own thread and its own rate limit. Unset = exactly the old behaviour.
FREE_KEY2 = (os.environ.get("ODDSPAPI_FREE_KEY2") or "").strip()
EXCH_BOOKS = {"novig.us", "prophetx", "kalshi", "polymarket.us"}
BOOK_STATS = {}
# Nov 4 9:37 (Wenzel, OddsPapi): on v4 the paid plan's Pinnacle is "Pinnacle +30 sec", slug "pinnacle+30" - asking for
# "pinnacle" is what gave the 403. Probe (run 41852138523): the paid key returns Pinnacle (as pinnacle+30) and Hard Rock
# history. Peter 10:02 "let the run save then change": Pinnacle + Hard Rock go on the PAID key, the exchanges on the FREE
# key, and the two keys' calls run side by side (each key keeps its own OddsPapi cooldown). Stored under the plain book
# name. History stays free on both keys. HIST_PAID=off returns to all-on-the-free-key.
PAID_SLUG = {"pinnacle": "pinnacle+30"}
PAID_BOOKS = ("pinnacle", "hardrockbet")
PAID_HIST = (os.environ.get("HIST_PAID") or "on").strip().lower() == "on" and bool(cl.KEY)


# Nov 6 (Peter yes 5:18 AM): store ONLY the markets every test reads - the full-game moneyline / spread / total market ids in
# clv/markets.json (every handicap line, every tick, every book). All cache readers go through that same map
# (cl.load_markets), so nothing they use is dropped; halves, quarters, props and the rest are. Keeps the cache inside
# GitHub's 10 GB with all leagues + NCAAB Top 100. No markets file -> nothing is trimmed (fail safe, keeps everything).
def _keep_ids():
    try:
        return set(json.load(open(os.path.join("clv", "markets.json")))["m"])
    except Exception:
        return None


KEEP = _keep_ids()


# Dec 4: the fair-value replay's own cache reached 9.2 GB for ~1,300 games and GitHub's 10 GB repo limit evicted it,
# losing every download. With HCACHE_THIN_S set (the replay only), each price series keeps one tick per THIN_S seconds
# (the LAST tick in each bucket, so the price standing at any moment is unchanged at that resolution) plus the final
# tick. Unset = exactly the old behaviour for every other job sharing this module.
THIN_S = int(os.environ.get("HCACHE_THIN_S", "") or "0")


# Dec 11: READ-time thinning for jobs that only need minute-level prices (Model Lab). Each cached file is thinned to
# one tick per THIN_READ_S seconds right after it is read, so a game's peak memory is one book, not all of them at full
# tick resolution (three Model Lab runners died of it). Off unless set; files on disk are never changed by it.
THIN_READ_S = int(os.environ.get("HCACHE_THIN_READ_S", "") or "0")


def _thin_ticks(ticks, step=None):
    step = step or THIN_S
    if not step or not isinstance(ticks, list) or len(ticks) < 3:
        return ticks
    out, last_b = [], None
    for t in ticks:
        ts = str((t or {}).get("createdAt") or "")[:19]
        try:
            b = int(datetime.fromisoformat(ts).timestamp()) // step
        except Exception:
            out.append(t)
            continue
        if out and b == last_b:
            out[-1] = t          # keep the LAST tick in the bucket
        else:
            out.append(t)
        last_b = b
    return out


KEEP_MIDS = None   # Dec 11: a caller that needs only some markets (a set of market ids as strings) reads only those


def _read_thin(p):
    """Dec 11: STREAM a stored book file, one market at a time, thinning each as it arrives - peak memory is one market,
    not the whole file (Model Lab runners kept dying loading full-tick NFL/NBA files). Needs ijson; returns None to
    fall back to a plain load when it is missing or the file has an unexpected shape. Top-level keys other than
    'markets' are kept only when they are scalars (the flags this module writes: _trim, _thin, _empty_by)."""
    try:
        import ijson
    except ImportError:
        return None
    try:
        out = {"markets": {}}
        with gzip.open(p, "rb") as fh:
            for mid, mk in ijson.kvitems(fh, "markets", use_float=True):
                if KEEP_MIDS is not None and str(mid) not in KEEP_MIDS:
                    continue
                out["markets"][mid] = _thin_markets({mid: mk}, THIN_READ_S)[mid]
        # Dec 11 (speed): the flags are read with one C-level scan per flag. The old second pass handed EVERY token of
        # the file to Python (ijson.parse) - minutes per full-tick NFL file, which is what kept research runs crawling.
        for k in ("_empty_by", "_trim", "_thin"):
            with gzip.open(p, "rb") as fh:
                v = next(iter(ijson.items(fh, k, use_float=True)), None)
            if v is not None and not isinstance(v, (dict, list)):
                out[k] = v
        return out
    except Exception:
        return None


def _thin_markets(markets, step=None):
    for m in (markets or {}).values():
        for o in ((m or {}).get("outcomes") or {}).values():
            pl = (o or {}).get("players") or {}
            for k in list(pl):
                pl[k] = _thin_ticks(pl[k], step)
    return markets


def trim(bm):
    """A book's history with only the tested markets kept; marked _trim so a shrink pass skips it."""
    if not KEEP or not isinstance(bm, dict) or not isinstance(bm.get("markets"), dict):
        return bm
    out = dict(bm)
    out["markets"] = {k: v for k, v in bm["markets"].items() if str(k) in KEEP}
    if THIN_S:
        _thin_markets(out["markets"])
        out["_thin"] = THIN_S
    out["_trim"] = 1
    return out


def shrink_file(p):
    """Rewrite one cached file trimmed (older, untrimmed downloads). Returns bytes saved, or None if skipped (already
    trimmed, empty or unreadable)."""
    try:
        before = os.path.getsize(p)
        with gzip.open(p, "rt") as fh:
            d = json.load(fh)
        if not isinstance(d, dict) or d.get("_trim") or not isinstance(d.get("markets"), dict) or not KEEP:
            return None
        tmp = p + ".tmp"
        with gzip.open(tmp, "wt") as fh:
            json.dump(trim(d), fh, separators=(",", ":"))
        os.replace(tmp, p)
        return max(0, before - os.path.getsize(p))
    except Exception:
        return None


def _paid_empty(d):
    return isinstance(d, dict) and d.get("_empty_by") == "paid"


# Dec 7 (frstore.py): a download run no longer unpacks the whole history - it gets the list of files already in
# permanent storage (HCACHE_REMOTE_LIST, one name per line) and treats those as present. Unset = the old behaviour.
_REMOTE = {"set": None}


def remote():
    if _REMOTE["set"] is None:
        f = os.environ.get("HCACHE_REMOTE_LIST", "")
        try:
            _REMOTE["set"] = set(open(f).read().split()) if f else set()
        except Exception:
            _REMOTE["set"] = set()
    return _REMOTE["set"]


def have(fid, book):
    """True when the cache holds a final answer for this game x book (a paid-key empty exchange answer is not final
    once a free key is available)."""
    p = _path(fid, book)
    if not os.path.exists(p) and os.path.basename(p) in remote():
        return True          # stored permanently (paid-empty answers are never on the list, so they re-fetch)
    if not os.path.exists(p):
        return False
    if FREE_KEY and book in EXCH_BOOKS:
        try:
            with gzip.open(p, "rt") as fh:
                return not _paid_empty(json.load(fh))
        except Exception:
            return False
    return True


def _path(fid, book):
    return os.path.join(DIR, f"{fid}__{book}.json.gz")


def get_hist(fid, books, start=None):
    """{'bookmakers': {book: {...}}} for the requested books, or the API's error dict ({'_error': ...})."""
    now = datetime.now(timezone.utc)
    final = bool(start) and now - start >= FINAL_AFTER
    out, need = {"bookmakers": {}}, []
    for b in books:
        p = _path(fid, b)
        if final and os.path.exists(p):
            try:
                d = _read_thin(p) if THIN_READ_S else None
                if d is None:
                    with gzip.open(p, "rt") as fh:
                        d = json.load(fh)
                    if THIN_READ_S and isinstance(d, dict) and isinstance(d.get("markets"), dict):
                        _thin_markets(d["markets"], THIN_READ_S)
                if not (FREE_KEY and b in EXCH_BOOKS and _paid_empty(d)):
                    out["bookmakers"][b] = d
                    STATS["hit"] += 1
                    continue
            except Exception:
                pass
        if final and not os.path.exists(p) and os.path.basename(p) in remote():
            STATS["remote"] = STATS.get("remote", 0) + 1
            continue           # Dec 7: already in permanent storage - not fetched again (a download run needs no data)
        need.append(b)
    if FREE_KEY:
        paid = [b for b in need if PAID_HIST and b in PAID_BOOKS]
        free = [b for b in need if b not in paid]
    else:
        paid, free = list(need), []
    pkey = cl.KEY if FREE_KEY else None   # explicit, or cl.api would route history to the free key
    groups = ([(paid[i:i + 3], pkey, True) for i in range(0, len(paid), 3)]
              + [(free[i:i + 3], (FREE_KEY2 if FREE_KEY2 and (i // 3) % 2 else FREE_KEY), False)
                 for i in range(0, len(free), 3)])

    def _fetch(grp, key, is_paid):
        names = [PAID_SLUG.get(b, b) if is_paid else b for b in grp]
        h = None
        for _ in range(2):
            h = cl.api("/historical-odds", False, apikey=key, fixtureId=fid, bookmakers=",".join(names))
            if not (isinstance(h, dict) and h.get("_error")) or h.get("_error") == 404:
                break   # Nov 4 11:10: a 404 is a final "no data" answer - never ask twice (halves calls on empty games)
        if isinstance(h, dict) and isinstance(h.get("bookmakers"), dict) and is_paid:
            h["bookmakers"] = {b: h["bookmakers"].get(PAID_SLUG.get(b, b)) for b in grp}   # back to the plain names
        return h

    # Nov 4: the paid-key groups and the free-key groups run in parallel (one thread per key; each key stays serial)
    from concurrent.futures import ThreadPoolExecutor
    by_key = {}
    for g in groups:
        by_key.setdefault(g[1], []).append(g)   # one thread per KEY (each key stays serial)
    with ThreadPoolExecutor(max_workers=max(1, len(by_key))) as pool:
        futs = [pool.submit(lambda gs: [(g, _fetch(*g)) for g in gs], gs) for gs in by_key.values()]
        results = [x for f_ in futs for x in f_.result()]
    for (grp, key, is_paid), h in results:   # OddsPapi takes up to 3 bookmakers per history call
        if isinstance(h, dict) and h.get("_error") == 404:
            # Nov 3 22:35 (probe run 41766896409): OddsPapi answers 404 when NONE of the requested books has history for the
            # game (e.g. Kalshi alone on a game it never listed); a group where some books have data answers 200 with the
            # rest empty. So a 404 is a final "no data" for these books - store it empty instead of re-asking every run.
            STATS["no_data_404"] = STATS.get("no_data_404", 0) + 1
            h = {"bookmakers": {}}
        if isinstance(h, dict) and h.get("_error"):
            return h
        STATS["miss"] += len(grp)
        for b in grp:
            bm = ((h or {}).get("bookmakers") or {}).get(b) or {}
            s_ = BOOK_STATS.setdefault(b, {"markets": 0, "empty": 0})
            s_["markets" if (bm.get("markets") if isinstance(bm, dict) else None) else "empty"] += 1
            if not bm and b in EXCH_BOOKS and is_paid:
                bm = {"_empty_by": "paid"}   # not a final "no data": re-asked once a free key exists
            bm = trim(bm)   # Nov 6: tested markets only
            out["bookmakers"][b] = bm
            if final:
                try:
                    os.makedirs(DIR, exist_ok=True)
                    with gzip.open(_path(fid, b), "wt") as fh:
                        json.dump(bm, fh, separators=(",", ":"))
                except Exception:
                    pass
    return out
