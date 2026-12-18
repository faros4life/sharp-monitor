#!/usr/bin/env python3
"""STEAM PAPER LANE (Peter, Dec 17 2026: "Build STEAM as a separate paper-only lane using the existing infrastructure").

PAPER ONLY. Nothing here places, sizes or cancels an order, and nothing reaches a venue. Every live switch defaults OFF.

Rules - exactly the historical reproduction Muse is verifying (steam_reproduction_20261217.csv: 62/53/93/55):
  signal     the existing STEAM (reg 6) sharp alert, unchanged (sharp_monitor.detect -> alerts.json)
  qualifies  pregame (alert before the start), pricing_bettable = true AND executable_book = true
  first      first qualifying signal per game + market, in alert order, ANY venue - later ones (same or opposite side)
             are recorded as "not first" and never counted, so there are no duplicate or opposing positions
  price      the alert's own venue, line and after-fee price; the fee applied ONCE (clv_basis.sharp_entry)
  strategy   HR UNDERS (split at -110 or better / worse), HR OVERS, HR SPREADS, PX SPREADS; any other venue/market
             is recorded as "other" (it still claims the game+market for the first-signal rule)
  rotation   the STEAM parent lane's status in the newest rotation/forward pick on or before the alert
             (hybrid_qualify = selected); every trigger is recorded either way and reported separately
Recorded per trigger: detection time, alert time, start, league, game, bet, venue, line, raw and after-fee price,
the venue's and Pinnacle's quote age, every other venue's price at the alert (exchange alternatives), the rotation
status, and whether another lane's bot order already exists on the game (cross-lane conflict). Venue limits are not
in the feed and are recorded as unknown - never guessed.
Graded from the alert's own settlement (result) and paper/clv_certified.json (certified economic CLV, single fee).
Store: the PRIVATE registry, health/steam_paper.json. Log: counts and units only.

Switches (repo variables, all default OFF): STEAM_HR_UNDERS_LIVE, STEAM_HR_OVERS_LIVE, STEAM_HR_SPREADS_LIVE,
STEAM_PX_SPREADS_LIVE - recorded on each trigger; no live order path exists for any of them yet. STEAM_HR_NOTIFY
(default OFF): when ON, a Hard Rock trigger of a strategy whose switch is ON sends one manual-play note. ProphetX
automated execution is NOT wired: it needs an executor lane and Peter's approval.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

import clv_basis as cb
import clv_ledger as cl

STORE = "health/steam_paper.json"
FORWARD_FROM = os.environ.get("STEAM_FORWARD_FROM") or "2026-12-18T02:00:00Z"
STRATS = ("HR UNDERS", "HR OVERS", "HR SPREADS", "PX SPREADS")
SWITCH = {s: "STEAM_" + s.replace(" ", "_") + "_LIVE" for s in STRATS}
PARENT = "STEAM (reg 6)"


def on(name):
    return (os.environ.get(name) or "off").strip().lower() == "on"


def T(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def strategy(x):
    bk, kind, bet = x.get("book_key"), x.get("kind"), str(x.get("bet") or "").lower()
    if bk == "hardrockbet" and kind == "tot":
        return "HR UNDERS" if bet.startswith("under") else "HR OVERS"
    if bk == "hardrockbet" and kind == "spr":
        return "HR SPREADS"
    if bk == "prophetx" and kind == "spr":
        return "PX SPREADS"
    return "other"


def sid(x):
    return f"sharp|{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}|{x.get('book_key')}"


def gm_key(x):
    return f"{x.get('game')}|{str(x.get('start_utc'))[:10]}|{x.get('kind')}"


def rotation_status(at, fdir="rotation/forward"):
    """'selected' / 'excluded' / 'unknown' for the STEAM parent in the newest pick dated on or before `at`."""
    best = None
    try:
        for f in os.listdir(fdir):
            m = re.match(r"(?:picks|partial)_(\d{4}-\d{2}-\d{2})\.json$", f)
            if m and m.group(1) <= str(at)[:10] and (best is None or m.group(1) > best[0]):
                best = (m.group(1), os.path.join(fdir, f))
        if not best:
            return "unknown", None
        d = json.load(open(best[1]))
        sel = any(str(n).startswith(PARENT) for n in d.get("hybrid_qualify") or [])
        return ("selected" if sel else "excluded"), best[0]
    except Exception:
        return "unknown", None


def bot_games(reg):
    out = set()
    for r in (reg or {}).get("orders") or []:
        p = [x for x in str(r.get("key") or "").split("|") if x]
        if len(p) >= 3:
            out.add(p[2].lower())
    return out


def record(x, now, rot, conflict):
    e, _w = cb.sharp_entry(x, cl.am_to_dec)
    s = strategy(x)
    paf = x.get("price_after_fee")
    return {"id": sid(x), "recorded_utc": now, "alert_utc": x.get("alert_utc"), "start_utc": x.get("start_utc"),
            "league": x.get("sport"), "game": x.get("game"), "bet": x.get("bet"), "venue": x.get("book_key"),
            "market": x.get("kind"), "line": x.get("point"), "price": x.get("price"), "price_after_fee": paf,
            "entry_dec": round(e, 4) if e else None, "strategy": s,
            "hr_unders_band": ("-110 or better" if (s == "HR UNDERS" and paf is not None and float(paf) >= -110)
                               else "worse than -110" if s == "HR UNDERS" else None),
            "venue_quote_age_s": x.get("book_quote_age_s"), "pin_quote_age_s": x.get("pin_quote_age_s"),
            "alternatives": x.get("prices_at_alert"), "limit": None, "limit_note": "not in the feed - unknown",
            "rotation": rot[0], "rotation_pick": rot[1], "cross_lane_bot_order": conflict,
            "switch": SWITCH.get(s), "switch_on": on(SWITCH[s]) if s in SWITCH else False, "paper": True}


def grade(rec, x, cert):
    res = (x or {}).get("result")
    if res in ("W", "L", "P") and rec.get("entry_dec"):
        rec["result"] = res
        rec["units"] = round(rec["entry_dec"] - 1, 4) if res == "W" else (-1.0 if res == "L" else 0.0)
    c = cert.get(rec["id"])
    rec["certified_clv_pct"] = c.get("clv_pct") if isinstance(c, dict) else None


def stats(rows):
    u = [r["units"] for r in rows if r.get("units") is not None]
    if not u:
        return {"n": 0}
    h = len(u) // 2
    f = lambda L: round(100 * sum(L) / len(L), 1) if L else None
    cum = peak = dd = 0.0
    for v in u:
        cum += v
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    clv = [r["certified_clv_pct"] for r in rows if r.get("certified_clv_pct") is not None]
    return {"n": len(u), "W": sum(r.get("result") == "W" for r in rows), "L": sum(r.get("result") == "L" for r in rows),
            "roi": f(u), "half1": f(u[:h]), "half2": f(u[h:]), "l10": f(u[-10:]), "l25": f(u[-25:]), "l50": f(u[-50:]),
            "max_dd_u": round(dd, 2), "clv": round(sum(clv) / len(clv), 2) if clv else None, "clv_n": len(clv)}


def summarize(items):
    first = sorted((r for r in items.values() if r.get("first") and r["strategy"] in STRATS),
                   key=lambda r: r["alert_utc"])
    out = {}
    for s in STRATS:
        rs = [r for r in first if r["strategy"] == s]
        out[s] = {"all": stats(rs), "rotation_selected": stats([r for r in rs if r["rotation"] == "selected"]),
                  "rotation_excluded": stats([r for r in rs if r["rotation"] != "selected"]),
                  "by_sport": {lg: stats([r for r in rs if r["league"] == lg]) for lg in sorted({r["league"] for r in rs})}}
    hu = [r for r in first if r["strategy"] == "HR UNDERS"]
    out["HR UNDERS -110 or better"] = {"all": stats([r for r in hu if r["hr_unders_band"] == "-110 or better"])}
    out["HR UNDERS worse than -110"] = {"all": stats([r for r in hu if r["hr_unders_band"] == "worse than -110"])}
    return out


def main():
    import registry
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur, why = registry.read_json(STORE)
    if cur is None and why != "http 404":
        print(f"STEAM PAPER: store unreadable ({why}) - nothing written")
        return 1
    items = dict((cur or {}).get("items") or {})
    alerts = [x for x in ((json.load(open("alerts.json")) or {}).get("alerts") or []) if isinstance(x, dict)]
    alerts.sort(key=lambda x: str(x.get("alert_utc") or ""))
    try:
        cert = (json.load(open("paper/clv_certified.json")) or {}).get("certified") or {}
    except (OSError, ValueError):
        cert = {}
    reg, _w = registry.read_json("registry/bot_registry.json")
    bots = bot_games(reg)
    claimed = {r["gm"] for r in items.values() if r.get("first")}
    by_id = {sid(x): x for x in alerts}
    new = {s: 0 for s in STRATS + ("other", "not first")}
    for x in alerts:
        if str(x.get("alert_utc") or "") < FORWARD_FROM or sid(x) in items:
            continue
        st, al = T(x.get("start_utc")), T(x.get("alert_utc"))
        if not st or not al or al >= st:
            continue
        if not (x.get("pricing_bettable") is True and x.get("executable_book") is True):
            continue
        rec = record(x, now, rotation_status(x.get("alert_utc")), str(x.get("game") or "").lower() in bots)
        rec["gm"] = gm_key(x)
        rec["first"] = rec["gm"] not in claimed
        claimed.add(rec["gm"])
        items[rec["id"]] = rec
        new[rec["strategy"] if rec["first"] else "not first"] += 1
        if (rec["first"] and rec["venue"] == "hardrockbet" and rec["switch_on"] and on("STEAM_HR_NOTIFY")):
            try:   # disabled by default: both the strategy switch and STEAM_HR_NOTIFY must be ON
                import executor as ex
                ex.tg_push("STEAM HR", f"STEAM {rec['strategy']}: {rec['game']} - {rec['bet']} at Hard Rock "
                                       f"(manual; paper record {rec['alert_utc']})")
            except Exception:
                pass
    for i, r in items.items():
        grade(r, by_id.get(i), cert)
    summ = summarize(items)
    doc = {"items": items, "summary": summ, "forward_from": FORWARD_FROM, "updated_utc": now,
           "switches": {SWITCH[s]: on(SWITCH[s]) for s in STRATS} | {"STEAM_HR_NOTIFY": on("STEAM_HR_NOTIFY")}}
    if not registry.put_json(STORE, doc, "STEAM paper"):
        print("STEAM PAPER: store write FAILED - retried next run")
        return 1
    print("STEAM PAPER (paper only, all live switches " + ("OFF" if not any(doc["switches"].values()) else "SEE STORE")
          + f"): {len(items)} triggers recorded; new this run " + ", ".join(f"{k} {v}" for k, v in new.items() if v))
    for s in STRATS:
        a = summ[s]["all"]
        print(f"  {s}: graded {a['n']}" + (f", {a['W']}-{a['L']}, ROI {a['roi']}%" if a["n"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
