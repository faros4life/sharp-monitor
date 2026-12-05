#!/usr/bin/env python3
"""CLV MEASUREMENT FIX - part 1: WHICH REPORTED CLV FIGURES ARE INFLATED, AND BY HOW MUCH.
(Dec 4, 2026; Peter: "CLV fix first in queue", after the fair-value replay found the converted basis biased high.)

THE FINDING THIS ANSWERS. In the Dec 4 replay, rows whose Pinnacle "fair" was WALKED from a different line (the
half-point table) were biased: the fair said 75% where those bets won 69%, and 97% where they won 90% - 52% of rows.
Observed rows (Pinnacle quoting our exact number) were honest: 45.5% stated, 44.9% won. So any CLV average that mixes
walked rows in reads HIGH, and the size of that bias per lane is what this prints.

WHAT IT DOES. The CLV ledger already records, per row, HOW the close was read: "own line" / "moneyline" (verified same
number) or "main X moved to Y" (a walk). clv_std.close_verified() is the existing registered test. Nothing is
recomputed here and no file is written: every scored row is read once and reported two ways -
    VERIFIED  : own-line and moneyline rows only  <- the honest figure
    ALL       : what a report that does not filter would print
per lane / source, with the gap between them named as the inflation.

It also prints the two splits owed:
  * LANE 1 on verified rows only - the evidence for Monday's $450 ruling (Peter, Dec 4).
  * BOT FILLS BY MONITOR GRADE (A / B / C) - Muse's Monday ask, so the "should the bot stop placing B?" question is
    ruled on numbers rather than on the alert record.

Counts, percentages and units only - no stakes, no balances, no keys. Read-only.
"""
import collections
import json
import os
import statistics as st
import sys

import clv_ledger as cl
import clv_std as cs
import tracker_build as tb

OUT = []


def say(s=""):
    OUT.append(s)
    print(s, flush=True)


def ci(xs):
    if len(xs) < 2:
        return None
    m = st.mean(xs)
    se = st.stdev(xs) / len(xs) ** .5
    return m, m - 1.96 * se, m + 1.96 * se


VEN_NOTE = """
VENUE-NEUTRAL CLV (Dec 5, 2026 - Peter: "I don't trust clv ... the clv that is plus is neg roi").
The old figure compared OUR PRICE against a NO-VIG fair. A book's price carries its margin, so that comparison is
negative by construction at a vigged venue and positive at one where users post. Measured across 14,739 observed
replay rows, the entry's implied probability sits this far from the closing fair, by venue:
    Hard Rock +0.93 pts   Kalshi +0.72   Polymarket US +0.72   Novig -0.53   ProphetX -0.37
and the reported CLV ordered exactly the same way (-1.24, -0.55, -0.70, +2.69, +1.87). That is the venue's margin,
not our timing, and it makes CLV incomparable ACROSS venues. WITHIN one venue the bias is a constant, so comparisons
there (grade A vs B on the same book) still hold.
Below, every CLV is reported three ways: raw, within-venue, and venue-adjusted (raw minus that venue's own mean), so
a grade or lane can be read without its venue mix deciding the answer."""

VEN_OFF = {}   # venue -> mean raw CLV on this ledger, used as that venue's structural offset


def _units(r, snap):
    """Units for this row: profit / stake as the ledger holds them (a push is 0). None when either is missing."""
    try:
        res = (r.get("result") or snap.get("result") or "").upper()[:1]
        pr, stk = snap.get("profit", r.get("profit")), snap.get("stake", r.get("stake"))
        if res == "P":
            return 0.0
        if pr is None or not stk:
            return None
        return float(pr) / float(stk)
    except Exception:
        return None


def row_lane(s):
    """The lane / source label as the ledger row carries it."""
    for k in ("lane", "src", "source"):
        v = s.get(k)
        if v:
            return str(v)
    return "unlabelled"


def norm(x):
    return " ".join(str(x or "").lower().replace("@", " ").split())


def _tok(x):
    return frozenset(w for w in norm(x).replace("-", " ").split() if len(w) > 2)


def alert_grades():
    """{(game, bet): grade} from the monitor's own alert export - the grade lives on the ALERT, not on the fill,
    so a bot fill is joined back by game + bet text (Dec 4: Muse's A-vs-B ask)."""
    try:
        a = json.load(open("alerts.json"))["alerts"]
    except Exception as x:
        say(f"alerts.json unreadable ({type(x).__name__}) - no grade join")
        return {}
    out = {}
    for x in a:
        if x.get("grade"):
            out.setdefault((norm(x.get("game")), norm(x.get("bet"))), x["grade"])
            out.setdefault((norm(x.get("game")), norm(str(x.get("bet") or "").split(" at ")[0])), x["grade"])
    return out


