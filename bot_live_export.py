#!/usr/bin/env python3
"""LIVE BOT PLAYS for the Last 50 page, by lane (Peter, Nov 13). READ-ONLY.

Decrypts tracker/state.enc, keeps source == "bot" rows (same grouping as bot_record.py), splits them by
lane (LANE 1 = Lane 1, BOARD V4, R1, LANE 2) and writes tracker/bot_live.enc, encrypted with the same
TRACKER_PASSPHRASE scheme as state.enc. The plaintext never reaches the repo or the log.

NO DOLLARS: units are profit / stake per play (flat 1u risked, the same convention as the last-50 report),
plus the logged price, result and scoreboard. Stakes and balances are not exported.
The log prints counts only.
"""
import tracker_store  # noqa: E402  (Dec 8: every tracker read takes the newest copy)
import copy
import json
import re
import sys
from datetime import datetime, timezone

import tracker_build as tb

# Trigger attribution as ruled by Peter and carried in the recap ledger (VALUE LAB email, Nov 13):
# (ET game date, word in team A, word in team B). Matching is by game, never by tracker row number.
TRIGGERS = {
 "Lane 1": [("10-31","notre","navy"),("10-31","portland","utah"),("10-31","sacramento","memphis"),
  ("11-01","england","miami"),("11-01","oklahoma","dallas"),("11-01","charlotte","detroit"),("11-01","charlotte","washington"),
  ("11-01","philadelphia","charlotte"),("11-01","toronto","lakers"),("11-01","boston","orlando"),("11-01","indianapolis","jacksonville"),
  ("11-01","clippers","golden"),("11-02","brooklyn","york"),("11-02","detroit","charlotte"),("11-02","sacramento","dallas"),
  ("11-02","boston","houston"),("11-02","miami","lakers"),("11-04","cleveland","oklahoma"),("11-05","orlando","phoenix"),
  ("11-05","miami","golden"),("11-06","boston","charlotte"),("11-06","utah","orleans"),("11-06","toronto","milwaukee"),
  ("11-07","denver","indiana"),("11-08","boston","milwaukee"),("11-11","lakers","milwaukee")],
 "R1": [("11-11","furman","cross"),("11-12","louisiana","monroe")],
 "Bets Board v4": [("11-04","milwaukee","boston"),("11-11","denver","memphis"),("11-11","brooklyn","orleans"),
  ("11-11","washington","indiana"),("11-12","dallas","minnesota"),("11-12","charlotte","phoenix"),("11-12","toronto","philadelphia")],
}
FIRST_MULTI_LANE_DAY = "2026-11-11"   # R1 and Board v3 were approved on Nov 11; before it only Lane 1 (LANE 1) could place

OUT = "tracker/bot_live.enc"
# Nov 27: DOGS (live 23 Nov) and NCS were missing here, so a Dogs play read "Unattributed" on the page
# however well the ledger had attributed it. Keys are live_ledger.LANES' values (the ledger's lane labels).
LANES = {"LANE 1": "Lane 1", "BOARD V4": "Bets Board v4", "R1": "R1", "LANE 2": "Lane 2",
         "DOGS": "Dogs", "NCS": "NCS", "12K": "12K", "BM1": "BM1", "MISPRICE": "MISPRICE"}

# Nov 27 (Peter): both reports must use IDENTICAL attribution, window and counting. The lane map is
# IMPORTED from executed_clv rather than copied, so the two cannot drift - a second copy is how they
# disagreed in the first place. LANES above knew only four spellings while the tracker carries
# "rules", "PHASE 1", "r1" and "BOARD V3", and had no Dogs or NCS at all: 47 settled bot rows landed
# in Unattributed and R1 graded 2 plays against 21 confirmed.
import os
import executed_clv as _xc            # import-safe: no network, no decrypt, no side effects
LANE_CANON = dict(_xc.LANE_NAME)
WINDOW_ET = (os.environ.get("EXPORT_SINCE") or "2026-11-12").strip()   # ET day, inclusive


