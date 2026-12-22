#!/usr/bin/env python3
"""
MONEY ACROSS BOOKS (Dec 19, 2026; Peter: "Add the data"). INFORMATION ONLY - no alert, no lane, no order path.

Why: OddsJam's "Money" cards sum resting order-book money across several exchanges (Kalshi, Novig, Polymarket US and
others). Our liquidity monitor judges each book on its own, never reads Polymarket US, and the Bets Board drops a game
when money sits on both sides. So a card like Bills -3.5 ($164k on Polymarket US + Novig) never showed on our board.

What this does, once per liquidity-monitor run (its own step, continue-on-error, after the alerts are committed):
  1. reads the monitor's snapshot of every pregame side it just read (Kalshi, Novig, ProphetX) - no second read of
     those books;
  2. reads Polymarket US order books itself (public gateway, no key, GETs only), main full-game markets only;
  3. measures NEW money per side per book: total resting bids now minus that side's normal level over the last 4 hours
     (the median of its 10-minute readings - the monitor's own window for Kalshi, Novig and ProphetX; a cached window
     for Polymarket US). Standing market-maker depth is NOT new money: the first live run summed standing depth and
     showed $13.5M on one moneyline, which is not what OddsJam's "placed by sharps" figure means. Then groups the same
     game / market / side / line across books (the monitor's own same_game / same_side rules), sums the new money and
     nets each side against the other side of the same market;
  4. writes ONE small document to the private registry (xbook/xbook.json) for the Bets Board's info card, and keeps a
     first-crossing log (xbook/log.json) so the cross-book signal can be graded later on ROI.

It never feeds liquidity/alerts.json, so Board V4, DOGS, 12K and every other lane see exactly what they saw before.
Public log: counts only.
"""
import functools
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import liquidity_monitor as lm

# Dec 22: xbook-extra was killed by its 6-minute timeout on every run from 04:53 UTC (37 in a row; xbook_extra.json
# stopped updating). group_rows/is_opposite compare every side with every group through lm.same_game, which re-ran
# lm.toks' regexes four times per comparison - quadratic in the side count, and NCAAB grew 6,143 -> 9,817 sides.
# toks is a pure function of (name, league), so memoize it for THIS process only (frozenset: same_game and
# team_side only intersect). Identical matching, nothing else changes; the live monitor's own toks is untouched.
_toks_raw = lm.toks


@functools.lru_cache(maxsize=None)
def _toks_cached(s, lg=None):
    return frozenset(_toks_raw(s, lg))


lm.toks = _toks_cached

LEAGUES = [x.strip().upper() for x in (os.environ.get("XBOOK_LEAGUES", "") or "NFL,NCAAF,NBA,NHL").split(",") if x.strip()]
# Peter, Dec 19: minimums by league (NFL $25k is the floor, "adjust by league"). SHOW = what the card lists;
# TRIGGER = the net level whose FIRST crossing is logged for later grading (the replay's first level per league).
SHOW = {"NFL": 25e3, "NCAAF": 10e3, "NBA": 10e3, "NHL": 5e3, "NCAAB": 5e3}
TRIGGER = {"NFL": 50e3, "NCAAF": 25e3, "NBA": 25e3, "NHL": 15e3, "NCAAB": 15e3}
# Dec 20 (Peter: "add big money and tell me if on multiple exchanges"): a BIG ORDER is the largest single price level of
# one side's bids on one exchange (within 5c of its best bid), however long it has sat - what OddsJam's "$688k at -106"
# shows. Minimum per order = Peter's per-print minimums by league (Dec 19).
BIG = {"NFL": 25e3, "NCAAF": 10e3, "NBA": 10e3, "NHL": 5e3, "NCAAB": 5e3}
BIG_TOP_N = 60
BAND_ML = (0.10, 0.90)     # sides priced 10-90c
BAND_LINE = (0.25, 0.75)   # spread/total sides priced 25-75c: main lines and near alternates, not far-off strikes
PM_MAX_BOOKS = int(os.environ.get("XBOOK_PM_MAX_BOOKS", "") or "400")   # Polymarket US book reads per run (cap)
PM_BUDGET_S = float(os.environ.get("XBOOK_PM_BUDGET_S", "") or "120")
LOOK_S = 4 * 3600      # the "normal level" window (the monitor's MOVE_LOOK)
COVER_S = 3600         # a side needs at least an hour of readings before its new money counts
RECENT_S = 300         # readings this close to now are this run's own (the monitor appends before we read)
TOP_N = 80
DOC = os.environ.get("XBOOK_DOC", "") or "xbook/xbook.json"        # main job (NFL, NCAAF, NBA, NHL)
LOG = os.environ.get("XBOOK_LOG", "") or "xbook/log.json"          # xbook-extra.yml: xbook_extra.json / log_extra.json
LOG_V = 2   # Dec 19: v1 (first live run) logged STANDING depth, not new money - a v1 log is discarded, never graded


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_band(r):
    p = r.get("price")
    if p is None:
        return False
    lo, hi = BAND_ML if r["market"] == "moneyline" else BAND_LINE
    return lo <= p <= hi


