#!/usr/bin/env python3
"""
ALL-TRIGGERS ALERT FEED (Peter, Dec 10, 2026: "MAKE SURE YOU HAVE ALL ALERTS FOR ALL TRIGGERS"; Muse's VALUE LAB request).

The San Jose BM1 flag (Dec 9) fired, never became an order, and existed only in the watcher's own log. This file publishes
every lane's alerts to ONE combined, public, cumulative feed that Muse polls: feeds/alerts.json.

Each lane is selected by EXACTLY the rule lane_watch.qualifying_today already uses to count that lane's qualifying triggers,
read from the same files - nothing new is invented about what a lane "fired":
  LANE 1    alerts.json rows sent to the phone that pass agree_rules.phase1(a, True)
  HR1       hr1_pushes.jsonl (the durable fire-time push log; 'pass_not_pushed' rows are kept, labelled, never hidden)
  BOARD V4  board/calls.json PLAY calls whose liquidity alert passes executor.board_v4
  12K       executor.k12_select over the liquidity feed (forward from the first run: the selector only sees live prints)
  BM1       board_move_plays.jsonl, every flag whatever its status

Rolling and cumulative: an entry, once written, is never removed; later runs only fill in fields that were unknown (result,
outcome). Public repo: no dollar amounts, no stakes, no account data - prices, lines and times only. Order outcome is
given only where THIS repo records it (BM1 manual placements, BM1 fire status); bot fills live in the executor ledger
email, which Muse already reads, so for other lanes `outcome` stays null rather than guessed.
"""
import hashlib
import json
import os
from datetime import datetime, timezone

OUT = "feeds/alerts.json"


def _jl(path):
    out = []
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def _j(path, key=None):
    try:
        with open(path) as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    return d.get(key) if key and isinstance(d, dict) else d


def aid(lane, *parts):
    """Stable id: the same alert always hashes to the same id, so Muse can dedupe across polls."""
    s = "|".join([lane] + [str(p) for p in parts])
    return lane.replace(" ", "") + "-" + hashlib.sha1(s.encode()).hexdigest()[:12]


def entry(lane, key_parts, **f):
    e = {"id": aid(lane, *key_parts), "lane": lane}
    for k in ("game", "league", "market", "side", "line", "alert_price", "alert_utc", "start_utc", "result", "outcome",
              "note"):
        e[k] = f.get(k)
    return e


def lane1(alerts):
    import agree_rules as ar
    out = []
    for a in alerts or []:
        try:
            if not (a.get("sent_to_phone") and ar.phase1(a, True)[0]):
                continue
        except Exception:
            continue
        out.append(entry("LANE 1", (a.get("game"), a.get("bet"), a.get("alert_utc")),
                         game=a.get("game"), league=a.get("sport"), market={"tot": "total", "spr": "spread"}.get(a.get("kind"), a.get("kind")),
                         side=a.get("bet"), line=a.get("point"), alert_price=a.get("price"),
                         alert_utc=a.get("alert_utc"), start_utc=a.get("start_utc"), result=a.get("result"),
                         note=f"book {a.get('book')}"))
    return out


def hr1(pushes):
    out = []
    for p in pushes or []:
        src = str(p.get("source") or "")
        out.append(entry("HR1", (p.get("game"), p.get("bet"), p.get("alert_utc")),
                         game=p.get("game"), league="NCAAB", market={"tot": "total", "spr": "spread"}.get(p.get("kind"), p.get("kind")),
                         side=p.get("bet"), line=p.get("hr_line"), alert_price=p.get("hr_price"),
                         alert_utc=p.get("alert_utc"), start_utc=p.get("start_utc"),
                         note=("NOT pushed (pass_not_pushed)" if src == "pass_not_pushed" else
                               "recovered from alerts.json history" if src.startswith("recovered") else "pushed")))
    return out


def board_v4(calls, feed):
    import executor as ex
    out = []
    for k, c in (calls or {}).items():
        if c.get("call") != "PLAY" or k not in feed:
            continue
        try:
            if not ex.board_v4(feed[k])[0]:
                continue
        except Exception:
            continue
        x = feed[k]
        out.append(entry("BOARD V4", (k,), game=c.get("game"), league=c.get("league"), market=c.get("mk"),
                         side=c.get("side"), line=c.get("line"), alert_price=c.get("price"), alert_utc=c.get("at"),
                         start_utc=x.get("start_utc"), result=c.get("result"), note=f"book {c.get('book')}"))
    return out


def k12(rows, now, odds):
    import executor as ex
    sel, _ = ex.k12_select(rows or [], now, odds)
    out = []
    for p in sel or []:
        out.append(entry("12K", (p.get("key"), p.get("k12_trigger_utc")),
                         game=p.get("game"), league=p.get("league"), market=p.get("market"), side=p.get("side"),
                         line=p.get("line"), alert_price=p.get("best_price_american") or p.get("price_american"),
                         alert_utc=p.get("k12_trigger_utc"), start_utc=p.get("start_utc"), result=p.get("result"),
                         note=f"trigger book {p.get('book')}"))
    return out


