#!/usr/bin/env python3
"""
Muse's AGREE rules, coded for zero-latency decisions (checklist of Oct 25, 2026 - Peter's current rules).

decide(entry) takes ONE entry of alerts.json["alerts"] (the first alert per game+market+side; repeats never get a
decision) and returns {"verdict": AGREE | DISAGREE | NO_VERDICT, "gate", "reason", "flags"}.

Gates run IN ORDER; the first failure decides DISAGREE. Gates 7 (stacking / conflict across every book) and 8 (line
floor: at the alert number or better, never chase) are applied by the executor after routing, against live positions
and live books - they need data an alert entry doesn't carry.

Oct 26: global-Polymarket-priced alerts are ROUTED like Hard Rock (gate 6 no longer DISAGREEs them; paper split only).
phase1() = the phase-1 LIVE filter; first_side() = first side stays against ANY earlier sent alert.
Oct 27 (Peter): HARD ROCK-PRICED = NEVER LIVE. hr_priced() tests the alert's own PRICING book (book_key), not where it
would be routed: an HR-priced alert routed to ProphetX is still excluded. Checked in phase1(), in the phone LIVE/PAPER
label (sharp_monitor) and again at placement (executor, fail closed). Data collection, routing and the HR splits unchanged.

FLAGS NEVER VETO and never change the stake (monitor grade incl. C, edge_pct, Muse grade, confirm count, Hard Rock as
the price source, liquidity stars). Pending decisions stay flags until Peter's Oct 30 review.
"""
CAP = -130                       # gate 3: spreads/totals, effective price after the bet book's fee
ML_EDGE_MIN = 2.0                # gate 4: moneylines need >= 2% edge vs Pinnacle no-vig at the alert number
EXEC_BOOKS = {"hardrockbet_fl", "hardrockbet", "prophetx", "novig", "kalshi", "polymarket_us"}   # gate 6
HARD_ROCK = {"hardrockbet_fl", "hardrockbet"}
PM_GLOBAL = {"polymarket"}       # Oct 26: global-Polymarket-priced alerts are ROUTED (like Hard Rock), not DISAGREE
COLLEGE = {"NCAAF", "NCAAB"}


def flags(a):
    f = []
    if a.get("grade"):
        f.append(f"monitor grade {a['grade']}" + (f" ({a.get('score')})" if a.get("score") is not None else ""))
    if a.get("edge_pct") is not None:
        f.append(f"edge {a['edge_pct']:+.1f}%")
    f.append(f"confirms {len(a.get('confirmed_by') or [])}")
    if (a.get("book_key") or "") in HARD_ROCK:
        f.append("Hard Rock-priced (data only: never live, Oct 27)")
    if (a.get("book_key") or "") in PM_GLOBAL:
        f.append("global-Polymarket-priced (routed to the best exchange; paper split, never live in phase 1)")
    return f


def decide(a):
    out = {"flags": flags(a)}
    kind, book, sport = a.get("kind"), (a.get("book_key") or ""), (a.get("sport") or "").upper()
    # 1. SENT
    if not a.get("sent_to_phone"):
        return dict(out, verdict="NO_VERDICT", gate=1, reason="not sent to phone (log only)")
    # 2. LATE
    if a.get("late"):
        return dict(out, verdict="DISAGREE", gate=2, reason="late alert")
    # 3. AFTER-FEE PRICE CAP (spreads/totals; Hard Rock-priced alerts are judged at the routed exchange price)
    if kind in ("spr", "tot", "rl") and book not in HARD_ROCK | PM_GLOBAL:
        paf = a.get("price_after_fee")
        if paf is not None and paf < CAP:
            return dict(out, verdict="DISAGREE", gate=3, reason=f"after-fee price {paf:+d} worse than {CAP}")
    # 4. MONEYLINE EDGE
    if kind == "ml":
        e = a.get("edge_pct")
        if e is None or e < ML_EDGE_MIN - 0.05:
            return dict(out, verdict="DISAGREE", gate=4, reason=f"moneyline edge {e if e is not None else 'n/a'}% under 2%")
    # 5. COLLEGE TOP 25
    if sport in COLLEGE and a.get("top25") is not True:
        why = "neither team AP Top 25" if a.get("top25") is False else "Top 25 not tagged for this game"
        return dict(out, verdict="DISAGREE", gate=5, reason=why)
    # 6. EXECUTABLE BOOK (dropped retail books are not executable; global Polymarket is routed, Oct 26)
    if book not in EXEC_BOOKS | PM_GLOBAL:
        return dict(out, verdict="DISAGREE", gate=6, reason=f"alert book {a.get('book')} is not an executable book")
    return dict(out, verdict="AGREE", gate=None, reason="all alert gates pass (stacking + line floor checked at routing)")