def lane_of(b, keylane=None):
    """Canonical lane for one tracker row. NEVER inferred from a date or a neighbouring row.

    REGISTRY FIRST (Peter, Nov 27). registry_lanes() is the bot's own order record - its docstring
    calls it "the source of truth; Gmail is only the backup" - while a tracker label is only what
    something believed when the row was written, and date-based inference used to write those
    labels. Checking the tag first let a historical GUESS override an authoritative order record,
    which is exactly what must not happen. The registry keeps only about 4 days, so a tag still
    fills the gap for older plays - but it never outranks a record.

    Returns (lane, source). "registry" is CONFIRMED attribution; "tracker tag" is not, and the two
    are counted separately so a guess can never be reported as a confirmation."""
    if keylane:
        for k, v in keylane.items():
            if tb.bot_match(b, {k}):
                return LANE_CANON.get(str(v).strip().lower(), str(v)), "registry"
    raw = str(b.get("lane") or "").strip().lower()
    if raw in LANE_CANON:
        return LANE_CANON[raw], "tracker tag"
    return None, "none"


def in_window(b):
    """Settled on or after the pinned ET day. A row with no date is OUT - never assumed recent."""
    d = str(b.get("date") or b.get("settled") or b.get("game_start") or "")[:10]
    return bool(d) and d >= WINDOW_ET


def performance(rows, keylane):
    """Per-strategy performance over SETTLED BOT fills in the window.

    Dollars and units are kept apart on purpose (Peter, Nov 27): dollar P&L is what the account did,
    units are stake-normalised so lanes with different unit sizes can be compared. Mixing them makes
    a $300 lane look three times better than a $100 lane at identical skill.

    Partial fills are MERGED: the tracker can carry more than one row for one play, so rows are
    grouped by (lane, game, bet, book) and their stake and profit summed before anything is counted.
    Manual bets are excluded by source. Anything settled that cannot be attributed from a tag or the
    registry goes to an explicit `unresolved` bucket and is counted nowhere else."""
    merged, unresolved = {}, []
    for b in rows:
        if (b.get("source") or "") != "bot":
            continue                                   # manual bets excluded
        if b.get("result") not in ("W", "L", "P"):
            continue                                   # settled only
        if not in_window(b):
            continue
        lane, src = lane_of(b, keylane)
        if not lane:
            unresolved.append({"game": b.get("game"), "bet": b.get("bet"), "book": b.get("book"),
                               "tag": b.get("lane"), "date": str(b.get("date") or "")[:10]})
            continue
        # BOOK IS NOT IN THE KEY (Peter, Nov 27). One play filled across two venues - a remainder
        # resting on Kalshi after Novig took part - is ONE play. Keying on the book counted it as
        # two: n inflated, units/play halved, and a single win reported as 2-0.
        k = (lane, str(b.get("game") or ""), str(b.get("bet") or ""))
        m = merged.setdefault(k, {"lane": lane, "srcs": set(), "books": set(), "stake": 0.0,
                                  "profit": 0.0, "result": b.get("result"),
                                  "when": str(b.get("date") or "")[:10]})
        m["srcs"].add(src)
        if b.get("book"):
            m["books"].add(str(b.get("book")))
        m["stake"] += float(b.get("stake") or 0)
        m["profit"] += float(b.get("profit") or 0)

    out = {}
    for lane in sorted({m["lane"] for m in merged.values()}):
        plays = sorted([m for m in merged.values() if m["lane"] == lane], key=lambda x: x["when"])
        out[lane] = _block(plays)
        half = len(plays) // 2
        if half:
            out[lane]["first_half"] = _block(plays[:half])
            out[lane]["second_half"] = _block(plays[half:])
    return {"by_lane": out, "unresolved": unresolved, "unresolved_n": len(unresolved),
            "window_et_from": WINDOW_ET, "basis": "settled bot fills; partials merged; manual excluded"}


