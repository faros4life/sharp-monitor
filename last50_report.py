#!/usr/bin/env python3
"""DAILY LAST-50 REPORT - deterministic, no model in the loop (Peter, 13 Nov).

For every test whose per-play records are readable in this repo, take the LAST 50 graded plays
(one play = game + market + side, first alert only), split 25 older / 25 newer, and report units,
ROI, standardized CLV and n for each half and overall. CLV is the ONE adopted basis only:
(Pinnacle no-vig close prob x net entry decimal AFTER FEES - 1) x 100, via clv_scorecard.std_clv
and clv_std. No stored CLV field is read. Rows without a usable close are EXCLUDED AND COUNTED,
never substituted. Where a test has no standard CLV the CLV cell says "n/a" and the test cannot
be called a pass.

Read-only: no bet, no rule, no threshold, no registry change. Flat 1u at the logged price, so
the output carries units and percentages only - no dollars, stakes or balances.
Tests whose data is not in these files are listed UNANSWERED with the reason.

Verdict ladder (policy of 11 Nov): n < 50 -> NO VERDICT. Else CLEAR FAIL only if the units CI sits
below zero; POTENTIAL PASS only if both halves are positive on units AND on certified CLV AND the
units CI sits above zero; everything else CONTINUE TESTING. A 50-play window is noisy, so every
units figure prints its 95% CI.
"""
import csv
import io
import json
import os
import random
import re
from datetime import datetime, timedelta
import statistics as st
import sys
from collections import Counter

import clv_scorecard as sc
import verdict_core as VC

N = 50
SEED = 20261113
L = []


def say(t=""):
    L.append(t)
    if os.environ.get("LAST50_PRINT") == "1":   # public Actions log: counts only, so print only when asked locally
        print(t)


def load(p):
    try:
        d = json.load(open(p))
    except Exception:
        return None
    if isinstance(d, list):
        return d
    for k in ("alerts", "bets"):
        if isinstance(d, dict) and isinstance(d.get(k), list):
            return d[k]
    return d


def am_from_prob(p):
    try:
        p = float(p)
    except (TypeError, ValueError):
        return None
    if not 0 < p < 1:
        return None
    return round(100 * (1 - p) / p) if p < 0.5 else -round(100 * p / (1 - p))


def unit_of(am, res):
    if am is None or res not in ("W", "L"):
        return None
    return (am / 100 if am > 0 else 100 / abs(am)) if res == "W" else -1.0


def ci_mean(xs):
    """95% bootstrap CI of the mean, seeded so the same data prints the same interval."""
    if len(xs) < 2:
        return None
    rnd = random.Random(SEED)
    ms = sorted(st.mean(rnd.choices(xs, k=len(xs))) for _ in range(2000))
    return ms[50], ms[1949]


def window(rows):
    """Dedupe to one play per key (first alert), order by time, keep the last N graded."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["ts"]):
        if r["res"] not in ("W", "L", "P") or r["key"] in seen:
            continue
        seen.add(r["key"])
        out.append(r)
    return out[-N:], len(out)


def half_stats(xs):
    graded = [r for r in xs if r["res"] in ("W", "L")]
    us = [unit_of(r["am"], r["res"]) for r in graded]
    us = [u for u in us if u is not None]
    clvs = [r["clv"] for r in xs if r.get("clv") is not None]
    ex = [r for r in xs if r.get("us_exec", True)]          # s7 operational population (all rows when unmarked)
    ex_g = [r for r in ex if r["res"] in ("W", "L")]
    ex_u = [u for u in (unit_of(r["am"], r["res"]) for r in ex_g) if u is not None]
    pcl = [r["pclv"] for r in xs if r.get("pclv") is not None]
    return {"n": len(xs), "w": sum(1 for r in xs if r["res"] == "W"),
            "l": sum(1 for r in xs if r["res"] == "L"), "units": sum(us),
            "roi": (100 * sum(us) / len(us)) if us else None, "us": us,
            "clv": st.mean(clvs) if clvs else None, "clv_n": len(clvs), "clv_ci": ci_mean(clvs),
            "clv_pos_pct": (100 * sum(1 for c in clvs if c > 0) / len(clvs)) if clvs else None,
            "pclv": st.mean(pcl) if pcl else None, "pclv_n": len(pcl),
            "exec_n": len(ex), "exec_w": sum(1 for r in ex if r["res"] == "W"), "exec_l": sum(1 for r in ex if r["res"] == "L"),
            "exec_units": sum(ex_u), "exec_roi": (100 * sum(ex_u) / len(ex_u)) if ex_u else None,
            "pclv_src": next((r.get("pclv_src") for r in xs if r.get("pclv") is not None), None)}


def fmt(h):
    roi = "n/a" if h["roi"] is None else f"{h['roi']:+.1f}%"
    clv = "n/a" if h["clv"] is None else (f"{h['clv']:+.2f}% (n {h['clv_n']}, beat close {h['clv_pos_pct']:.0f}%"
                                          + (f", 95% CI [{h['clv_ci'][0]:+.2f}, {h['clv_ci'][1]:+.2f}]" if h.get("clv_ci") else "") + ")")
    if h.get("exec_n") is not None and h["exec_n"] != h["n"]:
        clv += (f" | coverage {h['clv_n']}/{h['exec_n']} US-executable, {h['clv_n']}/{h['n']} whole population"
                f" | executable subset {h['exec_w']}-{h['exec_l']} {h['exec_units']:+.2f}u")
    pv = "" if not h.get("pclv_n") else f" | provisional economic CLV, NOT certified: {h['pclv']:+.2f}% (n {h['pclv_n']})"
    return f"n {h['n']:2d} | {h['w']}-{h['l']} | {h['units']:+6.2f}u | ROI {roi} | CERTIFIED ECONOMIC CLV {clv}{pv}"


def verdict(w, h1, h2, ho):
    if len(w) < N:
        return "NO VERDICT (n<50)"
    ci = ci_mean(ho["us"])
    if ci and ci[1] < 0:
        return "CLEAR FAIL"
    den = ho.get("exec_n", ho["n"])   # CLV_STANDARD.md s7 (14 Nov): eligible US-executable rows are the denominator
    if ho["clv_n"] < 0.8 * den:
        # without certified CLV on 80%+ of the executable window there is nothing to qualify on
        return f"INSUFFICIENT EVIDENCE (certified economic CLV {ho['clv_n']}/{den} executable, {ho['clv_n']}/{ho['n']} all)"
    cc = ho.get("clv_ci")
    if cc and cc[1] < 0:
        # SCORECARD.md: CLEAR FAIL also on "a precise and representative certified-CLV CI excluding zero negative"
        # (representative = certified on 80%+ of the EXECUTABLE window, s7, checked above)
        return f"CLEAR FAIL (certified economic CLV 95% CI {cc[0]:+.2f} to {cc[1]:+.2f}, below zero)"
    clv_ok = all(h["clv"] is not None and h["clv"] > 0 and h["clv_n"] >= 0.8 * h.get("exec_n", h["n"]) for h in (h1, h2))
    if ci and ci[0] > 0 and h1["units"] > 0 and h2["units"] > 0 and clv_ok:
        return "POTENTIAL PASS"
    return "CONTINUE TESTING"


PASSES = {}
PASS_LOG = "scorecard/passes_notified.json"


def notify_passes(passes):
    """Email Peter once per test the first day it is PROVEN ON ROI (and again if it drops out and comes back).
    Telegram is off (Dec 21); email only. Units/percent only, no dollars."""
    import registry
    seen, why = registry.read_json(PASS_LOG)
    seen = seen if isinstance(seen, dict) else {}
    new = {k: v for k, v in passes.items() if k not in seen}
    gone = [k for k in seen if k not in passes]
    if not new and not gone:
        print(f"passes: {len(passes)} proven on ROI, none new")
        return True
    if new:
        body = ["PROVEN ON ROI (50+ plays, both halves up, per-play units 95% CI above zero). Paper result - nothing goes live without your OK.", ""]
        for k, v in new.items():
            body.append(f"{k}\n  {v['n']} plays {v['window']} | {v['units']:+.2f}u | ROI {v['roi']:+.1f}% | per-play CI {v['ci'][0]:+.3f}..{v['ci'][1]:+.3f} | CLV-based verdict: {v['verdict']}")
        body += ["", "Epaminondas Goranites", "Sent by Claude"]
        import executor as ex
        ex.send("PASS - " + ", ".join(new)[:150], "\n".join(body))
    for k in gone:
        seen.pop(k)
    seen.update({k: v["window"] for k, v in new.items()})
    ok = registry.put_json(PASS_LOG, seen, message="scorecard passes notified")
    print(f"passes: {len(new)} new emailed, {len(gone)} dropped out; state write {'ok' if ok else 'FAILED'}")
    return ok


def report(name, rows, note="", frozen=False):
    """One block per test. Returns (status, csv rows)."""
    w, total = window(rows)
    say("")
    say(f"{name}" + ("   [FROZEN - closed test, read-only regrade]" if frozen else ""))
    if note:
        say(f"  {note}")
    if not w:
        say("  UNANSWERED: no graded plays in the data this report can read")
        return "UNANSWERED", []
    h = len(w) // 2
    h1, h2, ho = half_stats(w[:h]), half_stats(w[h:]), half_stats(w)
    ci = ci_mean(ho["us"])
    say(f"  window: last {len(w)} of {total} graded plays | {w[0]['ts'][:10]} to {w[-1]['ts'][:10]}")
    say(f"  H1 (older)   {fmt(h1)}")
    say(f"  H2 (newer)   {fmt(h2)}")
    say(f"  OVERALL      {fmt(ho)}")
    if ci:
        say(f"  per-play units 95% CI [{ci[0]:+.2f}, {ci[1]:+.2f}] (n {len(ho['us'])})")
    v = verdict(w, h1, h2, ho)
    if len(w) >= N and ci and ci[0] > 0 and h1["units"] > 0 and h2["units"] > 0:
        # Dec 21 (Peter: "You will tell me when something passes"): PROVEN ON ROI - 50+ plays, both halves up, and the
        # per-play units 95% CI entirely above zero. Recorded whatever the CLV-based verdict says (ROI decides).
        PASSES[name] = {"n": len(w), "units": round(ho["units"], 2), "roi": round(100 * ho["units"] / max(1, ho["n"]), 1),
                        "ci": [round(ci[0], 3), round(ci[1], 3)], "verdict": v, "window": f"{w[0]['ts'][:10]}..{w[-1]['ts'][:10]}"}
    full = ho["clv"] is not None and ho["clv_n"] >= 0.8 * ho.get("exec_n", ho["n"])
    status = "ANSWERED" if len(w) >= N and full else "PARTIAL"
    say(f"  STATUS {status} | VERDICT {v} | CONFIDENCE {confidence(ho['n'], ho['clv_n'], ho.get('exec_n'))}")
    if ho["clv"] is None:
        say("  economic CLV: n/a - no standard (Pinnacle same-line, after-fee) close on these rows; cannot pass")
    elif ho["clv_n"] < ho["n"]:
        say(f"  economic CLV coverage {ho['clv_n']}/{ho['n']} rows usable; the rest are EXCLUDED, not estimated")
    out = [{"test": name, "half": "H1" if i < h else "H2", "ts": r["ts"], "game": r["game"],
            "price_am": r["am"], "result": r["res"], "certified_clv_pct": ("" if r["clv"] is None else round(r["clv"], 3)),
            "provisional_clv_pct_not_certified": ("" if r.get("pclv") is None else round(r["pclv"], 3)),
            "provisional_source": r.get("pclv_src") or ""}
           for i, r in enumerate(w)]
    return status, out


# --------------------------------------------------------------------------- populations
# 16 Nov (Peter): "clv" on a row is CERTIFIED Pinnacle CLV only. Anything else lives in "pclv", labelled by source,
# and never reaches a CLV heading, a verdict or a confidence grade.
PROV_ALERT = "provisional: live feed read 5-30 min before start, line not verified (clv_verified False)"
PROV_VENUE = "not Pinnacle: the alerting venue's own last pregame price"


def liq_certified(rows, path="liquidity/clv_certified.json", field="aid", keep=False):
    """16 Nov: certified Pinnacle CLV from liq_clv_certify (cache-only, clv_obs_audit waterfall) onto LIQ rows.
    Applied ONLY to LIQ-SMALL and LIQ-BOT. A row without a certified entry keeps clv None; its venue close stays
    in pclv, labelled. Returns new row dicts; the inputs and their W-L/units are untouched."""
    try:
        cert = (json.load(open(path)) or {}).get("certified") or {}
    except (OSError, ValueError):
        cert = {}
    try:
        rej = (json.load(open(path)) or {}).get("rejected") or {}
    except (OSError, ValueError):
        rej = {}
    out = []
    for r in rows:
        c = cert.get(r.get(field) or "")
        fill = c and c.get("clv_pct") is not None and not (keep and r.get("clv") is not None)
        o = dict(r, clv=c["clv_pct"]) if fill else dict(r)
        # CLV_STANDARD.md s7: a venue that cannot be bet from the US is outside the operational denominator.
        # ONLY that exact class; a missing close on an executable venue stays in as a genuine gap.
        why = str(rej.get(r.get(field) or "") or "")
        o["us_exec"] = not (why.startswith("VENUE_NOT_PRICEABLE") and "not tradeable from the US" in why)
        out.append(o)
    return out


STEAM_CLASSES = ("HR OVERS", "HR UNDERS", "HR SPREADS", "PX SPREADS")


def steam_class_rows(strategy):
    """Dec 22 (Peter: "we need to work off same data"): the STEAM paper classes exactly as steam_paper.py records and grades
    them (registry health/steam_paper.json, first alert per game only) - the records Muse reports on - so the scorecard
    and Muse read one data set. Price is the class's own after-fee price; result is steam_paper's own grade."""
    try:
        import registry
        d, _w = registry.read_json("health/steam_paper.json")
    except Exception:
        return []
    it = (d or {}).get("items") or []
    it = list(it.values()) if isinstance(it, dict) else it
    out = []
    for x in it:
        if not x.get("first") or x.get("strategy") != strategy or x.get("result") not in ("W", "L", "P"):
            continue
        out.append({"ts": x.get("alert_utc"), "key": x.get("gm") or x.get("game"), "game": x.get("game"),
                    "am": x.get("price_after_fee") if x.get("price_after_fee") is not None else x.get("price"),
                    "res": x["result"], "lg": x.get("league"), "kind": x.get("market"), "book": x.get("venue"),
                    "clv": x.get("certified_clv_pct"), "bet": x.get("bet")})
    if not os.environ.get("ROTATION_EXPORT"):
        have = {r["key"] for r in out}
        out += [r for r in steam_history(strategy, (d or {}).get("forward_from") or "2026-12-18T02:00:00Z") if r["key"] not in have]
    out.sort(key=lambda r: str(r["ts"]))
    return out


POLL30_FROM = "2026-12-24T18:09:00Z"      # Dec 24 (Peter: "DO IT WE HAVE THE CREDITS"): the feed went from 60- to 30-second checks


def nba_reversal_rows():
    """Jan 1, 2027: exec_evidence.nba_reversals over every sharp alert on file, graded at the recorded fade price after fees."""
    import exec_evidence as ee
    return [{"ts": str(b["alert_utc"]), "key": f"{b['game']}|{b['start_utc']}", "game": b.get("game"), "am": b["price_after_fee"], "res": b["result"],
             "lg": "NBA", "kind": "tot", "book": b.get("book_key"), "clv": None, "bet": b["bet"], "lead_min": _lead_min(b.get("alert_utc"), b.get("start_utc"))}
            for _, b in ee.nba_reversals(sharp_alerts()) if b["result"]]


def college_over_rows():
    """Jan 1, 2027: exec_evidence's COLLEGE OVERS rule over every sharp alert on file, first qualifying alert per game."""
    import exec_evidence as ee
    import steam_paper as sp
    seen, out = set(), []
    for x in sorted(sharp_alerts(), key=lambda a: str(a.get("alert_utc") or "")):
        q = ee.college_over(x)
        if not q or sp.gm_key(x) in seen:
            continue
        seen.add(sp.gm_key(x))
        if x.get("result") in ("W", "L", "P"):
            out.append({"ts": str(x["alert_utc"]), "key": sp.gm_key(x), "game": x.get("game"), "am": q[1], "res": x["result"], "lg": "NCAAB",
                        "kind": "tot", "book": "hardrockbet", "clv": None, "bet": x.get("bet"), "lead_min": _lead_min(x.get("alert_utc"), x.get("start_utc"))})
    return out