def bm1(plays, placed, results):
    placed_by = {"|".join(map(str, r.get("gd") or [])): r for r in placed or [] if r.get("action") == "placed"}
    out = []
    for r in plays or []:
        g = "|".join(map(str, r.get("gd") or []))
        pl = placed_by.get(g)
        oc = {"fire_status": r.get("status")}
        if pl:
            oc.update({"placed": True, "by": pl.get("source"), "venue": pl.get("venue"), "line": pl.get("line"),
                       "price_dec": pl.get("net_dec") or pl.get("price_shown_dec")})
        out.append(entry("BM1", (g, r.get("utc")), game=r.get("game"), league=r.get("league"), market=r.get("market"),
                         side=r.get("side"), line=r.get("line"), alert_price=r.get("hr_price"),
                         alert_utc=r.get("utc"), start_utc=r.get("start_utc"), result=(results or {}).get(g),
                         outcome=oc))
    return out


def merge(old, new):
    """Cumulative: keep every old entry; add new ids; fill fields that were unknown. A known value is never erased."""
    by = {e["id"]: e for e in old or [] if isinstance(e, dict) and e.get("id")}
    added = 0
    for e in new:
        cur = by.get(e["id"])
        if cur is None:
            by[e["id"]] = e
            added += 1
            continue
        for k, v in e.items():
            if v is not None and v != cur.get(k):
                cur[k] = v
    out = sorted(by.values(), key=lambda e: (e.get("alert_utc") or "", e["id"]))
    return out, added


BM1_STALE_MIN = 50   # the watcher writes board_move_status.json at start and every ~30-35 minutes while running


def bm1_health(status, now):
    """Dec 10 (Peter, item 9): a BM1 watcher/feed failure belongs in lane_errors the same run, not only in a log.
    Returns a short reason, or None when the watcher looks alive and the Pinnacle feed is flowing."""
    if not status:
        return "watcher status file missing or unreadable"
    try:
        upd = datetime.strptime(status["updated_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return "watcher status has no readable updated_utc"
    age = (now - upd).total_seconds() / 60
    if age > BM1_STALE_MIN:
        return f"watcher stale: last status {age:.0f} min ago (limit {BM1_STALE_MIN})"
    if str(status.get("guard", "")).startswith("UNREADABLE"):
        return "manual-hold guard unreadable: flags are withheld"
    lw = status.get("last_5min") or {}
    if (status.get("watching") or 0) > 0 and lw and not lw.get("pinnacle_lines"):
        return f"feed: watching {status['watching']} games but 0 Pinnacle lines in the last 5-minute window"
    return None


def collect(now):
    out, errs = [], {}
    h = bm1_health(_j("board_move_status.json"), now)
    if h:
        errs["BM1 watcher"] = h
    steps = [
        ("LANE 1", lambda: lane1(_j("alerts.json", "alerts"))),
        ("HR1", lambda: hr1(_jl("hr1_pushes.jsonl"))),
        ("BM1", lambda: bm1(_jl("board_move_plays.jsonl"), _jl("board_move_placed.jsonl"), _j("board_move_results.json"))),
    ]
    try:
        import board_build as bb
        feed = {f"{a.get('key')}|{a.get('alerted_utc')}": a for a in bb.load()}
        steps.append(("BOARD V4", lambda: board_v4(_j("board/calls.json", "calls"), feed)))
    except Exception as e:  # noqa: BLE001
        errs["BOARD V4"] = type(e).__name__
    try:
        import executor as ex
        steps.append(("12K", lambda: k12(_j(ex.DOGS_FEED, "alerts"), now, ex.k12_load_odds())))
    except Exception as e:  # noqa: BLE001
        errs["12K"] = type(e).__name__
    for lane, fn in steps:
        try:
            out += fn()
        except Exception as e:  # noqa: BLE001 - one lane failing never stops the others; it is reported, not hidden
            errs[lane] = type(e).__name__
    return out, errs


def main():
    now = datetime.now(timezone.utc)
    old = _j(OUT) or {}
    new, errs = collect(now)
    entries, added = merge(old.get("alerts") or [], new)
    counts = {}
    for e in entries:
        counts[e["lane"]] = counts.get(e["lane"], 0) + 1
    doc = {"v": 1, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "counts": counts,
           "lane_errors_this_run": errs,
           "note": "Cumulative: entries are never removed. No amounts or stakes (public repo); bot fills are in the "
                   "executor ledger email. 12K is forward-only from the feed's first run.",
           "alerts": entries}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(tmp, OUT)
    print(f"alert feed: {len(entries)} entries, {added} new; per lane {counts}; lane errors {errs or 'none'}")


if __name__ == "__main__":
    main()