def main():
    st_ = tb.dec(json.load(open(cl.STATE)))
    recs = st_.get("bets") or {}   # the ledger's own key (clv_ledger: st["bets"][key] = {"snap": ..., "clv": ...})
    if isinstance(recs, list):
        recs = {str(i): r for i, r in enumerate(recs)}
    say("CLV VERIFIED-ONLY SPLIT - how much of each reported figure is the walked-fair mirage")
    say(cs.stamp())
    say(f"rows in the ledger: {len(recs)}")

    scored = []
    for k, r in recs.items():
        if not isinstance(r, dict) or r.get("clv") is None:
            continue
        snap = r.get("snap") or r.get("bet") or {}
        if not isinstance(snap, dict):
            snap = {}
        scored.append({"key": k, "clv": float(r["clv"]), "how": r.get("how"),
                       "verified": cs.close_verified(r.get("how")),
                       "lane": row_lane({**snap, **r}), "res": r.get("result") or snap.get("result"),
                       "grade": snap.get("grade") or r.get("grade"),
                       "bot": str((snap.get("source") or r.get("source") or "")).lower().startswith("bot"),
                       "lane": snap.get("lane") or r.get("lane"), "lane_src": snap.get("lane_src"),
                       "lane_label": row_lane({**snap, **r}), "venue": snap.get("book") or r.get("book"),
                       "game": snap.get("game"), "bet": snap.get("bet"),
                       "day": str(r.get("scored") or snap.get("placed") or "")[:10],
                       "u": _units(r, snap)})
    say(f"rows with a CLV: {len(scored)}")
    # Diagnostic: the snap's OWN key names, so the joins below are built on what is there, not on a guess.
    ks = collections.Counter()
    srcs = collections.Counter()
    for r in list(recs.values())[:4000]:
        sn = (r or {}).get("snap") or {}
        if isinstance(sn, dict):
            ks.update(sn.keys())
            srcs[str(sn.get("source") or sn.get("src") or "none")] += 1
    say("snap keys: " + ", ".join(f"{k}({v})" for k, v in ks.most_common(28)))
    say("snap source values: " + ", ".join(f"{k} {v}" for k, v in srcs.most_common(10)))
    have = collections.Counter()
    for r in recs.values():
        sn = (r or {}).get("snap") or {}
        if isinstance(sn, dict):
            src = str(sn.get("source") or "none")
            have[src + " rows"] += 1
            have[src + " with game+bet"] += 1 if (sn.get("game") and sn.get("bet")) else 0
            have[src + " with lane"] += 1 if sn.get("lane") else 0
    say("per source: " + ", ".join(f"{k} {v}" for k, v in sorted(have.items())))
    if not scored:
        say("nothing scored - cannot report")
        return
    hows = collections.Counter((x["how"] or "none").split(" moved to")[0] for x in scored)
    say("close read as: " + ", ".join(f"{k} {v}" for k, v in hows.most_common(8)))
    # structural offset per venue, from this ledger's own rows
    byv = collections.defaultdict(list)
    for x in scored:
        if x.get("venue"):
            byv[x["venue"]].append(100 * x["clv"])
    for k_, xs_ in byv.items():
        if len(xs_) >= 25:
            VEN_OFF[k_] = st.mean(xs_)
    say(VEN_NOTE)
    say("venue offsets on this ledger (mean raw CLV, treated as structural): " +
        ", ".join(f"{k_} {v_:+.2f}% (n {len(byv[k_])})" for k_, v_ in sorted(VEN_OFF.items())))
    v = [x for x in scored if x["verified"]]
    say(f"VERIFIED same-line / moneyline: {len(v)} of {len(scored)} ({100 * len(v) / len(scored):.0f}%)")

    def block(title, rows):
        say("")
        say(title)
        allx = [100 * x["clv"] for x in rows]
        vx = [100 * x["clv"] for x in rows if x["verified"]]
        wx = [100 * x["clv"] for x in rows if not x["verified"]]
        for lbl, xs in (("ALL rows (what an unfiltered report prints)", allx),
                        ("VERIFIED only (the honest figure)", vx),
                        ("walked rows alone", wx)):
            c = ci(xs)
            say(f"  {lbl:46s} n {len(xs):5d}" + (f"  CLV {c[0]:+.2f}% [{c[1]:+.2f},{c[2]:+.2f}]" if c else "  -"))
        # Dec 5 (Peter: "double check your work"): CLV is not the decision - units are. A cell can sit below the close
        # and still have made money, and cutting it would then cost real dollars for a measurement improvement.
        uu = [x["u"] for x in rows if x.get("u") is not None]
        if uu:
            c = ci(uu)
            say(f"  {'UNITS on the same rows':46s} n {len(uu):5d}" +
                (f"  u/play {c[0]:+.3f} [{c[1]:+.3f},{c[2]:+.3f}]  total {sum(uu):+.1f}u" if c else ""))
        adj = [100 * x["clv"] - VEN_OFF[x["venue"]] for x in rows if x.get("venue") in VEN_OFF and x["verified"]]
        if adj:
            c = ci(adj)
            say(f"  {'VENUE-ADJUSTED CLV (vig removed)':46s} n {len(adj):5d}" +
                (f"  {c[0]:+.2f}% [{c[1]:+.2f},{c[2]:+.2f}]" if c else ""))
        mix = collections.Counter(x.get("venue") or "?" for x in rows)
        say("  venue mix: " + ", ".join(f"{k_} {v_}" for k_, v_ in mix.most_common(6)))
        for k_, v_ in mix.most_common(4):
            xs_ = [100 * x["clv"] for x in rows if x.get("venue") == k_ and x["verified"]]
            if len(xs_) >= 25:
                c = ci(xs_)
                say(f"    within {k_:16s} n {len(xs_):5d}  CLV {c[0]:+.2f}% [{c[1]:+.2f},{c[2]:+.2f}]")
        if vx and wx:
            say(f"  INFLATION from mixing walked rows in: {st.mean(allx) - st.mean(vx):+.2f} points")

    block("ALL SCORED ROWS", scored)
    by = collections.defaultdict(list)
    for x in scored:
        by[x["lane"]].append(x)
    for lane, rows in sorted(by.items(), key=lambda kv: -len(kv[1]))[:12]:
        if len(rows) >= 20:
            block(f"LANE / SOURCE: {lane}", rows)

    say("")
    say("=" * 96)
    say("LANE 1 - VERIFIED ROWS ONLY (evidence for Monday's $450 ruling)")
    def _l(x):
        return " ".join(str(x.get("lane") or x.get("lane_label") or "").lower().split())
    l1 = [x for x in scored if _l(x) and ("lane 1" in _l(x) or _l(x) in ("lane1", "phase1", "p1", "1"))]
    if l1:
        block("Lane 1", l1)
    else:
        say(f"  no row carries a Lane 1 label; labels present: {sorted(by)[:12]}")

    say("")
    say("=" * 96)
    say("BOT FILLS BY MONITOR GRADE (Muse's Monday ask: should the bot stop placing B?)")
    G = alert_grades()
    say(f"  alert grades available for joining: {len(G)} (game + bet)")
    loose = {}
    try:
        for a_ in json.load(open("alerts.json"))["alerts"]:
            if a_.get("grade"):
                loose.setdefault((_tok(a_.get("game")), str(a_.get("point") if a_.get("point") is not None else "")), a_["grade"])
    except Exception:
        pass
    hit = collections.Counter()
    for x in scored:
        if not x.get("grade"):
            x["grade"] = G.get((norm(x.get("game")), norm(x.get("bet"))))
            hit["exact"] += 1 if x["grade"] else 0
        if not x.get("grade") and x.get("game"):
            gt = _tok(x.get("game"))
            for (ag, pt), gr in loose.items():
                if gt and ag and len(gt & ag) >= 2 and pt and pt in str(x.get("bet") or ""):
                    x["grade"], _ = gr, hit.update(["loose"])
                    break
    say("  grade joins: " + ", ".join(f"{k} {v}" for k, v in hit.items()) if hit else "  grade joins: none")
    bot = [x for x in scored if x["bot"] and x["grade"]]
    say(f"  bot rows joined to a grade: {len(bot)} of {sum(1 for x in scored if x['bot'])}")
    if not bot:
        say("  no scored bot row carries a monitor grade - the grade is on the ALERT, not on the fill.")
        say("  To answer this the fill must be joined back to its alert by play key; that join is the next step.")
    else:
        for g in "ABC":
            rows = [x for x in bot if x["grade"] == g]
            if rows:
                block(f"grade {g}", rows)


if __name__ == "__main__":
    main()