def late_under_rows():
    """Dec 24: exec_evidence's LATE UNDER rule over every sharp alert on file (first signal per game + total, Hard Rock Under,
    edge > 0 vs Pinnacle fair, both pricing flags, pregame)."""
    import steam_paper as sp
    seen, out = set(), []
    for x in sorted(sharp_alerts(), key=lambda a: str(a.get("alert_utc") or "")):
        at = str(x.get("alert_utc") or "")
        if not at or at >= str(x.get("start_utc") or "") or not (
                x.get("pricing_bettable") is True and x.get("executable_book") is True) or sp.gm_key(x) in seen:
            continue
        seen.add(sp.gm_key(x))
        if sp.strategy(x) == "HR UNDERS" and (x.get("edge_pct") or -9) > 0 and x.get("result") in ("W", "L", "P"):
            out.append({"ts": at, "key": sp.gm_key(x), "game": x.get("game"),
                        "am": x.get("price_after_fee") if x.get("price_after_fee") is not None else x.get("price"),
                        "res": x["result"], "lg": x.get("sport"), "kind": x.get("kind"), "book": x.get("book_key"),
                        "edge": float(x["edge_pct"]), "clv": None, "bet": x.get("bet"), "lead_min": _lead_min(x.get("alert_utc"), x.get("start_utc"))})
    return out


def paper_certified(rows, path="paper/clv_certified.json"):
    """17 Nov: certified Pinnacle CLV from paper_clv_certify (cache-only, same waterfall) onto the other paper tests,
    keyed by each row's "pid". Fills clv ONLY where the row has none; provisional values stay in pclv, labelled.
    A missing close is never a zero. s7: Polymarket Global rows leave the operational denominator, nothing else."""
    return liq_certified(rows, path, field="pid", keep=True)


def _lead_min(at, start, given=None):
    """Dec 16: minutes from the alert to the start, so a walk-forward test knows when the result could exist
    (known_time.py). None when neither the start nor a stored lead is available - then the row is never 'known'."""
    try:
        return (datetime.fromisoformat(str(start).replace("Z", "+00:00"))
                - datetime.fromisoformat(str(at).replace("Z", "+00:00"))).total_seconds() / 60
    except Exception:
        try:
            return float(given)
        except (TypeError, ValueError):
            return None


def sharp_alerts():
    """Dec 24: alerts.json (last 45 days) plus the archived older plays. The rotation's locked input stays as registered."""
    live = load("alerts.json") or []
    if os.environ.get("ROTATION_EXPORT"):
        return live
    import sharp_archive
    return sharp_archive.merged(live)


def steam_history(strategy, before):
    """Dec 24: the same paper-class rule (steam_paper: pregame, both pricing flags, first signal per game + market) on the
    alerts from before the paper store began, so a class is never judged on its forward plays alone."""
    import steam_paper as sp
    seen, out = set(), []
    for x in sorted(sharp_alerts(), key=lambda a: str(a.get("alert_utc") or "")):
        at = str(x.get("alert_utc") or "")
        if not at or at >= before or at >= str(x.get("start_utc") or "") or not (
                x.get("pricing_bettable") is True and x.get("executable_book") is True) or sp.gm_key(x) in seen:
            continue
        seen.add(sp.gm_key(x))
        if sp.strategy(x) == strategy and x.get("result") in ("W", "L", "P"):
            out.append({"ts": at, "key": sp.gm_key(x), "game": x.get("game"),
                        "am": x.get("price_after_fee") if x.get("price_after_fee") is not None else x.get("price"),
                        "res": x["result"], "lg": x.get("sport"), "kind": x.get("kind"), "book": x.get("book_key"),
                        "clv": None, "bet": x.get("bet")})
    return out


def sharp_rows():
    S = sharp_alerts()
    rows = []
    for x in S:
        if not isinstance(x, dict) or x.get("result") not in ("W", "L", "P"):
            continue
        am = x.get("price_after_fee") if x.get("price_after_fee") is not None else x.get("price")
        c = sc.std_clv(x.get("close_fair_prob"), am, x.get("book_key"))
        cert = x.get("clv_verified") is True     # 16 Nov: the writer marks a live feed read PROVISIONAL (False)
        g = frozenset(sc.toks(x.get("game")))
        rows.append({"ts": str(x.get("alert_utc") or ""), "game": x.get("game") or "", "am": am,
                     "res": x["result"], "clv": c if cert else None, "pclv": None if cert else c,
                     "pclv_src": PROV_ALERT, "sent": bool(x.get("sent_to_phone")),
                     "pid": f"sharp|{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}|{x.get('book_key')}",
                     "lg": x.get("sport"), "kind": x.get("kind"), "bet": str(x.get("bet") or ""),
                     "book": x.get("book_key"),   # Dec 22 (Muse/GPT): the pricing venue, blank in the export before
                     "quote_age_s": x.get("book_quote_age_s"),
                     "lead_min": _lead_min(x.get("alert_utc"), x.get("start_utc"), x.get("minutes_before_start")),
                     "key": (str(x.get("alert_utc") or "")[:10], g, str(x.get("kind")), str(x.get("bet") or ""))})
    return rows