# ---------------------------------------------------------------- Polymarket US (public gateway, GETs only)
def _px(x):
    v = x.get("px")
    return lm.num(v.get("value") if isinstance(v, dict) else v)


def pm_side_rows(book, sides):
    """Each market side's resting bids from one Polymarket US book.

    A LONG side's backers are the bids on the market. A SHORT side's backers are the OFFERS: an offer to sell long at p
    is a bid to buy short at 1-p - the same 'each side counted from its own bids' rule the monitor uses for Kalshi.
    `sides`: [(is_long, side, line, label)].
    Returns [(side, line, label, near depth $, price to buy, total depth $ (all levels), is_long, [big price, big $])]."""
    bids = [(_px(b), lm.num(b.get("qty"))) for b in book.get("bids") or [] if _px(b) is not None]
    offers = [(_px(o), lm.num(o.get("qty"))) for o in book.get("offers") or [] if _px(o) is not None]
    bids = [(p, q) for p, q in bids if q]
    offers = [(p, q) for p, q in offers if q]
    out = []
    for is_long, side, line, label in sides:
        if is_long:
            levels = bids
            price = min((p for p, _ in offers), default=None)            # buy long = take the best offer
        else:
            levels = [(round(1 - p, 4), q) for p, q in offers]
            price = round(1 - max(p for p, _ in bids), 4) if bids else None   # buy short = 1 - best bid
        out.append((side, line, label, lm.near_depth(levels), price, sum(p * q for p, q in levels), is_long,
                    lm.big_level(levels)))
    return out


