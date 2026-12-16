#!/usr/bin/env python3
"""FORWARD PAPER - #5 NCAAB early Pinnacle totals (Peter, Dec 16: "Complete NCAAB early-move forward tracking").

The frozen #5 rule (research_pin_early.event_bet - the SAME function the research used) applied to games that start on
or after FWD_FROM, on the minute-by-minute odds the live monitor already collects and minstore.py keeps (no API
credits). Paper only: nothing is placed. A bet is taken at the first snapshot >= 10 min after the trigger, at the best
after-fee retail price on Pinnacle's then-current number. Graded on ESPN finals.

Writes research/forward/pin_early_ncaab_totals.json (every graded and pending paper bet; units only) and prints the
card. Counts and units only.
"""
import glob
import gzip
import json
import os
import sys
from datetime import datetime, timezone

import research_pin_early as P

FWD_FROM = os.environ.get("PE_FWD_FROM") or "2026-12-16"   # registration-freeze day: games starting on/after it
SPORT, MK, LG = "basketball_ncaab", "totals", "NCAAB"
OUT = "research/forward/pin_early_ncaab_totals.json"


def dec(am):
    am = float(am)
    return 1 + (am / 100 if am > 0 else 100 / -am)


def events_from(dirpath):
    """{event id: {h, a, st, s: {datetime: {"b": {book: {mk: {"o": [[name, point, decimal]]}}}}}}} from the archive."""
    ev, files = {}, 0
    for f in glob.glob(os.path.join(dirpath, "**", f"{SPORT}-*.json.gz"), recursive=True):
        try:
            d = json.load(gzip.open(f, "rt"))
        except Exception:
            continue
        files += 1
        t = P.T(d["recv_utc"])
        for e in d.get("events") or []:
            x = ev.setdefault(e["id"], {"h": e.get("home_team"), "a": e.get("away_team"), "st": e.get("commence_time"),
                                        "s": {}})
            b = {}
            for bk in e.get("bookmakers") or []:
                for m in bk.get("markets") or []:
                    o = [[q.get("name"), q.get("point"), dec(q["price"])] for q in m.get("outcomes") or []
                         if q.get("price") is not None]
                    b.setdefault(bk["key"], {})[m["key"]] = {"o": o}
            x["s"][t] = {"b": b}
    return ev, files


def main(dirpath):
    ev, files = events_from(dirpath)
    now = datetime.now(timezone.utc)
    rows, why = [], {}
    for x in ev.values():
        if not x.get("st") or str(x["st"])[:10] < FWD_FROM:
            continue
        r, w = P.event_bet(x, MK, LG, min_gap_s=600)
        why[w] = why.get(w, 0) + 1
        if r:
            rows.append(r)
    out = [{"bet_utc": r["t"].strftime("%Y-%m-%dT%H:%M:%SZ"), "trigger_utc": r["trig_t"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "start_utc": r["start"].strftime("%Y-%m-%dT%H:%M:%SZ"), "game": r["game"], "side": r["side"], "pt": r["pt"],
            "book": r["book"], "dec_after_fee": round(r["dec"], 4), "res": r["res"],
            "clv": None if r["clv"] is None else round(r["clv"], 4)} for r in sorted(rows, key=lambda r: r["t"])]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"rule": "#5 NCAAB totals, Pinnacle early move (frozen, research_pin_early.event_bet)", "from": FWD_FROM,
               "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "files_read": files, "outcomes": why, "bets": out},
              open(OUT, "w"), indent=1)
    print(f"#5 FORWARD PAPER (NCAAB totals, games from {FWD_FROM}): archive files {files}, events {len(ev)}, "
          f"outcomes {why}")
    print(P.card(rows, "FORWARD"))
    pend = sum(1 for r in rows if r["res"] not in ("W", "L", "P"))
    print(f"   pending (not yet final): {pend}")
    if files == 0:
        print("NO ARCHIVE FILES READ - the tracker saw nothing; this is a failure, not a quiet day")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "odds_restore"))