def cbb_kalshi_dogs(S, first_only=True):
    """Dec 22: research_scorecard.TRIGGERS["CBB KALSHI UNDERDOGS"] - NCAAB, Kalshi-priced, spread underdog (+points).
    first_only (GOVERNING, Peter Dec 22 after GPT reconciled 43 vs 48): the signal must be the FIRST sharp signal on its
    game + market (any book, any side); a Kalshi dog that comes after an earlier signal on that game + market belongs to
    the all-signals variant, tracked separately. Reproduces 42 of GPT's 43 games; the last game is an open item."""
    import re as _re
    isdog = lambda r: (r.get("lg") == "NCAAB" and str(r.get("book") or "").lower() == "kalshi"
                       and _re.search(r"\s\+\d", r.get("bet") or "") and "ML" not in (r.get("bet") or ""))
    if not first_only:
        return sorted((r for r in S if isdog(r)), key=lambda r: r["ts"])
    seen, out = set(), []
    for r in sorted((r for r in S if r.get("lg") == "NCAAB"), key=lambda r: r["ts"]):
        k = (r["key"][1], r["key"][2])
        if k in seen:
            continue
        seen.add(k)
        if isdog(r):
            out.append(r)
    return out


def archived_alerts(dirpath="liquidity/alerts_archive"):
    """Dec 10: alerts the live export dropped after 60 days (liquidity_monitor.roll_alerts). Union them back so no
    graded result leaves a record. Never read by any lane."""
    import glob
    out = []
    for p in sorted(glob.glob(os.path.join(dirpath, "*.json"))):
        d = load(p)                    # load() returns the "alerts" list itself for an {"alerts": [...]} file
        out += d if isinstance(d, list) else ((d or {}).get("alerts") or [])
    return out


def with_archive(live):
    """Live export first (it carries the newest results), then archived alerts it no longer holds."""
    live = list(live or [])
    have = {(x.get("key"), x.get("alerted_utc")) for x in live if isinstance(x, dict)}
    return live + [x for x in archived_alerts() if (x.get("key"), x.get("alerted_utc")) not in have]


def liq_rows():
    Q = with_archive(load("liquidity/alerts.json") or [])
    rows = []
    for x in Q:
        if not isinstance(x, dict) or x.get("result") not in ("W", "L", "P") or x.get("artifact") or x.get("close_suspect"):
            continue
        am = x.get("price_american")
        c = sc.std_clv(x.get("close_price"), am, x.get("book"))
        # 16 Nov: close_price is the ALERTING VENUE'S own last pregame price (liquidity_monitor), not Pinnacle.
        rows.append({"ts": str(x.get("alerted_utc") or ""), "game": x.get("game") or "", "am": am,
                     "res": x["result"], "clv": None, "pclv": c, "pclv_src": PROV_VENUE,
                     "aid": f"{x.get('key')}|{x.get('alerted_utc')}",
                     "pid": f"liq|{x.get('key')}|{x.get('alerted_utc')}",
                     "lg": x.get("league"), "mk": x.get("market"),
                     "side": x.get("side"), "book": x.get("book"), "lead": x.get("lead_min"), "lead_min": x.get("lead_min"),
                     "settled": x.get("settled_utc"),
                     "nm": x.get("new_money"),
                     "key": (str(x.get("alerted_utc") or "")[:10], frozenset(sc.toks(x.get("game"))),
                             x.get("market"), x.get("side"))})
    return rows


def bm1_trigger_rows(path="board_move_plays.jsonl", res_path="board_move_results.json"):
    """Dec 16 (Peter, audit item 6): EVERY BM1 trigger the watcher logged - pushed, bot-bet, held, switch-off or skipped
    alike - graded at the Hard Rock price in the trigger, so unfilled and skipped opportunities are tracked too."""
    res = load(res_path) or {}
    out, seen = [], set()
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return out
    for l in lines:
        try:
            x = json.loads(l)
        except ValueError:
            continue
        k = "|".join(str(v) for v in (x.get("gd") or []))
        if not k or k in seen or res.get(k) not in ("W", "L", "P"):
            continue
        seen.add(k)
        try:
            lead = (datetime.fromisoformat(str(x["start_utc"]).replace("Z", "+00:00"))
                    - datetime.fromisoformat(str(x["utc"]).replace("Z", "+00:00"))).total_seconds() / 60
        except Exception:
            lead = None
        out.append({"ts": str(x.get("utc") or ""), "game": x.get("game") or "", "am": x.get("hr_price"), "res": res[k],
                    "clv": None, "pid": f"bm1trig|{k}", "lg": x.get("league"), "kind": x.get("market"),
                    "book": "hardrockbet", "lead_min": lead,
                    "key": (str(x.get("start_utc") or "")[:10], frozenset(sc.toks(x.get("game"))), x.get("market"), x.get("side"))})
    return out


def k12_trigger_rows():
    """Dec 16 (audit item 6): EVERY registered NFL 12K trigger (executor.k12_qualifies, first print per matchup, first
    side) from the liquidity feed and its archive, filled or not, graded at the print's own moneyline price. The live
    lane bets the spread; this is the signal's prospective record, labelled as moneyline."""
    try:
        import k12_signal as K
        trig = K.triggers()
    except Exception:
        return []
    out = []
    for t in trig:
        x = t["x"]
        if x.get("result") not in ("W", "L", "P") or x.get("price_american") is None:
            continue
        out.append({"ts": str(x.get("alerted_utc") or ""), "game": x.get("game") or "", "am": x.get("price_american"),
                    "res": x["result"], "clv": None, "pid": f"k12trig|{x.get('key')}", "lg": "NFL", "kind": "moneyline",
                    "book": x.get("book"), "lead_min": (t["start"] - t["at"]).total_seconds() / 60,
                    "key": (str(x.get("alerted_utc") or "")[:10], frozenset(sc.toks(x.get("game"))), "moneyline", x.get("side"))})
    return out


def lane_rows(name):
    d = (load("lanes/lanes.json") or {}).get(name) or {}
    rows = []
    for k, x in d.items():
        if not isinstance(x, dict) or x.get("result") not in ("W", "L", "P") or not x.get("entered"):
            continue
        am = am_from_prob(x.get("price"))
        rows.append({"lead_min": _lead_min(x.get("snapshot_utc") or x.get("detected_utc"), x.get("start_utc"), x.get("minutes_before_start")), "ts": str(x.get("snapshot_utc") or x.get("detected_utc") or ""), "game": x.get("game") or "",
                     "am": am, "res": x["result"], "clv": None, "pid": f"lane:{name}|{k}",
                     "book": x.get("book"),   # Dec 17: lets bettable() drop Polymarket Global and the scorecard price fees
                     "lg": x.get("league"),   # Dec 17: known-time uses the league's own settle lag, not the slowest sport's
                     "key": (str(x.get("start_utc") or "")[:10], frozenset(sc.toks(x.get("game"))),
                             x.get("market"), x.get("side") or x.get("pulled_side"))})
    return rows


HR1_CURRENT_START = "2026-12-07"   # Dec 10 (Peter): HR1 judged on its current rule (spreads off Dec 7 7:41 AM ET)
HR1_START = "2026-11-18"   # Peter, 18 Nov: "start the hr1 fresh today with 0. We only count live plays."


def hr1_live_rows(acct):
    """HR1's RECORD: Peter's own manual Hard Rock bets tagged source HR1, from 18 Nov forward. Nothing else counts -
    not an alert the rule selected, not a play he passed on. Empty until he places and logs the first one."""
    return [r for r in manual_rows(acct, "HR1") if str(r.get("ts") or "") >= HR1_START]


# Dec 9 (Peter: "Weekly review fix - do it ... one set of numbers"): the review graded HR1 and Street Value from the
# bot's manual-note mirror, which carried 0 of his 46 HR1 games and 0 of his 52 Street Value games. Those two lanes are
# now graded from Muse's tracker CSV - the placed record - which tracker_holds.py copies nightly (settled rows only:
# odds and result, no stakes) to the private runner repo. Unreadable file -> UNANSWERED, never a zero (Nov 19 rule).
TRACKER_RESULTS = "holds/tracker_results.json"
SV_SOURCES = ("Street Value", "Street Value CFB")
_TR = {}


def tracker_results():
    """(settled rows, None) from the private copy of the tracker CSV, or (None, why)."""
    if "v" not in _TR:
        try:
            import registry
            d, why = registry.read_json(TRACKER_RESULTS)
            rows = (d or {}).get("rows") if isinstance(d, dict) else None
            _TR["v"] = (rows, None) if isinstance(rows, list) else (None, why or "no rows in the file")
            if isinstance(d, dict):
                _TR["sent"] = d.get("export_sent_utc")
        except Exception as ex:
            _TR["v"] = (None, f"read failed ({type(ex).__name__})")
    return _TR["v"]


def _bet_side(bet):
    """'Under 140.5 (-110)' -> 'under'; 'Clemson Tigers -2.5' -> 'clemson tigers'. Line and price dropped."""
    b = re.sub(r"\(.*?\)", " ", str(bet or "")).strip().lower()
    b = re.sub(r"\s+[+-]?\d+(\.\d+)?\s*$", "", b).strip()
    b = re.sub(r"\s+(ml|moneyline)$", "", b).strip()
    return "over" if b.startswith("over") else "under" if b.startswith("under") else b


def _am(price):
    try:
        v = int(round(float(str(price).replace("+", "").strip())))
    except (TypeError, ValueError):
        return None
    return v if abs(v) >= 100 else None


def tracker_rows(sources, since=None, rows=None):
    """Settled tracker rows of `sources` as review rows, GAMES 1x: one play per event day + game + side, so a second
    line or a second fill on the same side is the same play (the tracker CSV's own counting). The play is graded 1u
    at its FIRST-placed row's price and result. None when the tracker copy cannot be read."""
    if rows is None:
        rows, _why = tracker_results()
        if rows is None:
            return None
    grp = {}
    for r in sorted((x for x in rows if x.get("source") in sources and x.get("status") in ("WON", "LOST", "PUSH")),
                    key=lambda x: (str(x.get("placed") or ""), str(x.get("event_et") or ""))):
        if since and str(r.get("placed") or "") < since:
            continue
        k = (str(r.get("event_et") or "")[:10], frozenset(sc.toks(r.get("game"))), _bet_side(r.get("bet")))
        grp.setdefault(k, []).append(r)
    out = []
    for k, rs in grp.items():
        r0 = rs[0]
        out.append({"ts": str(r0.get("placed") or ""), "game": f"{r0.get('game')} - {r0.get('bet')}",
                    "am": _am(r0.get("price")), "res": {"WON": "W", "LOST": "L", "PUSH": "P"}[r0["status"]],
                    "clv": None, "book": r0.get("book"), "lg": r0.get("sport"), "key": k, "fills": len(rs)})
    return out