def pm_rows(leagues, now_s, days):
    """Pregame main-market sides on Polymarket US, in the monitor's row shape (book='polymarket_us')."""
    import executor as ex
    t0, reads, rows = time.time(), 0, []
    for lg in leagues:
        try:
            evs = ex.pmus_events(lg)
        except Exception:
            evs = []
        for ev in evs:
            if reads >= PM_MAX_BOOKS or time.time() - t0 > PM_BUDGET_S:
                break
            names = [t.get("name") for t in (ev.get("teams") or []) if t.get("name")]
            teams = tuple(names[:2]) if len(names) >= 2 else lm.split_teams(ev.get("title") or "")
            when = ev.get("startTime") or ev.get("startDate") or ev.get("eventDate")
            try:
                st = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
            except Exception:
                continue
            if st.timestamp() <= now_s or st.astimezone(lm.ET).date() not in days or not teams:
                continue
            markets = list(ev.get("markets") or [])
            try:
                markets += ex.pmus_game_markets(ev, markets)
            except Exception:
                pass
            seen = set()
            for mk in markets:
                mt = ex.pmus_type(mk)
                slug = mk.get("slug")
                if not mt or not slug or slug in seen:
                    continue
                seen.add(slug)
                q = mk.get("bestAskQuote")
                q = lm.num(q.get("value") if isinstance(q, dict) else q)
                lo, hi = BAND_ML if mt == "moneyline" else BAND_LINE
                if mt != "moneyline" and q is not None and not (lo <= q <= hi):
                    continue   # far-off alternate strike: skip the book read
                sides = []
                ln = lm.num(mk.get("line"))
                for s in mk.get("marketSides") or []:
                    desc = s.get("description") or s.get("identifier") or ""
                    is_long = s.get("long") is not False
                    if mt == "total":
                        d = desc.lower()
                        side = "OVER" if "over" in d else "UNDER" if "under" in d else None
                        line = ln
                    else:
                        side = ex.pmus_side_team(s, ev, teams, lg)
                        line = None
                        if mt == "spread":
                            sl = lm.signed_num(desc)
                            line = sl if sl is not None else (ln if is_long else (-ln if ln is not None else None))
                    if side is not None:
                        sides.append((is_long, side, line, desc))
                if not sides:
                    continue
                try:
                    book = (lm.get(f"{ex.PMUS}/v1/markets/{slug}/book") or {}).get("marketData") or {}
                    reads += 1
                except Exception:
                    continue
                for side, line, label, dep, price, tot, is_long, big in pm_side_rows(book, sides):
                    rows.append(dict(book="polymarket_us", league=lg, date=st.astimezone(lm.ET).date().isoformat(),
                                     teams=list(teams), game=ev.get("title") or " vs ".join(teams), market=mt, side=side,
                                     line=line, side_label=label, depth=dep, total_depth=tot, price=price,
                                     start=st.timestamp(), key=f"pmus|{slug}|{'long' if is_long else 'short'}", big=big))
    print(f"Polymarket US: {reads} books read, {len(rows)} sides in {time.time() - t0:.0f}s")   # counts only
    return rows


# ---------------------------------------------------------------- new money
def new_money(hist, tot, now_s):
    """New money = total depth now minus the side's normal level (median of its readings over the last 4 hours, plus
    the one before, as the monitor's own MOVE window does). None when the side has under an hour of history - unknown,
    never zero."""
    if tot is None:
        return None
    pts = [p for p in hist or [] if now_s - p[0] > RECENT_S]
    w = [p for p in pts if now_s - p[0] <= LOOK_S]
    carry = [p for p in pts if now_s - p[0] > LOOK_S][-1:]
    span = w + carry
    if not span or now_s - span[0][0] < COVER_S:
        return None
    vals = sorted(p[1] for p in span)
    m = len(vals) // 2
    normal = vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2
    return max(0.0, tot - normal)


def attach_new(rows, win, now_s):
    """Set r['new'] on every row from its own window (win: key -> [[t, total depth], ...])."""
    for r in rows:
        r["new"] = new_money(win.get(r.get("key")), r.get("total_depth"), now_s)
    return rows


def roll_window(win, rows, now_s):
    """Append this run's readings and keep the last 4 hours plus the one before (pruning sides gone for 6 hours)."""
    for r in rows:
        k, tot = r.get("key"), r.get("total_depth")
        if not k or tot is None:
            continue
        pts = (win.get(k) or []) + [[round(now_s), round(tot)]]
        old = [p for p in pts if now_s - p[0] > LOOK_S]
        win[k] = old[-1:] + [p for p in pts if now_s - p[0] <= LOOK_S]
    for k in [k for k, v in win.items() if not v or now_s - v[-1][0] > 6 * 3600]:
        win.pop(k, None)
    return win


# ---------------------------------------------------------------- cross-book grouping
def side_name(r):
    if r["market"] == "total":
        return r["side"]
    try:
        return r["teams"][r["side"]]
    except Exception:
        return r.get("side_label") or "?"


def group_rows(rows):
    """[{rep, by_book}] - the same game, market, side and line across books (the monitor's own matching rules)."""
    groups = []
    for r in rows:
        if r.get("side") is None or not r.get("teams"):
            continue
        for g in groups:
            rep = g["rep"]
            if rep["market"] != r["market"]:
                continue
            how = lm.same_game(rep, r)
            if how and lm.same_side(rep, r, how):
                g["by_book"][r["book"]] = max(g["by_book"].get(r["book"], 0.0), r.get("new") or 0.0)
                if r.get("new") is None:
                    g["unknown"].add(r["book"])
                if r.get("price") is not None:
                    g["prices"][r["book"]] = r["price"]
                _add_big(g, r)
                break
        else:
            groups.append({"rep": r, "by_book": {r["book"]: r.get("new") or 0.0},
                           "unknown": {r["book"]} if r.get("new") is None else set(),
                           "prices": {r["book"]: r["price"]} if r.get("price") is not None else {}, "big": {}})
            _add_big(groups[-1], r)
    return groups