# ---------------------------------------------------------------- Oct 26 additions
MKT = {"spr": "side", "rl": "side", "ml": "side", "tot": "total"}


def _t(x):
    from datetime import datetime
    try:
        return datetime.fromisoformat((x or "").replace("Z", "+00:00"))
    except Exception:
        return None


def lead_min(a):
    """Minutes from the alert to the listed start: start_utc minus alert_utc (Oct 27, Peter: the ONE lead definition in
    every component; minutes_before_start is never used). 12-24h band = 720.0 <= lead < 1440.0."""
    t, s = _t(a.get("alert_utc")), _t(a.get("start_utc"))
    return (s - t).total_seconds() / 60 if t and s else None


def side_of(a):
    """OVER / UNDER for totals, else the team name the bet is on."""
    import re
    b = a.get("bet") or ""
    if a.get("kind") == "tot":
        return "OVER" if b.lower().startswith("over") else "UNDER"
    return re.split(r"\s[+-]\d|\sML\b|\sPK\b|\s\(", b)[0].strip()


def first_side(a, feed, live_only=False):
    """Coded fix 2 (Oct 26): the earliest SENT alert on the OTHER side of this game+market, or None.
    First side stays against ANY earlier sent alert, not only positions the executor took or can see.
    live_only=True (Peter, Nov 2: "a no live play can't stop a live play"): only an earlier alert that was itself
    phase-1 live-eligible (coded view) can block. Held positions are still blocked separately (positions.conflict)."""
    t0 = _t(a.get("alert_utc"))
    if t0 is None:
        return None
    mine, opp = side_of(a), []
    for x in feed or []:
        if x is a or not x.get("sent_to_phone") or x.get("game") != a.get("game") or x.get("sport") != a.get("sport"):
            continue
        if MKT.get(x.get("kind")) != MKT.get(a.get("kind")):
            continue
        tx = _t(x.get("alert_utc"))
        if tx and tx < t0 and side_of(x) != mine:
            if live_only and not phase1(x, True)[0]:
                continue
            opp.append((tx, x))
    return min(opp, key=lambda z: z[0])[1] if opp else None


PHASE1 = ("ProphetX-priced at alert time (Hard Rock-priced never); coded-rules AGREE (Muse = veto only, Oct 30); "
          "NBA + NCAAF + NFL totals unders, NCAAF totals overs (Peter Nov 4 3:58 PM) - college needs AP Top 25 (decide() gate 5); "
          "spreads/MLs/other overs paper; no grade gate (Nov 3); not Matchbook-only confirmations (Nov 4); "
          "not sent 12-24h before start; not late; non-ProphetX -119..-110 after fee = deadband; -130 after-fee cap; "
          "$300 unit (to win on minus, risk on plus), $415 per-order cap, $3,000 daily stop (all lanes, Nov 11); "
          "best after-fee price on ProphetX, Kalshi, Polymarket US, Novig (EXEC_LIVE_BOOKS)")


def hr_priced(a):
    """True when the alert's PRICING book is Hard Rock (Peter, Oct 27: never live on any lane). None/blank book -> None
    (unknown); callers that place money treat unknown as excluded (fail closed)."""
    b = (a.get("book_key") or "").strip().lower()
    if not b:
        return None
    return b in HARD_ROCK


DEADBAND = (-119, -110)   # Oct 27 retail deadband (Muse proposal, Claude verified): after-fee price, inclusive


def deadband(a):
    """True when a SENT alert's pricing book is known, is NOT ProphetX, and its after-fee price is -119..-110 inclusive:
    never live, never placed (logged as paper/data). ProphetX exempt; MUTED alerts not affected. Unknown price -> None
    (callers that place money treat unknown as excluded)."""
    b = (a.get("book_key") or "").strip().lower()
    if not b or b == "prophetx" or not a.get("sent_to_phone", True):
        return False
    p = a.get("price_after_fee")
    if p is None:
        return None
    return DEADBAND[0] <= int(round(float(p))) <= DEADBAND[1]