def hr1_alert_rows():
    """DIAGNOSTIC, not a record: alerts matching agree_rules.hr1, graded at the alert price. Peter has bet none of
    these. Kept so the push can be checked against what the rule selects; never reported as HR1's performance."""
    import agree_rules as ar
    rows, seen = [], set()
    for x in sorted(load("alerts.json") or [], key=lambda a: str(a.get("alert_utc") or "")):
        if not isinstance(x, dict) or x.get("result") not in ("W", "L", "P") or not ar.hr1(x)[0]:
            continue
        k = (str(x.get("start_utc"))[:10], frozenset(sc.toks(x.get("game"))), x.get("kind"), ar.side_of(x))
        if k in seen:
            continue
        seen.add(k)
        am = x.get("price_after_fee")
        c = sc.std_clv(x.get("close_fair_prob"), am, x.get("book_key"))
        cert = x.get("clv_verified") is True
        rows.append({"lead_min": _lead_min(x.get("alert_utc"), x.get("start_utc"), x.get("minutes_before_start")), "ts": str(x.get("alert_utc") or ""), "game": x.get("game") or "", "am": am, "res": x["result"],
                     "clv": c if cert else None, "pclv": None if cert else c, "pclv_src": PROV_ALERT,
                     "pid": f"sharp|{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}|{x.get('book_key')}", "key": k})
    return paper_certified(rows)


def board_v4_rows(field="call"):
    """Board V4 (live since 17 Nov 12:40 ET): the V3 call log filtered by executor.board_v4 - a second book confirmed
    the same game, market, side and line at alert time. ONE definition of the gate: the executor's own function."""
    try:
        import board_build as bb
        import executor as ex
        feed = {f"{x.get('key')}|{x.get('alerted_utc')}": x for x in with_archive(bb.load())}
    except Exception:
        return []
    # Dec 10 (Peter, 3:47 PM: "Ensure the backtest and forward grading use this exact live rule, including the 15-minute
    # confirmation and executable pricing requirements"). The live selection (executor.board_plays + board_v4 +
    # the after-fee floor) applied to the frozen calls, step by step:
    #   1. second book at alert time (board_v4, the executor's own function - unchanged);
    #   2. money NOT pulled inside BOARD_CONFIRM_MIN (15) minutes of posting (the bot bets only a call still there then);
    #   3. EXECUTABLE price: a trigger venue the bot trades is graded at its own AFTER-FEE alert price (the live floor);
    #      a Polymarket GLOBAL trigger is confirm-only - it is graded at the best executable venue's after-fee price at
    #      alert time on the SAME line when that is at or better than the floor (where the bot would route it),
    #      and leaves the record when no executable venue had it. Grading stays at the alert-time price.
    out = []
    calls = (load_calls_raw() or {})
    for r in liq_certified(board_rows(field)):
        x = feed.get(r.get("aid") or "")
        if not ex.board_v4(x)[0]:
            continue
        c = calls.get(r.get("aid") or "") or {}
        at = _ts(c.get("at") or r.get("ts"))
        pu = _ts(x.get("pulled_utc")) if x.get("pulled") else None
        if x.get("artifact") or (pu is not None and at is not None and pu < at + timedelta(minutes=ex.BOARD_CONFIRM_MIN)):
            continue
        px = board_exec_price(x, ex)
        if px is None:
            continue
        am, venue = px
        out.append(dict(r, am=am, book=venue, us_exec=True, trigger_book=x.get("book")))
    return out


def _ts(s):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def load_calls_raw():
    try:
        return (json.load(open("board/calls.json")) or {}).get("calls") or {}
    except (OSError, ValueError):
        return {}


def board_exec_price(x, ex):
    """(american after fee, venue) the live bot could take for this board alert at alert time, or None."""
    import board_build as bb
    import clv_ledger as cl
    trig = str(x.get("book") or "").strip().lower()
    fl, _why = ex.board_after_fee_floor(x)
    floor = fl if fl is not None else x.get("price_american")
    if floor is None:
        return None
    if trig not in GLOBAL_PM:
        return int(round(floor)), trig
    fdec = 1 + (floor / 100 if floor > 0 else 100 / -floor)
    best = None
    for b, d in ((x.get("depth_by_book") or {}).items()):
        bk = str(b).strip().lower()
        if bk in GLOBAL_PM or not isinstance(d, dict) or bk not in ("novig", "prophetx", "kalshi", "polymarket_us"):
            continue
        try:
            pr = float(d.get("price"))
            nums = [float(v) for v in re.findall(r"\d+(?:\.\d+)?", str(d.get("label") or ""))]
            same = x.get("line") is not None and any(abs(v - float(x["line"])) < 1e-9 for v in nums)
        except (TypeError, ValueError):
            continue
        dec = bb.after_fee_dec(bk, pr, "NBA", when=x.get("alerted_utc")) if same else None
        if dec and dec >= fdec - 1e-9 and (best is None or dec > best[0]):
            best = (dec, bk)
    return (int(round(cl.dec_to_am(best[0]))), best[1]) if best else None


def board_rows(field="call"):
    """field="call" = the live v3 call; field="v2" = the superseded v2 call, which keeps grading (reg 14)."""
    d = (load("board/calls.json") or {}).get("calls") or {}
    try:   # Nov 17: grade late-finishing calls from the full feeds (same fix the board build now applies)
        import board_build as _bb
        _bb.backfill_results(d, _bb.load())
    except Exception:
        pass
    rows = []
    try:   # Dec 9: the alert's own venue close -> exchange-close CLV (reported beside Pinnacle, never a judge)
        import board_build as _bb2
        _feed = {f"{a.get('key')}|{a.get('alerted_utc')}": a for a in _bb2.load() if isinstance(a, dict)}
    except Exception:
        _feed = {}
    for k, x in d.items():
        if x.get(field) != "PLAY" or x.get("result") not in ("W", "L", "P"):
            continue
        _a = _feed.get(k) or {}
        _pc = sc.std_clv(_a.get("close_price"), x.get("price"), _a.get("book")) if _a.get("close_price") is not None else None
        rows.append({"ts": str(x.get("at") or ""), "game": x.get("game") or "", "am": x.get("price"),
                     "lead_min": _lead_min(x.get("at"), _a.get("start_utc"), _a.get("lead_min")),
                     "settled": _a.get("settled_utc"),
                     "pclv": _pc, "pclv_src": PROV_VENUE if _pc is not None else None,
                     "res": x["result"], "clv": None, "aid": k,   # aid = the source liquidity alert id (key|alerted_utc)
                     "key": (x.get("day"), frozenset(sc.toks(x.get("game"))), x.get("mk"), x.get("side"))})
    return rows


EXCH = ("prophetx", "novig", "kalshi", "polymarket_us", "polymarket.us")
T18 = "2026-11-03T16:45:00Z"   # EDGE2 clock (paper_rules T60); reg 18 is its SENT exchange subset


def misprice_rows():
    """Reg 18 EXCHANGE MISPRICE: a SENT alert priced at an exchange, stated edge_pct >= +2 vs Pinnacle fair after fee,
    bettable pricing only (Polymarket Global is refused), from the EDGE2 clock. Read-only over alerts.json."""
    S = sharp_alerts()
    rows = []
    for x in S:
        if not isinstance(x, dict) or x.get("result") not in ("W", "L", "P") or not x.get("sent_to_phone"):
            continue
        if str(x.get("book_key") or "").lower() not in EXCH or x.get("pricing_bettable") is False:
            continue
        try:
            if float(x.get("edge_pct")) < 2:
                continue
        except (TypeError, ValueError):
            continue
        if str(x.get("alert_utc") or "") < T18:
            continue
        am = x.get("price_after_fee") if x.get("price_after_fee") is not None else x.get("price")
        c_ = sc.std_clv(x.get("close_fair_prob"), am, x.get("book_key"))
        cert = x.get("clv_verified") is True
        rows.append({"lead_min": _lead_min(x.get("alert_utc"), x.get("start_utc"), x.get("minutes_before_start")), "ts": str(x.get("alert_utc") or ""), "game": x.get("game") or "", "am": am, "res": x["result"],
                     "clv": c_ if cert else None, "pclv": None if cert else c_, "pclv_src": PROV_ALERT,
                     "pid": f"sharp|{x.get('alert_utc')}|{x.get('game')}|{x.get('bet')}|{x.get('book_key')}",
                     "key": (str(x.get("alert_utc") or "")[:10], frozenset(sc.toks(x.get("game"))),
                             str(x.get("kind")), str(x.get("bet") or ""))})
    return rows


# --------------------------------------------------------------------------- Board V4 split (Peter, 17 Nov, O19)
CHEAP = ("novig", "prophetx")          # fee ~0 and ~2c: these took every board fill before the correction
MARGINAL = ("kalshi", "polymarket_us", "polymarket.us")   # fee 7-8c: only fillable once the floor is on the same basis
BV4_TITLE = "BOARD V4 SPLIT (O19) - actual after-fee fills, by price basis and by fill venue"


def _grp(rows):
    """(n, W-L, after-fee units, ROI, certified CLV, coverage). Units at the FILL price; a missing close is
    never counted as zero, so coverage is reported beside the mean and never hidden inside it."""
    n = len(rows)
    w = sum(r.get("res") == "W" for r in rows)
    l = sum(r.get("res") == "L" for r in rows)
    u = sc.units(rows)
    rk = 0.0
    for r in rows:
        try:
            d = sc.cl.am_to_dec(float(r["am"]))
            rk += 1 / (d - 1) if d < 2 else 1.0
        except (TypeError, ValueError, KeyError, ZeroDivisionError):
            pass
    c = [r["clv"] for r in rows if r.get("clv") is not None]
    return {"n": n, "w": w, "l": l, "u": u, "roi": (100 * u / rk) if rk else None,
            "clv": (sum(c) / len(c)) if c else None, "cn": len(c)}


def _line(tag, g):
    if not g["n"]:
        return f"  {tag:<34} no fills yet"
    roi = f"{g['roi']:+6.1f}%" if g["roi"] is not None else "     -"
    clv = f"{g['clv']:+.2f}% on {g['cn']}/{g['n']}" if g["clv"] is not None else f"- on 0/{g['n']}"
    return f"  {tag:<34} n {g['n']:>3}  {g['w']}-{g['l']}  {g['u']:+7.2f}u  ROI {roi}  certified economic CLV {clv}"