def _add_big(g, r):
    """Keep each exchange's biggest single order on this side, if it clears the league's BIG minimum."""
    b = r.get("big")
    if not b or len(b) != 2 or b[1] is None or b[1] < BIG.get(r.get("league"), 1e12):
        return
    if b[1] > (g["big"].get(r["book"]) or [0, 0])[1]:
        g["big"][r["book"]] = [b[0], b[1]]


def is_opposite(a, b):
    """b is the other side of a's market (same game; spreads: the mirrored line; totals: the same total)."""
    if a["market"] != b["market"]:
        return False
    how = lm.same_game(a, b)
    if not how or lm.same_side(a, b, how, check_line=False):
        return False
    if a["market"] == "spread":
        return a.get("line") is not None and b.get("line") is not None and abs(a["line"] + b["line"]) < 1e-9
    if a["market"] == "total":
        return a.get("line") is not None and b.get("line") is not None and abs(a["line"] - b["line"]) < 1e-9
    return True


def summarize(rows, now_s):
    pre = [r for r in rows if r.get("league") in SHOW and in_band(r) and (not r.get("start") or r["start"] > now_s)]
    groups = group_rows(pre)
    out = []
    for g in groups:
        rep = g["rep"]
        total = sum(g["by_book"].values())
        opp = [h for h in groups if h is not g and is_opposite(rep, h["rep"])]
        other = max((sum(h["by_book"].values()) for h in opp), default=0.0)
        net = total - other
        if net < SHOW[rep["league"]]:
            continue
        best = min(((p, b) for b, p in g["prices"].items() if p), default=(None, None))
        out.append({"league": rep["league"], "game": rep["game"], "date": rep["date"], "market": rep["market"],
                    "side": side_name(rep), "line": rep.get("line"), "net": round(net), "total": round(total),
                    "other": round(other), "by_book": {b: round(v) for b, v in sorted(g["by_book"].items()) if v >= 1},
                    "no_history": sorted(g["unknown"]),
                    "best_price": best[0], "best_book": best[1],
                    "start_utc": iso(rep["start"]) if rep.get("start") else None,
                    "trigger": TRIGGER[rep["league"]], "over_trigger": net >= TRIGGER[rep["league"]]})
    out.sort(key=lambda x: -x["net"])
    return out[:TOP_N]


def big_orders(rows, now_s):
    """Sides with at least one BIG single order sitting on an exchange (any age), which exchanges carry one, and
    whether the other side of the same market has big orders too. Information only."""
    pre = [r for r in rows if r.get("league") in BIG and in_band(r) and (not r.get("start") or r["start"] > now_s)]
    groups = group_rows(pre)
    out = []
    for g in groups:
        if not g["big"]:
            continue
        rep = g["rep"]
        opp = [h for h in groups if h is not g and h["big"] and is_opposite(rep, h["rep"])]
        other = max((sum(v[1] for v in h["big"].values()) for h in opp), default=0.0)
        books = {b: {"price": v[0], "usd": round(v[1])} for b, v in sorted(g["big"].items(), key=lambda kv: -kv[1][1])}
        out.append({"league": rep["league"], "game": rep["game"], "date": rep["date"], "market": rep["market"],
                    "side": side_name(rep), "line": rep.get("line"), "books": books, "exchanges": len(books),
                    "usd": round(sum(v["usd"] for v in books.values())), "other_side_usd": round(other),
                    "start_utc": iso(rep["start"]) if rep.get("start") else None})
    out.sort(key=lambda x: (-x["exchanges"], -x["usd"]))
    return out[:BIG_TOP_N]