R1_MIN_LEAD = 240      # minutes: 4h+ before start (lead_min, the one lead definition)
R1_PRICE_FLOOR = -119  # after-fee price must be -119 or better


def r1(a):
    """R1 live lane (Peter, 11 Nov: "NO MORE PAPER WE HAVE ENOUGH DATA"; scope "R1 exactly as specified").
    Returns (eligible, [reasons it is not]). NON-Top-25 college (NCAAF + NCAAB), priced on ProphetX at alert time,
    spreads plus totals UNDERS (no overs, no moneylines), not late, 4h+ lead, after-fee price -119 or better, not
    a Matchbook-only confirmation. Deliberately does NOT look at sent_to_phone: these alerts stay muted on the
    phone (non-Top-25 filter), and the executor reads them straight from alerts.json. The 12-24h paper window of
    Lane 1 does not apply (R1's data included those plays). One play per game+market+side is enforced by the caller
    (first alert only)."""
    why = []
    if (a.get("book_key") or "").strip().lower() != "prophetx":
        why.append("not ProphetX-priced")
    sp = (a.get("sport") or "").upper()
    if sp not in COLLEGE:
        why.append("not college")
    if a.get("top25") is not False:   # explicit non-Top-25 only; untagged/Top-25 belong to Lane 1
        why.append("not tagged non-Top-25")
    k = a.get("kind")
    if not (k == "spr" or (k == "tot" and side_of(a) == "UNDER")):
        why.append("R1 is spreads and totals unders only")
    if a.get("late"):
        why.append("late")
    cb = [str(x).strip().lower() for x in (a.get("confirmed_by") or [])]
    if cb == ["matchbook"]:
        why.append("Matchbook-only confirmation")
    ld = lead_min(a)
    if ld is None or ld < R1_MIN_LEAD:
        why.append("under 4h lead")
    p = a.get("price_after_fee")
    if p is None or float(p) < R1_PRICE_FLOOR:
        why.append(f"after-fee price {p} worse than {R1_PRICE_FLOOR}")
    return (not why), why


HR1_PRICE = (-119.0, -101.0)   # after-fee band, as backtested (observed range -115..-105)
HR1_MIN_LEAD = 60              # Peter's standing rule: nothing inside the last hour

# ----------------------------------------------------------------- HR1 quote verification (Peter, 18 Nov 2026)
# HR1's first live push told Peter to risk a real stake on Hard Rock Under 132.5 (-110). Two minutes later
# Hard Rock's board showed a main total of 129.5 (-105); the play did not exist. The line/price pairing was
# ruled out as the cause - each book contributes one (point, price) tuple from its own main total.
#
# What DOES separate that alert from the two good ones is cross-book agreement, measured on the alert's own
# stored evidence:
#     18 Nov Under 132.5   Hard Rock -110  vs ProphetX -178 on the SAME 132.5   -> 72c
#     17 Nov Utah -12.5    Hard Rock -110  vs Kalshi -113 / ProphetX -118       -> 11c
#     17 Nov Fordham -11.5 Hard Rock -115  vs Kalshi -108                       ->  1c
# A genuinely slow Hard Rock line is worth cents, not most of a dollar. 72c is a broken quote, and it is six
# times the worst normal case.
#
# These gates are deliberately NOT part of hr1() eligibility: an alert that cannot be verified is still an
# eligible alert, it is just not safe to hand Peter as actionable. They decide the PUSH only, so the record
# keeps saying what qualified and what was merely unverifiable. MANUAL ONLY, as HR1 has always been: no
# executor path reads any of this, and Claude places nothing at Hard Rock.
HR1_MAX_EDGE_C = 25.0    # Hard Rock may be better than the best same-line book by at most this many cents
HR1_MAX_LINE_GAP = 1.5   # and its line may sit at most this far from the median of the other books' lines