def board_v4_split(rows):
    """Two comparisons Peter asked for, on SETTLED board fills only. Pure.
    Peter's warning, kept in the output: a worse entry price does not by itself say the marginal fills lose money."""
    rows = [r for r in rows or [] if r.get("res") in ("W", "L", "P")]
    def books_of(r):
        return [str(b).strip().lower() for b in (r.get("books") or [])]
    out = ["", BV4_TITLE,
           "  basis = the board floor this order used: corrected = the trigger venue's own after-fee price (17 Nov on)."]
    out.append(_line("BEFORE the fee correction", _grp([r for r in rows if r.get("fee_basis") is not True])))
    out.append(_line("AFTER the fee correction", _grp([r for r in rows if r.get("fee_basis") is True])))
    out.append("")
    out.append(_line("filled Novig / ProphetX only", _grp([r for r in rows if books_of(r)
                                                           and all(b in CHEAP for b in books_of(r))])))
    out.append(_line("any Kalshi / Polymarket US leg", _grp([r for r in rows if any(b in MARGINAL for b in books_of(r))])))
    out.append(_line("fill venue not recorded", _grp([r for r in rows if not books_of(r)])))
    out.append("  a lower economic CLV on the newly eligible venues is expected from their entry price alone; it does not say")
    out.append("  whether those bets are profitable. Read units and ROI beside it, and the sample size beside both.")
    return out


# --------------------------------------------------------------------------- R1 25-fill checkpoint (registered 17 Nov)
R1_CHECK_N = 25
R1_CHECK_TITLE = f"R1 CHECKPOINT (registered 17 Nov by Peter) - decision at {R1_CHECK_N} unique live settled fills"


def r1_checkpoint(rows, n_target=R1_CHECK_N):
    """One line. Pure: counts unique settled live R1 fills, and states the registered verdict only AT the target.
    Units are at the fill price after fees; CLV counts certified closes only and a missing close is never a zero."""
    rows = [r for r in rows or [] if r.get("res") in ("W", "L", "P")]
    seen, uniq = set(), []
    for r in sorted(rows, key=lambda r: str(r.get("ts") or "")):
        k = r.get("key")
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    n = len(uniq)
    u = sc.units(uniq)
    c = [r["clv"] for r in uniq if r.get("clv") is not None]
    m = (sum(c) / len(c)) if c else None
    head = (f"  {n}/{n_target} unique live settled fills | units {u:+.2f} | certified economic CLV "
            + (f"{m:+.2f}% on {len(c)}" if m is not None else f"- on 0 of {n}"))
    if n < n_target:
        return head + f" | {n_target - n} to go, no decision before then"
    if u <= 0 and (m is not None and m <= 0):
        return head + " | VERDICT: PAUSE FOR REVIEW (units and certified economic CLV both nonpositive)"
    if m is not None and m > 0 and u < 0:
        return head + " | VERDICT: INCONCLUSIVE - certified economic CLV positive, units negative. Peter decides; do NOT extend"
    if m is None:
        return head + " | VERDICT: NO CERTIFIED ECONOMIC CLV at the checkpoint - report coverage, Peter decides"
    return head + " | VERDICT: CONTINUE (units and/or certified economic CLV positive)"


# --------------------------------------------------------------------------- live (reporting ledger)
def live_rows(acct, lane):
    """One row per LIVE BOT PLAY with a confirmed fill and a settled result (live_ledger.account)."""
    return [{"ts": p["t"], "game": p["key"].split("|")[1] if "|" in p["key"] else p["key"], "am": p["am_net"],
             "res": p["res"], "clv": p["clv"], "key": p["key"]}
            for p in acct["plays"] if ll_report_lane(p) == lane and p["res"] in ("W", "L", "P") and p["am_net"] is not None]


def ll_report_lane(p):
    import live_ledger as _ll
    return _ll.report_lane(p)


FILL_IMPLIED_TITLE = "FILL-IMPLIED ECONOMIC CLV - live plays priced at what the venues actually FILLED"


def fill_implied_block(acct):
    """Its OWN measure, reported beside the certified basis and NEVER blended into it (Peter, Nov 18).

    `clv` elsewhere in this report is the official clv_report basis: a verified same-line or exact-moneyline
    Pinnacle close. This block prices the same plays at the venues' own fill prices, per leg, each with its
    own venue fee. The two answer different questions - the certified number scores the SIGNAL at the alert
    price, this one scores the ACCOUNT - so they are never averaged together or substituted for each other.

    Percentages and counts only; no stakes, dollars or account data.
    """
    rows = [p for p in acct["plays"] if p.get("clv_fill") is not None]
    out = [FILL_IMPLIED_TITLE,
           "  not the official clv_report basis - a separate measure, never blended with certified economic CLV"]
    if not rows:
        out.append("  no live play carries a certified close yet - nothing to price")
        return out
    for lane in sorted({str(p["lane"]) for p in rows}):
        L = [p for p in rows if str(p["lane"]) == lane]
        v = [p["clv_fill"] for p in L]
        beat = sum(1 for x in v if x > 0)
        mean = sum(v) / len(v)
        se = (sum((x - mean) ** 2 for x in v) / (len(v) * (len(v) - 1))) ** 0.5 if len(v) > 1 else None
        band = f" +/-{se:.2f} (1 s.e.)" if se is not None else " (n=1, no spread)"
        out.append(f"  {lane:<9} n {len(v)} of {sum(1 for p in acct['plays'] if p['lane'] == lane)} plays | "
                   f"fill-implied economic CLV {mean:+.2f}%{band} | beat close {beat}/{len(v)}")
    by = {}
    for p in rows:
        for l in p.get("clv_fill_legs") or []:
            by.setdefault(l["book"] or "unknown", []).append(l["clv"])
    if by:
        out.append("  by fill venue (per leg, that venue's own fee):")
        for b in sorted(by):
            v = by[b]
            out.append(f"    {b:<14} n {len(v)} | {sum(v)/len(v):+.2f}% | beat close {sum(1 for x in v if x > 0)}/{len(v)}")
    gap = [(p["clv_fill"], p["clv"]) for p in rows if p.get("clv") is not None]
    if gap:
        d = [f - c for f, c in gap]
        out.append(f"  fill vs certified on the same {len(gap)} plays: "
                   f"fill {sum(f for f, _ in gap)/len(gap):+.2f}% | certified {sum(c for _, c in gap)/len(gap):+.2f}% | "
                   f"gap {sum(d)/len(d):+.2f}pp (zero tolerance means fills price at or better than the alert)")
    return out


def manual_rows(acct, src):
    return [{"ts": m["t"], "game": f"{m['game']} - {m['bet']}", "am": m["am"], "res": m["res"], "clv": m["clv"],
             "key": tuple(sorted(m["rows"]))}
            for m in acct["manual"] if m["src"] == src and m["res"] in ("W", "L", "P") and m["am"] is not None]


# --------------------------------------------------------------------------- SLOW-HR / DOG BAND (paper)
SLOWHR_EV_MIN = 2.0                      # slowhr_cell.EV_MIN - the registered cell
DOG_BAND_FROM = "2026-11-07T05:00:00Z"   # REGISTRY 12: forward from 7 Nov (ET)


def slowhr_rows(dog_band=False):
    """SLOW-HR (#11) registered cell: Type P x moneyline x Hard Rock underdog (price > 0) x EV >= +2% x not LATE, first
    sighting per event + market + side (slowhr_cell rules), graded 1u at the Hard Rock price on ESPN finals.
    DOG BAND (#12): the same cell, +100 to +299 only, from 7 Nov. Paper. None if the state cannot be decrypted."""
    if not os.environ.get("TRACKER_PASSPHRASE"):
        return None
    try:
        import tracker_build as tb
        S = (tb.dec(json.load(open("slowhr/state.enc"))) or {}).get("sightings") or []
        import finals as fin
    except Exception as e:
        print(f"slowhr not readable ({type(e).__name__})")
        return None
    first = {}
    for x in sorted(S, key=lambda z: str(z.get("t_move") or "")):
        am = x.get("hr_am")
        if not (x.get("kind") == "P" and x.get("type") == "moneyline" and am is not None and am > 0
                and x.get("ev_pct") is not None and x["ev_pct"] >= SLOWHR_EV_MIN and not x.get("late")):
            continue
        if dog_band and not (100 <= am <= 299 and str(x.get("t_confirm") or "") >= DOG_BAND_FROM):
            continue
        day = str(x.get("start") or "")[:10]
        ev = (x.get("league"), day, frozenset(sc.toks(x.get("game"))), x.get("type"), str(x.get("side")))
        first.setdefault(ev, x)
    rows = []
    for k, x in first.items():
        try:
            res = fin.result(x)
        except Exception:
            res = None
        if res is None:
            continue
        cf = x.get("close_fair")
        clv = None if cf is None or not x.get("hr_price") else 100 * (float(cf) * float(x["hr_price"]) - 1)
        rows.append({"lead_min": _lead_min(x.get("t_confirm") or x.get("t_move"), x.get("start")),
                     "ts": str(x.get("t_confirm") or x.get("t_move") or ""), "game": f"{x.get('game')} - {x.get('team')}",
                     "am": x["hr_am"], "res": res, "clv": None, "pclv": clv,   # 16 Nov: no certification record
                     "pclv_src": "SLOW-HR close_fair: no certification record", "key": k})
    return rows


def confidence(n, clv_n, exec_n=None):
    """Stated rule: HIGH = 50 plays and certified CLV on 80%+; MEDIUM = 25+ plays and CLV on 50%+; else LOW.
    Coverage is against eligible US-executable rows (CLV_STANDARD.md s7) when the caller knows them."""
    den = exec_n if exec_n is not None else n
    cov = (clv_n / den) if den else 0
    if n >= 50 and cov >= 0.8:
        return "HIGH"
    if n >= 25 and cov >= 0.5:
        return "MEDIUM"
    return "LOW"


def registry_names():
    out = {}
    try:
        for ln in open("REGISTRY.md"):
            m = re.match(r"\|\s*(\d+)\s*\|\s*\*\*(.+?)\*\*", ln)
            if m:
                out[int(m.group(1))] = m.group(2).strip()
    except OSError:
        pass
    return out


CSV_COLS = ["test", "half", "ts", "game", "price_am", "result", "certified_clv_pct",
            "provisional_clv_pct_not_certified", "provisional_source"]