def _block(plays):
    n = len(plays)
    w = sum(1 for p in plays if p["result"] == "W")
    lo = sum(1 for p in plays if p["result"] == "L")
    pu = sum(1 for p in plays if p["result"] == "P")
    dollars = round(sum(p["profit"] for p in plays), 2)
    staked = round(sum(p["stake"] for p in plays), 2)
    units = [p["profit"] / p["stake"] for p in plays if p["stake"]]
    u = round(sum(units), 4) if units else None
    conf = sum(1 for p in plays if "registry" in p.get("srcs", set()))
    xv = sum(1 for p in plays if len(p.get("books", set())) > 1)
    return {"n": n, "W": w, "L": lo, "P": pu, "record": f"{w}-{lo}" + (f"-{pu}" if pu else ""),
            "confirmed_by_registry": conf, "attributed_by_tag_only": n - conf, "cross_venue": xv,
            "dollars_pnl": dollars, "dollars_staked": staked,
            "roi_pct": (round(100 * dollars / staked, 2) if staked else None),
            "units": u, "units_per_play": (round(u / len(units), 4) if units else None),
            "from": plays[0]["when"] if plays else None, "to": plays[-1]["when"] if plays else None}


def play(b):
    st = b.get("stake") or 0
    res = b.get("result")
    units = round((b.get("profit") or 0) / st, 2) if res in ("W", "L", "P") and st else None
    t = b.get("teams") or []
    return {"game": b.get("game") or "", "bet": b.get("bet") or "", "book": b.get("book") or "",
            "price": b.get("price"), "result": res, "open": bool(b.get("open") and not res), "units": units,
            "start": b.get("game_start") or "", "settled": b.get("settled") or "",
            "seen": b.get("first_seen") or "",
            "state": b.get("g_state") or "", "detail": b.get("g_detail") or "",
            "teams": [{"n": x.get("name"), "s": x.get("score")} for x in t] if len(t) == 2 else None,
            "final": bool(b.get("teams_final"))}


def registry_lanes():
    """key -> lane name from the bot's PRIVATE GitHub registry (the source of truth; Gmail is only the backup).
    The store keeps about 4 days, so it cannot label older plays. Returns {} when unreadable."""
    out = {}
    try:
        import executor as ex
        import registry as reg
        for row in reg.rows() or []:
            if not row.get("key"):
                continue
            d = lambda x: x if isinstance(x, dict) else {}   # some rows carry False/None here
            more = row.get("live_more")
            los = ([d(row.get("live_order")), d(row.get("live_rest"))]
                   + [d(x) for x in (more if isinstance(more, list) else [])])
            if any(lo.get("status") == "placed" and lo.get("order_id") and not lo.get("intent")
                   and not lo.get("voided") for lo in los):
                safe = dict(row, live=d(row.get("live")), play=d(row.get("play")))   # lane_of() calls .get on both
                out[row["key"]] = ex.LANE_NAME.get(ex.lane_of(safe), "LANE 1")
    except Exception as e:
        print(f"registry unreadable ({type(e).__name__}: {str(e)[:90]}); lanes fall back to the tracker own tags")
    return out


SEC = [("LANE 1", "Lane 1"), ("R1", "R1"), ("BETS BOARD", "Bets Board v4")]
ENTRY = re.compile(r"^\((?:ids?)\s[^)]*\)\s+(\d{4})-(\d\d-\d\d)\s+(.+?)\s+@\s+(.+?)(?:\s+(?:Under|Over)\s|,\s|\s+-\s|\s+[-+]\d)")


def parse_muse(text):
    """Trigger list from Muse's 'LIVE BOT RECORD BY TRIGGER' email -> {lane: [(MM-DD, teamA tokens, teamB tokens)]}."""
    out, lane = {}, None
    for ln in text.splitlines():
        t = ln.strip()
        if t.startswith("="):
            lane = next((v for k, v in SEC if k in t.upper()), None)
            if lane:
                out.setdefault(lane, [])
            continue
        m = ENTRY.match(t)
        if m and lane:
            a = tb.toks(m.group(3))
            b = tb.toks(m.group(4))
            if a and b:
                out[lane].append((m.group(2), a, b))
    return out


CI_FRAME = ("95% CI on units/play (profit/stake, flat 1u at the fill price): fully above 0 = proven; "
            "fully below 0 = kill territory; crossing 0 = unproven, keep collecting.")