def key_of(x):
    return f'{x["league"]}|{x["date"]}|{x["game"]}|{x["market"]}|{x["side"]}|{x["line"]}'


def update_log(log, items, now_utc):
    """First moment each side's net money crossed its league trigger - kept once, never moved (no look-ahead)."""
    added = 0
    for x in items:
        if not x["over_trigger"]:
            continue
        k = key_of(x)
        if k in log:
            continue
        log[k] = {"first_utc": now_utc, "net": x["net"], "total": x["total"], "other": x["other"],
                  "by_book": x["by_book"], "price": x["best_price"], "book": x["best_book"],
                  "start_utc": x["start_utc"], "league": x["league"], "game": x["game"], "market": x["market"],
                  "side": x["side"], "line": x["line"]}
        added += 1
    cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m-%d")
    for k in [k for k, v in log.items() if not k.startswith("_") and (v.get("start_utc") or "9")[:10] < cutoff]:
        del log[k]
    return added


def main(snap_path):
    n = lm.now_utc()
    now_s = n.timestamp()
    today = n.astimezone(lm.ET).date()
    days = {today, today + timedelta(days=1)}
    try:
        with open(snap_path) as f:
            snap = json.load(f)
        rows = list(snap.get("rows") or [])
    except Exception as ex:
        print(f"xbook: monitor snapshot unreadable ({type(ex).__name__}) - Polymarket US only this run")
        rows = []
    try:
        with open(os.environ.get("XBOOK_STATE", "") or os.path.join(lm.OUT_DIR, "state.json")) as f:
            mon_win = (json.load(f) or {}).get("win") or {}
    except Exception as ex:
        print(f"xbook: monitor window unreadable ({type(ex).__name__}) - Kalshi/Novig/ProphetX new money unknown")
        mon_win = {}
    attach_new(rows, mon_win, now_s)
    pm = pm_rows(LEAGUES, now_s, days)
    pm_path = os.environ.get("XBOOK_PM_WIN", "")
    try:
        with open(pm_path) as f:
            pm_win = json.load(f)
    except Exception:
        pm_win = {}
    attach_new(pm, pm_win, now_s)
    if pm_path:
        try:
            with open(pm_path, "w") as f:
                json.dump(roll_window(pm_win, pm, now_s), f, separators=(",", ":"))
        except Exception as ex:
            print(f"xbook: Polymarket US window not saved ({type(ex).__name__})")
    rows += pm
    known = sum(1 for r in rows if r.get("new") is not None)
    print(f"xbook: new money known for {known} of {len(rows)} sides (under an hour of history = unknown)")
    items = summarize(rows, now_s)
    bigs = big_orders(rows, now_s)
    stamp = n.strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"as_of": stamp, "books": sorted({r["book"] for r in rows}), "leagues": LEAGUES, "show": SHOW,
           "trigger": TRIGGER, "big_min": BIG, "items": items, "big": bigs}
    import registry
    ok = registry.put_json(DOC, doc, message="xbook")
    log, why = registry.read_json(LOG)
    if log is None and why == "http 404":
        log = {}                       # first run: no log yet
    if not isinstance(log, dict):       # unreadable: never overwrite the first-crossing record with a blank one
        print(f"xbook: first-crossing log unreadable ({why}) - not written this run")
        added, ok2 = 0, True
    else:
        if log.get("_v") != LOG_V:
            print(f"xbook: first-crossing log v{log.get('_v', 1)} discarded (measured standing depth) - starting v{LOG_V}")
            log = {"_v": LOG_V}
        added = update_log(log, items, stamp)
        added = added or (len(log) == 1)   # write the fresh v2 header even when nothing crossed yet
        ok2 = registry.put_json(LOG, log, message="xbook log") if added else True
    print(f"xbook: {len(bigs)} sides with big orders ({sum(b['exchanges'] > 1 for b in bigs)} on 2+ exchanges)")
    print(f"xbook: {len(rows)} sides, {len(items)} listed, {sum(x['over_trigger'] for x in items)} over trigger, "
          f"{added} new first crossings; write {'ok' if ok and ok2 else 'FAILED'}")   # counts only
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("XBOOK_SNAP", "")))