def send_report(body, rows, subject="Bets VALUE LAB - LAST-50 REPORT",
                filename="last50_plays.csv", fields=None, extra=None):
    """EMAIL delivery. NOT Telegram (Peter, Nov 22: "I don't need paper or research to telegram").

    This used to chunk the whole report into Telegram plus a CSV document, and the reason was in
    its own old docstring: "Peter, 13 Nov: no Gmail". That rule was about CLAUDE READING Peter's
    mailbox - it was never about where a report is delivered. The rule got applied to sending as
    well, so a VALUE LAB research report landed on the LIVE ALERT FEED every morning at 5:24 ET,
    in a dozen chunks plus an attachment, between the order notices Peter actually watches.
    clv_report.py has always emailed; this is the same channel, not a new one.

    Credentials are read from the environment directly rather than through executor.gmail(),
    because importing executor does live-trading setup at import time and this is a read-only
    reporter. Same three secrets, no new credential.

    Nov 24: the subject, attachment name and CSV columns are parameters so the P2 lane audit can
    use this same route (Peter: "stop this going to telegram") rather than a second mailer.

    The CSV stays an ATTACHMENT: a truncated body can be silently half-valid, a CSV cannot.
    Missing secrets or a failed send still returns False, and main() exits non-zero on it, so a
    dead reporter stays loud. Nothing is printed to the public log except a count."""
    import smtplib
    from email import encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    import recon_gate   # Dec 18 (Peter): no performance report until the scoreboard and the tracker reconcile
    _ok, _iss, _det = recon_gate.gate()
    if not _ok:
        print(f"report HELD: tracker not reconciled ({len(_iss)} issue(s))")
        if not recon_gate.held_record(subject, _iss):
            print("REPORT HELD notice suppressed: same issue as the last notice")
            return True
        body, rows = recon_gate.held_notice(subject, _iss, _det), []
        subject = "Bets REPORT HELD - tracker not reconciled (" + subject.replace("Bets ", "") + ")"
    else:
        recon_gate.held_clear(subject)
    user = (os.environ.get("GMAIL_ADDRESS") or "").strip()
    pw = (os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    to = (os.environ.get("EMAIL_TO") or "").strip() or user
    if not (user and pw):
        print("email not configured - report NOT delivered")
        return False
    try:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(fields or CSV_COLS), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
        m = MIMEMultipart()
        m["Subject"] = subject
        m["From"], m["To"] = user, to
        m.attach(MIMEText(body, "plain", "utf-8"))
        part = MIMEBase("text", "csv")
        part.set_payload(buf.getvalue().encode("utf-8"))
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=filename)
        m.attach(part)
        for fn2, f2, r2 in (extra or []) if rows else []:   # Dec 22: play-level CSV beside the summary (not on HELD notices)
            b2 = io.StringIO()
            w2 = csv.DictWriter(b2, fieldnames=list(f2), extrasaction="ignore")
            w2.writeheader()
            for r in r2:
                w2.writerow(r)
            p2 = MIMEBase("text", "csv")
            p2.set_payload(b2.getvalue().encode("utf-8"))
            encoders.encode_base64(p2)
            p2.add_header("Content-Disposition", "attachment", filename=fn2)
            m.attach(p2)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=120) as sv:
            sv.login(user, pw)
            sv.sendmail(user, [to], m.as_string())
    except Exception as e:
        print(f"email send failed ({type(e).__name__})")
        return False
    print(f"emailed: report + CSV ({len(rows)} rows)")
    return True


WHY_NOT = {
    4: "no executed-play log links Hard Rock wagers to scanner flags (only 2 documented pushes); signals are not bets",
    10: "post_test recomputes on each run; no stored per-play record - not integrated yet",
    15: "rule text and start date are not in the repo or the BUCKET REPORT emails - needs Peter's definition",
    16: "rule text and start date are not in the repo or the BUCKET REPORT emails - needs Peter's definition",
    17: "registry one-liner only; start date and data source not documented",
    19: "'gettable' is not defined anywhere; the 61-row second queue is player props, which Peter excluded",
    20: "rule text and start date are not in the repo or the BUCKET REPORT emails - needs Peter's definition",
    21: "CLOSED - final read 11 Nov (FAIL); not re-graded here",
    22: "no FanDuel / DraftKings play log exists (exlag covers the four exchanges only)",
    23: "CLOSED - CLEAR FAIL 11 Nov; not re-graded here",
}


# ---------------------------------------------------------------------- VERDICTS (approved spec, Nov 29 2026)
# Peter approved "Strategy Grading - Final Specification and Implementation Plan" on Nov 29. verdict_core
# applies it; this only converts this report's own rows, so the verdicts and the last-50 tables can never
# be built from different data. Units only. Daily runs print them UNOFFICIAL; the Monday 9 AM ET review
# (VERDICT_REVIEW=1) writes VERDICTS.md, the one place labels change.
VERDICTS = []
ROT_EXPORT = []
SC_ENTRIES = []
# Dec 22: one row per graded play behind every scorecard line - the shared data set (Peter: "we need to work off same data")
PLAY_FIELDS = ["label", "basis", "ts", "day_et", "game", "bet", "league", "market", "venue", "am", "res", "units", "clv", "settled_utc"]
# Bonferroni families come from REGISTRY.md's machine-readable block (approved by Peter, Nov 29) and
# nowhere else. Longest matching prefix wins; no match -> m = 1, flagged "family unregistered".
def load_families(path="REGISTRY.md"):
    txt = open(path).read()
    a, b = txt.find("<!-- FAMILIES:BEGIN -->"), txt.find("<!-- FAMILIES:END -->")
    if a < 0 or b < 0:
        return {}
    body = txt[a:b]
    body = body[body.index("{"):body.rindex("}") + 1]
    return json.loads(body)


def family_for(label, fams):
    """(family name, m) for a report label; (None, 1) when no prefix matches."""
    lab, best = str(label).upper(), (None, None, -1)
    for name, f in (fams or {}).items():
        for pre in f.get("prefixes") or []:
            if lab.startswith(pre.upper()) and len(pre) > best[2]:
                best = (name, f.get("m"), len(pre))
    return (best[0], best[1]) if best[0] else (None, 1)


FAMILIES = load_families() if os.path.exists("REGISTRY.md") else {}


def _day_et(ts):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except Exception:
        return str(ts)[:10]


def to_plays(rows):
    out = []
    for r in rows or []:
        if r.get("res") not in ("W", "L", "P"):
            continue
        u = unit_of(r.get("am"), r.get("res"))
        out.append({"game": str(r.get("key") or r.get("game") or ""), "ts": str(r.get("ts") or ""),
                    "day_et": _day_et(r.get("ts")), "units": 0.0 if u is None else float(u),
                    "clv": r.get("clv"), "league": r.get("lg"), "market": r.get("kind"),
                    "venue": r.get("book"), "am": r.get("am"), "lead_min": r.get("lead_min") if r.get("lead_min") is not None else r.get("lead"),
                    "settled_utc": r.get("settled"),   # Dec 16: actual settlement time where the source has one
                    "bet": r.get("bet") or r.get("side_label") or r.get("side"), "res": r.get("res"),
                    # Dec 9 (Peter): the exchange close is reported beside Pinnacle; only a venue-close source counts
                    "xclv": r.get("pclv") if r.get("pclv_src") == PROV_VENUE else None})
    return out


def _f(x, d=3):
    return "-" if x is None else f"{x:+.{d}f}"


GLOBAL_PM = ("polymarket", "polymarket.global", "polymarket_global")


def bettable(rows):
    """Dec 9: with ROI deciding labels, a play Peter cannot place must not count toward one. Polymarket GLOBAL is not
    bettable from the US (Peter, Nov 10 "take global out of everything"; Dec 2 LIQ-SMALL ruling); liq_certified marks
    the same class us_exec False. Excluded from the VERDICT only - the last-50 tables still show every play."""
    return [r for r in rows or [] if r.get("us_exec") is not False
            and str(r.get("book") or "").strip().lower() not in GLOBAL_PM]


BASE_MIN = 20   # a venue needs this many pooled certified plays for its own baseline; otherwise the all-venue one


def _venue(v):
    v = str(v or "").strip().lower()
    return {"novig.us": "novig", "polymarket.us": "polymarket_us", "hardrockbet_fl": "hardrockbet"}.get(v, v)


def venue_baselines(verdicts):
    """Dec 9 (Peter): the certified Pinnacle CLV every trigger shows on each venue, pooled across all triggers in
    this review - "a -clv pin that we see as 0". ({venue: mean}, all-venue mean). Pure."""
    pool = {}
    for _n, _b, v in verdicts:
        for ven, c in v.get("cert") or []:
            pool.setdefault(_venue(ven), []).append(float(c))
    allv = [c for cs in pool.values() for c in cs]
    return {k: sum(cs) / len(cs) for k, cs in pool.items() if len(cs) >= BASE_MIN}, (sum(allv) / len(allv) if allv else None)


def vs_base(v, base, base_all):
    """A trigger's certified CLV minus its venues' baseline, play by play; None without certified plays."""
    d = [float(c) - (base.get(_venue(ven), base_all)) for ven, c in v.get("cert") or []
         if base.get(_venue(ven), base_all) is not None]
    return (sum(d) / len(d)) if d else None


def verdict_lines(official):
    head = ("VERDICTS - approved Nov 29 specification, Dec 9 amendment: ROI decides (" + ("OFFICIAL, Monday review" if official else
            "UNOFFICIAL live numbers; labels change only at the Monday 9 AM ET review") + ")")
    out = [head, "  label | basis | trigger | n games | units/play [95% CI] | Bonferroni CI (m) | economic CLV vs Pinnacle close % (n cert, leg) / venue-adjusted economic CLV / economic CLV vs the exchange's own close % (n) | halves | flags | family"]
    order = {"PROVEN": 0, "KILL": 1, "UNPROVEN": 2}
    base, base_all = venue_baselines(VERDICTS)
    for name, basis, v in sorted(VERDICTS, key=lambda t: (order[t[2]["label"]], t[1], t[0])):
        a, b, c, x = v["all"], v["bonf"], v["clv"], v.get("xclv") or {}
        out.append(f"  {v['label']:<8} | {basis:<5} | {name} | {v['n']} | {_f(a['units_per_play'])} [{_f(a['lo'])}, {_f(a['hi'])}]"
                   f" | [{_f(b['lo'])}, {_f(b['hi'])}] (m={v['m']})"
                   f" | {_f(c.get('mean'), 2)} ({c['n_cert']}, {c['state']}) / {_f(vs_base(v, base, base_all), 2)} / {_f(x.get('mean'), 2)} ({x.get('n', 0)})"
                   f" | {v['halves']['state']} | {','.join(v['flags']) or '-'} | {v.get('family', '-')}")
    out.append("  Alert-basis labels are THEORETICAL; only a fill-basis PROVEN is a proven live edge.")
    ng = sum(int(v.get("not_bettable") or 0) for _n, _b, v in VERDICTS)
    out.append(f"  Labels count only plays Peter can place: {ng} Polymarket Global play(s) excluded across all triggers (still shown in the tables).")
    out.append("  ROI DECIDES (Peter, Dec 9). The three ECONOMIC CLV figures are reported, none blocks: certified vs Pinnacle's close; VENUE-ADJUSTED, the same minus the")
    out.append("  venue baseline (average certified economic CLV across every trigger on that venue: " + (", ".join(
        f"{k} {val:+.2f}" for k, val in sorted(base.items())) or "none yet") + (f"; all venues {base_all:+.2f}" if base_all is not None else "")
        + "); vs the exchange's own close, which liquidity money itself moves - a cross-check, never a judge.")
    return out