CI_CAVEAT = ("The last-20 window is re-read every night, so it is NOT a 95% test: checking a rolling "
             "window daily makes an eventual 'fully above 0' on a flat lane likely rather than rare. "
             "The bar is also asymmetric at n=20 - promote and kill need the same distance from 0, but "
             "promoting is the side that puts money at risk. PETER'S RULING, Nov 25 2026: the ALL-TIME "
             "interval governs statistical qualification; last-20 is supporting evidence and never "
             "qualifies a trigger on its own. 50-play minimum stands.")


def units_ci(plays, last=None, z=1.96):
    """Mean units/play with its 95% confidence interval. Peter's ruling, Nov 25 2026.

    Units here are profit/stake per play - flat 1u risked at the fill price - which is the
    convention this export already uses, so these never need rebasing against the last-50 report.

    A mean with no spread is an overcall: at these sample sizes a positive number usually cannot be
    told from zero, and the interval is what says so. n<2 has no spread at all, so it gets no
    interval and no verdict rather than a fabricated one.

    Only RESULTED plays count (units is None while a play is open), and last-20 means the twenty
    most recent by start time, not the first twenty the tracker happens to list."""
    u = [p["units"] for p in sorted(plays, key=lambda p: (p.get("start") or p.get("seen") or ""), reverse=True)
         if p.get("units") is not None]
    if last:
        u = u[:last]
    n = len(u)
    if n < 2:
        return {"n": n, "mean": (round(float(u[0]), 4) if n else None), "sd": None,
                "lo": None, "hi": None, "verdict": "unproven (no spread at n<2)"}
    mean = sum(u) / n
    sd = (sum((x - mean) ** 2 for x in u) / (n - 1)) ** 0.5     # sample SD: n-1, not n
    half = z * sd / (n ** 0.5)
    lo, hi = mean - half, mean + half
    return {"n": n, "mean": round(mean, 4), "sd": round(sd, 4), "lo": round(lo, 4), "hi": round(hi, 4),
            "verdict": "proven" if lo > 0 else "kill territory" if hi < 0 else "unproven"}


def muse_triggers():
    """Newest Muse email, read from Gmail (Muse sends it; the export only reads). None when absent or unparsable,
    so the built-in list is used and the page says so."""
    try:
        import executor as ex
        M = ex.imap_open()
        ids = ex.gsearch(M, 'newer_than:3d "LIVE BOT RECORD BY TRIGGER"')
        if not ids:
            ex.imap_close(M)
            return None, "no Muse email in the last 3 days"
        typ, data = M.uid("FETCH", sorted(ids, key=int)[-1], "(RFC822)")
        ex.imap_close(M)
        raw = data[0][1]
        import email as _e
        msg = _e.message_from_bytes(raw)
        got = parse_muse(ex.body_text(raw))
        n = sum(len(v) for v in got.values())
        if n < 5:
            return None, f"Muse email unparsed ({n} games)"
        return got, "Muse email of " + str(msg.get("Date") or "")[:16]
    except BaseException as e:   # SystemExit when Gmail is not configured
        return None, f"Muse email unreadable ({type(e).__name__})"


def trigger_plays(rows, triggers=None):
    """One play per ruled game: every tracker row for that game (any source) is merged, net profit decides W/L.
    Returns ({lane: [plays]}, used row ids, counts). Record is RECOMPUTED from the tracker, not copied."""
    from datetime import datetime, timedelta
    out, used, miss = {k: [] for k in (triggers or TRIGGERS)}, set(), []
    for lane, games in (triggers or TRIGGERS).items():
        for md, a, b in games:
            A, B = (a if isinstance(a, set) else {a}), (b if isinstance(b, set) else {b})
            d0 = datetime.strptime("2026-" + md, "%Y-%m-%d")
            days = {(d0 + timedelta(days=x)).strftime("%Y-%m-%d") for x in (-1, 0, 1)}
            hit = [r for r in rows if not str(r.get("source") or "").startswith("Peter (Hard Rock") and str(r.get("game_start") or r.get("settled") or r.get("first_seen") or "")[:10] in days
                   and (A & tb.toks(r.get("game") or "")) and (B & tb.toks(r.get("game") or ""))]
            if not hit:
                miss.append((lane, md, a, b))
                continue
            for r in hit:
                used.add(id(r))
            st = sum(r.get("stake") or 0 for r in hit)
            pr = sum(r.get("profit") or 0 for r in hit if r.get("result"))
            settled = all(r.get("result") for r in hit)
            top = max(hit, key=lambda r: r.get("stake") or 0)
            pl = play(top)
            srcs = {(r.get("source") or "") == "bot" for r in hit}
            pl.update({"result": ("W" if pr > 0 else "L" if pr < 0 else "P") if settled else None,
                       "open": not settled, "units": round(pr / st, 2) if settled and st else None,
                       "how": "recap ledger trigger", "by": "bot" if srcs == {True} else "hand" if srcs == {False} else "mixed",
                       "rows": len(hit)})
            out[lane].append(pl)
    return out, used, miss


