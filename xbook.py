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
  3. groups the same game / market / side / line across books (the monitor's own same_game / same_side rules), sums
     the resting bids on each side (bids within 3c of that side's best bid, exactly as the monitor counts them), and
     nets each side against the other side of the same market;
  4. writes ONE small document to the private registry (xbook/xbook.json) for the Bets Board's info card, and keeps a
     first-crossing log (xbook/log.json) so the cross-book signal can be graded later on ROI.

It never feeds liquidity/alerts.json, so Board V4, DOGS, 12K and every other lane see exactly what they saw before.
Public log: counts only.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import liquidity_monitor as lm

LEAGUES = [x.strip().upper() for x in (os.environ.get("XBOOK_LEAGUES", "") or "NFL,NCAAF,NBA,NHL").split(",") if x.strip()]
# Peter, Dec 19: minimums by league (NFL $25k is the floor, "adjust by league"). SHOW = what the card lists;
# TRIGGER = the net level whose FIRST crossing is logged for later grading (the replay's first level per league).
SHOW = {"NFL": 25e3, "NCAAF": 10e3, "NBA": 10e3, "NHL": 5e3, "NCAAB": 5e3}
TRIGGER = {"NFL": 50e3, "NCAAF": 25e3, "NBA": 25e3, "NHL": 15e3, "NCAAB": 15e3}
BAND_ML = (0.10, 0.90)     # sides priced 10-90c
BAND_LINE = (0.25, 0.75)   # spread/total sides priced 25-75c: main lines and near alternates, not far-off strikes
PM_MAX_BOOKS = int(os.environ.get("XBOOK_PM_MAX_BOOKS", "") or "400")   # Polymarket US book reads per run (cap)
PM_BUDGET_S = float(os.environ.get("XBOOK_PM_BUDGET_S", "") or "120")
TOP_N = 80
DOC = "xbook/xbook.json"
LOG = "xbook/log.json"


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
    `sides`: [(is_long, side, line, label)]. Returns [(side, line, label, depth $, price to buy)]."""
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
        out.append((side, line, label, lm.near_depth(levels), price))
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
                for side, line, label, dep, price in pm_side_rows(book, sides):
                    rows.append(dict(book="polymarket_us", league=lg, date=st.astimezone(lm.ET).date().isoformat(),
                                     teams=list(teams), game=ev.get("title") or " vs ".join(teams), market=mt, side=side,
                                     line=line, side_label=label, depth=dep, price=price, start=st.timestamp()))
    print(f"Polymarket US: {reads} books read, {len(rows)} sides in {time.time() - t0:.0f}s")   # counts only
    return rows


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
                g["by_book"][r["book"]] = max(g["by_book"].get(r["book"], 0.0), r["depth"] or 0.0)
                if r.get("price") is not None:
                    g["prices"][r["book"]] = r["price"]
                break
        else:
            groups.append({"rep": r, "by_book": {r["book"]: r["depth"] or 0.0},
                           "prices": {r["book"]: r["price"]} if r.get("price") is not None else {}})
    return groups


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
                    "other": round(other), "by_book": {b: round(v) for b, v in sorted(g["by_book"].items())},
                    "best_price": best[0], "best_book": best[1],
                    "start_utc": iso(rep["start"]) if rep.get("start") else None,
                    "trigger": TRIGGER[rep["league"]], "over_trigger": net >= TRIGGER[rep["league"]]})
    out.sort(key=lambda x: -x["net"])
    return out[:TOP_N]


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
    for k in [k for k, v in log.items() if (v.get("start_utc") or "9")[:10] < cutoff]:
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
    rows += pm_rows(LEAGUES, now_s, days)
    items = summarize(rows, now_s)
    stamp = n.strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"as_of": stamp, "books": sorted({r["book"] for r in rows}), "leagues": LEAGUES, "show": SHOW,
           "trigger": TRIGGER, "items": items}
    import registry
    ok = registry.put_json(DOC, doc, message="xbook")
    log, why = registry.read_json(LOG)
    if log is None and why == "http 404":
        log = {}                       # first run: no log yet
    if not isinstance(log, dict):       # unreadable: never overwrite the first-crossing record with a blank one
        print(f"xbook: first-crossing log unreadable ({why}) - not written this run")
        added, ok2 = 0, True
    else:
        added = update_log(log, items, stamp)
        ok2 = registry.put_json(LOG, log, message="xbook log") if added else True
    print(f"xbook: {len(rows)} sides, {len(items)} listed, {sum(x['over_trigger'] for x in items)} over trigger, "
          f"{added} new first crossings; write {'ok' if ok and ok2 else 'FAILED'}")   # counts only
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("XBOOK_SNAP", "")))