def hr1_quote_status(point, after_fee, prices_at_alert):
    """(status, why) where status is "verified" | "unverified" | "blocked".

    Nov 18 (Peter), after the first gate blocked Cincinnati -27.5 (-110) while Novig and ProphetX both sat on
    -28.5: Hard Rock was a FULL POINT better, which is the slow line HR1 exists to catch, and it was dropped
    silently merely because no book shared the number. Spreads land on half-points, so that recurs.

    Two states with opposite remedies must not be one message:
      blocked    - the quote is SUSPICIOUS. Either a same-line book shows Hard Rock implausibly better
                   (the 72c incident), or the number itself is far from where the market is. Not sent.
      unverified - the quote is PLAUSIBLE but nothing sits on that exact number, so the price cannot be
                   corroborated. Sent, labelled UNVERIFIED, for Peter to check against the live board.
      verified   - a book on the same number corroborates the price.

    FAILS SAFE on anything unreadable: no prices, no other book, no readable line -> blocked.
    """
    pa = prices_at_alert if isinstance(prices_at_alert, dict) else None
    if not pa:
        return "blocked", "no cross-book prices stored at alert time - cannot verify the quote"
    if point is None or after_fee is None:
        return "blocked", "alert carries no line or no after-fee price"
    try:
        pt, af = float(point), float(after_fee)
    except (TypeError, ValueError):
        return "blocked", "line or price unreadable"

    others = {b: v for b, v in pa.items() if b not in HARD_ROCK and isinstance(v, dict)}
    if not others:
        return "blocked", "no other book quoted this side - nothing corroborates the quote"

    # 1) SUSPICIOUS PRICE - a book on the SAME number says what this side is worth, and Hard Rock is far better
    same = []
    for b, v in others.items():
        try:
            if v.get("point") is not None and abs(float(v["point"]) - pt) < 1e-9 and v.get("after_fee") is not None:
                same.append((b, float(v["after_fee"])))
        except (TypeError, ValueError):
            continue
    if same:
        best_b, best_af = max(same, key=lambda x: x[1])
        edge = af - best_af          # American after-fee: higher is better for the bettor
        if edge > HR1_MAX_EDGE_C:
            return "blocked", (f"Hard Rock {af:+.0f} is {edge:.0f}c better than {best_b} {best_af:+.0f} on the same "
                               f"{pt:g} - implausible, treated as a bad quote (max {HR1_MAX_EDGE_C:.0f}c)")

    # 2) SUSPICIOUS NUMBER - the line itself is nowhere near where the market is
    pts = []
    for v in others.values():
        try:
            if v.get("point") is not None:
                pts.append(float(v["point"]))
        except (TypeError, ValueError):
            continue
    if not pts:
        return "blocked", "no other book's line is readable - nothing corroborates the number"
    pts.sort()
    med = pts[len(pts) // 2] if len(pts) % 2 else (pts[len(pts) // 2 - 1] + pts[len(pts) // 2]) / 2
    gap = abs(pt - med)
    if gap > HR1_MAX_LINE_GAP:
        return "blocked", (f"Hard Rock line {pt:g} is {gap:g} from the other books' median {med:g} "
                           f"- unconfirmed number (max {HR1_MAX_LINE_GAP:g})")

    # 3) plausible, but nothing sits on this exact number: SEND IT, labelled, for Peter to check on the board
    if not same:
        return "unverified", (f"no other book sits on {pt:g} (nearest market {med:g}) - price not corroborated; "
                              f"check the exact line and price on the Hard Rock board before betting")
    return "verified", ""


def hr1(a):
    """HR1 (Peter, 17 Nov 2026): a MANUAL Hard Rock college-basketball alert, pushed so Peter can place it himself.
    Returns (eligible, [reasons it is not]). NOT a bot lane: Claude places nothing at Hard Rock on any lane, and this
    rule is never consulted by the executor. Non-Top-25 NCAAB, Hard Rock the alerting book, after-fee price -119..-101,
    spreads plus totals UNDERS only, not late, 60+ minutes before tip. One alert per game/market/side is enforced by
    the caller (first alert only). Basis: 124 graded plays, 81-43, +33.35u, ROI +24.3%, both halves positive - UNITS
    ONLY, with 3 certified Pinnacle closes in the whole Hard Rock NCAAB population, so this is unverified on price."""
    why = []
    if (a.get("sport") or "").upper() != "NCAAB":
        why.append("not college basketball")
    if str(a.get("book_key") or "").strip().lower() not in HARD_ROCK:
        why.append("not Hard Rock-priced")
    if a.get("top25") is not False:   # explicit non-Top-25 only; untagged or Top 25 is out
        why.append("not tagged non-Top-25")
    k = a.get("kind")
    if not (k == "spr" or (k == "tot" and side_of(a) == "UNDER")):
        why.append("HR1 is spreads and totals unders only")
    p = a.get("price_after_fee")
    try:
        if p is None or not (HR1_PRICE[0] <= float(p) <= HR1_PRICE[1]):
            why.append(f"after-fee price {p} outside {HR1_PRICE[0]:g}..{HR1_PRICE[1]:g}")
    except (TypeError, ValueError):
        why.append(f"after-fee price {p} unreadable")
    ld = lead_min(a)
    if a.get("late"):
        why.append("late")
    if ld is None or ld < HR1_MIN_LEAD:
        why.append(f"under {HR1_MIN_LEAD} min before tip")
    # Nov 18 (Peter): "if blocked should not be part of the record". A Hard Rock spread UNDERDOG is never sent
    # (his Nov 3 rule, sharp_monitor.hr_dog) and so can never be bet - 34 of the 132 historical plays were in that
    # class. Counting them inflated HR1's paper record with plays that could not reach his phone. The ONE live gate
    # stays sharp_monitor.hr_dog; this mirrors its condition so the rule's population is what can actually be
    # played, and a test asserts the two agree on every alert in the feed.
    if (a.get("kind") in ("spr", "rl")
            and ((a.get("point") if a.get("point") is not None else a.get("pt")) or 0) > 0):
        why.append("Hard Rock spread underdog: never sent (Peter, Nov 3)")
    return (not why), why


# ----------------------------------------------------------------- HR1 flag-only cuts (Peter, 24 Nov 2026)
HR1_FLAG_MIN_LEAD = 180                 # no flag inside 3 hours of tip. HR1_MIN_LEAD (60) stays the POOL rule.
HR1_FLAG_TOTAL_DEAD = (145.0, 155.0)    # inclusive: no flag on a total in this band
# Nov 30 (Peter's ruling): flag only -110..-101 after fee. The pool band HR1_PRICE (-119..-101) is unchanged so the
# cut -111..-119 cell keeps grading; review it pooled with the totals cell (~16 Jan 2027), bar on the restore side.
# Basis: his placed HR1 fills, 35 games - -111..-119 went 4-10, -110 or better 13-9.
HR1_FLAG_PRICE = (-110.0, -101.0)       # inclusive, after fee
HR1_FLAG_SPREADS_OFF = True             # Dec 7 (Peter): HR1 pushes totals UNDERS only; spreads graded, never flagged
# Dec 14 (Peter: "yes lets make that hr1"): flag only when Pinnacle's total has DROPPED >= 2.5 points (the trigger's
# own move). Basis: 2024-25 NCAAB replay (Odds API history, approximation) - HR1 rule all drops n360 -1.7%; drop 1.5-2.5
# n263 -5.1%; drop 2.5-4 n92 51-38 +9.3% (halves +8.0/+10.5); "Pinnacle down >= 2.5 from open" n331 +2.9%. Chosen
# AFTER seeing the split, so it is unproven; the locked 2025-26 season is the one-shot check. Flag-only like every cut
# here: hr1() still defines the graded pool, so the cut cell keeps grading.
HR1_FLAG_MIN_DROP = 2.5


def hr1_flag(a):
    """Should this alert be PUSHED as an HR1 play? Flag-only cuts (Peter, 24 Nov 2026).

    hr1() above still decides POOL membership and MUST NOT change. It is called in two places - the
    stored-row recorder (sharp_monitor hr1_eligible) and the push site - so putting these cuts in it
    would stop the cut cells being recorded as eligible and silently destroy the out-of-sample read the
    review rule depends on. This function is consulted at the PUSH site only; the full eligible pool
    keeps being recorded and graded exactly as before.

    Two cuts from the graded eligible pool of SPREADS + TOTALS UNDERS (n129, Oct 22 - Nov 23) - overs
    have never been HR1-eligible, so the pool the cuts were fitted to contains none. Units are per-play
    return on amount RISKED (pool SD 0.938), not on the to-win amount:
      - lead 60-180 min graded -0.051/play (n14, 95% -0.54..+0.44). Cut on MECHANISM - CLV accrues with
        lead time - not on this cell, which is indistinguishable from zero.
      - totals 145-155 graded -0.184/play (n28, 95% -0.53..+0.16); <145 +0.201, 155+ +0.566 (n22, the
        only cell clearing zero alone, and the selected maximum). The cut cell does not clear zero and a
        dead zone in the middle of the distribution has no mechanism behind it, so this is the weaker of
        the two cuts and the one expected to fail out of sample.

    The backtest reads +0.278/play after both cuts. That is FITTED: both cuts were found in the same 129
    plays that produce it. Forward expectation is +0.15 to +0.20, and +0.137 again would not be a
    surprise. Restore is pre-committed to the POOLED cell (original plays plus everything graded since),
    never the new plays alone, with the bar on the RESTORE side: keeping a flat cell cut costs volume,
    restoring a bad one costs money.

    REVIEW DATES, recorded here because a schedule lives outside the repo and this file does not:
      - totals 145-155 cell: Sat 16 Jan 2027 (~40 new graded plays at the Nov pace of ~28/4.5wk)
      - price -111..-119 cell (Nov 30 cut): with the totals cell, Sat 16 Jan 2027, pooled, bar on restore
      - lead 60-180 cell:    Mon 15 Mar 2027 (~14/4.5wk, so ~13 weeks - past the regular season)
    Two dates, not one, because the cells accrue at different speeds; the lead cell is the one that
    quietly never gets reviewed if they are collapsed. Read CLV on both cut cells at each review - it
    is the lower-variance signal and will reach a read before the play counts do. If neither review
    happened, the cuts are still in force and that is the thing to check first, not the cells.

    Three-arm split of that pool, Nov 25, reconstructed from alerts.json and reproducing the ruling's
    own figures exactly (spreads 52 + unders 77 = n129, 77-52, +17.67u, +0.137/play):

        spreads         n52  30-22  +0.095/play  95% [-0.162, +0.352]  unproven
        totals UNDERS   n77  47-30  +0.165/play  95% [-0.044, +0.375]  unproven
        totals OVERS    n66  36-30  +0.035/play  95% [-0.195, +0.264]  unproven   (NOT in the pool)

    The overs arm is every row whose ONLY objection from hr1() is the unders rule, so it cannot drift
    from the real rule. Had overs been included the pool would read n195, 113-82, +0.102/play
    95% [-0.030, +0.234] - LOWER than the +0.137 the cuts were fitted to, not higher. No arm clears
    zero on its own, so none of this changes the live filter, which stays as implemented.

    Fails closed: a total whose number cannot be read is not flagged.
    """
    ok, why = hr1(a)
    why = list(why)
    if a.get("kind") == "spr" and HR1_FLAG_SPREADS_OFF:
        # Dec 7 (Peter, 7:41 AM: "turn HR1 spreads off"). Flag-only, like every cut here: spreads stay in hr1()'s
        # pool, so they keep being recorded and graded for any later review. Basis: backtest flag spreads 21-18,
        # +3.1% n39 (first half +24.3%, second half -19.4%) against totals 29-10 +42.9% n39; his live HR1 spreads
        # 8-10 by game, -22.0% (Nov 18 - Dec 5).
        why.append("HR1 spreads off (Peter, Dec 7) - not flagged")
    ld = lead_min(a)
    if ld is None or ld < HR1_FLAG_MIN_LEAD:
        why.append(f"under {HR1_FLAG_MIN_LEAD} min before tip (flag floor; pool floor is {HR1_MIN_LEAD})")
    _p = a.get("price_after_fee")
    try:
        if _p is None or not (HR1_FLAG_PRICE[0] <= float(_p) <= HR1_FLAG_PRICE[1]):
            why.append(f"after-fee price {_p} outside the {HR1_FLAG_PRICE[0]:g}..{HR1_FLAG_PRICE[1]:g} flag band "
                       "(Nov 30) - not flagged")
    except (TypeError, ValueError):
        why.append(f"after-fee price {_p} unreadable - not flagged (fails closed)")
    if a.get("kind") == "tot":
        _d = a.get("pin_drop")
        try:
            if _d is None:
                why.append("Pinnacle drop unknown - not flagged (fails closed)")
            elif float(_d) < HR1_FLAG_MIN_DROP - 0.02:      # mag is rounded to 0.01 of 1.5 points
                why.append(f"Pinnacle drop {float(_d):g} under {HR1_FLAG_MIN_DROP:g} pts (Peter, Dec 14) - not flagged")
        except (TypeError, ValueError):
            why.append(f"Pinnacle drop {_d} unreadable - not flagged (fails closed)")
        pt = a.get("point") if a.get("point") is not None else a.get("pt")
        lo, hi = HR1_FLAG_TOTAL_DEAD
        try:
            if pt is None:
                why.append("total number missing - not flagged (fails closed)")
            elif lo <= float(pt) <= hi:
                why.append(f"total {float(pt):g} inside the {lo:g}-{hi:g} dead zone - not flagged")
        except (TypeError, ValueError):
            why.append(f"total {pt} unreadable - not flagged (fails closed)")
    return (not why), why


def phase1(a, muse_agree, tag_nfl=False):
    """Phase-1 LIVE filter (Muse + Peter, Oct 25). Returns (eligible, [reasons it is not]).
    tag_nfl=True (Peter's amendment, Oct 26): the DRY RUN also tags NFL plays; NFL in/out is decided at the pre-live
    review. The paper splits keep the NCAAF + NBA definition."""
    why = []
    if hr_priced(a):
        why.append("Hard Rock-priced: never live (Peter, Oct 27)")
    elif (a.get("book_key") or "") != "prophetx":
        why.append(f"priced on {a.get('book') or '?'}, not ProphetX")
    if deadband(a):
        why.append(f"retail deadband: non-ProphetX at {a.get('price_after_fee')} after fee (-119 to -110 never live, Oct 27)")
    # Nov 3 (Peter 1:23 PM "ok drop grade we revisit it"; Muse + Claude review): the monitor grade is NO LONGER a gate.
    # On true close no grade construction separated winners (sent alerts: A -1.23% n82, B -0.19% n75). It stays a label
    # on alerts and recaps; a graded candidate earns the gate back only with 100+ forward graded plays.
    sp = (a.get("sport") or "").upper()
    under = a.get("kind") == "tot" and side_of(a) == "UNDER"
    if sp not in ("NCAAF", "NBA", "NFL"):
        why.append(f"{a.get('sport')} (NCAAF, NBA, NFL only)")
    elif sp == "NFL" and not under:
        why.append("NFL: unders only (Peter, Oct 26)")
    over = a.get("kind") == "tot" and side_of(a) == "OVER"
    # Nov 3 (Peter 1:51 PM, rulebook v4 Lane 1): totals UNDERS only; spreads paper. Nov 4 3:58 PM (Peter "lets add the overs
    # prophetx"): NCAAF totals OVERS join the live lane (ProphetX-priced sent alerts: overs 8-3 +3.48u, unders 12-3 +6.91u).
    if sp != "NFL" and not under and not (sp == "NCAAF" and over):
        why.append("Lane 1 is totals unders only, plus NCAAF overs (spreads, other overs, moneylines stay paper)")
    # Nov 4 (Peter's ruling, in Muse's chat): MATCHBOOK-ONLY CONFIRMATIONS ARE NOT LIVE. An alert whose only confirmer is
    # Matchbook is paper-logged and graded as before, but never placed and never rested. BetOnline-only (+9.56u on 45) and
    # no-confirmer alerts are unchanged. Honest basis, as ruled: the POPULATION read carries this (Matchbook-only -8.46u on
    # 42); in-lane it is 0-2, so one losing play produces its -13.10% CLV and the in-lane sample does NOT independently
    # support the cut. The deciding argument is direction of risk - if the population read is wrong this costs about 2
    # plays in 31, where the rejected alternative (lifting the 12-24h window) would have ADDED live exposure on an n6
    # cell. The Matchbook tag stays logged in-lane; revisit at the 50-fill checkpoint with the P-limit split.
    cb = [str(x).strip().lower() for x in (a.get("confirmed_by") or [])]
    if cb == ["matchbook"]:
        why.append("confirmed by Matchbook alone (never live, Peter Nov 4; population -8.46u on 42)")
    ld = lead_min(a)
    # 12-24h stays PAPER (Peter Nov 4: hold). Revisit at ~20 paper plays in the window, and only if its CLV still holds
    # (in-subset at the ruling: 4-2, +1.23u, CLV +2.55%).
    if ld is not None and 720 <= ld < 1440:
        why.append(f"sent {ld / 60:.0f}h before start (12-24h window is paper)")
    if a.get("late"):
        why.append("late")
    if not muse_agree:
        why.append("no Muse AGREE")
    return (not why), why