def write_verdicts_md(lines):
    from datetime import datetime, timezone
    body = ["# VERDICTS", "", f"Official weekly review, {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. "
            "Units only - no dollars in this repo. Rules: the approved Nov 29 specification with Peter's Dec 9 amendment - "
            "ROI decides, economic CLV is reported three ways (vs Pinnacle's close, venue-adjusted, vs the exchange's close) and blocks nothing (verdict_core.py).", "", "```"]
    body += lines + ["```", ""]
    open("VERDICTS.md", "w").write("\n".join(body))


def main():
    import live_ledger as ll
    say("VALUE LAB - LAST-50 REPORT (deterministic; no model computed these numbers)")
    say(sc.cs.stamp())
    say("LIVE first (real fills only), then the top 5 paper tests, then the rest. Paper and live are never pooled.")
    say("Window: last 50 graded plays per test, one play per game+market+side, older half / newer half.")
    say("Flat 1u at the actual fill (live) or logged (paper) price. No dollars. Fills are never assumed.")
    say("ECONOMIC CLV (the price taken against the close): CERTIFIED only (Pinnacle no-vig close, same line or moneyline, after fees); coverage printed. Provisional")
    say("     closes (live feed reads, venue closes) are shown separately, labelled, and never count toward a verdict.")
    say("CONFIDENCE: HIGH = 50 plays and certified economic CLV on 80%+; MEDIUM = 25+ plays and economic CLV on 50%+; else LOW.")

    status, csv_rows = {}, []
    covered = set()

    def run(label, rows, note="", frozen=False):
        s, o = report(label, rows, note, frozen)
        status[label] = s
        csv_rows.extend(o)
        basis = "fill" if "live fill" in label.lower() else "alert"
        fam, m = family_for(label, FAMILIES)
        SC_ENTRIES.append({"label": label, "basis": basis, "plays": to_plays(bettable(rows))})   # Dec 17: daily scorecard
        if os.environ.get("ROTATION_EXPORT"):        # Dec 16 (Peter, Phase 2 rotation): same rows the verdicts use
            ROT_EXPORT.append({"label": label, "basis": basis, "family": fam, "plays": to_plays(bettable(rows))})
        if fam != "no_verdict":
            v = VC.verdict(to_plays(bettable(rows)), m=m or 1)
            v["not_bettable"] = len(rows or []) - len(bettable(rows))
            v["family"] = fam or "family unregistered"
            VERDICTS.append((label, basis, v))

    # ------------------------------------------------------------------ LIVE
    say("")
    say("=" * 100)
    say(f"LIVE - actual bot fills from {ll.START_UTC[:10]} 00:00 ET (reporting ledger; lane from the bot's own order row)")
    say("=" * 100)
    src = ll.load()
    if src is None:
        say("  UNANSWERED: reporting ledger / tracker not decrypted in this run (TRACKER_PASSPHRASE missing)")
        acct = None
    else:
        Lg, B, C = src
        acct = ll.account(Lg, B, C, ll.feed_alerts())
        for _ln in ll.lane_summary(acct):      # Nov 27: the ONE table every report prints (identical by construction)
            say(_ln)
        for lane, reg_n in (("LANE 1", 1), ("R1", None), ("BOARD V4", None), ("LANE 2", 8), ("DOGS", None),
                            ("NCS", None), ("12K v3 NFL", None), ("12K v2 NHL", None), ("12K v2 NFL", None),
                            ("12K v1 NFL", None), ("BM1", None)):   # Dec 17 (Peter): every 12K version and sport apart
            rows = live_rows(acct, lane)
            run(f"{lane} - live fills", rows, "confirmed fills only; partial fills merged; 1u at the fill price")
            if reg_n and rows:
                covered.add(reg_n)
        # ------------------------------------------------------------ R1 pre-registered checkpoint (Peter, 17 Nov)
        # "CONTINUE TO 25 LIVE SETTLED FILLS." Registered IN ADVANCE so the decision is not re-argued each week:
        # at 25 unique live settled selections, PAUSE FOR REVIEW if units <= 0 AND certified CLV <= 0; if CLV > 0
        # and units < 0, report INCONCLUSIVE and wait for Peter - never extend the window automatically. Nothing
        # here changes R1's rule, stakes, price floor or risk limits, and it never overrides a daily stop.
        for _ln in board_v4_split(live_rows(acct, "BOARD V4")):
            say(_ln)
        say("")
        say(R1_CHECK_TITLE)
        say(r1_checkpoint(live_rows(acct, "R1")))
        if not live_rows(acct, "LANE 2"):
            say("  LANE 2: no live orders in the ledger - Lane 2 is paper + dry-run (REGISTRY 8)")
        res_by_key = {p["key"]: p["res"] for p in acct["plays"]}
        am_by_key = {p["key"]: p["am_net"] for p in acct["plays"]}
        rest = [{"ts": r["t"], "game": r["key"].split("|")[1], "am": r["am"] if r["am"] is not None else am_by_key.get(r["key"]),
                 "res": res_by_key.get(r["key"]), "clv": None, "key": r["key"]}
                for r in ll.resting(Lg) if r["filled"] and (r["am"] is not None or am_by_key.get(r["key"]) is not None)]
        run("RESTING BIDS (reg 2) - resting legs that filled", rest,
            "graded with the play's settled result at the resting leg's own fill price (the play's blended price when the leg "
            "has none); economic CLV not joined per leg")
        covered.add(2)
        nf = [r for r in ll.resting(Lg) if not r["filled"]]
        say(f"  resting legs with no confirmed fill: {len(nf)} (excluded)")

        say("")
        for _ln in fill_implied_block(acct):
            say(_ln)

        say("")
        say("LIVE RECONCILIATION - every bot order in the window")
        for p in sorted(acct["plays"], key=lambda p: p["t"]):
            clv = "n/a" if p["clv"] is None else f"{p['clv']:+.2f}%"
            fi = "n/a" if p.get("clv_fill") is None else f"{p['clv_fill']:+.2f}%"
            vn = ",".join(f"{l['book']}@{l['am']}:{l['clv']:+.2f}%" for l in (p.get("clv_fill_legs") or [])) or "-"
            say(f"  COUNTED  {p['t'][:16]} {p['lane']:<9} {p['key']} | fill {p['am']} (after fees {p['am_net']}) "
                f"{p['res'] or '-'} | {p['status']} | "
                f"{p['evidence']} | legs {p['fills']} | economic CLV {clv} | fill-implied economic CLV {fi} [{vn}]")
        for e in sorted(acct["excluded"], key=lambda e: e["t"]):
            say(f"  EXCLUDED {e['t'][:16]} {str(e['lane']):<9} {e['key']} | {e['why']}")
        for u in sorted(acct["unresolved"], key=lambda u: u["t"]):
            say(f"  UNRESOLVED {u['t'][:16]} {str(u['lane']):<9} {u['key']} | {u['why']} | tracker rows {len(u['rows'])}")

    # ------------------------------------------------------------------ MANUAL (real money, not bot)
    say("")
    say("=" * 100)
    say("MANUAL - Peter's own bets (bot-linked fills removed, partial fills merged)")
    say("=" * 100)
    if acct is None:
        say("  UNANSWERED: tracker not decrypted in this run")
    else:
        run("PETER - FEED PLAYS (reg 3)", manual_rows(acct, "Peter feed"),
            "manual bets with an alert (sharp / liquidity / board) on the same game+market+side BEFORE the bet")
        covered.add(3)
        other = [m for m in acct["manual"] if m["src"] == "manual, no feed origin"]
        say(f"  manual bets with no documented feed origin (not graded as a strategy): {len(other)}")
    # Dec 9 (Peter): Street Value is graded from the tracker CSV (the placed record), not the manual-note mirror
    covered.add(5)
    _sv = tracker_rows(SV_SOURCES)
    if _sv is None:
        say(f"  STREET VALUE (reg 5): UNANSWERED - tracker copy not readable ({tracker_results()[1]}); not shown as zero")
    else:
        run("STREET VALUE (reg 5)", _sv, "Muse's tracker CSV (Street Value + Street Value CFB), games 1x: one play per "
            "game + side; 1u at the first fill's price" + (f"; export {_TR.get('sent')}" if _TR.get("sent") else ""))

    # ------------------------------------------------------------------ PAPER
    S = sharp_rows()
    Q = liq_rows()
    paper = [
        (None, "BM1 - ALL TRIGGERS (Hard Rock trigger price; bet, held or skipped)", bm1_trigger_rows(),
         "every logged BM1 trigger, not only the plays the bot or Peter placed"),
        (None, "12K v1 NFL SIGNAL - ALL TRIGGERS (legacy print-price grade; not the live v3 strategy)", k12_trigger_rows(),
         "every registered 12K print graded at its moneyline print price - the original signal's record; the live NFL "
         "strategy is v3 (Pinnacle main spread, top-third money) and is graded only on its own live fills"),
        (6, "STEAM (reg 6) - sharp alerts, all graded", paper_certified(S), "the whole Steam alert feed; not any one lane"),
        *[(None, f"STEAM {c} (paper class)", steam_class_rows(c), "steam_paper's own first-alert record and grade - the "
           "same records Muse reports") for c in STEAM_CLASSES],
        (None, "CBB KALSHI UNDERDOGS", paper_certified(cbb_kalshi_dogs(S)), "GOVERNING: first qualifying signal per "
         "game; NCAAB, Kalshi-priced, spread underdog; post-hoc (Dec 22) - only the forward record counts"),
        (None, "CBB KALSHI UNDERDOGS - all signals (48-game variant)", paper_certified(cbb_kalshi_dogs(S, first_only=False)),
         "every qualifying signal incl. later opposing-side ones; tracked separately, not governing"),
        (None, "SHARP ALERTS - sent to phone", paper_certified([r for r in S if r["sent"]]), ""),
        (None, "SHARP ALERTS - NBA unders", paper_certified([r for r in S if r["lg"] == "NBA" and "under" in r["bet"].lower()]),
         "PROXY for Lane 1's market only, not Lane 1's fills"),
        (None, "LIQ - NBA UNDER, Kalshi-triggered", paper_certified([r for r in Q if r["lg"] == "NBA" and r["mk"] == "total"
                                                     and r["side"] == "UNDER" and r["book"] == "kalshi"]), "bettable venue only"),
        (9, "LIQ-BOT (reg 9) - NBA totals, 4h+ lead", liq_certified([r for r in Q if r["lg"] == "NBA" and r["mk"] == "total"
                                                       and r["lead"] is not None and r["lead"] >= 240]), ""),
        (13, "LIQ-SMALL (reg 13) - NBA totals, $25-50k prints", liq_certified([r for r in Q if r["lg"] == "NBA" and r["mk"] == "total"
                                                                and r["nm"] is not None and 25000 <= r["nm"] <= 50000]), ""),
        (25, "PULL_FADE (reg 25)", paper_certified(lane_rows("pull_fade")), "price is the logged probability"),
        (26, "SOLO (reg 26)", paper_certified(lane_rows("solo")), "price is the logged probability"),
        (7, "BOARD V4 (reg 7) - LIVE since 17 Nov", board_v4_rows(), "V3 PLAY calls that a second book confirmed at alert time ($10k, same line); the live board rule"),
        (7, "BOARD V4 (reg 7) - shadow", liq_certified(board_rows()), "every PLAY call, confirmed or not; the pre-17-Nov live rule, now shadow only"),
        (14, "BOARD v2 (reg 14) - superseded 6 Nov", liq_certified(board_rows("v2")), "v2 PLAY calls from the same frozen call log; kept for history, not a live rule"),

        (24, "ML_STAY (reg 24)", paper_certified(lane_rows("ml_stay")), "price is the logged probability"),
        (18, "EXCHANGE MISPRICE (reg 18)", paper_certified(misprice_rows()), "SENT, exchange-priced, edge >= +2% vs Pinnacle fair, from 3 Nov"),
        *([] if os.environ.get("ROTATION_EXPORT") else [
            (None, "NBA REVERSAL (paper)", nba_reversal_rows(),
             "second NBA total alert opposes the first: bet against the second; found Jan 1 in past data - only the forward record counts"),
            (None, "COLLEGE OVERS (phone alert)", college_over_rows(),
             "college Overs at Hard Rock priced better than Pinnacle's fair; found Jan 1 in past data - only the forward record counts"),
            (None, "LATE UNDER (phone alert)", late_under_rows(),
             "Hard Rock Unders priced better than Pinnacle's fair; filter found Dec 24 in past data - only the forward record counts"),
            (None, "LATE UNDER edge under 1% (phone since Jan 2)", [r for r in late_under_rows() if r["edge"] < 1],
             "the only LATE UNDERs on Peter's phone since Jan 2; split found in past data - only the forward record counts"),
            (None, "LATE UNDER edge 1% or more (paper since Jan 2)", [r for r in late_under_rows() if r["edge"] >= 1],
             "off Peter's phone since Jan 2, graded on paper; split found in past data - only the forward record counts"),
            (None, "MISPRICE 4-12H (phone alert)", paper_certified([r for r in misprice_rows() if r["lead_min"] is not None
                                                                    and 240 <= r["lead_min"] < 720]),
             "the Misprice signals Peter is alerted to; window chosen Dec 22 after seeing the data - forward record counts"),
            (None, "LATE UNDER since 30-second checks", [r for r in late_under_rows() if str(r["ts"]) >= POLL30_FROM],
             "Dec 24: odds are checked every 30 s, not 60; the same rule, kept apart from the older record"),
            (None, "MISPRICE 4-12H since 30-second checks", paper_certified([r for r in misprice_rows() if r["lead_min"] is not None
                                                                              and 240 <= r["lead_min"] < 720 and str(r["ts"]) >= POLL30_FROM]),
             "Dec 24: odds are checked every 30 s, not 60; the same rule, kept apart from the older record")]),
    ]
    # Dec 9 (Peter): HR1 is graded from the tracker CSV (placed record), from HR1_START; unreadable -> UNANSWERED, not 0
    _hr = tracker_rows(("HR1",), since=HR1_START)
    if _hr is None:
        say("")
        say(f"HR1 - LIVE MANUAL PLAYS (from {HR1_START}): UNANSWERED - tracker copy not readable "
            f"({tracker_results()[1]}); not shown as zero")
    else:
        paper.append((None, f"HR1 - LIVE MANUAL PLAYS (from {HR1_START})", _hr,
                      f"HR1's record from Muse's tracker CSV: Peter's own Hard Rock bets tagged HR1, from {HR1_START}, "
                      "games 1x (one play per game + side), 1u at the first fill's price. No alert he did not bet"))
        # Dec 10 (Peter, 3:14 PM: judge HR1 on its current rule): the live rule took its present shape Dec 7 7:41 AM ET
        # (spreads off; totals unders only). Same tracker rows, placed from Dec 7, unders only. Reporting only.
        paper.append((None, f"HR1 - CURRENT RULE (bets from {HR1_CURRENT_START}, unders only)",
                      [r for r in _hr if str(r.get("ts") or "") >= HR1_CURRENT_START
                       and str(r.get("game") or "").split(" - ")[-1].strip().lower().startswith("under")],
                      "the same HR1 tracker rows, only those placed under the live rule's current shape"))
    for reg_n, label, dog in ((11, "SLOW-HR (reg 11) - registered cell", False), (12, "DOG BAND (reg 12)", True)):
        rows = slowhr_rows(dog)
        if rows is None:
            say("")
            say(f"{label}: UNANSWERED - slowhr state not decrypted in this run")
        else:
            paper.append((reg_n, label, rows, "Type P ML Hard Rock dogs, EV >= +2%, not LATE, first sighting; ESPN finals"
                          + ("; +100 to +299, from 7 Nov" if dog else "")))

    def rank(item):
        w, _t = window(item[2])
        ci = ci_mean(half_stats(w)["us"]) if len(w) >= N else None
        return ci[0] if ci else -9.0

    top = sorted([x for x in paper if len(window(x[2])[0]) >= N], key=rank, reverse=True)[:5]
    say("")
    say("=" * 100)
    say("PAPER - TOP 5 by the lower end of the units 95% CI (50-play windows only; no CLV gate applied to the rank)")
    say("=" * 100)
    for reg_n, label, rows, note in top:
        run(label, rows, note)
    say("")
    say("=" * 100)
    say("PAPER - all other tests")
    say("=" * 100)
    for reg_n, label, rows, note in paper:
        if reg_n:
            covered.add(reg_n)
        if (reg_n, label, rows, note) not in top:
            run(label, rows, note)

    reg = registry_names()
    say("")
    say("=" * 100)
    say("NOT IN THIS REPORT - with the reason")
    say("=" * 100)
    for n, name in sorted(reg.items()):
        if n in covered:
            continue
        say(f"  #{n:>2} {name} - {WHY_NOT.get(n, 'research track; not verified as a play log (not classified yet)')}")
    say("")
    say("OPEN ITEMS (carried until answered or you close them)")
    say("  1. UNRESOLVED live plays above count for nobody until a venue order record settles who placed them.")
    say("  2. Novig bot fills join the tracker by bot wallet + play (E3): the tracker stores a Novig position id, not the")
    say("     order id. E1/E2 are exact order-id joins.")
    say("  3. #15 / #16 / #20 definitions and start dates; #17 / #19 documented rules (see above).")
    say("  4. Circa close not included; Pinnacle only.")
    say("")
    if os.environ.get("ROTATION_EXPORT"):
        json.dump(ROT_EXPORT, open(os.environ["ROTATION_EXPORT"], "w"))
        print(f"rotation export: {len(ROT_EXPORT)} records")
        return 0
    if os.environ.get("SCORECARD_DAILY") == "1":
        # Dec 17 (Peter): the daily research scorecard - same plays as the verdicts, reporting only, emailed privately.
        import research_scorecard as RS
        try:
            import exchange_lag as _el
            _eff = _el.eff
        except Exception:
            _eff = None
        _vl = verdict_lines(False)
        sc_lines, sc_rows = RS.build(SC_ENTRIES, eff=_eff)
        body = "\n".join(sc_lines + ["", "=" * 100, "UNOFFICIAL VERDICT TABLE (same data; labels change only Monday)"] + _vl)
        print(f"research scorecard: {len(sc_rows)} triggers")   # counts only in the public log
        if os.environ.get("SCORECARD_NO_EMAIL") != "1":
            try:
                notify_passes(PASSES)
            except Exception as _e:
                print(f"passes: notify FAILED ({type(_e).__name__})")
        if os.environ.get("SCORECARD_PRINT") == "1":
            print(body)
        if os.environ.get("SCORECARD_NO_EMAIL") == "1":
            return 0
        plays = [dict(p, label=e["label"], basis=e["basis"]) for e in SC_ENTRIES for p in e["plays"]]
        # Dec 22 (Peter via Muse, VALUE LAB "ONE DATA SET"): the same per-play series goes to the private drop-box,
        # faros4life/novig-runner muse_transfers/, one dated file per day: every settled play behind every scorecard line,
        # with its population (basis) in the row. Units only - no stakes, no dollars.
        try:
            import registry
            from datetime import timezone
            _day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            _doc = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "spec": "one row per settled play, chronological per label; ROI = flat 1u at the row's own price (am); "
                            "basis: fill = actual bot fill from the reporting ledger, alert = alert/logged price after fee",
                    "fields": PLAY_FIELDS, "rows": [{k: r.get(k) for k in PLAY_FIELDS} for r in plays],
                    "populations": {
                        "fill": "'<LANE> - live fills' = the bot's OWN order rows in the reporting ledger (lane taken from the "
                                "order row), confirmed fills only, partial fills of one selection merged, 1u flat at the actual "
                                "after-fee fill price, from the ledger start; Peter's manual bets are NOT included. This is NOT "
                                "the tracker CSV, which is why it can differ from Muse's PLACED figures.",
                        "alert": "every other label = the trigger's own logged alert/paper price after fee, graded by its own "
                                 "grader; one row per game (repeats excluded); 'STEAM <class> (paper class)' rows are "
                                 "steam_paper's own first-alert records and grades"},
                    "scorecard_text": body}
            _ok = registry.put_json(f"muse_transfers/scorecard_plays_{_day}.json", _doc, message="scorecard per-play series")
            print(f"muse drop-box: {len(plays)} play rows, write {'ok' if _ok else 'FAILED'}")
        except Exception as _e:
            print(f"muse drop-box: FAILED ({type(_e).__name__})")
        return 0 if send_report(body, sc_rows, subject="Bets VALUE LAB - DAILY RESEARCH SCORECARD",
                                filename="research_scorecard.csv", fields=RS.FIELDS,
                                extra=[("scorecard_plays.csv", PLAY_FIELDS, plays)]) else 1
    official = os.environ.get("VERDICT_REVIEW") == "1"
    _vl = verdict_lines(official)
    say("")
    say("=" * 100)
    for _ln in _vl:
        say(_ln)
    if official:
        write_verdicts_md(_vl)
    # Dec 10 (Peter, priority 5: forward validation of the paper strategies): a mid-week read of the verdict table
    # ONLY - units and counts, the same lines VERDICTS.md publishes - with no email, no file write, no label change.
    if os.environ.get("VERDICT_PREVIEW") == "1" and not official:
        for _ln in _vl:
            print(_ln)
        return 0
    say("")
    say("SUMMARY: " + ", ".join(f"{k}: {v}" for k, v in Counter(status.values()).items()))
    return 0 if send_report("\n".join(L), csv_rows) else 1


if __name__ == "__main__":
    sys.exit(main())