def main():
    st = tracker_store.load()
    raw = copy.deepcopy(st.get("bets") or {})
    tb.mark_manual_dups(raw)
    rows = tb.group_fills([b for b in raw.values() if not b.get("dup_of")])
    from collections import Counter   # counts only: which source labels the tracker really uses
    print("source labels (all rows):", dict(Counter(str(b.get("source")) for b in rows)))
    print("lane tags (all rows):", dict(Counter(str(b.get("lane")) for b in rows)))
    print("bot-only vs lane tag:", dict(Counter(str(b.get("lane")) for b in rows if b.get("source") == "bot")))
    out = {k: [] for k in LANES.values()}
    out["Unattributed"] = []
    mt, msrc = muse_triggers()
    print("trigger list source:", msrc, {k: len(v) for k, v in (mt or {}).items()})
    tp, used, miss = trigger_plays(rows, mt)
    for k, v in tp.items():
        out[k].extend(v)
    print("trigger games matched:", {k: len(v) for k, v in tp.items()}, "| unmatched:", len(miss))
    print("trigger record (W-L, recomputed):", {k: f"{sum(1 for p in v if p['result']=='W')}-{sum(1 for p in v if p['result']=='L')}" for k, v in tp.items()})
    print("unmapped bot rows (day | game | result):", sorted(
        (str(b.get("game_start") or b.get("settled") or b.get("first_seen") or "")[5:10], str(b.get("game")), str(b.get("result")))
        for b in rows if (b.get("source") or "") == "bot" and id(b) not in used)[:30])
    print("Toronto/Philadelphia rows:", [(b.get("source"), b.get("result"), bool(b.get("open"))) for b in rows if {"toronto", "philadelphia"} <= tb.toks(b.get("game") or "")])
    trig_ci = {k: {"all_time": units_ci(v), "last_20": units_ci(v, last=20)} for k, v in tp.items()}
    print("trigger CI sample sizes (counts only):", {k: (c["all_time"]["n"], c["last_20"]["n"]) for k, c in trig_ci.items()})
    keylane = registry_lanes()
    perf = performance(rows, keylane)
    print("performance: lanes", {k: v["record"] for k, v in perf["by_lane"].items()},
          "| unresolved", perf["unresolved_n"], "| from", perf["window_et_from"])   # counts only
    how = {"tracker tag": 0, "registry": 0, "none": 0}
    for b in rows:
        if (b.get("source") or "") != "bot" or id(b) in used:
            continue
        lane, src = b.get("lane"), "tracker tag"
        if not lane:
            lane = next((v for k, v in keylane.items() if tb.bot_match(b, {k})), None)
            src = "registry"
        # No date-based inference any more: bot-tagged rows the recap ledger does not list stay Unattributed.
        if not lane:
            src = "none"
        how[src] += 1
        pl = play(b)
        pl["how"] = src
        out[LANES.get(lane, "Unattributed")].append(pl)
    for k in out:
        out[k].sort(key=lambda p: p["start"] or p["seen"], reverse=True)
        out[k] = out[k][:80]
    doc = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "lanes": out,
           "trigger_src": msrc if mt else "built-in list (" + msrc + ")",
           "trigger_ci": trig_ci, "ci_frame": CI_FRAME, "ci_caveat": CI_CAVEAT,
           "performance": perf}
    json.dump(tb.enc(doc), open(OUT, "w"))
    print("lane source:", how)
    print("exported plays per lane:", {k: len(v) for k, v in out.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
